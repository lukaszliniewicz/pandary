"""Isolated PDFium renderer; invoke as ``python -m pandary.documents.pdf_worker``."""

from __future__ import annotations

import importlib
import json
import math
import sys
from pathlib import Path
from typing import Any, BinaryIO

from pandary.documents.pdf import (
    MAX_PAGE_PIXELS,
    MAX_PDF_PAGES,
    MAX_PDF_SOURCE_BYTES,
    MAX_PNG_BYTES,
    MAX_TOTAL_PIXELS,
    PDF_RENDER_DPI,
    PDF_WORKER_MEMORY_BYTES,
)

_EXIT_CODES = {
    "corrupt_pdf": 10,
    "encrypted_pdf": 11,
    "page_limit": 12,
    "pixel_limit": 13,
    "resource_limit": 14,
}
_SCALE = PDF_RENDER_DPI / 72


class _WorkerFailure(Exception):
    def __init__(self, code: str) -> None:
        self.code = code


class _OutputLimitExceeded(Exception):
    pass


class _BoundedPngFile:
    def __init__(self, path: Path, byte_limit: int = MAX_PNG_BYTES) -> None:
        self._file: BinaryIO = path.open("xb")
        self._limit = byte_limit
        self._written = 0

    def write(self, data: bytes) -> int:
        if self._written + len(data) > self._limit:
            raise _OutputLimitExceeded
        written = self._file.write(data)
        self._written += written
        return written

    def tell(self) -> int:
        return self._file.tell()

    def flush(self) -> None:
        self._file.flush()

    def close(self) -> None:
        self._file.close()

    def __enter__(self) -> _BoundedPngFile:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()


def _apply_memory_limit() -> bool:
    try:
        import resource
    except ImportError:
        return False

    limit_kind = getattr(resource, "RLIMIT_AS", getattr(resource, "RLIMIT_DATA", None))
    if limit_kind is None:
        return False
    try:
        current_soft, current_hard = resource.getrlimit(limit_kind)
        infinity = resource.RLIM_INFINITY
        hard_limit = (
            PDF_WORKER_MEMORY_BYTES
            if current_hard == infinity
            else min(current_hard, PDF_WORKER_MEMORY_BYTES)
        )
        soft_limit = (
            PDF_WORKER_MEMORY_BYTES
            if current_soft == infinity
            else min(current_soft, PDF_WORKER_MEMORY_BYTES)
        )
        limit = min(soft_limit, hard_limit)
        resource.setrlimit(limit_kind, (limit, limit))
    except OSError, ValueError:
        return False
    return True


def _page_pixels(width_points: float, height_points: float) -> tuple[int, int, int]:
    if not math.isfinite(width_points) or not math.isfinite(height_points):
        raise _WorkerFailure("corrupt_pdf")
    if width_points <= 0 or height_points <= 0:
        raise _WorkerFailure("corrupt_pdf")
    scaled_width = width_points * _SCALE
    scaled_height = height_points * _SCALE
    if not math.isfinite(scaled_width) or not math.isfinite(scaled_height):
        raise _WorkerFailure("pixel_limit")
    width = math.ceil(scaled_width)
    height = math.ceil(scaled_height)
    pixels = width * height
    if width <= 0 or height <= 0:
        raise _WorkerFailure("corrupt_pdf")
    if pixels > MAX_PAGE_PIXELS:
        raise _WorkerFailure("pixel_limit")
    return width, height, pixels


def _read_page_sizes(pdf: Any) -> list[tuple[int, int]]:
    page_count = len(pdf)
    if page_count > MAX_PDF_PAGES:
        raise _WorkerFailure("page_limit")
    if page_count < 1:
        raise _WorkerFailure("corrupt_pdf")

    sizes: list[tuple[int, int]] = []
    total_pixels = 0
    for index in range(page_count):
        page = pdf.get_page(index)
        try:
            width, height, pixels = _page_pixels(*page.get_size())
        finally:
            page.close()
        total_pixels += pixels
        if total_pixels > MAX_TOTAL_PIXELS:
            raise _WorkerFailure("pixel_limit")
        sizes.append((width, height))
    return sizes


def _render_pages(input_path: Path, manifest_path: Path) -> None:
    if input_path.stat().st_size > MAX_PDF_SOURCE_BYTES:
        raise _WorkerFailure("resource_limit")
    if not _apply_memory_limit():
        raise _WorkerFailure("resource_limit")

    # PDFium's dynamic bindings have no typed public boundary. Keep them local
    # to the isolated worker; the manifest and returned page values are typed.
    pdfium: Any = importlib.import_module("pypdfium2")

    try:
        pdf = pdfium.PdfDocument(str(input_path))
    except pdfium.PdfiumError as error:
        if error.err_code == pdfium.raw.FPDF_ERR_PASSWORD:
            raise _WorkerFailure("encrypted_pdf") from None
        raise _WorkerFailure("corrupt_pdf") from None
    except OSError, ValueError, TypeError:
        raise _WorkerFailure("corrupt_pdf") from None

    try:
        expected_sizes = _read_page_sizes(pdf)
        pages_dir = manifest_path.parent / "pages"
        pages_dir.mkdir(mode=0o700)
        manifest_rows: list[dict[str, int]] = []
        total_pixels = 0

        for index, _expected_size in enumerate(expected_sizes, start=1):
            page = pdf.get_page(index - 1)
            try:
                bitmap = page.render(
                    scale=_SCALE,
                    may_draw_forms=False,
                    force_bitmap_format=pdfium.raw.FPDFBitmap_BGR,
                    rev_byteorder=True,
                    optimize_mode="print",
                    limit_image_cache=True,
                    fill_color=(255, 255, 255, 255),
                )
                try:
                    width, height = bitmap.width, bitmap.height
                    pixels = width * height
                    if width <= 0 or height <= 0:
                        raise _WorkerFailure("corrupt_pdf")
                    if pixels > MAX_PAGE_PIXELS:
                        raise _WorkerFailure("pixel_limit")
                    total_pixels += pixels
                    if total_pixels > MAX_TOTAL_PIXELS:
                        raise _WorkerFailure("pixel_limit")

                    image = bitmap.to_pil()
                    try:
                        png_path = pages_dir / f"page-{index:04d}.png"
                        try:
                            with _BoundedPngFile(png_path) as output:
                                image.save(output, format="PNG", optimize=False, compress_level=6)
                        except _OutputLimitExceeded:
                            raise _WorkerFailure("resource_limit") from None
                        manifest_rows.append(
                            {"page_number": index, "width": bitmap.width, "height": bitmap.height}
                        )
                    finally:
                        image.close()
                finally:
                    bitmap.close()
            except _WorkerFailure:
                raise
            except MemoryError:
                raise _WorkerFailure("resource_limit") from None
            except Exception:
                raise _WorkerFailure("corrupt_pdf") from None
            finally:
                page.close()

        manifest = json.dumps({"pages": manifest_rows}, separators=(",", ":"), sort_keys=True)
        manifest_path.write_text(manifest, encoding="ascii")
    except _WorkerFailure:
        raise
    except MemoryError:
        raise _WorkerFailure("resource_limit") from None
    except OSError:
        raise _WorkerFailure("resource_limit") from None
    except Exception:
        raise _WorkerFailure("corrupt_pdf") from None
    finally:
        pdf.close()


def main(arguments: list[str] | None = None) -> int:
    args = sys.argv[1:] if arguments is None else arguments
    if len(args) != 2:
        return _EXIT_CODES["resource_limit"]
    try:
        _render_pages(Path(args[0]), Path(args[1]))
    except _WorkerFailure as failure:
        return _EXIT_CODES.get(failure.code, _EXIT_CODES["resource_limit"])
    except MemoryError:
        return _EXIT_CODES["resource_limit"]
    except Exception:
        return _EXIT_CODES["corrupt_pdf"]
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
