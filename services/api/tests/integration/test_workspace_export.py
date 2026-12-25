from __future__ import annotations

import hashlib
import io
import json
import os
import uuid
import zipfile
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import create_async_engine

from pandary.config import Settings
from pandary.db.models import (
    Account,
    AttributeDefinition,
    AuditEvent,
    Collection,
    DocumentRevision,
    Label,
    MediaAsset,
    Node,
    NodeAttributeValue,
    NodeCollectionMembership,
    NodeFieldValue,
    NodeKind,
    NodeTag,
    NodeTaxonValue,
    Observation,
    ObservationMedia,
    ObservationNodeLink,
    SavedView,
    Tag,
    Taxon,
    TaxonAttribute,
    TranscriptionJob,
    Workspace,
    WorkspaceMember,
)
from pandary.domain.bootstrap import seed_workspace_defaults
from pandary.domain.record_codes import assign_code
from pandary.exports import read_workspace_export, stream_export_archive
from pandary.label_payload import human_label_code, printed_label_payload
from pandary.main import create_app
from pandary.media.storage import content_addressed_storage_key, safe_media_path

DATABASE_URL = os.environ.get("PANDARY_TEST_DATABASE_URL")
OWNER_EMAIL = "export-owner@example.test"
MEMBER_EMAIL = "export-member@example.test"
OWNER_PASSWORD = "a long workspace export password"
MEMBER_PASSWORD = "a long member export password"

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        DATABASE_URL is None,
        reason="PANDARY_TEST_DATABASE_URL is not configured",
    ),
]


async def _truncate() -> None:
    assert DATABASE_URL is not None
    engine = create_async_engine(DATABASE_URL)
    try:
        async with engine.begin() as connection:
            await connection.execute(text("TRUNCATE TABLE accounts CASCADE"))
    finally:
        await engine.dispose()


def _app(tmp_path: Path, *, secret: str) -> Any:
    assert DATABASE_URL is not None
    return create_app(
        Settings(
            environment="test",
            database_url=SecretStr(DATABASE_URL),
            media_root=tmp_path,
            secret_key=SecretStr(secret),
        )
    )


async def _bootstrap(client: httpx.AsyncClient) -> tuple[dict[str, str], uuid.UUID, uuid.UUID, str]:
    response = await client.post(
        "/api/v1/auth/bootstrap",
        json={
            "email": OWNER_EMAIL,
            "password": OWNER_PASSWORD,
            "workspace_name": "Export workshop",
        },
    )
    assert response.status_code == 201, response.text
    body = response.json()
    return (
        {"X-CSRF-Token": body["csrf_token"]},
        uuid.UUID(body["workspace"]["id"]),
        uuid.UUID(body["account"]["id"]),
        body["workspace"]["slug"],
    )


async def _create_node(
    client: httpx.AsyncClient,
    headers: dict[str, str],
    *,
    name: str | None,
    kind_key: str = "item",
    parent_id: uuid.UUID | None = None,
    description: str | None = None,
    properties: dict[str, object] | None = None,
) -> dict[str, Any]:
    response = await client.post(
        "/api/v1/nodes",
        headers=headers,
        json={
            "id": str(uuid.uuid7()),
            "operation_id": str(uuid.uuid7()),
            "kind_key": kind_key,
            "provisional_name": name,
            "parent_id": str(parent_id) if parent_id is not None else None,
            "description": description,
            "properties": properties or {},
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def _unzip(data: bytes) -> tuple[zipfile.ZipFile, dict[str, bytes], list[str]]:
    archive = zipfile.ZipFile(io.BytesIO(data))
    assert archive.testzip() is None
    names = archive.namelist()
    contents = {name: archive.read(name) for name in names}
    archive.close()
    return archive, contents, names


def _jsonl(data: bytes) -> list[dict[str, Any]]:
    return [json.loads(line) for line in data.decode("utf-8").splitlines() if line.strip()]


async def _write_media(
    tmp_path: Path,
    *,
    workspace_id: uuid.UUID,
    sha256: str,
    data: bytes,
) -> str:
    storage_key = content_addressed_storage_key(
        workspace_id=workspace_id,
        namespace="originals",
        sha256=sha256,
    )
    path = safe_media_path(tmp_path, storage_key)
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        path.write_bytes(data)
    return storage_key


@pytest.mark.asyncio
async def test_workspace_export_matches_the_contract(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert DATABASE_URL is not None
    await _truncate()
    app = _app(tmp_path, secret="workspace-export-contract-secret")
    try:
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                headers, workspace_id, account_id, slug = await _bootstrap(client)

                # A member account exists but must not be able to export or appear in the ZIP.
                member = await client.post(
                    "/api/v1/identity/members",
                    headers=headers,
                    json={
                        "email": MEMBER_EMAIL,
                        "temporary_password": MEMBER_PASSWORD,
                        "role": "member",
                        "must_change_password": False,
                    },
                )
                assert member.status_code == 201, member.text

                home = await _create_node(client, headers, name="Home", kind_key="place")
                home_id = uuid.UUID(home["id"])
                workshop = await _create_node(
                    client, headers, name="Workshop", kind_key="room", parent_id=home_id
                )
                workshop_id = uuid.UUID(workshop["id"])
                item = await _create_node(
                    client,
                    headers,
                    name="Wrench",
                    parent_id=workshop_id,
                    description="A trusty wrench",
                    properties={"legacy": "android-note"},
                )
                item_id = uuid.UUID(item["id"])

                archived = await _create_node(client, headers, name="Archived lamp")
                archived_id = uuid.UUID(archived["id"])
                archive_response = await client.post(
                    f"/api/v1/nodes/{archived_id}/archive",
                    headers=headers,
                    params={"expected_version": 1},
                )
                assert archive_response.status_code == 200, archive_response.text

                moved = await _create_node(
                    client, headers, name="Moved screwdriver", parent_id=home_id
                )
                moved_id = uuid.UUID(moved["id"])
                move_response = await client.post(
                    f"/api/v1/nodes/{moved_id}/move",
                    headers=headers,
                    json={
                        "operation_id": str(uuid.uuid7()),
                        "expected_version": 1,
                        "new_parent_id": str(workshop_id),
                        "reason": "Tidying the workshop",
                    },
                )
                assert move_response.status_code == 200, move_response.text

                split_source = await _create_node(client, headers, name="Mixed capture")
                split_source_id = uuid.UUID(split_source["id"])
                part_a_id = uuid.uuid7()
                part_b_id = uuid.uuid7()
                split_response = await client.post(
                    f"/api/v1/nodes/{split_source_id}/split",
                    headers=headers,
                    json={
                        "operation_id": str(uuid.uuid7()),
                        "expected_version": 1,
                        "parts": [
                            {"id": str(part_a_id), "provisional_name": "Part A"},
                            {"id": str(part_b_id), "provisional_name": "Part B"},
                        ],
                        "note": "Two items in one capture",
                    },
                )
                assert split_response.status_code == 200, split_response.text
                deleted_part = await client.post(
                    f"/api/v1/nodes/{part_b_id}/tombstone",
                    headers=headers,
                    params={"expected_version": 1},
                )
                assert deleted_part.status_code == 200, deleted_part.text

                deleted_node = await _create_node(client, headers, name="Deleted item")
                deleted_node_id = uuid.UUID(deleted_node["id"])
                deleted_tombstone = await client.post(
                    f"/api/v1/nodes/{deleted_node_id}/tombstone",
                    headers=headers,
                    params={"expected_version": 1},
                )
                assert deleted_tombstone.status_code == 200, deleted_tombstone.text

                book_node = await _create_node(client, headers, name=None, kind_key="book")
                book_node_id = uuid.UUID(book_node["id"])
                edition_response = await client.post(
                    "/api/v1/books/editions",
                    headers=headers,
                    json={
                        "title": "The Left Hand of Darkness",
                        "publisher": "Ace Books",
                        "publication_date_text": "1969",
                        "contributors": [{"name": "Ursula K. Le Guin", "role": "author"}],
                        "identifiers": [{"scheme": "isbn_13", "value": "9780441478125"}],
                    },
                )
                assert edition_response.status_code == 201, edition_response.text
                edition_id = edition_response.json()["id"]
                bound = await client.post(
                    f"/api/v1/nodes/{book_node_id}/book-binding",
                    headers=headers,
                    json={"edition_id": edition_id, "expected_node_version": 1},
                )
                assert bound.status_code == 200, bound.text

                document_node = await _create_node(
                    client, headers, name="Manual", kind_key="document"
                )
                document_node_id = uuid.UUID(document_node["id"])

                photo_bytes = b"identical photo bytes for both entries"
                photo_sha = hashlib.sha256(photo_bytes).hexdigest()
                audio_bytes = b"audio recording bytes"
                audio_sha = hashlib.sha256(audio_bytes).hexdigest()
                deleted_bytes = b"deleted record photo bytes"
                deleted_sha = hashlib.sha256(deleted_bytes).hexdigest()
                preview_sha = hashlib.sha256(b"preview").hexdigest()
                pending_bytes = b"pending media bytes"
                pending_sha = hashlib.sha256(pending_bytes).hexdigest()

                photo1_id = uuid.uuid7()
                photo2_id = uuid.uuid7()
                audio_media_id = uuid.uuid7()
                failed_audio_media_id = uuid.uuid7()
                deleted_media_id = uuid.uuid7()
                pending_media_id = uuid.uuid7()
                photo1_storage = await _write_media(
                    tmp_path, workspace_id=workspace_id, sha256=photo_sha, data=photo_bytes
                )
                audio_storage = await _write_media(
                    tmp_path, workspace_id=workspace_id, sha256=audio_sha, data=audio_bytes
                )
                deleted_storage = await _write_media(
                    tmp_path,
                    workspace_id=workspace_id,
                    sha256=deleted_sha,
                    data=deleted_bytes,
                )
                pending_storage = await _write_media(
                    tmp_path,
                    workspace_id=workspace_id,
                    sha256=pending_sha,
                    data=pending_bytes,
                )

                obs_note_id = uuid.uuid7()
                obs_photo_id = uuid.uuid7()
                obs_audio_id = uuid.uuid7()
                obs_unlinked_id = uuid.uuid7()
                obs_deleted_id = uuid.uuid7()
                current_document_id = uuid.uuid7()
                old_document_id = uuid.uuid7()
                label_token = uuid.uuid4()
                label_human_code = human_label_code(label_token)
                hardware_id = uuid.uuid7()
                spanners_id = uuid.uuid7()
                archived_category_id = uuid.uuid7()
                archived_collection_id = uuid.uuid7()
                workshop_collection_id = uuid.uuid7()
                saved_view_id = uuid.uuid7()
                needs_repair_tag_id = uuid.uuid7()
                rejected_tag_id = uuid.uuid7()
                old_kind_id = uuid.uuid7()
                retired_property_id = uuid.uuid7()
                brand_revision2_id = uuid.uuid7()
                other_workspace_id = uuid.uuid7()
                other_node_id = uuid.uuid7()
                base_time = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)

                async with app.state.session_factory() as session:
                    owner = await session.get(Account, account_id)
                    assert owner is not None
                    owner.display_name = "Export Owner"
                    definitions = {
                        definition.stable_key: definition
                        for definition in (
                            await session.scalars(
                                select(AttributeDefinition)
                                .where(
                                    AttributeDefinition.workspace_id == workspace_id,
                                    AttributeDefinition.retired_at.is_(None),
                                )
                                .order_by(
                                    AttributeDefinition.stable_key, AttributeDefinition.revision
                                )
                            )
                        ).all()
                    }
                    brand_revision1 = definitions["brand"]
                    purchase_price = definitions["purchase_price"]
                    colour = definitions["colour"]

                    session.add_all(
                        [
                            AttributeDefinition(
                                id=brand_revision2_id,
                                workspace_id=workspace_id,
                                stable_key="brand",
                                revision=2,
                                display_name="Brand name",
                                value_type="text",
                                value_schema={},
                                active_from=base_time,
                                is_system=False,
                            ),
                            AttributeDefinition(
                                id=retired_property_id,
                                workspace_id=workspace_id,
                                stable_key="retired_property",
                                revision=1,
                                display_name="Retired property",
                                value_type="text",
                                value_schema={},
                                active_from=base_time,
                                retired_at=base_time + timedelta(days=1),
                                is_system=False,
                            ),
                            NodeKind(
                                id=old_kind_id,
                                workspace_id=workspace_id,
                                stable_key="old_kind",
                                display_name="Old kind",
                                archived_at=base_time + timedelta(days=2),
                            ),
                            Taxon(
                                id=hardware_id,
                                workspace_id=workspace_id,
                                stable_key="hardware",
                                display_name="Hardware",
                                normalized_name="hardware",
                                revision=1,
                                sort_order=1,
                                origin="user",
                                governance_state="governed",
                                localized_labels={"en": "Hardware"},
                                synonyms=["tools"],
                            ),
                            Taxon(
                                id=spanners_id,
                                workspace_id=workspace_id,
                                parent_id=hardware_id,
                                stable_key="spanners",
                                display_name="Spanners",
                                normalized_name="spanners",
                                revision=1,
                                sort_order=2,
                                origin="user",
                                governance_state="governed",
                                localized_labels={"en": "Spanners", "pl": "Klucze"},
                                synonyms=["wrenches"],
                            ),
                            Taxon(
                                id=archived_category_id,
                                workspace_id=workspace_id,
                                stable_key="archived_category",
                                display_name="Archived category",
                                normalized_name="archived category",
                                revision=1,
                                sort_order=3,
                                origin="user",
                                governance_state="governed",
                                archived_at=base_time + timedelta(days=3),
                            ),
                            Tag(
                                id=needs_repair_tag_id,
                                workspace_id=workspace_id,
                                name="needs-repair",
                                normalized_name="needs-repair",
                                colour="#ff0000",
                            ),
                            Tag(
                                id=rejected_tag_id,
                                workspace_id=workspace_id,
                                name="rejected-tag",
                                normalized_name="rejected-tag",
                            ),
                            Collection(
                                id=workshop_collection_id,
                                workspace_id=workspace_id,
                                display_name="Workshop set",
                                normalized_name="workshop set",
                                revision=1,
                            ),
                            Collection(
                                id=archived_collection_id,
                                workspace_id=workspace_id,
                                display_name="Old set",
                                normalized_name="old set",
                                revision=1,
                                archived_at=base_time + timedelta(days=4),
                            ),
                            SavedView(
                                id=saved_view_id,
                                workspace_id=workspace_id,
                                name="Wrench views",
                                normalized_name="wrench views",
                                query={
                                    "q": "wrench",
                                    "collection_id": str(workshop_collection_id),
                                },
                                revision=2,
                                created_at=base_time,
                                updated_at=base_time + timedelta(days=5),
                            ),
                            NodeFieldValue(
                                id=uuid.uuid7(),
                                workspace_id=workspace_id,
                                node_id=item_id,
                                field_key="title",
                                value="Adjustable wrench",
                                source_kind="user",
                                confidence=None,
                                review_state="accepted",
                                is_current=True,
                            ),
                            NodeFieldValue(
                                id=uuid.uuid7(),
                                workspace_id=workspace_id,
                                node_id=item_id,
                                field_key="description",
                                value="A metal tool",
                                source_kind="model",
                                confidence=Decimal("0.8200"),
                                review_state="proposed",
                                is_current=True,
                            ),
                            NodeFieldValue(
                                id=uuid.uuid7(),
                                workspace_id=workspace_id,
                                node_id=item_id,
                                field_key="search_description",
                                value="Rejected search text",
                                source_kind="model",
                                confidence=Decimal("0.5000"),
                                review_state="rejected",
                                is_current=True,
                            ),
                            NodeAttributeValue(
                                id=uuid.uuid7(),
                                workspace_id=workspace_id,
                                node_id=item_id,
                                attribute_definition_id=purchase_price.id,
                                value={
                                    "amount": "249.99",
                                    "currency": "PLN",
                                    "basis": "user_provided",
                                },
                                source_kind="user",
                                confidence=Decimal("0.9500"),
                                review_state="accepted",
                                is_current=True,
                            ),
                            NodeAttributeValue(
                                id=uuid.uuid7(),
                                workspace_id=workspace_id,
                                node_id=item_id,
                                attribute_definition_id=brand_revision1.id,
                                value="Acme",
                                source_kind="model",
                                confidence=Decimal("0.7200"),
                                review_state="proposed",
                                is_current=True,
                            ),
                            NodeAttributeValue(
                                id=uuid.uuid7(),
                                workspace_id=workspace_id,
                                node_id=item_id,
                                attribute_definition_id=brand_revision1.id,
                                value="Old brand",
                                source_kind="model",
                                confidence=Decimal("0.1000"),
                                review_state="superseded",
                                is_current=False,
                            ),
                            NodeAttributeValue(
                                id=uuid.uuid7(),
                                workspace_id=workspace_id,
                                node_id=item_id,
                                attribute_definition_id=colour.id,
                                value="red",
                                source_kind="model",
                                confidence=Decimal("0.4000"),
                                review_state="rejected",
                                is_current=True,
                            ),
                            Label(
                                id=uuid.uuid7(),
                                workspace_id=workspace_id,
                                node_id=item_id,
                                token=label_token,
                                human_code=label_human_code,
                                payload_version=2,
                                template_revision="standard-v2",
                                marking_method="handwritten",
                                status="active",
                            ),
                            MediaAsset(
                                id=photo1_id,
                                workspace_id=workspace_id,
                                sha256=photo_sha,
                                storage_key=photo1_storage,
                                mime_type="image/jpeg",
                                byte_size=len(photo_bytes),
                                width=100,
                                height=80,
                                status="available",
                                derivation={},
                            ),
                            MediaAsset(
                                id=audio_media_id,
                                workspace_id=workspace_id,
                                sha256=audio_sha,
                                storage_key=audio_storage,
                                mime_type="audio/mpeg",
                                byte_size=len(audio_bytes),
                                duration_ms=1234,
                                status="available",
                                derivation={},
                            ),
                            MediaAsset(
                                id=failed_audio_media_id,
                                workspace_id=workspace_id,
                                sha256=hashlib.sha256(b"failed audio bytes").hexdigest(),
                                storage_key=f"failed-audio/{failed_audio_media_id}.mp3",
                                mime_type="audio/mpeg",
                                byte_size=len(b"failed audio bytes"),
                                status="available",
                                derivation={},
                            ),
                            MediaAsset(
                                id=deleted_media_id,
                                workspace_id=workspace_id,
                                sha256=deleted_sha,
                                storage_key=deleted_storage,
                                mime_type="image/jpeg",
                                byte_size=len(deleted_bytes),
                                width=10,
                                height=10,
                                status="available",
                                derivation={},
                            ),
                            MediaAsset(
                                id=pending_media_id,
                                workspace_id=workspace_id,
                                sha256=pending_sha,
                                storage_key=pending_storage,
                                mime_type="image/jpeg",
                                byte_size=len(pending_bytes),
                                status="pending",
                                derivation={},
                            ),
                            Observation(
                                id=obs_note_id,
                                workspace_id=workspace_id,
                                node_id=item_id,
                                kind="note",
                                raw_user_text="A note about the wrench",
                                actor_account_id=account_id,
                                client_operation_id=uuid.uuid7(),
                                captured_at=base_time,
                                received_at=base_time,
                                source_metadata={},
                            ),
                            Observation(
                                id=obs_photo_id,
                                workspace_id=workspace_id,
                                kind="photo",
                                actor_account_id=account_id,
                                client_operation_id=uuid.uuid7(),
                                captured_at=base_time + timedelta(days=1),
                                received_at=base_time + timedelta(days=1),
                                source_metadata={},
                            ),
                            Observation(
                                id=obs_audio_id,
                                workspace_id=workspace_id,
                                node_id=item_id,
                                kind="audio",
                                actor_account_id=account_id,
                                client_operation_id=uuid.uuid7(),
                                captured_at=base_time + timedelta(days=2),
                                received_at=base_time + timedelta(days=2),
                                source_metadata={},
                            ),
                            Observation(
                                id=obs_unlinked_id,
                                workspace_id=workspace_id,
                                kind="barcode",
                                barcode_value="BC-123",
                                actor_account_id=account_id,
                                client_operation_id=uuid.uuid7(),
                                received_at=base_time - timedelta(days=1),
                                source_metadata={},
                            ),
                            Observation(
                                id=obs_deleted_id,
                                workspace_id=workspace_id,
                                node_id=deleted_node_id,
                                kind="photo",
                                actor_account_id=account_id,
                                client_operation_id=uuid.uuid7(),
                                received_at=base_time,
                                source_metadata={},
                            ),
                            DocumentRevision(
                                id=old_document_id,
                                workspace_id=workspace_id,
                                node_id=document_node_id,
                                created_by_account_id=account_id,
                                source_kind="user",
                                review_state="edited",
                                is_current=False,
                                completeness="partial",
                                source_digest="b" * 64,
                                recipe="test-recipe",
                                source_manifest=[{"page_id": "old"}],
                                metadata_={"title": "Old revision"},
                                pages=[{"page_id": "old", "plain_text": "Old text"}],
                                plain_text="Old text",
                            ),
                            DocumentRevision(
                                id=current_document_id,
                                workspace_id=workspace_id,
                                node_id=document_node_id,
                                created_by_account_id=account_id,
                                source_kind="user",
                                review_state="edited",
                                is_current=True,
                                completeness="complete",
                                source_digest="c" * 64,
                                recipe="test-recipe",
                                source_manifest=[{"page_id": "p1"}],
                                metadata_={"title": "Manual"},
                                pages=[
                                    {
                                        "page_id": "p1",
                                        "status": "readable",
                                        "html": "<p>Hello</p>",
                                        "markdown": "Hello",
                                        "plain_text": "Hello",
                                        "uncertainties": [],
                                    }
                                ],
                                plain_text="Hello",
                            ),
                        ]
                    )
                    await session.flush()
                    session.add_all(
                        [
                            TaxonAttribute(
                                workspace_id=workspace_id,
                                taxon_id=spanners_id,
                                attribute_definition_id=purchase_price.id,
                                importance=5,
                                inherited=True,
                            ),
                            NodeCollectionMembership(
                                workspace_id=workspace_id,
                                node_id=item_id,
                                collection_id=workshop_collection_id,
                            ),
                            NodeTag(
                                workspace_id=workspace_id,
                                node_id=item_id,
                                tag_id=needs_repair_tag_id,
                                source_kind="user",
                                review_state="accepted",
                            ),
                            NodeTag(
                                workspace_id=workspace_id,
                                node_id=item_id,
                                tag_id=rejected_tag_id,
                                source_kind="model",
                                review_state="rejected",
                            ),
                            NodeTaxonValue(
                                id=uuid.uuid7(),
                                workspace_id=workspace_id,
                                node_id=item_id,
                                taxon_id=spanners_id,
                                source_kind="user",
                                confidence=Decimal("0.8800"),
                                review_state="accepted",
                                is_current=True,
                            ),
                            NodeTaxonValue(
                                id=uuid.uuid7(),
                                workspace_id=workspace_id,
                                node_id=item_id,
                                taxon_id=archived_category_id,
                                source_kind="model",
                                confidence=Decimal("0.3000"),
                                review_state="rejected",
                                is_current=True,
                            ),
                            MediaAsset(
                                id=photo2_id,
                                workspace_id=workspace_id,
                                sha256=photo_sha,
                                storage_key=photo1_storage,
                                mime_type="image/jpeg",
                                byte_size=len(photo_bytes),
                                width=50,
                                height=40,
                                status="available",
                                original_asset_id=photo1_id,
                                derivation_key="crop_v1:test-identical-output",
                                derivation={
                                    "schema": "crop_v1",
                                    "source_media_id": str(photo1_id),
                                },
                            ),
                            ObservationNodeLink(
                                workspace_id=workspace_id,
                                observation_id=obs_photo_id,
                                node_id=item_id,
                                role="origin",
                                source_kind="capture",
                            ),
                            ObservationNodeLink(
                                workspace_id=workspace_id,
                                observation_id=obs_deleted_id,
                                node_id=deleted_node_id,
                                role="origin",
                                source_kind="capture",
                            ),
                            ObservationMedia(
                                workspace_id=workspace_id,
                                observation_id=obs_photo_id,
                                media_asset_id=photo1_id,
                                role="original",
                                position=0,
                            ),
                            ObservationMedia(
                                workspace_id=workspace_id,
                                observation_id=obs_photo_id,
                                media_asset_id=photo2_id,
                                role="original",
                                position=1,
                            ),
                            ObservationMedia(
                                workspace_id=workspace_id,
                                observation_id=obs_photo_id,
                                media_asset_id=pending_media_id,
                                role="original",
                                position=2,
                            ),
                            ObservationMedia(
                                workspace_id=workspace_id,
                                observation_id=obs_audio_id,
                                media_asset_id=audio_media_id,
                                role="original",
                                position=0,
                            ),
                            ObservationMedia(
                                workspace_id=workspace_id,
                                observation_id=obs_deleted_id,
                                media_asset_id=deleted_media_id,
                                role="original",
                                position=0,
                            ),
                            TranscriptionJob(
                                id=uuid.uuid7(),
                                workspace_id=workspace_id,
                                node_id=item_id,
                                observation_id=obs_audio_id,
                                media_asset_id=audio_media_id,
                                provider_mode="local",
                                model_id="test-asr",
                                config_snapshot={},
                                state="succeeded",
                                attempts=1,
                                transcript_text="spoken words",
                                created_at=base_time + timedelta(days=2, minutes=1),
                            ),
                            TranscriptionJob(
                                id=uuid.uuid7(),
                                workspace_id=workspace_id,
                                node_id=item_id,
                                observation_id=obs_audio_id,
                                media_asset_id=failed_audio_media_id,
                                provider_mode="local",
                                model_id="test-asr",
                                config_snapshot={},
                                state="failed",
                                attempts=1,
                                transcript_text="failed words must not appear",
                                created_at=base_time + timedelta(days=2, minutes=2),
                            ),
                        ]
                    )
                    await session.flush()
                    item_row = await session.get(Node, item_id)
                    assert item_row is not None
                    item_row.representative_media_id = photo1_id
                    item_row.photo_order_ids = [photo2_id, photo1_id]

                    await assign_code(
                        session,
                        workspace_id=workspace_id,
                        node_id=item_id,
                        actor_account_id=account_id,
                        operation_id=uuid.uuid7(),
                        strategy="custom",
                        code="A-11",
                    )
                    await assign_code(
                        session,
                        workspace_id=workspace_id,
                        node_id=item_id,
                        actor_account_id=account_id,
                        operation_id=uuid.uuid7(),
                        strategy="custom",
                        code="A-12",
                    )

                    # A second workspace with its own data that must never leak into this export.
                    other_workspace = Workspace(
                        id=other_workspace_id,
                        owner_account_id=account_id,
                        name="Other workspace",
                        slug="other-workspace",
                    )
                    session.add(other_workspace)
                    await session.flush()
                    session.add(
                        WorkspaceMember(
                            id=uuid.uuid7(),
                            workspace_id=other_workspace_id,
                            account_id=account_id,
                            role="owner",
                        )
                    )
                    await seed_workspace_defaults(session, other_workspace_id)
                    await session.flush()
                    other_kind = await session.scalar(
                        select(NodeKind).where(
                            NodeKind.workspace_id == other_workspace_id,
                            NodeKind.stable_key == "item",
                        )
                    )
                    assert other_kind is not None
                    session.add(
                        Node(
                            id=other_node_id,
                            workspace_id=other_workspace_id,
                            kind_id=other_kind.id,
                            created_by_account_id=account_id,
                            provisional_name="Other workspace secret",
                            record_state="ready",
                        )
                    )
                    await session.commit()

                # The deleted record's photo is seeded after the tombstone; it belongs only to it.
                async with app.state.session_factory() as session:
                    deleted_row = await session.get(Node, deleted_node_id)
                    assert deleted_row is not None
                    assert deleted_row.deleted_at is not None

                full = await client.get("/api/v1/export/workspace")
                assert full.status_code == 200, full.text
                assert full.headers["content-type"].startswith("application/zip")
                assert full.headers["cache-control"] == "no-store"
                assert full.headers["x-content-type-options"] == "nosniff"
                assert full.headers["content-disposition"].startswith(
                    'attachment; filename="pandary-'
                )
                assert f"pandary-{slug}-" in full.headers["content-disposition"]

                _, contents, names = _unzip(full.content)
                assert names[-1] == "manifest.json"
                assert {
                    "README.txt",
                    "definitions.json",
                    "records.jsonl",
                    "evidence.jsonl",
                    "documents.jsonl",
                    "history.jsonl",
                    "media.jsonl",
                    "manifest.json",
                } <= set(names)
                assert b"Pandary workspace export" in contents["README.txt"]
                assert b"Export workshop" in contents["README.txt"]

                manifest = json.loads(contents["manifest.json"])
                assert manifest["format"] == "pandary.workspace-export"
                assert manifest["version"] == 1
                assert manifest["created_at"].endswith("Z")
                assert manifest["workspace"] == {
                    "id": str(workspace_id),
                    "name": "Export workshop",
                }
                assert manifest["includes_files"] is True
                assert manifest["problems"] == []

                records = _jsonl(contents["records.jsonl"])
                records_by_id = {record["id"]: record for record in records}
                assert str(deleted_node_id) not in records_by_id
                assert str(part_b_id) not in records_by_id
                assert str(other_node_id) not in records_by_id
                assert {
                    str(home_id),
                    str(workshop_id),
                    str(item_id),
                    str(archived_id),
                    str(moved_id),
                    str(split_source_id),
                    str(part_a_id),
                    str(book_node_id),
                    str(document_node_id),
                } == set(records_by_id)
                assert manifest["counts"]["records"] == len(records)
                assert manifest["counts"]["archived_records"] == sum(
                    1 for record in records if record["archived_at"] is not None
                )
                assert manifest["counts"]["archived_records"] == 2

                item_record = records_by_id[str(item_id)]
                assert item_record["kind"] == "item"
                assert item_record["title"] == {"value": "Adjustable wrench", "reviewed": True}
                assert item_record["description"] == {"value": "A metal tool", "reviewed": False}
                assert item_record["entered_name"] == "Wrench"
                assert item_record["entered_description"] == "A trusty wrench"
                assert item_record["parent_id"] == str(workshop_id)
                assert item_record["path"] == ["Home", "Workshop"]
                assert item_record["holds_items"] is False
                assert item_record["code"] == "A-12"
                assert item_record["former_codes"] == ["A-11"]
                assert item_record["state"] == "ready"
                assert item_record["created_at"].endswith("Z")
                assert item_record["updated_at"].endswith("Z")
                assert item_record["last_confirmed_at"] is None
                assert item_record["archived_at"] is None
                assert item_record["created_by"] == "Export Owner"

                assert {entry["key"] for entry in item_record["fields"]} == {
                    "title",
                    "description",
                }
                field_by_key = {entry["key"]: entry for entry in item_record["fields"]}
                assert field_by_key["title"]["value"] == "Adjustable wrench"
                assert field_by_key["title"]["review_state"] == "accepted"
                assert field_by_key["description"]["source"] == "model"
                assert field_by_key["description"]["confidence"] == 0.82
                assert field_by_key["description"]["updated_at"].endswith("Z")
                assert "search_description" not in field_by_key

                property_by_key = {entry["key"]: entry for entry in item_record["properties"]}
                assert property_by_key["purchase_price"]["value"] == {
                    "amount": "249.99",
                    "currency": "PLN",
                    "basis": "user_provided",
                }
                assert property_by_key["purchase_price"]["confidence"] == 0.95
                assert property_by_key["purchase_price"]["unit"] is None
                assert property_by_key["purchase_price"]["name"] == "Purchase price"
                assert property_by_key["brand"]["value"] == "Acme"
                assert property_by_key["brand"]["review_state"] == "proposed"
                assert property_by_key["brand"]["confidence"] == 0.72
                assert property_by_key["brand"]["name"] == "Brand"
                assert "colour" not in property_by_key
                assert (
                    len([entry for entry in item_record["properties"] if entry["key"] == "brand"])
                    == 1
                )

                assert item_record["categories"] == [
                    {
                        "key": "spanners",
                        "path": ["Hardware", "Spanners"],
                        "source": "user",
                        "review_state": "accepted",
                        "confidence": 0.88,
                    }
                ]
                assert item_record["tags"] == [
                    {"name": "needs-repair", "source": "user", "review_state": "accepted"}
                ]
                assert item_record["collections"] == [
                    {"id": str(workshop_collection_id), "name": "Workshop set"}
                ]
                assert item_record["book"] is None
                assert item_record["labels"] == [
                    {
                        "token": str(label_token),
                        "human_code": label_human_code,
                        "marking_method": "handwritten",
                        "status": "active",
                        "payload": printed_label_payload(label_token, 2),
                    }
                ]
                assert item_record["main_photo_id"] == str(photo1_id)
                assert item_record["photo_order"] == [str(photo2_id), str(photo1_id)]
                assert item_record["evidence_ids"] == [
                    str(obs_note_id),
                    str(obs_photo_id),
                    str(obs_audio_id),
                ]
                assert item_record["extra"] == {"legacy": "android-note"}

                home_record = records_by_id[str(home_id)]
                assert home_record["parent_id"] is None
                assert home_record["path"] == []
                assert home_record["holds_items"] is True
                archived_record = records_by_id[str(archived_id)]
                assert archived_record["state"] == "archived"
                assert archived_record["archived_at"].endswith("Z")
                moved_record = records_by_id[str(moved_id)]
                assert moved_record["parent_id"] == str(workshop_id)
                assert moved_record["path"] == ["Home", "Workshop"]

                book_record = records_by_id[str(book_node_id)]
                assert book_record["kind"] == "book"
                assert book_record["title"] == {
                    "value": "The Left Hand of Darkness",
                    "reviewed": True,
                }
                book = book_record["book"]
                assert book["id"] == edition_id
                assert book["title"] == "The Left Hand of Darkness"
                assert book["publisher"] == "Ace Books"
                assert book["contributors"] == [
                    {"name": "Ursula K. Le Guin", "role": "author", "credited_as": None}
                ]
                assert book["identifiers"][0]["scheme"] == "isbn_13"
                assert book["identifiers"][0]["value"] == "9780441478125"
                assert book["identifiers"][0]["source"] == "manual"
                assert book["identifiers"][0]["review_state"] == "accepted"
                assert book["source"] == "user"
                assert book["review_state"] == "accepted"
                assert "source_url" not in book
                assert "source_adapter" not in book
                assert "evidence_artifact_id" not in book

                documents = _jsonl(contents["documents.jsonl"])
                assert len(documents) == 1
                document = documents[0]
                assert document["record_id"] == str(document_node_id)
                assert document["revision_id"] == str(current_document_id)
                assert document["source"] == "user"
                assert document["review_state"] == "edited"
                assert document["completeness"] == "complete"
                assert document["created_at"].endswith("Z")
                assert document["metadata"] == {"title": "Manual"}
                assert document["pages"][0]["plain_text"] == "Hello"
                assert document["plain_text"] == "Hello"
                assert str(old_document_id) not in contents["documents.jsonl"].decode()

                evidence = _jsonl(contents["evidence.jsonl"])
                evidence_by_id = {entry["id"]: entry for entry in evidence}
                assert manifest["counts"]["evidence"] == len(evidence)
                assert str(obs_deleted_id) not in evidence_by_id
                note_evidence = evidence_by_id[str(obs_note_id)]
                assert note_evidence["kind"] == "note"
                assert note_evidence["note"] == "A note about the wrench"
                assert note_evidence["barcode"] is None
                assert note_evidence["captured_by"] == "Export Owner"
                assert note_evidence["captured_at"].endswith("Z")
                assert note_evidence["received_at"].endswith("Z")
                assert note_evidence["records"] == [{"id": str(item_id), "role": "origin"}]
                assert note_evidence["media"] == []
                assert note_evidence["transcripts"] == []

                photo_evidence = evidence_by_id[str(obs_photo_id)]
                assert photo_evidence["records"] == [{"id": str(item_id), "role": "origin"}]
                assert photo_evidence["media"] == [
                    {"id": str(photo1_id), "role": "original"},
                    {"id": str(photo2_id), "role": "original"},
                ]
                audio_evidence = evidence_by_id[str(obs_audio_id)]
                assert audio_evidence["transcripts"] == [
                    {
                        "media_id": str(audio_media_id),
                        "text": "spoken words",
                        "created_at": "2026-01-03T12:01:00Z",
                    }
                ]
                unlinked_evidence = evidence_by_id[str(obs_unlinked_id)]
                assert unlinked_evidence["records"] == []
                assert unlinked_evidence["barcode"] == "BC-123"
                assert unlinked_evidence["note"] is None
                assert "failed words must not appear" not in contents["evidence.jsonl"].decode()

                history = _jsonl(contents["history.jsonl"])
                moves = [line for line in history if line["type"] == "move"]
                moved_history = [
                    line
                    for line in moves
                    if line["record_id"] == str(moved_id)
                    and line["from_id"] == str(home_id)
                    and line["to_id"] == str(workshop_id)
                ]
                assert len(moved_history) == 1
                move_line = moved_history[0]
                keys = "id at by type record_id from_id to_id as_part reason"
                assert all(set(line) == set(keys.split()) for line in moves)
                assert move_line["as_part"] is False
                assert move_line["from_id"] == str(home_id)
                assert move_line["to_id"] == str(workshop_id)
                assert move_line["reason"] == "Tidying the workshop"
                assert move_line["by"] == "Export Owner"
                assert move_line["at"].endswith("Z")
                splits = [line for line in history if line["type"] == "split"]
                assert len(splits) == 1
                split_line = splits[0]
                split_records = {member["id"]: member for member in split_line["records"]}
                assert split_records[str(split_source_id)]["role"] == "source"
                assert split_records[str(split_source_id)]["snapshot"] != {}
                assert split_records[str(part_a_id)]["role"] == "result"
                assert split_records[str(part_a_id)]["snapshot"] != {}
                assert split_records[str(part_b_id)]["role"] == "result"
                assert split_records[str(part_b_id)]["snapshot"] == {}
                assert split_line["detail"]["note"] == "Two items in one capture"
                assert split_line["by"] == "Export Owner"

                media_lines = _jsonl(contents["media.jsonl"])
                media_by_id = {line["id"]: line for line in media_lines}
                assert [line["id"] for line in media_lines] == sorted(media_by_id, key=uuid.UUID)
                assert str(deleted_media_id) not in media_by_id
                assert str(pending_media_id) not in media_by_id
                photo_line = media_by_id[str(photo1_id)]
                photo_line2 = media_by_id[str(photo2_id)]
                assert photo_line["sha256"] == photo_sha
                assert photo_line2["sha256"] == photo_sha
                assert photo_line["file"] == photo_line2["file"] == f"media/{photo_sha}.jpg"
                assert photo_line["bytes"] == len(photo_bytes)
                assert photo_line["mime_type"] == "image/jpeg"
                assert photo_line["width"] == 100
                assert photo_line["height"] == 80
                assert photo_line["duration_ms"] is None
                assert photo_line["derived_from"] is None
                assert photo_line["derivation"] == {}
                assert photo_line2["derived_from"] == str(photo1_id)
                assert photo_line2["derivation"]["schema"] == "crop_v1"
                audio_line = media_by_id[str(audio_media_id)]
                assert audio_line["file"] == f"media/{audio_sha}.mp3"
                assert audio_line["duration_ms"] == 1234
                assert contents[f"media/{photo_sha}.jpg"] == photo_bytes
                assert contents[f"media/{audio_sha}.mp3"] == audio_bytes
                assert {name for name in names if name.startswith("media/")} == {
                    f"media/{photo_sha}.jpg",
                    f"media/{audio_sha}.mp3",
                }
                assert manifest["counts"]["files"] == 2
                assert manifest["counts"]["file_bytes"] == len(photo_bytes) + len(audio_bytes)

                definitions = json.loads(contents["definitions.json"])
                assert set(definitions) == {
                    "kinds",
                    "properties",
                    "categories",
                    "tags",
                    "collections",
                    "saved_views",
                }
                kinds = {kind["key"]: kind for kind in definitions["kinds"]}
                assert {"place", "room", "item", "book", "document", "old_kind"} <= set(kinds)
                assert kinds["old_kind"]["archived_at"].endswith("Z")
                properties = {
                    (item["key"], item["revision"]): item for item in definitions["properties"]
                }
                assert ("brand", 1) in properties
                assert ("brand", 2) in properties
                assert properties[("brand", 2)]["retired_at"] is None
                assert properties[("retired_property", 1)]["retired_at"].endswith("Z")
                categories = {category["key"]: category for category in definitions["categories"]}
                assert categories["hardware"]["parent_key"] is None
                assert categories["hardware"]["path"] == ["Hardware"]
                assert categories["hardware"]["synonyms"] == ["tools"]
                assert categories["hardware"]["localized_labels"] == {"en": "Hardware"}
                assert categories["spanners"]["parent_key"] == "hardware"
                assert categories["spanners"]["path"] == ["Hardware", "Spanners"]
                assert categories["spanners"]["synonyms"] == ["wrenches"]
                assert categories["spanners"]["localized_labels"] == {
                    "en": "Spanners",
                    "pl": "Klucze",
                }
                assert categories["spanners"]["properties"] == ["purchase_price"]
                assert categories["archived_category"]["archived_at"].endswith("Z")
                tags = {tag["name"]: tag for tag in definitions["tags"]}
                assert {"needs-repair", "rejected-tag"} <= set(tags)
                collections = {
                    collection["name"]: collection for collection in definitions["collections"]
                }
                assert collections["Workshop set"]["archived_at"] is None
                assert collections["Old set"]["archived_at"].endswith("Z")
                assert definitions["saved_views"] == [
                    {
                        "id": str(saved_view_id),
                        "name": "Wrench views",
                        "query": {
                            "q": "wrench",
                            "collection_id": str(workshop_collection_id),
                        },
                        "revision": 2,
                        "created_at": "2026-01-01T12:00:00Z",
                        "updated_at": "2026-01-06T12:00:00Z",
                    }
                ]

                # No account email address appears anywhere after decompression.
                for name, blob in contents.items():
                    assert OWNER_EMAIL.encode() not in blob, name
                    assert MEMBER_EMAIL.encode() not in blob, name
                    assert b"Other workspace secret" not in blob, name
                    assert str(other_node_id).encode() not in blob, name

                summary = await client.get("/api/v1/export/workspace/summary")
                assert summary.status_code == 200, summary.text
                assert summary.json() == manifest["counts"]
                assert set(summary.json()) == {
                    "records",
                    "archived_records",
                    "evidence",
                    "files",
                    "file_bytes",
                }

                no_files = await client.get("/api/v1/export/workspace", params={"files": "false"})
                assert no_files.status_code == 200, no_files.text
                _, no_files_contents, no_files_names = _unzip(no_files.content)
                assert not [name for name in no_files_names if name.startswith("media/")]
                no_files_manifest = json.loads(no_files_contents["manifest.json"])
                assert no_files_manifest["includes_files"] is False
                assert no_files_manifest["counts"]["records"] == manifest["counts"]["records"]
                assert (
                    no_files_manifest["counts"]["archived_records"]
                    == manifest["counts"]["archived_records"]
                )
                assert no_files_manifest["counts"]["evidence"] == manifest["counts"]["evidence"]
                assert no_files_manifest["counts"]["files"] == 0
                assert no_files_manifest["counts"]["file_bytes"] == 0
                assert all(
                    line["file"] is None for line in _jsonl(no_files_contents["media.jsonl"])
                )

                async with app.state.session_factory() as session:
                    audit_events = list(
                        (
                            await session.scalars(
                                select(AuditEvent)
                                .where(
                                    AuditEvent.workspace_id == workspace_id,
                                    AuditEvent.action == "workspace.exported",
                                )
                                .order_by(AuditEvent.occurred_at, AuditEvent.id)
                            )
                        ).all()
                    )
                assert len(audit_events) == 2
                assert audit_events[0].subject_type == "workspace"
                assert audit_events[0].subject_id == workspace_id
                assert audit_events[0].actor_account_id == account_id
                assert audit_events[0].detail == {
                    "files": True,
                    "records": manifest["counts"]["records"],
                    "file_count": manifest["counts"]["files"],
                    "file_bytes": manifest["counts"]["file_bytes"],
                }
                assert audit_events[1].detail == {
                    "files": False,
                    "records": manifest["counts"]["records"],
                    "file_count": 0,
                    "file_bytes": 0,
                }

                # Pages of one give the same files, and a page that holds only a preview
                # does not end the list early.
                async with app.state.session_factory() as session:
                    session.add(
                        MediaAsset(
                            id=uuid.UUID(int=photo1_id.int - 1),
                            workspace_id=workspace_id,
                            sha256=preview_sha,
                            storage_key=f"workspaces/{workspace_id}/previews/{preview_sha}",
                            mime_type="image/webp",
                            byte_size=1,
                            status="available",
                            original_asset_id=photo1_id,
                            derivation_key="image_v1:test-preview",
                            derivation={"schema": "image_v1"},
                        )
                    )
                    await session.flush()
                    session.add(
                        ObservationMedia(
                            workspace_id=workspace_id,
                            observation_id=obs_photo_id,
                            media_asset_id=uuid.UUID(int=photo1_id.int - 1),
                            role="derivative",
                            position=3,
                        )
                    )
                    await session.commit()
                monkeypatch.setattr("pandary.exports.reader.CHUNK_SIZE", 1)
                paged = await client.get("/api/v1/export/workspace")
                _, paged_contents, paged_names = _unzip(paged.content)
                assert paged_names == names
                assert {
                    name: blob for name, blob in paged_contents.items() if name != "manifest.json"
                } == {name: blob for name, blob in contents.items() if name != "manifest.json"}
                assert json.loads(paged_contents["manifest.json"])["counts"] == manifest["counts"]

                # A file gone from the disk is reported and does not stop the export.
                safe_media_path(tmp_path, audio_storage).unlink()
                damaged = await client.get("/api/v1/export/workspace")
                assert damaged.status_code == 200, damaged.text
                _, damaged_contents, _ = _unzip(damaged.content)
                assert json.loads(damaged_contents["manifest.json"])["problems"] == [
                    {
                        "media_id": str(audio_media_id),
                        "problem": "missing",
                        "record_ids": [str(item_id)],
                    }
                ]
                audio_line = next(
                    line
                    for line in _jsonl(damaged_contents["media.jsonl"])
                    if line["id"] == str(audio_media_id)
                )
                assert audio_line["file"] is None

                # Member: 403. No session: 401. Integration bearer: refused by route policy.
                async with httpx.AsyncClient(
                    transport=transport, base_url="http://test"
                ) as member_client:
                    login = await member_client.post(
                        "/api/v1/auth/login",
                        json={
                            "email": MEMBER_EMAIL,
                            "password": MEMBER_PASSWORD,
                            "workspace_slug": slug,
                        },
                    )
                    assert login.status_code == 200, login.text
                    forbidden = await member_client.get("/api/v1/export/workspace")
                    assert forbidden.status_code == 403
                async with httpx.AsyncClient(
                    transport=transport, base_url="http://test"
                ) as anonymous:
                    unauthenticated = await anonymous.get("/api/v1/export/workspace")
                    assert unauthenticated.status_code == 401

                integration = await client.post(
                    "/api/v1/integrations",
                    headers=headers,
                    json={"name": "Export reader", "scopes": ["catalogue:read"]},
                )
                assert integration.status_code == 201, integration.text
                token = integration.json()["access_token"]
                async with httpx.AsyncClient(transport=transport, base_url="http://test") as bearer:
                    refused = await bearer.get(
                        "/api/v1/export/workspace",
                        headers={"Authorization": f"Bearer {token}"},
                    )
                    assert refused.status_code == 403, refused.text
                    assert refused.json()["detail"]["code"] == "integration_scope_required"
    finally:
        await _truncate()


@pytest.mark.asyncio
async def test_workspace_export_snapshot_holds_after_snapshot_begins(tmp_path: Path) -> None:
    assert DATABASE_URL is not None
    await _truncate()
    app = _app(tmp_path, secret="workspace-export-snapshot-secret")
    try:
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                headers, workspace_id, _account_id, _slug = await _bootstrap(client)
                node = await _create_node(client, headers, name="Before change")
                node_id = uuid.UUID(node["id"])

                async with (
                    app.state.session_factory() as snapshot_session,
                    snapshot_session.begin(),
                ):
                    await snapshot_session.execute(
                        text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
                    )
                    # Establish the snapshot before another connection changes the record.
                    await snapshot_session.execute(select(Node.id).limit(1))
                    async with app.state.session_factory() as writer_session:
                        row = await writer_session.get(Node, node_id)
                        assert row is not None
                        row.provisional_name = "After change"
                        await writer_session.commit()
                    prepared = await read_workspace_export(
                        snapshot_session,
                        workspace_id=workspace_id,
                        media_root=tmp_path,
                        files=False,
                    )
                archive_bytes = b"".join(stream_export_archive(prepared))
                _, contents, _ = _unzip(archive_bytes)
                records = _jsonl(contents["records.jsonl"])
                assert records[0]["entered_name"] == "Before change"
                assert records[0]["title"]["value"] == "Before change"
    finally:
        await _truncate()


@pytest.mark.asyncio
async def test_export_leaves_out_what_was_deleted_or_removed(tmp_path: Path) -> None:
    """Deleting or removing something must not leave its words or files in the ZIP."""

    await _truncate()
    app = _app(tmp_path, secret="workspace-export-removed-secret")
    try:
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client,
        ):
            headers, workspace_id, account_id, _slug = await _bootstrap(client)

            async def act(path: str, *, expected: int = 200, **kwargs: Any) -> dict[str, Any]:
                response = await client.post(f"/api/v1/nodes/{path}", headers=headers, **kwargs)
                assert response.status_code == expected, response.text
                return response.json()

            async def version(node_id: str) -> int:
                response = await client.get(f"/api/v1/nodes/{node_id}")
                return int(response.json()["version"])

            # A merge quotes the values of both records where they disagree.
            box = await _create_node(client, headers, name="Box", description="Cardboard")
            ring = await _create_node(
                client, headers, name="MERGED-SECRET ring", description="MERGED-SECRET gold"
            )
            await act(
                f"{box['id']}/merge",
                json={
                    "expected_version": 1,
                    "sources": [{"id": ring["id"], "expected_version": 1}],
                },
            )
            before = await client.get(f"/api/v1/nodes/{box['id']}")
            assert "MERGED-SECRET" in before.text
            await act(
                f"{ring['id']}/tombstone", params={"expected_version": await version(ring["id"])}
            )
            assert "MERGED-SECRET" not in (await client.get(f"/api/v1/nodes/{box['id']}")).text

            # The reason for moving a record that was deleted later.
            shelf = await _create_node(client, headers, name="Shelf", kind_key="place")
            papers = await _create_node(client, headers, name="Papers")
            await act(
                f"{papers['id']}/move",
                json={
                    "operation_id": str(uuid.uuid7()),
                    "expected_version": 1,
                    "new_parent_id": shelf["id"],
                    "reason": "MOVED-SECRET hiding place",
                },
            )
            await act(
                f"{papers['id']}/tombstone",
                params={"expected_version": await version(papers["id"])},
            )

            # Two photos put in order and a transcribed recording; one photo and the
            # recording are then removed from the record.
            lamp = await _create_node(client, headers, name="Lamp")
            lamp_id = uuid.UUID(lamp["id"])
            files = {
                "kept": (b"kept photo", "image/jpeg"),
                "removed": (b"REMOVED-SECRET photo", "image/jpeg"),
                "spoken": (b"REMOVED-SECRET recording", "audio/mpeg"),
            }
            media_ids = {name: uuid.uuid7() for name in files}
            observation_ids = {name: uuid.uuid7() for name in files}
            now = datetime.now(UTC)
            async with app.state.session_factory() as session:
                for name, (data, mime_type) in files.items():
                    sha256 = hashlib.sha256(data).hexdigest()
                    storage_key = await _write_media(
                        tmp_path, workspace_id=workspace_id, sha256=sha256, data=data
                    )
                    session.add_all(
                        [
                            MediaAsset(
                                id=media_ids[name],
                                workspace_id=workspace_id,
                                sha256=sha256,
                                storage_key=storage_key,
                                mime_type=mime_type,
                                byte_size=len(data),
                                status="available",
                            ),
                            Observation(
                                id=observation_ids[name],
                                workspace_id=workspace_id,
                                node_id=lamp_id,
                                actor_account_id=account_id,
                                kind="audio" if name == "spoken" else "photo",
                                captured_at=now,
                                received_at=now,
                                client_operation_id=uuid.uuid7(),
                            ),
                        ]
                    )
                    await session.flush()
                    session.add_all(
                        [
                            ObservationNodeLink(
                                workspace_id=workspace_id,
                                observation_id=observation_ids[name],
                                node_id=lamp_id,
                                role="origin",
                                source_kind="capture",
                            ),
                            ObservationMedia(
                                workspace_id=workspace_id,
                                observation_id=observation_ids[name],
                                media_asset_id=media_ids[name],
                                role="original",
                                position=0,
                            ),
                        ]
                    )
                session.add(
                    TranscriptionJob(
                        id=uuid.uuid7(),
                        workspace_id=workspace_id,
                        node_id=lamp_id,
                        observation_id=observation_ids["spoken"],
                        media_asset_id=media_ids["spoken"],
                        provider_mode="local",
                        model_id="test-asr",
                        config_snapshot={},
                        state="succeeded",
                        attempts=1,
                        transcript_text="REMOVED-SECRET words",
                    )
                )
                row = await session.get(Node, lamp_id)
                assert row is not None
                row.photo_order_ids = [media_ids["removed"], media_ids["kept"]]
                await session.commit()
            for name in ("removed", "spoken"):
                await act(
                    f"{lamp_id}/evidence/{observation_ids[name]}/media/{media_ids[name]}/remove",
                    params={
                        "expected_version": await version(str(lamp_id)),
                        "operation_id": str(uuid.uuid7()),
                    },
                )

            exported = await client.get("/api/v1/export/workspace")
            assert exported.status_code == 200, exported.text
            _, contents, _ = _unzip(exported.content)
            for name, blob in contents.items():
                assert b"SECRET" not in blob, name
            records = {line["id"]: line for line in _jsonl(contents["records.jsonl"])}
            assert records[str(lamp_id)]["photo_order"] == [str(media_ids["kept"])]
            assert [line["id"] for line in _jsonl(contents["media.jsonl"])] == [
                str(media_ids["kept"])
            ]
            assert [line["id"] for line in _jsonl(contents["evidence.jsonl"])] == [
                str(observation_ids["kept"])
            ]
            merge = next(
                line for line in _jsonl(contents["history.jsonl"]) if line["type"] == "merge"
            )
            assert {member["id"] for member in merge["records"]} == {box["id"], ring["id"]}
            assert merge["detail"]["conflicts"] == []
    finally:
        await _truncate()
