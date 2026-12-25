from __future__ import annotations

import hashlib
import http.client
import logging
import os
import re
import time
import urllib.error
import urllib.request
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from .errors import ModelFileError

LOGGER = logging.getLogger(__name__)

HF_REPO = "onnx-community/siglip2-base-patch16-224-ONNX"
PINNED_REVISION = "dedd1e35000301332db9d8d769b3c0f9d5af72ad"


@dataclass(frozen=True, slots=True)
class PinnedFile:
    sha256: str
    size: int


# Hashes for the LFS-backed ONNX graphs and tokenizer come from the Hugging Face
# LFS metadata at the pinned revision; the small JSON files were hashed locally.
PINNED_FILES: Mapping[str, PinnedFile] = {
    "onnx/vision_model.onnx": PinnedFile(
        sha256="c0573e3f4140c3a7c4e9cc5912bd6b26a033b46a6a8e8af26cbea262b163bcad",
        size=371_807_752,
    ),
    "onnx/text_model.onnx": PinnedFile(
        sha256="baf12d941beabafafb14f7b4adb38dc15be18681b964a84410ec53d9d65e6293",
        size=1_129_469_657,
    ),
    "tokenizer.json": PinnedFile(
        sha256="cb9140fae3ac5122c972d37adf83e1248471a38147ad76f8215c8872c6fd8322",
        size=34_363_039,
    ),
    "tokenizer_config.json": PinnedFile(
        sha256="7c3a247599e741bceba1a3fe0285aea88d1044dc1fad2caa1e48cdd9fd25f630",
        size=47_240,
    ),
    "preprocessor_config.json": PinnedFile(
        sha256="9b36b57ebaf20f09bf4c22100ccc21877ea6bfe5aead0c00c59f8af8ccefacfc",
        size=394,
    ),
}

_CHUNK_SIZE = 1024 * 1024
_DOWNLOAD_ATTEMPTS = 4
_RETRY_BASE_SECONDS = 1.0
_RETRY_MAX_SECONDS = 30.0
_CONTENT_RANGE_PATTERN = re.compile(r"bytes (\d+)-(\d+)/(\d+|\*)")


class _RangeNotSatisfiable(RuntimeError):
    """The server rejected a resume range; the caller must verify or restart."""


def file_url(relative_path: str) -> str:
    return f"https://huggingface.co/{HF_REPO}/resolve/{PINNED_REVISION}/{relative_path}"


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(_CHUNK_SIZE):
            digest.update(chunk)
    return digest.hexdigest()


def verify_file(path: Path, pin: PinnedFile) -> None:
    """Raise when an existing file does not match its pinned size and digest."""
    size = path.stat().st_size
    if size != pin.size:
        raise ModelFileError(f"{path} is {size} bytes, expected {pin.size}; refusing to use it.")
    digest = sha256_of(path)
    if digest != pin.sha256:
        raise ModelFileError(
            f"{path} has SHA-256 {digest}, expected {pin.sha256}; refusing to use it."
        )


def _retry_delay(attempt: int) -> float:
    delay: float = _RETRY_BASE_SECONDS * (2**attempt)
    return delay if delay < _RETRY_MAX_SECONDS else _RETRY_MAX_SECONDS


def _download_file(url: str, destination: Path) -> None:
    """Download one file, resuming a partial destination when the server supports it.

    The partial file is kept on network errors so a later process can continue. Only a
    successful complete response lets the caller verify the pinned digest and replace
    the final path.
    """
    last_error: Exception | None = None
    for attempt in range(_DOWNLOAD_ATTEMPTS):
        offset = destination.stat().st_size if destination.is_file() else 0
        headers = {"User-Agent": "pandary-siglip-embedding-server"}
        if offset > 0:
            headers["Range"] = f"bytes={offset}-"
        request = urllib.request.Request(url, headers=headers)
        try:
            with urllib.request.urlopen(request, timeout=60) as response:
                status = getattr(response, "status", None)
                if not isinstance(status, int):
                    status = response.getcode() if hasattr(response, "getcode") else 200
                if offset > 0 and status == 416:
                    raise _RangeNotSatisfiable(f"server rejected range at byte {offset}")
                if status == 206:
                    response_headers = getattr(response, "headers", None)
                    content_range = (
                        response_headers.get("Content-Range")
                        if response_headers is not None
                        else None
                    )
                    match = (
                        _CONTENT_RANGE_PATTERN.fullmatch(str(content_range).strip())
                        if content_range is not None
                        else None
                    )
                    if match is None or int(match.group(1)) != offset:
                        destination.unlink(missing_ok=True)
                        last_error = RuntimeError(
                            f"server returned mismatched Content-Range {content_range!r} "
                            f"for resume offset {offset}"
                        )
                        if attempt + 1 < _DOWNLOAD_ATTEMPTS:
                            continue
                        break
                mode = "ab" if offset > 0 and status == 206 else "wb"
                with destination.open(mode) as handle:
                    while chunk := response.read(_CHUNK_SIZE):
                        handle.write(chunk)
                return
        except _RangeNotSatisfiable:
            raise
        except urllib.error.HTTPError as error:
            if error.code == 416 and offset > 0:
                raise _RangeNotSatisfiable(f"server rejected range at byte {offset}") from error
            last_error = error
            if 400 <= error.code < 500 and error.code not in {408, 429}:
                raise ModelFileError(f"Could not download {url}: {error}") from error
        except (
            urllib.error.URLError,
            OSError,
            TimeoutError,
            http.client.HTTPException,
        ) as error:
            last_error = error
        if attempt + 1 < _DOWNLOAD_ATTEMPTS:
            delay = _retry_delay(attempt)
            LOGGER.warning(
                "Download of %s failed (%s); retrying in %.0f seconds", url, last_error, delay
            )
            time.sleep(delay)
    raise ModelFileError(f"Could not download {url}: {last_error}") from last_error


def ensure_model_files(
    model_dir: Path,
    *,
    allow_download: bool,
) -> None:
    """Ensure every pinned file is present and verified, downloading when allowed.

    A present file that fails verification is never replaced: the server fails
    closed instead. Pre-provisioned directories work with ``allow_download`` off.
    """
    model_dir.mkdir(parents=True, exist_ok=True)
    for relative_path, pin in PINNED_FILES.items():
        target = model_dir / relative_path
        if target.is_file():
            verify_file(target, pin)
            continue
        if not allow_download:
            raise ModelFileError(
                f"{target} is missing and downloads are disabled; pre-provision the model files."
            )
        target.parent.mkdir(parents=True, exist_ok=True)
        partial = target.with_name(target.name + ".part")
        LOGGER.info("Downloading %s", relative_path)
        try:
            _download_file(file_url(relative_path), partial)
        except _RangeNotSatisfiable:
            if not (partial.is_file() and partial.stat().st_size == pin.size):
                partial.unlink(missing_ok=True)
                _download_file(file_url(relative_path), partial)
        try:
            verify_file(partial, pin)
        except ModelFileError:
            partial.unlink(missing_ok=True)
            raise
        os.replace(partial, target)
        LOGGER.info("Verified %s", relative_path)
