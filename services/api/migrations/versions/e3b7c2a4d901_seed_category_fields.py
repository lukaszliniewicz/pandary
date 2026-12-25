"""seed category property suggestions

Revision ID: e3b7c2a4d901
Revises: d2a8f4c6e103

Seed additive category property definitions and suggestions for existing workspaces.
The downgrade intentionally retains these rows: definitions and category policies can
be referenced or edited after upgrade, and this migration cannot safely infer which
rows remain exclusively migration-owned.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "e3b7c2a4d901"
down_revision: str | Sequence[str] | None = "d2a8f4c6e103"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# These values are intentionally local to the migration. Historical revisions must
# not import mutable application defaults.
CATEGORY_FIELD_DEFINITIONS = (
    ("brand", "Brand", "text", {}, True),
    ("model", "Model", "text", {}, True),
    ("part_number", "Part number", "identifier", {}, False),
    ("serial_number", "Serial number", "identifier", {}, False),
    (
        "storage_capacity",
        "Storage capacity",
        "number",
        {"minimum": 0, "units": ["GB", "TB"], "default_unit": "GB"},
        True,
    ),
    (
        "battery_capacity",
        "Battery capacity",
        "number",
        {"minimum": 0, "units": ["mAh"], "default_unit": "mAh"},
        True,
    ),
    ("voltage", "Voltage", "number", {"minimum": 0, "units": ["V"], "default_unit": "V"}, True),
    ("power", "Power", "number", {"minimum": 0, "units": ["W"], "default_unit": "W"}, True),
    (
        "volume_capacity",
        "Volume capacity",
        "number",
        {"minimum": 0, "units": ["mL", "L"], "default_unit": "L"},
        True,
    ),
    ("size", "Size", "text", {}, True),
    ("care_instructions", "Care instructions", "text", {}, False),
    ("connectors", "Connectors", "text", {}, True),
)

CATEGORY_FIELD_SETS = {
    "household": (
        "quantity",
        "colour",
        "material",
        "condition",
        "manufacturer",
        "brand",
        "model",
        "dimensions",
        "volume_capacity",
    ),
    "tools": (
        "quantity",
        "colour",
        "material",
        "condition",
        "manufacturer",
        "brand",
        "model",
        "part_number",
        "serial_number",
        "size",
        "power",
        "voltage",
    ),
    "electronics": (
        "quantity",
        "colour",
        "condition",
        "manufacturer",
        "brand",
        "model",
        "part_number",
        "serial_number",
        "storage_capacity",
        "battery_capacity",
        "voltage",
        "power",
        "connectors",
    ),
    "books-media": ("quantity", "condition", "material", "dimensions"),
    "clothing-accessories": (
        "quantity",
        "colour",
        "material",
        "condition",
        "brand",
        "size",
        "care_instructions",
    ),
}


def _definition_id(workspace_id: uuid.UUID, stable_key: str, revision_number: int) -> uuid.UUID:
    return uuid.uuid5(
        uuid.NAMESPACE_URL,
        f"pandary:category-field:{workspace_id}:{stable_key}:revision:{revision_number}",
    )


def upgrade() -> None:
    connection = op.get_bind()
    workspace_ids = (
        connection.execute(sa.text("SELECT id FROM workspaces ORDER BY id")).scalars().all()
    )
    for workspace_id in workspace_ids:
        active_definitions = connection.execute(
            sa.text(
                """
                SELECT DISTINCT ON (stable_key) id, stable_key
                FROM attribute_definitions
                WHERE workspace_id = :workspace_id AND retired_at IS NULL
                  AND stable_key = ANY(:stable_keys)
                ORDER BY stable_key, revision DESC
                """
            ),
            {
                "workspace_id": workspace_id,
                "stable_keys": [item[0] for item in CATEGORY_FIELD_DEFINITIONS],
            },
        ).all()
        definition_ids = {
            stable_key: definition_id for definition_id, stable_key in active_definitions
        }
        for (
            stable_key,
            display_name,
            value_type,
            value_schema,
            facetable,
        ) in CATEGORY_FIELD_DEFINITIONS:
            if stable_key in definition_ids:
                continue
            latest_revision = connection.execute(
                sa.text(
                    """
                    SELECT revision
                    FROM attribute_definitions
                    WHERE workspace_id = :workspace_id AND stable_key = :stable_key
                    ORDER BY revision DESC
                    LIMIT 1
                    """
                ),
                {"workspace_id": workspace_id, "stable_key": stable_key},
            ).scalar_one_or_none()
            if latest_revision is not None:
                continue
            definition_revision = 1
            definition_id = _definition_id(workspace_id, stable_key, definition_revision)
            connection.execute(
                sa.text(
                    """
                    INSERT INTO attribute_definitions (
                        id, workspace_id, stable_key, revision, display_name, value_type,
                        value_schema, facetable, searchable, display_priority, is_system
                    ) VALUES (
                        :id, :workspace_id, :stable_key, :revision, :display_name, :value_type,
                        CAST(:value_schema AS jsonb), :facetable, true, 40, true
                    ) ON CONFLICT (workspace_id, stable_key, revision) DO NOTHING
                    """
                ),
                {
                    "id": definition_id,
                    "workspace_id": workspace_id,
                    "stable_key": stable_key,
                    "revision": definition_revision,
                    "display_name": display_name,
                    "value_type": value_type,
                    "value_schema": json.dumps(value_schema, separators=(",", ":")),
                    "facetable": facetable,
                },
            )
            active_definition = connection.execute(
                sa.text(
                    """
                    SELECT id
                    FROM attribute_definitions
                    WHERE workspace_id = :workspace_id AND stable_key = :stable_key
                      AND retired_at IS NULL
                    ORDER BY revision DESC
                    LIMIT 1
                    """
                ),
                {"workspace_id": workspace_id, "stable_key": stable_key},
            ).scalar_one_or_none()
            if active_definition is None:
                continue
            definition_ids[stable_key] = active_definition
            connection.execute(
                sa.text(
                    """
                    INSERT INTO node_kind_attributes (
                        workspace_id, node_kind_id, attribute_definition_id, required
                    )
                    SELECT :workspace_id, id, :definition_id, false
                    FROM node_kinds
                    WHERE workspace_id = :workspace_id
                      AND stable_key IN ('item', 'book')
                      AND archived_at IS NULL
                    ON CONFLICT (workspace_id, node_kind_id, attribute_definition_id) DO NOTHING
                    """
                ),
                {"workspace_id": workspace_id, "definition_id": active_definition},
            )

        categories = connection.execute(
            sa.text(
                """
                SELECT id, stable_key, revision
                FROM taxons
                WHERE workspace_id = :workspace_id AND stable_key = ANY(:category_keys)
                  AND parent_id IS NULL AND origin = 'seed'
                  AND governance_state = 'governed' AND archived_at IS NULL
                """
            ),
            {"workspace_id": workspace_id, "category_keys": list(CATEGORY_FIELD_SETS)},
        ).all()
        for category_id, category_key, category_revision in categories:
            has_direct_policy = connection.execute(
                sa.text(
                    """
                    SELECT EXISTS (
                        SELECT 1
                        FROM taxon_attributes
                        WHERE workspace_id = :workspace_id AND taxon_id = :category_id
                    )
                    """
                ),
                {"workspace_id": workspace_id, "category_id": category_id},
            ).scalar_one()
            if has_direct_policy or category_revision > 1:
                continue
            for importance_offset, stable_key in enumerate(CATEGORY_FIELD_SETS[category_key]):
                definition_id = definition_ids.get(stable_key)
                if definition_id is None:
                    active_definition = connection.execute(
                        sa.text(
                            """
                            SELECT id
                            FROM attribute_definitions
                            WHERE workspace_id = :workspace_id AND stable_key = :stable_key
                              AND retired_at IS NULL
                            ORDER BY revision DESC
                            LIMIT 1
                            """
                        ),
                        {"workspace_id": workspace_id, "stable_key": stable_key},
                    ).scalar_one_or_none()
                    if active_definition is None:
                        continue
                    definition_id = active_definition
                    definition_ids[stable_key] = definition_id
                connection.execute(
                    sa.text(
                        """
                        INSERT INTO taxon_attributes (
                            workspace_id, taxon_id, attribute_definition_id,
                            importance, inherited, required
                        ) VALUES (
                            :workspace_id, :category_id, :definition_id,
                            :importance, true, false
                        ) ON CONFLICT (taxon_id, attribute_definition_id) DO NOTHING
                        """
                    ),
                    {
                        "workspace_id": workspace_id,
                        "category_id": category_id,
                        "definition_id": definition_id,
                        "importance": 100 - importance_offset,
                    },
                )


def downgrade() -> None:
    """Keep seeded rows so downgrade cannot discard edited or referenced user data."""
