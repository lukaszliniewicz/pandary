"""Client-side, bounded upload helper for MCP clients with local file access."""

from __future__ import annotations

import hashlib
import json
from collections.abc import AsyncIterator
from pathlib import Path as LocalPath
from typing import Any
from uuid import NAMESPACE_URL, UUID, uuid5

import anyio
import httpx

from pandary.mcp_auth.configuration import _api_base
from pandary.mcp_errors import safe_api_error

MAX_UPLOAD_FILE_BYTES = 64 * 1024 * 1024
MAX_UPLOAD_RESPONSE_BYTES = 64 * 1024
UPLOAD_CHUNK_BYTES = 1024 * 1024


def sniff_mime_type(header: bytes) -> str:
    """Identify supported upload media from its signature, never its filename."""
    if header.startswith(b"%PDF-"):
        return "application/pdf"
    if header.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if header.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if header.startswith(b"RIFF") and header[8:12] == b"WEBP":
        return "image/webp"
    if len(header) >= 12 and header[4:8] == b"ftyp":
        brand = header[8:12]
        if brand in {b"avif", b"avis"}:
            return "image/avif"
        if brand in {b"heic", b"heix", b"hevc", b"hevx"}:
            return "image/heic"
        if brand in {b"mif1", b"msf1"}:
            return "image/heif"
        if brand in {b"M4A ", b"mp42", b"isom"}:
            return "audio/mp4"
        if brand in {b"3gp4", b"3gp5", b"3gp6"}:
            return "audio/3gpp"
    if header.startswith(b"RIFF") and header[8:12] == b"WAVE":
        return "audio/wav"
    if header.startswith(b"OggS"):
        return "audio/ogg"
    if header.startswith(b"fLaC"):
        return "audio/flac"
    if header.startswith(b"ID3") or (
        len(header) >= 2 and header[0] == 0xFF and header[1] & 0xE0 == 0xE0
    ):
        return "audio/mpeg"
    if header.startswith(b"\x1a\x45\xdf\xa3"):
        return "audio/webm"
    if b"\x00" not in header:
        try:
            header.decode("utf-8")
        except UnicodeDecodeError:
            pass
        else:
            return "text/plain"
    raise ValueError("Local file type is not recognized as supported Pandary media")


async def _bounded_response(response: httpx.Response) -> bytes:
    content_length = response.headers.get("content-length")
    if (
        content_length is not None
        and content_length.isdecimal()
        and int(content_length) > MAX_UPLOAD_RESPONSE_BYTES
    ):
        raise RuntimeError("Pandary API response exceeds the upload helper limit")
    body = bytearray()
    async for chunk in response.aiter_bytes(chunk_size=8192):
        if len(body) + len(chunk) > MAX_UPLOAD_RESPONSE_BYTES:
            raise RuntimeError("Pandary API response exceeds the upload helper limit")
        body.extend(chunk)
    return bytes(body)


async def _request_json(
    client: httpx.AsyncClient,
    method: str,
    url: str,
    *,
    bearer: str,
    json_body: dict[str, Any] | None = None,
    content: Any = None,
    content_type: str | None = None,
    content_length: int | None = None,
) -> dict[str, Any]:
    headers = {"Authorization": f"Bearer {bearer}"}
    if content_type is not None:
        headers["Content-Type"] = content_type
    if content_length is not None:
        headers["Content-Length"] = str(content_length)
    try:
        async with client.stream(
            method,
            url,
            json=json_body,
            content=content,
            headers=headers,
            follow_redirects=False,
        ) as response:
            if 300 <= response.status_code < 400:
                raise RuntimeError("Pandary API redirected the upload request")
            body = await _bounded_response(response)
            if response.status_code >= 400:
                raise RuntimeError(safe_api_error(response.status_code, body))
            try:
                parsed = json.loads(body)
            except (ValueError, UnicodeError) as error:
                raise RuntimeError("Pandary API returned invalid upload JSON") from error
            if not isinstance(parsed, dict) or not all(isinstance(key, str) for key in parsed):
                raise RuntimeError("Pandary API returned an unexpected upload response")
            return parsed
    except httpx.RequestError as error:
        raise RuntimeError("Pandary API connection failed during upload") from error


async def upload_file(
    client: httpx.AsyncClient,
    api_base: str,
    bearer: str,
    local_path: LocalPath,
    upload_id: UUID | None = None,
) -> UUID:
    """Upload one local file, returning the server upload-session UUID.

    The optional UUID is the stable client upload ID. If omitted, one is derived
    from the immutable file manifest so retrying the same file replays the same
    session. The helper reads only the supplied local path and never accepts a
    server-side path or URL from the file.
    """
    if not bearer or bearer != bearer.strip() or any(char.isspace() for char in bearer):
        raise ValueError("A valid bearer token is required")
    base = _api_base(api_base)
    path = anyio.Path(local_path)
    try:
        before = await path.stat()
    except OSError as error:
        raise ValueError("Local upload file is unavailable") from error
    if not await path.is_file() or before.st_size > MAX_UPLOAD_FILE_BYTES:
        raise ValueError("Local upload file must be a regular file no larger than 64 MiB")

    digest = hashlib.sha256()
    header = b""
    byte_size = 0
    try:
        async with await path.open("rb") as source:
            header = await source.read(8192)
            digest.update(header)
            byte_size = len(header)
            while chunk := await source.read(UPLOAD_CHUNK_BYTES):
                byte_size += len(chunk)
                if byte_size > MAX_UPLOAD_FILE_BYTES:
                    raise ValueError("Local upload file exceeds the 64 MiB limit")
                digest.update(chunk)
    except OSError as error:
        raise ValueError("Local upload file could not be read") from error
    after_hash = await path.stat()
    if byte_size != before.st_size or (
        after_hash.st_size,
        after_hash.st_mtime_ns,
        after_hash.st_ino,
    ) != (before.st_size, before.st_mtime_ns, before.st_ino):
        raise ValueError("Local upload file changed while it was being hashed")

    mime_type = sniff_mime_type(header)
    sha256 = digest.hexdigest()
    client_upload_id = upload_id or uuid5(
        NAMESPACE_URL, f"pandary-upload:{sha256}:{byte_size}:{mime_type}"
    )
    manifest = {
        "client_upload_id": str(client_upload_id),
        "expected_sha256": sha256,
        "expected_size": byte_size,
        "mime_type": mime_type,
    }
    prepared = await _request_json(
        client,
        "POST",
        f"{base}/media/uploads",
        bearer=bearer,
        json_body=manifest,
    )
    try:
        session_id = UUID(prepared["id"])
    except (KeyError, TypeError, ValueError) as error:
        raise RuntimeError("Pandary API returned an invalid upload handle") from error
    if prepared.get("status") == "committed" and prepared.get("upload_url") is None:
        return session_id
    if prepared.get("upload_url") != f"/api/v1/media/uploads/{session_id}":
        raise RuntimeError("Pandary API returned an invalid upload path")

    streamed_digest = hashlib.sha256()

    async def file_chunks() -> AsyncIterator[bytes]:
        try:
            async with await path.open("rb") as source:
                while chunk := await source.read(UPLOAD_CHUNK_BYTES):
                    streamed_digest.update(chunk)
                    yield chunk
        except OSError as error:
            raise RuntimeError("Local upload file could not be read") from error

    await _request_json(
        client,
        "PUT",
        f"{base}/media/uploads/{session_id}",
        bearer=bearer,
        content=file_chunks(),
        content_type="application/octet-stream",
        content_length=byte_size,
    )
    final_stat = await path.stat()
    if streamed_digest.hexdigest() != sha256 or (
        final_stat.st_size,
        final_stat.st_mtime_ns,
        final_stat.st_ino,
    ) != (before.st_size, before.st_mtime_ns, before.st_ino):
        raise ValueError("Local upload file changed while it was being uploaded")
    return session_id
