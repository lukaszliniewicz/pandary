import uuid
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from pandary.ai.provider_probe import DiscoveredProviderModel, ModelDiscoveryResult, ProbeResult
from pandary.api import providers as provider_api
from pandary.api.providers import (
    _bounded_replacement_probe_view,
    _discovery_view,
    _endpoint_view,
    _replacement_credentials,
    _resolve_vertex_project,
    _validate_connection_settings,
)
from pandary.db.models import ModelEndpoint, ProviderConnection


def test_vertex_project_is_derived_from_service_account_json() -> None:
    assert (
        _resolve_vertex_project(
            provider_type="vertex",
            auth_strategy="service_account",
            project=None,
            credentials={"service_account": {"project_id": "pandary-project"}},
        )
        == "pandary-project"
    )


def test_vertex_project_conflict_is_rejected() -> None:
    with pytest.raises(HTTPException, match="conflicts") as raised:
        _resolve_vertex_project(
            provider_type="vertex",
            auth_strategy="service_account",
            project="wrong-project",
            credentials={"service_account": {"project_id": "pandary-project"}},
        )

    assert raised.value.status_code == 422


def test_replacement_credentials_keep_the_provider_authentication_shape_fixed() -> None:
    connection = ProviderConnection(
        id=uuid.uuid7(),
        workspace_id=uuid.uuid7(),
        provider_type="openai_compatible",
        auth_strategy="api_key",
    )

    assert _replacement_credentials(connection, {"api_key": " replacement-key "}) == {
        "api_key": " replacement-key "
    }
    with pytest.raises(HTTPException, match="do not match") as raised:
        _replacement_credentials(connection, {"bearer_token": "replacement-key"})

    assert raised.value.status_code == 422


def test_replacement_probe_response_drops_provider_controlled_details() -> None:
    result = _bounded_replacement_probe_view(
        ProbeResult(
            success=False,
            detail="provider echoed replacement-secret",
            latency_ms=700_000,
            status_code=401,
            diagnostics={"provider_message": "replacement-secret", "request_id": "unsafe"},
        )
    )

    assert result.model_dump() == {
        "success": False,
        "detail": "Replacement credentials could not be validated.",
        "latency_ms": 600_000,
        "status_code": 401,
        "observed_capabilities": {},
        "diagnostics": {},
    }


def test_opencode_go_allows_its_official_default_or_an_explicit_override() -> None:
    assert (
        _validate_connection_settings(
            provider_type="opencode_go",
            base_url=None,
            project=None,
            location=None,
            transport_settings={},
        )
        is None
    )
    assert (
        _validate_connection_settings(
            provider_type="opencode_go",
            base_url="https://go.example.test/api/v1/",
            project=None,
            location=None,
            transport_settings={"allow_private_network": True},
        )
        == "https://go.example.test/api/v1"
    )


@pytest.mark.parametrize("profile", ["xiaomi_mimo", "minimax"])
def test_openai_compatible_templates_allow_only_the_bounded_profile_markers(
    profile: str,
) -> None:
    assert (
        _validate_connection_settings(
            provider_type="openai_compatible",
            base_url="https://models.example.test/v1",
            project=None,
            location=None,
            transport_settings={"compatibility_profile": profile},
        )
        == "https://models.example.test/v1"
    )
    with pytest.raises(HTTPException, match="compatibility_profile"):
        _validate_connection_settings(
            provider_type="openai_compatible",
            base_url="https://models.example.test/v1",
            project=None,
            location=None,
            transport_settings={"compatibility_profile": "unreviewed"},
        )


def test_discovery_view_carries_the_same_provider_exact_image_policy_contract() -> None:
    result = _discovery_view(
        ModelDiscoveryResult(
            success=True,
            detail="fixture",
            latency_ms=1,
            models=[
                DiscoveredProviderModel(
                    provider_model_id="gpt-4.1-mini",
                    display_name="GPT fixture",
                    suggested_api_dialect="openai_responses",
                )
            ],
        ),
        provider_type="openai",
    )

    assert result.models[0].image_policy.model_dump() == {
        "allowed_intents": ["native", "low", "high"],
        "default_intent": "native",
        "current_intent": "native",
        "scope": "per_part",
        "surface": "request",
        "explanation": (
            "Direct OpenAI applies detail to each image part. Low costs less; high asks for more "
            "visual detail; Auto/provider default omits the detail field."
        ),
    }


def test_minimax_m3_discovery_view_carries_its_profile_gated_image_policy() -> None:
    result = _discovery_view(
        ModelDiscoveryResult(
            success=True,
            detail="fixture",
            latency_ms=1,
            models=[
                DiscoveredProviderModel(
                    provider_model_id="MiniMax-M3",
                    display_name="MiniMax M3 fixture",
                    suggested_api_dialect="openai_chat",
                )
            ],
        ),
        provider_type="openai_compatible",
        compatibility_profile="minimax",
    )

    assert result.models[0].image_policy.model_dump() == {
        "allowed_intents": ["native", "low", "balanced", "high"],
        "default_intent": "native",
        "current_intent": "native",
        "scope": "per_part",
        "surface": "request",
        "explanation": (
            "MiniMax M3 applies detail to each image part: low costs less, balanced sends "
            "MiniMax's default detail value, and high asks for more visual detail. "
            "Auto/provider default omits the detail field."
        ),
    }


@pytest.mark.asyncio
async def test_manual_image_policy_lookup_uses_the_connection_provider_type(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    workspace_id = uuid.uuid7()
    connection_id = uuid.uuid7()
    connection = ProviderConnection(
        id=connection_id,
        workspace_id=workspace_id,
        provider_type="openai",
    )

    async def fake_load_provider(
        _session: object,
        requested_workspace_id: uuid.UUID,
        requested_connection_id: uuid.UUID,
        *,
        for_update: bool = False,
    ) -> ProviderConnection:
        assert requested_workspace_id == workspace_id
        assert requested_connection_id == connection_id
        assert not for_update
        return connection

    monkeypatch.setattr(provider_api, "_load_provider", fake_load_provider)

    view = await provider_api.get_model_image_policy(
        connection_id=connection_id,
        provider_model_id="gpt-4.1-mini",
        api_dialect="openai_responses",
        principal=SimpleNamespace(workspace_id=workspace_id),
        session=object(),
    )

    assert view.model_dump() == {
        "allowed_intents": ["native", "low", "high"],
        "default_intent": "native",
        "current_intent": "native",
        "scope": "per_part",
        "surface": "request",
        "explanation": (
            "Direct OpenAI applies detail to each image part. Low costs less; high asks for more "
            "visual detail; Auto/provider default omits the detail field."
        ),
    }


@pytest.mark.asyncio
async def test_manual_minimax_m3_image_policy_lookup_uses_its_connection_profile(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    workspace_id = uuid.uuid7()
    connection_id = uuid.uuid7()
    connection = ProviderConnection(
        id=connection_id,
        workspace_id=workspace_id,
        provider_type="openai_compatible",
        transport_settings={"compatibility_profile": "minimax"},
    )

    async def fake_load_provider(
        _session: object,
        requested_workspace_id: uuid.UUID,
        requested_connection_id: uuid.UUID,
        *,
        for_update: bool = False,
    ) -> ProviderConnection:
        assert requested_workspace_id == workspace_id
        assert requested_connection_id == connection_id
        assert not for_update
        return connection

    monkeypatch.setattr(provider_api, "_load_provider", fake_load_provider)

    view = await provider_api.get_model_image_policy(
        connection_id=connection_id,
        provider_model_id="MiniMax-M3",
        api_dialect="openai_chat",
        principal=SimpleNamespace(workspace_id=workspace_id),
        session=object(),
    )

    assert view.allowed_intents == ["native", "low", "balanced", "high"]
    assert view.scope == "per_part"
    assert view.surface == "request"


@pytest.mark.asyncio
async def test_endpoint_view_uses_the_stored_minimax_connection_profile() -> None:
    workspace_id = uuid.uuid7()
    connection = ProviderConnection(
        id=uuid.uuid7(),
        workspace_id=workspace_id,
        provider_type="openai_compatible",
        transport_settings={"compatibility_profile": "minimax"},
    )
    now = datetime.now(UTC)
    endpoint = ModelEndpoint(
        id=uuid.uuid7(),
        workspace_id=workspace_id,
        connection_id=connection.id,
        provider_model_id="MiniMax-M3",
        display_alias="MiniMax M3",
        revision=1,
        version=1,
        api_dialect="openai_chat",
        lifecycle_state="draft",
        pricing={},
        rate_limits={},
        reasoning_mapping={},
        default_parameters={},
        created_at=now,
        updated_at=now,
    )

    class FakeScalars:
        def all(self) -> list[object]:
            return []

    class FakeSession:
        async def refresh(self, refreshed_endpoint: ModelEndpoint) -> None:
            assert refreshed_endpoint is endpoint

        async def scalar(self, _statement: object) -> ProviderConnection:
            return connection

        async def scalars(self, _statement: object) -> FakeScalars:
            return FakeScalars()

    view = await _endpoint_view(FakeSession(), endpoint)  # type: ignore[arg-type]

    assert view.image_policy.allowed_intents == ["native", "low", "balanced", "high"]
    assert view.image_policy.scope == "per_part"
