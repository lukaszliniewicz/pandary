import asyncio
import json
import os
import signal
import smtplib
import socket
import ssl
import subprocess
import sys
import threading
import time
from contextlib import suppress
from email import message_from_string
from email.policy import default as DEFAULT_POLICY
from pathlib import Path
from typing import Any

import pytest

from pandary import mail as mail_module
from pandary.config import Settings
from pandary.mail import (
    MAIL_ANSWER_TIMEOUT_SECONDS,
    MAIL_TIMEOUT_SECONDS,
    MailConfig,
    MailConfigurationError,
    MailError,
    MailFailure,
    build_message,
    load_mail_config,
    send_mail,
    shutdown_mail_executor,
)
from pandary.main import create_app
from pandary.outbox import HEARTBEAT_SECONDS

FROM = "Pandary <pandary@example.test>"


def _write(path: Path, payload: object) -> Path:
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def _config(**overrides: object) -> MailConfig:
    values: dict[str, object] = {
        "host": "smtp.example.test",
        "port": 587,
        "security": "starttls",
        "username": None,
        "password": None,
        "from_address": "pandary@example.test",
        "from_name": "Pandary",
    }
    values.update(overrides)
    return MailConfig(**values)  # type: ignore[arg-type]


def test_mail_file_defaults_and_empty_file(tmp_path: Path) -> None:
    config = load_mail_config(
        _write(tmp_path / "mail.json", {"host": "smtp.example.test", "from": FROM})
    )
    assert config is not None
    assert (config.port, config.security) == (587, "starttls")
    assert (config.from_name, config.from_address) == ("Pandary", "pandary@example.test")
    assert config.username is None and config.password is None

    empty = tmp_path / "empty.json"
    empty.write_text("\n", encoding="utf-8")
    assert load_mail_config(empty) is None
    assert load_mail_config(tmp_path / "missing.json") is None


def test_tls_defaults_to_port_465_and_an_explicit_port_wins(tmp_path: Path) -> None:
    tls = load_mail_config(
        _write(
            tmp_path / "mail.json",
            {"host": "smtp.example.test", "security": "tls", "from": FROM},
        )
    )
    assert tls is not None and tls.port == 465
    explicit = load_mail_config(
        _write(
            tmp_path / "other.json",
            {"host": "smtp.example.test", "security": "tls", "port": 2465, "from": FROM},
        )
    )
    assert explicit is not None and explicit.port == 2465


@pytest.mark.parametrize(
    "payload",
    [
        {"host": "smtp.example.test"},
        {"host": "", "from": FROM},
        {"host": "smtp.example.test", "from": "not an address"},
        {"host": "smtp.example.test", "from": FROM, "unknown": "value"},
        {"host": "smtp.example.test", "from": FROM, "port": 0},
        {"host": "smtp.example.test", "from": FROM, "security": "ssl"},
        {"host": "smtp.example.test", "from": FROM, "password": "only-a-password"},
    ],
)
def test_invalid_mail_files_are_refused(tmp_path: Path, payload: object) -> None:
    with pytest.raises(MailConfigurationError):
        load_mail_config(_write(tmp_path / "mail.json", payload))


def test_a_non_text_security_value_names_the_field(tmp_path: Path) -> None:
    path = _write(
        tmp_path / "mail.json",
        {"host": "smtp.example.test", "from": FROM, "security": ["tls"]},
    )
    with pytest.raises(MailConfigurationError) as caught:
        load_mail_config(path)
    assert "security" in str(caught.value)


def test_no_security_refuses_credentials_without_echoing_the_password(
    tmp_path: Path,
) -> None:
    path = _write(
        tmp_path / "mail.json",
        {
            "host": "smtp.example.test",
            "from": FROM,
            "security": "none",
            "username": "pandary",
            "password": "never-print-this",
        },
    )
    with pytest.raises(MailConfigurationError) as caught:
        load_mail_config(path)
    assert "never-print-this" not in str(caught.value)
    assert "never-print-this" not in repr(caught.value)


def test_settings_expose_the_mail_file_and_report_a_bad_one(tmp_path: Path) -> None:
    good = _write(tmp_path / "mail.json", {"host": "smtp.example.test", "from": FROM})
    settings = Settings(environment="test", mail_file=good)
    assert settings.mail_config is not None
    assert settings.security_configuration_errors() == []

    bad = tmp_path / "bad.json"
    bad.write_text('{"host": "smtp.example.test", "from": "x", "password": "hidden"}')
    broken = Settings(environment="test", mail_file=bad)
    errors = broken.security_configuration_errors()
    assert any("mail is misconfigured" in error for error in errors)
    assert all("hidden" not in error for error in errors)


def test_message_headers_and_utf8_body() -> None:
    message = build_message(
        _config(),
        to="pat@example.test",
        subject="Zażółć gęślą jaźń",
        text="Treść wiadomości",
    )
    assert message["To"] == "pat@example.test"
    assert message["Auto-Submitted"] == "auto-generated"
    assert message["Date"]
    assert str(message["Message-ID"]).endswith("@example.test>")
    assert message.get_content() == "Treść wiadomości\n"
    raw = message.as_string()
    assert 'charset="utf-8"' in raw
    assert "Zażółć" not in raw
    assert message_from_string(raw, policy=DEFAULT_POLICY)["Subject"] == "Zażółć gęślą jaźń"


def test_header_injection_is_impossible() -> None:
    with pytest.raises(ValueError):
        build_message(
            _config(),
            to="pat@example.test",
            subject="Hello\nBcc: evil@example.test",
            text="body",
        )
    with pytest.raises(ValueError):
        build_message(
            _config(),
            to="pat@example.test\r\nBcc: evil@example.test",
            subject="Hello",
            text="body",
        )


def test_a_sender_address_cannot_inject_a_header(tmp_path: Path) -> None:
    path = _write(
        tmp_path / "mail.json",
        {"host": "smtp.example.test", "from": "Pandary <pandary@example.test>\nBcc: evil@x.test"},
    )
    with pytest.raises(MailConfigurationError):
        load_mail_config(path)


def test_non_ascii_and_long_display_names_stay_valid_headers() -> None:
    config = _config(from_name="Ż" * 300)
    message = build_message(config, to="pat@example.test", subject="Hello", text="body")
    raw = message.as_string()
    assert max(len(line) for line in raw.splitlines()) < 1000
    parsed = message_from_string(raw, policy=DEFAULT_POLICY)
    assert parsed["From"].addresses[0].addr_spec == "pandary@example.test"
    assert parsed["From"].addresses[0].display_name == "Ż" * 300


def test_mail_cli_usage_and_test_command(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    from pandary import mail_cli

    assert mail_cli.main([]) == 2
    assert "Usage:" in capsys.readouterr().err

    settings = Settings(
        environment="test",
        mail_file=_write(tmp_path / "mail.json", {"host": "smtp.example.test", "from": FROM}),
    )
    sent: list[tuple[str, str]] = []

    async def fake_send(config: object, to: str, subject: str, text: str) -> None:
        sent.append((to, subject))

    monkeypatch.setattr(mail_cli, "get_settings", lambda: settings)
    monkeypatch.setattr(mail_cli, "send_mail", fake_send)
    assert mail_cli.main(["test", "pat@example.test"]) == 0
    assert sent == [("pat@example.test", "Pandary: test message")]

    monkeypatch.setattr(
        mail_cli,
        "get_settings",
        lambda: Settings(environment="test"),
    )
    assert mail_cli.main(["test", "pat@example.test"]) == 1
    assert "Mail is not configured." in capsys.readouterr().err


class _FakeSocket:
    def __init__(self) -> None:
        self.timeout = MAIL_TIMEOUT_SECONDS

    def settimeout(self, value: float) -> None:
        self.timeout = value

    def gettimeout(self) -> float:
        return self.timeout


class _SmtpRecorder:
    def __init__(self) -> None:
        self.sent: list[Any] = []
        self.logins: list[tuple[str, str]] = []
        self.used_ssl = False
        self.connect_timeout: float | None = None
        self.before_data_timeout: float | None = None
        self.answer_timeout: float | None = None
        self.body: bytes = b""


def _install_smtp(
    monkeypatch: pytest.MonkeyPatch,
    *,
    stage: str | None = None,
    error: BaseException | None = None,
) -> _SmtpRecorder:
    recorder = _SmtpRecorder()

    class Fake(mail_module._FinalAnswerSMTP):
        def __init__(self, *args: object, **kwargs: object) -> None:
            recorder.connect_timeout = kwargs.get("timeout")  # type: ignore[assignment]
            self.sock = _FakeSocket()
            self.replies = iter([(354, b"go ahead"), (250, b"accepted")])
            if stage == "connect" and error is not None:
                raise error

        def starttls(self, context: object = None) -> None:
            if stage == "starttls" and error is not None:
                raise error

        def login(self, username: str, password: str) -> None:
            if stage == "login" and error is not None:
                raise error
            recorder.logins.append((username, password))

        def putcmd(self, command: str) -> None:
            return None

        def getreply(self) -> tuple[int, bytes]:
            return next(self.replies)

        def send(self, payload: bytes) -> None:
            recorder.body = payload

        def send_message(self, message: object) -> None:
            recorder.before_data_timeout = self.sock.timeout
            if (
                stage == "send"
                and error is not None
                and not isinstance(error, smtplib.SMTPResponseException)
            ):
                raise error
            self.data(b"Subject: test\r\n\r\nBody\r\n")
            recorder.answer_timeout = self.sock.timeout
            if stage == "send" and error is not None:
                raise error
            recorder.sent.append(message)

        def quit(self) -> None:
            return None

    class FakeSsl(Fake):
        def __init__(self, *args: object, **kwargs: object) -> None:
            recorder.used_ssl = True
            super().__init__(*args, **kwargs)

    monkeypatch.setattr(mail_module, "_PlainSMTP", Fake)
    monkeypatch.setattr(mail_module, "_TlsSMTP", FakeSsl)
    return recorder


async def test_send_mail_uses_starttls_and_signs_in(monkeypatch: pytest.MonkeyPatch) -> None:
    recorder = _install_smtp(monkeypatch)
    await send_mail(
        _config(username="pandary", password="a-secret"),
        "pat@example.test",
        "Subject",
        "Body",
    )
    assert recorder.logins == [("pandary", "a-secret")]
    assert len(recorder.sent) == 1
    assert recorder.used_ssl is False


async def test_send_mail_uses_implicit_tls(monkeypatch: pytest.MonkeyPatch) -> None:
    recorder = _install_smtp(monkeypatch)
    await send_mail(
        _config(security="tls", port=465),
        "pat@example.test",
        "Subject",
        "Body",
    )
    assert recorder.used_ssl is True


@pytest.mark.parametrize(
    ("stage", "error", "failure", "retryable"),
    [
        ("connect", ConnectionRefusedError("smtp.example.test"), MailFailure.UNREACHABLE, True),
        (
            "starttls",
            ssl.SSLCertVerificationError("certificate for smtp.example.test"),
            MailFailure.CERTIFICATE,
            False,
        ),
        (
            "login",
            smtplib.SMTPAuthenticationError(535, b"5.7.8 secret server text"),
            MailFailure.SIGN_IN_REFUSED,
            False,
        ),
        (
            "login",
            smtplib.SMTPAuthenticationError(454, b"temporary secret server text"),
            MailFailure.SIGN_IN_REFUSED,
            True,
        ),
        (
            "send",
            smtplib.SMTPRecipientsRefused({"pat@example.test": (550, b"secret server text")}),
            MailFailure.RECIPIENT_REFUSED,
            False,
        ),
        (
            "send",
            smtplib.SMTPRecipientsRefused({"pat@example.test": (450, b"secret server text")}),
            MailFailure.RECIPIENT_REFUSED,
            True,
        ),
        (
            "send",
            smtplib.SMTPResponseException(451, b"secret server text"),
            MailFailure.OTHER,
            True,
        ),
        (
            "send",
            smtplib.SMTPResponseException(550, b"secret server text"),
            MailFailure.OTHER,
            False,
        ),
        (
            "send",
            smtplib.SMTPServerDisconnected("secret server text"),
            MailFailure.UNREACHABLE,
            True,
        ),
    ],
)
async def test_failures_are_classified_without_server_text(
    monkeypatch: pytest.MonkeyPatch,
    stage: str,
    error: BaseException,
    failure: MailFailure,
    retryable: bool,
) -> None:
    _install_smtp(monkeypatch, stage=stage, error=error)
    with pytest.raises(MailError) as caught:
        await send_mail(
            _config(username="pandary", password="never-print-this"),
            "pat@example.test",
            "Subject",
            "Body",
        )
    assert caught.value.failure == failure
    assert caught.value.retryable is retryable
    shown = str(caught.value) + repr(caught.value)
    for secret in (
        "secret server text",
        "temporary secret server text",
        "smtp.example.test",
        "pat@example.test",
        "never-print-this",
    ):
        assert secret not in shown


async def test_mail_uses_its_own_executor(monkeypatch: pytest.MonkeyPatch) -> None:
    recorder = _install_smtp(monkeypatch)

    async def forbidden(*args: object, **kwargs: object) -> None:
        raise AssertionError("Mail must not use the shared default executor")

    monkeypatch.setattr(asyncio, "to_thread", forbidden)
    await send_mail(_config(), "pat@example.test", "Subject", "Body")
    assert len(recorder.sent) == 1


async def test_the_mail_queue_is_bounded(monkeypatch: pytest.MonkeyPatch) -> None:
    started = threading.Event()
    release = threading.Event()

    def blocking(config: MailConfig, message: object) -> None:
        started.set()
        release.wait(5)

    monkeypatch.setattr(mail_module, "_deliver", blocking)
    monkeypatch.setattr(mail_module, "MAIL_QUEUE_LIMIT", 1)
    first = asyncio.create_task(send_mail(_config(), "pat@example.test", "Subject", "Body"))
    assert await asyncio.to_thread(started.wait, 2)
    with pytest.raises(MailError) as caught:
        await send_mail(_config(), "pat@example.test", "Subject", "Body")
    assert caught.value.retryable is True
    release.set()
    await first


async def test_the_final_answer_gets_the_long_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    recorder = _install_smtp(monkeypatch)
    await send_mail(_config(), "pat@example.test", "Subject", "Body")
    assert recorder.connect_timeout == MAIL_TIMEOUT_SECONDS
    assert recorder.before_data_timeout == MAIL_TIMEOUT_SECONDS
    assert recorder.answer_timeout == MAIL_ANSWER_TIMEOUT_SECONDS
    assert recorder.body.startswith(b"Subject: test\r\n\r\nBody\r\n")
    assert recorder.body.endswith(b"\r\n.\r\n")


def test_the_worker_heartbeat_covers_the_answer_wait() -> None:
    assert HEARTBEAT_SECONDS < MAIL_ANSWER_TIMEOUT_SECONDS


async def test_the_mail_executor_can_be_shut_down_and_recreated(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _install_smtp(monkeypatch)
    await send_mail(_config(), "pat@example.test", "Subject", "Body")
    shutdown_mail_executor()
    assert mail_module._mail_executor is None
    await send_mail(_config(), "pat@example.test", "Subject", "Body")
    assert mail_module._mail_executor is not None


def test_a_message_id_from_the_outbox_event_is_kept() -> None:
    message_id = "<pandary.0190a0b1@example.test>"
    message = build_message(
        _config(),
        to="pat@example.test",
        subject="Subject",
        text="Body",
        message_id=message_id,
    )
    assert message["Message-ID"] == message_id
    with pytest.raises(ValueError):
        build_message(
            _config(),
            to="pat@example.test",
            subject="Subject",
            text="Body",
            message_id="bad\nvalue",
        )


def test_non_ascii_credentials_are_refused_by_field(tmp_path: Path) -> None:
    for field, value in (("username", "paż"), ("password", "tajneż")):
        payload: dict[str, object] = {
            "host": "smtp.example.test",
            "from": FROM,
            "username": "pandary",
            "password": "secret",
        }
        payload[field] = value
        with pytest.raises(MailConfigurationError) as caught:
            load_mail_config(_write(tmp_path / "mail.json", payload))
        assert field in str(caught.value)
        assert value not in str(caught.value)


@pytest.mark.asyncio
async def test_a_failed_name_lookup_is_retried(monkeypatch: pytest.MonkeyPatch) -> None:
    _install_smtp(
        monkeypatch,
        stage="connect",
        error=socket.gaierror(socket.EAI_AGAIN, "Temporary failure in name resolution"),
    )
    with pytest.raises(MailError) as caught:
        await send_mail(_config(), "pat@example.test", "Subject", "Body")
    assert caught.value.failure == MailFailure.UNREACHABLE
    assert caught.value.retryable


async def test_unexpected_delivery_errors_become_other(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _install_smtp(monkeypatch, stage="connect", error=UnicodeError("label empty or too long"))
    with pytest.raises(MailError) as caught:
        await send_mail(_config(), "pat@example.test", "Subject", "Body")
    assert caught.value.failure == MailFailure.OTHER
    assert caught.value.retryable is False

    with pytest.raises(MailError) as caught:
        await send_mail(_config(), "a@b..com", "Subject", "Body")
    assert caught.value.failure == MailFailure.OTHER
    assert caught.value.retryable is False


async def test_production_startup_names_a_misconfigured_mail_file(tmp_path: Path) -> None:
    bad = tmp_path / "mail.json"
    bad.write_text(
        json.dumps(
            {
                "host": "smtp.example.test",
                "from": "not an address",
                "username": "pandary",
                "password": "hidden-value",
            }
        ),
        encoding="utf-8",
    )
    app = create_app(Settings(environment="production", mail_file=bad))
    with pytest.raises(RuntimeError) as caught:
        async with app.router.lifespan_context(app):
            pass
    assert "mail is misconfigured" in str(caught.value)
    assert "hidden-value" not in str(caught.value)


def test_stored_address_rewrites_are_refused() -> None:
    with pytest.raises(ValueError):
        build_message(
            _config(),
            to="victim(x)@evil.com",
            subject="Subject",
            text="Body",
        )
    with pytest.raises(ValueError):
        build_message(_config(), to="a@b..com", subject="Subject", text="Body")
    with pytest.raises(ValueError):
        build_message(
            _config(),
            to="Pat <pat@example.test>",
            subject="Subject",
            text="Body",
        )
    message = build_message(_config(), to="pat@example.test", subject="Subject", text="Body")
    assert message["To"] == "pat@example.test"
    sender = build_message(_config(), to="pat@example.test", subject="S", text="B")["From"]
    assert sender.addresses[0].display_name == "Pandary"


class _HangingSmtpServer:
    """Answer every SMTP step except the final one after the message body."""

    def __init__(self) -> None:
        self._listener = socket.socket()
        self._listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._listener.bind(("127.0.0.1", 0))
        self._listener.listen(1)
        self.port = self._listener.getsockname()[1]
        self.body_received = threading.Event()
        self._connection: socket.socket | None = None
        self._thread = threading.Thread(target=self._serve, daemon=True)

    def start(self) -> None:
        self._thread.start()

    def _serve(self) -> None:
        try:
            connection, _ = self._listener.accept()
        except OSError:
            return
        self._connection = connection
        try:
            connection.sendall(b"220 test ESMTP\r\n")
            reader = connection.makefile("rb")
            while True:
                line = reader.readline()
                if not line:
                    return
                command = line.upper()
                if command.startswith((b"EHLO", b"HELO")):
                    connection.sendall(b"250-test\r\n250 OK\r\n")
                elif command.startswith((b"MAIL", b"RCPT")):
                    connection.sendall(b"250 OK\r\n")
                elif command.startswith(b"DATA"):
                    connection.sendall(b"354 End data\r\n")
                    while True:
                        data = reader.readline()
                        if not data or data == b".\r\n":
                            break
                    self.body_received.set()
                    while reader.readline():
                        pass
                    return
                else:
                    connection.sendall(b"250 OK\r\n")
        except OSError:
            return
        finally:
            connection.close()

    def close(self) -> None:
        self._listener.close()
        if self._connection is not None:
            with suppress(OSError):
                self._connection.shutdown(socket.SHUT_RDWR)
            self._connection.close()


_SHUTDOWN_CHILD = r"""
import asyncio
import signal
import sys

from pandary.mail import MailConfig, MailError, send_mail, shutdown_mail_executor

config = MailConfig(
    host="127.0.0.1",
    port=int(sys.argv[1]),
    security="none",
    username=None,
    password=None,
    from_address="pandary@example.test",
    from_name=None,
)
loop = asyncio.new_event_loop()
asyncio.set_event_loop(loop)


def stop(*_):
    shutdown_mail_executor()
    loop.call_soon_threadsafe(loop.stop)


signal.signal(signal.SIGTERM, stop)


async def deliver():
    try:
        await send_mail(config, "pat@example.test", "Subject", "Body")
    except MailError:
        pass


loop.create_task(deliver())
loop.run_forever()
"""


def test_a_hanging_answer_does_not_hold_the_process_after_sigterm() -> None:
    server = _HangingSmtpServer()
    server.start()
    process: subprocess.Popen[bytes] | None = None
    try:
        process = subprocess.Popen(
            [sys.executable, "-c", _SHUTDOWN_CHILD, str(server.port)],
            cwd=Path(__file__).resolve().parents[4],
            env=os.environ.copy(),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        assert server.body_received.wait(20), "the child never sent the message body"
        started = time.monotonic()
        process.send_signal(signal.SIGTERM)
        process.wait(timeout=30)
        assert time.monotonic() - started < 30
    finally:
        if process is not None and process.poll() is None:
            process.kill()
            process.wait()
        server.close()
