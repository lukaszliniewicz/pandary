"""The operator's mail test command behind ``pandaryctl mail test``."""

from __future__ import annotations

import asyncio
import sys

from pandary.config import get_settings
from pandary.mail import MailError, send_mail


def main(arguments: list[str] | None = None) -> int:
    args = sys.argv[1:] if arguments is None else arguments
    if len(args) != 2 or args[0] != "test":
        print("Usage: python -m pandary.mail_cli test ADDRESS", file=sys.stderr)
        return 2
    config = get_settings().mail_config
    if config is None:
        print("Mail is not configured.", file=sys.stderr)
        return 1
    try:
        asyncio.run(
            send_mail(
                config,
                args[1],
                "Pandary: test message",
                "This test message came from Pandary.",
            )
        )
    except MailError as error:
        print(f"Mail test failed: {error}", file=sys.stderr)
        return 1
    print("Test message sent.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
