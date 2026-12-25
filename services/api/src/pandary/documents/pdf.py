"""Bounded PDF page rendering through an isolated worker process."""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import signal
import struct
import sys
import tempfile
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Any

PDF_RENDER_RECIPE = "pandary.pdf-page-png.v1:300dpi"
MAX_PDF_SOURCE_BYTES = 64 * 1024 * 1024
MAX_PDF_PAGES = 32
MAX_PAGE_PIXELS = 25_000_000
MAX_TOTAL_PIXELS = 100_000_000
MAX_PNG_BYTES = 10 * 1024 * 1024
PDF_RENDER_DPI = 300
PDF_WORKER_TIMEOUT_SECONDS = 60
PDF_WORKER_MEMORY_BYTES = 1024 * 1024 * 1024

_ERROR_MESSAGES = {
    "corrupt_pdf": "The PDF could not be read.",
    "encrypted_pdf": "Encrypted PDFs are not supported.",
    "page_limit": "The PDF exceeds the page limit.",
    "pixel_limit": "The PDF exceeds the rendering pixel limit.",
    "timeout": "PDF rendering exceeded its time limit.",
    "resource_limit": "PDF rendering exceeded an available resource limit.",
}
_WORKER_EXIT_CODES = {
    10: "corrupt_pdf",
    11: "encrypted_pdf",
    12: "page_limit",
    13: "pixel_limit",
    14: "resource_limit",
}
_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


class PdfPreparationError(Exception):
    """A safe, stable error code for PDF preparation failures."""

    def __init__(self, code: str) -> None:
        if code not in _ERROR_MESSAGES:
            raise ValueError("Unknown PDF preparation error code.")
        self.code = code
        super().__init__(_ERROR_MESSAGES[code])


@dataclass(frozen=True, slots=True)
class RenderedPdfPage:
    """A rendered PDF page and its stable identity metadata."""

    page_number: int
    png: bytes
    width: int
    height: int
    sha256: str
    recipe: str


def _worker_environment(work_dir: Path) -> dict[str, str]:
    return {
        "PATH": os.defpath,
        "PYTHONNOUSERSITE": "1",
        "PYTHONDONTWRITEBYTECODE": "1",
        "TMP": str(work_dir),
        "TEMP": str(work_dir),
        "TMPDIR": str(work_dir),
    }


async def _stop_process(process: asyncio.subprocess.Process) -> None:
    if process.returncode is None:
        with suppress(ProcessLookupError):
            process.kill()
    try:
        await process.wait()
    except Exception:
        return


async def _run_worker(input_path: Path, manifest_path: Path, work_dir: Path) -> int:
    process: asyncio.subprocess.Process | None = None
    try:
        process = await asyncio.create_subprocess_exec(
            sys.executable,
            "-m",
            "pandary.documents.pdf_worker",
            str(input_path),
            str(manifest_path),
            cwd=work_dir,
            env=_worker_environment(work_dir),
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
        )
        await asyncio.wait_for(process.wait(), timeout=PDF_WORKER_TIMEOUT_SECONDS)
    except TimeoutError:
        if process is not None:
            await _stop_process(process)
        raise PdfPreparationError("timeout") from None
    except asyncio.CancelledError:
        if process is not None:
            await _stop_process(process)
        raise
    except OSError:
        if process is not None:
            await _stop_process(process)
        raise PdfPreparationError("resource_limit") from None
    except Exception:
        if process is not None:
            await _stop_process(process)
        raise PdfPreparationError("resource_limit") from None

    return process.returncode if process.returncode is not None else 14


def _worker_error(returncode: int) -> str | None:
    if returncode == 0:
        return None
    if returncode in _WORKER_EXIT_CODES:
        return _WORKER_EXIT_CODES[returncode]
    if returncode in {-signal.SIGKILL, -signal.SIGXCPU}:
        return "resource_limit"
    return "corrupt_pdf"


def _read_manifest(manifest_path: Path) -> list[dict[str, Any]]:
    try:
        manifest = json.loads(manifest_path.read_text(encoding="ascii"))
    except OSError, UnicodeError, json.JSONDecodeError:
        raise PdfPreparationError("corrupt_pdf") from None
    pages = manifest.get("pages") if isinstance(manifest, dict) else None
    if not isinstance(pages, list) or not pages:
        raise PdfPreparationError("corrupt_pdf")
    if len(pages) > MAX_PDF_PAGES:
        raise PdfPreparationError("page_limit")
    return pages


def _manifest_dimension(page: dict[str, Any], key: str) -> int:
    value = page.get(key)
    if type(value) is not int or value <= 0:
        raise PdfPreparationError("corrupt_pdf")
    return value


def _load_rendered_pages(work_dir: Path, manifest_path: Path) -> list[RenderedPdfPage]:
    rows = _read_manifest(manifest_path)
    total_pixels = 0
    pages: list[RenderedPdfPage] = []

    for index, row in enumerate(rows, start=1):
        if not isinstance(row, dict) or row.get("page_number") != index:
            raise PdfPreparationError("corrupt_pdf")
        width = _manifest_dimension(row, "width")
        height = _manifest_dimension(row, "height")
        pixels = width * height
        if pixels > MAX_PAGE_PIXELS:
            raise PdfPreparationError("pixel_limit")
        total_pixels += pixels
        if total_pixels > MAX_TOTAL_PIXELS:
            raise PdfPreparationError("pixel_limit")

        page_path = work_dir / "pages" / f"page-{index:04d}.png"
        try:
            if page_path.stat().st_size > MAX_PNG_BYTES:
                raise PdfPreparationError("resource_limit")
            png = page_path.read_bytes()
        except OSError:
            raise PdfPreparationError("corrupt_pdf") from None
        if len(png) > MAX_PNG_BYTES:
            raise PdfPreparationError("resource_limit")
        if len(png) < 24 or png[:8] != _PNG_SIGNATURE or png[12:16] != b"IHDR":
            raise PdfPreparationError("corrupt_pdf")
        png_width, png_height = struct.unpack(">II", png[16:24])
        if (png_width, png_height) != (width, height):
            raise PdfPreparationError("corrupt_pdf")
        pages.append(
            RenderedPdfPage(
                page_number=index,
                png=png,
                width=width,
                height=height,
                sha256=hashlib.sha256(png).hexdigest(),
                recipe=PDF_RENDER_RECIPE,
            )
        )
    return pages


async def render_pdf_pages(data: bytes) -> list[RenderedPdfPage]:
    """Render each page of a bounded PDF in a memory-limited subprocess."""

    if not isinstance(data, bytes):
        raise TypeError("PDF data must be bytes.")
    if len(data) > MAX_PDF_SOURCE_BYTES:
        raise PdfPreparationError("resource_limit")

    try:
        with tempfile.TemporaryDirectory(prefix="pandary-pdf-") as temporary_directory:
            work_dir = Path(temporary_directory)
            os.chmod(work_dir, 0o700)
            input_path = work_dir / "input.pdf"
            input_fd = os.open(input_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(input_fd, "wb") as input_file:
                input_file.write(data)
            manifest_path = work_dir / "manifest.json"

            returncode = await _run_worker(input_path, manifest_path, work_dir)
            error_code = _worker_error(returncode)
            if error_code is not None:
                raise PdfPreparationError(error_code)
            return _load_rendered_pages(work_dir, manifest_path)
    except PdfPreparationError:
        raise
    except OSError:
        raise PdfPreparationError("resource_limit") from None
