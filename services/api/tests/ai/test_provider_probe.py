import json

import httpx
import pytest

from pandary.ai.provider_probe import (
    ProviderProbeConfig,
    discover_provider_models,
    probe_connection,
    probe_model_endpoint,
)


@pytest.mark.asyncio
async def test_openai_compatible_connection_and_model_probe() -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, json={"data": []})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        config = ProviderProbeConfig(
            provider_type="openai_compatible",
            base_url="https://models.example.test/v1",
            project=None,
            location=None,
            auth_strategy="api_key",
            credentials={"api_key": "secret"},
        )
        connection = await probe_connection(client, config)
        endpoint = await probe_model_endpoint(
            client,
            config,
            provider_model_id="vision-model",
            api_dialect="openai_chat",
        )

    assert connection.success
    assert endpoint.observed_capabilities == {"input.text": True}
    assert [request.url.path for request in requests] == [
        "/v1/models",
        "/v1/chat/completions",
    ]
    assert all(request.headers["authorization"] == "Bearer secret" for request in requests)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "credentials",
    [
        {"access_token": "pasted-token"},
        {"bearer_token": "pasted-token"},
    ],
)
async def test_vertex_pasted_token_probe_validates_against_publisher_models(
    credentials: dict[str, str],
) -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        assert request.method == "GET"
        assert request.url.path == "/v1beta1/publishers/google/models"
        assert request.url.params["pageSize"] == "1"
        assert request.headers["authorization"] == "Bearer pasted-token"
        return httpx.Response(200, json={"publisherModels": []})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        result = await probe_connection(
            client,
            ProviderProbeConfig(
                provider_type="vertex",
                base_url=None,
                project="pandary-project",
                location="global",
                auth_strategy="bearer_token",
                credentials=credentials,
            ),
        )

    assert len(requests) == 1
    assert result.success is True
    assert result.status_code == 200
    assert "validated" in result.detail.lower()


@pytest.mark.asyncio
@pytest.mark.parametrize("status_code", [401, 403])
async def test_vertex_pasted_token_probe_reports_provider_rejection(
    status_code: int,
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/v1beta1/publishers/google/models"
        return httpx.Response(
            status_code,
            json={
                "error": {
                    "code": status_code,
                    "message": "The pasted token was rejected by Vertex.",
                    "status": "UNAUTHENTICATED" if status_code == 401 else "PERMISSION_DENIED",
                }
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        result = await probe_connection(
            client,
            ProviderProbeConfig(
                provider_type="vertex",
                base_url=None,
                project="pandary-project",
                location="global",
                auth_strategy="bearer_token",
                credentials={"bearer_token": "rejected-token"},
            ),
        )

    assert result.success is False
    assert result.status_code == status_code
    assert "The pasted token was rejected by Vertex." in result.detail
    assert result.diagnostics["provider_message"] == "The pasted token was rejected by Vertex."


@pytest.mark.asyncio
async def test_vertex_probe_returns_bounded_provider_diagnostics() -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(
            404,
            headers={"x-request-id": "vertex-request-123"},
            json={
                "error": {
                    "code": 404,
                    "message": "Publisher Model gemini-missing was not found.",
                    "status": "NOT_FOUND",
                    "details": [{"secret-shaped-unretained-field": "not persisted"}],
                }
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        result = await probe_model_endpoint(
            client,
            ProviderProbeConfig(
                provider_type="vertex",
                base_url=None,
                project="pandary-project",
                location="global",
                auth_strategy="bearer_token",
                credentials={"access_token": "short-lived-token"},
            ),
            provider_model_id="gemini-missing",
            api_dialect="vertex_generate_content",
        )

    assert not result.success
    assert result.status_code == 404
    assert result.detail == (
        "The provider returned HTTP 404 (NOT_FOUND): Publisher Model gemini-missing was not found."
    )
    assert result.diagnostics == {
        "provider_message": "Publisher Model gemini-missing was not found.",
        "provider_status": "NOT_FOUND",
        "request_id": "vertex-request-123",
    }
    assert requests[0].url.path == (
        "/v1/projects/pandary-project/locations/global/publishers/google/models/"
        "gemini-missing:generateContent"
    )
    assert requests[0].url.host == "aiplatform.googleapis.com"


@pytest.mark.asyncio
async def test_openai_compatible_model_discovery_normalizes_and_sorts() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/v1/models"
        return httpx.Response(
            200,
            json={
                "data": [
                    {"id": "vision-chat", "owned_by": "local", "object": "model"},
                    {"id": "embed-small", "owned_by": "local", "created": 123},
                ]
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        result = await discover_provider_models(
            client,
            ProviderProbeConfig(
                provider_type="openai_compatible",
                base_url="https://models.example.test/v1",
                project=None,
                location=None,
                auth_strategy="none",
                credentials={},
            ),
        )

    assert result.success
    assert [model.provider_model_id for model in result.models] == [
        "embed-small",
        "vision-chat",
    ]
    assert [model.suggested_api_dialect for model in result.models] == [
        "openai_embeddings",
        "openai_chat",
    ]
    assert result.models[0].metadata == {"created": 123}


@pytest.mark.asyncio
async def test_vertex_model_discovery_paginates_and_returns_bare_ids() -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.url.params.get("pageToken") == "page-two":
            return httpx.Response(
                200,
                json={
                    "publisherModels": [
                        {
                            "name": "publishers/google/models/text-embedding-005",
                            "versionState": "ACTIVE",
                        }
                    ]
                },
            )
        return httpx.Response(
            200,
            json={
                "publisherModels": [
                    {
                        "name": "publishers/google/models/gemini-3.5-flash",
                        "displayName": "Gemini 3.5 Flash",
                        "launchStage": "GA",
                        "supportedActions": {"openGenerationAiStudio": {}},
                    }
                ],
                "nextPageToken": "page-two",
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        result = await discover_provider_models(
            client,
            ProviderProbeConfig(
                provider_type="vertex",
                base_url=None,
                project="pandary-project",
                location="global",
                auth_strategy="bearer_token",
                credentials={"access_token": "short-lived-token"},
            ),
        )

    assert result.success
    assert result.diagnostics == {"pages_fetched": 2}
    assert [model.provider_model_id for model in result.models] == [
        "gemini-3.5-flash",
        "text-embedding-005",
    ]
    assert [model.suggested_api_dialect for model in result.models] == [
        "vertex_generate_content",
        "vertex_predict",
    ]
    assert result.models[0].display_name == "Gemini 3.5 Flash"
    assert result.models[0].metadata == {
        "launch_stage": "GA",
        "supported_actions": ["openGenerationAiStudio"],
    }
    assert all(request.url.host == "aiplatform.googleapis.com" for request in requests)
    assert requests[1].url.params["pageToken"] == "page-two"


@pytest.mark.asyncio
async def test_anthropic_discovery_paginates_with_native_headers() -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        assert request.headers["x-api-key"] == "anthropic-secret"
        assert request.headers["anthropic-version"] == "2023-06-01"
        if request.url.params.get("after_id") == "claude-first":
            return httpx.Response(
                200,
                json={
                    "data": [
                        {
                            "id": "claude-second",
                            "display_name": "Claude Second",
                            "max_input_tokens": 200_000,
                        }
                    ],
                    "has_more": False,
                },
            )
        return httpx.Response(
            200,
            json={
                "data": [{"id": "claude-first", "display_name": "Claude First"}],
                "has_more": True,
                "last_id": "claude-first",
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        result = await discover_provider_models(
            client,
            ProviderProbeConfig(
                provider_type="anthropic",
                base_url=None,
                project=None,
                location=None,
                auth_strategy="api_key",
                credentials={"api_key": "anthropic-secret"},
            ),
        )

    assert result.success
    assert result.diagnostics == {"pages_fetched": 2}
    assert [model.provider_model_id for model in result.models] == [
        "claude-first",
        "claude-second",
    ]
    assert all(model.suggested_api_dialect == "anthropic_messages" for model in result.models)
    assert result.models[1].metadata["max_input_tokens"] == 200_000
    assert all(request.url.host == "api.anthropic.com" for request in requests)


@pytest.mark.asyncio
async def test_lm_studio_discovery_uses_downloaded_model_catalogue() -> None:
    captured: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        return httpx.Response(
            200,
            json={
                "models": [
                    {
                        "key": "text-embedding-qwen3-embedding-8b",
                        "display_name": "Qwen3 Embedding 8B",
                        "type": "embedding",
                        "publisher": "lmstudio-community",
                        "max_context_length": 32768,
                        "quantization": "Q4_K_M",
                        "loaded_instances": [{"id": "instance-1"}],
                    },
                    {
                        "key": "local-chat-model",
                        "type": "llm",
                        "loaded_instances": [],
                    },
                ]
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        result = await discover_provider_models(
            client,
            ProviderProbeConfig(
                provider_type="lm_studio",
                base_url="http://host.docker.internal:1234/v1",
                project=None,
                location=None,
                auth_strategy="none",
                credentials={},
            ),
        )

    assert result.success
    assert captured[0].url.path == "/api/v1/models"
    assert [model.suggested_api_dialect for model in result.models] == [
        "openai_chat",
        "openai_embeddings",
    ]
    embedding = result.models[1]
    assert embedding.lifecycle_state == "loaded"
    assert embedding.metadata["max_context_length"] == 32768
    assert embedding.metadata["quantization"] == "Q4_K_M"


@pytest.mark.asyncio
async def test_opencode_go_discovery_uses_configured_catalogue_without_protocol_guessing() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert str(request.url) == "https://go.example.test/api/v1/models"
        assert request.headers["authorization"] == "Bearer go-secret"
        return httpx.Response(
            200,
            json={
                "data": [
                    {"id": "gpt-5.6-luna"},
                    {"id": "qwen3.8"},
                    {"id": "kimi-k2.5"},
                ]
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        result = await discover_provider_models(
            client,
            ProviderProbeConfig(
                provider_type="opencode_go",
                base_url="https://go.example.test/api/v1",
                project=None,
                location=None,
                auth_strategy="api_key",
                credentials={"api_key": "go-secret"},
            ),
        )

    assert result.success
    assert {model.provider_model_id: model.suggested_api_dialect for model in result.models} == {
        "gpt-5.6-luna": "openai_responses",
        "kimi-k2.5": None,
        "qwen3.8": None,
    }


@pytest.mark.asyncio
async def test_opencode_go_uses_its_official_default_catalogue_url_when_unset() -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, json={"data": []})

    transport = httpx.MockTransport(handler)
    async with httpx.AsyncClient(transport=transport) as client:
        result = await discover_provider_models(
            client,
            ProviderProbeConfig(
                provider_type="opencode_go",
                base_url=None,
                project=None,
                location=None,
                auth_strategy="api_key",
                credentials={"api_key": "go-secret"},
            ),
        )

    assert result.success
    assert requests[0].url == httpx.URL("https://opencode.ai/zen/go/v1/models")


@pytest.mark.parametrize(
    ("model_id", "expected_dialect"),
    [
        ("grok-4.5", "openai_chat"),
        ("glm-5.2", "openai_chat"),
        ("glm-5.1", "openai_chat"),
        ("kimi-k3", "openai_chat"),
        ("kimi-k2.7-code", "openai_chat"),
        ("kimi-k2.6", "openai_chat"),
        ("deepseek-v4-pro", "openai_chat"),
        ("deepseek-v4-flash", "openai_chat"),
        ("mimo-v2.5", "openai_chat"),
        ("mimo-v2.5-pro", "openai_chat"),
        ("hy3", "openai_chat"),
        ("gpt-5.6-luna", "openai_responses"),
        ("minimax-m3", "anthropic_messages"),
        ("minimax-m2.7", "anthropic_messages"),
        ("minimax-m2.5", "anthropic_messages"),
        ("qwen3.8-max", "anthropic_messages"),
        ("qwen3.7-max", "anthropic_messages"),
        ("qwen3.7-plus", "anthropic_messages"),
        ("qwen3.6-plus", "anthropic_messages"),
        ("unlisted-model", None),
    ],
)
def test_opencode_go_suggests_only_exact_documented_dialects(
    model_id: str,
    expected_dialect: str | None,
) -> None:
    from pandary.ai.provider_probe import _suggest_api_dialect

    assert _suggest_api_dialect("opencode_go", model_id) == expected_dialect


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("embedding_location", "expected_host"),
    [
        ("global", "aiplatform.googleapis.com"),
        ("us", "aiplatform.us.rep.googleapis.com"),
    ],
)
async def test_gemini_embedding_2_probe_uses_agent_platform_embed_content(
    embedding_location: str,
    expected_host: str,
) -> None:
    captured: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        return httpx.Response(200, json={"embedding": {"values": [0.1, 0.2, 0.3]}})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        result = await probe_model_endpoint(
            client,
            ProviderProbeConfig(
                provider_type="vertex",
                base_url=None,
                project="pandary-project",
                location="global",
                auth_strategy="bearer_token",
                credentials={"access_token": "short-lived-token"},
            ),
            provider_model_id="gemini-embedding-2",
            api_dialect="vertex_embed_content",
            default_parameters={
                "vertex_location": embedding_location,
                "output_dimensionality": 3072,
                "auto_truncate": True,
            },
        )

    assert result.success
    assert result.observed_capabilities["embedding.text"] is True
    request = captured[0]
    assert request.url.host == expected_host
    assert request.url.path == (
        f"/v1/projects/pandary-project/locations/{embedding_location}/publishers/google/models/"
        "gemini-embedding-2:embedContent"
    )
    assert request.headers["authorization"] == "Bearer short-lived-token"
    assert json.loads(request.content) == {
        "content": {"parts": [{"text": "Pandary embedding probe"}]},
        "embedContentConfig": {
            "outputDimensionality": 3072,
            "autoTruncate": True,
        },
    }
