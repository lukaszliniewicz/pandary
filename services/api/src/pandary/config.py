import base64
import binascii
import hashlib
import hmac
import ipaddress
import json
import os
import re
import stat
import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from functools import cached_property, lru_cache
from pathlib import Path
from typing import Literal, Self
from urllib.parse import urlsplit

from pydantic import AnyHttpUrl, BaseModel, ConfigDict, Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from pandary.mail import MailConfig, MailConfigurationError, load_mail_config
from pandary.net.guarded import OutgoingPrivateAllowlist

LEGACY_VAULT_KEY_ID = "legacy-pandary-secret-v1"
_KNOWN_INSECURE_SECRETS = frozenset(
    {"", "change-me-before-shared-use", "development-only-change-me"}
)
_KEY_ID_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}\Z")


class KeyringConfigurationError(ValueError):
    """Raised for an invalid or unsafe keyring configuration without exposing key material."""


class BootstrapMaterialConfigurationError(KeyringConfigurationError):
    """Raised when protected owner-bootstrap material is malformed or unsafe."""


@dataclass(frozen=True, slots=True)
class BootstrapCapabilityMaterial:
    """Private installer-authored material used to reconcile first-owner capability state."""

    token: str = field(repr=False)
    issued_at: datetime | None
    expires_at: datetime | None
    installation_id: uuid.UUID | None
    canonical_origin: str | None
    revoked_at: datetime | None
    is_legacy: bool


_BOOTSTRAP_MATERIAL_MAX_BYTES = 4 * 1024
_BOOTSTRAP_TOKEN_PATTERN = re.compile(r"[A-Za-z0-9_-]{32,1024}\Z")
_BOOTSTRAP_DESCRIPTOR_KEYS = frozenset(
    {
        "schemaVersion",
        "token",
        "issuedAt",
        "expiresAt",
        "installationId",
        "canonicalOrigin",
        "revokedAt",
    }
)


def _unique_json_object(pairs: list[tuple[object, object]]) -> dict[object, object]:
    result: dict[object, object] = {}
    for key, value in pairs:
        if key in result:
            raise KeyringConfigurationError("Keyring JSON contains a duplicate object key")
        result[key] = value
    return result


def _unique_bootstrap_descriptor_object(
    pairs: list[tuple[object, object]],
) -> dict[object, object]:
    result: dict[object, object] = {}
    for key, value in pairs:
        if key in result:
            raise BootstrapMaterialConfigurationError(
                "Bootstrap material JSON contains a duplicate object key"
            )
        result[key] = value
    return result


def _decode_key(value: object, *, key_id: str) -> bytes:
    if not isinstance(value, str):
        raise KeyringConfigurationError(f"Key {key_id!r} must be a base64url string")
    try:
        decoded = base64.b64decode(
            (value + "=" * (-len(value) % 4)).encode("ascii"),
            altchars=b"-_",
            validate=True,
        )
    except (binascii.Error, UnicodeEncodeError, ValueError, TypeError) as error:
        raise KeyringConfigurationError(f"Key {key_id!r} is not valid base64url") from error
    if len(decoded) != 32:
        raise KeyringConfigurationError(f"Key {key_id!r} must decode to exactly 32 bytes")
    return decoded


def load_keyring_file(path: Path, *, environment: str) -> dict[str, bytes]:
    """Load a JSON keyring from a protected file suitable for Compose secrets or credentials."""
    try:
        metadata = path.stat()
        if not stat.S_ISREG(metadata.st_mode) or metadata.st_size > 64 * 1024:
            raise KeyringConfigurationError("Keyring path must be a bounded regular file")
        raw = path.read_text(encoding="utf-8")
    except OSError as error:
        raise KeyringConfigurationError("Keyring file is unavailable") from error
    # Docker/Compose secrets are mounted read-only under /run/secrets and commonly
    # appear as 0444 inside an unprivileged container. The mount boundary, not the
    # host-mode presentation, is the protection in that case.
    is_container_secret = path.is_relative_to("/run/secrets")
    insecure_permissions = metadata.st_mode & (stat.S_IRWXG | stat.S_IRWXO)
    if (
        environment == "production"
        and os.name != "nt"
        and not is_container_secret
        and insecure_permissions
    ):
        raise KeyringConfigurationError(
            "Production keyring file must not be group/world accessible"
        )
    try:
        decoded = json.loads(raw, object_pairs_hook=_unique_json_object)
    except json.JSONDecodeError as error:
        raise KeyringConfigurationError("Keyring file is not valid JSON") from error
    source = decoded.get("keys") if isinstance(decoded, dict) else None
    if not isinstance(source, dict) or not source:
        raise KeyringConfigurationError("Keyring JSON must contain a non-empty keys object")
    result: dict[str, bytes] = {}
    for key_id, value in source.items():
        if not isinstance(key_id, str) or _KEY_ID_PATTERN.fullmatch(key_id) is None:
            raise KeyringConfigurationError("Keyring contains an invalid key ID")
        if key_id in result:
            raise KeyringConfigurationError("Keyring contains a duplicate key ID")
        result[key_id] = _decode_key(value, key_id=key_id)
    return result


def _read_bootstrap_material_file(path: Path, *, environment: str) -> str:
    """Read protected bootstrap material through one verified non-symlink descriptor."""
    try:
        path_metadata = path.lstat()
        if (
            not stat.S_ISREG(path_metadata.st_mode)
            or path_metadata.st_size > _BOOTSTRAP_MATERIAL_MAX_BYTES
        ):
            raise BootstrapMaterialConfigurationError(
                "Bootstrap material path must be a bounded regular non-symlink file"
            )
        descriptor = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    except OSError as error:
        raise BootstrapMaterialConfigurationError(
            "Bootstrap material file is unavailable"
        ) from error
    try:
        with os.fdopen(descriptor, "rb") as handle:
            metadata = os.fstat(handle.fileno())
            if (
                not stat.S_ISREG(metadata.st_mode)
                or metadata.st_size > _BOOTSTRAP_MATERIAL_MAX_BYTES
                or (metadata.st_dev, metadata.st_ino)
                != (path_metadata.st_dev, path_metadata.st_ino)
            ):
                raise BootstrapMaterialConfigurationError(
                    "Bootstrap material path must be a bounded regular non-symlink file"
                )
            raw = handle.read(_BOOTSTRAP_MATERIAL_MAX_BYTES + 1)
    except OSError as error:
        raise BootstrapMaterialConfigurationError(
            "Bootstrap material file is unavailable"
        ) from error
    if len(raw) > _BOOTSTRAP_MATERIAL_MAX_BYTES:
        raise BootstrapMaterialConfigurationError(
            "Bootstrap material path must be a bounded regular non-symlink file"
        )
    is_container_secret = path.is_relative_to("/run/secrets")
    insecure_permissions = metadata.st_mode & (stat.S_IRWXG | stat.S_IRWXO)
    if (
        environment == "production"
        and os.name != "nt"
        and not is_container_secret
        and insecure_permissions
    ):
        raise BootstrapMaterialConfigurationError(
            "Bootstrap material file must not be group/world accessible"
        )
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError as error:
        raise BootstrapMaterialConfigurationError(
            "Bootstrap material file is not valid UTF-8"
        ) from error


def _validate_bootstrap_token(value: object) -> str:
    if not isinstance(value, str) or _BOOTSTRAP_TOKEN_PATTERN.fullmatch(value) is None:
        raise BootstrapMaterialConfigurationError("Bootstrap token has an invalid length or format")
    return value


def _validate_legacy_bootstrap_token(value: str) -> str:
    """Retain the Phase 1A plain-token contract during the upgrade transition."""
    if len(value) < 32 or len(value) > 1024 or any(character.isspace() for character in value):
        raise BootstrapMaterialConfigurationError("Bootstrap token has an invalid length or format")
    return value


def _parse_canonical_utc_timestamp(value: object, *, field_name: str) -> datetime:
    if not isinstance(value, str):
        raise BootstrapMaterialConfigurationError(
            f"Bootstrap material {field_name} must be a timestamp"
        )
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError as error:
        raise BootstrapMaterialConfigurationError(
            f"Bootstrap material {field_name} must be a canonical UTC timestamp"
        ) from error
    if parsed.tzinfo is None or parsed.utcoffset() != timedelta(0):
        raise BootstrapMaterialConfigurationError(
            f"Bootstrap material {field_name} must be a canonical UTC timestamp"
        )
    normalized = parsed.astimezone(UTC)
    canonical = normalized.isoformat().replace("+00:00", "Z")
    if value != canonical:
        raise BootstrapMaterialConfigurationError(
            f"Bootstrap material {field_name} must be a canonical UTC timestamp"
        )
    return normalized


def _parse_canonical_uuid(value: object) -> uuid.UUID:
    if not isinstance(value, str):
        raise BootstrapMaterialConfigurationError(
            "Bootstrap material installationId must be a UUID"
        )
    try:
        parsed = uuid.UUID(value)
    except ValueError as error:
        raise BootstrapMaterialConfigurationError(
            "Bootstrap material installationId must be a canonical UUID"
        ) from error
    if value != str(parsed):
        raise BootstrapMaterialConfigurationError(
            "Bootstrap material installationId must be a canonical UUID"
        )
    return parsed


def _parse_canonical_origin(value: object) -> str:
    if not isinstance(value, str) or len(value) > 2048:
        raise BootstrapMaterialConfigurationError("Bootstrap material canonicalOrigin is invalid")
    if any(
        character.isspace() or ord(character) < 0x20 or ord(character) == 0x7F
        for character in value
    ):
        raise BootstrapMaterialConfigurationError("Bootstrap material canonicalOrigin is invalid")
    if "%" in value or "\\" in value:
        raise BootstrapMaterialConfigurationError("Bootstrap material canonicalOrigin is invalid")
    try:
        parsed = urlsplit(value)
        port = parsed.port
    except ValueError as error:
        raise BootstrapMaterialConfigurationError(
            "Bootstrap material canonicalOrigin is invalid"
        ) from error
    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.path
        or parsed.query
        or parsed.fragment
    ):
        raise BootstrapMaterialConfigurationError("Bootstrap material canonicalOrigin is invalid")
    try:
        hostname = parsed.hostname.encode("idna").decode("ascii")
    except UnicodeError as error:
        raise BootstrapMaterialConfigurationError(
            "Bootstrap material canonicalOrigin is invalid"
        ) from error
    hostname = hostname.lower()
    try:
        ipaddress.ip_address(hostname)
    except ValueError:
        if len(hostname) > 253 or any(
            not label
            or len(label) > 63
            or not label.replace("-", "").isalnum()
            or label.startswith("-")
            or label.endswith("-")
            for label in hostname.split(".")
        ):
            raise BootstrapMaterialConfigurationError(
                "Bootstrap material canonicalOrigin is invalid"
            ) from None
    if port is not None and not 1 <= port <= 65535:
        raise BootstrapMaterialConfigurationError("Bootstrap material canonicalOrigin is invalid")
    displayed_host = f"[{hostname}]" if ":" in hostname else hostname
    default_port = 80 if parsed.scheme == "http" else 443
    canonical_port = "" if port is None or port == default_port else f":{port}"
    canonical = f"{parsed.scheme}://{displayed_host}{canonical_port}"
    if value != canonical:
        raise BootstrapMaterialConfigurationError("Bootstrap material canonicalOrigin is invalid")
    return canonical


def _parse_bootstrap_descriptor(raw: str) -> BootstrapCapabilityMaterial:
    try:
        source = json.loads(raw, object_pairs_hook=_unique_bootstrap_descriptor_object)
    except (json.JSONDecodeError, RecursionError) as error:
        raise BootstrapMaterialConfigurationError(
            "Bootstrap material file is not valid JSON"
        ) from error
    if not isinstance(source, dict) or set(source) != _BOOTSTRAP_DESCRIPTOR_KEYS:
        raise BootstrapMaterialConfigurationError(
            "Bootstrap material JSON does not match descriptor schema v1"
        )
    if (
        not isinstance(source["schemaVersion"], int)
        or isinstance(source["schemaVersion"], bool)
        or source["schemaVersion"] != 1
    ):
        raise BootstrapMaterialConfigurationError("Bootstrap material schemaVersion is unsupported")
    issued_at = _parse_canonical_utc_timestamp(source["issuedAt"], field_name="issuedAt")
    expires_at = _parse_canonical_utc_timestamp(source["expiresAt"], field_name="expiresAt")
    if expires_at <= issued_at:
        raise BootstrapMaterialConfigurationError(
            "Bootstrap material expiresAt must be after issuedAt"
        )
    lifetime = expires_at - issued_at
    if not timedelta(minutes=5) <= lifetime <= timedelta(days=7):
        raise BootstrapMaterialConfigurationError(
            "Bootstrap material lifetime is outside the allowed bounds"
        )
    revoked_value = source["revokedAt"]
    revoked_at = (
        None
        if revoked_value is None
        else _parse_canonical_utc_timestamp(revoked_value, field_name="revokedAt")
    )
    if revoked_at is not None and revoked_at < issued_at:
        raise BootstrapMaterialConfigurationError("Bootstrap material revokedAt predates issuedAt")
    return BootstrapCapabilityMaterial(
        token=_validate_bootstrap_token(source["token"]),
        issued_at=issued_at,
        expires_at=expires_at,
        installation_id=_parse_canonical_uuid(source["installationId"]),
        canonical_origin=_parse_canonical_origin(source["canonicalOrigin"]),
        revoked_at=revoked_at,
        is_legacy=False,
    )


def load_bootstrap_capability_material_file(
    path: Path,
    *,
    environment: str,
) -> BootstrapCapabilityMaterial:
    """Load the v1 descriptor, retaining a strict plain-token upgrade fallback."""
    raw = _read_bootstrap_material_file(path, environment=environment)
    if raw.strip().startswith("{"):
        return _parse_bootstrap_descriptor(raw)
    return BootstrapCapabilityMaterial(
        token=_validate_legacy_bootstrap_token(raw.strip()),
        issued_at=None,
        expires_at=None,
        installation_id=None,
        canonical_origin=None,
        revoked_at=None,
        is_legacy=True,
    )


def load_bootstrap_token_file(path: Path, *, environment: str) -> str:
    """Backward-compatible private raw-token accessor for legacy callers."""
    return load_bootstrap_capability_material_file(path, environment=environment).token


# Only Turnstile today; another provider would join this literal and the dispatch
# in pandary.identity.human_verification.
HumanVerificationProvider = Literal["turnstile"]
HumanVerificationPolicy = Literal["adaptive", "always"]
DEFAULT_TRUSTED_PROXIES = "127.0.0.0/8 ::1/128 10.0.0.0/8 172.16.0.0/12 192.168.0.0/16 fc00::/7"
_HUMAN_VERIFICATION_FILE_MAX_BYTES = 4 * 1024
_TURNSTILE_KEY_PATTERN = re.compile(r"[A-Za-z0-9_-]{1,128}\Z")


class HumanVerificationConfigurationError(ValueError):
    """Raised for an invalid sign-in verification setup without exposing its secret."""


@dataclass(frozen=True, slots=True)
class HumanVerificationConfig:
    """The resolved sign-in verification setup for this installation."""

    provider: HumanVerificationProvider | None
    policy: HumanVerificationPolicy
    turnstile_site_key: str | None
    turnstile_secret_key: str | None = field(repr=False)


class _HumanVerificationFile(BaseModel):
    model_config = ConfigDict(extra="forbid")

    provider: Literal["off", "turnstile"] = "off"
    policy: HumanVerificationPolicy = "adaptive"
    turnstile_site_key: str | None = None
    turnstile_secret_key: SecretStr | None = None


def load_human_verification_file(path: Path) -> _HumanVerificationFile | None:
    """Read the optional verification file; ``None`` means missing or empty."""
    try:
        metadata = path.stat()
    except FileNotFoundError:
        return None
    except OSError as error:
        raise HumanVerificationConfigurationError(
            "Human verification file is unavailable"
        ) from error
    if not stat.S_ISREG(metadata.st_mode) or metadata.st_size > _HUMAN_VERIFICATION_FILE_MAX_BYTES:
        raise HumanVerificationConfigurationError(
            "Human verification file must be a small regular file"
        )
    try:
        raw = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as error:
        raise HumanVerificationConfigurationError(
            "Human verification file is unavailable"
        ) from error
    if not raw.strip():
        return None
    try:
        decoded = json.loads(raw, object_pairs_hook=_unique_json_object)
        return _HumanVerificationFile.model_validate(decoded)
    except ValueError as error:
        raise HumanVerificationConfigurationError(
            "Human verification file must be a JSON object with known settings"
        ) from error


class Settings(BaseSettings):
    """Runtime configuration loaded only at process boundaries."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_prefix="PANDARY_",
        extra="ignore",
        case_sensitive=False,
    )

    environment: Literal["development", "test", "production"] = "development"
    log_level: str = "INFO"
    operational_log_capacity: int = Field(default=500, ge=100, le=5000)
    api_host: str = "127.0.0.1"
    api_port: int = Field(default=8000, ge=1, le=65535)
    web_origin: AnyHttpUrl = AnyHttpUrl("http://localhost:5173")

    discovery_enabled: bool = False
    discovery_service_name: str = Field(default="Pandary", min_length=1, max_length=63)
    discovery_scheme: Literal["http", "https"] = "http"
    discovery_port: int = Field(default=8080, ge=1, le=65535)
    discovery_origin: str | None = None
    discovery_addresses: str | None = None

    database_url: SecretStr = SecretStr(
        "postgresql+psycopg://pandary:pandary@localhost:5432/pandary"
    )
    # The main pool serves ordinary requests and must never be held across a body
    # stream or a model or tool call. SQLAlchemy's own defaults (5 + 10, 30 s) are
    # kept, now explicit.
    database_pool_size: int = Field(default=5, ge=1, le=100)
    database_pool_max_overflow: int = Field(default=10, ge=0, le=100)
    database_pool_timeout_seconds: float = Field(default=30.0, gt=0, le=300)
    # The lock pool holds the session advisory locks that last for a whole upload,
    # model call or tool call. It never overflows, and a checkout that finds it empty
    # fails fast, so a busy lock pool never delays ordinary requests.
    database_lock_pool_size: int = Field(default=10, ge=1, le=100)
    database_lock_pool_timeout_seconds: float = Field(default=0.5, gt=0, le=30)
    # How long a retry of an upload waits for the request already streaming it.
    upload_lock_wait_seconds: float = Field(default=120.0, ge=1, le=900)
    broker_url: SecretStr = SecretStr("redis://localhost:6379/0")
    media_root: Path = Path("./data/media")
    image_derivatives_enabled: bool = True
    image_preview_long_edge: int = Field(default=3000, ge=512, le=3000)
    image_thumbnail_long_edge: int = Field(default=480, ge=128, le=1024)
    image_webp_quality: int = Field(default=82, ge=1, le=100)
    image_webp_effort: int = Field(default=4, ge=0, le=6)
    image_encoding_threads: int = Field(default=2, ge=1, le=4)
    image_encoding_concurrency: int = Field(default=1, ge=1, le=4)
    # Transitional legacy input. It is deliberately separate from both new keyrings.
    # Existing V1 credentials and session hashes require it until their explicit rotations.
    secret_key: SecretStr | None = SecretStr("change-me-before-shared-use")
    vault_active_key_id: str | None = Field(default=None, min_length=1, max_length=64)
    vault_keyring_file: Path | None = None
    auth_active_key_id: str | None = Field(default=None, min_length=1, max_length=64)
    auth_keyring_file: Path | None = None
    bootstrap_token_file: Path | None = None
    bootstrap_capability_lifetime_seconds: int = Field(
        default=24 * 60 * 60,
        ge=5 * 60,
        le=7 * 24 * 60 * 60,
    )
    allow_insecure_lan: bool = False
    session_cookie_name: str = "pandary_session"
    csrf_cookie_name: str = "pandary_csrf"
    session_lifetime_hours: int = Field(default=24 * 30, ge=1, le=24 * 365)
    integration_token_default_lifetime_days: int = Field(default=365, ge=1, le=3650)
    integration_token_max_lifetime_days: int = Field(default=3650, ge=1, le=3650)
    mobile_access_lifetime_minutes: int = Field(default=15, ge=5, le=60)
    mobile_refresh_lifetime_days: int = Field(default=90, ge=1, le=365)
    authentication_touch_interval_seconds: int = Field(default=300, ge=30, le=3600)
    auth_login_attempt_limit: int = Field(default=8, ge=2, le=100)
    auth_login_window_seconds: int = Field(default=300, ge=30, le=3600)
    auth_login_lockout_seconds: int = Field(default=900, ge=30, le=86_400)
    # Pre-authentication failures counted per client network (an IPv4 address
    # or an IPv6 /64) across sign-in, pairing and first-owner setup.
    auth_network_window_seconds: int = Field(default=900, ge=60, le=86_400)
    auth_network_verification_after: int = Field(default=5, ge=1, le=1000)
    auth_network_attempt_limit: int = Field(default=30, ge=2, le=10_000)
    auth_network_lockout_seconds: int = Field(default=900, ge=60, le=86_400)
    # Proxies whose X-Forwarded-For hops are believed. The API is only ever
    # reached through Pandary's own proxies, which overwrite the header at the
    # edge, so private and loopback ranges are trusted by default.
    trusted_proxies: str = DEFAULT_TRUSTED_PROXIES
    human_verification: Literal["off", "turnstile"] = "off"
    human_verification_policy: HumanVerificationPolicy = "adaptive"
    human_verification_file: Path | None = None
    turnstile_site_key: str | None = None
    turnstile_secret_key: SecretStr | None = None
    mail_file: Path | None = None
    maximum_upload_bytes: int = Field(default=100 * 1024 * 1024, ge=1024)
    upload_session_lifetime_hours: int = Field(default=24, ge=1, le=24 * 7)
    # Deletion is immediately hidden from normal reads and syncs, but remains
    # reversible until the server-controlled physical-purge deadline. A future
    # workspace policy may narrow this setting; requests never choose their own.
    node_tombstone_grace_days: int = Field(default=30, ge=1, le=365)

    google_books_api_key: SecretStr | None = None
    open_library_contact: str | None = None
    jina_api_key: SecretStr | None = None

    external_request_timeout_seconds: float = Field(default=8.0, gt=0, le=60)
    external_max_results: int = Field(default=10, ge=1, le=50)
    outgoing_private_hosts: str = ""

    @model_validator(mode="after")
    def validate_integration_lifetime(self) -> Self:
        if self.integration_token_default_lifetime_days > self.integration_token_max_lifetime_days:
            raise ValueError("Integration token default lifetime exceeds configured maximum")
        return self

    @model_validator(mode="after")
    def validate_sign_in_limits(self) -> Self:
        _ = self.trusted_proxy_networks
        if self.auth_network_verification_after >= self.auth_network_attempt_limit:
            raise ValueError("Network verification must start before the network attempt limit")
        return self

    @model_validator(mode="after")
    def validate_outgoing_private_hosts(self) -> Self:
        _ = self.outgoing_private_allowlist
        return self

    @cached_property
    def outgoing_private_allowlist(self) -> OutgoingPrivateAllowlist:
        try:
            return OutgoingPrivateAllowlist.parse(self.outgoing_private_hosts)
        except ValueError as error:
            raise ValueError(f"PANDARY_OUTGOING_PRIVATE_HOSTS is invalid: {error}") from error

    @cached_property
    def trusted_proxy_networks(
        self,
    ) -> tuple[ipaddress.IPv4Network | ipaddress.IPv6Network, ...]:
        networks: list[ipaddress.IPv4Network | ipaddress.IPv6Network] = []
        for item in self.trusted_proxies.replace(",", " ").split():
            try:
                networks.append(ipaddress.ip_network(item, strict=False))
            except ValueError as error:
                raise ValueError(f"Invalid trusted proxy address or range: {item}") from error
        return tuple(networks)

    @cached_property
    def human_verification_config(self) -> HumanVerificationConfig:
        """Resolve the environment settings, replaced wholesale by a non-empty file."""
        provider: str = self.human_verification
        policy: HumanVerificationPolicy = self.human_verification_policy
        site_key = self.turnstile_site_key
        secret = self.turnstile_secret_key
        if self.human_verification_file is not None:
            from_file = load_human_verification_file(self.human_verification_file)
            if from_file is not None:
                provider = from_file.provider
                policy = from_file.policy
                site_key = from_file.turnstile_site_key
                secret = from_file.turnstile_secret_key
        if provider == "turnstile":
            secret_value = secret.get_secret_value() if secret is not None else ""
            if site_key is None or _TURNSTILE_KEY_PATTERN.fullmatch(site_key) is None:
                raise HumanVerificationConfigurationError("Turnstile needs a valid site key")
            if _TURNSTILE_KEY_PATTERN.fullmatch(secret_value) is None:
                raise HumanVerificationConfigurationError("Turnstile needs a valid secret key")
            return HumanVerificationConfig(
                provider="turnstile",
                policy=policy,
                turnstile_site_key=site_key,
                turnstile_secret_key=secret_value,
            )
        return HumanVerificationConfig(
            provider=None,
            policy=policy,
            turnstile_site_key=None,
            turnstile_secret_key=None,
        )

    @cached_property
    def mail_config(self) -> MailConfig | None:
        """The operator's mail settings, or ``None`` while mail is off."""
        if self.mail_file is None:
            return None
        return load_mail_config(self.mail_file)

    @property
    def secure_cookies(self) -> bool:
        return self.environment == "production" and self.web_origin.scheme == "https"

    @property
    def legacy_secret_key(self) -> str:
        return self.secret_key.get_secret_value() if self.secret_key is not None else ""

    @cached_property
    def vault_keyring(self) -> Mapping[str, bytes]:
        if self.vault_keyring_file is None:
            if self.environment == "production":
                return {}
            # Test/development convenience only. Production never silently derives a vault key.
            return {
                "development-derived-vault-v2": hmac.digest(
                    self.legacy_secret_key.encode("utf-8"),
                    b"pandary/development/vault-v2",
                    hashlib.sha256,
                )
            }
        return load_keyring_file(self.vault_keyring_file, environment=self.environment)

    @cached_property
    def auth_keyring(self) -> Mapping[str, bytes]:
        if self.auth_keyring_file is None:
            return {}
        return load_keyring_file(self.auth_keyring_file, environment=self.environment)

    @property
    def effective_vault_active_key_id(self) -> str | None:
        if self.vault_active_key_id is not None:
            return self.vault_active_key_id
        return "development-derived-vault-v2" if self.environment != "production" else None

    @property
    def vault_active_key(self) -> bytes | None:
        active_key_id = self.effective_vault_active_key_id
        if active_key_id is None:
            return None
        try:
            return self.vault_keyring[active_key_id]
        except KeyError as error:
            raise KeyringConfigurationError("Configured active vault key ID is absent") from error

    @property
    def auth_active_key(self) -> bytes | str:
        if self.auth_active_key_id is None:
            return self.legacy_secret_key
        try:
            return self.auth_keyring[self.auth_active_key_id]
        except KeyError as error:
            raise KeyringConfigurationError(
                "Configured active authentication key ID is absent"
            ) from error

    @cached_property
    def bootstrap_capability_material(self) -> BootstrapCapabilityMaterial | None:
        if self.bootstrap_token_file is None:
            return None
        return load_bootstrap_capability_material_file(
            self.bootstrap_token_file,
            environment=self.environment,
        )

    @cached_property
    def bootstrap_token(self) -> str | None:
        """Backward-compatible private raw-token accessor for existing callers."""
        material = self.bootstrap_capability_material
        return material.token if material is not None else None

    def security_configuration_errors(self) -> list[str]:
        """Return non-secret errors for readiness and lifecycle preflight."""
        errors: list[str] = []
        legacy = self.legacy_secret_key
        if self.environment == "production":
            if legacy in _KNOWN_INSECURE_SECRETS and self.auth_active_key_id is None:
                errors.append("legacy authentication secret is a known placeholder")
            if self.web_origin.scheme != "https" and not self.allow_insecure_lan:
                errors.append("production HTTP origin requires allow_insecure_lan")
        try:
            vault_keyring = self.vault_keyring
        except KeyringConfigurationError:
            vault_keyring = {}
            errors.append("vault keyring file is invalid or unavailable")
        try:
            auth_keyring = self.auth_keyring
        except KeyringConfigurationError:
            auth_keyring = {}
            errors.append("authentication keyring file is invalid or unavailable")
        try:
            _ = self.bootstrap_capability_material
        except KeyringConfigurationError:
            errors.append("bootstrap token file is invalid or unavailable")
        try:
            _ = self.human_verification_config
        except HumanVerificationConfigurationError as error:
            errors.append(f"human verification is misconfigured: {error}")
        try:
            _ = self.mail_config
        except MailConfigurationError as error:
            errors.append(f"mail is misconfigured: {error}")
        for kind, active_key_id, keyring in (
            ("vault", self.vault_active_key_id, vault_keyring),
            ("authentication", self.auth_active_key_id, auth_keyring),
        ):
            if active_key_id is not None and active_key_id not in keyring:
                errors.append(f"configured active {kind} key is unavailable")
        if self.environment == "production" and self.vault_active_key_id is None:
            errors.append("production requires an active vault key ID")
        if self.environment == "production" and self.auth_active_key_id is None:
            errors.append("production requires an active authentication key ID")
        if self.environment == "production" and self.bootstrap_token_file is None:
            errors.append("production requires a bootstrap token file")
        if (
            self.environment == "production"
            and self.vault_active_key_id is not None
            and self.auth_active_key_id is not None
            and self.vault_active_key_id in vault_keyring
            and self.auth_active_key_id in auth_keyring
            and hmac.compare_digest(
                vault_keyring[self.vault_active_key_id], auth_keyring[self.auth_active_key_id]
            )
        ):
            errors.append("production vault and authentication active keys must be independent")
        return errors


@lru_cache
def get_settings() -> Settings:
    return Settings()
