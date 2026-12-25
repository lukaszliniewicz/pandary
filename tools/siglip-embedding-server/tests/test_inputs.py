from __future__ import annotations

import base64
import io

import pytest
from PIL import Image

from siglip_embedding_server.errors import RequestError
from siglip_embedding_server.inputs import (
    decode_data_url,
    decode_image,
    is_image_input,
    parse_inputs,
)

HEIC_BYTES = base64.b64decode(
    "AAAAHGZ0eXBoZWljAAAAAG1pZjFoZWljbWlhZgAAAXxtZXRhAAAAAAAAACFoZGxyAAAAAAAAAABwaWN0"
    "AAAAAAAAAAAAAAAAAAAAACJpbG9jAAAAAERAAAEAAQAAAAABoAABAAAAAAAAACQAAAAjaWluZgAAAAAAAQAAAB"
    "VpbmZlAgAAAAABAABodmMxAAAAAA5waXRtAAAAAAABAAAA/GlwcnAAAADcaXBjbwAAAHVodmNDAQNwAAAAkA"
    "AAAAAAHvAA/P34+AAADwNgAAEAGEABDAH//wNwAAADAJAAAAMAAAMAHroCQGEAAQApQgEBA3AAAAMAkAAAAw"
    "AAAwAeoCCBBZbqrprm4CGgwIAAAAyAAAADAIRiAAEABkQBwXPBiQAAABNjb2xybmNseAABAA0ABoAAAAAUaXNw"
    "ZQAAAAAAAABAAAAAQAAAAChjbGFwAAAAAgAAAAEAAAACAAAAAf///8IAAAAC////wgAAAAIAAAAQcGl4aQAAAA"
    "ADCAgIAAAAGGlwbWEAAAAAAAAAAQABBYECAwWEAAAALG1kYXQAAAAgKAGvBBISzOD46cJoP/Es0ct5P2irK+NJ"
    "n3exGJKp/6A="
)
AVIF_BYTES = base64.b64decode(
    "AAAAIGZ0eXBhdmlmAAAAAGF2aWZtaWYxbWlhZk1BMUIAAADrbWV0YQAAAAAAAAAhaGRscgAAAAAAAAAAcGljdA"
    "AAAAAAAAAAAAAAAAAAAAAOcGl0bQAAAAAAAQAAAB5pbG9jAAAAAEQAAAEAAQAAAAEAAAETAAAAFgAA"
    "AChpaW5mAAAAAAABAAAAGmluZmUCAAAAAAEAAGF2MDFDb2xvcgAAAABqaXBycAAAAEtpcGNvAAAAFGlzcGUA"
    "AAAAAAAAAgAAAAIAAAAQcGl4aQAAAAADCAgIAAAADGF2MUOBAAwAAAAAE2NvbHJuY2x4AAEADQAGgAAAABdp"
    "cG1hAAAAAAAAAAEAAQQBAoMEAAAAHm1kYXQSAAoFGAA2BCAyCx5AP///xAAAsBCA"
)
GIF_BYTES = base64.b64decode("R0lGODdhAgACAIEAAAoUHgAAAAAAAAAAACwAAAAAAgACAAAIBgABCAQQEAA7")


def data_url(data: bytes, mime: str = "image/png") -> str:
    return f"data:{mime};base64,{base64.b64encode(data).decode()}"


def png(width: int = 4, height: int = 3) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (width, height), (1, 2, 3)).save(buffer, format="PNG")
    return buffer.getvalue()


def test_is_image_input() -> None:
    assert is_image_input("data:image/png;base64,AAAA")
    assert not is_image_input("data:text/plain;base64,AAAA")
    assert not is_image_input("a photo of a mug")


def test_decode_data_url_returns_bytes() -> None:
    payload = png()
    assert decode_data_url(data_url(payload), max_bytes=1000) == payload


def test_decode_data_url_rejects_unsupported_type() -> None:
    with pytest.raises(RequestError) as info:
        decode_data_url(data_url(b"x", mime="image/bmp"), max_bytes=1000)
    assert info.value.status_code == 415
    assert info.value.code == "unsupported_image_type"


@pytest.mark.parametrize(
    "value",
    [
        "data:image/png;base64",
        "data:image/png,AAAA",
        "data:image/png;base64,not base64!",
        "data:image/png;base64,",
    ],
)
def test_decode_data_url_rejects_malformed(value: str) -> None:
    with pytest.raises(RequestError) as info:
        decode_data_url(value, max_bytes=1000)
    assert info.value.status_code == 400


def test_decode_data_url_rejects_oversize() -> None:
    with pytest.raises(RequestError) as info:
        decode_data_url(data_url(png()), max_bytes=10)
    assert info.value.status_code == 413
    assert info.value.code == "image_too_large"


def test_decode_image_returns_rgb() -> None:
    image = decode_image(png(), max_pixels=1000)
    assert image.mode == "RGB"
    assert image.size == (4, 3)


@pytest.mark.parametrize(
    ("mime", "payload"),
    [
        ("image/gif", GIF_BYTES),
        ("image/avif", AVIF_BYTES),
    ],
)
def test_decode_data_url_accepts_stored_pandary_image_types(mime: str, payload: bytes) -> None:
    assert decode_data_url(data_url(payload, mime=mime), max_bytes=1000) == payload
    image = decode_image(payload, max_pixels=1000)
    assert image.mode == "RGB"
    assert image.size == (2, 2)


@pytest.mark.parametrize("mime", ["image/heic", "image/heif"])
def test_decode_data_url_rejects_heif_naming_type(mime: str) -> None:
    with pytest.raises(RequestError) as info:
        decode_data_url(data_url(HEIC_BYTES, mime=mime), max_bytes=1000)
    assert info.value.status_code == 415
    assert info.value.code == "unsupported_image_type"
    assert mime in info.value.message
    assert "decoder whose licence" in info.value.message


def test_decode_image_applies_exif_orientation() -> None:
    buffer = io.BytesIO()
    exif = Image.Exif()
    exif[0x0112] = 6
    Image.new("RGB", (20, 10), "red").save(buffer, format="JPEG", exif=exif)
    image = decode_image(buffer.getvalue(), max_pixels=1000)
    assert image.size == (10, 20)


@pytest.mark.parametrize("payload", [b"not an image", b""])
def test_decode_image_rejects_undecodable(payload: bytes) -> None:
    with pytest.raises(RequestError) as info:
        decode_image(payload, max_pixels=1000)
    assert info.value.status_code == 400


def test_decode_image_rejects_pixel_cap() -> None:
    with pytest.raises(RequestError) as info:
        decode_image(png(100, 100), max_pixels=100)
    assert info.value.status_code == 413


def test_parse_inputs_accepts_string_and_list() -> None:
    assert parse_inputs("one", max_batch=4) == ["one"]
    assert parse_inputs(["one", "two"], max_batch=4) == ["one", "two"]


@pytest.mark.parametrize("value", [None, 1, [], ["a", 1], [""], ["a"] * 5])
def test_parse_inputs_rejects_invalid(value: object) -> None:
    with pytest.raises(RequestError) as info:
        parse_inputs(value, max_batch=4)
    assert info.value.status_code == 400
