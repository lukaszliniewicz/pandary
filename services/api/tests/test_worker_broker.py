from collections.abc import AsyncGenerator

import pytest
from redis.exceptions import ConnectionError as RedisConnectionError
from redis.exceptions import TimeoutError as RedisTimeoutError
from taskiq import AckableMessage

from pandary.worker import ResilientRedisStreamBroker


async def _ack() -> None:
    return None


class FlakyStreamBroker(ResilientRedisStreamBroker):
    reconnect_delay_seconds = 0
    maximum_reconnect_delay_seconds = 0

    def __init__(self, failure: RedisConnectionError | RedisTimeoutError) -> None:
        super().__init__("redis://localhost:6379/15")
        self.failure = failure
        self.attempts = 0

    async def _listen_once(self) -> AsyncGenerator[AckableMessage]:
        self.attempts += 1
        if self.attempts == 1:
            raise self.failure
        yield AckableMessage(data=b"message", ack=_ack)


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", [RedisTimeoutError(), RedisConnectionError()])
async def test_stream_broker_reconnects_after_transient_redis_failure(
    failure: RedisConnectionError | RedisTimeoutError,
) -> None:
    broker = FlakyStreamBroker(failure)
    messages = broker.listen()

    message = await anext(messages)

    assert message.data == b"message"
    assert broker.attempts == 2
    await messages.aclose()
