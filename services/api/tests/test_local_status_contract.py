"""The server command reads the API's status answer, so both are checked together."""

from __future__ import annotations

import json
import subprocess
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from pandary.api.auth import AuthStatus

PANDARYCTL = Path(__file__).resolve().parents[3] / "deploy/production/pandaryctl"
INSTALLATION_ID = uuid.UUID("7e78dc47-4757-46ab-9072-fc4474f12858")
ORIGIN = "https://pandary.home.arpa"
SCRIPT = """
source "$1"
INSTALLATION_ID="$3"
canonical_origin() { printf '%s' "$ORIGIN"; }
bootstrap_material_file() { printf '%s' "$DESCRIPTOR"; }
verify_local_bootstrap_status "$2" "bootstrapped"
"""


def _status() -> dict[str, Any]:
    return AuthStatus(
        bootstrapped=True,
        bootstrap_token_required=False,
        bootstrap_available=False,
        bootstrap_state="bootstrapped",
        expires_at=datetime(2026, 9, 29, 15, 16, 7, tzinfo=UTC),
        installation_id=INSTALLATION_ID,
        canonical_origin=ORIGIN,
        password_reset_available=False,
    ).model_dump(mode="json")


def _verify(payload: dict[str, Any], tmp_path: Path) -> subprocess.CompletedProcess[str]:
    descriptor = tmp_path / "bootstrap_token"
    descriptor.write_text("", encoding="utf-8")
    return subprocess.run(
        ["bash", "-c", SCRIPT, "bash", str(PANDARYCTL), json.dumps(payload), str(INSTALLATION_ID)],
        capture_output=True,
        text=True,
        check=False,
        env={"PATH": "/usr/bin:/bin", "ORIGIN": ORIGIN, "DESCRIPTOR": str(descriptor)},
    )


def test_the_server_command_accepts_what_the_api_answers(tmp_path: Path) -> None:
    result = _verify(_status(), tmp_path)
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "bootstrapped|2026-09-29T15:16:07Z"


def test_the_server_command_accepts_a_field_it_does_not_know(tmp_path: Path) -> None:
    assert _verify(_status() | {"added_later": True}, tmp_path).returncode == 0


@pytest.mark.parametrize(
    "field",
    [
        "bootstrapped",
        "bootstrap_token_required",
        "bootstrap_available",
        "bootstrap_state",
        "expires_at",
        "installation_id",
        "canonical_origin",
    ],
)
def test_the_server_command_refuses_an_answer_with_a_field_missing(
    field: str, tmp_path: Path
) -> None:
    payload = _status()
    del payload[field]
    result = _verify(payload, tmp_path)
    assert result.returncode != 0
    assert "malformed" in result.stderr


def test_the_server_command_refuses_another_installation(tmp_path: Path) -> None:
    other = _status() | {"installation_id": str(uuid.uuid4())}
    assert _verify(other, tmp_path).returncode != 0
