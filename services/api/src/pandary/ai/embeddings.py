import base64
import math
import unicodedata
from dataclasses import dataclass
from typing import Any, Literal, cast

import httpx

from pandary.ai.credential_headers import bearer_headers
from pandary.ai.provider_probe import (
    ProviderProbeConfig,
    _base_url,
    _routing_parameters,
    _vertex_access_token,
    _vertex_api_root,
    _vertex_embed_config,
    _vertex_embed_content_root,
)
from pandary.net.guarded import private_network_access


class EmbeddingOutputError(ValueError):
    pass


def _missing_bearer_credential() -> EmbeddingOutputError:
    return EmbeddingOutputError("The embedding connection has no usable bearer credential")


@dataclass(frozen=True, slots=True)
class EmbeddingInput:
    text: str | None = None
    media_type: str | None = None
    media: bytes | None = None
    purpose: Literal["document", "query", "probe"] = "document"
    title: str | None = None

    def __post_init__(self) -> None:
        if (self.text is None) == (self.media is None):
            raise ValueError("An embedding input needs exactly one text or media value")
        if self.media is not None and not self.media_type:
            raise ValueError("Media embeddings require a MIME type")


@dataclass(frozen=True, slots=True)
class EmbeddingResult:
    vector: list[float]
    usage: dict[str, Any]
    provider_response: dict[str, Any]


def _safe_defaults(defaults: dict[str, object]) -> dict[str, object]:
    protected = {
        "model",
        "input",
        "instances",
        "embedding_input_style",
        "embedding_instruction",
        "media_marker",
        "publisher",
        "task_type",
        "query_task_type",
        "document_task_type",
        "query_template",
        "document_template",
        "embedding_profile",
        "native_dimensions",
        "license",
        "vertex_location",
        "output_dimensionality",
        "auto_truncate",
        "document_ocr",
        "audio_track_extraction",
        "provider",
    }
    return {key: value for key, value in defaults.items() if key not in protected}


async def invoke_embedding(
    client: httpx.AsyncClient,
    config: ProviderProbeConfig,
    *,
    provider_model_id: str,
    api_dialect: str,
    default_parameters: dict[str, object],
    embedding_input: EmbeddingInput,
    idempotency_key: str | None = None,
) -> EmbeddingResult:
    with private_network_access(config.transport_settings):
        if api_dialect == "openai_embeddings":
            return await _invoke_openai_embedding(
                client,
                config,
                provider_model_id=provider_model_id,
                default_parameters=default_parameters,
                embedding_input=embedding_input,
                idempotency_key=idempotency_key,
            )
        if api_dialect == "vertex_predict":
            return await _invoke_vertex_embedding(
                client,
                config,
                provider_model_id=provider_model_id,
                default_parameters=default_parameters,
                embedding_input=embedding_input,
            )
        if api_dialect == "vertex_embed_content":
            return await _invoke_vertex_embed_content(
                client,
                config,
                provider_model_id=provider_model_id,
                default_parameters=default_parameters,
                embedding_input=embedding_input,
            )
        raise EmbeddingOutputError(f"Unsupported embedding API dialect: {api_dialect}")


async def _invoke_openai_embedding(
    client: httpx.AsyncClient,
    config: ProviderProbeConfig,
    *,
    provider_model_id: str,
    default_parameters: dict[str, object],
    embedding_input: EmbeddingInput,
    idempotency_key: str | None,
) -> EmbeddingResult:
    style = default_parameters.get("embedding_input_style", "plain")
    if embedding_input.text is not None:
        formatted_text = _formatted_text(default_parameters, embedding_input)
        if style == "llama_cpp_qwen3_vl":
            value: object = _qwen3_vl_prompt(default_parameters, formatted_text)
        else:
            value = [{"text": formatted_text}] if style == "jina_object" else formatted_text
    else:
        assert embedding_input.media is not None and embedding_input.media_type is not None
        encoded = base64.b64encode(embedding_input.media).decode()
        if style == "llama_cpp_qwen3_vl":
            value = {
                "prompt_string": _qwen3_vl_prompt(
                    default_parameters,
                    _qwen3_vl_media_marker(default_parameters),
                ),
                "multimodal_data": [encoded],
            }
        else:
            data_url = f"data:{embedding_input.media_type};base64,{encoded}"
            if style not in {"jina_object", "data_url"}:
                raise EmbeddingOutputError(
                    "This endpoint needs a declared multimodal embedding input envelope for images"
                )
            value = [{"image": data_url}] if style == "jina_object" else data_url
    headers = bearer_headers(config, missing_credential=_missing_bearer_credential)
    if idempotency_key:
        headers["Idempotency-Key"] = idempotency_key
    base_url = _base_url(config)
    response = await client.post(
        f"{base_url.rstrip('/')}/embeddings",
        headers=headers,
        timeout=config.timeout_seconds,
        json={
            **_routing_parameters(config),
            **_safe_defaults(default_parameters),
            "model": provider_model_id,
            "input": value,
        },
    )
    response.raise_for_status()
    payload = _object_payload(response)
    data = payload.get("data")
    vector: object | None = None
    if isinstance(data, list) and data and isinstance(data[0], dict):
        vector = data[0].get("embedding")
    if vector is None:
        embeddings = payload.get("embeddings")
        if isinstance(embeddings, list) and embeddings:
            vector = embeddings[0]
    usage_value = payload.get("usage")
    usage = dict(usage_value) if isinstance(usage_value, dict) else {}
    return EmbeddingResult(
        vector=_validate_vector(vector),
        usage=usage,
        provider_response=payload,
    )


async def _invoke_vertex_embedding(
    client: httpx.AsyncClient,
    config: ProviderProbeConfig,
    *,
    provider_model_id: str,
    default_parameters: dict[str, object],
    embedding_input: EmbeddingInput,
) -> EmbeddingResult:
    if not config.project or not config.location:
        raise EmbeddingOutputError("Vertex project and location are missing")
    token = await _vertex_access_token(client, config)
    instance: dict[str, object]
    if embedding_input.text is not None:
        instance = {"content": _formatted_text(default_parameters, embedding_input)}
        task_type = default_parameters.get(
            "query_task_type" if embedding_input.purpose == "query" else "document_task_type"
        ) or default_parameters.get("task_type")
        if isinstance(task_type, str) and task_type:
            instance["task_type"] = task_type
    else:
        assert embedding_input.media is not None
        instance = {
            "image": {"bytesBase64Encoded": base64.b64encode(embedding_input.media).decode()}
        }
    root = _vertex_api_root(config)
    publisher = default_parameters.get("publisher", "google")
    path = (
        f"projects/{config.project}/locations/{config.location}/publishers/{publisher}/models/"
        f"{provider_model_id}:predict"
    )
    parameters = _safe_defaults(default_parameters)
    output_dimensionality = default_parameters.get("output_dimensionality")
    if isinstance(output_dimensionality, int) and output_dimensionality > 0:
        parameters["outputDimensionality"] = output_dimensionality
    auto_truncate = default_parameters.get("auto_truncate")
    if isinstance(auto_truncate, bool):
        parameters["autoTruncate"] = auto_truncate
    response = await client.post(
        f"{root.rstrip('/')}/v1/{path}",
        headers={"Authorization": f"Bearer {token}"},
        timeout=config.timeout_seconds,
        json={"instances": [instance], "parameters": parameters},
    )
    response.raise_for_status()
    payload = _object_payload(response)
    predictions = payload.get("predictions")
    prediction = predictions[0] if isinstance(predictions, list) and predictions else None
    vector = _vertex_vector(prediction)
    return EmbeddingResult(
        vector=_validate_vector(vector),
        usage={},
        provider_response=payload,
    )


async def _invoke_vertex_embed_content(
    client: httpx.AsyncClient,
    config: ProviderProbeConfig,
    *,
    provider_model_id: str,
    default_parameters: dict[str, object],
    embedding_input: EmbeddingInput,
) -> EmbeddingResult:
    if not config.project:
        raise EmbeddingOutputError("Vertex project is missing")
    location_value = default_parameters.get("vertex_location") or config.location
    if not isinstance(location_value, str) or not location_value:
        raise EmbeddingOutputError("Gemini Embedding 2 needs a Vertex location")
    token = await _vertex_access_token(client, config)
    if embedding_input.text is not None:
        parts: list[dict[str, object]] = [
            {"text": _formatted_text(default_parameters, embedding_input)}
        ]
    else:
        assert embedding_input.media is not None and embedding_input.media_type is not None
        parts = [
            {
                "inlineData": {
                    "mimeType": embedding_input.media_type,
                    "data": base64.b64encode(embedding_input.media).decode(),
                }
            }
        ]
    embed_config = _vertex_embed_config(default_parameters)
    root = _vertex_embed_content_root(config, location_value)
    path = (
        f"projects/{config.project}/locations/{location_value}/publishers/google/models/"
        f"{provider_model_id}:embedContent"
    )
    response = await client.post(
        f"{root.rstrip('/')}/v1/{path}",
        headers={"Authorization": f"Bearer {token}"},
        timeout=config.timeout_seconds,
        json={
            "content": {"parts": parts},
            **({"embedContentConfig": embed_config} if embed_config else {}),
        },
    )
    response.raise_for_status()
    payload = _object_payload(response)
    embedding = payload.get("embedding")
    vector = embedding.get("values") if isinstance(embedding, dict) else None
    usage_value = payload.get("usageMetadata")
    usage = dict(usage_value) if isinstance(usage_value, dict) else {}
    return EmbeddingResult(
        vector=_validate_vector(vector),
        usage=usage,
        provider_response=payload,
    )


def _formatted_text(default_parameters: dict[str, object], embedding_input: EmbeddingInput) -> str:
    assert embedding_input.text is not None
    template_key = "query_template" if embedding_input.purpose == "query" else "document_template"
    template = default_parameters.get(template_key)
    if not isinstance(template, str) or "{text}" not in template:
        return embedding_input.text
    title = embedding_input.title.strip() if embedding_input.title else "none"
    return template.replace("{title}", title).replace("{text}", embedding_input.text)


def _qwen3_vl_prompt(default_parameters: dict[str, object], content: str) -> str:
    instruction_value = default_parameters.get("embedding_instruction")
    instruction = (
        instruction_value.strip()
        if isinstance(instruction_value, str) and instruction_value.strip()
        else "Represent the user's input."
    )
    if not unicodedata.category(instruction[-1]).startswith("P"):
        instruction += "."
    return (
        f"<|im_start|>system\n{instruction}<|im_end|>\n"
        f"<|im_start|>user\n{content}<|im_end|>\n"
        "<|im_start|>assistant\n"
    )


def _qwen3_vl_media_marker(default_parameters: dict[str, object]) -> str:
    marker_value = default_parameters.get("media_marker", "<__media__>")
    if (
        not isinstance(marker_value, str)
        or not marker_value
        or len(marker_value) > 128
        or any(character.isspace() for character in marker_value)
    ):
        raise EmbeddingOutputError("The llama.cpp media marker is invalid")
    return marker_value


def _vertex_vector(prediction: object) -> object | None:
    if not isinstance(prediction, dict):
        return None
    embeddings = prediction.get("embeddings")
    if isinstance(embeddings, dict):
        values = embeddings.get("values")
        if values is not None:
            return cast(object, values)
    for key in ("textEmbedding", "imageEmbedding", "embedding"):
        value = prediction.get(key)
        if value is not None:
            return cast(object, value)
    return None


def _object_payload(response: httpx.Response) -> dict[str, Any]:
    payload = response.json()
    if not isinstance(payload, dict):
        raise EmbeddingOutputError("Embedding provider response was not an object")
    return payload


def _validate_vector(value: object) -> list[float]:
    if not isinstance(value, list) or not value:
        raise EmbeddingOutputError("Embedding provider returned no vector")
    vector: list[float] = []
    for item in value:
        if not isinstance(item, int | float) or isinstance(item, bool):
            raise EmbeddingOutputError("Embedding vector contains a non-numeric value")
        number = float(item)
        if not math.isfinite(number):
            raise EmbeddingOutputError("Embedding vector contains a non-finite value")
        vector.append(number)
    return vector


def normalize_vector(vector: list[float]) -> list[float]:
    norm = math.sqrt(sum(value * value for value in vector))
    if norm == 0:
        raise EmbeddingOutputError("Embedding vector has zero magnitude")
    return [value / norm for value in vector]
