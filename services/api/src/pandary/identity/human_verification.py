"""Optional human verification before a password is checked.

Cloudflare Turnstile is the one provider: the browser solves a Cloudflare widget
and the token is checked with Cloudflare's siteverify endpoint. ``verify_human``
dispatches on the configured provider, so another one would be a new branch.

Each accepted token is recorded as spent, so it buys exactly one attempt.
"""

from __future__ import annotations

import hashlib
import logging
from datetime import datetime, timedelta
from enum import StrEnum
from typing import cast
from urllib.parse import urlsplit

import httpx
from sqlalchemy.ext.asyncio import AsyncSession

from pandary.config import HumanVerificationConfig, Settings
from pandary.http_safety import bounded_json
from pandary.identity.client_address import IPAddress
from pandary.identity.sign_in_guard import spend_verification

logger = logging.getLogger(__name__)

TURNSTILE_SITEVERIFY_URL = "https://challenges.cloudflare.com/turnstile/v0/siteverify"
TURNSTILE_ACTION = "sign-in"
# A Turnstile token is valid for 300 seconds after it is issued.
_TURNSTILE_TOKEN_LIFETIME = timedelta(minutes=6)
_TURNSTILE_RESPONSE_BUDGET = 16 * 1024
# Cloudflare treats these as the caller's own fault; anything else may pass.
_TURNSTILE_CONFIGURATION_ERRORS = frozenset({"missing-input-secret", "invalid-input-secret"})


class VerificationResult(StrEnum):
    VERIFIED = "verified"
    FAILED = "failed"
    UNAVAILABLE = "unavailable"


async def _verify_turnstile(
    token: str,
    *,
    config: HumanVerificationConfig,
    settings: Settings,
    client: httpx.AsyncClient,
    client_address: IPAddress | None,
    session: AsyncSession,
    now: datetime,
) -> VerificationResult:
    if config.turnstile_secret_key is None or len(token) > 2048:
        return VerificationResult.FAILED
    form = {"secret": config.turnstile_secret_key, "response": token}
    if client_address is not None:
        form["remoteip"] = str(client_address)
    try:
        response = await client.post(TURNSTILE_SITEVERIFY_URL, data=form)
        body = bounded_json(response, maximum_bytes=_TURNSTILE_RESPONSE_BUDGET)
    except (httpx.HTTPError, ValueError) as error:
        logger.warning("Turnstile verification was unavailable: %s", type(error).__name__)
        return VerificationResult.UNAVAILABLE
    if response.status_code >= 500 or not isinstance(body, dict):
        logger.warning("Turnstile verification returned HTTP %s", response.status_code)
        return VerificationResult.UNAVAILABLE
    result = cast(dict[str, object], body)
    error_codes = result.get("error-codes")
    codes: set[str] = (
        {code for code in cast(list[object], error_codes) if isinstance(code, str)}
        if isinstance(error_codes, list)
        else set()
    )
    if result.get("success") is not True:
        if codes & _TURNSTILE_CONFIGURATION_ERRORS or "internal-error" in codes:
            logger.warning("Turnstile rejected the request: %s", ", ".join(sorted(codes)))
            return VerificationResult.UNAVAILABLE
        return VerificationResult.FAILED
    # Cloudflare's test keys answer for example.com without an action, so the
    # origin is enforced only where it identifies the real site.
    action = result.get("action")
    if action not in (None, "", TURNSTILE_ACTION):
        return VerificationResult.FAILED
    hostname = result.get("hostname")
    expected_hostname = urlsplit(str(settings.web_origin)).hostname
    if settings.environment == "production" and hostname != expected_hostname:
        logger.warning("Turnstile token was issued for another hostname")
        return VerificationResult.FAILED
    # Cloudflare's own duplicate check is eventually consistent; this one is not.
    fresh = await spend_verification(
        session,
        token_digest=hashlib.sha256(b"turnstile:" + token.encode("utf-8")).digest(),
        expires_at=now + _TURNSTILE_TOKEN_LIFETIME,
        now=now,
    )
    return VerificationResult.VERIFIED if fresh else VerificationResult.FAILED


async def verify_human(
    token: str,
    *,
    config: HumanVerificationConfig,
    settings: Settings,
    client: httpx.AsyncClient,
    client_address: IPAddress | None,
    session: AsyncSession,
    now: datetime,
) -> VerificationResult:
    if config.provider == "turnstile":
        return await _verify_turnstile(
            token,
            config=config,
            settings=settings,
            client=client,
            client_address=client_address,
            session=session,
            now=now,
        )
    return VerificationResult.FAILED
