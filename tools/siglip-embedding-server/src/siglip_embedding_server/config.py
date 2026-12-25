from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

DEFAULT_MODEL_ID = "siglip2-base-patch16-224"


def _env_int(name: str, default: int) -> int:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    try:
        value = int(raw)
    except ValueError as error:
        raise ValueError(f"{name} must be an integer, got {raw!r}") from error
    if value < 1:
        raise ValueError(f"{name} must be positive, got {value}")
    return value


def _env_bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    return raw.strip().lower() not in {"0", "false", "no", "off"}


@dataclass(frozen=True, slots=True)
class Settings:
    """Server settings, all overridable through environment variables."""

    model_dir: Path = Path("/models")
    model_id: str = DEFAULT_MODEL_ID
    threads: int = 4
    host: str = "0.0.0.0"
    port: int = 8090
    max_batch: int = 32
    max_body_bytes: int = 32 * 1024 * 1024
    max_image_bytes: int = 10 * 1024 * 1024
    max_image_pixels: int = 40_000_000
    allow_download: bool = True

    @classmethod
    def from_env(cls) -> Settings:
        return cls(
            model_dir=Path(os.environ.get("SIGLIP_MODEL_DIR", "/models")),
            model_id=os.environ.get("SIGLIP_MODEL_ID", DEFAULT_MODEL_ID),
            threads=_env_int("SIGLIP_THREADS", 4),
            host=os.environ.get("SIGLIP_HOST", "0.0.0.0"),
            port=_env_int("SIGLIP_PORT", 8090),
            max_batch=_env_int("SIGLIP_MAX_BATCH", 32),
            max_body_bytes=_env_int("SIGLIP_MAX_BODY_BYTES", 32 * 1024 * 1024),
            max_image_bytes=_env_int("SIGLIP_MAX_IMAGE_BYTES", 10 * 1024 * 1024),
            max_image_pixels=_env_int("SIGLIP_MAX_IMAGE_PIXELS", 40_000_000),
            allow_download=_env_bool("SIGLIP_ALLOW_DOWNLOAD", True),
        )
