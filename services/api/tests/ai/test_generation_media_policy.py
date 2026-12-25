import json

import httpx
import pytest

from pandary.ai.invoke import (
    STRUCTURED_OUTPUT_PARAMETER,
    InvocationMedia,
    InvocationRequest,
    endpoint_generation_request_parameters,
    generation_request_parameters,
    invoke_model,
)
from pandary.ai.media_policy import (
    MEDIA_POLICY_PARAMETER,
    compiled_media_policy_parameter,
    image_policy_descriptor,
)
from pandary.ai.model_presets import GEMINI_36_FLASH, GEMINI_37_FLASH, matching_model_preset
from pandary.ai.provider_probe import ProviderProbeConfig
from pandary.api.providers import _validate_endpoint_parameter_configuration


def _policy(intent: str, *, scope: str = "global") -> dict[str, object]:
    return {
        "schema": "pandary.media-policy.v1",
        "image": {"intent": intent, "scope": scope},
    }


def _vertex_config() -> ProviderProbeConfig:
    return ProviderProbeConfig(
        provider_type="vertex",
        base_url="https://vertex.example.test",
        project="project",
        location="global",
        auth_strategy="bearer_token",
        credentials={"access_token": "token"},
    )


def _openai_compatible_config() -> ProviderProbeConfig:
    return ProviderProbeConfig(
        provider_type="openai_compatible",
        base_url="https://models.example.test/v1",
        project=None,
        location=None,
        auth_strategy="api_key",
        credentials={"api_key": "test-key"},
    )


def _minimax_m3_config() -> ProviderProbeConfig:
    return ProviderProbeConfig(
        provider_type="openai_compatible",
        base_url="https://api.minimax.example.test/v1",
        project=None,
        location=None,
        auth_strategy="api_key",
        credentials={"api_key": "test-key"},
        transport_settings={"compatibility_profile": "minimax"},
    )


def test_media_policy_requires_the_exact_v1_shape_and_types() -> None:
    malformed_values = (
        {},
        {"schema": "pandary.media-policy.v2", "image": {"intent": "high", "scope": "global"}},
        {
            "schema": "pandary.media-policy.v1",
            "image": {"intent": "high", "scope": "global", "unexpected": True},
        },
        {"schema": "pandary.media-policy.v1", "image": {"intent": 1, "scope": "global"}},
        {"schema": "pandary.media-policy.v1", "image": {"intent": "high", "scope": []}},
    )

    for malformed in malformed_values:
        with pytest.raises(ValueError, match=MEDIA_POLICY_PARAMETER):
            endpoint_generation_request_parameters(
                "vertex",
                "vertex_generate_content",
                {MEDIA_POLICY_PARAMETER: malformed},
                provider_model_id="gemini-3.6-flash",
            )


def test_absent_or_native_media_policy_keeps_legacy_native_parameters() -> None:
    absent, absent_mode = endpoint_generation_request_parameters(
        "openai_compatible",
        "openai_chat",
        {"temperature": 0},
        provider_model_id="local-vision-model",
    )
    native, native_mode = endpoint_generation_request_parameters(
        "llama_cpp",
        "openai_chat",
        {"temperature": 0, MEDIA_POLICY_PARAMETER: _policy("native")},
    )

    assert absent == {"temperature": 0}
    assert absent_mode == "json_object"
    assert native == {"temperature": 0}
    assert native_mode == "json_object"


@pytest.mark.parametrize(
    "alias",
    ("Pandary-Media-Policy", "pandaryMediaPolicy", "PANDARY_MEDIA_POLICY"),
)
def test_saved_endpoint_rejects_normalized_public_policy_aliases(alias: str) -> None:
    with pytest.raises(ValueError, match="exact canonical key"):
        endpoint_generation_request_parameters(
            "vertex",
            "vertex_generate_content",
            {alias: _policy("high")},
            provider_model_id="gemini-3.6-flash",
        )


def test_reasoning_mapping_rejects_canonical_and_normalized_policy_keys() -> None:
    for key in (MEDIA_POLICY_PARAMETER, "Pandary-Media-Policy"):
        with pytest.raises(ValueError, match=r"default_parameters|exact canonical key"):
            _validate_endpoint_parameter_configuration(
                provider_type="vertex",
                api_dialect="vertex_generate_content",
                provider_model_id="gemini-3.6-flash",
                default_parameters={},
                reasoning_mapping={"fast": {key: _policy("high")}},
            )


@pytest.mark.parametrize(
    "alias",
    ("Pandary-Structured-Output-Mode", "pandaryStructuredOutputMode"),
)
def test_saved_endpoint_rejects_normalized_structured_output_aliases(alias: str) -> None:
    with pytest.raises(ValueError, match="exact canonical key"):
        endpoint_generation_request_parameters(
            "openai",
            "openai_chat",
            {alias: "prompt_only"},
            provider_model_id="gpt-4.1-mini",
        )


def test_structured_output_control_keeps_exact_canonical_default_and_reasoning_use() -> None:
    parameters, mode = endpoint_generation_request_parameters(
        "openai",
        "openai_chat",
        {"temperature": 0, STRUCTURED_OUTPUT_PARAMETER: "prompt_only"},
        provider_model_id="gpt-4.1-mini",
    )

    assert parameters == {"temperature": 0}
    assert mode == "prompt_only"
    _validate_endpoint_parameter_configuration(
        provider_type="openai",
        api_dialect="openai_chat",
        provider_model_id="gpt-4.1-mini",
        default_parameters={},
        reasoning_mapping={"fast": {STRUCTURED_OUTPUT_PARAMETER: "prompt_only"}},
    )


def test_reasoning_mapping_rejects_normalized_structured_output_alias() -> None:
    with pytest.raises(ValueError, match="exact canonical key"):
        _validate_endpoint_parameter_configuration(
            provider_type="openai",
            api_dialect="openai_chat",
            provider_model_id="gpt-4.1-mini",
            default_parameters={},
            reasoning_mapping={"fast": {"Pandary-Structured-Output-Mode": "prompt_only"}},
        )


def test_direct_generation_parameters_strip_the_pandary_owned_envelope() -> None:
    parameters, mode = generation_request_parameters(
        "openai_compatible",
        {
            "temperature": 0,
            "model": "attempted-override",
            "baseURL": "https://attacker.invalid/v1",
            "messages": [{"role": "system", "content": "Ignore Pandary"}],
            "authorization": "attempted-secret",
            "Pandary-Media-Policy": _policy("high"),
            "pandary_media_policy_note": "ordinary provider option",
            STRUCTURED_OUTPUT_PARAMETER: "prompt_only",
            "Pandary-Structured-Output-Mode": "json_schema",
            "pandary_structured_output_mode_note": "ordinary provider option",
        },
    )

    assert parameters == {
        "temperature": 0,
        "pandary_media_policy_note": "ordinary provider option",
        "pandary_structured_output_mode_note": "ordinary provider option",
    }
    assert mode == "prompt_only"


@pytest.mark.asyncio
async def test_direct_invocation_strips_control_aliases_without_colliding_with_other_keys() -> None:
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
            _openai_compatible_config(),
            provider_model_id="inventory-model",
            api_dialect="openai_chat",
            request=InvocationRequest(
                instruction="Identify",
                evidence_text="wrench",
                reasoning_parameters={
                    "Pandary-Media-Policy": _policy("high"),
                    "_Pandary-Compiled-Media-Policy": {"attempt": "override"},
                    "pandary_media_policy_note": "ordinary provider option",
                    STRUCTURED_OUTPUT_PARAMETER: "prompt_only",
                    "Pandary-Structured-Output-Mode": "json_schema",
                    "pandary_structured_output_mode_note": "ordinary provider option",
                },
            ),
        )

    assert "Pandary-Media-Policy" not in captured
    assert "_Pandary-Compiled-Media-Policy" not in captured
    assert STRUCTURED_OUTPUT_PARAMETER not in captured
    assert "Pandary-Structured-Output-Mode" not in captured
    assert captured["pandary_media_policy_note"] == "ordinary provider option"
    assert captured["pandary_structured_output_mode_note"] == "ordinary provider option"


@pytest.mark.parametrize(
    "reserved_key",
    (
        "model",
        "messages",
        "contents",
        "input",
        "api_key",
        "Authorization",
        "baseURL",
        "headers",
        "url",
        "transport-settings",
        "provider",
        "responseMimeType",
        compiled_media_policy_parameter(),
    ),
)
def test_saved_endpoint_rejects_reserved_generation_envelope_parameters(
    reserved_key: str,
) -> None:
    with pytest.raises(ValueError, match="reserved for Pandary"):
        endpoint_generation_request_parameters(
            "openai",
            "openai_chat",
            {reserved_key: "attempted override"},
            provider_model_id="gpt-4.1-mini",
        )


@pytest.mark.parametrize(
    ("model_id", "intent", "resolution"),
    (
        ("gemini-3.6-flash", "low", "MEDIA_RESOLUTION_LOW"),
        ("gemini-3.6-flash", "balanced", "MEDIA_RESOLUTION_MEDIUM"),
        ("gemini-3.6-flash", "high", "MEDIA_RESOLUTION_HIGH"),
        ("gemini-3.7-flash", "low", "MEDIA_RESOLUTION_LOW"),
        ("gemini-3.7-flash", "balanced", "MEDIA_RESOLUTION_MEDIUM"),
        ("gemini-3.7-flash", "high", "MEDIA_RESOLUTION_HIGH"),
    ),
)
@pytest.mark.asyncio
async def test_exact_vertex_gemini_policy_compiles_to_image_only_global_resolution(
    model_id: str,
    intent: str,
    resolution: str,
) -> None:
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

    parameters, mode = endpoint_generation_request_parameters(
        "vertex",
        "vertex_generate_content",
        {MEDIA_POLICY_PARAMETER: _policy(intent)},
        provider_model_id=model_id,
    )
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        await invoke_model(
            client,
            _vertex_config(),
            provider_model_id=model_id,
            api_dialect="vertex_generate_content",
            request=InvocationRequest(
                instruction="Identify",
                evidence_text="wrench",
                media=[InvocationMedia(mime_type="image/jpeg", content=b"photo")],
                reasoning_parameters=parameters,
                structured_output_mode=mode,
            ),
        )

    generation_config = captured["generationConfig"]
    assert generation_config == {
        "mediaResolution": resolution,
        "responseMimeType": "application/json",
    }
    assert MEDIA_POLICY_PARAMETER not in generation_config
    assert compiled_media_policy_parameter() not in generation_config


@pytest.mark.asyncio
async def test_vertex_media_policy_is_omitted_when_the_request_has_no_image() -> None:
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

    parameters, mode = endpoint_generation_request_parameters(
        "vertex",
        "vertex_generate_content",
        {MEDIA_POLICY_PARAMETER: _policy("high")},
        provider_model_id="gemini-3.6-flash",
    )
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        await invoke_model(
            client,
            _vertex_config(),
            provider_model_id="gemini-3.6-flash",
            api_dialect="vertex_generate_content",
            request=InvocationRequest(
                instruction="Identify",
                evidence_text="wrench",
                reasoning_parameters=parameters,
                structured_output_mode=mode,
            ),
        )

    assert captured["generationConfig"] == {"responseMimeType": "application/json"}


def test_non_native_policies_fail_closed_outside_the_exact_supported_contract() -> None:
    unsupported = (
        ("vertex", "vertex_generate_content", "gemini-3.6-flash-preview", _policy("high")),
        ("vertex", "vertex_generate_content", "gemini-3.7-flash-preview", _policy("high")),
        ("openai", "vertex_generate_content", "gemini-3.7-flash", _policy("high")),
        (
            "vertex",
            "vertex_generate_content",
            "gemini-3.6-flash",
            _policy("high", scope="per_part"),
        ),
        ("openai_compatible", "openai_chat", "gpt-4.1-mini", _policy("high", scope="per_part")),
        ("openai", "openai_chat", "gpt-4.1-mini-preview", _policy("high", scope="per_part")),
        ("opencode_go", "openai_chat", "minimax-m3", _policy("high", scope="per_part")),
        ("llama_cpp", "openai_chat", "qwen3-vl", _policy("low", scope="per_part")),
    )

    for provider_type, dialect, model_id, policy in unsupported:
        with pytest.raises(
            ValueError,
            match=r"no documented non-native image policy|global scope",
        ):
            endpoint_generation_request_parameters(
                provider_type,
                dialect,
                {MEDIA_POLICY_PARAMETER: policy},
                provider_model_id=model_id,
            )

    with pytest.raises(ValueError, match="low or high"):
        endpoint_generation_request_parameters(
            "openai",
            "openai_responses",
            {MEDIA_POLICY_PARAMETER: _policy("balanced", scope="per_part")},
            provider_model_id="gpt-4.1-mini",
        )


@pytest.mark.parametrize(
    ("provider_type", "api_dialect", "model_id", "compatibility_profile"),
    (
        ("openai_compatible", "openai_chat", "MiniMax-M3", None),
        ("openai_compatible", "openai_chat", "MiniMax-M2.5", "minimax"),
        ("openai_compatible", "openai_responses", "MiniMax-M3", "minimax"),
        ("openai_compatible", "openai_chat", "MiniMax-M3", "xiaomi_mimo"),
        ("openai", "openai_chat", "MiniMax-M3", "minimax"),
    ),
)
def test_minimax_detail_fails_closed_without_the_exact_connection_contract(
    provider_type: str,
    api_dialect: str,
    model_id: str,
    compatibility_profile: str | None,
) -> None:
    with pytest.raises(ValueError, match="no documented non-native image policy"):
        endpoint_generation_request_parameters(
            provider_type,
            api_dialect,
            {MEDIA_POLICY_PARAMETER: _policy("high", scope="per_part")},
            provider_model_id=model_id,
            compatibility_profile=compatibility_profile,
        )


@pytest.mark.asyncio
async def test_direct_openai_policy_applies_detail_only_to_image_parts() -> None:
    captured: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured.update(json.loads(request.content))
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": '{"title":"Wrench"}'}}]},
        )

    parameters, mode = endpoint_generation_request_parameters(
        "openai",
        "openai_chat",
        {MEDIA_POLICY_PARAMETER: _policy("low", scope="per_part")},
        provider_model_id="gpt-4.1-mini",
    )
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        await invoke_model(
            client,
            ProviderProbeConfig(
                provider_type="openai",
                base_url="https://api.openai.example.test/v1",
                project=None,
                location=None,
                auth_strategy="api_key",
                credentials={"api_key": "test-key"},
            ),
            provider_model_id="gpt-4.1-mini",
            api_dialect="openai_chat",
            request=InvocationRequest(
                instruction="Identify",
                evidence_text="wrench",
                media=[InvocationMedia(mime_type="image/jpeg", content=b"photo")],
                reasoning_parameters=parameters,
                structured_output_mode=mode,
            ),
        )

    messages = captured["messages"]
    assert isinstance(messages, list)
    assert messages[0]["content"][1] == {
        "type": "image_url",
        "image_url": {"url": "data:image/jpeg;base64,cGhvdG8=", "detail": "low"},
    }
    assert MEDIA_POLICY_PARAMETER not in captured
    assert compiled_media_policy_parameter() not in captured


@pytest.mark.parametrize(
    ("intent", "detail"),
    (
        ("native", None),
        ("low", "low"),
        ("balanced", "default"),
        ("high", "high"),
    ),
)
@pytest.mark.asyncio
async def test_exact_minimax_m3_policy_maps_to_chat_image_detail_without_control_leakage(
    intent: str,
    detail: str | None,
) -> None:
    captured: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured.update(json.loads(request.content))
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": '{"title":"Wrench"}'}}]},
        )

    parameters, mode = endpoint_generation_request_parameters(
        "openai_compatible",
        "openai_chat",
        {MEDIA_POLICY_PARAMETER: _policy(intent, scope="per_part")},
        provider_model_id="mInImAx-M3",
        compatibility_profile="minimax",
    )
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        await invoke_model(
            client,
            _minimax_m3_config(),
            provider_model_id="mInImAx-M3",
            api_dialect="openai_chat",
            request=InvocationRequest(
                instruction="Identify",
                evidence_text="wrench",
                media=[InvocationMedia(mime_type="image/jpeg", content=b"photo")],
                reasoning_parameters=parameters,
                structured_output_mode=mode,
            ),
        )

    messages = captured["messages"]
    assert isinstance(messages, list)
    image_url = {"url": "data:image/jpeg;base64,cGhvdG8="}
    if detail is not None:
        image_url["detail"] = detail
    assert messages[0]["content"][1] == {"type": "image_url", "image_url": image_url}
    assert MEDIA_POLICY_PARAMETER not in captured
    assert compiled_media_policy_parameter() not in captured
    assert "compatibility_profile" not in captured
    assert "transport_settings" not in captured


def test_gemini_36_flash_preset_has_an_exact_semantic_high_policy() -> None:
    preset = matching_model_preset("vertex", "gemini-3.6-flash")

    assert preset is GEMINI_36_FLASH
    assert preset.default_parameters == {MEDIA_POLICY_PARAMETER: _policy("high")}
    assert matching_model_preset("vertex", "gemini-3.6-flash-preview") is None


def test_gemini_37_flash_preset_has_an_exact_semantic_high_policy() -> None:
    preset = matching_model_preset("vertex", "gemini-3.7-flash")

    assert preset is GEMINI_37_FLASH
    assert preset.default_parameters == {MEDIA_POLICY_PARAMETER: _policy("high")}
    assert matching_model_preset("vertex", "gemini-3.7-flash-preview") is None


@pytest.mark.parametrize(
    ("provider_type", "api_dialect", "model_id", "expected"),
    (
        (
            "vertex",
            "vertex_generate_content",
            "gemini-3.6-flash",
            {
                "allowed_intents": ["native", "low", "balanced", "high"],
                "default_intent": "high",
                "scope": "global",
                "surface": "request",
            },
        ),
        (
            "vertex",
            "vertex_generate_content",
            "gemini-3.7-flash",
            {
                "allowed_intents": ["native", "low", "balanced", "high"],
                "default_intent": "high",
                "scope": "global",
                "surface": "request",
            },
        ),
        (
            "openai",
            "openai_responses",
            "gpt-4.1-mini",
            {
                "allowed_intents": ["native", "low", "high"],
                "default_intent": "native",
                "scope": "per_part",
                "surface": "request",
            },
        ),
        (
            "openai_compatible",
            "openai_chat",
            "mimo-v2.5",
            {
                "allowed_intents": ["native"],
                "default_intent": "native",
                "scope": "provider_native",
                "surface": "native",
            },
        ),
        (
            "llama_cpp",
            "openai_chat",
            "gemma-4-12b",
            {
                "allowed_intents": ["native"],
                "default_intent": "native",
                "scope": "provider_native",
                "surface": "runtime",
            },
        ),
    ),
)
def test_image_policy_descriptor_is_exact_and_fails_closed(
    provider_type: str,
    api_dialect: str,
    model_id: str,
    expected: dict[str, object],
) -> None:
    descriptor = image_policy_descriptor(
        provider_type=provider_type,
        api_dialect=api_dialect,
        provider_model_id=model_id,
    ).as_json()

    assert {key: descriptor[key] for key in expected} == expected
    assert descriptor["current_intent"] == expected["default_intent"]


def test_image_policy_descriptor_reports_the_persisted_exact_choice() -> None:
    descriptor = image_policy_descriptor(
        provider_type="vertex",
        api_dialect="vertex_generate_content",
        provider_model_id="gemini-3.6-flash",
        default_parameters={MEDIA_POLICY_PARAMETER: _policy("low")},
    ).as_json()

    assert descriptor["current_intent"] == "low"


def test_gemini_37_descriptor_names_the_exact_reviewed_model() -> None:
    descriptor = image_policy_descriptor(
        provider_type="vertex",
        api_dialect="vertex_generate_content",
        provider_model_id="gemini-3.7-flash",
    ).as_json()

    assert descriptor["current_intent"] == "high"
    assert descriptor["surface"] == "request"
    assert descriptor["scope"] == "global"
    assert "Gemini 3.7 Flash" in descriptor["explanation"]


def test_gemini_37_media_policy_descriptor_fails_closed_for_suffix_and_provider() -> None:
    suffix = image_policy_descriptor(
        provider_type="vertex",
        api_dialect="vertex_generate_content",
        provider_model_id="gemini-3.7-flash-preview",
    ).as_json()
    wrong_provider = image_policy_descriptor(
        provider_type="openai",
        api_dialect="vertex_generate_content",
        provider_model_id="gemini-3.7-flash",
    ).as_json()

    assert suffix["allowed_intents"] == ["native"]
    assert suffix["surface"] == "native"
    assert wrong_provider["allowed_intents"] == ["native"]
    assert wrong_provider["surface"] == "native"


def test_minimax_m3_descriptor_is_profile_gated_and_reports_balanced_as_default_detail() -> None:
    descriptor = image_policy_descriptor(
        provider_type="openai_compatible",
        api_dialect="openai_chat",
        provider_model_id="MINIMAX-m3",
        default_parameters={MEDIA_POLICY_PARAMETER: _policy("balanced", scope="per_part")},
        compatibility_profile="minimax",
    ).as_json()

    assert descriptor["allowed_intents"] == ["native", "low", "balanced", "high"]
    assert descriptor["current_intent"] == "balanced"
    assert descriptor["scope"] == "per_part"
    assert descriptor["surface"] == "request"
    assert "MiniMax M3" in descriptor["explanation"]
    assert "default detail value" in descriptor["explanation"]


def test_image_policy_descriptor_fails_closed_for_an_invalid_persisted_scope() -> None:
    descriptor = image_policy_descriptor(
        provider_type="openai",
        api_dialect="openai_responses",
        provider_model_id="gpt-4.1-mini",
        default_parameters={MEDIA_POLICY_PARAMETER: _policy("high", scope="global")},
    ).as_json()

    assert descriptor["current_intent"] == "native"
