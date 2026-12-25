from __future__ import annotations

import pytest
from starlette.types import Message

from pandary.api.media import _BufferedReceive


def _receive(messages: list[Message]):
    queue = list(messages)

    async def receive() -> Message:
        if queue:
            return queue.pop(0)
        raise TimeoutError

    return receive


@pytest.mark.asyncio
async def test_looking_for_a_disconnect_keeps_the_body_chunks() -> None:
    body = _BufferedReceive(
        _receive(
            [
                {"type": "http.request", "body": b"one", "more_body": True},
                {"type": "http.request", "body": b"two", "more_body": False},
            ]
        )
    )
    assert await body.disconnected() is False
    assert [(await body())["body"], (await body())["body"]] == [b"one", b"two"]


@pytest.mark.asyncio
async def test_a_disconnect_is_reported_once_it_arrives() -> None:
    body = _BufferedReceive(_receive([{"type": "http.disconnect"}]))
    assert await body.disconnected() is True
    assert await body.disconnected() is True


@pytest.mark.asyncio
async def test_a_client_that_keeps_sending_cannot_grow_the_buffer_past_the_limit() -> None:
    consumed = 0
    chunk = b"x" * 16384

    async def endless() -> Message:
        nonlocal consumed
        consumed += 1
        return {"type": "http.request", "body": chunk, "more_body": True}

    body = _BufferedReceive(endless, limit=64 * 1024)
    for _ in range(200):
        assert await body.disconnected() is False
    assert consumed * len(chunk) <= 64 * 1024 + len(chunk)
    replayed = [(await body())["body"] for _ in range(consumed)]
    assert replayed == [chunk] * consumed
