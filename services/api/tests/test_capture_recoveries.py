from __future__ import annotations

import importlib.util
import uuid
from pathlib import Path
from types import ModuleType

import pytest
import sqlalchemy as sa
from pydantic import ValidationError

from pandary.api.capture_recoveries import CaptureRecoveryCreate
from pandary.main import create_app


def test_capture_recovery_manifest_is_bounded_and_canonical() -> None:
    request = CaptureRecoveryCreate(
        source_workspace_id=uuid.uuid7(),
        source_capture_id=uuid.uuid7(),
        manifest_digest="A" * 64,
        kind="mixed",
        destination_node_id=uuid.uuid7(),
        media=[
            {
                "client_upload_id": uuid.uuid7(),
                "expected_sha256": "b" * 64,
                "expected_size": 12,
                "mime_type": "IMAGE/JPEG",
            },
            {
                "client_upload_id": uuid.uuid7(),
                "expected_sha256": "c" * 64,
                "expected_size": 34,
                "mime_type": "audio/ogg",
            },
        ],
    )
    assert request.manifest_digest == "a" * 64
    assert len(request.media) == 2
    assert request.media[0].mime_type == "image/jpeg"
    with pytest.raises(ValidationError):
        CaptureRecoveryCreate(
            source_workspace_id=uuid.uuid7(),
            source_capture_id=uuid.uuid7(),
            manifest_digest="b" * 64,
            kind="mixed",
            source_file_path="/not/accepted",
        )
    with pytest.raises(ValidationError):
        CaptureRecoveryCreate(
            source_workspace_id=uuid.uuid7(),
            source_capture_id=uuid.uuid7(),
            manifest_digest="b" * 64,
            destination_node_id=uuid.uuid7(),
            kind="photo",
            media=[
                {
                    "client_upload_id": uuid.uuid7(),
                    "expected_sha256": "c" * 64,
                    "expected_size": 11,
                    "mime_type": "image/heic",
                },
                {
                    "client_upload_id": uuid.uuid7(),
                    "expected_sha256": "c" * 64,
                    "expected_size": 10,
                    "mime_type": "image/jpeg",
                },
            ],
        )


def test_capture_recovery_openapi_has_no_file_path_contract() -> None:
    openapi = create_app().openapi()
    post = openapi["paths"]["/api/v1/capture-recoveries"]["post"]
    schema = openapi["components"]["schemas"]["CaptureRecoveryCreate"]
    assert post["operationId"] == "create_capture_recovery_api_v1_capture_recoveries_post"
    assert "source_file_path" not in schema["properties"]
    assert "local_path" not in schema["properties"]
    assert "media" in schema["properties"]
    assert "expected_media_count" not in schema["properties"]
    assert "200" in post["responses"]
    assert "409" in post["responses"]
    complete = openapi["paths"]["/api/v1/capture-recoveries/{receipt_id}/complete"]["post"]
    assert {"404", "409"}.issubset(complete["responses"])
    assert "/api/v1/capture-recoveries/{receipt_id}/complete" in openapi["paths"]


def _migration_module() -> ModuleType:
    path = (
        Path(__file__).parents[1]
        / "migrations"
        / "versions"
        / "b7d9e4c1f6a2_add_capture_recovery_receipts.py"
    )
    spec = importlib.util.spec_from_file_location("capture_recovery_migration", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_capture_recovery_migration_declares_additive_schema_and_safe_downgrade() -> None:
    migration = _migration_module()
    assert migration.down_revision == "f8b1c4d2e609"
    # Keep the safety contract close to the migration source; the SQL is PostgreSQL
    # specific by design and is exercised by the disposable database migration gate.
    source = Path(migration.__file__).read_text(encoding="utf-8")
    assert "capture_recovery_receipts" in source
    assert "RAISE EXCEPTION" in source


class _MigrationOp:
    def __init__(self) -> None:
        self.calls: list[str] = []

    def execute(self, statement: sa.TextClause) -> None:
        self.calls.append(str(statement))


def test_capture_recovery_downgrade_is_explicitly_guarded() -> None:
    migration = _migration_module()
    operation = _MigrationOp()
    migration.op = operation
    # The operation object intentionally stops at the first execute, proving the
    # guard is issued before any drop operation is attempted.
    with pytest.raises(AttributeError):
        migration.downgrade()
    assert operation.calls
    assert "RAISE EXCEPTION" in operation.calls[0]
