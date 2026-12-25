"""Operator-owned outgoing mail settings and delivery through the standard library."""

from __future__ import annotations

import asyncio
import atexit
import json
import re
import smtplib
import socket
import ssl
import stat
import threading
from collections.abc import AsyncIterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager, suppress
from dataclasses import dataclass, field
from email.headerregistry import Address
from email.message import EmailMessage
from email.policy import SMTP as SMTP_POLICY
from email.utils import formatdate, make_msgid, parseaddr
from enum import StrEnum
from pathlib import Path
from typing import Any, Literal

MailSecurity = Literal["starttls", "tls", "none"]
MAIL_TIMEOUT_SECONDS = 15.0
MAIL_ANSWER_TIMEOUT_SECONDS = 300.0
MAIL_EXECUTOR_THREADS = 2
MAIL_QUEUE_LIMIT = 8
MAIL_SLOT_WAIT_SECONDS = 300.0
_MAIL_SLOT_POLL_SECONDS = 0.1
_MAIL_FILE_MAX_BYTES = 8 * 1024
_DEFAULT_PORTS: dict[MailSecurity, int] = {"starttls": 587, "tls": 465, "none": 587}
_SETTING_KEYS = frozenset({"host", "port", "security", "username", "password", "from"})


class MailConfigurationError(ValueError):
    """Raised for invalid mail settings without exposing the password."""


class MailFailure(StrEnum):
    UNREACHABLE = "unreachable"
    CERTIFICATE = "certificate"
    SIGN_IN_REFUSED = "sign_in_refused"
    RECIPIENT_REFUSED = "recipient_refused"
    OTHER = "other"


_MESSAGES = {
    MailFailure.UNREACHABLE: "The mail server could not be reached.",
    MailFailure.CERTIFICATE: "The mail server certificate could not be verified.",
    MailFailure.SIGN_IN_REFUSED: "The mail server refused the sign-in.",
    MailFailure.RECIPIENT_REFUSED: "The mail server refused the recipient.",
    MailFailure.OTHER: "The mail could not be sent.",
}


class MailError(Exception):
    """One short classification of a failed delivery, never the server's answer."""

    def __init__(self, failure: MailFailure, *, retryable: bool) -> None:
        super().__init__(_MESSAGES[failure])
        self.failure = failure
        self.retryable = retryable


@dataclass(frozen=True, slots=True)
class MailConfig:
    host: str
    port: int
    security: MailSecurity
    username: str | None
    password: str | None = field(repr=False)
    from_address: str
    from_name: str | None

    @property
    def sender(self) -> Address:
        return Address(display_name=self.from_name or "", addr_spec=self.from_address)


_executor_lock = threading.Lock()
_mail_executor: ThreadPoolExecutor | None = None
_pending_lock = threading.Lock()
_pending_mail = 0
_active_sockets_lock = threading.Lock()
_active_sockets: set[socket.socket] = set()


def _get_mail_executor() -> ThreadPoolExecutor:
    global _mail_executor
    with _executor_lock:
        if _mail_executor is None:
            _mail_executor = ThreadPoolExecutor(
                max_workers=MAIL_EXECUTOR_THREADS,
                thread_name_prefix="pandary-mail",
            )
        return _mail_executor


def _track_socket(sock: socket.socket) -> None:
    with _active_sockets_lock:
        _active_sockets.add(sock)


def _untrack_socket(sock: socket.socket) -> None:
    with _active_sockets_lock:
        _active_sockets.discard(sock)


def shutdown_mail_executor() -> None:
    """Stop mail work, cancel the queue and unblock running deliveries."""
    global _mail_executor
    with _executor_lock:
        executor, _mail_executor = _mail_executor, None
    if executor is not None:
        executor.shutdown(wait=False, cancel_futures=True)
    with _active_sockets_lock:
        sockets = list(_active_sockets)
    for sock in sockets:
        with suppress(OSError):
            sock.shutdown(socket.SHUT_RDWR)


atexit.register(shutdown_mail_executor)


def _acquire_mail_slot() -> None:
    global _pending_mail
    with _pending_lock:
        if _pending_mail >= MAIL_QUEUE_LIMIT:
            raise MailError(MailFailure.OTHER, retryable=True)
        _pending_mail += 1


def _release_mail_slot() -> None:
    global _pending_mail
    with _pending_lock:
        _pending_mail = max(0, _pending_mail - 1)


async def _wait_for_mail_slot(wait_seconds: float) -> None:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + wait_seconds
    while True:
        try:
            _acquire_mail_slot()
        except MailError:
            if loop.time() >= deadline:
                raise
        else:
            return
        await asyncio.sleep(_MAIL_SLOT_POLL_SECONDS)


@asynccontextmanager
async def mail_slot(*, wait_seconds: float | None = None) -> AsyncIterator[None]:
    """Hold one queue place, waiting only when a bounded wait is requested."""
    if wait_seconds is None:
        _acquire_mail_slot()
    else:
        await _wait_for_mail_slot(wait_seconds)
    try:
        yield
    finally:
        _release_mail_slot()


def _has_control(value: str) -> bool:
    return any(
        character in "\r\n" or ord(character) < 0x20 or ord(character) == 0x7F
        for character in value
    )


def _one_line(value: str, *, field_name: str) -> str:
    if _has_control(value):
        raise MailConfigurationError(f"Mail setting {field_name} must be one line")
    return value


def _address_parts(value: str, *, allow_name: bool) -> tuple[str, str]:
    """Split an address into name and addr-spec, refusing anything a header cannot hold."""
    if _has_control(value):
        raise ValueError("An email address must be one line")
    stripped = value.strip()
    display_name, address = parseaddr(stripped)
    if not address or address.count("@") != 1:
        raise ValueError("An email address is required")
    stored = stripped
    if allow_name:
        if "<" in stripped and stripped.endswith(">"):
            stored = stripped[stripped.rfind("<") + 1 : -1].strip()
    elif display_name or address != stripped:
        raise ValueError("A recipient address cannot have a display name")
    if address != stored:
        raise ValueError("An email address must be stored exactly")
    local, domain = address.split("@", 1)
    if not local or not domain or any(character.isspace() for character in address):
        raise ValueError("An email address is required")
    if any(not label for label in domain.split(".")):
        raise ValueError("An email address is required")
    parsed = Address(display_name=display_name, addr_spec=address)
    return parsed.display_name, parsed.addr_spec


def _unique_object(pairs: list[tuple[object, object]]) -> dict[object, object]:
    result: dict[object, object] = {}
    for key, value in pairs:
        if key in result:
            raise MailConfigurationError("Mail settings contain a duplicate field")
        result[key] = value
    return result


def _config_from_mapping(source: dict[object, object]) -> MailConfig:
    if set(source) - _SETTING_KEYS:
        raise MailConfigurationError("Mail settings contain an unknown field")
    host = source.get("host")
    if not isinstance(host, str) or not host.strip():
        raise MailConfigurationError("Mail setting host is required")
    host = _one_line(host.strip(), field_name="host")
    security = source.get("security", "starttls")
    if not isinstance(security, str) or security not in _DEFAULT_PORTS:
        raise MailConfigurationError("Mail setting security must be starttls, tls or none")
    raw_port = source.get("port")
    if raw_port is None:
        port = _DEFAULT_PORTS[security]
    elif isinstance(raw_port, bool) or not isinstance(raw_port, int) or not 1 <= raw_port <= 65535:
        raise MailConfigurationError("Mail setting port must be a number from 1 to 65535")
    else:
        port = raw_port
    username = source.get("username")
    password = source.get("password")
    if username is not None and not isinstance(username, str):
        raise MailConfigurationError("Mail setting username must be text")
    if password is not None and not isinstance(password, str):
        raise MailConfigurationError("Mail setting password must be text")
    if username is not None and not username.isascii():
        raise MailConfigurationError("Mail setting username must be ASCII")
    if password is not None and not password.isascii():
        raise MailConfigurationError("Mail setting password must be ASCII")
    if security == "none" and (username is not None or password is not None):
        raise MailConfigurationError("Mail security none cannot use a username or password")
    if password is not None and username is None:
        raise MailConfigurationError("Mail setting password needs a username")
    sender = source.get("from")
    if not isinstance(sender, str):
        raise MailConfigurationError("Mail setting from is required")
    try:
        from_name, from_address = _address_parts(sender, allow_name=True)
    except ValueError as error:
        raise MailConfigurationError("Mail setting from must be an email address") from error
    return MailConfig(
        host=host,
        port=port,
        security=security,
        username=username,
        password=password,
        from_address=from_address,
        from_name=from_name or None,
    )


def load_mail_config(path: Path) -> MailConfig | None:
    """Read the optional mail file; ``None`` means missing or empty."""
    try:
        metadata = path.stat()
    except FileNotFoundError:
        return None
    except OSError as error:
        raise MailConfigurationError("Mail settings file is unavailable") from error
    if not stat.S_ISREG(metadata.st_mode) or metadata.st_size > _MAIL_FILE_MAX_BYTES:
        raise MailConfigurationError("Mail settings file must be a small regular file")
    try:
        raw = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as error:
        raise MailConfigurationError("Mail settings file is unavailable") from error
    if not raw.strip():
        return None
    try:
        decoded = json.loads(raw, object_pairs_hook=_unique_object)
    except (json.JSONDecodeError, RecursionError) as error:
        raise MailConfigurationError("Mail settings file must be a JSON object") from error
    if not isinstance(decoded, dict):
        raise MailConfigurationError("Mail settings file must be a JSON object")
    return _config_from_mapping(decoded)


def build_message(
    config: MailConfig,
    *,
    to: str,
    subject: str,
    text: str,
    message_id: str | None = None,
) -> EmailMessage:
    """Build one plain-text UTF-8 message with no way to inject a header."""
    _, recipient = _address_parts(to, allow_name=False)
    if any(character in "\r\n" for character in subject):
        raise ValueError("A subject must be one line")
    message = EmailMessage(policy=SMTP_POLICY)
    message["From"] = config.sender
    message["To"] = Address(addr_spec=recipient)
    message["Subject"] = subject
    message["Date"] = formatdate(localtime=False)
    if message_id is None:
        message["Message-ID"] = make_msgid(domain=config.from_address.rsplit("@", 1)[1])
    else:
        if (
            _has_control(message_id)
            or not message_id.startswith("<")
            or not message_id.endswith(">")
        ):
            raise ValueError("A message identifier must be one header value")
        message["Message-ID"] = message_id
    message["Auto-Submitted"] = "auto-generated"
    message.set_content(text, subtype="plain", charset="utf-8")
    return message


class _FinalAnswerSMTP(smtplib.SMTP):
    """Keep short timeouts until the body is sent, then wait for the final answer."""

    def data(self, msg: Any) -> tuple[int, bytes]:
        self.putcmd("data")
        code, reply = self.getreply()
        if code != 354:
            raise smtplib.SMTPDataError(code, reply)
        if isinstance(msg, str):
            msg = (
                msg.replace("\r\n", "\n").replace("\r", "\n").replace("\n", "\r\n").encode("ascii")
            )
        quoted = re.sub(rb"(?m)^\.", b"..", msg)
        if not quoted.endswith(smtplib.bCRLF):
            quoted += smtplib.bCRLF
        quoted += b"." + smtplib.bCRLF
        self.send(quoted)
        if self.sock is not None:
            self.sock.settimeout(MAIL_ANSWER_TIMEOUT_SECONDS)
        code, reply = self.getreply()
        if code != 250:
            raise smtplib.SMTPDataError(code, reply)
        return code, reply


class _PlainSMTP(_FinalAnswerSMTP):
    pass


class _TlsSMTP(_FinalAnswerSMTP, smtplib.SMTP_SSL):
    pass


def _deliver(config: MailConfig, message: EmailMessage) -> None:
    context = ssl.create_default_context()
    client: smtplib.SMTP | None = None
    active_socket: socket.socket | None = None
    try:
        if config.security == "tls":
            client = _TlsSMTP(
                config.host,
                config.port,
                timeout=MAIL_TIMEOUT_SECONDS,
                context=context,
            )
        else:
            client = _PlainSMTP(config.host, config.port, timeout=MAIL_TIMEOUT_SECONDS)
        if config.security == "starttls":
            client.starttls(context=context)
        if config.username is not None:
            client.login(config.username, config.password or "")
        active_socket = client.sock
        if active_socket is not None:
            _track_socket(active_socket)
        client.send_message(message)
    except ssl.SSLCertVerificationError:
        raise MailError(MailFailure.CERTIFICATE, retryable=False) from None
    except smtplib.SMTPAuthenticationError as error:
        raise MailError(
            MailFailure.SIGN_IN_REFUSED,
            retryable=400 <= error.smtp_code < 500,
        ) from None
    except smtplib.SMTPRecipientsRefused as error:
        raise MailError(
            MailFailure.RECIPIENT_REFUSED,
            retryable=any(400 <= code < 500 for code, _ in error.recipients.values()),
        ) from None
    except smtplib.SMTPServerDisconnected:
        raise MailError(MailFailure.UNREACHABLE, retryable=True) from None
    except smtplib.SMTPResponseException as error:
        raise MailError(
            MailFailure.OTHER,
            retryable=400 <= error.smtp_code < 500,
        ) from None
    except smtplib.SMTPException:
        raise MailError(MailFailure.OTHER, retryable=False) from None
    except TimeoutError, OSError:
        raise MailError(MailFailure.UNREACHABLE, retryable=True) from None
    finally:
        if active_socket is not None:
            _untrack_socket(active_socket)
        if client is not None:
            with suppress(Exception):
                if client.sock is not None:
                    client.sock.settimeout(MAIL_TIMEOUT_SECONDS)
                client.quit()


async def _dispatch(config: MailConfig, message: EmailMessage) -> None:
    try:
        await asyncio.get_running_loop().run_in_executor(
            _get_mail_executor(),
            _deliver,
            config,
            message,
        )
    except MailError:
        raise
    except Exception:
        raise MailError(MailFailure.OTHER, retryable=False) from None


async def send_mail(
    config: MailConfig,
    to: str,
    subject: str,
    text: str,
    *,
    message_id: str | None = None,
    slot_held: bool = False,
) -> None:
    """Deliver one message on the mail executor, with certificate checks on."""
    try:
        message = build_message(
            config,
            to=to,
            subject=subject,
            text=text,
            message_id=message_id,
        )
    except Exception:
        raise MailError(MailFailure.OTHER, retryable=False) from None
    if slot_held:
        await _dispatch(config, message)
        return
    async with mail_slot():
        await _dispatch(config, message)
