import hashlib
from pathlib import Path

import pytest
from fastapi import HTTPException
from PIL import Image

from pandary.api.media import _verified_crop_source_dimensions, media_signature_matches


@pytest.mark.parametrize(
    ("mime_type", "header"),
    [
        ("image/jpeg", b"\xff\xd8\xff\xe0payload"),
        ("image/png", b"\x89PNG\r\n\x1a\npayload"),
        ("image/webp", b"RIFF1234WEBPpayload"),
        ("image/avif", b"1234ftypavifpayload"),
        ("audio/ogg", b"OggSpayload"),
        ("audio/flac", b"fLaCpayload"),
        ("application/pdf", b"%PDF-1.7 payload"),
        ("text/plain", b"garage notes"),
    ],
)
def test_supported_media_signatures(mime_type: str, header: bytes) -> None:
    assert media_signature_matches(mime_type, header)


def test_active_or_mismatched_content_is_rejected() -> None:
    assert not media_signature_matches("image/jpeg", b"<svg><script>")
    assert not media_signature_matches("text/plain", b"plain\x00binary")
    assert not media_signature_matches("image/png", b"\xff\xd8\xffjpeg")


@pytest.mark.asyncio
async def test_crop_source_verification_reads_only_exact_supported_image_bytes(
    tmp_path: Path,
) -> None:
    source = tmp_path / "source.png"
    Image.new("RGB", (16, 10), "purple").save(source, format="PNG")
    source_sha256 = hashlib.sha256(source.read_bytes()).hexdigest()

    assert await _verified_crop_source_dimensions(
        media_root=tmp_path,
        storage_key="source.png",
        mime_type="image/png",
        sha256=source_sha256,
    ) == (16, 10)

    Image.new("RGB", (16, 10), "white").save(source, format="PNG")
    with pytest.raises(HTTPException) as tampered:
        await _verified_crop_source_dimensions(
            media_root=tmp_path,
            storage_key="source.png",
            mime_type="image/png",
            sha256=source_sha256,
        )
    assert tampered.value.status_code == 422

    corrupt_bytes = b"not a valid image"
    source.write_bytes(corrupt_bytes)
    with pytest.raises(HTTPException) as corrupt:
        await _verified_crop_source_dimensions(
            media_root=tmp_path,
            storage_key="source.png",
            mime_type="image/png",
            sha256=hashlib.sha256(corrupt_bytes).hexdigest(),
        )
    assert corrupt.value.status_code == 422

    with pytest.raises(HTTPException) as missing:
        await _verified_crop_source_dimensions(
            media_root=tmp_path,
            storage_key="missing.png",
            mime_type="image/png",
            sha256=source_sha256,
        )
    assert missing.value.status_code == 503

    with pytest.raises(HTTPException) as non_image:
        await _verified_crop_source_dimensions(
            media_root=tmp_path,
            storage_key="missing.ogg",
            mime_type="audio/ogg",
            sha256=source_sha256,
        )
    assert non_image.value.status_code == 422
