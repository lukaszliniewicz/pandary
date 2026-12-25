"""seed AI control-plane defaults

Revision ID: d4a6b8297c1f
Revises: 55822917cccb
Create Date: 2026-08-03
"""

import json
import uuid
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "d4a6b8297c1f"
down_revision: str | Sequence[str] | None = "55822917cccb"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TOOLS = (
    (
        "books.lookup",
        "Look up source-attributed book and edition candidates using structured catalogues.",
        "public_reference",
        {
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
    ),
    (
        "web.search",
        "Search the public web using a minimal rewritten query after privacy and budget checks.",
        "sensitive_query",
        {
            "type": "object",
            "properties": {
                "query": {"type": "string", "minLength": 1, "maxLength": 500},
                "limit": {"type": "integer", "minimum": 1, "maximum": 5},
            },
            "required": ["query"],
            "additionalProperties": False,
        },
    ),
    (
        "web.read",
        "Read one policy-approved public HTTPS page as bounded, untrusted external evidence.",
        "public_reference",
        {
            "type": "object",
            "properties": {
                "url": {"type": "string", "format": "uri", "maxLength": 2048},
                "max_characters": {"type": "integer", "minimum": 500, "maximum": 50000},
            },
            "required": ["url"],
            "additionalProperties": False,
        },
    ),
)

ROLES = (
    (
        "quick_digest",
        "Quick visual digest",
        "Identify an object and propose useful searchable properties in as few calls as possible.",
    ),
    (
        "spoken_note_transcription",
        "Spoken-note transcription",
        "Turn capture audio into timestamped text when the endpoint supports it.",
    ),
    (
        "book_enrichment",
        "Book enrichment",
        "Resolve and compare bibliographic candidates using guarded catalogue tools.",
    ),
    (
        "embeddings",
        "Catalogue embeddings",
        "Produce versioned text or image vectors for similarity retrieval.",
    ),
)

TASKS = (
    (
        "visual_identification",
        "Visual identification",
        {"all_of": {"input.image": True, "output.structured": True}},
    ),
    (
        "ocr",
        "Visible text extraction",
        {"all_of": {"input.image": True, "output.structured": True}},
    ),
    (
        "attribute_extraction",
        "Attribute extraction",
        {"all_of": {"input.text": True, "output.structured": True}},
    ),
    (
        "taxonomy_proposal",
        "Taxonomy proposal",
        {"all_of": {"input.text": True, "output.structured": True}},
    ),
    (
        "transcription",
        "Audio transcription",
        {"all_of": {"input.audio": True, "output.text": True}},
    ),
    (
        "book_enrichment",
        "Book enrichment",
        {"all_of": {"input.text": True, "output.structured": True}},
    ),
    (
        "text_embedding",
        "Text embedding",
        {"all_of": {"input.text": True, "embedding.text": True}},
    ),
    (
        "image_embedding",
        "Image embedding",
        {"all_of": {"input.image": True, "embedding.image": True}},
    ),
)


def upgrade() -> None:
    connection = op.get_bind()
    for name, description, privacy_class, input_schema in TOOLS:
        connection.execute(
            sa.text(
                """
                INSERT INTO tool_definition_revisions (
                    id, stable_name, revision, description, input_schema, output_schema,
                    privacy_class, adapter_requirements, activated_at
                ) VALUES (
                    :id, :stable_name, 1, :description, CAST(:input_schema AS jsonb),
                    '{}'::jsonb, :privacy_class, '{}'::jsonb, CURRENT_TIMESTAMP
                )
                ON CONFLICT (stable_name, revision) DO NOTHING
                """
            ),
            {
                "id": uuid.uuid5(uuid.NAMESPACE_URL, f"pandary:tool:{name}:v1"),
                "stable_name": name,
                "description": description,
                "input_schema": json.dumps(input_schema),
                "privacy_class": privacy_class,
            },
        )

    workspace_ids = connection.execute(sa.text("SELECT id FROM workspaces")).scalars().all()
    for workspace_id in workspace_ids:
        for key, display_name, description in ROLES:
            connection.execute(
                sa.text(
                    """
                    INSERT INTO model_roles (
                        id, workspace_id, stable_key, display_name, description
                    ) VALUES (:id, :workspace_id, :stable_key, :display_name, :description)
                    ON CONFLICT (workspace_id, stable_key) DO NOTHING
                    """
                ),
                {
                    "id": uuid.uuid5(
                        uuid.NAMESPACE_URL, f"pandary:{workspace_id}:model-role:{key}"
                    ),
                    "workspace_id": workspace_id,
                    "stable_key": key,
                    "display_name": display_name,
                    "description": description,
                },
            )
        for key, display_name, requirements in TASKS:
            connection.execute(
                sa.text(
                    """
                    INSERT INTO task_contract_revisions (
                        id, workspace_id, stable_key, revision, display_name,
                        input_schema, output_schema, capability_requirements,
                        validation_policy, resource_policy, privacy_class,
                        partial_output_useful, activated_at
                    ) VALUES (
                        :id, :workspace_id, :stable_key, 1, :display_name,
                        '{}'::jsonb, '{}'::jsonb, CAST(:requirements AS jsonb),
                        '{"mode":"schema_and_semantic"}'::jsonb, '{}'::jsonb,
                        'private', true, CURRENT_TIMESTAMP
                    )
                    ON CONFLICT (workspace_id, stable_key, revision) DO NOTHING
                    """
                ),
                {
                    "id": uuid.uuid5(
                        uuid.NAMESPACE_URL, f"pandary:{workspace_id}:task-contract:{key}:v1"
                    ),
                    "workspace_id": workspace_id,
                    "stable_key": key,
                    "display_name": display_name,
                    "requirements": json.dumps(requirements),
                },
            )


def downgrade() -> None:
    connection = op.get_bind()
    workspace_ids = connection.execute(sa.text("SELECT id FROM workspaces")).scalars().all()
    for workspace_id in workspace_ids:
        for key, _, _ in TASKS:
            connection.execute(
                sa.text("DELETE FROM task_contract_revisions WHERE id = :id"),
                {
                    "id": uuid.uuid5(
                        uuid.NAMESPACE_URL, f"pandary:{workspace_id}:task-contract:{key}:v1"
                    )
                },
            )
        for key, _, _ in ROLES:
            connection.execute(
                sa.text("DELETE FROM model_roles WHERE id = :id"),
                {"id": uuid.uuid5(uuid.NAMESPACE_URL, f"pandary:{workspace_id}:model-role:{key}")},
            )
    for name, _, _, _ in TOOLS:
        connection.execute(
            sa.text("DELETE FROM tool_definition_revisions WHERE id = :id"),
            {"id": uuid.uuid5(uuid.NAMESPACE_URL, f"pandary:tool:{name}:v1")},
        )
