"""Pinned, optional CPU transcription through the CrispASR command-line runtime."""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import platform
import shutil
import stat
import tarfile
import tempfile
import time
import urllib.request
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING

try:
    import fcntl
except ImportError:  # pragma: no cover - the runtime is Linux-only
    fcntl = None  # type: ignore[assignment]

if TYPE_CHECKING:
    from pandary.config import Settings


RUNTIME_URL = (
    "https://github.com/CrispStrobe/CrispASR/releases/download/v0.8.37/crispasr-linux-x86_64.tar.gz"
)
RUNTIME_SHA256 = "2da16802b081fe04b2ad564941b05850c9ceb931c2a1e4b0d84608919034df30"
RUNTIME_MAX_BYTES = 50 * 1024 * 1024
RUNTIME_MEMBER_MAX_BYTES = 50 * 1024 * 1024
RUNTIME_UNPACKED_MAX_BYTES = 120 * 1024 * 1024
RUNTIME_MEMBER = "crispasr-linux-x86_64/crispasr"
RUNTIME_ROOT = "crispasr-linux-x86_64"
RUNTIME_DIRECTORY_NAME = f"crispasr-v0.8.37-{RUNTIME_SHA256[:12]}"

MODEL_URL = (
    "https://huggingface.co/cstr/parakeet-tdt-0.6b-v3-GGUF/resolve/"
    "9c2694ed64f497805d39fe0b7e63d316f0e812bb/"
    "parakeet-tdt-0.6b-v3-q8_0.gguf"
)
MODEL_SHA256 = "300de963db10e991a8c3c1674000245546f2e99d396f860aecbde2dd0534e43f"
MODEL_MAX_BYTES = 700 * 1024 * 1024
MODEL_NAME = "parakeet-tdt-0.6b-v3-q8_0-9c2694ed64f4.gguf"

DOWNLOAD_TIMEOUT_SECONDS = 30 * 60
SOCKET_TIMEOUT_SECONDS = 30
SUBPROCESS_TIMEOUT_SECONDS = 300
MAX_JSON_BYTES = 8 * 1024 * 1024
MAX_TRANSCRIPT_CHARS = 1_000_000
_CHUNK_BYTES = 1024 * 1024


class LocalASRError(RuntimeError):
    """A safe, user-displayable failure from the optional local ASR path."""


def _require_supported_host() -> None:
    if platform.system() != "Linux" or platform.machine().lower() not in {
        "x86_64",
        "amd64",
    }:
        raise LocalASRError("Local transcription requires Linux on x86_64 with AVX2.")

    try:
        cpuinfo = Path("/proc/cpuinfo").read_text(encoding="ascii", errors="ignore")
    except OSError:
        raise LocalASRError("Local transcription requires Linux on x86_64 with AVX2.") from None

    flags = next(
        (
            set(line.partition(":")[2].split())
            for line in cpuinfo.splitlines()
            if line.lower().startswith("flags") and ":" in line
        ),
        set(),
    )
    if "avx2" not in flags:
        raise LocalASRError("Local transcription requires Linux on x86_64 with AVX2.")


@contextmanager
def _setup_lock(cache_root: Path) -> Iterator[None]:
    if fcntl is None:
        raise LocalASRError("Local transcription requires Linux on x86_64 with AVX2.")

    lock_path = cache_root / ".setup.lock"
    flags = os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0)
    try:
        descriptor = os.open(lock_path, flags, 0o600)
    except OSError:
        raise LocalASRError("The local transcription cache is unavailable.") from None

    try:
        fcntl.flock(descriptor, fcntl.LOCK_EX)
        yield
    except OSError:
        raise LocalASRError("The local transcription cache is unavailable.") from None
    finally:
        try:
            fcntl.flock(descriptor, fcntl.LOCK_UN)
        finally:
            os.close(descriptor)


def _sha256_file(path: Path, *, maximum_bytes: int) -> str | None:
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        descriptor = os.open(path, flags)
    except OSError:
        return None

    try:
        file_stat = os.fstat(descriptor)
        if not stat.S_ISREG(file_stat.st_mode) or file_stat.st_size > maximum_bytes:
            return None
        digest = hashlib.sha256()
        with os.fdopen(descriptor, "rb", closefd=False) as artifact:
            while chunk := artifact.read(_CHUNK_BYTES):
                digest.update(chunk)
        return digest.hexdigest()
    except OSError:
        return None
    finally:
        os.close(descriptor)


def _is_verified(path: Path, *, expected_sha256: str, maximum_bytes: int) -> bool:
    return _sha256_file(path, maximum_bytes=maximum_bytes) == expected_sha256


def _download_artifact(
    *,
    url: str,
    destination: Path,
    expected_sha256: str,
    maximum_bytes: int,
) -> None:
    deadline = time.monotonic() + DOWNLOAD_TIMEOUT_SECONDS
    temporary_path: Path | None = None

    try:
        request = urllib.request.Request(url, headers={"User-Agent": "Pandary-local-ASR"})
        with urllib.request.urlopen(request, timeout=SOCKET_TIMEOUT_SECONDS) as response:
            content_length = response.headers.get("Content-Length")
            if content_length is not None and int(content_length) > maximum_bytes:
                raise LocalASRError("A pinned local transcription asset exceeded its size limit.")

            descriptor, name = tempfile.mkstemp(
                prefix=f".{destination.name}.",
                suffix=".part",
                dir=destination.parent,
            )
            temporary_path = Path(name)
            digest = hashlib.sha256()
            total_bytes = 0
            with os.fdopen(descriptor, "wb") as output:
                while chunk := response.read(_CHUNK_BYTES):
                    if time.monotonic() > deadline:
                        raise LocalASRError(
                            "Downloading pinned local transcription assets timed out."
                        )
                    total_bytes += len(chunk)
                    if total_bytes > maximum_bytes:
                        raise LocalASRError(
                            "A pinned local transcription asset exceeded its size limit."
                        )
                    digest.update(chunk)
                    output.write(chunk)
                output.flush()
                os.fsync(output.fileno())

        if digest.hexdigest() != expected_sha256:
            raise LocalASRError("A pinned local transcription asset failed integrity verification.")

        os.chmod(temporary_path, 0o600)
        os.replace(temporary_path, destination)
        temporary_path = None
        directory_descriptor = os.open(
            destination.parent, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0)
        )
        try:
            os.fsync(directory_descriptor)
        finally:
            os.close(directory_descriptor)
    except LocalASRError:
        raise
    except Exception:
        raise LocalASRError("Pinned local transcription assets could not be downloaded.") from None
    finally:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)


def _ensure_artifact(
    *,
    url: str,
    destination: Path,
    expected_sha256: str,
    maximum_bytes: int,
) -> Path:
    if _is_verified(destination, expected_sha256=expected_sha256, maximum_bytes=maximum_bytes):
        return destination

    _download_artifact(
        url=url,
        destination=destination,
        expected_sha256=expected_sha256,
        maximum_bytes=maximum_bytes,
    )
    if not _is_verified(destination, expected_sha256=expected_sha256, maximum_bytes=maximum_bytes):
        raise LocalASRError("A pinned local transcription asset failed integrity verification.")
    return destination


def _runtime_members(
    archive: tarfile.TarFile,
) -> tuple[list[tuple[tarfile.TarInfo, PurePosixPath]], set[str], tarfile.TarInfo]:
    members = archive.getmembers()
    if not members or len(members) > 1000:
        raise LocalASRError("The pinned local transcription runtime archive is invalid.")

    validated: list[tuple[tarfile.TarInfo, PurePosixPath]] = []
    expected_paths: set[str] = set()
    types_by_path: dict[str, str] = {}
    total_unpacked_bytes = 0
    binary_member: tarfile.TarInfo | None = None

    for member in members:
        path_parts = member.name.split("/")
        if member.isdir() and path_parts and path_parts[-1] == "":
            path_parts.pop()
        member_path = PurePosixPath(*path_parts)
        normalized_name = member_path.as_posix()
        is_directory = member.isdir()
        if (
            not member.name
            or member_path.is_absolute()
            or any(part in {"", ".", ".."} for part in path_parts)
            or not path_parts
            or path_parts[0] != RUNTIME_ROOT
            or normalized_name in types_by_path
        ):
            raise LocalASRError("The pinned local transcription runtime archive is invalid.")

        if is_directory:
            if member.size != 0:
                raise LocalASRError("The pinned local transcription runtime archive is invalid.")
            types_by_path[normalized_name] = "directory"
        else:
            if not member.isfile() or member.size < 0 or member.size > RUNTIME_MEMBER_MAX_BYTES:
                raise LocalASRError("The pinned local transcription runtime archive is invalid.")
            total_unpacked_bytes += member.size
            if total_unpacked_bytes > RUNTIME_UNPACKED_MAX_BYTES:
                raise LocalASRError("The pinned local transcription runtime archive is invalid.")
            types_by_path[normalized_name] = "file"
            if normalized_name == RUNTIME_MEMBER:
                binary_member = member

        expected_paths.add(normalized_name)
        for index in range(1, len(path_parts)):
            parent_name = PurePosixPath(*path_parts[:index]).as_posix()
            if types_by_path.get(parent_name) == "file":
                raise LocalASRError("The pinned local transcription runtime archive is invalid.")
            expected_paths.add(parent_name)
        if not is_directory and any(
            existing.startswith(f"{normalized_name}/") for existing in types_by_path
        ):
            raise LocalASRError("The pinned local transcription runtime archive is invalid.")
        validated.append((member, member_path))

    if binary_member is None or binary_member.size <= 0 or not binary_member.mode & 0o111:
        raise LocalASRError("The pinned local transcription runtime archive is invalid.")
    return validated, expected_paths, binary_member


def _runtime_tree_matches(
    archive: tarfile.TarFile,
    runtime_directory: Path,
    members: list[tuple[tarfile.TarInfo, PurePosixPath]],
    expected_paths: set[str],
) -> bool:
    if runtime_directory.is_symlink() or not runtime_directory.is_dir():
        return False

    actual_paths: set[str] = set()
    for parent, directory_names, file_names in os.walk(runtime_directory, followlinks=False):
        parent_path = Path(parent)
        for name in directory_names:
            path = parent_path / name
            if not stat.S_ISDIR(path.lstat().st_mode):
                return False
            actual_paths.add(path.relative_to(runtime_directory).as_posix())
        for name in file_names:
            path = parent_path / name
            if not stat.S_ISREG(path.lstat().st_mode):
                return False
            actual_paths.add(path.relative_to(runtime_directory).as_posix())
    if actual_paths != expected_paths:
        return False

    for member, member_path in members:
        if member.isdir():
            continue
        path = runtime_directory.joinpath(*member_path.parts)
        actual_hash = _sha256_file(path, maximum_bytes=RUNTIME_MEMBER_MAX_BYTES)
        source = archive.extractfile(member)
        if actual_hash is None or source is None:
            return False
        digest = hashlib.sha256()
        total_bytes = 0
        with source:
            while chunk := source.read(_CHUNK_BYTES):
                digest.update(chunk)
                total_bytes += len(chunk)
        if total_bytes != member.size or digest.hexdigest() != actual_hash:
            return False

    binary_path = runtime_directory / RUNTIME_MEMBER
    return bool(binary_path.stat().st_mode & 0o111)


def _extract_runtime(archive_path: Path, cache_root: Path) -> Path:
    runtime_directory = cache_root / RUNTIME_DIRECTORY_NAME
    staging_directory: Path | None = None
    try:
        with tarfile.open(archive_path, mode="r:gz") as archive:
            members, expected_paths, _binary_member = _runtime_members(archive)
            if runtime_directory.exists() or runtime_directory.is_symlink():
                if not _runtime_tree_matches(
                    archive,
                    runtime_directory,
                    members,
                    expected_paths,
                ):
                    raise LocalASRError(
                        "The cached local transcription runtime failed integrity verification."
                    )
                return runtime_directory

            staging_directory = Path(
                tempfile.mkdtemp(prefix=".crispasr-runtime-stage-", dir=cache_root)
            )
            os.chmod(staging_directory, 0o700)
            for member, relative_path in members:
                if not member.isdir():
                    continue
                directory_path = staging_directory.joinpath(*relative_path.parts)
                directory_path.mkdir(parents=True, mode=0o700, exist_ok=True)

            for member, relative_path in members:
                if member.isdir():
                    continue
                target_path = staging_directory.joinpath(*relative_path.parts)
                target_path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
                source = archive.extractfile(member)
                if source is None:
                    raise LocalASRError(
                        "The pinned local transcription runtime archive is invalid."
                    )
                total_bytes = 0
                with source, target_path.open("xb") as target:
                    while chunk := source.read(_CHUNK_BYTES):
                        total_bytes += len(chunk)
                        if total_bytes > RUNTIME_MEMBER_MAX_BYTES:
                            raise LocalASRError(
                                "The pinned local transcription runtime archive is invalid."
                            )
                        target.write(chunk)
                    if total_bytes != member.size:
                        raise LocalASRError(
                            "The pinned local transcription runtime archive is invalid."
                        )
                    target.flush()
                    os.fsync(target.fileno())
                os.chmod(target_path, 0o700 if member.mode & 0o111 else 0o600)

        os.replace(staging_directory, runtime_directory)
        staging_directory = None
        directory_descriptor = os.open(cache_root, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
        try:
            os.fsync(directory_descriptor)
        finally:
            os.close(directory_descriptor)
        return runtime_directory
    except LocalASRError:
        raise
    except Exception:
        raise LocalASRError("The pinned local transcription runtime archive is invalid.") from None
    finally:
        if staging_directory is not None:
            shutil.rmtree(staging_directory, ignore_errors=True)


def _ensure_assets(media_root: Path) -> tuple[Path, Path, Path]:
    _require_supported_host()
    cache_root = media_root / ".asr-cache"
    try:
        cache_root.parent.mkdir(parents=True, exist_ok=True)
        if cache_root.is_symlink():
            raise LocalASRError("The local transcription cache is unavailable.")
        cache_root.mkdir(mode=0o700, exist_ok=True)
        if not cache_root.is_dir():
            raise LocalASRError("The local transcription cache is unavailable.")
        cache_root.chmod(0o700)
    except LocalASRError:
        raise
    except OSError:
        raise LocalASRError("The local transcription cache is unavailable.") from None

    runtime_archive = cache_root / "crispasr-v0.8.37-linux-x86_64.tar.gz"
    model_path = cache_root / MODEL_NAME
    with _setup_lock(cache_root):
        _ensure_artifact(
            url=RUNTIME_URL,
            destination=runtime_archive,
            expected_sha256=RUNTIME_SHA256,
            maximum_bytes=RUNTIME_MAX_BYTES,
        )
        _ensure_artifact(
            url=MODEL_URL,
            destination=model_path,
            expected_sha256=MODEL_SHA256,
            maximum_bytes=MODEL_MAX_BYTES,
        )
        runtime_directory = _extract_runtime(runtime_archive, cache_root)

    return cache_root, runtime_directory, model_path


def _validate_audio_path(audio_path: Path) -> Path:
    try:
        resolved = audio_path.resolve(strict=True)
        if not resolved.is_file() or not os.access(resolved, os.R_OK):
            raise LocalASRError("The audio file is unavailable for local transcription.")
        return resolved
    except LocalASRError:
        raise
    except OSError:
        raise LocalASRError("The audio file is unavailable for local transcription.") from None


async def _read_transcript(output_path: Path) -> str:
    try:
        file_stat = await asyncio.to_thread(output_path.lstat)
        if not stat.S_ISREG(file_stat.st_mode) or file_stat.st_size <= 0:
            raise LocalASRError("Local transcription returned no usable text.")
        if file_stat.st_size > MAX_JSON_BYTES:
            raise LocalASRError("Local transcription returned too much output to process safely.")
        raw_json = await asyncio.to_thread(output_path.read_bytes)
        payload = json.loads(raw_json)
    except LocalASRError:
        raise
    except Exception:
        raise LocalASRError("Local transcription returned invalid output.") from None

    segments = payload.get("transcription") if isinstance(payload, dict) else None
    if not isinstance(segments, list):
        raise LocalASRError("Local transcription returned invalid output.")

    parts: list[str] = []
    total_chars = 0
    for segment in segments:
        if not isinstance(segment, dict):
            continue
        text = segment.get("text")
        if not isinstance(text, str):
            continue
        text = text.strip()
        if not text:
            continue
        total_chars += len(text)
        if total_chars > MAX_TRANSCRIPT_CHARS:
            raise LocalASRError("Local transcription returned too much text to process safely.")
        parts.append(text)

    result = " ".join(parts).strip()
    if not result:
        raise LocalASRError("Local transcription returned no usable text.")
    return result


def _subprocess_environment(
    *,
    work_dir: Path,
    cache_root: Path,
    runtime_library_directory: Path | None = None,
) -> dict[str, str]:
    environment = {
        "PATH": os.environ.get("PATH", os.defpath),
        "HOME": str(cache_root),
        "CRISPASR_CACHE_DIR": str(cache_root),
        "CRISPASR_PARAKEET_STREAM_THRESHOLD": "120",
        "TMPDIR": str(work_dir),
    }
    if runtime_library_directory is not None:
        library_path = os.environ.get("LD_LIBRARY_PATH", "")
        environment["LD_LIBRARY_PATH"] = os.pathsep.join(
            path for path in (str(runtime_library_directory), library_path) if path
        )
    return environment


async def _run_bounded_process(
    arguments: list[str],
    *,
    work_dir: Path,
    environment: dict[str, str],
    timeout_message: str,
    failure_message: str,
) -> None:
    process: asyncio.subprocess.Process | None = None
    try:
        process = await asyncio.create_subprocess_exec(
            *arguments,
            cwd=work_dir,
            env=environment,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
        )
        await asyncio.wait_for(process.wait(), timeout=SUBPROCESS_TIMEOUT_SECONDS)
    except TimeoutError:
        if process is not None and process.returncode is None:
            process.kill()
            await process.wait()
        raise LocalASRError(timeout_message) from None
    except asyncio.CancelledError:
        if process is not None and process.returncode is None:
            process.kill()
            await process.wait()
        raise
    except Exception:
        if process is not None and process.returncode is None:
            process.kill()
            await process.wait()
        raise LocalASRError(failure_message) from None

    if process.returncode != 0:
        raise LocalASRError(failure_message)


async def _run_ffmpeg(
    *,
    audio_path: Path,
    output_path: Path,
    work_dir: Path,
    cache_root: Path,
) -> None:
    await _run_bounded_process(
        [
            "ffmpeg",
            "-nostdin",
            "-hide_banner",
            "-loglevel",
            "error",
            "-i",
            str(audio_path),
            "-vn",
            "-ac",
            "1",
            "-ar",
            "16000",
            "-c:a",
            "pcm_s16le",
            str(output_path),
        ],
        work_dir=work_dir,
        environment=_subprocess_environment(work_dir=work_dir, cache_root=cache_root),
        timeout_message="Audio conversion exceeded its time limit.",
        failure_message="The audio could not be converted for local transcription.",
    )
    try:
        output_stat = await asyncio.to_thread(output_path.lstat)
        if not stat.S_ISREG(output_stat.st_mode) or output_stat.st_size <= 0:
            raise LocalASRError("Audio conversion did not produce usable audio.")
    except LocalASRError:
        raise
    except OSError:
        raise LocalASRError("Audio conversion did not produce usable audio.") from None


async def _run_cli(
    *,
    audio_path: Path,
    work_dir: Path,
    runtime_directory: Path,
    model_path: Path,
    cache_root: Path,
) -> str:
    binary_path = runtime_directory / RUNTIME_MEMBER
    output_base = work_dir / "transcription"
    output_path = output_base.with_suffix(".json")
    environment = _subprocess_environment(
        work_dir=work_dir,
        cache_root=cache_root,
        runtime_library_directory=binary_path.parent,
    )
    arguments = [
        str(binary_path),
        "--model",
        str(model_path),
        "--backend",
        "parakeet",
        "--gpu-backend",
        "cpu",
        "--lid-backend",
        "off",
        "--file",
        str(audio_path),
        "-oj",
        "-of",
        str(output_base),
        "-np",
    ]

    await _run_bounded_process(
        arguments,
        work_dir=work_dir,
        environment=environment,
        timeout_message="Local transcription exceeded its time limit.",
        failure_message="The local transcription runtime could not process the audio.",
    )
    return await _read_transcript(output_path)


async def transcribe_local(*, audio_path: Path, settings: Settings) -> str:
    """Transcribe one audio file with the pinned CPU-only local ASR runtime."""
    resolved_audio = _validate_audio_path(audio_path)
    try:
        cache_root, runtime_directory, model_path = await asyncio.to_thread(
            _ensure_assets,
            settings.media_root,
        )
    except LocalASRError:
        raise
    except Exception:
        raise LocalASRError("The local transcription runtime could not be prepared.") from None

    try:
        with tempfile.TemporaryDirectory(prefix="pandary-local-asr-") as temporary_directory:
            work_dir = Path(temporary_directory)
            converted_audio_path = work_dir / "normalized-audio.wav"
            await _run_ffmpeg(
                audio_path=resolved_audio,
                output_path=converted_audio_path,
                work_dir=work_dir,
                cache_root=cache_root,
            )
            return await _run_cli(
                audio_path=converted_audio_path,
                work_dir=work_dir,
                runtime_directory=runtime_directory,
                model_path=model_path,
                cache_root=cache_root,
            )
    except LocalASRError:
        raise
    except asyncio.CancelledError:
        raise
    except Exception:
        raise LocalASRError("Local transcription failed safely.") from None
