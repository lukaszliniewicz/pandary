from __future__ import annotations

import hashlib
import urllib.error
import urllib.request
from email.message import Message
from pathlib import Path
from typing import Any

import pytest

from siglip_embedding_server import downloads
from siglip_embedding_server.downloads import PinnedFile, ensure_model_files, verify_file
from siglip_embedding_server.errors import ModelFileError

CONTENT = b"pinned model bytes"
PIN = PinnedFile(sha256=hashlib.sha256(CONTENT).hexdigest(), size=len(CONTENT))


class FakeResponse:
    def __init__(
        self, data: bytes, *, status: int = 200, headers: dict[str, str] | None = None
    ) -> None:
        self._chunks = [data] if data else []
        self.status = status
        self.headers = headers or {}

    def read(self, _size: int = -1) -> bytes:
        if not self._chunks:
            return b""
        return self._chunks.pop(0)

    def __enter__(self) -> FakeResponse:
        return self

    def __exit__(self, *_exc: object) -> None:
        return None


class FailingResponse(FakeResponse):
    def read(self, _size: int = -1) -> bytes:
        raise OSError("connection reset by peer")


def content_range(start: int) -> dict[str, str]:
    return {"Content-Range": f"bytes {start}-{len(CONTENT) - 1}/{len(CONTENT)}"}


def request_headers(request: Any) -> dict[str, str]:
    return {key.lower(): value for key, value in request.header_items()}


@pytest.fixture(autouse=True)
def pinned(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(downloads, "PINNED_FILES", {"weights.bin": PIN})
    monkeypatch.setattr(downloads, "file_url", lambda path: f"https://example.invalid/{path}")
    monkeypatch.setattr("time.sleep", lambda _seconds: None)


def test_verify_file_accepts_match(tmp_path: Path) -> None:
    target = tmp_path / "weights.bin"
    target.write_bytes(CONTENT)
    verify_file(target, PIN)


def test_verify_file_rejects_size(tmp_path: Path) -> None:
    target = tmp_path / "weights.bin"
    target.write_bytes(CONTENT + b"extra")
    with pytest.raises(ModelFileError, match="bytes"):
        verify_file(target, PIN)


def test_verify_file_rejects_hash(tmp_path: Path) -> None:
    target = tmp_path / "weights.bin"
    target.write_bytes(b"x" * len(CONTENT))
    with pytest.raises(ModelFileError, match="SHA-256"):
        verify_file(target, PIN)


def test_ensure_downloads_missing_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[str, Path]] = []

    def fake_download(url: str, destination: Path) -> None:
        calls.append((url, destination))
        destination.write_bytes(CONTENT)

    monkeypatch.setattr(downloads, "_download_file", fake_download)
    ensure_model_files(tmp_path, allow_download=True)
    assert (tmp_path / "weights.bin").read_bytes() == CONTENT
    assert not (tmp_path / "weights.bin.part").exists()
    assert calls == [("https://example.invalid/weights.bin", tmp_path / "weights.bin.part")]


def test_ensure_reuses_verified_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "weights.bin").write_bytes(CONTENT)

    def fail_download(url: str, destination: Path) -> None:
        raise AssertionError("download must not be called")

    monkeypatch.setattr(downloads, "_download_file", fail_download)
    ensure_model_files(tmp_path, allow_download=True)


def test_download_resumes_partial_file_with_range(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    partial = tmp_path / "weights.bin.part"
    partial.write_bytes(CONTENT[:7])
    requests: list[dict[str, str]] = []

    def fake_urlopen(request: Any, timeout: float = 60) -> FakeResponse:
        del timeout
        headers = request_headers(request)
        requests.append(headers)
        assert headers.get("range") == "bytes=7-"
        return FakeResponse(CONTENT[7:], status=206, headers=content_range(7))

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    ensure_model_files(tmp_path, allow_download=True)
    assert (tmp_path / "weights.bin").read_bytes() == CONTENT
    assert not partial.exists()
    assert requests == [{"range": "bytes=7-", "user-agent": "pandary-siglip-embedding-server"}]


def test_download_retries_and_resumes_after_transient_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    partial = tmp_path / "weights.bin.part"
    partial.write_bytes(CONTENT[:5])
    requests: list[dict[str, str]] = []

    def fake_urlopen(request: Any, timeout: float = 60) -> FakeResponse:
        del timeout
        headers = request_headers(request)
        requests.append(headers)
        if len(requests) == 1:
            raise urllib.error.URLError("temporary network failure")
        return FakeResponse(CONTENT[5:], status=206, headers=content_range(5))

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    ensure_model_files(tmp_path, allow_download=True)
    assert (tmp_path / "weights.bin").read_bytes() == CONTENT
    assert len(requests) == 2
    assert requests[0].get("range") == "bytes=5-"
    assert requests[1].get("range") == "bytes=5-"


def test_download_keeps_partial_file_on_network_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    partial = tmp_path / "weights.bin.part"
    partial.write_bytes(CONTENT[:5])
    attempts = 0

    def fake_urlopen(request: Any, timeout: float = 60) -> FakeResponse:
        del timeout
        nonlocal attempts
        attempts += 1
        assert request_headers(request).get("range") == "bytes=5-"
        return FailingResponse(b"", status=206, headers=content_range(5))

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    with pytest.raises(ModelFileError, match="Could not download"):
        ensure_model_files(tmp_path, allow_download=True)
    assert attempts > 1
    assert partial.read_bytes() == CONTENT[:5]
    assert not (tmp_path / "weights.bin").exists()


def test_download_restarts_when_server_ignores_range(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    partial = tmp_path / "weights.bin.part"
    partial.write_bytes(CONTENT[:5])
    requests: list[dict[str, str]] = []

    def fake_urlopen(request: Any, timeout: float = 60) -> FakeResponse:
        del timeout
        requests.append(request_headers(request))
        return FakeResponse(CONTENT, status=200)

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    ensure_model_files(tmp_path, allow_download=True)
    assert (tmp_path / "weights.bin").read_bytes() == CONTENT
    assert len(requests) == 1
    assert requests[0].get("range") == "bytes=5-"


def test_download_restarts_when_206_content_range_mismatches(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    partial = tmp_path / "weights.bin.part"
    partial.write_bytes(CONTENT[:5])
    requests: list[dict[str, str]] = []

    def fake_urlopen(request: Any, timeout: float = 60) -> FakeResponse:
        del timeout
        headers = request_headers(request)
        requests.append(headers)
        if len(requests) == 1:
            assert headers.get("range") == "bytes=5-"
            return FakeResponse(
                CONTENT[4:],
                status=206,
                headers={"Content-Range": f"bytes 4-{len(CONTENT) - 1}/{len(CONTENT)}"},
            )
        assert "range" not in headers
        return FakeResponse(CONTENT, status=200)

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    ensure_model_files(tmp_path, allow_download=True)
    assert (tmp_path / "weights.bin").read_bytes() == CONTENT
    assert len(requests) == 2


def test_download_complete_partial_416_goes_to_verification(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    partial = tmp_path / "weights.bin.part"
    partial.write_bytes(CONTENT)
    requests: list[dict[str, str]] = []

    def fake_urlopen(request: Any, timeout: float = 60) -> FakeResponse:
        del timeout
        requests.append(request_headers(request))
        raise urllib.error.HTTPError(
            "https://example.invalid/weights.bin", 416, "range not satisfiable", Message(), None
        )

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    ensure_model_files(tmp_path, allow_download=True)
    assert (tmp_path / "weights.bin").read_bytes() == CONTENT
    assert not partial.exists()
    assert len(requests) == 1
    assert requests[0].get("range") == f"bytes={len(CONTENT)}-"


def test_download_incomplete_partial_416_restarts_fresh(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    partial = tmp_path / "weights.bin.part"
    partial.write_bytes(CONTENT[:5])
    requests: list[dict[str, str]] = []

    def fake_urlopen(request: Any, timeout: float = 60) -> FakeResponse:
        del timeout
        headers = request_headers(request)
        requests.append(headers)
        if len(requests) == 1:
            assert headers.get("range") == "bytes=5-"
            raise urllib.error.HTTPError(
                "https://example.invalid/weights.bin", 416, "range not satisfiable", Message(), None
            )
        assert "range" not in headers
        return FakeResponse(CONTENT, status=200)

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    ensure_model_files(tmp_path, allow_download=True)
    assert (tmp_path / "weights.bin").read_bytes() == CONTENT
    assert len(requests) == 2


def test_ensure_offline_missing_file(tmp_path: Path) -> None:
    with pytest.raises(ModelFileError, match="downloads are disabled"):
        ensure_model_files(tmp_path, allow_download=False)


def test_ensure_fails_closed_on_existing_mismatch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "weights.bin").write_bytes(b"wrong")

    def fail_download(url: str, destination: Path) -> None:
        raise AssertionError("download must not be called for a mismatched file")

    monkeypatch.setattr(downloads, "_download_file", fail_download)
    with pytest.raises(ModelFileError):
        ensure_model_files(tmp_path, allow_download=True)


def test_ensure_discards_unverified_download(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def bad_download(url: str, destination: Path) -> None:
        destination.write_bytes(b"wrong")

    monkeypatch.setattr(downloads, "_download_file", bad_download)
    with pytest.raises(ModelFileError):
        ensure_model_files(tmp_path, allow_download=True)
    assert not (tmp_path / "weights.bin").exists()
    assert not (tmp_path / "weights.bin.part").exists()
