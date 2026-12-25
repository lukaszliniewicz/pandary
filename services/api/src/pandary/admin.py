"""Stable entry point for trusted local Pandary administration commands."""

import argparse
import asyncio
import json

from pydantic import ValidationError
from sqlalchemy.exc import SQLAlchemyError

from pandary.administration.erasures import execute_erasures
from pandary.administration.parser import create_parser
from pandary.administration.passwords import read_password
from pandary.administration.secrets import (
    SecretRotationError,
    audit_vault,
    execute_secret_command,
    retire_vault_key,
    rotate_authentication,
    rotate_vault,
)
from pandary.administration.users import execute_users
from pandary.administration.workspaces import execute_workspaces
from pandary.config import KeyringConfigurationError, Settings, get_settings
from pandary.db.session import create_engine, create_session_factory
from pandary.identity.models import IdentityManagementError
from pandary.media.erasure import LedgerCorruptError
from pandary.secret_vault import SecretDecryptionError

__all__ = [
    "SecretRotationError",
    "audit_vault",
    "main",
    "retire_vault_key",
    "rotate_authentication",
    "rotate_vault",
]


async def _run(
    arguments: argparse.Namespace, settings: Settings, *, password: str | None = None
) -> dict[str, object]:
    engine = create_engine(settings)
    try:
        factory = create_session_factory(engine)
        async with factory() as session:
            if arguments.command == "erasures":
                # Each bounded batch commits on its own: a long ledger must not
                # become one transaction, and a failure keeps the earlier ones.
                return await execute_erasures(session, arguments)
            async with session.begin():
                if arguments.command == "users":
                    return await execute_users(
                        session, arguments, password=password, settings=settings
                    )
                if arguments.command == "workspaces":
                    return await execute_workspaces(session, arguments)
                return await execute_secret_command(session, arguments, settings)
    finally:
        await engine.dispose()


def _parser() -> argparse.ArgumentParser:
    return create_parser()


def main() -> None:
    arguments = _parser().parse_args()
    try:
        settings = get_settings()
        if arguments.command == "users" and arguments.user_command in {"create", "reset-password"}:
            password = read_password(from_stdin=arguments.password_stdin)
            result = asyncio.run(_run(arguments, settings, password=password))
        else:
            result = asyncio.run(_run(arguments, settings))
    except (IdentityManagementError, LedgerCorruptError, SecretRotationError) as error:
        raise SystemExit(f"pandary-admin: {error}") from error
    except KeyringConfigurationError as error:
        raise SystemExit(
            "pandary-admin: key configuration is invalid; "
            "inspect protected keyring files and active key IDs"
        ) from error
    except SecretDecryptionError as error:
        raise SystemExit(
            "pandary-admin: credential audit failed; "
            "restore matching vault keys or inspect corrupted records"
        ) from error
    except SQLAlchemyError as error:
        raise SystemExit(
            "pandary-admin: database operation failed; verify the configured database"
        ) from error
    except ValidationError as error:
        raise SystemExit("pandary-admin: server configuration is invalid") from error
    except (EOFError, KeyboardInterrupt) as error:
        raise SystemExit("pandary-admin: cancelled") from error
    except (OSError, UnicodeError) as error:
        raise SystemExit(
            "pandary-admin: password input or server configuration could not be read"
        ) from error
    print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    main()
