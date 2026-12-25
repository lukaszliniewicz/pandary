"""Prepare durable broker state before handing control to the Taskiq CLI."""

import asyncio
import os

from pandary.config import get_settings
from pandary.worker import broker


async def prepare_broker() -> None:
    """Create the stream and consumer group on a clean Valkey installation."""
    await broker.startup()
    await broker.shutdown()


def main() -> None:
    # An invalid operator mail file stops the worker before it takes any work.
    _ = get_settings().mail_config
    asyncio.run(prepare_broker())
    os.execvp("taskiq", ["taskiq", "worker", "pandary.worker:broker"])


if __name__ == "__main__":
    main()
