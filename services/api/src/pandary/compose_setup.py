"""The two start-up steps of a plain Docker Compose installation (deploy/compose).

``python -m pandary.compose_setup secrets`` creates the database password and the keys, once,
before PostgreSQL starts. ``python -m pandary.compose_setup database`` brings the database up to
date and, until the owner account exists, prints the code that creates it. pandaryctl does the
same from outside the containers.
"""

import base64
import json
import os
import secrets
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, func, select

from pandary.config import (
    KeyringConfigurationError,
    Settings,
    get_settings,
    load_bootstrap_capability_material_file,
)
from pandary.db.models import Account
from pandary.discovery import load_instance_id

SECRETS = Path("/run/secrets")
SETUP_CODE_LIFETIME = timedelta(hours=24)


def _write(path: Path, content: str, mode: int = 0o600) -> None:
    temporary = path.with_name(f".{path.name}.tmp")
    temporary.unlink(missing_ok=True)
    descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
        stream.write(content)
        stream.flush()
        os.fsync(stream.fileno())
    temporary.chmod(mode)
    temporary.replace(path)


def create_secrets(directory: Path) -> None:
    """Create what is missing. A key that is there is never replaced: the data depends on it."""
    password = directory / "db_password"
    if not password.exists():
        # PostgreSQL reads its password as its own user, so only this file is readable to it.
        _write(password, secrets.token_hex(32), 0o444)
    for name, key_id in (("vault_keyring", "vault-v1"), ("auth_keyring", "auth-v1")):
        if not (directory / name).exists():
            key = base64.urlsafe_b64encode(secrets.token_bytes(32)).decode().rstrip("=")
            _write(directory / name, json.dumps({"keys": {key_id: key}}))


def _timestamp(value: datetime) -> str:
    return value.isoformat().replace("+00:00", "Z")


def setup_code(path: Path, settings: Settings, *, now: datetime) -> str:
    """The code for creating the owner account, replaced when it ran out or the address changed."""
    origin = str(settings.web_origin).rstrip("/")
    installation = load_instance_id(settings)
    if path.exists():
        try:
            found = load_bootstrap_capability_material_file(path, environment=settings.environment)
        except KeyringConfigurationError:
            found = None
        if (
            found is not None
            and found.expires_at is not None
            and found.expires_at > now
            and found.canonical_origin == origin
            and found.installation_id == installation
        ):
            return found.token
    issued = now.replace(microsecond=0)
    token = secrets.token_hex(32)
    descriptor = {
        "schemaVersion": 1,
        "token": token,
        "issuedAt": _timestamp(issued),
        "expiresAt": _timestamp(issued + SETUP_CODE_LIFETIME),
        "installationId": str(installation),
        "canonicalOrigin": origin,
        "revokedAt": None,
    }
    _write(path, json.dumps(descriptor))
    return token


def prepare_database(directory: Path, settings: Settings) -> None:
    command.upgrade(Config("services/api/alembic.ini"), "head")
    engine = create_engine(settings.database_url.get_secret_value())
    with engine.connect() as connection:
        accounts = connection.scalar(select(func.count(Account.id))) or 0
    engine.dispose()
    code = setup_code(directory / "bootstrap_token", settings, now=datetime.now(UTC))
    if accounts == 0:
        origin = str(settings.web_origin).rstrip("/")
        print(
            f"\nPandary is ready for its owner. Open {origin}/setup and enter this code\n"
            f"within 24 hours:\n\n  {code}\n",
            flush=True,
        )


def main(arguments: list[str]) -> int:
    match arguments:
        case ["secrets"]:
            create_secrets(SECRETS)
        case ["database"]:
            prepare_database(SECRETS, get_settings())
        case _:
            print(__doc__, file=sys.stderr)
            return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
