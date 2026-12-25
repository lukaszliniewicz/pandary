"""Strict, provider-specific image-input policy controls.

The persisted envelope deliberately describes user intent rather than a vendor request
field.  It is compiled at the endpoint boundary and the control envelope is never
included in an upstream request.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Literal, cast

MEDIA_POLICY_PARAMETER = "pandary_media_policy"
"""Reserved ``default_parameters`` key for the public persisted policy envelope."""

_COMPILED_MEDIA_POLICY_PARAMETER = "_pandary_compiled_media_policy"
"""Private invocation metadata. It is never accepted from or sent to a provider."""

_MEDIA_POLICY_CONTROL_PARAMETERS = frozenset(
    (MEDIA_POLICY_PARAMETER, _COMPILED_MEDIA_POLICY_PARAMETER)
)

MEDIA_POLICY_SCHEMA = "pandary.media-policy.v1"
_COMPILED_MEDIA_POLICY_SCHEMA = "pandary.compiled-media-policy.v1"

ImageIntent = Literal["native", "low", "balanced", "high"]
ImageScope = Literal["global", "per_part", "provider_native"]
ImagePolicySurface = Literal["request", "runtime", "native"]
ImagePolicyDescriptorScope = Literal["global", "per_part", "provider_native"]
CompiledMediaKind = Literal["vertex_media_resolution", "openai_detail"]

_IMAGE_INTENTS = frozenset(("native", "low", "balanced", "high"))
_IMAGE_SCOPES = frozenset(("global", "per_part", "provider_native"))

# These are the complete exact model ids for which this repository has a current,
# reviewed Vertex policy.  Do not turn this into a broad ``gemini-*`` prefix: Gemini
# families use materially different image tokenization contracts.
_VERTEX_GEMINI_MEDIA_POLICY_MODELS = frozenset(("gemini-3.6-flash", "gemini-3.7-flash"))

_VERTEX_GEMINI_MEDIA_POLICY_EXPLANATIONS = {
    "gemini-3.6-flash": (
        "Vertex Gemini 3.6 Flash sends one GenerateContent media-resolution "
        "setting for the whole request: low, balanced, or high. High is the "
        "maintained preset; native leaves the provider default unchanged."
    ),
    "gemini-3.7-flash": (
        "Vertex Gemini 3.7 Flash sends one GenerateContent media-resolution "
        "setting for the whole request: low, balanced, or high. High is the "
        "maintained preset; native leaves the provider default unchanged."
    ),
}

# ``provider_type == openai`` is Pandary's direct official OpenAI connection profile;
# openai-compatible services, OpenCode Go, LM Studio, and llama.cpp are deliberately
# excluded even when their request envelopes look similar.
_OPENAI_VISION_MODEL_IDS = frozenset(
    (
        "gpt-4.1",
        "gpt-4.1-mini",
        "gpt-4.1-nano",
        "gpt-4o",
        "gpt-4o-mini",
        "gpt-5",
        "gpt-5-mini",
        "gpt-5-nano",
        "o3",
        "o4-mini",
    )
)

_COMPATIBILITY_PROFILES = frozenset(("xiaomi_mimo", "minimax"))
_MINIMAX_M3_MODEL_ID = "minimax-m3"


class MediaPolicyValidationError(ValueError):
    """A policy is malformed or unsupported by the exact endpoint contract."""


def connection_compatibility_profile(
    provider_type: str,
    transport_settings: Mapping[str, object] | None,
) -> str | None:
    """Return the bounded compatibility marker from a validated connection.

    Legacy rows are untrusted input at this boundary.  An invalid profile therefore
    fails closed instead of gaining a request-level adapter by virtue of a model ID.
    """

    profile = transport_settings.get("compatibility_profile") if transport_settings else None
    if (
        provider_type == "openai_compatible"
        and isinstance(profile, str)
        and profile in _COMPATIBILITY_PROFILES
    ):
        return profile
    return None


@dataclass(frozen=True, slots=True)
class ImagePolicyDescriptor:
    """A UI-safe description of the exact image-control contract for one endpoint.

    This is deliberately computed from provider type, API dialect, and exact model
    identity.  It is not a claim that a similarly named endpoint accepts the same
    upstream parameter.
    """

    allowed_intents: tuple[ImageIntent, ...]
    default_intent: ImageIntent
    current_intent: ImageIntent
    scope: ImagePolicyDescriptorScope
    surface: ImagePolicySurface
    explanation: str

    def as_json(self) -> dict[str, object]:
        return {
            "allowed_intents": list(self.allowed_intents),
            "default_intent": self.default_intent,
            "current_intent": self.current_intent,
            "scope": self.scope,
            "surface": self.surface,
            "explanation": self.explanation,
        }


def _media_policy_control_name(key: object) -> str:
    """Normalize only reserved policy-control names, never provider parameters."""

    return re.sub(r"[^a-z0-9]", "", str(key).casefold())


_NORMALIZED_MEDIA_POLICY_CONTROL_PARAMETERS = frozenset(
    _media_policy_control_name(key) for key in _MEDIA_POLICY_CONTROL_PARAMETERS
)


def media_policy_control_aliases(parameters: dict[str, object]) -> tuple[str, ...]:
    """Return non-canonical spellings of either public or private policy control."""

    return tuple(
        str(key)
        for key in parameters
        if _media_policy_control_name(key) in _NORMALIZED_MEDIA_POLICY_CONTROL_PARAMETERS
        and key not in _MEDIA_POLICY_CONTROL_PARAMETERS
    )


def reject_media_policy_control_aliases(parameters: dict[str, object]) -> None:
    """Reject persisted aliases instead of silently treating them as provider options."""

    aliases = media_policy_control_aliases(parameters)
    if aliases:
        raise MediaPolicyValidationError(
            "Pandary media-policy controls must use their exact canonical key; "
            "aliases are not accepted: " + ", ".join(sorted(aliases))
        )


@dataclass(frozen=True, slots=True)
class CompiledImageMediaPolicy:
    """Provider-exact image policy held only in an in-process invocation request."""

    provider_type: str
    kind: CompiledMediaKind
    value: str

    def as_parameters(self) -> dict[str, str]:
        return {
            "schema": _COMPILED_MEDIA_POLICY_SCHEMA,
            "provider_type": self.provider_type,
            "kind": self.kind,
            "value": self.value,
        }


def validate_media_policy(
    *,
    provider_type: str,
    api_dialect: str,
    provider_model_id: str | None,
    parameters: dict[str, object],
    compatibility_profile: str | None = None,
) -> CompiledImageMediaPolicy | None:
    """Validate and compile an endpoint's persisted image policy.

    A missing envelope preserves legacy/native behaviour.  A native policy is also a
    deliberate no-op, which lets unsupported connection profiles store a clear
    explicit choice without guessing a vendor-specific request knob.
    """

    reject_media_policy_control_aliases(parameters)
    raw = parameters.get(MEDIA_POLICY_PARAMETER)
    if raw is None:
        return None
    schema, intent, scope = _parse_policy(raw)
    del schema  # Parsing verifies the exact version before any provider dispatch.
    if intent == "native":
        return None

    if provider_model_id is None:
        raise MediaPolicyValidationError(
            "A non-native media policy requires an exact provider model id"
        )
    normalized_model_id = provider_model_id.strip().casefold()
    if (
        provider_type == "vertex"
        and api_dialect == "vertex_generate_content"
        and normalized_model_id in _VERTEX_GEMINI_MEDIA_POLICY_MODELS
    ):
        if scope != "global":
            raise MediaPolicyValidationError(
                "Vertex Gemini image policy currently supports only global scope"
            )
        level = {
            "low": "MEDIA_RESOLUTION_LOW",
            "balanced": "MEDIA_RESOLUTION_MEDIUM",
            "high": "MEDIA_RESOLUTION_HIGH",
        }[intent]
        return CompiledImageMediaPolicy(
            provider_type="vertex",
            kind="vertex_media_resolution",
            value=level,
        )

    if (
        provider_type == "openai"
        and api_dialect in {"openai_chat", "openai_responses"}
        and _is_official_openai_vision_model(normalized_model_id)
    ):
        if intent == "balanced":
            raise MediaPolicyValidationError(
                "Official OpenAI image detail supports low or high; use native for automatic detail"
            )
        if scope != "per_part":
            raise MediaPolicyValidationError(
                "Official OpenAI image detail is applied to each image part"
            )
        return CompiledImageMediaPolicy(
            provider_type="openai",
            kind="openai_detail",
            value=intent,
        )

    if (
        provider_type == "openai_compatible"
        and compatibility_profile == "minimax"
        and api_dialect == "openai_chat"
        and normalized_model_id == _MINIMAX_M3_MODEL_ID
    ):
        if scope != "per_part":
            raise MediaPolicyValidationError(
                "MiniMax M3 image detail is applied to each image part"
            )
        return CompiledImageMediaPolicy(
            # MiniMax M3 uses the Chat Completions image_url.detail shape. This
            # internal adapter marker selects the existing safe serializer only;
            # the profile itself is never present in the upstream request.
            provider_type="openai",
            kind="openai_detail",
            value={"low": "low", "balanced": "default", "high": "high"}[intent],
        )

    raise MediaPolicyValidationError(
        "This provider/model endpoint has no documented non-native image policy; use native"
    )


def image_policy_descriptor(
    *,
    provider_type: str,
    api_dialect: str,
    provider_model_id: str | None,
    default_parameters: dict[str, object] | None = None,
    compatibility_profile: str | None = None,
) -> ImagePolicyDescriptor:
    """Describe the supported image-quality choice for one exact endpoint.

    The descriptor is the only source of UI support rules.  Unknown, custom, and
    OpenAI-compatible endpoints fail closed to their provider-native behaviour;
    Pandary never infers a request parameter from a familiar model name.
    """

    normalized_model_id = (provider_model_id or "").strip().casefold()
    parameters = default_parameters or {}
    if (
        provider_type == "vertex"
        and api_dialect == "vertex_generate_content"
        and normalized_model_id in _VERTEX_GEMINI_MEDIA_POLICY_MODELS
    ):
        return ImagePolicyDescriptor(
            allowed_intents=("native", "low", "balanced", "high"),
            default_intent="high",
            current_intent=_configured_intent(
                parameters,
                fallback="high",
                allowed_intents=("native", "low", "balanced", "high"),
                scope="global",
            ),
            scope="global",
            surface="request",
            explanation=_VERTEX_GEMINI_MEDIA_POLICY_EXPLANATIONS[normalized_model_id],
        )
    if (
        provider_type == "openai"
        and api_dialect in {"openai_chat", "openai_responses"}
        and _is_official_openai_vision_model(normalized_model_id)
    ):
        return ImagePolicyDescriptor(
            allowed_intents=("native", "low", "high"),
            default_intent="native",
            current_intent=_configured_intent(
                parameters,
                fallback="native",
                allowed_intents=("native", "low", "high"),
                scope="per_part",
            ),
            scope="per_part",
            surface="request",
            explanation=(
                "Direct OpenAI applies detail to each image part. Low costs less; high "
                "asks for more visual detail; Auto/provider default omits the detail field."
            ),
        )
    if (
        provider_type == "openai_compatible"
        and compatibility_profile == "minimax"
        and api_dialect == "openai_chat"
        and normalized_model_id == _MINIMAX_M3_MODEL_ID
    ):
        return ImagePolicyDescriptor(
            allowed_intents=("native", "low", "balanced", "high"),
            default_intent="native",
            current_intent=_configured_intent(
                parameters,
                fallback="native",
                allowed_intents=("native", "low", "balanced", "high"),
                scope="per_part",
            ),
            scope="per_part",
            surface="request",
            explanation=(
                "MiniMax M3 applies detail to each image part: low costs less, balanced "
                "sends MiniMax's default detail value, and high asks for more visual detail. "
                "Auto/provider default omits the detail field."
            ),
        )

    surface: ImagePolicySurface = "native"
    explanation = "Pandary does not send an image-detail request parameter for this endpoint."
    if provider_type == "llama_cpp":
        surface = "runtime"
        explanation = (
            "llama.cpp image budgets are server runtime settings, not a portable request "
            "field. Configure --image-min-tokens and --image-max-tokens on the server. "
            "Gemma 4 max_soft_tokens values (70, 140, 280 default, 560, or 1,120) and "
            "Qwen vision pixel/token limits also belong to the selected model server."
        )
    elif provider_type == "lm_studio":
        explanation = (
            "LM Studio image handling is provider-native. Pandary discovers the model "
            "catalogue but does not assume an OpenAI detail field is supported."
        )
    elif provider_type in {"openai_compatible", "opencode_go"}:
        explanation = (
            "This OpenAI-compatible transport keeps image handling provider-native. "
            "Pandary will not send undocumented detail or token controls."
        )
    elif provider_type == "vertex":
        explanation = (
            "This Vertex model family has no reviewed Pandary image-resolution mapping. "
            "Pandary leaves the provider-native behaviour unchanged."
        )
    return ImagePolicyDescriptor(
        allowed_intents=("native",),
        default_intent="native",
        current_intent="native",
        scope="provider_native",
        surface=surface,
        explanation=explanation,
    )


def extract_compiled_media_policy(
    parameters: dict[str, object],
) -> CompiledImageMediaPolicy | None:
    """Read private compiled metadata defensively without trusting arbitrary JSON."""

    raw = parameters.get(_COMPILED_MEDIA_POLICY_PARAMETER)
    if raw is None:
        return None
    if not isinstance(raw, dict) or set(raw) != {"schema", "provider_type", "kind", "value"}:
        raise MediaPolicyValidationError("The compiled media policy is invalid")
    schema = raw.get("schema")
    provider_type = raw.get("provider_type")
    kind = raw.get("kind")
    value = raw.get("value")
    if (
        schema != _COMPILED_MEDIA_POLICY_SCHEMA
        or not isinstance(provider_type, str)
        or kind not in {"vertex_media_resolution", "openai_detail"}
        or not isinstance(value, str)
    ):
        raise MediaPolicyValidationError("The compiled media policy is invalid")
    if kind == "vertex_media_resolution" and (
        provider_type != "vertex"
        or value not in {"MEDIA_RESOLUTION_LOW", "MEDIA_RESOLUTION_MEDIUM", "MEDIA_RESOLUTION_HIGH"}
    ):
        raise MediaPolicyValidationError("The compiled media policy is invalid")
    if kind == "openai_detail" and (
        provider_type != "openai" or value not in {"low", "default", "high"}
    ):
        raise MediaPolicyValidationError("The compiled media policy is invalid")
    return CompiledImageMediaPolicy(
        provider_type=provider_type,
        kind=cast(CompiledMediaKind, kind),
        value=value,
    )


def strip_media_policy_control(parameters: dict[str, object]) -> dict[str, object]:
    """Return provider parameters without canonical or alias policy metadata."""

    return {
        str(key): value
        for key, value in parameters.items()
        if _media_policy_control_name(key) not in _NORMALIZED_MEDIA_POLICY_CONTROL_PARAMETERS
    }


def compiled_media_policy_parameter() -> str:
    """Expose the private key only to invocation assembly within this package."""

    return _COMPILED_MEDIA_POLICY_PARAMETER


def _parse_policy(raw: object) -> tuple[str, ImageIntent, ImageScope]:
    if not isinstance(raw, dict) or set(raw) != {"schema", "image"}:
        raise MediaPolicyValidationError(
            f"{MEDIA_POLICY_PARAMETER} must contain only schema and image"
        )
    schema = raw.get("schema")
    image = raw.get("image")
    if schema != MEDIA_POLICY_SCHEMA:
        raise MediaPolicyValidationError(
            f"{MEDIA_POLICY_PARAMETER}.schema must be {MEDIA_POLICY_SCHEMA!r}"
        )
    if not isinstance(image, dict) or set(image) != {"intent", "scope"}:
        raise MediaPolicyValidationError(
            f"{MEDIA_POLICY_PARAMETER}.image must contain only intent and scope"
        )
    intent = image.get("intent")
    scope = image.get("scope")
    if not isinstance(intent, str) or intent not in _IMAGE_INTENTS:
        raise MediaPolicyValidationError(
            f"{MEDIA_POLICY_PARAMETER}.image.intent must be native, low, balanced, or high"
        )
    if not isinstance(scope, str) or scope not in _IMAGE_SCOPES:
        raise MediaPolicyValidationError(
            f"{MEDIA_POLICY_PARAMETER}.image.scope must be global, per_part, or provider_native"
        )
    return schema, cast(ImageIntent, intent), cast(ImageScope, scope)


def _configured_intent(
    parameters: dict[str, object],
    *,
    fallback: ImageIntent,
    allowed_intents: tuple[ImageIntent, ...],
    scope: ImageScope,
) -> ImageIntent:
    """Read an already-persisted policy for display without trusting malformed JSON.

    Creation and successor saves still use ``validate_media_policy`` and reject bad
    values.  A legacy corrupt row must not make the settings view offer an invented
    vendor control, so it renders the documented default instead.
    """

    raw = parameters.get(MEDIA_POLICY_PARAMETER)
    if raw is None:
        return fallback
    try:
        _, intent, configured_scope = _parse_policy(raw)
    except MediaPolicyValidationError:
        return fallback
    return intent if intent in allowed_intents and configured_scope == scope else fallback


def _is_official_openai_vision_model(provider_model_id: str) -> bool:
    if provider_model_id in _OPENAI_VISION_MODEL_IDS:
        return True
    for model_id in _OPENAI_VISION_MODEL_IDS:
        snapshot = provider_model_id.removeprefix(f"{model_id}-")
        if snapshot != provider_model_id and len(snapshot) == 10:
            year, month, day = snapshot.split("-", maxsplit=2)
            if year.isdigit() and month.isdigit() and day.isdigit():
                return True
    return False
