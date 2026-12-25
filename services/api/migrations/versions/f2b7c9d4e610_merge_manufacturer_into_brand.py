"""Merge the manufacturer property into brand.

Revision ID: f2b7c9d4e610
Revises: c3f8a1d6b204

Brand survives as the single property for the maker's name. Manufacturer values,
category policies and archetype links move to brand. The downgrade intentionally
retains the merged rows: this migration cannot recover which values were entered
under manufacturer or brand, and splitting them again would invent provenance.
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "f2b7c9d4e610"
down_revision: str | Sequence[str] | None = "c3f8a1d6b204"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # One row per manufacturer definition revision, all pointing at the latest
    # active brand revision in the same workspace. Workspaces without an active
    # brand definition are deliberately absent.
    op.execute(
        """
        CREATE TEMP TABLE _manufacturer_brand_merge ON COMMIT DROP AS
        SELECT brand.workspace_id, brand.id AS brand_id, manufacturer.id AS manufacturer_id
        FROM (
            SELECT DISTINCT ON (workspace_id) workspace_id, id
            FROM attribute_definitions
            WHERE stable_key = 'brand' AND retired_at IS NULL
            ORDER BY workspace_id, revision DESC, id
        ) AS brand
        JOIN attribute_definitions AS manufacturer
          ON manufacturer.workspace_id = brand.workspace_id
         AND manufacturer.stable_key = 'manufacturer'
        """
    )

    # a. Make brand available wherever any manufacturer revision was available.
    op.execute(
        """
        INSERT INTO node_kind_attributes (
            workspace_id, node_kind_id, attribute_definition_id, required
        )
        SELECT DISTINCT pair.workspace_id, link.node_kind_id, pair.brand_id, false
        FROM _manufacturer_brand_merge AS pair
        JOIN node_kind_attributes AS link
          ON link.workspace_id = pair.workspace_id
         AND link.attribute_definition_id = pair.manufacturer_id
        ON CONFLICT (workspace_id, node_kind_id, attribute_definition_id) DO NOTHING
        """
    )

    # b. Rank current values per node across brand and every manufacturer revision.
    # Accepted and edited values are strongest, then proposed, then rejected; a
    # tie keeps brand, and the newest value wins among equally strong manufacturers.
    op.execute(
        """
        CREATE TEMP TABLE _manufacturer_brand_current ON COMMIT DROP AS
        SELECT DISTINCT ON (attribute_value.id)
            attribute_value.id AS value_id,
            attribute_value.workspace_id,
            attribute_value.node_id,
            (attribute_value.attribute_definition_id = pair.brand_id) AS is_brand,
            CASE attribute_value.review_state
                WHEN 'accepted' THEN 2
                WHEN 'edited' THEN 2
                WHEN 'proposed' THEN 1
                ELSE 0
            END AS strength,
            attribute_value.created_at
        FROM node_attribute_values AS attribute_value
        JOIN _manufacturer_brand_merge AS pair
          ON pair.workspace_id = attribute_value.workspace_id
         AND (
                attribute_value.attribute_definition_id = pair.brand_id
                OR attribute_value.attribute_definition_id = pair.manufacturer_id
            )
        WHERE attribute_value.is_current
        ORDER BY attribute_value.id
        """
    )
    op.execute(
        """
        CREATE TEMP TABLE _manufacturer_brand_winners ON COMMIT DROP AS
        SELECT DISTINCT ON (node_id) value_id
        FROM _manufacturer_brand_current
        ORDER BY node_id, strength DESC, is_brand DESC, created_at DESC, value_id DESC
        """
    )
    op.execute(
        """
        UPDATE node_attribute_values AS attribute_value
        SET is_current = false, review_state = 'superseded', updated_at = now()
        WHERE attribute_value.id IN (SELECT value_id FROM _manufacturer_brand_current)
          AND attribute_value.id NOT IN (SELECT value_id FROM _manufacturer_brand_winners)
        """
    )

    # c. Re-point current and historical manufacturer values after the demotion,
    # so the one-current-row constraint cannot be broken.
    op.execute(
        """
        UPDATE node_attribute_values AS attribute_value
        SET attribute_definition_id = pair.brand_id, updated_at = now()
        FROM _manufacturer_brand_merge AS pair
        WHERE attribute_value.workspace_id = pair.workspace_id
          AND attribute_value.attribute_definition_id = pair.manufacturer_id
        """
    )

    # d. Fold category policies into brand, combining importance and flags.
    op.execute(
        """
        CREATE TEMP TABLE _manufacturer_brand_policies ON COMMIT DROP AS
        SELECT
            policy.workspace_id,
            policy.taxon_id,
            pair.brand_id,
            MAX(policy.importance) AS importance,
            bool_or(policy.inherited) AS inherited,
            bool_or(policy.required) AS required
        FROM taxon_attributes AS policy
        JOIN _manufacturer_brand_merge AS pair
          ON pair.workspace_id = policy.workspace_id
         AND pair.manufacturer_id = policy.attribute_definition_id
        GROUP BY policy.workspace_id, policy.taxon_id, pair.brand_id
        """
    )
    op.execute(
        """
        DELETE FROM taxon_attributes AS policy
        USING _manufacturer_brand_merge AS pair
        WHERE policy.workspace_id = pair.workspace_id
          AND policy.attribute_definition_id = pair.manufacturer_id
        """
    )
    op.execute(
        """
        INSERT INTO taxon_attributes (
            workspace_id, taxon_id, attribute_definition_id, importance, inherited, required
        )
        SELECT workspace_id, taxon_id, brand_id, importance, inherited, required
        FROM _manufacturer_brand_policies
        ON CONFLICT (taxon_id, attribute_definition_id) DO UPDATE
        SET importance = GREATEST(taxon_attributes.importance, EXCLUDED.importance),
            inherited = taxon_attributes.inherited OR EXCLUDED.inherited,
            required = taxon_attributes.required OR EXCLUDED.required
        """
    )
    op.execute(
        """
        UPDATE taxons AS taxon
        SET revision = taxon.revision + 1
        FROM _manufacturer_brand_policies AS policy
        WHERE taxon.workspace_id = policy.workspace_id
          AND taxon.id = policy.taxon_id
        """
    )

    # e. A system brand definition must offer the catalogue filter that manufacturer
    # did not, without lowering an administrator's higher priority.
    op.execute(
        """
        UPDATE attribute_definitions AS brand
        SET facetable = true,
            display_priority = GREATEST(brand.display_priority, 60)
        FROM (
            SELECT DISTINCT workspace_id, brand_id
            FROM _manufacturer_brand_merge
        ) AS pair
        WHERE brand.workspace_id = pair.workspace_id
          AND brand.id = pair.brand_id
          AND brand.is_system
        """
    )

    # f. Retire manufacturer. Its archetype links remain for historical inspection.
    op.execute(
        """
        UPDATE attribute_definitions AS manufacturer
        SET retired_at = now()
        FROM _manufacturer_brand_merge AS pair
        WHERE manufacturer.workspace_id = pair.workspace_id
          AND manufacturer.id = pair.manufacturer_id
          AND manufacturer.retired_at IS NULL
        """
    )

    # g. Rebuild the affected projection attributes. The update targets the watched
    # attributes column, so the search-vector trigger fires for every changed row.
    op.execute(
        """
        UPDATE catalogue_documents AS document
        SET attributes = (document.attributes - 'brand' - 'manufacturer') ||
            COALESCE(
                (
                    SELECT jsonb_build_object('brand', attribute_value.value)
                    FROM node_attribute_values AS attribute_value
                    WHERE attribute_value.workspace_id = document.workspace_id
                      AND attribute_value.node_id = document.node_id
                      AND attribute_value.attribute_definition_id = pair.brand_id
                      AND attribute_value.is_current
                      AND attribute_value.review_state NOT IN ('rejected', 'superseded')
                    LIMIT 1
                ),
                '{}'::jsonb
            )
        FROM (
            SELECT DISTINCT workspace_id, brand_id
            FROM _manufacturer_brand_merge
        ) AS pair
        WHERE document.workspace_id = pair.workspace_id
          AND (document.attributes ? 'manufacturer' OR document.attributes ? 'brand')
        """
    )


def downgrade() -> None:
    # The merge cannot be reversed without guessing which value belonged to which key.
    pass
