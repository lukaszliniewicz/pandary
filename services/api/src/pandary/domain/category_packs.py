"""Versioned, declarative Category packs.

The small starter vocabulary is seeded with each workspace.  Packs are an
explicit admin action instead: their manifests are bundled with the service and
the exact accepted revision is recorded, but no data migration materializes a
pack for every installation.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Literal

from sqlalchemy import Text, cast, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from pandary.db.models import (
    CategoryPackInstallation,
    NodeReclassificationSet,
    NodeTaxonValue,
    SavedView,
    Taxon,
)
from pandary.domain.taxonomy import normalized_category_key, normalized_category_name

PACK_ID_NAMESPACE = uuid.uuid5(uuid.NAMESPACE_URL, "pandary:category-pack:v1")


@dataclass(frozen=True, slots=True)
class CategoryPackEntry:
    stable_key: str
    display_name: str
    parent_stable_key: str
    sort_order: int


@dataclass(frozen=True, slots=True)
class CategoryPackManifest:
    key: str
    display_name: str
    description: str
    revision: str
    entries: tuple[CategoryPackEntry, ...]

    @property
    def digest(self) -> str:
        payload = {
            "key": self.key,
            "display_name": self.display_name,
            "description": self.description,
            "revision": self.revision,
            "entries": [
                {
                    "stable_key": entry.stable_key,
                    "display_name": entry.display_name,
                    "parent_stable_key": entry.parent_stable_key,
                    "sort_order": entry.sort_order,
                }
                for entry in self.entries
            ],
        }
        return hashlib.sha256(
            json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()


def _entries(
    pack_key: str,
    parent_key: str,
    names: tuple[str, ...],
) -> tuple[CategoryPackEntry, ...]:
    return tuple(
        CategoryPackEntry(
            stable_key=f"pack-{pack_key}-{name.casefold().replace(' ', '-')}",
            display_name=name,
            parent_stable_key=parent_key,
            sort_order=position,
        )
        for position, name in enumerate(names)
    )


def _root_and_children(
    pack_key: str,
    root_name: str,
    parent_key: str | None,
    child_names: tuple[str, ...],
) -> tuple[CategoryPackEntry, ...]:
    root_key = f"pack-{pack_key}-{root_name.casefold().replace(' ', '-')}"
    # A root with no starter anchor is valid; all other entries are shallow
    # immediate leaves beneath it.
    root_parent = parent_key or ""
    root = CategoryPackEntry(root_key, root_name, root_parent, 0)
    return (root, *_entries(pack_key, root_key, child_names))


# Keep the five universal starter Categories in bootstrap.py untouched.  The
# packs deliberately stay shallow and are useful as immediate choices rather
# than an encyclopaedia pretending to know a household before it is inspected.
_HOUSEHOLD = _entries(
    "household",
    "household",
    (
        "Cleaning",
        "Bedding",
        "Bathroom",
        "Furniture",
        "Decor",
        "Storage",
        "Laundry",
        "Home maintenance",
    ),
)
_ELECTRONICS = _entries(
    "electronics",
    "electronics",
    (
        "Devices",
        "Computing",
        "Cables and adapters",
        "Audio",
        "Cameras",
        "Lighting",
        "Batteries",
        "Networking",
    ),
)
_TOOLS = _entries(
    "tools",
    "tools",
    (
        "Hand tools",
        "Power tools",
        "Measuring",
        "Fasteners",
        "Painting",
        "Garden tools",
        "Workshop safety",
        "Hardware",
    ),
)
_CLOTHING = _entries(
    "clothing",
    "clothing-accessories",
    (
        "Tops",
        "Trousers and skirts",
        "Outerwear",
        "Footwear",
        "Bags",
        "Jewellery",
        "Accessories",
        "Sportswear",
    ),
)
_BOOKS_MEDIA = _entries(
    "books-media",
    "books-media",
    ("Books", "Magazines", "Music", "Films", "Games", "Software", "Discs", "Print ephemera"),
)
_DOCUMENTS = _root_and_children(
    "documents",
    "Documents",
    None,
    (
        "Personal records",
        "Bills",
        "Manuals",
        "Warranties",
        "Photographs",
        "Letters",
        "Receipts",
        "Invoices",
        "Contracts and agreements",
    ),
)
_KITCHEN = _root_and_children(
    "kitchen",
    "Kitchen",
    "household",
    ("Kitchenware", "Cookware", "Tableware", "Food storage", "Appliances", "Pantry", "Baking"),
)
_HOBBY_CRAFT = _root_and_children(
    "hobby-craft",
    "Hobby and craft",
    None,
    (
        "Craft supplies",
        "Art materials",
        "Sewing",
        "Collectibles",
        "Board games",
        "Sports equipment",
        "Musical instruments",
    ),
)

CATEGORY_PACKS: tuple[CategoryPackManifest, ...] = (
    CategoryPackManifest(
        "household", "Household", "Useful everyday household categories.", "1", _HOUSEHOLD
    ),
    CategoryPackManifest(
        "electronics",
        "Electronics",
        "Devices, power, accessories, and connectivity.",
        "1",
        _ELECTRONICS,
    ),
    CategoryPackManifest(
        "tools", "Tools & workshop", "Common workshop, repair, and garden tools.", "1", _TOOLS
    ),
    CategoryPackManifest(
        "clothing", "Clothing", "Wearables, bags, and personal accessories.", "1", _CLOTHING
    ),
    CategoryPackManifest(
        "documents", "Documents", "Personal papers and records kept for reference.", "2", _DOCUMENTS
    ),
    CategoryPackManifest(
        "books-media",
        "Books & media",
        "Reading, listening, viewing, and game collections.",
        "1",
        _BOOKS_MEDIA,
    ),
    CategoryPackManifest(
        "kitchen", "Kitchen", "Cooking, serving, storage, and pantry essentials.", "1", _KITCHEN
    ),
    CategoryPackManifest(
        "hobby-craft",
        "Hobby & craft",
        "Creative supplies, collections, play, and sport.",
        "1",
        _HOBBY_CRAFT,
    ),
)


def validate_category_pack_catalogue(
    manifests: tuple[CategoryPackManifest, ...] = CATEGORY_PACKS,
) -> None:
    """Reject a bundled catalogue before it can become a DB/API mismatch."""

    seen_pack_keys: set[str] = set()
    for manifest in manifests:
        normalized_pack_key = normalized_category_key(manifest.key)
        if (
            normalized_pack_key != manifest.key
            or len(manifest.key) > 80
            or manifest.key in seen_pack_keys
        ):
            raise ValueError(f"Invalid or duplicate category pack key: {manifest.key}")
        if not manifest.revision.strip() or len(manifest.revision) > 80:
            raise ValueError(f"Invalid category pack revision: {manifest.key}")
        if not manifest.display_name.strip() or len(manifest.display_name) > 240:
            raise ValueError(f"Invalid category pack display name: {manifest.key}")
        if not manifest.description.strip() or len(manifest.description) > 1_000:
            raise ValueError(f"Invalid category pack description: {manifest.key}")
        seen_pack_keys.add(manifest.key)
        seen_entries: set[str] = set()
        known_parents: set[str] = {
            entry.parent_stable_key
            for entry in manifest.entries
            if entry.parent_stable_key
            and not entry.parent_stable_key.startswith(f"pack-{manifest.key}-")
        }
        sibling_orders: set[tuple[str, int]] = set()
        sibling_names: set[tuple[str, str]] = set()
        for entry in manifest.entries:
            if not entry.stable_key.startswith(f"pack-{manifest.key}-"):
                raise ValueError(f"Pack entry has an invalid namespace: {entry.stable_key}")
            if (
                normalized_category_key(entry.stable_key) != entry.stable_key
                or len(entry.stable_key) > 160
            ):
                raise ValueError(f"Invalid Category key: {entry.stable_key}")
            if not entry.display_name.strip() or len(entry.display_name) > 240:
                raise ValueError(f"Invalid Category display name: {entry.stable_key}")
            normalized_name = normalized_category_name(entry.display_name)
            if entry.parent_stable_key and (
                len(entry.parent_stable_key) > 160
                or normalized_category_key(entry.parent_stable_key) != entry.parent_stable_key
            ):
                raise ValueError(f"Invalid Category parent key: {entry.stable_key}")
            if not isinstance(entry.sort_order, int) or isinstance(entry.sort_order, bool):
                raise ValueError(f"Invalid Category sort order: {entry.stable_key}")
            if entry.sort_order < 0:
                raise ValueError(f"Invalid Category sort order: {entry.stable_key}")
            if entry.stable_key in seen_entries:
                raise ValueError(f"Duplicate Category key: {entry.stable_key}")
            if entry.parent_stable_key and entry.parent_stable_key not in known_parents:
                raise ValueError(f"Parent must precede its child: {entry.stable_key}")
            if (entry.parent_stable_key, entry.sort_order) in sibling_orders:
                raise ValueError(f"Duplicate sibling order: {entry.stable_key}")
            sibling_name = (entry.parent_stable_key, normalized_name)
            if sibling_name in sibling_names:
                raise ValueError(f"Duplicate sibling name: {entry.stable_key}")
            seen_entries.add(entry.stable_key)
            known_parents.add(entry.stable_key)
            sibling_orders.add((entry.parent_stable_key, entry.sort_order))
            sibling_names.add(sibling_name)


validate_category_pack_catalogue()


def category_pack_manifest(pack_key: str) -> CategoryPackManifest | None:
    return next((manifest for manifest in CATEGORY_PACKS if manifest.key == pack_key), None)


def category_pack_category_id(
    workspace_id: uuid.UUID,
    manifest: CategoryPackManifest,
    stable_key: str,
) -> uuid.UUID:
    return uuid.uuid5(PACK_ID_NAMESPACE, f"{workspace_id}:{manifest.key}:{stable_key}")


def pack_removal_archive_operation_id(
    removal_operation_id: uuid.UUID,
    category_id: uuid.UUID,
) -> uuid.UUID:
    return uuid.uuid5(removal_operation_id, str(category_id))


async def _load_installation(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    pack_key: str,
    for_update: bool = False,
) -> CategoryPackInstallation | None:
    query = select(CategoryPackInstallation).where(
        CategoryPackInstallation.workspace_id == workspace_id,
        CategoryPackInstallation.pack_key == pack_key,
    )
    if for_update:
        query = query.with_for_update().execution_options(populate_existing=True)
    installation: CategoryPackInstallation | None = await session.scalar(query)
    return installation


def _is_removal_archived(
    category: Taxon,
    removal_operation_id: uuid.UUID | None,
) -> bool:
    return (
        removal_operation_id is not None
        and category.archived_at is not None
        and category.archive_operation_id
        == pack_removal_archive_operation_id(removal_operation_id, category.id)
    )


def _manifest_revision_key(revision: str) -> tuple[int, int | str]:
    return (0, int(revision)) if revision.isdigit() else (1, revision)


@dataclass(frozen=True, slots=True)
class CategoryPackPreviewEntry:
    stable_key: str
    display_name: str
    category_id: uuid.UUID
    parent_stable_key: str | None
    parent_id: uuid.UUID | None
    path: tuple[str, ...]
    action: Literal[
        "create",
        "reuse",
        "noop",
        "conflict",
        "restore",
        "leave_archived",
    ]
    reason: str | None = None
    remediation: str | None = None


@dataclass(frozen=True, slots=True)
class CategoryPackPreview:
    manifest: CategoryPackManifest
    installation: CategoryPackInstallation | None
    entries: tuple[CategoryPackPreviewEntry, ...]
    conflicts: tuple[dict[str, str], ...]
    restorable_operation_id: uuid.UUID | None = None

    @property
    def can_import(self) -> bool:
        return not self.conflicts

    @property
    def is_noop(self) -> bool:
        return self.installation is not None and all(
            entry.action == "noop" for entry in self.entries
        )


@dataclass(frozen=True, slots=True)
class CategoryPackUpdateEntry:
    stable_key: str
    display_name: str
    category_id: uuid.UUID
    parent_stable_key: str | None
    parent_id: uuid.UUID | None
    path: tuple[str, ...]
    reason: str | None = None


def _plan_digest(category_ids: Iterable[uuid.UUID]) -> str:
    """Identify what a plan changes, so that only what was shown gets applied."""
    return hashlib.sha256(",".join(sorted(map(str, category_ids))).encode()).hexdigest()


@dataclass(frozen=True, slots=True)
class CategoryPackUpdatePlan:
    manifest: CategoryPackManifest
    installation: CategoryPackInstallation
    added: tuple[CategoryPackUpdateEntry, ...]
    left_alone: tuple[CategoryPackUpdateEntry, ...]

    @property
    def digest(self) -> str:
        return _plan_digest(entry.category_id for entry in self.added)


@dataclass(frozen=True, slots=True)
class CategoryPackRemovalEntry:
    stable_key: str
    display_name: str
    category_id: uuid.UUID
    parent_stable_key: str | None
    parent_id: uuid.UUID | None
    path: tuple[str, ...]
    reason: str
    count: int


@dataclass(frozen=True, slots=True)
class CategoryPackRemovalPlan:
    manifest: CategoryPackManifest
    installation: CategoryPackInstallation
    archived: tuple[CategoryPackRemovalEntry, ...]
    kept: tuple[CategoryPackRemovalEntry, ...]

    @property
    def digest(self) -> str:
        return _plan_digest(entry.category_id for entry in self.archived)


def _conflict(stable_key: str, reason: str, remediation: str) -> tuple[str, str, str]:
    return stable_key, reason, remediation


async def preview_category_pack(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    manifest: CategoryPackManifest,
) -> CategoryPackPreview:
    """Classify a manifest without changing the category tree."""

    categories = list(
        await session.scalars(
            select(Taxon).where(Taxon.workspace_id == workspace_id).order_by(Taxon.id)
        )
    )
    by_key = {category.stable_key: category for category in categories}
    stored_installation = await _load_installation(
        session, workspace_id=workspace_id, pack_key=manifest.key
    )
    installation = (
        stored_installation
        if stored_installation is not None and stored_installation.removed_at is None
        else None
    )
    previous_removal_operation_id = (
        stored_installation.removed_operation_id
        if stored_installation is not None and stored_installation.removed_at is not None
        else None
    )
    global_conflicts: list[dict[str, str]] = []
    if installation is not None and (
        installation.manifest_revision != manifest.revision
        or installation.manifest_digest != manifest.digest
    ):
        global_conflicts.append(
            {
                "reason": "installed_manifest_mismatch",
                "remediation": (
                    "This workspace already installed a different pack revision; review it "
                    "before an explicit upgrade."
                ),
            }
        )

    paths_by_id: dict[uuid.UUID, tuple[str, ...]] = {}

    def path_for(category: Taxon) -> tuple[str, ...]:
        if category.id in paths_by_id:
            return paths_by_id[category.id]
        visited: set[uuid.UUID] = set()
        parts: list[str] = []
        current: Taxon | None = category
        while current is not None and current.id not in visited:
            visited.add(current.id)
            parts.append(current.display_name)
            current = next((value for value in categories if value.id == current.parent_id), None)
        rendered = tuple(reversed(parts))
        paths_by_id[category.id] = rendered
        return rendered

    entries: list[CategoryPackPreviewEntry] = []
    conflicts = list(global_conflicts)
    left_archived_keys: set[str] = set()
    for spec in manifest.entries:
        parent = by_key.get(spec.parent_stable_key) if spec.parent_stable_key else None
        expected_id = category_pack_category_id(workspace_id, manifest, spec.stable_key)
        entry_conflict: tuple[str, str, str] | None = None
        existing = by_key.get(spec.stable_key)
        parent_restorable = (
            parent is not None
            and _is_removal_archived(parent, previous_removal_operation_id)
            and parent.stable_key not in left_archived_keys
        )
        parent_archived = (
            parent is not None and parent.archived_at is not None and not parent_restorable
        )
        restorable = (
            existing is not None
            and _is_removal_archived(existing, previous_removal_operation_id)
            and not parent_archived
        )
        # An archived Category under an archived parent stays where the person put it.
        leave_archived = (
            existing is not None
            and existing.archived_at is not None
            and previous_removal_operation_id is not None
            and not restorable
        )
        if leave_archived:
            left_archived_keys.add(spec.stable_key)
        if (
            spec.parent_stable_key
            and not leave_archived
            and (parent is None or parent.governance_state != "governed" or parent_archived)
        ):
            entry_conflict = _conflict(
                spec.stable_key,
                "inactive_or_missing_parent",
                "Restore or create an active governed parent Category with the required "
                "stable key.",
            )
        expected_parent_id = parent.id if parent is not None else None
        if entry_conflict is None and existing is not None:
            if existing.governance_state != "governed":
                entry_conflict = _conflict(
                    spec.stable_key,
                    "legacy_stable_key",
                    "Choose another pack or migrate the legacy Category outside this import.",
                )
            elif leave_archived or restorable:
                pass
            elif existing.archived_at is not None:
                entry_conflict = _conflict(
                    spec.stable_key,
                    "archived_stable_key",
                    "Restore or rename the archived Category before importing this pack.",
                )
            elif (
                existing.normalized_name != normalized_category_name(spec.display_name)
                or existing.parent_id != expected_parent_id
            ):
                entry_conflict = _conflict(
                    spec.stable_key,
                    "manifest_identity_changed",
                    "Restore the pack Category's original name and parent, or resolve it "
                    "manually before importing.",
                )
        if entry_conflict is None and existing is None:
            sibling = next(
                (
                    category
                    for category in categories
                    if category.parent_id == expected_parent_id
                    and category.normalized_name == normalized_category_name(spec.display_name)
                    and category.stable_key != spec.stable_key
                ),
                None,
            )
            if sibling is not None:
                entry_conflict = _conflict(
                    spec.stable_key,
                    "normalized_sibling_collision",
                    "Rename, reparent, or archive the colliding sibling Category before importing.",
                )
        if entry_conflict is None and existing is None:
            id_collision = next(
                (
                    category
                    for category in categories
                    if category.id == expected_id and category.stable_key != spec.stable_key
                ),
                None,
            )
            if id_collision is not None:
                entry_conflict = _conflict(
                    spec.stable_key,
                    "deterministic_id_collision",
                    "Resolve the Category using this pack's deterministic identifier before "
                    "importing.",
                )

        if entry_conflict is not None:
            _, reason, remediation = entry_conflict
            conflicts.append(
                {"stable_key": spec.stable_key, "reason": reason, "remediation": remediation}
            )
            entry_action: Literal[
                "create", "reuse", "noop", "conflict", "restore", "leave_archived"
            ] = "conflict"
            category_id = existing.id if existing is not None else expected_id
        elif existing is None:
            entry_action = "create"
            category_id = expected_id
        elif leave_archived:
            entry_action = "leave_archived"
            category_id = existing.id
        elif restorable:
            entry_action = "restore"
            category_id = existing.id
        elif installation is not None and not global_conflicts:
            entry_action = "noop"
            category_id = existing.id
        else:
            entry_action = "reuse"
            category_id = existing.id

        parent_path = path_for(parent) if parent is not None else ()
        entries.append(
            CategoryPackPreviewEntry(
                stable_key=spec.stable_key,
                display_name=spec.display_name,
                category_id=category_id,
                parent_stable_key=spec.parent_stable_key or None,
                parent_id=expected_parent_id,
                path=(*parent_path, spec.display_name),
                action=entry_action,
                reason=entry_conflict[1] if entry_conflict else None,
                remediation=entry_conflict[2] if entry_conflict else None,
            )
        )
        # A new manifest item becomes an addressable parent for later entries.
        if existing is None and entry_conflict is None:
            by_key[spec.stable_key] = Taxon(
                id=expected_id,
                workspace_id=workspace_id,
                stable_key=spec.stable_key,
                display_name=spec.display_name,
                normalized_name=normalized_category_name(spec.display_name),
                parent_id=expected_parent_id,
                sort_order=spec.sort_order,
                origin="user",
                governance_state="governed",
            )
            categories.append(by_key[spec.stable_key])
    return CategoryPackPreview(
        manifest,
        installation,
        tuple(entries),
        tuple(conflicts),
        previous_removal_operation_id,
    )


async def import_category_pack(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    account_id: uuid.UUID,
    operation_id: uuid.UUID,
    preview: CategoryPackPreview,
) -> tuple[CategoryPackInstallation, list[Taxon], bool]:
    """Apply a conflict-free preview.  The caller owns the tree lock/transaction."""

    if not preview.can_import:
        raise ValueError("Cannot import a conflicting Category pack preview")
    if preview.is_noop:
        assert preview.installation is not None
        return preview.installation, [], True

    categories: list[Taxon] = []
    fresh_category_ids: set[uuid.UUID] = set()
    entries_by_key = {entry.stable_key: entry for entry in preview.entries}
    existing_categories = list(
        await session.scalars(select(Taxon).where(Taxon.workspace_id == workspace_id))
    )
    existing_by_key = {category.stable_key: category for category in existing_categories}
    restoring_ids = {entry.category_id for entry in preview.entries if entry.action == "restore"}
    for category in existing_categories:
        if category.id in restoring_ids:
            category.archived_at = None
            category.archive_operation_id = None
            category.revision += 1
    for spec in preview.manifest.entries:
        existing = existing_by_key.get(spec.stable_key)
        if existing is not None:
            categories.append(existing)
            continue
        entry = entries_by_key[spec.stable_key]
        category = Taxon(
            id=entry.category_id,
            workspace_id=workspace_id,
            parent_id=entry.parent_id,
            stable_key=spec.stable_key,
            display_name=spec.display_name,
            normalized_name=normalized_category_name(spec.display_name),
            sort_order=spec.sort_order,
            origin="user",
            governance_state="governed",
        )
        session.add(category)
        # Entries are validated in parent-before-child order.  Flushing each
        # new parent keeps the database foreign-key ordering explicit without
        # adding ORM relationships to the long-lived Taxon model.
        await session.flush()
        existing_by_key[spec.stable_key] = category
        categories.append(category)
        fresh_category_ids.add(category.id)
    if preview.manifest.key == "documents" and fresh_category_ids:
        from pandary.domain.category_fields import seed_default_category_fields

        await seed_default_category_fields(
            session, workspace_id, fresh_category_ids=frozenset(fresh_category_ids)
        )
    now = datetime.now(UTC)
    installation = await _load_installation(
        session, workspace_id=workspace_id, pack_key=preview.manifest.key, for_update=True
    )
    if installation is not None:
        was_removed = installation.removed_at is not None
        installation.manifest_revision = preview.manifest.revision
        installation.manifest_digest = preview.manifest.digest
        installation.ledger_revision += 1
        installation.removed_at = None
        installation.removed_operation_id = None
        installation.last_account_id = account_id
        installation.last_operation_id = operation_id
        if was_removed:
            installation.installed_at = now
    else:
        installation = CategoryPackInstallation(
            id=uuid.uuid7(),
            workspace_id=workspace_id,
            pack_key=preview.manifest.key,
            manifest_revision=preview.manifest.revision,
            manifest_digest=preview.manifest.digest,
            ledger_revision=1,
            installed_at=now,
            last_account_id=account_id,
            last_operation_id=operation_id,
        )
        session.add(installation)
    await session.flush()
    await session.refresh(installation)
    return installation, categories, False


async def preview_category_pack_update(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    manifest: CategoryPackManifest,
) -> CategoryPackUpdatePlan:
    categories = list(
        await session.scalars(
            select(Taxon).where(Taxon.workspace_id == workspace_id).order_by(Taxon.id)
        )
    )
    by_key = {category.stable_key: category for category in categories}
    installation = await _load_installation(
        session, workspace_id=workspace_id, pack_key=manifest.key
    )
    if installation is None or installation.removed_at is not None:
        raise ValueError("Category pack is not installed")
    if installation.manifest_digest != manifest.digest and _manifest_revision_key(
        manifest.revision
    ) < _manifest_revision_key(installation.manifest_revision):
        raise ValueError("The shipped Category pack manifest is older than the installed one")

    paths_by_id: dict[uuid.UUID, tuple[str, ...]] = {}

    def path_for(category: Taxon) -> tuple[str, ...]:
        if category.id in paths_by_id:
            return paths_by_id[category.id]
        visited: set[uuid.UUID] = set()
        parts: list[str] = []
        current: Taxon | None = category
        while current is not None and current.id not in visited:
            visited.add(current.id)
            parts.append(current.display_name)
            current = next((value for value in categories if value.id == current.parent_id), None)
        rendered = tuple(reversed(parts))
        paths_by_id[category.id] = rendered
        return rendered

    added: list[CategoryPackUpdateEntry] = []
    left_alone: list[CategoryPackUpdateEntry] = []
    for spec in manifest.entries:
        parent = by_key.get(spec.parent_stable_key) if spec.parent_stable_key else None
        expected_id = category_pack_category_id(workspace_id, manifest, spec.stable_key)
        expected_parent_id = parent.id if parent is not None else None
        existing = by_key.get(spec.stable_key)
        reason: str | None = None
        if existing is not None:
            if existing.governance_state != "governed":
                reason = "legacy_stable_key"
            elif existing.archived_at is not None:
                reason = "archived_stable_key"
            elif (
                existing.normalized_name != normalized_category_name(spec.display_name)
                or existing.parent_id != expected_parent_id
            ):
                reason = "manifest_identity_changed"
            else:
                reason = "already_present"
            left_alone.append(
                CategoryPackUpdateEntry(
                    stable_key=spec.stable_key,
                    display_name=existing.display_name,
                    category_id=existing.id,
                    parent_stable_key=spec.parent_stable_key or None,
                    parent_id=existing.parent_id,
                    path=path_for(existing),
                    reason=reason,
                )
            )
            continue
        reason = None
        if spec.parent_stable_key and (
            parent is None
            or parent.archived_at is not None
            or parent.governance_state != "governed"
        ):
            reason = "inactive_or_missing_parent"
        if reason is None:
            sibling = next(
                (
                    category
                    for category in categories
                    if category.parent_id == expected_parent_id
                    and category.normalized_name == normalized_category_name(spec.display_name)
                    and category.stable_key != spec.stable_key
                ),
                None,
            )
            if sibling is not None:
                reason = "normalized_sibling_collision"
        if reason is None:
            id_collision = next(
                (
                    category
                    for category in categories
                    if category.id == expected_id and category.stable_key != spec.stable_key
                ),
                None,
            )
            if id_collision is not None:
                reason = "deterministic_id_collision"
        parent_path = path_for(parent) if parent is not None else ()
        if reason is not None:
            left_alone.append(
                CategoryPackUpdateEntry(
                    stable_key=spec.stable_key,
                    display_name=spec.display_name,
                    category_id=expected_id,
                    parent_stable_key=spec.parent_stable_key or None,
                    parent_id=expected_parent_id,
                    path=(*parent_path, spec.display_name),
                    reason=reason,
                )
            )
            continue
        planned = Taxon(
            id=expected_id,
            workspace_id=workspace_id,
            stable_key=spec.stable_key,
            display_name=spec.display_name,
            normalized_name=normalized_category_name(spec.display_name),
            parent_id=expected_parent_id,
            sort_order=spec.sort_order,
            origin="user",
            governance_state="governed",
        )
        by_key[spec.stable_key] = planned
        categories.append(planned)
        added.append(
            CategoryPackUpdateEntry(
                stable_key=spec.stable_key,
                display_name=spec.display_name,
                category_id=expected_id,
                parent_stable_key=spec.parent_stable_key or None,
                parent_id=expected_parent_id,
                path=(*parent_path, spec.display_name),
            )
        )
    return CategoryPackUpdatePlan(
        manifest=manifest,
        installation=installation,
        added=tuple(added),
        left_alone=tuple(left_alone),
    )


async def apply_category_pack_update(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    account_id: uuid.UUID,
    operation_id: uuid.UUID,
    plan: CategoryPackUpdatePlan,
) -> CategoryPackInstallation:
    installation = await _load_installation(
        session, workspace_id=workspace_id, pack_key=plan.manifest.key, for_update=True
    )
    if installation is None or installation.removed_at is not None:
        raise ValueError("Category pack is not installed")
    entries_by_key = {entry.stable_key: entry for entry in plan.added}
    fresh_category_ids: set[uuid.UUID] = set()
    for spec in plan.manifest.entries:
        entry = entries_by_key.get(spec.stable_key)
        if entry is None:
            continue
        category = Taxon(
            id=entry.category_id,
            workspace_id=workspace_id,
            parent_id=entry.parent_id,
            stable_key=spec.stable_key,
            display_name=spec.display_name,
            normalized_name=normalized_category_name(spec.display_name),
            sort_order=spec.sort_order,
            origin="user",
            governance_state="governed",
        )
        session.add(category)
        await session.flush()
        fresh_category_ids.add(category.id)
    if plan.manifest.key == "documents" and fresh_category_ids:
        from pandary.domain.category_fields import seed_default_category_fields

        await seed_default_category_fields(
            session, workspace_id, fresh_category_ids=frozenset(fresh_category_ids)
        )
    installation.manifest_revision = plan.manifest.revision
    installation.manifest_digest = plan.manifest.digest
    installation.ledger_revision += 1
    installation.last_account_id = account_id
    installation.last_operation_id = operation_id
    await session.flush()
    await session.refresh(installation)
    return installation


async def _indirect_category_uses(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    category_ids: set[uuid.UUID],
) -> tuple[Counter[uuid.UUID], Counter[uuid.UUID]]:
    """Count saved views and undecided corrections that would break without a Category."""
    views: Counter[uuid.UUID] = Counter()
    corrections: Counter[uuid.UUID] = Counter()
    if not category_ids:
        return views, corrections
    by_text = {str(category_id): category_id for category_id in category_ids}
    for value in await session.scalars(
        select(SavedView.query["category_id"].astext).where(
            SavedView.workspace_id == workspace_id,
            SavedView.query["category_id"].astext.in_(by_text),
        )
    ):
        views[by_text[value]] += 1
    for snapshot in await session.scalars(
        select(cast(NodeReclassificationSet.candidate_snapshot, Text)).where(
            NodeReclassificationSet.workspace_id == workspace_id,
            NodeReclassificationSet.state == "proposed",
        )
    ):
        corrections.update(
            category_id for text_id, category_id in by_text.items() if text_id in snapshot
        )
    return views, corrections


async def preview_category_pack_removal(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    manifest: CategoryPackManifest,
) -> CategoryPackRemovalPlan:
    categories = list(
        await session.scalars(
            select(Taxon).where(Taxon.workspace_id == workspace_id).order_by(Taxon.id)
        )
    )
    by_id = {category.id: category for category in categories}
    installation = await _load_installation(
        session, workspace_id=workspace_id, pack_key=manifest.key
    )
    if installation is None or installation.removed_at is not None:
        raise ValueError("Category pack is not installed")
    pack_categories = [
        category
        for category in categories
        if category.stable_key.startswith(f"pack-{manifest.key}-")
        and category.id == category_pack_category_id(workspace_id, manifest, category.stable_key)
    ]
    pack_ids = {category.id for category in pack_categories}
    usage_counts: dict[uuid.UUID, int] = {}
    if pack_ids:
        rows = (
            await session.execute(
                select(
                    NodeTaxonValue.taxon_id,
                    func.count(func.distinct(NodeTaxonValue.node_id)),
                )
                .where(
                    NodeTaxonValue.workspace_id == workspace_id,
                    NodeTaxonValue.taxon_id.in_(pack_ids),
                    NodeTaxonValue.is_current,
                    NodeTaxonValue.review_state.in_(["accepted", "edited", "proposed"]),
                )
                .group_by(NodeTaxonValue.taxon_id)
            )
        ).all()
        usage_counts = {taxon_id: int(count) for taxon_id, count in rows}
    view_counts, correction_counts = await _indirect_category_uses(
        session, workspace_id=workspace_id, category_ids=pack_ids
    )

    children_by_parent: dict[uuid.UUID, list[Taxon]] = {}
    for category in categories:
        if category.parent_id is not None:
            children_by_parent.setdefault(category.parent_id, []).append(category)

    depths: dict[uuid.UUID, int] = {}

    def depth(category: Taxon) -> int:
        if category.id in depths:
            return depths[category.id]
        value = 0
        current = category
        visited: set[uuid.UUID] = set()
        while current.parent_id is not None and current.id not in visited:
            visited.add(current.id)
            parent = by_id.get(current.parent_id)
            if parent is None:
                break
            value += 1
            current = parent
        depths[category.id] = value
        return value

    paths: dict[uuid.UUID, tuple[str, ...]] = {}

    def path_for(category: Taxon) -> tuple[str, ...]:
        if category.id in paths:
            return paths[category.id]
        visited: set[uuid.UUID] = set()
        parts: list[str] = []
        current: Taxon | None = category
        while current is not None and current.id not in visited:
            visited.add(current.id)
            parts.append(current.display_name)
            current = by_id.get(current.parent_id) if current.parent_id else None
        rendered = tuple(reversed(parts))
        paths[category.id] = rendered
        return rendered

    decisions: dict[uuid.UUID, tuple[str, str, int]] = {}
    for category in sorted(pack_categories, key=lambda value: (-depth(value), value.stable_key)):
        if category.archived_at is not None:
            decisions[category.id] = ("kept", "already_archived", 0)
            continue
        usage = usage_counts.get(category.id, 0)
        if usage > 0:
            decisions[category.id] = ("kept", "in_use", usage)
            continue
        if views := view_counts.get(category.id):
            decisions[category.id] = ("kept", "in_saved_view", views)
            continue
        if corrections := correction_counts.get(category.id):
            decisions[category.id] = ("kept", "in_proposed_correction", corrections)
            continue
        blocking_children: list[Taxon] = []
        for child in children_by_parent.get(category.id, []):
            if child.archived_at is not None:
                continue
            if child.id in pack_ids:
                child_decision = decisions.get(child.id)
                if child_decision is None or child_decision[0] == "kept":
                    blocking_children.append(child)
            else:
                blocking_children.append(child)
        if blocking_children:
            decisions[category.id] = ("kept", "active_subcategory", len(blocking_children))
        else:
            decisions[category.id] = ("archived", "unused", 0)

    archived: list[CategoryPackRemovalEntry] = []
    kept: list[CategoryPackRemovalEntry] = []
    for category in pack_categories:
        decision, reason, count = decisions[category.id]
        parent = by_id.get(category.parent_id) if category.parent_id else None
        entry = CategoryPackRemovalEntry(
            stable_key=category.stable_key,
            display_name=category.display_name,
            category_id=category.id,
            parent_stable_key=parent.stable_key if parent is not None else None,
            parent_id=category.parent_id,
            path=path_for(category),
            reason=reason,
            count=count,
        )
        if decision == "archived":
            archived.append(entry)
        else:
            kept.append(entry)
    archived.sort(key=lambda entry: (entry.path, entry.stable_key))
    kept.sort(key=lambda entry: (entry.path, entry.stable_key))
    return CategoryPackRemovalPlan(
        manifest=manifest,
        installation=installation,
        archived=tuple(archived),
        kept=tuple(kept),
    )


async def apply_category_pack_removal(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    account_id: uuid.UUID,
    operation_id: uuid.UUID,
    plan: CategoryPackRemovalPlan,
) -> CategoryPackInstallation:
    installation = await _load_installation(
        session, workspace_id=workspace_id, pack_key=plan.manifest.key, for_update=True
    )
    if installation is None or installation.removed_at is not None:
        raise ValueError("Category pack is not installed")
    archived_ids = [entry.category_id for entry in plan.archived]
    categories = (
        {
            category.id: category
            for category in (
                await session.scalars(
                    select(Taxon)
                    .where(
                        Taxon.workspace_id == workspace_id,
                        Taxon.id.in_(archived_ids),
                    )
                    .with_for_update()
                )
            ).all()
        }
        if archived_ids
        else {}
    )
    now = datetime.now(UTC)
    for category_id in archived_ids:
        category = categories.get(category_id)
        if category is None or category.archived_at is not None:
            continue
        category.archived_at = now
        category.archive_operation_id = pack_removal_archive_operation_id(operation_id, category.id)
        category.revision += 1
    installation.removed_at = now
    installation.removed_operation_id = operation_id
    installation.ledger_revision += 1
    installation.last_account_id = account_id
    installation.last_operation_id = operation_id
    await session.flush()
    await session.refresh(installation)
    return installation
