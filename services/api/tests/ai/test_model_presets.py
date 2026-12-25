from pandary.ai.model_presets import GEMINI_36_FLASH, GEMINI_37_FLASH, matching_model_preset
from pandary.ai.usage import estimate_cost, normalize_usage


def test_gemini_36_preset_matches_exact_vertex_model_and_prices_probe() -> None:
    preset = matching_model_preset("vertex", "gemini-3.6-flash")

    assert preset is not None
    assert preset is GEMINI_36_FLASH
    assert preset.context_limit == 1_048_576
    assert preset.output_limit == 65_536
    assert preset.capabilities["reasoning.levels"] == ["minimal", "low", "medium", "high"]
    assert preset.capabilities["output.json_schema"] is False
    assert preset.capabilities["tools.native"] is False
    assert preset.reasoning_mapping["balanced"] == {"thinkingConfig": {"thinkingLevel": "MEDIUM"}}
    assert preset.as_json()["image_policy"] == {
        "allowed_intents": ["native", "low", "balanced", "high"],
        "default_intent": "high",
        "current_intent": "high",
        "scope": "global",
        "surface": "request",
        "explanation": (
            "Vertex Gemini 3.6 Flash sends one GenerateContent media-resolution setting for the "
            "whole request: low, balanced, or high. High is the maintained preset; native leaves "
            "the provider default unchanged."
        ),
    }
    estimate = estimate_cost(
        normalize_usage(
            {
                "promptTokenCount": 1190,
                "candidatesTokenCount": 150,
                "thoughtsTokenCount": 476,
            }
        ),
        preset.pricing,
    )
    assert str(estimate.amount) == "0.0032400"


def test_generation_preset_does_not_guess_by_partial_name_or_wrong_provider() -> None:
    assert matching_model_preset("vertex", "gemini-3.6-flash-experimental") is None
    assert matching_model_preset("vertex", "gemini-3.7-flash-preview") is None
    assert matching_model_preset("openai_compatible", "gemini-3.6-flash") is None
    assert matching_model_preset("openai", "gemini-3.7-flash") is None


def test_preset_json_is_detached_from_authoritative_values() -> None:
    exported = GEMINI_36_FLASH.as_json()
    capabilities = exported["capabilities"]
    assert isinstance(capabilities, dict)
    capabilities["input.image"] = False

    assert GEMINI_36_FLASH.capabilities["input.image"] is True


def test_gemini_37_preset_matches_exact_vertex_model_and_declares_adapter_surface() -> None:
    preset = matching_model_preset("vertex", "Gemini-3.7-Flash")

    assert preset is GEMINI_37_FLASH
    assert preset.key == "vertex_gemini_37_flash_standard"
    assert preset.provider_model_ids == ("gemini-3.7-flash",)
    assert preset.api_dialect == "vertex_generate_content"
    assert preset.context_limit == 1_048_576
    assert preset.output_limit == 65_536
    assert preset.capabilities["reasoning.levels"] == ["low", "medium", "high"]
    assert preset.capabilities["output.json_schema"] is False
    assert preset.capabilities["tools.native"] is False
    assert set(preset.reasoning_mapping) == {
        "fast",
        "low",
        "balanced",
        "medium",
        "careful",
        "deep",
        "high",
    }
    assert "minimal" not in preset.reasoning_mapping
    assert preset.reasoning_mapping["fast"] == {"thinkingConfig": {"thinkingLevel": "LOW"}}
    assert preset.reasoning_mapping["balanced"] == {"thinkingConfig": {"thinkingLevel": "MEDIUM"}}
    assert preset.reasoning_mapping["careful"] == {"thinkingConfig": {"thinkingLevel": "HIGH"}}
    assert "pandary_probe" not in preset.evidence


def test_gemini_37_preset_pricing_and_cost_snapshot() -> None:
    preset = GEMINI_37_FLASH

    assert preset.pricing == {
        "schema": "pandary.token-pricing.v1",
        "currency": "USD",
        "unit_tokens": 1_000_000,
        "service_tier": "standard_on_demand",
        "input": 0.75,
        "cached_input": 0.075,
        "output": 3.75,
        "source_url": "https://cloud.google.com/gemini-enterprise-agent-platform/generative-ai/pricing",
        "effective_date": "2026-08-13",
        "notes": (
            "Introductory Standard PayGo through 2026-12-31; output includes response "
            "and reasoning tokens."
        ),
    }
    usage = normalize_usage(
        {
            "promptTokenCount": 1_000,
            "cachedContentTokenCount": 200,
            "candidatesTokenCount": 100,
            "thoughtsTokenCount": 50,
        }
    )

    assert str(estimate_cost(usage, preset.pricing).amount) == "0.0011775"


def test_gemini_37_preset_json_is_detached_from_authoritative_values() -> None:
    exported = GEMINI_37_FLASH.as_json()
    reasoning_mapping = exported["reasoning_mapping"]
    assert isinstance(reasoning_mapping, dict)
    reasoning_mapping["fast"]["thinkingConfig"]["thinkingLevel"] = "HIGH"

    assert GEMINI_37_FLASH.reasoning_mapping["fast"] == {"thinkingConfig": {"thinkingLevel": "LOW"}}
