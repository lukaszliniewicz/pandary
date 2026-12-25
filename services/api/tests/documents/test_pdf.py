from __future__ import annotations

import asyncio
import base64
import hashlib
import io
import signal
from pathlib import Path

import pytest
from PIL import Image

from pandary.documents import pdf
from pandary.documents.pdf_worker import _BoundedPngFile, _OutputLimitExceeded

_ENCRYPTED_PDF = base64.b64decode(
    "JVBERi0xLjMKJeLjz9MKMSAwIG9iago8PAovUHJvZHVjZXIgPDM1YzY5Y2I1ZTA+Cj4+CmVuZG9iagoyIDAgb2Jq"
    "Cjw8Ci9UeXBlIC9QYWdlcwovQ291bnQgMQovS2lkcyBbIDQgMCBSIF0KPj4KZW5kb2JqCjMgMCBvYmoKPDwKL1R5"
    "cGUgL0NhdGFsb2cKL1BhZ2VzIDIgMCBSCj4+CmVuZG9iago0IDAgb2JqCjw8Ci9UeXBlIC9QYWdlCi9SZXNvdXJj"
    "ZXMgPDwKPj4KL01lZGlhQm94IFsgMC4wIDAuMCA3MiA3MiBdCi9QYXJlbnQgMiAwIFIKPj4KZW5kb2JqCjUgMCBv"
    "YmoKPDwKL1YgMgovUiAzCi9MZW5ndGggMTI4Ci9QIDQyOTQ5NjcyOTIKL0ZpbHRlciAvU3RhbmRhcmQKL08gPDBl"
    "NTIyOTI1YTNlNGU4NzRjM2NmYWNiZWY1MTFhNzNhYzRlYzJiZDg2NWRjZDNkNDYyNzYxNDkxN2FiZmQ3ZTQ+Ci9V"
    "IDxiNjIzNzAzMjY3YTBjODJlMzliYmIwMTc0YTVlODUzNDI4YmY0ZTVlNGU3NThhNDE2NDAwNGU1NmZmZmEwMTA4"
    "Pgo+PgplbmRvYmoKeHJlZgowIDYKMDAwMDAwMDAwMCA2NTUzNSBmIAowMDAwMDAwMDE1IDAwMDAwIG4gCjAwMDAw"
    "MDAwNTkgMDAwMDAgbiAKMDAwMDAwMDExOCAwMDAwMCBuIAowMDAwMDAwMTY3IDAwMDAwIG4gCjAwMDAwMDAyNTkg"
    "MDAwMDAgbiAKdHJhaWxlcgo8PAovU2l6ZSA2Ci9Sb290IDMgMCBSCi9JbmZvIDEgMCBSCi9JRCBbIDw2NDY2NjM2"
    "MTY2MzUzNDMyMzczOTMwMzMzMjMwMzY2NDY0MzEzMTM0MzQzMTY0MzA2MjM1NjI2MTM5MzYzMTYyPiA8NjQ2NjYz"
    "NjE2NjM1MzQzMjM3MzkzMDMzMzIzMDM2NjQ2NDMxMzEzNDM0MzE2NDMwNjIzNTYyNjEzOTM2MzE2Mj4gXQovRW5j"
    "cnlwdCA1IDAgUgo+PgpzdGFydHhyZWYKNDc0CiUlRU9GCg=="
)


def _build_pdf(page_specs: list[tuple[int, int, bytes]]) -> bytes:
    page_ids = [3 + (2 * index) for index in range(len(page_specs))]
    objects: dict[int, bytes] = {
        1: b"<< /Type /Catalog /Pages 2 0 R >>",
        2: (
            b"<< /Type /Pages /Kids [ "
            + b" ".join(f"{page_id} 0 R".encode("ascii") for page_id in page_ids)
            + f" ] /Count {len(page_specs)} >>".encode("ascii")
        ),
    }
    for index, (width, height, stream) in enumerate(page_specs):
        page_id = page_ids[index]
        stream_id = page_id + 1
        objects[page_id] = (
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {width} {height}] "
            f"/Resources << >> /Contents {stream_id} 0 R >>"
        ).encode("ascii")
        objects[stream_id] = (
            f"<< /Length {len(stream)} >>\nstream\n".encode("ascii") + stream + b"\nendstream"
        )

    output = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets = [0] * (max(objects) + 1)
    for object_id, body in objects.items():
        offsets[object_id] = len(output)
        output.extend(f"{object_id} 0 obj\n".encode("ascii"))
        output.extend(body)
        output.extend(b"\nendobj\n")

    xref_offset = len(output)
    output.extend(f"xref\n0 {len(offsets)}\n".encode("ascii"))
    output.extend(b"0000000000 65535 f \n")
    for offset in offsets[1:]:
        output.extend(f"{offset:010d} 00000 n \n".encode("ascii"))
    trailer = f"trailer\n<< /Size {len(offsets)} /Root 1 0 R >>\nstartxref\n{xref_offset}\n%%EOF\n"
    output.extend(trailer.encode("ascii"))
    return bytes(output)


def _solid_page(width: int, height: int, red: int, green: int, blue: int) -> tuple[int, int, bytes]:
    content = f"{red / 255:g} {green / 255:g} {blue / 255:g} rg 0 0 {width} {height} re f".encode(
        "ascii"
    )
    return width, height, content


@pytest.mark.asyncio
async def test_render_pdf_pages_returns_ordered_png_pages_with_hashes() -> None:
    data = _build_pdf([_solid_page(72, 72, 255, 0, 0), _solid_page(72, 72, 0, 0, 255)])

    pages = await pdf.render_pdf_pages(data)

    assert [page.page_number for page in pages] == [1, 2]
    assert [(page.width, page.height) for page in pages] == [(300, 300), (300, 300)]
    assert all(page.recipe == pdf.PDF_RENDER_RECIPE for page in pages)
    assert all(page.sha256 == hashlib.sha256(page.png).hexdigest() for page in pages)
    colors = []
    for page in pages:
        with Image.open(io.BytesIO(page.png)) as image:
            colors.append(image.convert("RGB").getpixel((150, 150)))
    assert colors == [(255, 0, 0), (0, 0, 255)]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("data", "expected_code"),
    [
        (b"not a PDF", "corrupt_pdf"),
        (_ENCRYPTED_PDF, "encrypted_pdf"),
        (_build_pdf([_solid_page(72, 72, 0, 0, 0)] * 33), "page_limit"),
        (_build_pdf([_solid_page(1201, 1200, 0, 0, 0)]), "pixel_limit"),
        (_build_pdf([_solid_page(1200, 1200, 0, 0, 0)] * 5), "pixel_limit"),
    ],
)
async def test_render_pdf_pages_classifies_invalid_and_over_budget_inputs(
    data: bytes, expected_code: str
) -> None:
    with pytest.raises(pdf.PdfPreparationError) as error:
        await pdf.render_pdf_pages(data)

    assert error.value.code == expected_code


@pytest.mark.asyncio
async def test_oversized_source_is_rejected_before_tempfiles_or_process_launch(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class OversizedBytes(bytes):
        def __len__(self) -> int:
            return pdf.MAX_PDF_SOURCE_BYTES + 1

    def unexpected_temp_directory(*_args: object, **_kwargs: object) -> None:
        pytest.fail("oversized input must be rejected before creating temporary files")

    monkeypatch.setattr(pdf.tempfile, "TemporaryDirectory", unexpected_temp_directory)
    with pytest.raises(pdf.PdfPreparationError) as error:
        await pdf.render_pdf_pages(OversizedBytes(b"small"))

    assert error.value.code == "resource_limit"


def test_worker_png_writer_stops_at_the_configured_byte_limit(tmp_path: Path) -> None:
    output_path = tmp_path / "bounded.png"

    with _BoundedPngFile(output_path, byte_limit=3) as output:
        assert output.write(b"abc") == 3
        with pytest.raises(_OutputLimitExceeded):
            output.write(b"d")

    assert output_path.read_bytes() == b"abc"


class _SlowProcess:
    def __init__(self) -> None:
        self.returncode: int | None = None
        self.killed = False

    async def wait(self) -> int:
        if self.returncode is not None:
            return self.returncode
        await asyncio.Future()
        return self.returncode or 0

    def kill(self) -> None:
        self.killed = True
        self.returncode = -signal.SIGKILL


@pytest.mark.asyncio
async def test_worker_timeout_kills_process_and_removes_private_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    process = _SlowProcess()
    work_dirs: list[Path] = []

    async def slow_process(*_args: str, **kwargs: object) -> _SlowProcess:
        work_dirs.append(Path(kwargs["cwd"]))  # type: ignore[arg-type]
        return process

    monkeypatch.setattr(pdf, "PDF_WORKER_TIMEOUT_SECONDS", 0.001)
    monkeypatch.setattr(pdf.asyncio, "create_subprocess_exec", slow_process)

    with pytest.raises(pdf.PdfPreparationError) as error:
        await pdf.render_pdf_pages(b"input")

    assert error.value.code == "timeout"
    assert process.killed
    assert len(work_dirs) == 1
    assert not work_dirs[0].exists()
