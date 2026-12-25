from __future__ import annotations

import asyncio
import hashlib
import io
import json
import tarfile
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from pandary.processing import local_asr


class _FinishedProcess:
    returncode = 0

    async def wait(self) -> int:
        return 0

    def kill(self) -> None:
        self.returncode = -9


@pytest.mark.asyncio
async def test_transcribe_local_uses_pinned_cpu_cli_and_cleans_temporary_output(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    media_root = tmp_path / "media"
    audio_path = tmp_path / "audio $(touch shell-ran).wav"
    audio_path.write_bytes(b"audio")
    cache_root = tmp_path / "cache"
    runtime_directory = cache_root / local_asr.RUNTIME_DIRECTORY_NAME
    model_path = cache_root / "model.gguf"
    monkeypatch.setattr(
        local_asr,
        "_ensure_assets",
        lambda _media_root: (cache_root, runtime_directory, model_path),
    )
    monkeypatch.setattr(local_asr, "_require_supported_host", lambda: None)

    process_calls: list[tuple[tuple[str, ...], dict[str, Any]]] = []

    async def fake_create_subprocess_exec(*args: str, **kwargs: Any) -> _FinishedProcess:
        process_calls.append((args, kwargs))
        if args[0] == "ffmpeg":
            await asyncio.to_thread(Path(args[-1]).write_bytes, b"wav data")
        else:
            output_base = Path(args[args.index("-of") + 1])
            await asyncio.to_thread(
                output_base.with_suffix(".json").write_text,
                json.dumps(
                    {
                        "transcription": [
                            {"text": "  first segment  "},
                            {"text": "second segment"},
                        ]
                    }
                ),
                encoding="utf-8",
            )
        return _FinishedProcess()

    monkeypatch.setattr(local_asr.asyncio, "create_subprocess_exec", fake_create_subprocess_exec)

    text = await local_asr.transcribe_local(
        audio_path=audio_path,
        settings=SimpleNamespace(media_root=media_root),  # type: ignore[arg-type]
    )

    assert text == "first segment second segment"
    ffmpeg_args, ffmpeg_kwargs = process_calls[0]
    assert ffmpeg_args[:5] == ("ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error")
    assert ffmpeg_args[ffmpeg_args.index("-i") + 1] == str(audio_path)
    assert ffmpeg_args[ffmpeg_args.index("-vn") + 1 : -1] == (
        "-ac",
        "1",
        "-ar",
        "16000",
        "-c:a",
        "pcm_s16le",
    )
    converted_audio = ffmpeg_args[-1]
    assert Path(converted_audio).suffix == ".wav"
    assert ffmpeg_kwargs["stdout"] == asyncio.subprocess.DEVNULL
    assert ffmpeg_kwargs["stderr"] == asyncio.subprocess.DEVNULL

    args, asr_kwargs = process_calls[1]
    assert args[0] == str(runtime_directory / local_asr.RUNTIME_MEMBER)
    assert args[args.index("--model") + 1] == str(model_path)
    assert args[args.index("--backend") + 1] == "parakeet"
    assert args[args.index("--gpu-backend") + 1] == "cpu"
    assert args[args.index("--lid-backend") + 1] == "off"
    assert args[args.index("--file") + 1] == converted_audio
    assert asr_kwargs["env"]["CRISPASR_PARAKEET_STREAM_THRESHOLD"] == "120"
    assert asr_kwargs["stdout"] == asyncio.subprocess.DEVNULL
    assert asr_kwargs["stderr"] == asyncio.subprocess.DEVNULL
    assert ffmpeg_kwargs["cwd"] == asr_kwargs["cwd"]
    assert asr_kwargs["env"]["LD_LIBRARY_PATH"] == str(runtime_directory / local_asr.RUNTIME_ROOT)
    assert not await asyncio.to_thread(Path(ffmpeg_kwargs["cwd"]).exists)


def test_tampered_cached_asset_is_replaced_from_the_pinned_downloader(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    destination = tmp_path / "model.gguf"
    destination.write_bytes(b"tampered cached model")
    verified_bytes = b"pinned model payload"
    expected_hash = hashlib.sha256(verified_bytes).hexdigest()
    calls: list[str] = []

    def fake_download(**kwargs: Any) -> None:
        calls.append(kwargs["url"])
        kwargs["destination"].write_bytes(verified_bytes)

    monkeypatch.setattr(local_asr, "_download_artifact", fake_download)

    result = local_asr._ensure_artifact(
        url="https://assets.example/pinned-model",
        destination=destination,
        expected_sha256=expected_hash,
        maximum_bytes=1024,
    )

    assert result == destination
    assert destination.read_bytes() == verified_bytes
    assert calls == ["https://assets.example/pinned-model"]


def test_runtime_extraction_rejects_unsafe_archive_member(tmp_path: Path) -> None:
    archive_path = tmp_path / "runtime.tar.gz"
    cache_root = tmp_path / "cache"
    cache_root.mkdir()
    escaped_path = tmp_path / "escaped"

    with tarfile.open(archive_path, mode="w:gz") as archive:
        member = tarfile.TarInfo("../../escaped")
        payload = b"not an executable"
        member.size = len(payload)
        archive.addfile(member, io.BytesIO(payload))

    with pytest.raises(local_asr.LocalASRError, match="archive is invalid"):
        local_asr._extract_runtime(archive_path, cache_root)

    assert not list(cache_root.iterdir())
    assert not escaped_path.exists()


def test_runtime_extraction_accepts_safe_multi_member_archive_and_detects_tampering(
    tmp_path: Path,
) -> None:
    archive_path = tmp_path / "runtime.tar.gz"
    cache_root = tmp_path / "cache"
    cache_root.mkdir()
    runtime_directory = cache_root / local_asr.RUNTIME_DIRECTORY_NAME
    binary_path = runtime_directory / local_asr.RUNTIME_MEMBER
    executable = b"pinned executable payload"
    readme = b"runtime metadata"
    shared_library = b"runtime library"
    license_text = b"license"

    with tarfile.open(archive_path, mode="w:gz") as archive:
        directory = tarfile.TarInfo("crispasr-linux-x86_64/")
        directory.type = tarfile.DIRTYPE
        archive.addfile(directory)

        binary_member = tarfile.TarInfo(local_asr.RUNTIME_MEMBER)
        binary_member.size = len(executable)
        binary_member.mode = 0o755
        archive.addfile(binary_member, io.BytesIO(executable))

        readme_member = tarfile.TarInfo("crispasr-linux-x86_64/README.txt")
        readme_member.size = len(readme)
        archive.addfile(readme_member, io.BytesIO(readme))

        library_member = tarfile.TarInfo("crispasr-linux-x86_64/libgomp.so.1")
        library_member.size = len(shared_library)
        archive.addfile(library_member, io.BytesIO(shared_library))

        license_member = tarfile.TarInfo("crispasr-linux-x86_64/LICENSE")
        license_member.size = len(license_text)
        archive.addfile(license_member, io.BytesIO(license_text))

    extracted_directory = local_asr._extract_runtime(archive_path, cache_root)

    assert extracted_directory == runtime_directory
    assert binary_path.read_bytes() == executable
    assert binary_path.stat().st_mode & 0o111
    assert (runtime_directory / "crispasr-linux-x86_64/README.txt").read_bytes() == readme
    assert (runtime_directory / "crispasr-linux-x86_64/libgomp.so.1").read_bytes() == shared_library
    assert (runtime_directory / "crispasr-linux-x86_64/LICENSE").read_bytes() == license_text
    assert list(cache_root.iterdir()) == [runtime_directory]

    assert local_asr._extract_runtime(archive_path, cache_root) == runtime_directory
    (runtime_directory / "crispasr-linux-x86_64/libgomp.so.1").write_bytes(b"tampered")
    with pytest.raises(local_asr.LocalASRError, match="cached local transcription runtime"):
        local_asr._extract_runtime(archive_path, cache_root)


@pytest.mark.asyncio
async def test_local_asr_times_out_and_removes_the_temporary_directory(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    audio_path = tmp_path / "audio.wav"
    audio_path.write_bytes(b"audio")
    cache_root = tmp_path / "cache"
    runtime_directory = cache_root / local_asr.RUNTIME_DIRECTORY_NAME
    model_path = cache_root / "model.gguf"
    monkeypatch.setattr(
        local_asr,
        "_ensure_assets",
        lambda _media_root: (cache_root, runtime_directory, model_path),
    )
    monkeypatch.setattr(local_asr, "SUBPROCESS_TIMEOUT_SECONDS", 0.001)
    processes: list[_SlowProcess] = []
    working_directories: list[Path] = []

    async def fake_create_subprocess_exec(*_args: str, **kwargs: Any) -> _SlowProcess:
        working_directories.append(Path(kwargs["cwd"]))
        process = _SlowProcess()
        processes.append(process)
        return process

    monkeypatch.setattr(local_asr.asyncio, "create_subprocess_exec", fake_create_subprocess_exec)

    with pytest.raises(local_asr.LocalASRError, match="exceeded its time limit"):
        await local_asr.transcribe_local(
            audio_path=audio_path,
            settings=SimpleNamespace(media_root=tmp_path / "media"),  # type: ignore[arg-type]
        )

    assert processes[0].killed is True
    assert working_directories
    assert all(not directory.exists() for directory in working_directories)


@pytest.mark.asyncio
async def test_ffmpeg_failure_returns_safe_error_and_skips_asr(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    audio_path = tmp_path / "audio.mp4"
    audio_path.write_bytes(b"audio")
    cache_root = tmp_path / "cache"
    runtime_directory = cache_root / local_asr.RUNTIME_DIRECTORY_NAME
    monkeypatch.setattr(
        local_asr,
        "_ensure_assets",
        lambda _media_root: (cache_root, runtime_directory, cache_root / "model.gguf"),
    )
    called: list[tuple[str, ...]] = []

    async def failing_ffmpeg(*args: str, **_kwargs: Any) -> _FailedProcess:
        called.append(args)
        return _FailedProcess()

    monkeypatch.setattr(local_asr.asyncio, "create_subprocess_exec", failing_ffmpeg)

    with pytest.raises(local_asr.LocalASRError, match="could not be converted"):
        await local_asr.transcribe_local(
            audio_path=audio_path,
            settings=SimpleNamespace(media_root=tmp_path / "media"),  # type: ignore[arg-type]
        )

    assert len(called) == 1
    assert called[0][0] == "ffmpeg"


@pytest.mark.asyncio
async def test_ffmpeg_success_without_output_returns_safe_error(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    audio_path = tmp_path / "audio.mp4"
    audio_path.write_bytes(b"audio")
    cache_root = tmp_path / "cache"
    runtime_directory = cache_root / local_asr.RUNTIME_DIRECTORY_NAME
    working_directories: list[Path] = []
    monkeypatch.setattr(
        local_asr,
        "_ensure_assets",
        lambda _media_root: (cache_root, runtime_directory, cache_root / "model.gguf"),
    )

    async def no_output_process(*_args: str, **kwargs: Any) -> _FinishedProcess:
        working_directories.append(Path(kwargs["cwd"]))
        return _FinishedProcess()

    monkeypatch.setattr(local_asr.asyncio, "create_subprocess_exec", no_output_process)

    with pytest.raises(local_asr.LocalASRError, match="did not produce usable audio"):
        await local_asr.transcribe_local(
            audio_path=audio_path,
            settings=SimpleNamespace(media_root=tmp_path / "media"),  # type: ignore[arg-type]
        )

    assert working_directories
    assert all(not directory.exists() for directory in working_directories)


class _SlowProcess:
    returncode: int | None = None

    def __init__(self) -> None:
        self.killed = False

    async def wait(self) -> int:
        if not self.killed:
            await asyncio.sleep(10)
        return self.returncode or 0

    def kill(self) -> None:
        self.killed = True
        self.returncode = -9


class _FailedProcess:
    returncode = 1

    async def wait(self) -> int:
        return self.returncode

    def kill(self) -> None:
        self.returncode = -9
