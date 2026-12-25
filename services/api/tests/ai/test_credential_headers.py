import httpx
import pytest

from pandary.ai.embeddings import EmbeddingInput, EmbeddingOutputError, invoke_embedding
from pandary.ai.invoke import InvocationRequest, ModelOutputError, invoke_model
from pandary.ai.provider_probe import (
    ProbeConfigurationError,
    ProviderProbeConfig,
    probe_connection,
    probe_model_endpoint,
)


def _config(
    *,
    provider_type: str = "openai_compatible",
    auth_strategy: str = "api_key",
    credentials: dict[str, object] | None = None,
) -> ProviderProbeConfig:
    return ProviderProbeConfig(
        provider_type=provider_type,
        base_url=None,
        project=None,
        location=None,
        auth_strategy=auth_strategy,
        credentials={"api_key": "secret"} if credentials is None else credentials,
    )


def _unused_handler(request: httpx.Request) -> httpx.Response:
    raise AssertionError(f"Unexpected provider request: {request.url}")


@pytest.mark.asyncio
async def test_missing_credentials_keep_each_callers_error_type_and_message() -> None:
    async with httpx.AsyncClient(transport=httpx.MockTransport(_unused_handler)) as client:
        with pytest.raises(ProbeConfigurationError) as probe_bearer:
            await probe_connection(client, _config(credentials={}))
        assert str(probe_bearer.value) == "The selected authentication strategy needs a token"

        with pytest.raises(ProbeConfigurationError) as probe_anthropic:
            await probe_model_endpoint(
                client,
                _config(provider_type="anthropic", credentials={}),
                provider_model_id="claude-test",
                api_dialect="anthropic_messages",
            )
        assert str(probe_anthropic.value) == "The selected authentication strategy needs a token"

        with pytest.raises(ModelOutputError) as invoke_bearer:
            await invoke_model(
                client,
                _config(credentials={}),
                provider_model_id="inventory-model",
                api_dialect="openai_chat",
                request=InvocationRequest(instruction="Identify", evidence_text="Evidence"),
            )
        assert str(invoke_bearer.value) == "The model connection has no usable bearer credential"

        with pytest.raises(ModelOutputError) as invoke_anthropic:
            await invoke_model(
                client,
                _config(provider_type="anthropic", credentials={}),
                provider_model_id="claude-test",
                api_dialect="anthropic_messages",
                request=InvocationRequest(instruction="Identify", evidence_text="Evidence"),
            )
        assert (
            str(invoke_anthropic.value) == "The model connection has no usable Anthropic credential"
        )

        with pytest.raises(EmbeddingOutputError) as embedding_bearer:
            await invoke_embedding(
                client,
                _config(credentials={}),
                provider_model_id="embedding-model",
                api_dialect="openai_embeddings",
                default_parameters={},
                embedding_input=EmbeddingInput(text="wrench"),
            )
        assert (
            str(embedding_bearer.value)
            == "The embedding connection has no usable bearer credential"
        )


@pytest.mark.asyncio
async def test_credentials_never_appear_in_config_or_error_repr() -> None:
    token = "sk-secret-credential-value"
    config = _config(credentials={"api_key": token})
    assert token not in repr(config)

    async with httpx.AsyncClient(transport=httpx.MockTransport(_unused_handler)) as client:
        with pytest.raises(ProbeConfigurationError) as captured:
            await probe_connection(
                client,
                _config(credentials={"api_key": {"nested": token}}),
            )
    assert token not in str(captured.value)
    assert token not in repr(captured.value)
