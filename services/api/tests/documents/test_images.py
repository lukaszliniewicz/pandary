"""Bounded document image normalization using generated in-memory fixtures."""

from __future__ import annotations

import asyncio
import random
import threading
from io import BytesIO

import pytest
import pyvips
from PIL import Image, ImageCms, PngImagePlugin

from pandary.documents import images
from pandary.media.image_derivatives import encoding


def _png_image(*, width: int = 24, height: int = 18, color: str = "navy") -> bytes:
    buffer = BytesIO()
    Image.new("RGB", (width, height), color).save(buffer, format="PNG")
    return buffer.getvalue()


def test_jpeg_exif_orientation_srgb_quality_and_metadata_stripping() -> None:
    source = BytesIO()
    exif = Image.Exif()
    exif[274] = 6
    exif[270] = "private document image annotation"
    image = Image.new("RGB", (40, 20), (40, 100, 160))
    image.save(
        source,
        format="JPEG",
        quality=92,
        exif=exif,
        icc_profile=ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes(),
    )

    output, mime_type = images.render_document_image(source.getvalue(), "image/jpeg")

    decoded = Image.open(BytesIO(output))
    assert mime_type == "image/jpeg"
    assert decoded.format == "JPEG"
    assert decoded.size == (20, 40)
    assert not decoded.getexif()
    assert "icc_profile" not in decoded.info
    assert "xmp" not in decoded.info
    assert b"private document image annotation" not in output
    assert "libvips=8.18.7" in images.IMAGE_RECIPE
    assert "autorot=exif" in images.IMAGE_RECIPE
    assert "jpeg=q95" in images.IMAGE_RECIPE


def test_png_is_lossless_metadata_free_and_alpha_is_flattened_to_white() -> None:
    source = BytesIO()
    image = Image.new("RGBA", (16, 12), (255, 0, 0, 128))
    image.putpixel((0, 0), (12, 80, 150, 0))
    metadata = PngImagePlugin.PngInfo()
    metadata.add_text("PrivateNote", "private png annotation")
    exif = Image.Exif()
    exif[270] = "private exif annotation"
    image.save(
        source,
        format="PNG",
        pnginfo=metadata,
        exif=exif,
        icc_profile=ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes(),
    )

    output, mime_type = images.render_document_image(source.getvalue(), "image/png")

    decoded = Image.open(BytesIO(output))
    assert mime_type == "image/png"
    assert decoded.format == "PNG"
    assert decoded.mode == "RGB"
    assert decoded.getpixel((0, 0)) == (255, 255, 255)
    blended = decoded.getpixel((8, 6))
    assert isinstance(blended, tuple) and len(blended) == 3
    assert all(
        abs(actual - expected) <= 1
        for actual, expected in zip(blended, (255, 127, 127), strict=True)
    )
    assert not decoded.getexif()
    assert "icc_profile" not in decoded.info
    assert "PrivateNote" not in decoded.info
    assert "private document image annotation" not in output.decode("latin-1")
    assert "private png annotation" not in output.decode("latin-1")
    assert "private exif annotation" not in output.decode("latin-1")


@pytest.mark.parametrize(
    ("mime_type", "compression", "expected_brand"),
    [
        ("image/heic", "hevc", {b"heic", b"heix", b"hevc", b"hevx"}),
        ("image/avif", "av1", {b"avif", b"avis"}),
    ],
)
def test_native_heif_and_avif_inputs_round_trip_when_encoders_are_available(
    mime_type: str,
    compression: str,
    expected_brand: set[bytes],
) -> None:
    vips = encoding.native_encoder()
    image = (
        vips.Image.black(20, 14, bands=3)
        .new_from_image([45, 105, 175])
        .cast("uchar")
        .copy(interpretation="srgb")
    )
    if not hasattr(image, "heifsave_buffer"):
        pytest.skip(f"Native {compression} encoder operation is unavailable")
    try:
        source = image.heifsave_buffer(compression=compression, Q=90, keep="none")
    except pyvips.Error as error:
        message = str(error).casefold()
        missing_encoder = any(
            marker in message
            for marker in ("unsupported compression", "no such operation", "no encoder")
        )
        if missing_encoder:
            pytest.skip(f"Native {compression} encoder is unavailable")
        raise

    assert source[4:8] == b"ftyp"
    assert source[8:12] in expected_brand
    output, output_mime = images.render_document_image(source, mime_type)
    decoded = Image.open(BytesIO(output))
    assert output_mime == "image/jpeg"
    assert decoded.format == "JPEG"
    assert decoded.size == (20, 14)


def test_rejects_corrupt_unsupported_oversized_multipage_and_over_pixel_limit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with pytest.raises(ValueError, match="could not be rendered") as corrupt:
        images.render_document_image(b"private malformed image bytes", "image/jpeg")
    assert str(corrupt.value) == "Document image could not be rendered"
    assert corrupt.value.__cause__ is None
    assert "private malformed" not in str(corrupt.value)
    with pytest.raises(ValueError, match="Unsupported document image type"):
        images.render_document_image(_png_image(), "application/pdf")

    png = _png_image(width=20, height=12)
    monkeypatch.setattr(images, "MAX_SOURCE_BYTES", len(png) - 1)
    with pytest.raises(ValueError, match="source exceeds byte limit"):
        images.render_document_image(png, "image/png")
    monkeypatch.setattr(images, "MAX_SOURCE_BYTES", 64 * 1024 * 1024)
    monkeypatch.setattr(images, "MAX_SOURCE_PIXELS", 239)
    with pytest.raises(ValueError, match="exceeds pixel limit"):
        images.render_document_image(png, "image/png")

    first = Image.new("RGB", (12, 10), "red")
    second = Image.new("RGB", (12, 10), "blue")
    animated = BytesIO()
    first.save(
        animated,
        format="WEBP",
        save_all=True,
        append_images=[second],
        duration=100,
        loop=0,
    )
    with pytest.raises(ValueError, match="exactly one page"):
        images.render_document_image(animated.getvalue(), "image/webp")


def test_encoded_output_limit_is_enforced_during_native_write(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pixels = random.Random(9234).randbytes(64 * 64 * 3)
    source = BytesIO()
    Image.frombytes("RGB", (64, 64), pixels).save(source, format="PNG")
    monkeypatch.setattr(images, "MAX_OUTPUT_BYTES", 128)

    with pytest.raises(ValueError, match="output exceeds byte limit"):
        images.render_document_image(source.getvalue(), "image/png")


def test_runtime_libvips_version_must_match_the_frozen_recipe(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(images, "native_version", lambda: "8.18.6")
    with pytest.raises(ValueError, match="version differs from document recipe"):
        images.render_document_image(_png_image(), "image/png")


@pytest.mark.asyncio
async def test_cancelled_thread_caller_does_not_release_native_render_bound(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    first_started = threading.Event()
    second_started = threading.Event()
    release_first = threading.Event()

    def blocked_render(raw: bytes, mime_type: str) -> tuple[bytes, str]:
        if raw == b"first":
            first_started.set()
            if not release_first.wait(3):
                raise AssertionError("Test did not release the first native render")
        else:
            second_started.set()
        return raw, mime_type

    monkeypatch.setattr(images, "_render_native", blocked_render)
    first = asyncio.create_task(
        asyncio.to_thread(images.render_document_image, b"first", "image/png")
    )
    second: asyncio.Task[tuple[bytes, str]] | None = None
    try:
        assert await asyncio.to_thread(first_started.wait, 2)
        first.cancel()
        with pytest.raises(asyncio.CancelledError):
            await first

        second = asyncio.create_task(
            asyncio.to_thread(images.render_document_image, b"second", "image/png")
        )
        assert not await asyncio.to_thread(second_started.wait, 0.1)
    finally:
        release_first.set()
        if second is not None:
            assert await asyncio.wait_for(second, 2) == (b"second", "image/png")
    assert second_started.is_set()
