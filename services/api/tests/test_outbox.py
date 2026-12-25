import asyncio

import httpx

from pandary.outbox import retry_delay, safe_delivery_failure


def test_delivery_failure_messages_never_copy_exception_text() -> None:
    secret = "credential=do-not-store"

    publish = safe_delivery_failure(RuntimeError(secret), phase="publish")
    handler = safe_delivery_failure(ValueError(secret), phase="handle")
    timeout = safe_delivery_failure(httpx.ReadTimeout(secret), phase="handle")
    cancelled = safe_delivery_failure(asyncio.CancelledError(secret), phase="handle")

    assert publish.code == "broker_publish_failed"
    assert handler.code == "invalid_work_item"
    assert timeout.code == "downstream_timeout"
    assert cancelled.code == "worker_interrupted"
    assert all(secret not in failure.detail for failure in (publish, handler, timeout, cancelled))


def test_retry_delay_is_bounded() -> None:
    assert retry_delay(1).total_seconds() == 2
    assert retry_delay(10_000).total_seconds() == 256
