import pytest
from pydantic import ValidationError

from pandary.api.tool_settings import ToolConnectionCreate, ToolPolicyCreate
from pandary.tools.external import ToolConnectionConfig, _bearer


@pytest.mark.parametrize(
    ("credentials", "expected"),
    [
        (
            {"api_key": "  primary-key  ", "google_books_api_key": "alias-key"},
            {"Authorization": "Bearer primary-key"},
        ),
        (
            {"api_key": "", "google_books_api_key": "  legacy-key  "},
            {"Authorization": "Bearer legacy-key"},
        ),
        ({"google_books_api_key": "legacy-key"}, {"Authorization": "Bearer legacy-key"}),
        ({"api_key": "   ", "google_books_api_key": "legacy-key"}, {}),
        ({"api_key": 7, "google_books_api_key": "legacy-key"}, {}),
        ({"google_books_api_key": 7}, {}),
        ({}, {}),
    ],
    ids=[
        "api-key-precedence-and-trimming",
        "empty-api-key-falls-back-to-alias",
        "legacy-alias",
        "blank-selected-api-key",
        "non-string-api-key",
        "non-string-alias",
        "missing-key",
    ],
)
def test_bearer_uses_trimmed_supported_credentials(
    credentials: dict[str, object], expected: dict[str, str]
) -> None:
    config = ToolConnectionConfig(
        adapter_type="jina_search",
        endpoint="https://s.jina.ai",
        credentials=credentials,
        options={},
    )

    assert _bearer(config) == expected


@pytest.mark.parametrize("display_name", ["", " \t\n"])
def test_tool_connection_rejects_blank_display_names(display_name: str) -> None:
    with pytest.raises(ValidationError):
        ToolConnectionCreate(
            adapter_type="google_books",
            display_name=display_name,
            credentials={"api_key": "fake-google-books-key-for-test-only"},
        )


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("stable_key", ""),
        ("stable_key", " \t\n"),
        ("display_name", ""),
        ("display_name", " \t\n"),
    ],
)
def test_tool_policy_rejects_blank_identity_fields(field: str, value: str) -> None:
    payload: dict[str, object] = {
        "stable_key": "valid-key",
        "display_name": "Valid policy",
        "grants": [],
    }
    payload[field] = value

    with pytest.raises(ValidationError):
        ToolPolicyCreate(**payload)


def test_tool_settings_accept_padded_valid_identities_unchanged() -> None:
    connection = ToolConnectionCreate(
        adapter_type="google_books",
        display_name="  Google Books  ",
        credentials={"api_key": "fake-google-books-key-for-test-only"},
    )
    policy = ToolPolicyCreate(
        stable_key="  Book Research  ",
        display_name="  Book research policy  ",
        grants=[],
    )

    assert connection.display_name == "  Google Books  "
    assert policy.stable_key == "  Book Research  "
    assert policy.display_name == "  Book research policy  "
