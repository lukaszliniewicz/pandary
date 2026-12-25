import asyncio
from types import SimpleNamespace

import pytest
from pydantic import ValidationError
from sqlalchemy.exc import IntegrityError, OperationalError
from starlette.requests import Request

from pandary.api.books import BookEditionPatch, BookWorkPatch
from pandary.api.integrity import deadlock_handler, duplicate_code, integrity_error_handler
from pandary.api.node_models import NodeKindPatch, NodeUpdate
from pandary.api.providers import ProviderPatch


def _integrity_error(sqlstate: str, constraint: str | None) -> IntegrityError:
    original = SimpleNamespace(sqlstate=sqlstate, diag=SimpleNamespace(constraint_name=constraint))
    return IntegrityError("INSERT", {}, original)  # type: ignore[arg-type]


def _request() -> Request:
    return Request({"type": "http", "method": "POST", "path": "/api/v1/x", "headers": []})


@pytest.mark.parametrize(
    ("constraint", "code"),
    [
        ("uq_processing_profiles_workspace_id_stable_key", "duplicate_key"),
        ("uq_provider_connections_workspace_id_display_name", "duplicate_name"),
        ("uq_ingestion_batches_workspace_id_client_operation_id", "duplicate_operation"),
        ("pk_book_editions", "duplicate_id"),
        ("uq_node_field_current", "concurrent_change"),
        ("an_unknown_constraint", "duplicate"),
        (None, "duplicate"),
    ],
)
def test_unique_violations_get_a_stable_code(constraint: str | None, code: str) -> None:
    assert duplicate_code(constraint)[0] == code


def test_unique_and_reference_violations_are_conflicts_and_others_stay_errors() -> None:
    duplicate = asyncio.run(
        integrity_error_handler(_request(), _integrity_error("23505", "uq_workspaces_slug"))
    )
    assert duplicate.status_code == 409
    assert b'"code":"duplicate_name"' in duplicate.body
    reference = asyncio.run(
        integrity_error_handler(_request(), _integrity_error("23503", "fk_nodes_parent_id_nodes"))
    )
    assert reference.status_code == 409
    assert b'"code":"reference_conflict"' in reference.body
    not_null = asyncio.run(integrity_error_handler(_request(), _integrity_error("23502", None)))
    assert not_null.status_code == 500


def test_a_deadlock_can_be_tried_again_and_other_failures_stay_errors() -> None:
    def failure(sqlstate: str) -> OperationalError:
        return OperationalError("INSERT", {}, SimpleNamespace(sqlstate=sqlstate))  # type: ignore[arg-type]

    answer = asyncio.run(deadlock_handler(_request(), failure("40P01")))
    assert answer.status_code == 503
    assert answer.headers["retry-after"] == "1"
    assert b"Try again." in answer.body
    with pytest.raises(OperationalError):
        asyncio.run(deadlock_handler(_request(), failure("57P01")))


@pytest.mark.parametrize(
    ("model", "field"),
    [
        (ProviderPatch, "display_name"),
        (ProviderPatch, "transport_settings"),
        (BookWorkPatch, "subjects"),
        (BookEditionPatch, "languages"),
        (NodeKindPatch, "display_name"),
    ],
)
def test_patches_refuse_null_for_columns_that_cannot_be_empty(model: type, field: str) -> None:
    with pytest.raises(ValidationError, match="cannot be null"):
        model.model_validate({"expected_version": 1, field: None})


def test_nullable_columns_still_accept_an_explicit_null() -> None:
    assert ProviderPatch.model_validate({"expected_version": 1, "base_url": None}).base_url is None


def test_node_update_refuses_unknown_fields() -> None:
    with pytest.raises(ValidationError, match="Extra inputs are not permitted"):
        NodeUpdate.model_validate({"expected_version": 1, "provisonal_name": "Spanner"})
