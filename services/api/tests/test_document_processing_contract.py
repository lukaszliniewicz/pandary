"""The new document contract stays opt-in at the frozen catalogue schema boundary."""

from __future__ import annotations

import hashlib
import io
import uuid
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import AsyncMock

import pytest
from jsonschema import Draft202012Validator
from PIL import Image
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from pandary.config import Settings
from pandary.db.models import ProcessingRun
from pandary.documents.pdf import RenderedPdfPage
from pandary.documents.service import _base_manifest, source_digest
from pandary.processing import engine
from pandary.processing.document_contract import (
    assemble_document_pages,
    document_page_schema,
    validate_document_page,
)
from pandary.processing.prompts import catalogue_proposal_schema
from pandary.processing.proposals import NormalizedProposal, normalize_model_proposal


def _manifest() -> list[dict[str, object]]:
    return [
        {"mime_type": "image/jpeg", "media_asset_id": str(uuid.uuid7()), "sha256": "a" * 64},
        {"mime_type": "audio/ogg", "media_asset_id": str(uuid.uuid7()), "sha256": "b" * 64},
        {"mime_type": "image/png", "media_asset_id": str(uuid.uuid7()), "sha256": "c" * 64},
    ]


def test_document_candidate_is_advertised_only_by_v2_with_exact_image_indices() -> None:
    manifest = _manifest()
    old = catalogue_proposal_schema(media_manifest=manifest)
    new = catalogue_proposal_schema(media_manifest=manifest, schema_revision="v2-documents")
    assert "document_candidate" not in old["properties"]
    candidate_schema = new["properties"]["document_candidate"]
    assert candidate_schema["properties"]["media_indices"]["items"]["enum"] == [1, 3]
    validator = Draft202012Validator(new)
    valid = {
        "document_candidate": {
            "classification": "document",
            "confidence": 0.9,
            "media_indices": [1, 3],
        }
    }
    assert validator.is_valid(valid)
    assert not validator.is_valid(
        {"document_candidate": {**valid["document_candidate"], "media_indices": [1, 2]}}
    )
    assert not validator.is_valid(
        {"document_candidate": {**valid["document_candidate"], "media_indices": [1, 1]}}
    )


@pytest.mark.parametrize("indices", [[2], [4], [1, 1], [True]])
def test_document_candidate_fails_closed_on_non_image_indices(indices: list[int]) -> None:
    proposal = normalize_model_proposal(
        {
            "document_candidate": {
                "classification": "document",
                "confidence": 0.9,
                "media_indices": indices,
            }
        },
        media_manifest=_manifest(),
        schema_revision="v2-documents",
    )
    assert proposal.document_candidate is None
    assert proposal.issues


def test_old_contract_ignores_unadvertised_document_hint() -> None:
    proposal = normalize_model_proposal(
        {
            "title": "Receipt",
            "document_candidate": {
                "classification": "document",
                "confidence": 0.99,
                "media_indices": [1],
            },
        },
        media_manifest=_manifest(),
    )
    assert proposal.document_candidate is None
    assert proposal.useful


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("kind", "hint", "expected"),
    [
        ("book", None, False),
        ("item", {"classification": "book", "eligible": False}, False),
        ("item", {"classification": "uncertain", "eligible": False}, False),
        ("item", {"classification": "object", "eligible": False}, False),
        (
            "item",
            {
                "eligible": True,
                "source_media": [{"media_asset_id": "one", "original_sha256": "a" * 64}],
            },
            False,
        ),
        (
            "item",
            {
                "eligible": True,
                "source_media": [
                    {"media_asset_id": "one", "original_sha256": "a" * 64},
                    {"media_asset_id": "two", "original_sha256": "b" * 64},
                ],
            },
            True,
        ),
        ("document", {"classification": "book", "eligible": False}, True),
        ("item", None, True),
    ],
)
async def test_document_routing_respects_kind_classification_and_complete_origins(
    kind: str, hint: dict[str, object] | None, expected: bool
) -> None:
    session = SimpleNamespace(scalar=AsyncMock(side_effect=[kind, uuid.uuid7()]))
    media_ids = {"one": str(uuid.uuid7()), "two": str(uuid.uuid7())}
    base_manifest: list[dict[str, object]] = [
        {"media_asset_id": media_ids["one"], "original_sha256": "a" * 64},
        {"media_asset_id": media_ids["two"], "original_sha256": "b" * 64},
    ]
    run = SimpleNamespace(workspace_id=uuid.uuid7(), input_manifest={})
    if hint is not None:
        hint = dict(hint)
        source_media = hint.get("source_media")
        if isinstance(source_media, list):
            hint["source_media"] = [
                {**item, "media_asset_id": media_ids[item["media_asset_id"]]}
                for item in cast(list[dict[str, str]], source_media)
            ]
        run.input_manifest["document_candidate"] = hint
    node = SimpleNamespace(kind_id=uuid.uuid7())
    assert (
        await engine._document_candidate_required(
            cast(AsyncSession, session),
            cast(ProcessingRun, run),
            cast(Any, node),
            base_manifest,
        )
        is expected
    )


@pytest.mark.parametrize(("book", "groups"), [(object(), []), (None, [object()])])
def test_book_or_decomposition_without_hint_blocks_pdf_fallback(
    book: object | None, groups: list[object]
) -> None:
    run = SimpleNamespace(input_manifest={})
    proposal = SimpleNamespace(document_candidate=None, item_groups=groups, book=book)
    engine._store_document_candidate_hint(
        cast(ProcessingRun, run), cast(NormalizedProposal, proposal), _manifest()
    )
    assert run.input_manifest["document_candidate"]["eligible"] is False


def _page(page_id: str, html: str = "<p>Invoice 42</p>") -> dict[str, Any]:
    return {
        "schema": "pandary.document.v1",
        "pages": [{"page_id": page_id, "status": "readable", "html": html, "uncertainties": []}],
        "metadata": {"invoice_number": {"value": "42", "source_page_ids": [page_id]}},
    }


def test_page_output_requires_exact_one_page_and_source_metadata() -> None:
    assert Draft202012Validator(document_page_schema("p1")).is_valid(_page("p1"))
    assert validate_document_page(_page("p1"), "p1")["pages"][0]["page_id"] == "p1"
    with pytest.raises(ValueError, match="exact frozen page"):
        validate_document_page(_page("p2"), "p1")
    wrong = _page("p1")
    wrong["metadata"] = {"total": {"value": 12.3, "source_page_ids": ["p1"]}}
    with pytest.raises(ValidationError):
        validate_document_page(wrong, "p1")


def test_blank_page_can_have_empty_html_but_readable_page_cannot() -> None:
    blank = _page("p1", "")
    blank["pages"][0]["status"] = "blank"
    assert validate_document_page(blank, "p1")["pages"][0]["html"] == ""
    with pytest.raises(ValueError, match="needs usable content"):
        validate_document_page(_page("p1", ""), "p1")


def test_assembly_keeps_order_and_omits_conflicting_metadata() -> None:
    first = _page("p1")
    second = _page("p2", "<p>Page two</p>")
    second["metadata"] = {"invoice_number": {"value": "43", "source_page_ids": ["p2"]}}
    payload = assemble_document_pages(["p1", "p2"], {"p2": second, "p1": first})
    assert [page["page_id"] for page in payload["pages"]] == ["p1", "p2"]
    assert "invoice_number" not in payload["metadata"]


@pytest.mark.asyncio
async def test_freeze_expands_pdf_and_preserves_original_source_digest(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pdf_id, image_id, observation_id, workspace_id = (uuid.uuid7() for _ in range(4))
    pdf = b"%PDF-test-placeholder"
    source_image = io.BytesIO()
    Image.new("RGB", (600, 900), "white").save(source_image, format="PNG")
    originals = [pdf, source_image.getvalue()]
    assets = []
    manifest = []
    for position, (media_id, data, mime) in enumerate(
        zip(
            (pdf_id, image_id),
            originals,
            ("application/pdf", "image/png"),
            strict=True,
        )
    ):
        key = f"source-{position}"
        (tmp_path / key).write_bytes(data)
        sha = hashlib.sha256(data).hexdigest()
        assets.append(
            SimpleNamespace(
                id=media_id,
                sha256=sha,
                byte_size=len(data),
                storage_key=key,
                mime_type=mime,
            )
        )
        manifest.append(
            {
                "page_id": str(media_id),
                "observation_id": str(observation_id),
                "media_asset_id": str(media_id),
                "original_sha256": sha,
                "position": position,
            }
        )
    fake_pages = [
        RenderedPdfPage(
            page_number=index,
            png=b"\x89PNG\r\n\x1a\n" + bytes([index]),
            width=10,
            height=10,
            sha256="0" * 64,
            recipe="pandary.pdf-page-png.v1:300dpi",
        )
        for index in (1, 2)
    ]
    monkeypatch.setattr(engine, "render_pdf_pages", AsyncMock(return_value=fake_pages))
    session = SimpleNamespace(scalar=AsyncMock(side_effect=assets))
    frozen = await engine._freeze_document_sources(
        cast(AsyncSession, session),
        run=cast(ProcessingRun, SimpleNamespace(workspace_id=workspace_id)),
        settings=cast(Settings, SimpleNamespace(media_root=tmp_path)),
        base_manifest=manifest,
    )
    sources = [page["source"] for page in cast(list[dict[str, Any]], frozen["pages"])]
    assert [source["page_id"] for source in sources] == [
        f"{pdf_id}:p1",
        f"{pdf_id}:p2",
        str(image_id),
    ]
    assert [source["position"] for source in sources] == [0, 1, 2]
    assert source_digest(_base_manifest(sources)) == frozen["source_digest"]
