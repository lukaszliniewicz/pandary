from enum import StrEnum
from typing import Any

from pydantic import BaseModel, Field


class ToolName(StrEnum):
    BOOKS_LOOKUP = "books.lookup"
    WEB_SEARCH = "web.search"
    WEB_READ = "web.read"


class PrivacyClass(StrEnum):
    PUBLIC_REFERENCE = "public_reference"
    SENSITIVE_QUERY = "sensitive_query"


class ToolDefinition(BaseModel):
    name: ToolName
    description: str
    input_schema: dict[str, Any]
    privacy_class: PrivacyClass
    default_timeout_seconds: float = Field(gt=0, le=60)
    default_result_bytes: int = Field(gt=0, le=1_000_000)
    mutates_catalogue: bool = False


TOOL_CATALOGUE = (
    ToolDefinition(
        name=ToolName.BOOKS_LOOKUP,
        description=(
            "Look up source-attributed book and edition candidates using structured catalogues."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "isbn": {"type": "string"},
                "title": {"type": "string"},
                "author": {"type": "string"},
                "limit": {"type": "integer", "minimum": 1, "maximum": 20},
            },
            "anyOf": [{"required": ["isbn"]}, {"required": ["title"]}],
            "additionalProperties": False,
        },
        privacy_class=PrivacyClass.PUBLIC_REFERENCE,
        default_timeout_seconds=10,
        default_result_bytes=128_000,
    ),
    ToolDefinition(
        name=ToolName.WEB_SEARCH,
        description=(
            "Search the public web using a minimal rewritten query after privacy and budget checks."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "query": {"type": "string", "minLength": 1, "maxLength": 500},
                "limit": {"type": "integer", "minimum": 1, "maximum": 5},
                "purpose": {
                    "type": "string",
                    "enum": ["book_metadata", "object_identification", "user_research"],
                },
            },
            "required": ["query"],
            "additionalProperties": False,
        },
        privacy_class=PrivacyClass.SENSITIVE_QUERY,
        default_timeout_seconds=12,
        default_result_bytes=192_000,
    ),
    ToolDefinition(
        name=ToolName.WEB_READ,
        description=(
            "Read one policy-approved public HTTPS page as bounded, untrusted external evidence."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "url": {"type": "string", "format": "uri", "maxLength": 2048},
                "max_characters": {"type": "integer", "minimum": 500, "maximum": 50_000},
            },
            "required": ["url"],
            "additionalProperties": False,
        },
        privacy_class=PrivacyClass.PUBLIC_REFERENCE,
        default_timeout_seconds=12,
        default_result_bytes=256_000,
    ),
)
