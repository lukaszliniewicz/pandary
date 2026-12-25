"""Cell normalisation and conversion of CSV text into stored property values."""

from __future__ import annotations

import math
import re
import unicodedata
import uuid
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal, InvalidOperation
from typing import Protocol

from pandary.db.models import AttributeDefinition
from pandary.domain.attributes import (
    MAX_PROPERTY_TEXT_BYTES,
    TEXT_TOO_LONG_MESSAGE,
    attribute_text_too_long,
    default_unit,
    validate_attribute_value,
)
from pandary.domain.commands import CommandError
from pandary.domain.tags import normalized_tag_name
from pandary.domain.valuations import is_valuation_value_schema
from pandary.imports.workspace import PropertyInfo
from pandary.processing.attribute_contracts import (
    AttributeValueValidationContext,
    prepare_attribute_value_validation,
)

GUARDED_PREFIXES = frozenset("=+-@" + "\uff1d\uff0b\uff0d\uff20" + "\t\r\n")
MAX_TAG_LENGTH = 160
MAX_COLLECTION_LENGTH = 240
MAX_WHOLE_NUMBER_DIGITS = 30
MAX_DECIMAL_NUMBER_DIGITS = 1_000
MAX_DECIMAL_INTEGER_DIGITS = 309
QUOTED_CELL_LIMIT = 80
SUPPORTED_VALUE_TYPES = frozenset({"number", "boolean", "date", "text", "identifier", "enum"})

_NUMBER_POINT = re.compile(r"^[+-]?(?:\d+(?:\.\d+)?|\.\d+)$")
_NUMBER_COMMA = re.compile(r"^[+-]?(?:\d+(?:,\d+)?|,\d+)$")
_DATE_ISO = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_DATE_DOTTED = re.compile(r"^\d{2}\.\d{2}\.\d{4}$")
_PRICE_AMOUNT = re.compile(r"^(?:0|[1-9][0-9]*)(?:\.[0-9]+)?$")


class PropertyLike(Protocol):
    @property
    def stable_key(self) -> str: ...

    @property
    def value_type(self) -> str: ...

    @property
    def value_schema(self) -> dict[str, object]: ...


@dataclass(frozen=True, slots=True)
class ConversionIssue:
    target: str
    message: str


@dataclass(frozen=True, slots=True)
class ConversionResult:
    value: object | None = None
    unit: str | None = None
    issues: tuple[ConversionIssue, ...] = ()


@dataclass(frozen=True, slots=True)
class PreparedProperty:
    definition: PropertyInfo
    orm: AttributeDefinition
    validation: AttributeValueValidationContext


def quote_cell(value: str, *, limit: int = QUOTED_CELL_LIMIT) -> str:
    """Quote a cell for a message, trimming long contents to the shared limit."""

    clipped = value if len(value) <= limit else f"{value[:limit]}…"
    return f"“{clipped}”"


def normalize_cell(raw: str) -> str:
    """Trim a cell and undo the spreadsheet formula guard our export adds."""

    value = raw.strip()
    if len(value) > 1 and value[0] == "'" and value[1] in GUARDED_PREFIXES:
        value = value[1:]
    return value


def split_list_cell(value: str) -> list[str]:
    """Split a semicolon-separated cell, dropping empty pieces."""

    return [piece.strip() for piece in value.split(";") if piece.strip()]


def split_path_cell(value: str) -> list[str]:
    """Split a place or category path on ``>``, keeping display spellings."""

    return [piece.strip() for piece in value.split(">")]


def split_tags_cell(value: str) -> list[str]:
    return [piece.strip() for piece in value.split(";") if piece.strip()]


def collapse_whitespace(value: str) -> str:
    return " ".join(unicodedata.normalize("NFC", value).strip().split())


def name_key(value: str) -> str:
    return collapse_whitespace(value).casefold()


def validate_tag_name(value: str) -> str | None:
    display = value.strip()
    normalized = normalized_tag_name(display)
    if not normalized or len(display) > MAX_TAG_LENGTH or len(normalized) > MAX_TAG_LENGTH:
        return None
    return normalized


def validate_collection_name(value: str) -> tuple[str, str] | None:
    display = collapse_whitespace(value)
    normalized = display.casefold()
    # Lower case can be longer: one ß becomes two letters.
    if not display or max(len(display), len(normalized)) > MAX_COLLECTION_LENGTH:
        return None
    return display, normalized


def _number_decimal(raw: str, *, decimal_comma: bool) -> Decimal:
    text = raw.strip()
    if decimal_comma:
        if "." in text or not _NUMBER_COMMA.fullmatch(text):
            raise ValueError(
                f"{quote_cell(raw)} is not a number. Use digits with a comma as the decimal mark, "
                "without thousands separators."
            )
        normalized = text.replace(",", ".")
    else:
        if "," in text or not _NUMBER_POINT.fullmatch(text):
            raise ValueError(
                f"{quote_cell(raw)} is not a number. Use digits with a full stop as the decimal "
                "mark, without thousands separators."
            )
        normalized = text
    try:
        value = Decimal(normalized)
    except InvalidOperation as error:
        raise ValueError(f"{quote_cell(raw)} is not a number.") from error
    if not value.is_finite():
        raise ValueError(f"{quote_cell(raw)} is not a number.")
    return value


def _parse_date(raw: str) -> str:
    text = raw.strip()
    if _DATE_ISO.fullmatch(text):
        try:
            parsed = date.fromisoformat(text)
        except ValueError as error:
            raise ValueError(
                f"{quote_cell(raw)} is not a date. Use 2026-12-22 or 22.12.2026."
            ) from error
        return parsed.isoformat()
    if _DATE_DOTTED.fullmatch(text):
        day_text, month_text, year_text = text.split(".")
        try:
            parsed = date(int(year_text), int(month_text), int(day_text))
        except ValueError as error:
            raise ValueError(
                f"{quote_cell(raw)} is not a date. Use 2026-12-22 or 22.12.2026."
            ) from error
        return parsed.isoformat()
    raise ValueError(f"{quote_cell(raw)} is not a date. Use 2026-12-22 or 22.12.2026.")


def _parse_boolean(raw: str) -> bool:
    lowered = raw.strip().casefold()
    if lowered in {"yes", "true", "1"}:
        return True
    if lowered in {"no", "false", "0"}:
        return False
    raise ValueError(f"{quote_cell(raw)} is not a yes or no value. Use yes/no, true/false or 1/0.")


def _validation_message(definition: PropertyInfo, raw: str, value: object, unit: str | None) -> str:
    schema = definition.value_schema
    quoted = quote_cell(raw)
    if definition.value_type == "number":
        hints: list[str] = []
        units = schema.get("units")
        if isinstance(units, list) and unit is not None and unit not in units:
            hints.append(f"Use one of the units: {', '.join(str(item) for item in units)}.")
        if schema.get("integer") is True:
            hints.append("Use a whole number.")
        minimum = schema.get("minimum")
        maximum = schema.get("maximum")
        if minimum is not None and maximum is not None:
            hints.append(f"Use a number between {minimum} and {maximum}.")
        elif minimum is not None:
            hints.append(f"Use a number of at least {minimum}.")
        elif maximum is not None:
            hints.append(f"Use a number of at most {maximum}.")
        if not hints:
            hints.append("Use a finite number.")
        return (
            f"{quoted} is not accepted for {quote_cell(definition.display_name)}. {' '.join(hints)}"
        )
    if definition.value_type == "date":
        return f"{quoted} is not a date. Use 2026-12-22 or 22.12.2026."
    if definition.value_type == "enum":
        options = schema.get("enum")
        if isinstance(options, list) and options:
            return (
                f"{quoted} is not an allowed value for {quote_cell(definition.display_name)}. "
                f"Use one of: {', '.join(str(item) for item in options)}."
            )
        return f"{quoted} is not an allowed value for {quote_cell(definition.display_name)}."
    return f"{quoted} is not accepted for {quote_cell(definition.display_name)}."


def _orm_definition(definition: PropertyInfo) -> AttributeDefinition:
    return AttributeDefinition(
        id=definition.id,
        workspace_id=uuid.UUID(int=0),
        stable_key=definition.stable_key,
        revision=definition.revision,
        display_name=definition.display_name,
        value_type=definition.value_type,
        value_schema=definition.value_schema,
        facetable=False,
        searchable=True,
        display_priority=0,
        search_weight=Decimal("1.0"),
        active_from=datetime.now(UTC),
        is_system=False,
    )


def prepare_property(definition: PropertyInfo) -> PreparedProperty:
    orm = _orm_definition(definition)
    return PreparedProperty(
        definition=definition,
        orm=orm,
        validation=prepare_attribute_value_validation(orm),
    )


def _validate(prepared: PreparedProperty, value: object, unit: str | None) -> str | None:
    try:
        validate_attribute_value(
            prepared.orm,
            value,
            unit=unit,
            prepared=prepared.validation,
        )
    except CommandError:
        return f"invalid:{prepared.definition.value_type}"
    return None


def _too_many_digits_message(cell: str) -> str:
    return f"{quote_cell(cell)} has more digits than Pandary can store exactly."


def _convert_number(
    prepared: PreparedProperty,
    cell: str,
    unit_cell: str,
    *,
    decimal_comma: bool,
) -> ConversionResult:
    definition = prepared.definition
    text = cell.strip()
    pattern = _NUMBER_COMMA if decimal_comma else _NUMBER_POINT
    separator = "," if decimal_comma else "."
    if pattern.fullmatch(text) is not None:
        unsigned = text[1:] if text[:1] in "+-" else text
        if separator not in unsigned:
            if len(unsigned) > MAX_WHOLE_NUMBER_DIGITS:
                return ConversionResult(
                    issues=(ConversionIssue("property", _too_many_digits_message(cell)),)
                )
            try:
                amount = _number_decimal(cell, decimal_comma=decimal_comma)
            except ValueError as error:
                return ConversionResult(issues=(ConversionIssue("property", str(error)),))
            value: int | float = int(amount)
        else:
            integer_part = unsigned.split(separator, 1)[0]
            if (
                len(unsigned) > MAX_DECIMAL_NUMBER_DIGITS
                or len(integer_part) > MAX_DECIMAL_INTEGER_DIGITS
            ):
                return ConversionResult(
                    issues=(ConversionIssue("property", _too_many_digits_message(cell)),)
                )
            try:
                amount = _number_decimal(cell, decimal_comma=decimal_comma)
            except ValueError as error:
                return ConversionResult(issues=(ConversionIssue("property", str(error)),))
            if amount == amount.to_integral_value():
                value = int(amount)
                if len(str(abs(value))) > MAX_WHOLE_NUMBER_DIGITS:
                    return ConversionResult(
                        issues=(ConversionIssue("property", _too_many_digits_message(cell)),)
                    )
            else:
                try:
                    value = float(amount)
                except OverflowError, ValueError:
                    return ConversionResult(
                        issues=(ConversionIssue("property", _too_many_digits_message(cell)),)
                    )
                if not math.isfinite(value) or Decimal(repr(value)) != amount:
                    return ConversionResult(
                        issues=(ConversionIssue("property", _too_many_digits_message(cell)),)
                    )
    else:
        try:
            _number_decimal(cell, decimal_comma=decimal_comma)
        except ValueError as error:
            return ConversionResult(issues=(ConversionIssue("property", str(error)),))
        return ConversionResult(
            issues=(
                ConversionIssue(
                    "property",
                    f"{quote_cell(cell)} is not a number.",
                ),
            )
        )

    unit = unit_cell.strip() or None
    if unit is not None and len(unit) > 40:
        return ConversionResult(
            issues=(
                ConversionIssue(
                    "unit", f"{quote_cell(unit)} is too long for a unit; use at most 40 characters."
                ),
            )
        )
    resolved_unit = default_unit(prepared.orm, unit)
    if _validate(prepared, value, resolved_unit) is not None:
        message = _validation_message(definition, cell, value, resolved_unit)
        units_schema = definition.value_schema.get("units")
        unit_rejected = (
            resolved_unit is not None
            and isinstance(units_schema, list)
            and resolved_unit not in [str(item) for item in units_schema]
        )
        target = "unit" if unit_rejected else "property"
        return ConversionResult(issues=(ConversionIssue(target, message),))
    return ConversionResult(value=value, unit=resolved_unit)


def _convert_price(
    prepared: PreparedProperty,
    cell: str,
    currency_cell: str,
    *,
    decimal_comma: bool,
) -> ConversionResult:
    issues: list[ConversionIssue] = []
    amount_text: str | None = None
    try:
        amount = _number_decimal(cell, decimal_comma=decimal_comma)
        amount_text = format(amount, "f")
        too_many_decimals = "." in amount_text and len(amount_text.split(".", 1)[1]) > 4
        if (
            amount < 0
            or cell.strip().startswith(("-", "+"))
            or _PRICE_AMOUNT.fullmatch(amount_text) is None
            or too_many_decimals
        ):
            issues.append(
                ConversionIssue(
                    "property",
                    f"{quote_cell(cell)} is not a valid price amount. Use a non-negative amount "
                    "with up to four decimal places.",
                )
            )
            amount_text = None
    except ValueError as error:
        issues.append(ConversionIssue("property", str(error)))
        amount_text = None

    currency = currency_cell.strip()
    if not currency:
        issues.append(
            ConversionIssue(
                "unit",
                "A price needs a currency, for example USD. Put three letters in the "
                "currency column.",
            )
        )
    elif not re.fullmatch(r"[A-Za-z]{3}", currency):
        issues.append(
            ConversionIssue(
                "unit",
                f"{quote_cell(currency_cell)} is not a three-letter currency. Use three letters "
                "such as USD.",
            )
        )
    currency_code = currency.upper()

    if issues or amount_text is None:
        return ConversionResult(issues=tuple(issues))

    value: dict[str, object] = {
        "amount": amount_text,
        "currency": currency_code,
        "basis": "user_provided",
    }
    if _validate(prepared, value, None) is not None:
        return ConversionResult(
            issues=(
                ConversionIssue(
                    "property",
                    f"{quote_cell(cell)} is not a valid price amount. Use a non-negative amount "
                    "with up to four decimal places.",
                ),
            )
        )
    return ConversionResult(value=value, unit=None)


def is_price(definition: PropertyLike) -> bool:
    return is_valuation_value_schema(
        definition.stable_key, definition.value_type, definition.value_schema
    )


def is_supported_property(definition: PropertyLike) -> bool:
    return definition.value_type in SUPPORTED_VALUE_TYPES or is_price(definition)


def accepts_unit(definition: PropertyLike) -> bool:
    return definition.value_type == "number" or is_price(definition)


def convert_property_cell(
    definition: PropertyInfo,
    cell: str,
    currency_or_unit_cell: str,
    *,
    decimal_comma: bool,
    prepared: PreparedProperty | None = None,
) -> ConversionResult:
    """Convert one nonempty property cell; empty cells are handled by the caller."""

    resolved = prepared or prepare_property(definition)
    property_definition = resolved.definition
    if property_definition.value_type == "number":
        return _convert_number(resolved, cell, currency_or_unit_cell, decimal_comma=decimal_comma)
    if is_price(property_definition):
        return _convert_price(resolved, cell, currency_or_unit_cell, decimal_comma=decimal_comma)
    if property_definition.value_type == "boolean":
        try:
            value: object = _parse_boolean(cell)
        except ValueError as error:
            return ConversionResult(issues=(ConversionIssue("property", str(error)),))
        if _validate(resolved, value, None) is not None:
            return ConversionResult(
                issues=(
                    ConversionIssue(
                        "property",
                        _validation_message(property_definition, cell, value, None),
                    ),
                )
            )
        return ConversionResult(value=value)
    if property_definition.value_type == "date":
        try:
            value = _parse_date(cell)
        except ValueError as error:
            return ConversionResult(issues=(ConversionIssue("property", str(error)),))
        if _validate(resolved, value, None) is not None:
            return ConversionResult(
                issues=(
                    ConversionIssue(
                        "property",
                        _validation_message(property_definition, cell, value, None),
                    ),
                )
            )
        return ConversionResult(value=value)
    if property_definition.value_type in {"text", "identifier", "enum"}:
        value = cell
        if attribute_text_too_long(cell):
            return ConversionResult(issues=(ConversionIssue("property", TEXT_TOO_LONG_MESSAGE),))
        if _validate(resolved, value, None) is not None:
            return ConversionResult(
                issues=(
                    ConversionIssue(
                        "property",
                        _validation_message(property_definition, cell, value, None),
                    ),
                )
            )
        return ConversionResult(value=value)
    return ConversionResult(
        issues=(
            ConversionIssue(
                "property",
                f"The property {quote_cell(property_definition.display_name)} has a type that "
                "cannot be imported from a CSV file.",
            ),
        )
    )


__all__ = [
    "GUARDED_PREFIXES",
    "MAX_COLLECTION_LENGTH",
    "MAX_PROPERTY_TEXT_BYTES",
    "MAX_TAG_LENGTH",
    "MAX_WHOLE_NUMBER_DIGITS",
    "QUOTED_CELL_LIMIT",
    "SUPPORTED_VALUE_TYPES",
    "TEXT_TOO_LONG_MESSAGE",
    "ConversionIssue",
    "ConversionResult",
    "PreparedProperty",
    "PropertyLike",
    "accepts_unit",
    "collapse_whitespace",
    "convert_property_cell",
    "is_price",
    "is_supported_property",
    "name_key",
    "normalize_cell",
    "prepare_property",
    "quote_cell",
    "split_list_cell",
    "split_path_cell",
    "split_tags_cell",
    "validate_collection_name",
    "validate_tag_name",
]
