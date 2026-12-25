import json

import httpx
import pytest

from pandary.ai.invoke import (
    STRUCTURED_OUTPUT_PARAMETER,
    InvocationMedia,
    InvocationRequest,
    ModelOutputError,
    UnsupportedMediaError,
    endpoint_generation_request_parameters,
    generation_request_parameters,
    invoke_model,
)
from pandary.ai.provider_probe import ProviderProbeConfig


def _config() -> ProviderProbeConfig:
    return ProviderProbeConfig(
        provider_type="openai_compatible",
        base_url="https://models.example.test/v1",
        project=None,
        location=None,
        auth_strategy="api_key",
        credentials={"api_key": "secret"},
    )


def test_generation_request_parameters_isolate_transport_metadata() -> None:
    parameters, mode = generation_request_parameters(
        "openai_compatible",
        {"temperature": 0, STRUCTURED_OUTPUT_PARAMETER: "prompt_only"},
    )

    assert parameters == {"temperature": 0}
    assert mode == "prompt_only"
    assert generation_request_parameters("lm_studio", {})[1] == "json_schema"
    assert generation_request_parameters("anthropic", {})[1] == "prompt_only"
    with pytest.raises(ValueError, match=STRUCTURED_OUTPUT_PARAMETER):
        generation_request_parameters("openai_compatible", {STRUCTURED_OUTPUT_PARAMETER: "xml"})


def test_saved_endpoint_rejects_unsupported_structured_output_modes() -> None:
    assert (
        endpoint_generation_request_parameters("anthropic", "anthropic_messages", {})[1]
        == "prompt_only"
    )
    with pytest.raises(ValueError, match="anthropic_messages does not support"):
        endpoint_generation_request_parameters(
            "anthropic",
            "anthropic_messages",
            {STRUCTURED_OUTPUT_PARAMETER: "json_object"},
        )
    with pytest.raises(ValueError, match=r"Vertex|vertex_generate_content"):
        endpoint_generation_request_parameters(
            "vertex",
            "vertex_generate_content",
            {STRUCTURED_OUTPUT_PARAMETER: "json_schema"},
        )
    with pytest.raises(ValueError, match="only valid for generation"):
        endpoint_generation_request_parameters(
            "vertex",
            "vertex_embed_content",
            {STRUCTURED_OUTPUT_PARAMETER: "json_object"},
        )


@pytest.mark.asyncio
async def test_openai_chat_invocation_parses_json_and_protects_envelope() -> None:
    captured: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured.update(json.loads(request.content))
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": '```json\n{"title":"Wrench"}\n```'}}],
                "usage": {"total_tokens": 12},
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        result = await invoke_model(
            client,
            _config(),
            provider_model_id="inventory-model",
            api_dialect="openai_chat",
            request=InvocationRequest(
                instruction="Identify the object",
                evidence_text="Unknown wrench",
                reasoning_parameters={"model": "attempted-override", "reasoning_effort": "low"},
            ),
        )

    assert result.content == {"title": "Wrench"}
    assert result.usage == {"total_tokens": 12}
    assert captured["model"] == "inventory-model"
    assert captured["reasoning_effort"] == "low"
    assert isinstance(captured["messages"], list)


@pytest.mark.asyncio
async def test_openai_chat_sends_catalogue_json_schema_when_configured() -> None:
    captured: dict[str, object] = {}
    schema = {"type": "object", "properties": {"title": {"type": "string"}}}

    def handler(request: httpx.Request) -> httpx.Response:
        captured.update(json.loads(request.content))
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": '{"title":"Wrench"}'}}]},
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        await invoke_model(
            client,
            _config(),
            provider_model_id="inventory-model",
            api_dialect="openai_chat",
            request=InvocationRequest(
                instruction="Identify",
                evidence_text="wrench",
                structured_output_mode="json_schema",
                response_schema_name="pandary_catalogue_proposal",
                response_schema=schema,
            ),
        )

    assert captured["response_format"] == {
        "type": "json_schema",
        "json_schema": {
            "name": "pandary_catalogue_proposal",
            "strict": False,
            "schema": schema,
        },
    }


@pytest.mark.asyncio
async def test_openai_chat_omits_response_format_in_prompt_only_mode() -> None:
    captured: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured.update(json.loads(request.content))
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": '{"title":"Wrench"}'}}]},
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        await invoke_model(
            client,
            _config(),
            provider_model_id="inventory-model",
            api_dialect="openai_chat",
            request=InvocationRequest(
                instruction="Identify",
                evidence_text="wrench",
                structured_output_mode="prompt_only",
                reasoning_parameters={"response_format": {"type": "xml"}},
            ),
        )

    assert "response_format" not in captured


@pytest.mark.asyncio
async def test_openai_responses_uses_native_json_schema_envelope() -> None:
    captured: dict[str, object] = {}
    schema = {"type": "object", "properties": {"title": {"type": "string"}}}

    def handler(request: httpx.Request) -> httpx.Response:
        captured.update(json.loads(request.content))
        return httpx.Response(
            200,
            json={
                "output": [
                    {
                        "type": "message",
                        "content": [{"type": "output_text", "text": '{"title":"Wrench"}'}],
                    }
                ]
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        result = await invoke_model(
            client,
            _config(),
            provider_model_id="inventory-model",
            api_dialect="openai_responses",
            request=InvocationRequest(
                instruction="Identify",
                evidence_text="wrench",
                structured_output_mode="json_schema",
                response_schema_name="pandary_catalogue_proposal",
                response_schema=schema,
            ),
        )

    assert result.content == {"title": "Wrench"}
    assert captured["text"] == {
        "format": {
            "type": "json_schema",
            "name": "pandary_catalogue_proposal",
            "strict": False,
            "schema": schema,
        }
    }


@pytest.mark.asyncio
async def test_openai_chat_sends_image_and_audio_evidence() -> None:
    captured: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured.update(json.loads(request.content))
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": '{"title":"Six glasses"}'}}]},
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        await invoke_model(
            client,
            _config(),
            provider_model_id="inventory-model",
            api_dialect="openai_chat",
            request=InvocationRequest(
                instruction="Fuse the evidence",
                evidence_text="",
                media=[
                    InvocationMedia(mime_type="image/jpeg", content=b"photo"),
                    InvocationMedia(mime_type="audio/mp4", content=b"spoken note"),
                ],
            ),
        )

    messages = captured["messages"]
    assert isinstance(messages, list)
    content = messages[0]["content"]
    assert content[1] == {
        "type": "image_url",
        "image_url": {"url": "data:image/jpeg;base64,cGhvdG8="},
    }
    assert content[2] == {
        "type": "input_audio",
        "input_audio": {"data": "c3Bva2VuIG5vdGU=", "format": "mp4"},
    }


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("api_dialect", "mime_type"),
    [
        ("openai_chat", "application/pdf"),
        ("openai_responses", "application/pdf"),
        ("anthropic_messages", "audio/wav"),
    ],
)
async def test_unsupported_media_raises_a_distinct_error_before_sending(
    api_dialect: str,
    mime_type: str,
) -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(500)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(UnsupportedMediaError) as captured:
            await invoke_model(
                client,
                _config(),
                provider_model_id="inventory-model",
                api_dialect=api_dialect,
                request=InvocationRequest(
                    instruction="Read the document",
                    evidence_text="",
                    media=[InvocationMedia(mime_type=mime_type, content=b"evidence")],
                ),
            )

    assert not isinstance(captured.value, ModelOutputError)
    assert requests == []
    assert captured.value.code == "unsupported_media_type"
    assert mime_type in str(captured.value)


@pytest.mark.asyncio
async def test_vertex_sends_native_inline_audio_evidence() -> None:
    captured: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured.update(json.loads(request.content))
        return httpx.Response(
            200,
            json={
                "candidates": [{"content": {"parts": [{"text": '{"title":"Wrench"}'}]}}],
                "usageMetadata": {},
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        await invoke_model(
            client,
            ProviderProbeConfig(
                provider_type="vertex",
                base_url="https://vertex.example.test",
                project="project",
                location="global",
                auth_strategy="bearer_token",
                credentials={"access_token": "token"},
            ),
            provider_model_id="gemini-model",
            api_dialect="vertex_generate_content",
            request=InvocationRequest(
                instruction="Transcribe and classify",
                evidence_text="",
                media=[InvocationMedia(mime_type="audio/mp4", content=b"spoken note")],
            ),
        )

    contents = captured["contents"]
    assert isinstance(contents, list)
    assert contents[0]["parts"][1] == {
        "inlineData": {"mimeType": "audio/mp4", "data": "c3Bva2VuIG5vdGU="}
    }
    assert captured["generationConfig"] == {"responseMimeType": "application/json"}


@pytest.mark.asyncio
async def test_vertex_json_schema_mode_owns_native_response_controls() -> None:
    captured: dict[str, object] = {}
    schema = {"type": "object", "properties": {"title": {"type": "string"}}}

    def handler(request: httpx.Request) -> httpx.Response:
        captured.update(json.loads(request.content))
        return httpx.Response(
            200,
            json={"candidates": [{"content": {"parts": [{"text": '{"title":"Wrench"}'}]}}]},
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        await invoke_model(
            client,
            ProviderProbeConfig(
                provider_type="vertex",
                base_url="https://vertex.example.test",
                project="project",
                location="global",
                auth_strategy="bearer_token",
                credentials={"access_token": "token"},
            ),
            provider_model_id="gemini-model",
            api_dialect="vertex_generate_content",
            request=InvocationRequest(
                instruction="Identify",
                evidence_text="wrench",
                reasoning_parameters={
                    "responseMimeType": "text/xml",
                    "responseSchema": {"type": "string"},
                    "responseJsonSchema": {"type": "integer"},
                },
                structured_output_mode="json_schema",
                response_schema=schema,
            ),
        )

    assert captured["generationConfig"] == {
        "responseMimeType": "application/json",
        "responseJsonSchema": schema,
    }


@pytest.mark.asyncio
async def test_malformed_model_output_retains_redacted_review_payload() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        del request
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": "not json"}}],
                "usage": {"prompt_tokens": 9, "completion_tokens": 2},
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(ModelOutputError) as captured:
            await invoke_model(
                client,
                _config(),
                provider_model_id="inventory-model",
                api_dialect="openai_chat",
                request=InvocationRequest(instruction="Identify", evidence_text="Evidence"),
            )

    assert captured.value.raw_text == "not json"
    assert captured.value.provider_response is not None
    assert captured.value.usage == {"prompt_tokens": 9, "completion_tokens": 2}


@pytest.mark.asyncio
async def test_anthropic_messages_uses_native_envelope_and_headers() -> None:
    captured: dict[str, object] = {}
    request_headers: httpx.Headers | None = None
    request_url: httpx.URL | None = None

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal request_headers, request_url
        request_headers = request.headers
        request_url = request.url
        captured.update(json.loads(request.content))
        return httpx.Response(
            200,
            json={
                "content": [{"type": "text", "text": '{"title":"Red notebook"}'}],
                "usage": {"input_tokens": 21, "output_tokens": 7},
            },
        )

    config = ProviderProbeConfig(
        provider_type="anthropic",
        base_url=None,
        project=None,
        location=None,
        auth_strategy="api_key",
        credentials={"api_key": "anthropic-secret"},
        transport_settings={"anthropic_version": "2023-06-01"},
    )
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        result = await invoke_model(
            client,
            config,
            provider_model_id="claude-sonnet",
            api_dialect="anthropic_messages",
            request=InvocationRequest(
                instruction="Identify the object",
                evidence_text="A red notebook",
                media=[InvocationMedia(mime_type="image/jpeg", content=b"photo")],
                reasoning_parameters={"max_tokens": 512, "temperature": 0},
                idempotency_key="capture-123",
            ),
        )

    assert result.content == {"title": "Red notebook"}
    assert result.usage == {"input_tokens": 21, "output_tokens": 7}
    assert request_url == httpx.URL("https://api.anthropic.com/v1/messages")
    assert request_headers is not None
    assert request_headers["x-api-key"] == "anthropic-secret"
    assert request_headers["anthropic-version"] == "2023-06-01"
    assert request_headers["idempotency-key"] == "capture-123"
    assert captured["model"] == "claude-sonnet"
    assert captured["max_tokens"] == 512
    messages = captured["messages"]
    assert isinstance(messages, list)
    content = messages[0]["content"]
    assert content[1] == {
        "type": "image",
        "source": {
            "type": "base64",
            "media_type": "image/jpeg",
            "data": "cGhvdG8=",
        },
    }


@pytest.mark.asyncio
async def test_opencode_anthropic_protocol_uses_bearer_authorization() -> None:
    captured_headers: httpx.Headers | None = None
    request_url: httpx.URL | None = None

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal captured_headers, request_url
        captured_headers = request.headers
        request_url = request.url
        return httpx.Response(
            200,
            json={"content": [{"type": "text", "text": '{"ok":true}'}]},
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        await invoke_model(
            client,
            ProviderProbeConfig(
                provider_type="opencode_go",
                base_url=None,
                project=None,
                location=None,
                auth_strategy="api_key",
                credentials={"api_key": "go-secret"},
            ),
            provider_model_id="qwen3.8",
            api_dialect="anthropic_messages",
            request=InvocationRequest(instruction="Return JSON", evidence_text="probe"),
        )

    assert request_url == httpx.URL("https://opencode.ai/zen/go/v1/messages")
    assert captured_headers is not None
    assert captured_headers["authorization"] == "Bearer go-secret"
    assert "x-api-key" not in captured_headers


@pytest.mark.asyncio
async def test_openrouter_invocation_applies_attribution_and_provider_routing() -> None:
    captured: dict[str, object] = {}
    captured_headers: httpx.Headers | None = None

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal captured_headers
        captured_headers = request.headers
        captured.update(json.loads(request.content))
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": '{"kind":"wrench"}'}}]},
        )

    config = ProviderProbeConfig(
        provider_type="openrouter",
        base_url=None,
        project=None,
        location=None,
        auth_strategy="api_key",
        credentials={"api_key": "router-secret"},
        transport_settings={
            "http_referer": "https://pandary.example",
            "app_title": "Pandary",
            "provider_routing": {
                "order": ["google", "anthropic"],
                "allow_fallbacks": False,
                "data_collection": "deny",
                "enforce_distillable_text": True,
                "untrusted_extra": "discarded",
            },
        },
    )
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        await invoke_model(
            client,
            config,
            provider_model_id="google/gemini-model",
            api_dialect="openai_chat",
            request=InvocationRequest(
                instruction="Identify",
                evidence_text="wrench",
                reasoning_parameters={"provider": {"only": ["untrusted-override"]}},
            ),
        )

    assert captured_headers is not None
    assert captured_headers["http-referer"] == "https://pandary.example"
    assert captured_headers["x-openrouter-title"] == "Pandary"
    assert captured["provider"] == {
        "order": ["google", "anthropic"],
        "allow_fallbacks": False,
        "data_collection": "deny",
        "enforce_distillable_text": True,
    }
