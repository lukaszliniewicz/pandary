"""Actual encoder acceptance on generated, non-private image fixtures."""

import asyncio
import threading
from io import BytesIO

import pytest
from PIL import Image, ImageCms

from pandary.config import Settings
from pandary.media.image_derivatives import encoding
from pandary.media.image_derivatives.profiles import ImageProfile, profile_for


def _profile(edge: int = 3000) -> ImageProfile:
    return profile_for(
        "preview", Settings(image_preview_long_edge=edge), version=encoding.native_version()
    )


def test_webp_orientation_colour_metadata_alpha_and_no_upscale() -> None:
    image = Image.new("RGB", (800, 1200), (20, 80, 120))
    exif = Image.Exif()
    exif[274] = 6
    exif[270] = "Private source annotation"
    source = BytesIO()
    image.save(
        source,
        format="JPEG",
        exif=exif,
        icc_profile=ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes(),
    )
    result = encoding.render_webp(source.getvalue(), profile=_profile(600))
    decoded = Image.open(BytesIO(result.content))
    assert decoded.format == "WEBP"
    assert (result.width, result.height) == decoded.size == (600, 400)
    assert not decoded.getexif() and "icc_profile" not in decoded.info and "xmp" not in decoded.info
    pixel = decoded.convert("RGB").getpixel((100, 100))
    assert all(
        abs(actual - expected) < 12 for actual, expected in zip(pixel, (20, 80, 120), strict=True)
    )
    assert b"Private source annotation" not in result.content

    transparent = BytesIO()
    Image.new("RGBA", (20, 30), (60, 100, 140, 128)).save(transparent, format="PNG")
    small = encoding.render_webp(transparent.getvalue(), profile=_profile())
    assert (small.width, small.height) == (20, 30)
    assert Image.open(BytesIO(small.content)).getpixel((10, 10))[3] == 128


def test_corrupt_multipage_and_pixel_limits(monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(encoding.ImageDerivativeError):
        encoding.render_webp(b"not an image", profile=_profile())
    animated = BytesIO()
    Image.new("RGB", (20, 30), "red").save(
        animated, format="GIF", save_all=True, append_images=[Image.new("RGB", (20, 30), "blue")]
    )
    with pytest.raises(encoding.ImageDerivativeError, match="multipage"):
        encoding.render_webp(animated.getvalue(), profile=_profile())
    source = BytesIO()
    Image.new("RGB", (20, 30)).save(source, format="PNG")
    monkeypatch.setattr(encoding, "MAX_SOURCE_PIXELS", 500)
    with pytest.raises(encoding.ImageDerivativeError, match="pixel limit"):
        encoding.render_webp(source.getvalue(), profile=_profile())


def test_profile_rejects_codec_drift_and_preview_equals_model() -> None:
    settings = Settings()
    version = encoding.native_version()
    preview = profile_for("preview", settings, version=version)
    assert preview == profile_for("model", settings, version=version)
    assert preview != profile_for("thumbnail", settings, version=version)
    profile = ImageProfile.from_snapshot({**preview.snapshot(), "libvips_version": "0.0.0"})
    with pytest.raises(encoding.ImageEncoderUnavailable, match="version"):
        encoding.render_webp(b"anything", profile=profile)


@pytest.mark.asyncio
async def test_cancelling_a_caller_keeps_the_actual_encoder_concurrency_bound(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    first_started, second_started, release = (threading.Event() for _ in range(3))

    def blocking_render(source: bytes, *, profile: ImageProfile) -> encoding.EncodedImage:
        if source == b"first":
            first_started.set()
            if not release.wait(3):
                raise AssertionError("Test did not release the first encoder")
        else:
            second_started.set()
        return encoding.EncodedImage(source, 1, 1)

    profile = _profile()
    monkeypatch.setattr(encoding, "render_webp", blocking_render)
    first = asyncio.create_task(encoding.async_render_webp(b"first", profile=profile))
    second = None
    try:
        assert await asyncio.to_thread(first_started.wait, 2)
        first.cancel()
        with pytest.raises(asyncio.CancelledError):
            await first
        second = asyncio.create_task(encoding.async_render_webp(b"second", profile=profile))
        assert not await asyncio.to_thread(second_started.wait, 0.1)
    finally:
        release.set()
        if second is not None:
            result = await asyncio.wait_for(second, 2)
            assert result.content == b"second" and second_started.is_set()
