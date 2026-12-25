import base64
import json
import time
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlsplit, urlunsplit

import httpx
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa

from pandary.ai.credential_headers import anthropic_headers, bearer_headers
from pandary.net.guarded import BlockedOutgoingAddress, private_network_access


@dataclass(frozen=True, slots=True)
class ProviderProbeConfig:
    provider_type: str
    base_url: str | None
    project: str | None
    location: str | None
    auth_strategy: str
    credentials: dict[str, Any] = field(repr=False)
    timeout_seconds: int = 60
    transport_settings: dict[str, object] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class ProbeResult:
    success: bool
    detail: str
    latency_ms: int
    status_code: int | None = None
    observed_capabilities: dict[str, Any] = field(default_factory=dict)
    diagnostics: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class DiscoveredProviderModel:
    provider_model_id: str
    display_name: str
    suggested_api_dialect: str | None = None
    owned_by: str | None = None
    lifecycle_state: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class ModelDiscoveryResult:
    success: bool
    detail: str
    latency_ms: int
    status_code: int | None = None
    models: list[DiscoveredProviderModel] = field(default_factory=list)
    truncated: bool = False
    diagnostics: dict[str, Any] = field(default_factory=dict)


class ProbeConfigurationError(ValueError):
    pass


def _missing_credential() -> ProbeConfigurationError:
    return ProbeConfigurationError("The selected authentication strategy needs a token")


_DEFAULT_BASE_URLS = {
    "openai": "https://api.openai.com/v1",
    "anthropic": "https://api.anthropic.com/v1",
    "openrouter": "https://openrouter.ai/api/v1",
    "opencode_go": "https://opencode.ai/zen/go/v1",
}


_OPENCODE_GO_DIALECTS = {
    "grok-4.5": "openai_chat",
    "glm-5.2": "openai_chat",
    "glm-5.1": "openai_chat",
    "kimi-k3": "openai_chat",
    "kimi-k2.7-code": "openai_chat",
    "kimi-k2.6": "openai_chat",
    "deepseek-v4-pro": "openai_chat",
    "deepseek-v4-flash": "openai_chat",
    "mimo-v2.5": "openai_chat",
    "mimo-v2.5-pro": "openai_chat",
    "hy3": "openai_chat",
    "gpt-5.6-luna": "openai_responses",
    "minimax-m3": "anthropic_messages",
    "minimax-m2.7": "anthropic_messages",
    "minimax-m2.5": "anthropic_messages",
    "qwen3.8-max": "anthropic_messages",
    "qwen3.7-max": "anthropic_messages",
    "qwen3.7-plus": "anthropic_messages",
    "qwen3.6-plus": "anthropic_messages",
}


def _base_url(config: ProviderProbeConfig) -> str:
    if config.base_url:
        return config.base_url
    return _DEFAULT_BASE_URLS.get(config.provider_type, "https://api.openai.com/v1")


def _lm_studio_catalogue_url(config: ProviderProbeConfig) -> str:
    parsed = urlsplit(_base_url(config))
    path = parsed.path.rstrip("/")
    if path.endswith("/v1"):
        path = path[:-3]
    return urlunsplit((parsed.scheme, parsed.netloc, f"{path}/api/v1/models", "", ""))


def _openai_catalogue_url(config: ProviderProbeConfig) -> str:
    base_url = _base_url(config).rstrip("/")
    if (
        config.provider_type == "openrouter"
        and config.transport_settings.get("user_catalogue") is True
    ):
        return f"{base_url}/models/user"
    return f"{base_url}/models"


def _routing_parameters(config: ProviderProbeConfig) -> dict[str, object]:
    if config.provider_type != "openrouter":
        return {}
    routing = config.transport_settings.get("provider_routing")
    if not isinstance(routing, dict):
        return {}
    allowed = {
        "order",
        "allow_fallbacks",
        "require_parameters",
        "data_collection",
        "zdr",
        "enforce_distillable_text",
        "only",
        "ignore",
        "quantizations",
        "sort",
        "preferred_min_throughput",
        "preferred_max_latency",
        "max_price",
    }
    clean = {str(key): value for key, value in routing.items() if key in allowed}
    return {"provider": clean} if clean else {}


def _vertex_embed_config(default_parameters: dict[str, object]) -> dict[str, object]:
    config: dict[str, object] = {}
    output_dimensionality = default_parameters.get("output_dimensionality")
    if (
        isinstance(output_dimensionality, int)
        and not isinstance(output_dimensionality, bool)
        and output_dimensionality > 0
    ):
        config["outputDimensionality"] = output_dimensionality
    for source, target in (
        ("auto_truncate", "autoTruncate"),
        ("document_ocr", "documentOcr"),
        ("audio_track_extraction", "audioTrackExtraction"),
    ):
        value = default_parameters.get(source)
        if isinstance(value, bool):
            config[target] = value
    return config


async def probe_connection(
    client: httpx.AsyncClient,
    config: ProviderProbeConfig,
) -> ProbeResult:
    with private_network_access(config.transport_settings):
        started = time.monotonic()
        try:
            if config.provider_type == "vertex":
                if not config.project or not config.location:
                    raise ProbeConfigurationError("Vertex requires project and location")
                access_token = await _vertex_access_token(client, config)
                if _supplied_vertex_token(config) is not None:
                    response = await client.get(
                        f"{_vertex_api_root(config).rstrip('/')}/v1beta1/publishers/google/models",
                        headers={"Authorization": f"Bearer {access_token}"},
                        params={"pageSize": 1, "listAllVersions": "false"},
                        timeout=config.timeout_seconds,
                    )
                    response.raise_for_status()
                    return ProbeResult(
                        success=True,
                        detail="The supplied Vertex access token was validated.",
                        latency_ms=round((time.monotonic() - started) * 1000),
                        status_code=response.status_code,
                    )
                return ProbeResult(
                    success=True,
                    detail="Vertex credentials were validated and an access token was obtained.",
                    latency_ms=round((time.monotonic() - started) * 1000),
                )
            if config.provider_type == "lm_studio":
                url = _lm_studio_catalogue_url(config)
                headers = bearer_headers(config, missing_credential=_missing_credential)
            elif config.provider_type == "anthropic":
                url = f"{_base_url(config).rstrip('/')}/models"
                headers = anthropic_headers(config, missing_credential=_missing_credential)
            else:
                url = _openai_catalogue_url(config)
                headers = bearer_headers(config, missing_credential=_missing_credential)
            response = await client.get(
                url,
                headers=headers,
                timeout=config.timeout_seconds,
            )
            response.raise_for_status()
        except httpx.HTTPStatusError as error:
            return _http_failure(error, started)
        except httpx.HTTPError as error:
            return ProbeResult(
                success=False,
                detail=_connection_problem("Provider connection failed", error),
                latency_ms=round((time.monotonic() - started) * 1000),
                diagnostics={"error_type": type(error).__name__},
            )
        return ProbeResult(
            success=True,
            detail="The provider model catalogue responded successfully.",
            latency_ms=round((time.monotonic() - started) * 1000),
            status_code=response.status_code,
        )


async def discover_provider_models(
    client: httpx.AsyncClient,
    config: ProviderProbeConfig,
) -> ModelDiscoveryResult:
    with private_network_access(config.transport_settings):
        started = time.monotonic()
        try:
            if config.provider_type == "vertex":
                return await _discover_vertex_models(client, config, started=started)
            if config.provider_type == "anthropic":
                return await _discover_anthropic_models(client, config, started=started)
            if config.provider_type == "lm_studio":
                return await _discover_lm_studio_models(client, config, started=started)
            return await _discover_openai_models(client, config, started=started)
        except httpx.HTTPStatusError as error:
            failure = _http_failure(error, started)
            return ModelDiscoveryResult(
                success=False,
                detail=failure.detail,
                latency_ms=failure.latency_ms,
                status_code=failure.status_code,
                diagnostics=failure.diagnostics,
            )
        except httpx.HTTPError as error:
            return ModelDiscoveryResult(
                success=False,
                detail=_connection_problem("Model catalogue request failed", error),
                latency_ms=round((time.monotonic() - started) * 1000),
                diagnostics={"error_type": type(error).__name__},
            )


async def _discover_openai_models(
    client: httpx.AsyncClient,
    config: ProviderProbeConfig,
    *,
    started: float,
) -> ModelDiscoveryResult:
    response = await client.get(
        _openai_catalogue_url(config),
        headers=bearer_headers(config, missing_credential=_missing_credential),
        timeout=config.timeout_seconds,
    )
    response.raise_for_status()
    try:
        payload = response.json()
    except ValueError:
        return _invalid_catalogue_result(started, response.status_code)
    if not isinstance(payload, Mapping) or not isinstance(payload.get("data"), list):
        return _invalid_catalogue_result(started, response.status_code)

    discovered: list[DiscoveredProviderModel] = []
    seen: set[str] = set()
    skipped = 0
    raw_models = payload["data"]
    for raw_model in raw_models:
        if not isinstance(raw_model, Mapping):
            skipped += 1
            continue
        model_id = raw_model.get("id")
        if not isinstance(model_id, str) or not model_id.strip() or len(model_id.strip()) > 500:
            skipped += 1
            continue
        model_id = model_id.strip()
        if model_id in seen:
            continue
        seen.add(model_id)
        owner = raw_model.get("owned_by")
        created = raw_model.get("created")
        metadata: dict[str, Any] = {}
        if isinstance(created, int):
            metadata["created"] = created
        object_type = raw_model.get("object")
        if isinstance(object_type, str):
            metadata["object"] = object_type[:160]
        for source_key, target_key in (
            ("context_length", "context_length"),
            ("supported_parameters", "supported_parameters"),
            ("architecture", "architecture"),
            ("top_provider", "top_provider"),
            ("pricing", "pricing"),
        ):
            value = raw_model.get(source_key)
            if isinstance(value, str | int | float | bool | list | dict):
                metadata[target_key] = value
        display_name = raw_model.get("name")
        suggested_dialect = _suggest_api_dialect(config.provider_type, model_id)
        if config.provider_type == "openrouter":
            architecture = raw_model.get("architecture")
            output_modalities = (
                architecture.get("output_modalities") if isinstance(architecture, Mapping) else None
            )
            if isinstance(output_modalities, list) and "embeddings" in output_modalities:
                suggested_dialect = "openai_embeddings"
        discovered.append(
            DiscoveredProviderModel(
                provider_model_id=model_id,
                display_name=(
                    display_name[:160]
                    if isinstance(display_name, str) and display_name.strip()
                    else model_id
                ),
                suggested_api_dialect=suggested_dialect,
                owned_by=owner[:160] if isinstance(owner, str) else None,
                metadata=metadata,
            )
        )

    limit = 1000
    truncated = len(discovered) > limit
    discovered = sorted(discovered, key=lambda model: model.provider_model_id.casefold())[:limit]
    diagnostics: dict[str, Any] = {"records_received": len(raw_models)}
    if skipped:
        diagnostics["records_skipped"] = skipped
    return ModelDiscoveryResult(
        success=True,
        detail=f"Fetched {len(discovered)} models from the provider catalogue.",
        latency_ms=round((time.monotonic() - started) * 1000),
        status_code=response.status_code,
        models=discovered,
        truncated=truncated,
        diagnostics=diagnostics,
    )


async def _discover_anthropic_models(
    client: httpx.AsyncClient,
    config: ProviderProbeConfig,
    *,
    started: float,
) -> ModelDiscoveryResult:
    models: list[DiscoveredProviderModel] = []
    after_id: str | None = None
    pages = 0
    status_code: int | None = None
    while pages < 10 and len(models) < 1000:
        params: dict[str, str | int] = {"limit": 100}
        if after_id:
            params["after_id"] = after_id
        response = await client.get(
            f"{_base_url(config).rstrip('/')}/models",
            headers=anthropic_headers(config, missing_credential=_missing_credential),
            params=params,
            timeout=config.timeout_seconds,
        )
        response.raise_for_status()
        status_code = response.status_code
        try:
            payload = response.json()
        except ValueError:
            return _invalid_catalogue_result(started, response.status_code)
        if not isinstance(payload, Mapping) or not isinstance(payload.get("data"), list):
            return _invalid_catalogue_result(started, response.status_code)
        pages += 1
        for raw_model in payload["data"]:
            if not isinstance(raw_model, Mapping):
                continue
            model_id = raw_model.get("id")
            if not isinstance(model_id, str) or not model_id.strip():
                continue
            metadata: dict[str, Any] = {}
            for key in ("created_at", "max_input_tokens", "max_tokens", "capabilities"):
                value = raw_model.get(key)
                if isinstance(value, str | int | float | bool | list | dict):
                    metadata[key] = value
            display_name = raw_model.get("display_name")
            models.append(
                DiscoveredProviderModel(
                    provider_model_id=model_id.strip(),
                    display_name=(
                        display_name[:160]
                        if isinstance(display_name, str) and display_name.strip()
                        else model_id.strip()
                    ),
                    suggested_api_dialect="anthropic_messages",
                    owned_by="anthropic",
                    metadata=metadata,
                )
            )
        if payload.get("has_more") is not True:
            after_id = None
            break
        next_id = payload.get("last_id")
        if not isinstance(next_id, str) or not next_id:
            break
        after_id = next_id
    models.sort(key=lambda model: model.provider_model_id.casefold())
    return ModelDiscoveryResult(
        success=True,
        detail=f"Fetched {len(models)} models from the Anthropic catalogue.",
        latency_ms=round((time.monotonic() - started) * 1000),
        status_code=status_code,
        models=models[:1000],
        truncated=len(models) > 1000 or (pages == 10 and after_id is not None),
        diagnostics={"pages_fetched": pages},
    )


async def _discover_lm_studio_models(
    client: httpx.AsyncClient,
    config: ProviderProbeConfig,
    *,
    started: float,
) -> ModelDiscoveryResult:
    response = await client.get(
        _lm_studio_catalogue_url(config),
        headers=bearer_headers(config, missing_credential=_missing_credential),
        timeout=config.timeout_seconds,
    )
    response.raise_for_status()
    try:
        payload = response.json()
    except ValueError:
        return _invalid_catalogue_result(started, response.status_code)
    if not isinstance(payload, Mapping) or not isinstance(payload.get("models"), list):
        return _invalid_catalogue_result(started, response.status_code)
    models: list[DiscoveredProviderModel] = []
    for raw_model in payload["models"]:
        if not isinstance(raw_model, Mapping):
            continue
        model_id = raw_model.get("key")
        if not isinstance(model_id, str) or not model_id.strip():
            continue
        model_type = raw_model.get("type")
        display_name = raw_model.get("display_name")
        metadata: dict[str, Any] = {}
        for key in (
            "type",
            "format",
            "params_string",
            "max_context_length",
            "quantization",
            "size_bytes",
        ):
            value = raw_model.get(key)
            if isinstance(value, str | int | float | bool | list | dict):
                metadata[key] = value
        loaded = raw_model.get("loaded_instances")
        if isinstance(loaded, list):
            metadata["loaded"] = bool(loaded)
        models.append(
            DiscoveredProviderModel(
                provider_model_id=model_id.strip(),
                display_name=(
                    display_name[:160]
                    if isinstance(display_name, str) and display_name.strip()
                    else model_id.strip()
                ),
                suggested_api_dialect=(
                    "openai_embeddings" if model_type == "embedding" else "openai_chat"
                ),
                owned_by=(
                    str(raw_model.get("publisher"))[:160]
                    if raw_model.get("publisher") is not None
                    else None
                ),
                lifecycle_state="loaded" if isinstance(loaded, list) and loaded else "downloaded",
                metadata=metadata,
            )
        )
    models.sort(key=lambda model: model.provider_model_id.casefold())
    return ModelDiscoveryResult(
        success=True,
        detail=f"Found {len(models)} downloaded models in LM Studio.",
        latency_ms=round((time.monotonic() - started) * 1000),
        status_code=response.status_code,
        models=models[:1000],
        truncated=len(models) > 1000,
        diagnostics={"records_received": len(payload["models"]), "catalogue": "lm_studio"},
    )


async def _discover_vertex_models(
    client: httpx.AsyncClient,
    config: ProviderProbeConfig,
    *,
    started: float,
) -> ModelDiscoveryResult:
    if not config.project or not config.location:
        raise ProbeConfigurationError("Vertex requires project and location")
    access_token = await _vertex_access_token(client, config)
    root = _vertex_api_root(config)
    models: list[DiscoveredProviderModel] = []
    seen: set[str] = set()
    next_page_token: str | None = None
    pages = 0
    skipped = 0
    status_code: int | None = None
    limit = 1000

    while pages < 10 and len(models) < limit:
        params: dict[str, str | int] = {"pageSize": 100, "listAllVersions": "false"}
        if next_page_token:
            params["pageToken"] = next_page_token
        response = await client.get(
            f"{root.rstrip('/')}/v1beta1/publishers/google/models",
            headers={"Authorization": f"Bearer {access_token}"},
            params=params,
            timeout=config.timeout_seconds,
        )
        response.raise_for_status()
        status_code = response.status_code
        try:
            payload = response.json()
        except ValueError:
            return _invalid_catalogue_result(started, response.status_code)
        if not isinstance(payload, Mapping):
            return _invalid_catalogue_result(started, response.status_code)
        raw_models = payload.get("publisherModels", [])
        if not isinstance(raw_models, list):
            return _invalid_catalogue_result(started, response.status_code)
        pages += 1
        for raw_model in raw_models:
            if not isinstance(raw_model, Mapping):
                skipped += 1
                continue
            name = raw_model.get("name")
            if not isinstance(name, str):
                skipped += 1
                continue
            model_id = name.rstrip("/").rsplit("/", 1)[-1].strip()
            if not model_id or len(model_id) > 500:
                skipped += 1
                continue
            if model_id in seen:
                continue
            seen.add(model_id)
            metadata = _vertex_model_metadata(raw_model)
            display_name = raw_model.get("displayName")
            lifecycle = raw_model.get("versionState") or raw_model.get("launchStage")
            models.append(
                DiscoveredProviderModel(
                    provider_model_id=model_id,
                    display_name=(
                        display_name[:160]
                        if isinstance(display_name, str) and display_name.strip()
                        else model_id
                    ),
                    suggested_api_dialect=_suggest_api_dialect("vertex", model_id),
                    owned_by="google",
                    lifecycle_state=(
                        str(lifecycle)[:160] if isinstance(lifecycle, str | int) else None
                    ),
                    metadata=metadata,
                )
            )
            if len(models) >= limit:
                break
        token = payload.get("nextPageToken")
        next_page_token = token if isinstance(token, str) and token else None
        if next_page_token is None:
            break

    truncated = next_page_token is not None
    models.sort(key=lambda model: model.provider_model_id.casefold())
    diagnostics: dict[str, Any] = {"pages_fetched": pages}
    if skipped:
        diagnostics["records_skipped"] = skipped
    return ModelDiscoveryResult(
        success=True,
        detail=f"Fetched {len(models)} models from the Vertex publisher catalogue.",
        latency_ms=round((time.monotonic() - started) * 1000),
        status_code=status_code,
        models=models,
        truncated=truncated,
        diagnostics=diagnostics,
    )


def _vertex_model_metadata(raw_model: Mapping[str, Any]) -> dict[str, Any]:
    metadata: dict[str, Any] = {}
    for source_key, target_key in (
        ("versionId", "version_id"),
        ("launchStage", "launch_stage"),
        ("versionState", "version_state"),
    ):
        value = raw_model.get(source_key)
        if isinstance(value, str | int | float | bool):
            metadata[target_key] = value
    supported_actions = raw_model.get("supportedActions")
    if isinstance(supported_actions, Mapping):
        metadata["supported_actions"] = sorted(
            str(key)[:160]
            for key, value in supported_actions.items()
            if value is not None and value is not False
        )[:50]
    return metadata


def _suggest_api_dialect(provider_type: str, model_id: str) -> str | None:
    normalized = model_id.casefold()
    is_embedding = "embedding" in normalized or normalized.startswith("embed-")
    if provider_type == "vertex":
        if is_embedding:
            return (
                "vertex_embed_content"
                if normalized.startswith("gemini-embedding-2")
                else "vertex_predict"
            )
        if normalized.startswith("gemini-"):
            return "vertex_generate_content"
        return None
    if provider_type == "anthropic":
        return "anthropic_messages"
    if provider_type == "opencode_go":
        return _OPENCODE_GO_DIALECTS.get(normalized)
    if is_embedding:
        return "openai_embeddings"
    if provider_type in {"openai_compatible", "lm_studio", "llama_cpp", "openrouter"}:
        return "openai_chat"
    return "openai_responses"


def _invalid_catalogue_result(started: float, status_code: int) -> ModelDiscoveryResult:
    return ModelDiscoveryResult(
        success=False,
        detail="The provider returned a successful response in an unrecognised catalogue format.",
        latency_ms=round((time.monotonic() - started) * 1000),
        status_code=status_code,
        diagnostics={"error_type": "invalid_catalogue_response"},
    )


async def probe_model_endpoint(
    client: httpx.AsyncClient,
    config: ProviderProbeConfig,
    *,
    provider_model_id: str,
    api_dialect: str,
    default_parameters: dict[str, object] | None = None,
) -> ProbeResult:
    with private_network_access(config.transport_settings):
        started = time.monotonic()
        defaults = default_parameters or {}
        try:
            observed_capabilities: dict[str, Any] = {"input.text": True}
            if api_dialect == "vertex_generate_content":
                response = await _probe_vertex(client, config, provider_model_id)
            elif api_dialect == "vertex_predict":
                response = await _probe_vertex_embedding(client, config, provider_model_id)
                observed_capabilities["embedding.text"] = True
            elif api_dialect == "vertex_embed_content":
                response = await _probe_vertex_embed_content(
                    client, config, provider_model_id, defaults
                )
                observed_capabilities["embedding.text"] = True
            elif api_dialect == "openai_embeddings":
                response = await client.post(
                    f"{_base_url(config).rstrip('/')}/embeddings",
                    headers=bearer_headers(config, missing_credential=_missing_credential),
                    timeout=config.timeout_seconds,
                    json={
                        **_routing_parameters(config),
                        "model": provider_model_id,
                        "input": "Pandary embedding probe",
                    },
                )
                observed_capabilities["embedding.text"] = True
            elif api_dialect == "openai_responses":
                response = await client.post(
                    f"{_base_url(config).rstrip('/')}/responses",
                    headers=bearer_headers(config, missing_credential=_missing_credential),
                    timeout=config.timeout_seconds,
                    json={
                        **_routing_parameters(config),
                        "model": provider_model_id,
                        "input": "Reply with the single word OK.",
                        "max_output_tokens": 8,
                    },
                )
            elif api_dialect == "openai_chat":
                response = await client.post(
                    f"{_base_url(config).rstrip('/')}/chat/completions",
                    headers=bearer_headers(config, missing_credential=_missing_credential),
                    timeout=config.timeout_seconds,
                    json={
                        **_routing_parameters(config),
                        "model": provider_model_id,
                        "messages": [{"role": "user", "content": "Reply only with OK."}],
                        "max_tokens": 8,
                        "temperature": 0,
                    },
                )
            elif api_dialect == "anthropic_messages":
                response = await client.post(
                    f"{_base_url(config).rstrip('/')}/messages",
                    headers=anthropic_headers(config, missing_credential=_missing_credential),
                    timeout=config.timeout_seconds,
                    json={
                        "model": provider_model_id,
                        "messages": [{"role": "user", "content": "Reply only with OK."}],
                        "max_tokens": 8,
                        "temperature": 0,
                    },
                )
            else:
                raise ProbeConfigurationError(f"Unsupported probe dialect: {api_dialect}")
            response.raise_for_status()
        except httpx.HTTPStatusError as error:
            return _http_failure(error, started)
        except httpx.HTTPError as error:
            return ProbeResult(
                success=False,
                detail=_connection_problem("Model probe failed", error),
                latency_ms=round((time.monotonic() - started) * 1000),
                diagnostics={"error_type": type(error).__name__},
            )
        return ProbeResult(
            success=True,
            detail="The endpoint completed a bounded probe.",
            latency_ms=round((time.monotonic() - started) * 1000),
            status_code=response.status_code,
            observed_capabilities=observed_capabilities,
        )


async def _probe_vertex(
    client: httpx.AsyncClient,
    config: ProviderProbeConfig,
    provider_model_id: str,
) -> httpx.Response:
    if not config.project or not config.location:
        raise ProbeConfigurationError("Vertex requires project and location")
    access_token = await _vertex_access_token(client, config)
    root = _vertex_api_root(config)
    model_path = (
        f"projects/{config.project}/locations/{config.location}/publishers/google/models/"
        f"{provider_model_id}:generateContent"
    )
    return await client.post(
        f"{root.rstrip('/')}/v1/{model_path}",
        headers={"Authorization": f"Bearer {access_token}"},
        timeout=config.timeout_seconds,
        json={
            "contents": [{"role": "user", "parts": [{"text": "Reply only with OK."}]}],
            "generationConfig": {"maxOutputTokens": 8, "temperature": 0},
        },
    )


async def _probe_vertex_embedding(
    client: httpx.AsyncClient,
    config: ProviderProbeConfig,
    provider_model_id: str,
) -> httpx.Response:
    if not config.project or not config.location:
        raise ProbeConfigurationError("Vertex requires project and location")
    access_token = await _vertex_access_token(client, config)
    root = _vertex_api_root(config)
    model_path = (
        f"projects/{config.project}/locations/{config.location}/publishers/google/models/"
        f"{provider_model_id}:predict"
    )
    return await client.post(
        f"{root.rstrip('/')}/v1/{model_path}",
        headers={"Authorization": f"Bearer {access_token}"},
        timeout=config.timeout_seconds,
        json={"instances": [{"content": "Pandary embedding probe"}]},
    )


async def _probe_vertex_embed_content(
    client: httpx.AsyncClient,
    config: ProviderProbeConfig,
    provider_model_id: str,
    default_parameters: dict[str, object],
) -> httpx.Response:
    if not config.project:
        raise ProbeConfigurationError("Vertex requires a project")
    location_value = default_parameters.get("vertex_location") or config.location
    if not isinstance(location_value, str) or not location_value:
        raise ProbeConfigurationError("Gemini Embedding 2 requires a Vertex location")
    access_token = await _vertex_access_token(client, config)
    root = _vertex_embed_content_root(config, location_value)
    model_path = (
        f"projects/{config.project}/locations/{location_value}/publishers/google/models/"
        f"{provider_model_id}:embedContent"
    )
    embed_config = _vertex_embed_config(default_parameters)
    return await client.post(
        f"{root.rstrip('/')}/v1/{model_path}",
        headers={"Authorization": f"Bearer {access_token}"},
        timeout=config.timeout_seconds,
        json={
            "content": {"parts": [{"text": "Pandary embedding probe"}]},
            **({"embedContentConfig": embed_config} if embed_config else {}),
        },
    )


def _supplied_vertex_token(config: ProviderProbeConfig) -> str | None:
    existing = config.credentials.get("access_token") or config.credentials.get("bearer_token")
    if isinstance(existing, str) and existing:
        return existing
    return None


async def _vertex_access_token(
    client: httpx.AsyncClient,
    config: ProviderProbeConfig,
) -> str:
    existing = _supplied_vertex_token(config)
    if existing is not None:
        return existing
    service_account = config.credentials.get("service_account")
    if not isinstance(service_account, dict):
        raise ProbeConfigurationError(
            "Vertex needs an access_token or a service_account credential object"
        )
    client_email = service_account.get("client_email")
    private_key_text = service_account.get("private_key")
    token_uri = service_account.get("token_uri", "https://oauth2.googleapis.com/token")
    if (
        not isinstance(client_email, str)
        or not isinstance(private_key_text, str)
        or token_uri != "https://oauth2.googleapis.com/token"
    ):
        raise ProbeConfigurationError("The Vertex service account credential is incomplete")
    assertion = _service_account_assertion(client_email, private_key_text, token_uri)
    response = await client.post(
        token_uri,
        timeout=config.timeout_seconds,
        data={
            "grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer",
            "assertion": assertion,
        },
    )
    response.raise_for_status()
    payload = response.json()
    token = payload.get("access_token") if isinstance(payload, dict) else None
    if not isinstance(token, str) or not token:
        raise ProbeConfigurationError("Google OAuth did not return an access token")
    return token


def _vertex_api_root(config: ProviderProbeConfig) -> str:
    if config.base_url:
        return config.base_url.rstrip("/")
    if config.location == "global":
        return "https://aiplatform.googleapis.com"
    return f"https://{config.location}-aiplatform.googleapis.com"


def _vertex_embed_content_root(config: ProviderProbeConfig, location: str) -> str:
    if config.base_url:
        return config.base_url.rstrip("/")
    if location == "global":
        return "https://aiplatform.googleapis.com"
    return f"https://aiplatform.{location}.rep.googleapis.com"


def _service_account_assertion(client_email: str, private_key_text: str, token_uri: str) -> str:
    now = int(time.time())
    header = {"alg": "RS256", "typ": "JWT"}
    payload = {
        "iss": client_email,
        "scope": "https://www.googleapis.com/auth/cloud-platform",
        "aud": token_uri,
        "iat": now,
        "exp": now + 3600,
    }
    signing_input = b".".join((_base64url_json(header), _base64url_json(payload)))
    try:
        key = serialization.load_pem_private_key(private_key_text.encode(), password=None)
    except (TypeError, ValueError) as error:
        raise ProbeConfigurationError("The service account private key is invalid") from error
    if not isinstance(key, rsa.RSAPrivateKey):
        raise ProbeConfigurationError("The service account private key must use RSA")
    signature = key.sign(signing_input, padding.PKCS1v15(), hashes.SHA256())
    return f"{signing_input.decode()}.{_base64url(signature)}"


def _base64url_json(value: Mapping[str, object]) -> bytes:
    return _base64url(json.dumps(value, separators=(",", ":")).encode()).encode()


def _base64url(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).rstrip(b"=").decode()


def _connection_problem(what: str, error: httpx.HTTPError) -> str:
    if isinstance(error, BlockedOutgoingAddress):
        return f"{what}. {error.detail}"
    return f"{what}: {type(error).__name__}"


def _http_failure(error: httpx.HTTPStatusError, started: float) -> ProbeResult:
    diagnostics = _provider_failure_diagnostics(error.response)
    provider_status = diagnostics.get("provider_status")
    provider_message = diagnostics.get("provider_message")
    qualifier = f" ({provider_status})" if isinstance(provider_status, str) else ""
    explanation = f": {provider_message}" if isinstance(provider_message, str) else "."
    return ProbeResult(
        success=False,
        detail=f"The provider returned HTTP {error.response.status_code}{qualifier}{explanation}",
        latency_ms=round((time.monotonic() - started) * 1000),
        status_code=error.response.status_code,
        diagnostics=diagnostics,
    )


def _provider_failure_diagnostics(response: httpx.Response) -> dict[str, Any]:
    """Extract bounded, non-secret provider diagnostics without retaining raw bodies."""

    diagnostics: dict[str, Any] = {}
    try:
        payload = response.json()
    except ValueError:
        payload = None
    if isinstance(payload, Mapping):
        error_value = payload.get("error")
        error_payload = error_value if isinstance(error_value, Mapping) else payload
        message = error_payload.get("message")
        status_value = (
            error_payload.get("status") or error_payload.get("type") or error_payload.get("code")
        )
        if isinstance(message, str) and message.strip():
            diagnostics["provider_message"] = " ".join(message.split())[:1000]
        if isinstance(status_value, str | int):
            diagnostics["provider_status"] = str(status_value)[:160]
    request_id = response.headers.get("x-request-id") or response.headers.get("x-goog-request-id")
    if request_id:
        diagnostics["request_id"] = request_id[:200]
    return diagnostics
