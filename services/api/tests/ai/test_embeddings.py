import json
import math

import httpx
import pytest

from pandary.ai.embeddings import (
    EmbeddingInput,
    EmbeddingOutputError,
    invoke_embedding,
    normalize_vector,
)
from pandary.ai.provider_probe import ProviderProbeConfig


def _config() -> ProviderProbeConfig:
    return ProviderProbeConfig(
        provider_type="openai_compatible",
        base_url="https://embeddings.example.test/v1",
        project=None,
        location=None,
        auth_strategy="api_key",
        credentials={"api_key": "secret"},
    )


@pytest.mark.asyncio
async def test_openai_embedding_uses_declared_model_and_protects_input() -> None:
    captured: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured.update(json.loads(request.content))
        return httpx.Response(
            200,
            json={"data": [{"embedding": [3, 4]}], "usage": {"total_tokens": 5}},
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        result = await invoke_embedding(
            client,
            _config(),
            provider_model_id="catalogue-embedding",
            api_dialect="openai_embeddings",
            default_parameters={"model": "override", "dimensions": 2},
            embedding_input=EmbeddingInput(text="red metal wrench"),
        )

    assert result.vector == [3.0, 4.0]
    assert result.usage == {"total_tokens": 5}
    assert captured == {
        "dimensions": 2,
        "model": "catalogue-embedding",
        "input": "red metal wrench",
    }


@pytest.mark.asyncio
async def test_jina_style_image_embedding_uses_a_data_url() -> None:
    captured: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured.update(json.loads(request.content))
        return httpx.Response(200, json={"data": [{"embedding": [0.2, 0.8]}]})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        await invoke_embedding(
            client,
            _config(),
            provider_model_id="jina-clip",
            api_dialect="openai_embeddings",
            default_parameters={"embedding_input_style": "jina_object"},
            embedding_input=EmbeddingInput(media_type="image/png", media=b"png"),
        )

    assert captured["input"] == [{"image": "data:image/png;base64,cG5n"}]


@pytest.mark.asyncio
async def test_qwen_profile_formats_queries_but_keeps_documents_plain() -> None:
    captured_inputs: list[object] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured_inputs.append(json.loads(request.content)["input"])
        return httpx.Response(200, json={"data": [{"embedding": [0.6, 0.8]}]})

    defaults = {
        "embedding_profile": "qwen3_embedding_8b",
        "native_dimensions": 4096,
        "license": "Apache-2.0",
        "query_template": "Instruct: Find matching inventory records\nQuery:{text}",
        "document_template": "{text}",
    }
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        await invoke_embedding(
            client,
            _config(),
            provider_model_id="text-embedding-qwen3-embedding-8b",
            api_dialect="openai_embeddings",
            default_parameters=defaults,
            embedding_input=EmbeddingInput(text="adjustable wrench", purpose="query"),
        )
        await invoke_embedding(
            client,
            _config(),
            provider_model_id="text-embedding-qwen3-embedding-8b",
            api_dialect="openai_embeddings",
            default_parameters=defaults,
            embedding_input=EmbeddingInput(
                text="Red adjustable wrench in garage drawer",
                purpose="document",
                title="Wrench",
            ),
        )

    assert captured_inputs == [
        "Instruct: Find matching inventory records\nQuery:adjustable wrench",
        "Red adjustable wrench in garage drawer",
    ]


@pytest.mark.asyncio
async def test_qwen3_vl_llama_cpp_style_uses_chat_template_and_raw_media() -> None:
    captured: list[dict[str, object]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(json.loads(request.content))
        return httpx.Response(200, json={"data": [{"embedding": [0.6, 0.8]}]})

    defaults = {
        "embedding_profile": "qwen3_vl_embedding_2b",
        "embedding_input_style": "llama_cpp_qwen3_vl",
        "embedding_instruction": "Represent the user's input.",
        "media_marker": "<__media__>",
        "native_dimensions": 2048,
        "license": "Apache-2.0",
    }
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        await invoke_embedding(
            client,
            _config(),
            provider_model_id="qwen3-vl-embedding-2b-q8",
            api_dialect="openai_embeddings",
            default_parameters=defaults,
            embedding_input=EmbeddingInput(text="A camera on a wooden table", purpose="query"),
        )
        await invoke_embedding(
            client,
            _config(),
            provider_model_id="qwen3-vl-embedding-2b-q8",
            api_dialect="openai_embeddings",
            default_parameters=defaults,
            embedding_input=EmbeddingInput(media_type="image/png", media=b"png"),
        )

    prefix = "<|im_start|>system\nRepresent the user's input.<|im_end|>\n<|im_start|>user\n"
    suffix = "<|im_end|>\n<|im_start|>assistant\n"
    assert captured == [
        {
            "model": "qwen3-vl-embedding-2b-q8",
            "input": f"{prefix}A camera on a wooden table{suffix}",
        },
        {
            "model": "qwen3-vl-embedding-2b-q8",
            "input": {
                "prompt_string": f"{prefix}<__media__>{suffix}",
                "multimodal_data": ["cG5n"],
            },
        },
    ]


@pytest.mark.asyncio
async def test_gemini_embedding_2_uses_multimodal_embed_content_envelope() -> None:
    captured: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        return httpx.Response(
            200,
            json={
                "embedding": {"values": [0.1, 0.2, 0.3]},
                "usageMetadata": {"promptTokenCount": 4},
            },
        )

    config = ProviderProbeConfig(
        provider_type="vertex",
        base_url=None,
        project="pandary-project",
        location="global",
        auth_strategy="bearer_token",
        credentials={"access_token": "short-lived-token"},
    )
    defaults = {
        "embedding_profile": "gemini_embedding_2",
        "vertex_location": "us",
        "native_dimensions": 3072,
        "output_dimensionality": 3,
        "auto_truncate": True,
        "query_template": "task: search result | query: {text}",
        "document_template": "title: {title} | text: {text}",
    }
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        text_result = await invoke_embedding(
            client,
            config,
            provider_model_id="gemini-embedding-2",
            api_dialect="vertex_embed_content",
            default_parameters=defaults,
            embedding_input=EmbeddingInput(text="old atlas", purpose="query"),
        )
        await invoke_embedding(
            client,
            config,
            provider_model_id="gemini-embedding-2",
            api_dialect="vertex_embed_content",
            default_parameters=defaults,
            embedding_input=EmbeddingInput(media_type="image/jpeg", media=b"photo"),
        )

    assert text_result.vector == [0.1, 0.2, 0.3]
    assert text_result.usage == {"promptTokenCount": 4}
    assert all(request.url.host == "aiplatform.us.rep.googleapis.com" for request in captured)
    assert all(
        request.url.path.endswith("/gemini-embedding-2:embedContent") for request in captured
    )
    assert json.loads(captured[0].content) == {
        "content": {"parts": [{"text": "task: search result | query: old atlas"}]},
        "embedContentConfig": {"outputDimensionality": 3, "autoTruncate": True},
    }
    assert json.loads(captured[1].content) == {
        "content": {
            "parts": [
                {
                    "inlineData": {
                        "mimeType": "image/jpeg",
                        "data": "cGhvdG8=",
                    }
                }
            ]
        },
        "embedContentConfig": {"outputDimensionality": 3, "autoTruncate": True},
    }


@pytest.mark.asyncio
async def test_openrouter_embedding_applies_provider_routing() -> None:
    captured: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured.update(json.loads(request.content))
        return httpx.Response(200, json={"data": [{"embedding": [1, 2]}]})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        await invoke_embedding(
            client,
            ProviderProbeConfig(
                provider_type="openrouter",
                base_url=None,
                project=None,
                location=None,
                auth_strategy="api_key",
                credentials={"api_key": "router-secret"},
                transport_settings={
                    "provider_routing": {
                        "only": ["google"],
                        "zdr": True,
                        "unsupported": True,
                    }
                },
            ),
            provider_model_id="provider/embedding-model",
            api_dialect="openai_embeddings",
            default_parameters={"provider": {"only": ["untrusted-override"]}},
            embedding_input=EmbeddingInput(text="book"),
        )

    assert captured["provider"] == {"only": ["google"], "zdr": True}


def test_embedding_vectors_are_validated_and_normalized() -> None:
    assert normalize_vector([3.0, 4.0]) == [0.6, 0.8]
    assert math.isclose(sum(value**2 for value in normalize_vector([2.0, 3.0])), 1.0)
    with pytest.raises(EmbeddingOutputError, match="zero magnitude"):
        normalize_vector([0.0, 0.0])
    with pytest.raises(ValueError, match="exactly one"):
        EmbeddingInput(text="text", media_type="image/png", media=b"image")
