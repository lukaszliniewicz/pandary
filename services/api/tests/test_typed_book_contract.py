import uuid

from jsonschema import Draft202012Validator

from pandary.db.models import AttributeDefinition
from pandary.processing.attribute_contracts import (
    attribute_value_valid,
    snapshot_attribute_definitions,
)
from pandary.processing.prompts import catalogue_proposal_schema
from pandary.processing.proposals import normalize_model_proposal, proposal_output_fields


def _definition(key: str, value_type: str, schema: dict[str, object]) -> AttributeDefinition:
    return AttributeDefinition(
        id=uuid.uuid7(),
        workspace_id=uuid.uuid7(),
        stable_key=key,
        revision=2,
        display_name=key,
        value_type=value_type,
        value_schema=schema,
    )


def test_typed_attribute_schema_and_snapshot_isolation() -> None:
    identifier = _definition("isbn", "identifier", {})
    quantity = _definition("pages", "number", {"integer": True, "minimum": 1, "units": ["pages"]})
    definitions = snapshot_attribute_definitions([identifier, quantity])
    schema = catalogue_proposal_schema(attribute_definitions=definitions)
    validator = Draft202012Validator(schema)
    assert validator.is_valid(
        {
            "attributes": [
                {"key": "isbn", "value": "9780441478125"},
                {"key": "pages", "value": 300, "unit": "pages"},
            ]
        }
    )
    assert not validator.is_valid({"attributes": [{"key": "isbn", "value": {"isbn": "x"}}]})
    assert not validator.is_valid({"attributes": [{"key": "pages", "value": "300"}]})
    assert not validator.is_valid({"attributes": [{"key": "unknown", "value": "x"}]})
    assert not validator.is_valid({"attributes": [{"key": "pages", "value": 300, "unit": "kg"}]})
    quantity.value_schema["units"] = ["kg"]
    schema["properties"]["attributes"]["items"]["oneOf"][1]["properties"]["unit"]["enum"].append(
        "kg"
    )
    assert definitions[1]["value_schema"]["units"] == ["pages"]
    assert attribute_value_valid(definitions[1], 2, "pages")
    assert not attribute_value_valid(definitions[1], 2, "kg")


def test_book_proposal_preserves_partial_date_roles_and_valid_isbn() -> None:
    allowed = proposal_output_fields(
        task_keys=["visual_identification"],
        media_manifest=[{"mime_type": "image/jpeg"}],
        allow_items=False,
    )
    proposal = normalize_model_proposal(
        {
            "book": {
                "title": "The Left Hand of Darkness",
                "publication_date_text": "1969",
                "contributors": [
                    {"name": "A Reader", "role": "editor"},
                    {"name": "B Reader", "role": "translator"},
                ],
                "identifiers": [
                    {"scheme": "isbn_13", "value": "9780441478125"},
                    {"scheme": "isbn_13", "value": "9780441478126"},
                ],
            }
        },
        allowed_output_fields=allowed,
    )
    assert proposal.book is not None
    assert proposal.book.publication_date_text == "1969"
    assert [person.role for person in proposal.book.contributors] == ["editor", "translator"]
    assert [identifier.value for identifier in proposal.book.identifiers] == ["9780441478125"]
    assert any("book.identifiers[1] invalid" in issue for issue in proposal.issues)
    audio = catalogue_proposal_schema(
        allowed_output_fields=proposal_output_fields(
            task_keys=["transcription"],
            media_manifest=[{"mime_type": "audio/ogg"}],
            allow_items=False,
        ),
        media_manifest=[{"mime_type": "audio/ogg"}],
    )
    assert "book" not in audio["properties"]
