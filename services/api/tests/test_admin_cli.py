import argparse
import sys

import pytest

from pandary.admin import main
from pandary.config import KeyringConfigurationError
from pandary.secret_vault import SecretDecryptionError


@pytest.mark.parametrize(
    ("failure", "message"),
    [
        (KeyringConfigurationError("unsafe detail"), "key configuration is invalid"),
        (SecretDecryptionError("unsafe detail"), "credential audit failed"),
    ],
)
def test_admin_cli_hides_sensitive_key_and_ciphertext_errors(
    monkeypatch: pytest.MonkeyPatch,
    failure: Exception,
    message: str,
) -> None:
    async def fail(*_args: object, **_kwargs: object) -> dict[str, object]:
        raise failure

    monkeypatch.setattr("pandary.admin._run", fail)
    monkeypatch.setattr("pandary.admin.get_settings", lambda: object())
    monkeypatch.setattr(sys, "argv", ["pandary-admin", "audit"])
    with pytest.raises(SystemExit, match=message) as error:
        main()
    assert "unsafe detail" not in str(error.value)


def test_admin_cli_exposes_a_bounded_upload_staging_expiry_command(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    received: dict[str, object] = {}

    async def succeed(arguments: argparse.Namespace, _settings: object) -> dict[str, int]:
        received["command"] = arguments.command
        received["limit"] = arguments.limit
        return {"claimed": 0, "lock_unavailable": 0}

    monkeypatch.setattr("pandary.admin._run", succeed)
    monkeypatch.setattr("pandary.admin.get_settings", lambda: object())
    monkeypatch.setattr(
        sys,
        "argv",
        ["pandary-admin", "expire-upload-staging", "--limit", "17"],
    )

    main()

    assert received == {"command": "expire-upload-staging", "limit": 17}
    assert capsys.readouterr().out == '{"claimed": 0, "lock_unavailable": 0}\n'


def test_admin_cli_rejects_nonpositive_upload_staging_limit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(sys, "argv", ["pandary-admin", "expire-upload-staging", "--limit", "0"])

    with pytest.raises(SystemExit, match="2"):
        main()


def test_admin_cli_exposes_ledger_replay(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    received: dict[str, object] = {}

    async def succeed(arguments: argparse.Namespace, _settings: object) -> dict[str, object]:
        received["command"] = arguments.command
        received["erasure_command"] = arguments.erasure_command
        received["ledger"] = arguments.ledger
        return {"repeated": 2}

    monkeypatch.setattr("pandary.admin._run", succeed)
    monkeypatch.setattr("pandary.admin.get_settings", lambda: object())
    monkeypatch.setattr(
        sys,
        "argv",
        ["pandary-admin", "erasures", "apply", "--ledger", "/tmp/ledger.jsonl"],
    )

    main()

    assert received == {
        "command": "erasures",
        "erasure_command": "apply",
        "ledger": "/tmp/ledger.jsonl",
    }
    assert capsys.readouterr().out == '{"repeated": 2}\n'
