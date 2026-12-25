from __future__ import annotations

import hashlib
import struct
import uuid
import zlib
from pathlib import Path

import pytest
from PIL import Image
from pydantic import ValidationError

from pandary.api.lineage import NodeSplitRequest
from pandary.main import create_app
from pandary.media.derivatives import (
    CropIntentError,
    _render_derivative,
    crop_intent_from_request,
    parse_crop_intent,
    trusted_image_dimensions,
    verified_image_dimensions,
)
from pandary.media.storage import content_addressed_storage_key, safe_media_path


def _crop(source_media_id: uuid.UUID, **rect: object) -> dict[str, object]:
    return {
        "source_media_id": str(source_media_id),
        "coordinate_space": "normalized_orientation_v1",
        "rect": {"x": 0, "y": 0, "width": 1, "height": 1, **rect},
    }


def test_split_crop_request_canonicalizes_equivalent_decimal_spellings() -> None:
    source_media_id = uuid.uuid7()
    request = NodeSplitRequest.model_validate(
        {
            "expected_version": 1,
            "parts": [
                {
                    "id": str(uuid.uuid7()),
                    "crop": _crop(source_media_id, x="0.50", width="5e-1"),
                },
                {"id": str(uuid.uuid7())},
            ],
        }
    )

    assert request.parts[0].crop is not None
    assert request.parts[0].crop.model_dump(mode="json") == {
        "source_media_id": str(source_media_id),
        "coordinate_space": "normalized_orientation_v1",
        "rect": {"x": "0.5", "y": "0", "width": "0.5", "height": "1"},
    }
    # The canonical request serialization feeds idempotency protection.
    assert '"x":"0.5"' in request.model_dump_json(exclude={"operation_id"})


@pytest.mark.parametrize(
    "rect",
    [
        {"width": 0},
        {"x": -0.1},
        {"x": 0.8, "width": 0.3},
        {"height": "NaN"},
        {"height": "Infinity"},
        {"width": "0.123456789"},
    ],
)
def test_split_crop_request_rejects_invalid_bounds_atomically(rect: dict[str, object]) -> None:
    source_media_id = uuid.uuid7()
    with pytest.raises(ValidationError):
        NodeSplitRequest.model_validate(
            {
                "expected_version": 1,
                "parts": [
                    {"id": str(uuid.uuid7()), "crop": _crop(source_media_id, **rect)},
                    {"id": str(uuid.uuid7())},
                ],
            }
        )


def test_split_crop_request_rejects_manual_representative_combination() -> None:
    source_media_id = uuid.uuid7()
    with pytest.raises(ValidationError, match="representative"):
        NodeSplitRequest.model_validate(
            {
                "expected_version": 1,
                "parts": [
                    {
                        "id": str(uuid.uuid7()),
                        "representative_media_id": str(source_media_id),
                        "crop": _crop(source_media_id),
                    },
                    {"id": str(uuid.uuid7())},
                ],
            }
        )


def test_parse_crop_requires_canonical_uuid_and_exact_shape() -> None:
    source_media_id = uuid.uuid7()
    with pytest.raises(CropIntentError):
        parse_crop_intent(
            {
                **_crop(source_media_id),
                "unexpected": "not permitted",
            }
        )
    with pytest.raises(CropIntentError):
        parse_crop_intent(_crop(source_media_id, x="0.000000001"))


def test_trusted_dimensions_apply_exif_orientation_without_rewriting(tmp_path: Path) -> None:
    source = tmp_path / "rotated.jpg"
    image = Image.new("RGB", (24, 10), "purple")
    exif = Image.Exif()
    exif[274] = 6
    image.save(source, format="JPEG", exif=exif)

    assert trusted_image_dimensions(source, "image/jpeg") == (10, 24)
    assert trusted_image_dimensions(source, "image/png") is None
    assert source.exists()


def test_image_metadata_preflight_rejects_oversized_headers_before_decoding(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = tmp_path / "oversized.png"
    Image.new("RGB", (1, 1), "black").save(source, format="PNG")
    encoded = bytearray(source.read_bytes())
    encoded[16:24] = struct.pack("!II", 10_000, 5_001)
    encoded[29:33] = struct.pack("!I", zlib.crc32(encoded[12:29]))
    source.write_bytes(encoded)
    intent = crop_intent_from_request(_crop(uuid.uuid7()))
    output = tmp_path / "crop.png"
    monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", None)

    assert trusted_image_dimensions(source, "image/png") is None
    with pytest.raises(CropIntentError, match="pixel limit"):
        _render_derivative(
            source_path=source,
            source_mime_type="image/png",
            expected_dimensions=(10_000, 5_001),
            intent=intent,
            output_path=output,
        )
    assert not output.exists()


def test_verified_image_dimensions_rejects_same_format_digest_tampering(tmp_path: Path) -> None:
    source = tmp_path / "source.png"
    Image.new("RGB", (16, 10), "purple").save(source, format="PNG")
    original_digest = hashlib.sha256(source.read_bytes()).hexdigest()
    Image.new("RGB", (16, 10), "white").save(source, format="PNG")

    assert verified_image_dimensions(source, "image/png", original_digest) is None


def test_crop_render_is_deterministic_and_uses_normalized_coordinates(tmp_path: Path) -> None:
    source = tmp_path / "source.png"
    image = Image.new("RGB", (16, 10), "black")
    for x in range(8, 16):
        for y in range(10):
            image.putpixel((x, y), (255, 255, 255))
    image.save(source, format="PNG")
    intent = crop_intent_from_request(_crop(uuid.uuid7(), x="0.5", width="0.5"))
    first = tmp_path / "first.png"
    second = tmp_path / "second.png"

    first_metadata = _render_derivative(
        source_path=source,
        source_mime_type="image/png",
        expected_dimensions=(16, 10),
        intent=intent,
        output_path=first,
    )
    second_metadata = _render_derivative(
        source_path=source,
        source_mime_type="image/png",
        expected_dimensions=(16, 10),
        intent=intent,
        output_path=second,
    )

    assert first_metadata == second_metadata
    assert first.read_bytes() == second.read_bytes()
    assert first_metadata[0] == hashlib.sha256(first.read_bytes()).hexdigest()
    assert first_metadata[1] == first.stat().st_size
    assert first_metadata[2:] == (8, 10)


def test_storage_key_is_content_addressed_and_confined(tmp_path: Path) -> None:
    workspace_id = uuid.uuid7()
    key = content_addressed_storage_key(
        workspace_id=workspace_id,
        namespace="derivatives",
        sha256="a" * 64,
    )
    assert key == f"workspaces/{workspace_id}/derivatives/aa/{'a' * 64}"
    assert safe_media_path(tmp_path, key).is_relative_to(tmp_path.resolve())
    with pytest.raises(RuntimeError):
        safe_media_path(tmp_path, "../outside")


def test_openapi_exposes_bounded_crop_delivery_status_and_trusted_media_dimensions() -> None:
    schema = create_app().openapi()
    components = schema["components"]["schemas"]
    split_part = components["SplitPartInput"]["properties"]
    assert split_part["crop"] == {
        "anyOf": [{"$ref": "#/components/schemas/SplitPartCropInput"}, {"type": "null"}]
    }
    rect = components["CropRectInput"]["properties"]
    x_number = rect["x"]["anyOf"][0]
    width_number = rect["width"]["anyOf"][0]
    assert x_number["minimum"] == 0
    assert width_number["exclusiveMinimum"] == 0
    assert width_number["maximum"] == 1
    media = components["MediaAssetView"]["properties"]
    assert {"width", "height", "derivation"}.issubset(media)
    observation_media = components["ObservationMediaView"]
    assert {"width", "height"} <= set(observation_media["properties"])
    assert {"width", "height"} <= set(observation_media["required"])
    node_detail = components["NodeDetail"]["properties"]
    assert node_detail["crop_derivative_status"] == {
        "anyOf": [
            {"$ref": "#/components/schemas/CropDerivativeStatusView"},
            {"type": "null"},
        ]
    }
    crop_status = components["CropDerivativeStatusView"]
    assert crop_status["properties"]["state"]["enum"] == [
        "pending",
        "ready",
        "fallback",
        "superseded",
    ]
    assert crop_status["properties"]["outbox_state"]["anyOf"][0]["enum"] == [
        "pending",
        "publishing",
        "published",
        "completed",
        "retry_wait",
        "dead_letter",
    ]
    assert set(crop_status["required"]) == {
        "state",
        "lineage_event_id",
        "source_media_id",
        "derivative_media_id",
        "active_representative",
        "outbox_event_id",
        "outbox_state",
        "attempts",
        "retry_generation",
        "next_attempt_at",
        "failure_code",
        "retryable",
    }
    assert "failure_detail" not in crop_status["properties"]
    verification = schema["paths"]["/api/v1/media/assets/{media_id}/verify-crop-source"]["post"]
    assert verification["responses"]["200"]["content"]["application/json"]["schema"] == {
        "$ref": "#/components/schemas/MediaAssetView"
    }
    assert verification["security"] == [{"BrowserSession": []}, {"MobileBearer": []}]
