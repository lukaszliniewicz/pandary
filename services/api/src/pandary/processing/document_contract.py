"""Frozen one-page output contract for the conditional document stage."""

from __future__ import annotations

import json
from typing import Any

from pandary.documents.content import normalize_content
from pandary.documents.contracts import DocumentPayload

DOCUMENT_SCHEMA_NAME = "pandary_document_page"
DOCUMENT_SCHEMA_REVISION = "pandary.document.v1"
MAX_DOCUMENT_PAGE_OUTPUT_BYTES = 1024 * 1024
METADATA_KEYS = (
    "document_date",
    "issuer",
    "reference",
    "invoice_number",
    "due_date",
    "total",
    "currency",
    "document_type",
)


def document_page_schema(page_id: str) -> dict[str, Any]:
    metadata_value = {
        "type": "object",
        "properties": {
            "value": {"type": "string", "maxLength": 2000},
            "source_page_ids": {
                "type": "array",
                "items": {"const": page_id},
                "minItems": 1,
                "maxItems": 1,
            },
        },
        "required": ["value", "source_page_ids"],
        "additionalProperties": False,
    }
    return {
        "type": "object",
        "properties": {
            "schema": {"const": DOCUMENT_SCHEMA_REVISION},
            "pages": {
                "type": "array",
                "minItems": 1,
                "maxItems": 1,
                "items": {
                    "type": "object",
                    "properties": {
                        "page_id": {"const": page_id},
                        "status": {"enum": ["readable", "blank", "unreadable"]},
                        "html": {"type": "string", "maxLength": 200_000},
                        "uncertainties": {
                            "type": "array",
                            "maxItems": 100,
                            "items": {"type": "string", "maxLength": 1000},
                        },
                    },
                    "required": ["page_id", "status", "html", "uncertainties"],
                    "additionalProperties": False,
                },
            },
            "metadata": {
                "type": "object",
                "properties": dict.fromkeys(METADATA_KEYS, metadata_value),
                "additionalProperties": False,
            },
        },
        "required": ["schema", "pages", "metadata"],
        "additionalProperties": False,
    }


def document_page_instruction(page_id: str) -> str:
    return (
        "Extract this one source page faithfully into pandary.document.v1. "
        f"The page_id must be exactly {page_id!r}. Preserve reading order, headings, "
        "lists, tables including merged spans, and printed URLs as text. "
        "Use readable, blank, or unreadable status. Mark uncertain handwriting or "
        "ambiguous text in uncertainties without inventing values. Do not summarize, "
        "translate, silently repair, or invent content. Return only one page and metadata "
        "visible on this page. Metadata source_page_ids must contain this page_id only. "
        "All metadata values are strings; total must be an exact decimal string."
    )


def validate_document_page(content: object, page_id: str) -> dict[str, Any]:
    if not isinstance(content, dict):
        raise ValueError("Document page output must be an object")
    if (
        len(json.dumps(content, ensure_ascii=False, allow_nan=False).encode())
        > MAX_DOCUMENT_PAGE_OUTPUT_BYTES
    ):
        raise ValueError("Document page output exceeds the 1 MiB limit")
    parsed = DocumentPayload.model_validate(content)
    if len(parsed.pages) != 1 or parsed.pages[0].page_id != page_id:
        raise ValueError("Document output must contain the exact frozen page")
    page = parsed.pages[0]
    if page.html:
        normalize_content(page.html)
    elif page.status == "readable":
        raise ValueError("A readable document page needs usable content")
    for key, metadata in parsed.metadata.items():
        if not isinstance(metadata.value, str) or metadata.source_page_ids != [page_id]:
            raise ValueError(f"Document metadata {key} must be a string from this page")
    return parsed.model_dump(mode="json", by_alias=True)


def assemble_document_pages(
    ordered_page_ids: list[str], page_outputs: dict[str, dict[str, Any]]
) -> dict[str, Any]:
    pages: list[dict[str, Any]] = []
    metadata: dict[str, dict[str, Any]] = {}
    conflicted: set[str] = set()
    for page_id in ordered_page_ids:
        output = validate_document_page(page_outputs[page_id], page_id)
        pages.extend(output["pages"])
        for key, value in output["metadata"].items():
            if key in conflicted:
                continue
            if key not in metadata:
                metadata[key] = value
            elif metadata[key]["value"] == value["value"]:
                metadata[key]["source_page_ids"].extend(value["source_page_ids"])
            else:
                metadata.pop(key)
                conflicted.add(key)
    return {"schema": DOCUMENT_SCHEMA_REVISION, "pages": pages, "metadata": metadata}
