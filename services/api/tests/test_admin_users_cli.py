import argparse
import getpass
import io
import json
import subprocess
import sys
from pathlib import Path

import pytest
from pydantic import ValidationError
from sqlalchemy.exc import SQLAlchemyError

from pandary.admin import main
from pandary.administration.parser import create_parser
from pandary.administration.passwords import read_password
from pandary.identity.models import IdentityManagementError

PASSWORD = "  operator temporary secret  "


@pytest.mark.parametrize("ending", ["", "\n", "\r\n"])
def test_stdin_preserves_password_spaces(monkeypatch: pytest.MonkeyPatch, ending: str) -> None:
    monkeypatch.setattr(sys, "stdin", io.StringIO(PASSWORD + ending))
    assert read_password(from_stdin=True) == PASSWORD


@pytest.mark.parametrize(
    "value", ["", "short", "a" * 1025, PASSWORD + "\nsecond line", "a" * 1024 + "\r\nextra"]
)
def test_stdin_rejects_invalid_or_truncated_password_input(
    monkeypatch: pytest.MonkeyPatch, value: str
) -> None:
    monkeypatch.setattr(sys, "stdin", io.StringIO(value))
    with pytest.raises(IdentityManagementError) as error:
        read_password(from_stdin=True)
    assert PASSWORD not in str(error.value)


def test_stdin_accepts_full_password_length_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "stdin", io.StringIO("a" * 1024 + "\r\n"))
    assert read_password(from_stdin=True) == "a" * 1024


def test_nonterminal_does_not_fall_back_to_visible_input(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "stdin", io.StringIO(PASSWORD))
    with pytest.raises(IdentityManagementError, match="--password-stdin"):
        read_password(from_stdin=False)


@pytest.mark.parametrize("matching", [True, False])
def test_hidden_prompt_requires_confirmation(
    monkeypatch: pytest.MonkeyPatch, matching: bool
) -> None:
    monkeypatch.setattr(sys, "stdin", io.StringIO())
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    answers = iter([PASSWORD, PASSWORD if matching else "different secret"])
    monkeypatch.setattr(getpass, "getpass", lambda _prompt: next(answers))
    if matching:
        assert read_password(from_stdin=False) == PASSWORD
    else:
        with pytest.raises(IdentityManagementError, match="Passwords do not match"):
            read_password(from_stdin=False)


def test_prompt_warning_never_allows_echoed_password(monkeypatch: pytest.MonkeyPatch) -> None:
    import warnings

    monkeypatch.setattr(sys, "stdin", io.StringIO())
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)

    def unsafe_prompt(_prompt: str) -> str:
        warnings.warn("Password input may be echoed", getpass.GetPassWarning, stacklevel=1)
        raise AssertionError("must stop before echoing")

    monkeypatch.setattr(getpass, "getpass", unsafe_prompt)
    with pytest.raises(IdentityManagementError, match="hidden password prompt is unavailable"):
        read_password(from_stdin=False)


def test_cli_create_requires_workspace_and_rejects_owner_role() -> None:
    parser = create_parser()
    for arguments in [
        ["users", "create", "person@example.test"],
        ["users", "create", "person@example.test", "--workspace", "home", "--role", "owner"],
    ]:
        with pytest.raises(SystemExit, match="2"):
            parser.parse_args(arguments)


def test_cli_delete_and_ownership_commands_require_their_arguments() -> None:
    parser = create_parser()
    with pytest.raises(SystemExit, match="2"):
        parser.parse_args(["users", "delete", "person@example.test"])
    deleted = parser.parse_args(
        ["users", "delete", "person@example.test", "--confirm", "person@example.test"]
    )
    assert deleted.user_command == "delete"
    assert deleted.confirm == "person@example.test"
    with pytest.raises(SystemExit, match="2"):
        parser.parse_args(["workspaces", "transfer-ownership", "home"])
    transferred = parser.parse_args(
        ["workspaces", "transfer-ownership", "home", "person@example.test"]
    )
    assert transferred.workspace_command == "transfer-ownership"
    assert transferred.workspace == "home"
    assert transferred.account == "person@example.test"


def test_cli_secret_is_separate_from_arguments_and_output(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    received: dict[str, object] = {}

    async def run(
        arguments: argparse.Namespace, _settings: object, *, password: str
    ) -> dict[str, str]:
        received.update(
            command=arguments.command, user_command=arguments.user_command, password=password
        )
        assert not any(value == PASSWORD for value in vars(arguments).values())
        return {"email": arguments.account}

    monkeypatch.setattr("pandary.admin._run", run)
    monkeypatch.setattr("pandary.admin.get_settings", lambda: object())
    monkeypatch.setattr(sys, "stdin", io.StringIO(PASSWORD + "\n"))
    monkeypatch.setattr(
        sys,
        "argv",
        ["pandary-admin", "users", "reset-password", "owner@example.test", "--password-stdin"],
    )
    main()
    assert received == {"command": "users", "user_command": "reset-password", "password": PASSWORD}
    output = capsys.readouterr()
    assert json.loads(output.out) == {"email": "owner@example.test"}
    assert PASSWORD not in output.out + output.err


def test_database_exception_does_not_expose_parameters(monkeypatch: pytest.MonkeyPatch) -> None:
    async def fail(*_args: object, **_kwargs: object) -> dict[str, object]:
        raise SQLAlchemyError(PASSWORD)

    monkeypatch.setattr("pandary.admin._run", fail)
    monkeypatch.setattr("pandary.admin.get_settings", lambda: object())
    monkeypatch.setattr(sys, "argv", ["pandary-admin", "users", "list"])
    with pytest.raises(SystemExit, match="database operation failed") as error:
        main()
    assert PASSWORD not in str(error.value)


def test_configuration_exception_does_not_expose_values(monkeypatch: pytest.MonkeyPatch) -> None:
    def invalid_settings() -> object:
        raise ValidationError.from_exception_data(
            "Settings", [{"type": "int_parsing", "loc": ("port",), "input": PASSWORD}]
        )

    monkeypatch.setattr("pandary.admin.get_settings", invalid_settings)
    monkeypatch.setattr(sys, "argv", ["pandary-admin", "users", "list"])
    with pytest.raises(SystemExit, match="server configuration is invalid") as error:
        main()
    assert PASSWORD not in str(error.value)


@pytest.mark.parametrize("development", [False, True])
def test_controller_forwards_user_options_and_preserves_stdin(development: bool) -> None:
    root = Path(__file__).resolve().parents[3]
    controller = (
        root / "deploy" / ("development/pandary-devctl" if development else "production/pandaryctl")
    )
    # All lifecycle/context operations are replaced; this never touches Docker or server state.
    overrides = """
require_root() { :; }
ensure_conventional_paths() { :; }
validate_runtime_files() { :; }
take_lock() { :; }
load_runtime_context() { :; }
require_tools() { :; }
dev_assert_no_unresolved_recovery_journal() { :; }
dev_set_installed_bundle() { :; }
admin_exec() {
  python3 -c '
import json, sys
print(json.dumps({"args": sys.argv[1:], "input": sys.stdin.read()}))
' "$@"
}
"""
    invocation = 'dev_parse_args "$@"; dev_delegate_lifecycle' if development else 'parse_args "$@"'
    command = [
        "bash",
        "-c",
        'source "$1"; shift\n' + overrides + invocation,
        "q38-controller",
        str(controller),
        "users",
        "create",
        "person@example.test",
        "--workspace",
        "home",
        "--display-name",
        "Two Words",
        "--password-stdin",
    ]
    result = subprocess.run(
        command, input=PASSWORD + "\n", text=True, capture_output=True, check=True
    )
    assert json.loads(result.stdout) == {"args": command[-8:], "input": PASSWORD + "\n"}


@pytest.mark.parametrize("development", [False, True])
def test_controller_forwards_workspace_ownership_options(development: bool) -> None:
    root = Path(__file__).resolve().parents[3]
    controller = (
        root / "deploy" / ("development/pandary-devctl" if development else "production/pandaryctl")
    )
    overrides = """
require_root() { :; }
ensure_conventional_paths() { :; }
validate_runtime_files() { :; }
take_lock() { :; }
load_runtime_context() { :; }
require_tools() { :; }
dev_assert_no_unresolved_recovery_journal() { :; }
dev_set_installed_bundle() { :; }
admin_exec() {
  python3 -c '
import json, sys
print(json.dumps({"args": sys.argv[1:], "input": sys.stdin.read()}))
' "$@"
}
"""
    invocation = 'dev_parse_args "$@"; dev_delegate_lifecycle' if development else 'parse_args "$@"'
    arguments = ["workspaces", "transfer-ownership", "home", "person@example.test"]
    command = [
        "bash",
        "-c",
        'source "$1"; shift\n' + overrides + invocation,
        "q38-controller",
        str(controller),
        *arguments,
    ]
    result = subprocess.run(command, text=True, capture_output=True, check=True)
    assert json.loads(result.stdout) == {"args": arguments, "input": ""}
