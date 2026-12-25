from dataclasses import dataclass
from typing import Any, Literal


@dataclass(frozen=True, slots=True)
class CapabilitySpec:
    key: str
    display_name: str
    category: Literal["input", "output", "tools", "reasoning", "embedding", "limits"]
    value_type: Literal["boolean", "string_list", "integer"]
    description: str


CAPABILITY_CATALOGUE = (
    CapabilitySpec("input.text", "Text input", "input", "boolean", "Accepts text prompts."),
    CapabilitySpec("input.image", "Image input", "input", "boolean", "Accepts image content."),
    CapabilitySpec("input.audio", "Audio input", "input", "boolean", "Accepts audio content."),
    CapabilitySpec("input.pdf", "PDF input", "input", "boolean", "Accepts PDF documents."),
    CapabilitySpec(
        "output.text", "Text output", "output", "boolean", "Returns natural-language text."
    ),
    CapabilitySpec(
        "output.structured",
        "Structured output",
        "output",
        "boolean",
        "Can reliably return application-validated structured data.",
    ),
    CapabilitySpec(
        "output.json_schema",
        "Native JSON Schema",
        "output",
        "boolean",
        "Supports provider-enforced JSON Schema output.",
    ),
    CapabilitySpec(
        "tools.native",
        "Native tool calling",
        "tools",
        "boolean",
        "Can request typed application tools during an invocation.",
    ),
    CapabilitySpec(
        "reasoning.levels",
        "Reasoning levels",
        "reasoning",
        "string_list",
        "Named reasoning presets accepted by the endpoint.",
    ),
    CapabilitySpec(
        "reasoning.budget",
        "Reasoning budget",
        "reasoning",
        "boolean",
        "Accepts a numeric reasoning or thinking budget.",
    ),
    CapabilitySpec("embedding.text", "Text embeddings", "embedding", "boolean", "Embeds text."),
    CapabilitySpec("embedding.image", "Image embeddings", "embedding", "boolean", "Embeds images."),
    CapabilitySpec(
        "transcription.timestamps",
        "Transcription timestamps",
        "output",
        "boolean",
        "Can emit time-aligned transcription segments.",
    ),
    CapabilitySpec(
        "context.tokens",
        "Context limit",
        "limits",
        "integer",
        "Maximum declared input context in tokens.",
    ),
)

CAPABILITIES_BY_KEY = {spec.key: spec for spec in CAPABILITY_CATALOGUE}


class InvalidCapability(ValueError):
    pass


def validate_capability(key: str, value: Any) -> None:
    spec = CAPABILITIES_BY_KEY.get(key)
    if spec is None:
        raise InvalidCapability(f"Unknown capability: {key}")
    if spec.value_type == "boolean" and not isinstance(value, bool):
        raise InvalidCapability(f"{key} must be a boolean")
    if spec.value_type == "integer" and (
        not isinstance(value, int) or isinstance(value, bool) or value <= 0
    ):
        raise InvalidCapability(f"{key} must be a positive integer")
    if spec.value_type == "string_list" and (
        not isinstance(value, list)
        or not value
        or not all(isinstance(item, str) and item.strip() for item in value)
    ):
        raise InvalidCapability(f"{key} must be a non-empty string list")


def effective_capability(
    *,
    declared: Any,
    observed: Any,
    test_status: str,
    administrator_override: bool,
) -> Any:
    if administrator_override or observed is None or test_status not in {"passed", "failed"}:
        return declared
    if test_status == "failed":
        return False if isinstance(declared, bool) else observed
    return observed


def requirement_failures(capabilities: dict[str, Any], requirements: dict[str, Any]) -> list[str]:
    failures: list[str] = []
    all_of = requirements.get("all_of", {})
    if isinstance(all_of, dict):
        for key, expected in all_of.items():
            if not _matches(capabilities.get(key), expected):
                failures.append(f"Requires {key}={expected!r}")
    any_of = requirements.get("any_of", [])
    if isinstance(any_of, list) and any_of:
        alternatives = [
            option
            for option in any_of
            if isinstance(option, dict)
            and all(_matches(capabilities.get(key), expected) for key, expected in option.items())
        ]
        if not alternatives:
            failures.append("Requires one capability alternative from any_of")
    return failures


def merge_requirements(requirements: list[dict[str, Any]]) -> dict[str, Any]:
    merged_all: dict[str, Any] = {}
    merged_any: list[object] = []
    for requirement in requirements:
        all_of = requirement.get("all_of", {})
        if isinstance(all_of, dict):
            for key, expected in all_of.items():
                existing = merged_all.get(key)
                if existing is not None and existing != expected:
                    raise InvalidCapability(f"Conflicting requirements for {key}")
                merged_all[key] = expected
        any_of = requirement.get("any_of", [])
        if isinstance(any_of, list):
            merged_any.extend(any_of)
    result: dict[str, Any] = {"all_of": merged_all}
    if merged_any:
        result["any_of"] = merged_any
    return result


def _matches(actual: Any, expected: Any) -> bool:
    if isinstance(expected, dict):
        if "minimum" in expected:
            minimum = expected["minimum"]
            return (
                isinstance(actual, int | float)
                and not isinstance(actual, bool)
                and actual >= minimum
            )
        if "contains" in expected:
            return isinstance(actual, list) and expected["contains"] in actual
        if "contains_any" in expected:
            values = expected["contains_any"]
            return (
                isinstance(actual, list)
                and isinstance(values, list)
                and any(value in actual for value in values)
            )
        return False
    return bool(actual == expected)
