import base64
import hashlib
import hmac
import secrets

from cryptography.exceptions import InvalidKey
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt

SCRYPT_LENGTH = 32
SCRYPT_N = 2**15
SCRYPT_R = 8
SCRYPT_P = 1


def _encode(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).rstrip(b"=").decode("ascii")


def _decode(value: str) -> bytes:
    return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    derived = Scrypt(salt=salt, length=SCRYPT_LENGTH, n=SCRYPT_N, r=SCRYPT_R, p=SCRYPT_P).derive(
        password.encode("utf-8")
    )
    return f"scrypt$n={SCRYPT_N},r={SCRYPT_R},p={SCRYPT_P}${_encode(salt)}${_encode(derived)}"


def verify_password(password: str, encoded: str) -> bool:
    try:
        algorithm, parameters, encoded_salt, encoded_derived = encoded.split("$", 3)
        if algorithm != "scrypt":
            return False
        parsed = dict(part.split("=", 1) for part in parameters.split(","))
        n, r, p = int(parsed["n"]), int(parsed["r"]), int(parsed["p"])
        if (n, r, p) != (SCRYPT_N, SCRYPT_R, SCRYPT_P):
            return False
        Scrypt(
            salt=_decode(encoded_salt),
            length=SCRYPT_LENGTH,
            n=n,
            r=r,
            p=p,
        ).verify(password.encode("utf-8"), _decode(encoded_derived))
    except InvalidKey, KeyError, TypeError, ValueError:
        return False
    return True


def new_session_token() -> str:
    return secrets.token_urlsafe(32)


def new_refresh_token() -> str:
    return secrets.token_urlsafe(48)


def new_csrf_token() -> str:
    return secrets.token_urlsafe(24)


def token_digest(token: str, secret_key: str | bytes) -> bytes:
    key = secret_key.encode("utf-8") if isinstance(secret_key, str) else secret_key
    return hmac.digest(key, token.encode("utf-8"), hashlib.sha256)
