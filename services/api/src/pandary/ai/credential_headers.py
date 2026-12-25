"""Shared provider credential header construction.

Callers keep their own configuration errors because those types and messages reach
users or decide retries. Each caller supplies a factory that builds its existing
exception, so the credential lookup stays in one place without changing behaviour.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any, Protocol


class HeaderConfig(Protocol):
    @property
    def provider_type(self) -> str: ...

    @property
    def auth_strategy(self) -> str: ...

    @property
    def credentials(self) -> Mapping[str, Any]: ...

    @property
    def transport_settings(self) -> Mapping[str, object]: ...


def _credential_token(
    config: HeaderConfig,
    *,
    missing_credential: Callable[[], Exception],
) -> str:
    token = config.credentials.get("api_key") or config.credentials.get("bearer_token")
    if not isinstance(token, str) or not token:
        raise missing_credential()
    return token


def bearer_headers(
    config: HeaderConfig,
    *,
    missing_credential: Callable[[], Exception],
) -> dict[str, str]:
    headers: dict[str, str] = {}
    if config.auth_strategy != "none":
        token = _credential_token(config, missing_credential=missing_credential)
        headers["Authorization"] = f"Bearer {token}"
    if config.provider_type == "openrouter":
        referer = config.transport_settings.get("http_referer")
        title = config.transport_settings.get("app_title")
        if isinstance(referer, str) and referer.strip():
            headers["HTTP-Referer"] = referer.strip()[:2048]
        if isinstance(title, str) and title.strip():
            headers["X-OpenRouter-Title"] = title.strip()[:160]
    return headers


def anthropic_headers(
    config: HeaderConfig,
    *,
    missing_credential: Callable[[], Exception],
) -> dict[str, str]:
    headers = {
        "anthropic-version": str(config.transport_settings.get("anthropic_version", "2023-06-01"))[
            :80
        ]
    }
    if config.auth_strategy == "none":
        return headers
    token = _credential_token(config, missing_credential=missing_credential)
    if config.provider_type == "anthropic" and config.auth_strategy == "api_key":
        headers["x-api-key"] = token
    else:
        headers["Authorization"] = f"Bearer {token}"
    return headers
