"""Evidence-backed convenience presets for immutable model endpoint revisions.

Presets populate transport metadata; processing still selects endpoints exclusively by
their effective capability declarations and role assignments.
"""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass

from pandary.ai.media_policy import image_policy_descriptor
from pandary.ai.usage import TOKEN_PRICING_SCHEMA
from pandary.db.base import JsonObject


@dataclass(frozen=True, slots=True)
class ModelPreset:
    key: str
    display_name: str
    provider_types: tuple[str, ...]
    provider_model_ids: tuple[str, ...]
    api_dialect: str
    context_limit: int | None
    output_limit: int | None
    capabilities: JsonObject
    pricing: JsonObject
    rate_limits: JsonObject
    reasoning_mapping: JsonObject
    default_parameters: JsonObject
    evidence: JsonObject

    def as_json(self) -> JsonObject:
        return {
            "key": self.key,
            "display_name": self.display_name,
            "provider_types": list(self.provider_types),
            "provider_model_ids": list(self.provider_model_ids),
            "api_dialect": self.api_dialect,
            "context_limit": self.context_limit,
            "output_limit": self.output_limit,
            "capabilities": deepcopy(self.capabilities),
            "pricing": deepcopy(self.pricing),
            "rate_limits": deepcopy(self.rate_limits),
            "reasoning_mapping": deepcopy(self.reasoning_mapping),
            "default_parameters": deepcopy(self.default_parameters),
            "image_policy": image_policy_descriptor(
                provider_type=self.provider_types[0],
                api_dialect=self.api_dialect,
                provider_model_id=self.provider_model_ids[0],
                default_parameters=dict(self.default_parameters),
            ).as_json(),
            "evidence": deepcopy(self.evidence),
        }


GEMINI_36_FLASH = ModelPreset(
    key="vertex_gemini_36_flash_standard",
    display_name="Gemini 3.6 Flash · Vertex standard",
    provider_types=("vertex",),
    provider_model_ids=("gemini-3.6-flash",),
    api_dialect="vertex_generate_content",
    context_limit=1_048_576,
    output_limit=65_536,
    capabilities={
        "input.text": True,
        "input.image": True,
        "input.audio": True,
        "input.pdf": True,
        "output.text": True,
        "output.structured": True,
        # The model supports both features, but Pandary's current generateContent
        # adapter does not expose them yet. Endpoint capabilities describe the usable
        # model-plus-adapter surface, not the vendor model in isolation.
        "output.json_schema": False,
        "tools.native": False,
        "reasoning.levels": ["minimal", "low", "medium", "high"],
        "context.tokens": 1_048_576,
    },
    pricing={
        "schema": TOKEN_PRICING_SCHEMA,
        "currency": "USD",
        "unit_tokens": 1_000_000,
        "service_tier": "standard_on_demand",
        "input": 0.75,
        "cached_input": 0.075,
        "output": 3.75,
        "source_url": (
            "https://cloud.google.com/gemini-enterprise-agent-platform/generative-ai/pricing"
        ),
        "effective_date": "2026-08-13",
        "notes": (
            "Introductory Standard PayGo through 2026-12-31; output includes response "
            "and reasoning tokens."
        ),
    },
    rate_limits={
        "quota_mode": "dynamic_shared_quota",
        "retryable_status_codes": [408, 429, 500, 502, 503, 504],
        "honour_retry_after": True,
    },
    reasoning_mapping={
        "minimal": {"thinkingConfig": {"thinkingLevel": "MINIMAL"}},
        "fast": {"thinkingConfig": {"thinkingLevel": "LOW"}},
        "low": {"thinkingConfig": {"thinkingLevel": "LOW"}},
        "balanced": {"thinkingConfig": {"thinkingLevel": "MEDIUM"}},
        "medium": {"thinkingConfig": {"thinkingLevel": "MEDIUM"}},
        "careful": {"thinkingConfig": {"thinkingLevel": "HIGH"}},
        "deep": {"thinkingConfig": {"thinkingLevel": "HIGH"}},
        "high": {"thinkingConfig": {"thinkingLevel": "HIGH"}},
    },
    default_parameters={
        "pandary_media_policy": {
            "schema": "pandary.media-policy.v1",
            "image": {"intent": "high", "scope": "global"},
        }
    },
    evidence={
        "verified_at": "2026-08-04",
        "model_card": (
            "https://docs.cloud.google.com/gemini-enterprise-agent-platform/models/gemini/3-6-flash"
        ),
        "thinking": (
            "https://docs.cloud.google.com/gemini-enterprise-agent-platform/models/thinking"
        ),
        "pricing": "https://cloud.google.com/gemini-enterprise-agent-platform/generative-ai/pricing",
        "pricing_verified_at": "2026-08-22",
        "pandary_probe": {
            "modalities": ["text", "image"],
            "structured_output": True,
            "usage_metadata": True,
        },
    },
)


GEMINI_37_FLASH = ModelPreset(
    key="vertex_gemini_37_flash_standard",
    display_name="Gemini 3.7 Flash · Vertex standard",
    provider_types=("vertex",),
    provider_model_ids=("gemini-3.7-flash",),
    api_dialect="vertex_generate_content",
    context_limit=1_048_576,
    output_limit=65_536,
    capabilities={
        "input.text": True,
        "input.image": True,
        "input.audio": True,
        "input.pdf": True,
        "output.text": True,
        "output.structured": True,
        # The model supports both features, but Pandary's current generateContent
        # adapter does not expose them yet. Endpoint capabilities describe the usable
        # model-plus-adapter surface, not the vendor model in isolation.
        "output.json_schema": False,
        "tools.native": False,
        "reasoning.levels": ["low", "medium", "high"],
        "context.tokens": 1_048_576,
    },
    pricing={
        "schema": TOKEN_PRICING_SCHEMA,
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
    },
    rate_limits={
        "quota_mode": "dynamic_shared_quota",
        "retryable_status_codes": [408, 429, 500, 502, 503, 504],
        "honour_retry_after": True,
    },
    reasoning_mapping={
        "fast": {"thinkingConfig": {"thinkingLevel": "LOW"}},
        "low": {"thinkingConfig": {"thinkingLevel": "LOW"}},
        "balanced": {"thinkingConfig": {"thinkingLevel": "MEDIUM"}},
        "medium": {"thinkingConfig": {"thinkingLevel": "MEDIUM"}},
        "careful": {"thinkingConfig": {"thinkingLevel": "HIGH"}},
        "deep": {"thinkingConfig": {"thinkingLevel": "HIGH"}},
        "high": {"thinkingConfig": {"thinkingLevel": "HIGH"}},
    },
    default_parameters={
        "pandary_media_policy": {
            "schema": "pandary.media-policy.v1",
            "image": {"intent": "high", "scope": "global"},
        }
    },
    evidence={
        "verified_at": "2026-08-22",
        "model_card": (
            "https://docs.cloud.google.com/gemini-enterprise-agent-platform/models/gemini/3-7-flash"
        ),
        "thinking": (
            "https://docs.cloud.google.com/gemini-enterprise-agent-platform/models/thinking"
        ),
        "media_resolution": (
            "https://ai.google.dev/gemini-api/docs/generate-content/media-resolution"
        ),
        "pricing": "https://cloud.google.com/gemini-enterprise-agent-platform/generative-ai/pricing",
    },
)


MODEL_PRESETS = (GEMINI_37_FLASH, GEMINI_36_FLASH)


def matching_model_preset(provider_type: str, provider_model_id: str) -> ModelPreset | None:
    normalized = provider_model_id.strip().lower()
    return next(
        (
            preset
            for preset in MODEL_PRESETS
            if provider_type in preset.provider_types
            and normalized in {item.lower() for item in preset.provider_model_ids}
        ),
        None,
    )
