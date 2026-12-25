from __future__ import annotations

import asyncio
import json
import logging
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy.exc import OperationalError

from pandary import upload_staging_maintenance
from pandary.config import Settings
from pandary.upload_staging_retention import UploadStagingRetentionResult


def _install_runtime(monkeypatch: pytest.MonkeyPatch) -> tuple[object, SimpleNamespace]:
    factory = object()
    engine = SimpleNamespace(dispose=AsyncMock())
    monkeypatch.setattr(upload_staging_maintenance, "create_engine", lambda settings: engine)
    monkeypatch.setattr(
        upload_staging_maintenance,
        "create_session_factory",
        lambda candidate: factory,
    )
    return factory, engine


def _test_settings() -> Settings:
    return Settings(
        environment="test",
        media_root=Path("/tmp/pandary-maintenance-test-media"),
    )


@pytest.mark.asyncio
async def test_maintenance_runs_immediately_then_uses_interval_and_limit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    factory, engine = _install_runtime(monkeypatch)
    stopped = asyncio.Event()
    calls: list[tuple[object, object, int]] = []

    async def pass_then_stop(
        candidate_factory: object,
        media_root: object,
        limit: int,
    ) -> UploadStagingRetentionResult:
        calls.append((candidate_factory, media_root, limit))
        if len(calls) == 2:
            stopped.set()
        return UploadStagingRetentionResult(claimed=len(calls))

    settings = _test_settings()
    await upload_staging_maintenance.run_forever(
        settings=settings,
        interval_seconds=1,
        limit=7,
        stop_requested=stopped,
        cleanup_pass=pass_then_stop,
    )

    assert calls == [(factory, settings.media_root, 7), (factory, settings.media_root, 7)]
    engine.dispose.assert_awaited_once_with()


@pytest.mark.asyncio
async def test_shutdown_wakes_wait_and_allows_an_active_pass_to_finish(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _, engine = _install_runtime(monkeypatch)
    stopped = asyncio.Event()
    started = asyncio.Event()
    release = asyncio.Event()
    calls = 0

    async def blocked_pass(
        candidate_factory: object,
        media_root: object,
        limit: int,
    ) -> UploadStagingRetentionResult:
        nonlocal calls
        del candidate_factory, media_root, limit
        calls += 1
        started.set()
        await release.wait()
        return UploadStagingRetentionResult(claimed=1)

    task = asyncio.create_task(
        upload_staging_maintenance.run_forever(
            settings=_test_settings(),
            stop_requested=stopped,
            cleanup_pass=blocked_pass,
        )
    )
    await started.wait()
    stopped.set()
    await asyncio.sleep(0)
    assert not task.done()
    release.set()
    await task

    assert calls == 1
    engine.dispose.assert_awaited_once_with()


@pytest.mark.asyncio
async def test_transient_database_and_filesystem_failures_are_generic_and_retried(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    _install_runtime(monkeypatch)
    stopped = asyncio.Event()
    attempt = 0

    async def flaky_pass(
        candidate_factory: object,
        media_root: object,
        limit: int,
    ) -> UploadStagingRetentionResult:
        nonlocal attempt
        del candidate_factory, media_root, limit
        attempt += 1
        if attempt == 1:
            raise OperationalError("select 1", {}, RuntimeError("db password should not leak"))
        if attempt == 2:
            raise OSError("/private/staging/path should not leak")
        stopped.set()
        return UploadStagingRetentionResult(claimed=3, files_removed=2)

    with caplog.at_level(logging.INFO, logger=upload_staging_maintenance.__name__):
        await upload_staging_maintenance.run_forever(
            settings=_test_settings(),
            interval_seconds=1,
            stop_requested=stopped,
            cleanup_pass=flaky_pass,
        )

    payloads = [json.loads(record.message) for record in caplog.records]
    assert payloads == [
        {
            "category": "database",
            "event": "upload_staging_maintenance_pass",
            "outcome": "failed",
        },
        {
            "category": "filesystem",
            "event": "upload_staging_maintenance_pass",
            "outcome": "failed",
        },
        {
            "claimed": 3,
            "event": "upload_staging_maintenance_pass",
            "files_missing": 0,
            "files_removed": 2,
            "invalid_staging_key": 0,
            "lock_unavailable": 0,
            "newly_expired": 0,
            "outcome": "completed",
            "unlink_failed": 0,
        },
    ]
    assert "password" not in caplog.text
    assert "/private/staging/path" not in caplog.text


@pytest.mark.asyncio
async def test_invalid_runtime_controls_fail_before_engine_start(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    create_engine = AsyncMock()
    monkeypatch.setattr(upload_staging_maintenance, "create_engine", create_engine)

    with pytest.raises(ValueError, match="interval_seconds"):
        await upload_staging_maintenance.run_forever(
            settings=_test_settings(),
            interval_seconds=0,
        )
    with pytest.raises(ValueError, match="limit"):
        await upload_staging_maintenance.run_forever(
            settings=_test_settings(),
            limit=upload_staging_maintenance.MAX_LIMIT + 1,
        )
    create_engine.assert_not_called()


@pytest.mark.parametrize(
    ("arguments", "expected"),
    [
        (["--interval-seconds", "0"], "interval seconds must be between"),
        (["--interval-seconds", "nope"], "interval seconds must be an integer"),
        (["--limit", "0"], "limit must be between"),
        (["--limit", str(upload_staging_maintenance.MAX_LIMIT + 1)], "limit must be between"),
    ],
)
def test_cli_rejects_invalid_bounded_controls(
    arguments: list[str], expected: str, capsys: pytest.CaptureFixture[str]
) -> None:
    with pytest.raises(SystemExit) as error:
        upload_staging_maintenance.main(arguments)

    assert error.value.code == 2
    assert expected in capsys.readouterr().err
