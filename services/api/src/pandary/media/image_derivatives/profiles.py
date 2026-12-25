"""Frozen, content-addressable image encoding profiles."""

from __future__ import annotations

import hashlib
import json
import uuid
from dataclasses import dataclass
from typing import Literal

from pandary.config import Settings

ImageVariant = Literal["preview", "thumbnail", "model"]
SCHEMA = "image_v1"
ENCODER = "libvips_webp_v1"


@dataclass(frozen=True, slots=True)
class ImageProfile:
    schema: str
    encoder: str
    libvips_version: str
    long_edge: int
    quality: int
    effort: int

    def snapshot(self) -> dict[str, object]:
        return {
            "schema": self.schema,
            "encoder": self.encoder,
            "libvips_version": self.libvips_version,
            "long_edge": self.long_edge,
            "quality": self.quality,
            "effort": self.effort,
        }

    @classmethod
    def from_snapshot(cls, value: object) -> ImageProfile:
        if not isinstance(value, dict) or set(value) != {
            "schema",
            "encoder",
            "libvips_version",
            "long_edge",
            "quality",
            "effort",
        }:
            raise ValueError("Invalid image profile snapshot")
        if value["schema"] != SCHEMA or value["encoder"] != ENCODER:
            raise ValueError("Unsupported image profile snapshot")
        version = value["libvips_version"]
        edge, quality, effort = value["long_edge"], value["quality"], value["effort"]
        if (
            not isinstance(version, str)
            or not version
            or len(version) > 32
            or type(edge) is not int
            or not 128 <= edge <= 3000
            or type(quality) is not int
            or not 1 <= quality <= 100
            or type(effort) is not int
            or not 0 <= effort <= 6
        ):
            raise ValueError("Invalid image profile values")
        return cls(SCHEMA, ENCODER, version, edge, quality, effort)

    def derivation_key(self, source_id: uuid.UUID, source_sha256: str) -> str:
        identity = {
            "source_media_id": str(source_id),
            "source_sha256": source_sha256,
            "profile": self.snapshot(),
        }
        encoded = json.dumps(identity, sort_keys=True, separators=(",", ":")).encode()
        return f"{SCHEMA}:{hashlib.sha256(encoded).hexdigest()}"


def profile_for(variant: ImageVariant, settings: Settings, *, version: str) -> ImageProfile:
    # Model and preview are one byte-identical rendition and one database identity.
    edge = (
        settings.image_thumbnail_long_edge
        if variant == "thumbnail"
        else settings.image_preview_long_edge
    )
    return ImageProfile(
        SCHEMA, ENCODER, version, edge, settings.image_webp_quality, settings.image_webp_effort
    )
