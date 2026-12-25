import os
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from pandary.config import Settings
from pandary.db.models import AuditEvent
from pandary.main import create_app

DATABASE_URL = os.environ.get("PANDARY_TEST_DATABASE_URL")
EMAIL = "activity-pagination@example.test"
PASSWORD = "a long activity pagination password"
BASE_TIME = datetime(2026, 9, 21, 12, 0, tzinfo=UTC)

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


def _csrf(token: str) -> dict[str, str]:
    return {"X-CSRF-Token": token}


def _audit_event(
    *,
    event_id: uuid.UUID,
    workspace_id: uuid.UUID,
    occurred_at: datetime,
    subject_type: str,
) -> AuditEvent:
    return AuditEvent(
        id=event_id,
        workspace_id=workspace_id,
        action="activity.pagination_fixture",
        subject_type=subject_type,
        detail={},
        occurred_at=occurred_at,
    )


@pytest.mark.asyncio
async def test_activity_cursor_preserves_tied_rows_and_workspace_scope(tmp_path: Path) -> None:
    assert DATABASE_URL is not None
    await _truncate()
    app = create_app(
        Settings(
            environment="test",
            database_url=SecretStr(DATABASE_URL),
            media_root=tmp_path,
            secret_key=SecretStr("activity-pagination-integration-secret"),
        )
    )
    try:
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                bootstrap = await client.post(
                    "/api/v1/auth/bootstrap",
                    json={
                        "email": EMAIL,
                        "password": PASSWORD,
                        "workspace_name": "Activity pagination",
                    },
                )
                assert bootstrap.status_code == 201, bootstrap.text
                bootstrap_body = bootstrap.json()
                workspace_id = uuid.UUID(bootstrap_body["workspace"]["id"])
                csrf_token = bootstrap_body["csrf_token"]

                newer_id = uuid.UUID(int=10)
                tied_ids = [uuid.UUID(int=1000 + number) for number in range(23)]
                older_id = uuid.UUID(int=200)
                expected_ids = [newer_id, *sorted(tied_ids, reverse=True), older_id]
                node_ids = [event_id for index, event_id in enumerate(tied_ids) if index % 2 == 0]
                node_ids.append(older_id)

                async with app.state.session_factory() as session:
                    # Reset only this disposable integration fixture; audit rows are append-only.
                    await session.execute(text("TRUNCATE TABLE audit_events"))
                    session.add_all(
                        [
                            _audit_event(
                                event_id=newer_id,
                                workspace_id=workspace_id,
                                occurred_at=BASE_TIME + timedelta(seconds=2),
                                subject_type="activity",
                            ),
                            *[
                                _audit_event(
                                    event_id=event_id,
                                    workspace_id=workspace_id,
                                    occurred_at=BASE_TIME,
                                    subject_type="node" if index % 2 == 0 else "observation",
                                )
                                for index, event_id in enumerate(tied_ids)
                            ],
                            _audit_event(
                                event_id=older_id,
                                workspace_id=workspace_id,
                                occurred_at=BASE_TIME - timedelta(seconds=2),
                                subject_type="node",
                            ),
                        ]
                    )
                    await session.commit()

                first_page = await client.get("/api/v1/activity", params={"limit": 3})
                assert first_page.status_code == 200, first_page.text
                first_body = first_page.json()
                first_ids = [uuid.UUID(event["id"]) for event in first_body["events"]]
                assert first_ids == expected_ids[:3]
                assert first_body["next_cursor"] == str(first_ids[-1])

                for invalid_limit in (0, 201):
                    invalid_limit_page = await client.get(
                        "/api/v1/activity",
                        params={"limit": invalid_limit},
                    )
                    assert invalid_limit_page.status_code == 422

                stitched_ids = list(first_ids)
                cursor = first_body["next_cursor"]
                last_page_ids: list[uuid.UUID] = []
                last_page_cursor: str | None = "initial"
                pages_read = 1
                while cursor is not None:
                    pages_read += 1
                    assert pages_read <= len(expected_ids), "Cursor failed to advance"
                    page = await client.get(
                        "/api/v1/activity",
                        params={"cursor": cursor, "limit": 3},
                    )
                    assert page.status_code == 200, page.text
                    body = page.json()
                    page_ids = [uuid.UUID(event["id"]) for event in body["events"]]
                    stitched_ids.extend(page_ids)
                    next_cursor = body["next_cursor"]
                    last_page_ids = page_ids
                    last_page_cursor = next_cursor
                    if next_cursor is not None:
                        assert page_ids
                        assert next_cursor == str(page_ids[-1])
                    cursor = next_cursor
                assert stitched_ids == expected_ids
                assert len(stitched_ids) == len(set(stitched_ids))
                assert last_page_ids == [older_id]
                assert last_page_cursor is None

                empty_page = await client.get(
                    "/api/v1/activity",
                    params={"cursor": str(older_id), "limit": 3},
                )
                assert empty_page.status_code == 200, empty_page.text
                assert empty_page.json()["events"] == []
                assert empty_page.json()["next_cursor"] is None

                node_id_set = set(node_ids)
                filtered_expected_ids = [
                    event_id for event_id in expected_ids if event_id in node_id_set
                ]
                filtered_ids: list[uuid.UUID] = []
                filter_cursor: str | None = None
                filtered_pages_read = 0
                while True:
                    filtered_pages_read += 1
                    assert filtered_pages_read <= len(filtered_expected_ids)
                    params: dict[str, str | int] = {"subject_type": "node", "limit": 3}
                    if filter_cursor is not None:
                        params["cursor"] = filter_cursor
                    filtered_page = await client.get("/api/v1/activity", params=params)
                    assert filtered_page.status_code == 200, filtered_page.text
                    filtered_body = filtered_page.json()
                    filtered_rows = filtered_body["events"]
                    assert all(row["subject_type"] == "node" for row in filtered_rows)
                    filtered_ids.extend(uuid.UUID(row["id"]) for row in filtered_rows)
                    filter_cursor = filtered_body["next_cursor"]
                    if filter_cursor is None:
                        break
                assert filtered_ids == filtered_expected_ids

                incompatible_page = await client.get(
                    "/api/v1/activity",
                    params={"cursor": str(tied_ids[1]), "subject_type": "node"},
                )
                assert incompatible_page.status_code == 422
                assert incompatible_page.json() == {"detail": "Invalid activity cursor"}

                unknown_page = await client.get(
                    "/api/v1/activity",
                    params={"cursor": str(uuid.UUID(int=9000))},
                )
                assert unknown_page.status_code == 422
                assert unknown_page.json() == {"detail": "Invalid activity cursor"}

                malformed_page = await client.get(
                    "/api/v1/activity",
                    params={"cursor": "not-a-uuid"},
                )
                assert malformed_page.status_code == 422

                conflicting_page = await client.get(
                    "/api/v1/activity",
                    params={
                        "before": (BASE_TIME + timedelta(seconds=5)).isoformat(),
                        "cursor": str(first_ids[-1]),
                    },
                )
                assert conflicting_page.status_code == 422

                legacy_first = await client.get(
                    "/api/v1/activity",
                    params={
                        "before": (BASE_TIME + timedelta(seconds=5)).isoformat(),
                        "limit": 3,
                    },
                )
                assert legacy_first.status_code == 200, legacy_first.text
                legacy_first_body = legacy_first.json()
                assert [uuid.UUID(event["id"]) for event in legacy_first_body["events"]] == (
                    expected_ids[:3]
                )
                legacy_before = datetime.fromisoformat(
                    legacy_first_body["next_before"].replace("Z", "+00:00")
                )
                assert legacy_before == BASE_TIME

                legacy_next = await client.get(
                    "/api/v1/activity",
                    params={"before": legacy_first_body["next_before"], "limit": 3},
                )
                assert legacy_next.status_code == 200, legacy_next.text
                assert [uuid.UUID(event["id"]) for event in legacy_next.json()["events"]] == [
                    older_id
                ]

                workspace_response = await client.post(
                    "/api/v1/identity/workspaces",
                    headers=_csrf(csrf_token),
                    json={
                        "name": "Activity cursor foreign workspace",
                        "slug": "activity-cursor-foreign",
                    },
                )
                assert workspace_response.status_code == 201, workspace_response.text
                foreign_workspace_id = uuid.UUID(workspace_response.json()["id"])
                foreign_id = uuid.UUID(int=300)
                async with app.state.session_factory() as session:
                    session.add(
                        _audit_event(
                            event_id=foreign_id,
                            workspace_id=foreign_workspace_id,
                            occurred_at=BASE_TIME,
                            subject_type="node",
                        )
                    )
                    await session.commit()

            async with httpx.AsyncClient(
                transport=transport, base_url="http://test"
            ) as foreign_client:
                login = await foreign_client.post(
                    "/api/v1/auth/login",
                    json={
                        "email": EMAIL,
                        "password": PASSWORD,
                        "workspace_slug": "activity-cursor-foreign",
                    },
                )
                assert login.status_code == 200, login.text
                foreign_cursor = await foreign_client.get(
                    "/api/v1/activity",
                    params={"cursor": str(first_ids[0])},
                )
                assert foreign_cursor.status_code == 422
                assert foreign_cursor.json() == {"detail": "Invalid activity cursor"}

    finally:
        await _truncate()
