"""Decode, sniff and parse an uploaded CSV file under the import limits."""

from __future__ import annotations

import csv
import io
import re
from contextlib import suppress
from dataclasses import dataclass

from pandary.imports.values import normalize_cell

MAX_FILE_BYTES = 5 * 1024 * 1024
MAX_ROWS = 2_000
MAX_COLUMNS = 100
MAX_CELL_CHARS = 20_000
DELIMITERS: tuple[str, ...] = (",", ";", "\t")
ENCODINGS: tuple[str, ...] = ("utf-8", "utf-16", "windows-1250", "windows-1252")
_DECIMAL_COMMA_CELL = re.compile(r"^[+-]?\d+,\d+$")

with suppress(OverflowError):
    csv.field_size_limit(MAX_FILE_BYTES + 1)


class CsvFileError(Exception):
    def __init__(self, status_code: int, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.message = message


@dataclass(frozen=True, slots=True)
class CsvRow:
    row_number: int
    cells: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class ParsedCsv:
    encoding: str
    delimiter: str
    decimal_comma: bool
    headings: tuple[str, ...]
    rows: tuple[CsvRow, ...]

    @property
    def row_count(self) -> int:
        return len(self.rows)


def _encoding_label(encoding: str) -> str:
    return {
        "utf-8": "UTF-8",
        "utf-16": "UTF-16",
        "windows-1250": "Windows-1250",
        "windows-1252": "Windows-1252",
    }[encoding]


def _decode(data: bytes, requested: str | None) -> tuple[str, str]:
    if not data:
        raise CsvFileError(422, "The file is empty.")
    if requested is None:
        if data.startswith(b"\xef\xbb\xbf"):
            try:
                return data.decode("utf-8-sig"), "utf-8"
            except UnicodeDecodeError as error:
                raise CsvFileError(422, "The file is not valid UTF-8 text.") from error
        if data.startswith((b"\xff\xfe", b"\xfe\xff")):
            try:
                return data.decode("utf-16"), "utf-16"
            except UnicodeDecodeError as error:
                raise CsvFileError(422, "The file is not valid UTF-16 text.") from error
        try:
            return data.decode("utf-8"), "utf-8"
        except UnicodeDecodeError:
            try:
                return data.decode("windows-1250"), "windows-1250"
            except UnicodeDecodeError as error:
                raise CsvFileError(
                    422, "The file is not valid UTF-8 or Windows-1250 text."
                ) from error
    if requested == "utf-8":
        try:
            return data.decode("utf-8-sig"), "utf-8"
        except UnicodeDecodeError as error:
            raise CsvFileError(422, "The file is not valid UTF-8 text.") from error
    if requested == "utf-16":
        try:
            return data.decode("utf-16"), "utf-16"
        except UnicodeDecodeError as error:
            raise CsvFileError(422, "The file is not valid UTF-16 text.") from error
    if requested in {"windows-1250", "windows-1252"}:
        try:
            return data.decode(requested), requested
        except UnicodeDecodeError as error:
            raise CsvFileError(
                422, f"The file is not valid {_encoding_label(requested)} text."
            ) from error
    raise CsvFileError(422, "Unsupported text encoding.")


def _delimiter_counts(text: str, max_records: int = 20) -> list[dict[str, int]]:
    """Count each candidate delimiter outside quoted cells in the first records."""

    records: list[dict[str, int]] = []
    counts = dict.fromkeys(DELIMITERS, 0)
    in_quotes = False
    has_content = False
    index = 0
    length = len(text)
    while index < length and len(records) < max_records:
        character = text[index]
        if in_quotes:
            if character == '"':
                if index + 1 < length and text[index + 1] == '"':
                    index += 2
                    continue
                in_quotes = False
            index += 1
            continue
        if character == '"':
            in_quotes = True
            has_content = True
            index += 1
            continue
        if character in counts:
            counts[character] += 1
            has_content = True
            index += 1
            continue
        if character in "\r\n":
            if character == "\r" and index + 1 < length and text[index + 1] == "\n":
                index += 2
            else:
                index += 1
            if has_content or any(counts.values()):
                records.append(dict(counts))
            counts = dict.fromkeys(DELIMITERS, 0)
            has_content = False
            continue
        has_content = True
        index += 1
    if (has_content or any(counts.values())) and len(records) < max_records:
        records.append(dict(counts))
    return records


def detect_delimiter(text: str) -> str:
    records = _delimiter_counts(text)
    if not records:
        return ","
    header = records[0]
    best = ","
    best_score: tuple[int, int, int, int] = (0, 0, 0, 0)
    for candidate in DELIMITERS:
        header_count = header.get(candidate, 0)
        if header_count == 0:
            continue
        following = records[1:]
        consistent = sum(1 for record in following if record.get(candidate, 0) == header_count)
        mismatched = len(following) - consistent
        score = (1, consistent, -mismatched, header_count)
        if score > best_score:
            best_score = score
            best = candidate
    return best


def _guess_decimal_comma(delimiter: str, rows: list[list[str]]) -> bool:
    if delimiter != ";":
        return False
    for row in rows:
        for cell in row:
            if _DECIMAL_COMMA_CELL.fullmatch(cell.strip()):
                return True
    return False


def parse_csv_bytes(
    data: bytes,
    *,
    encoding: str | None = None,
    delimiter: str | None = None,
) -> ParsedCsv:
    if len(data) > MAX_FILE_BYTES:
        raise CsvFileError(413, "The file is larger than the 5 MB limit.")
    if delimiter is not None and delimiter not in DELIMITERS:
        raise CsvFileError(422, "The delimiter must be a comma, a semicolon or a tab.")
    text, detected_encoding = _decode(data, encoding)
    if "\x00" in text:
        raise CsvFileError(422, "The file contains a NUL byte.")
    detected_delimiter = delimiter or detect_delimiter(text)

    headings: tuple[str, ...] | None = None
    rows: list[CsvRow] = []
    raw_rows: list[list[str]] = []
    record_number = 0
    reader = csv.reader(
        io.StringIO(text, newline=""),
        delimiter=detected_delimiter,
        quotechar='"',
        doublequote=True,
        strict=True,
    )
    while True:
        try:
            raw = next(reader)
        except StopIteration:
            break
        except csv.Error as error:
            raise CsvFileError(
                422, f"Row {record_number + 1}: malformed CSV text ({error})."
            ) from error
        record_number += 1
        if headings is None:
            if not raw or all(not cell.strip() for cell in raw):
                raise CsvFileError(
                    422, "Row 1 is empty; the first row must be the column headings."
                )
            if len(raw) > MAX_COLUMNS:
                raise CsvFileError(
                    422,
                    f"Row 1 has {len(raw)} columns; the limit is {MAX_COLUMNS} columns.",
                )
            for column_index, cell in enumerate(raw):
                if len(cell) > MAX_CELL_CHARS:
                    raise CsvFileError(
                        422,
                        f"Row 1, column {column_index + 1} has more than "
                        f"{MAX_CELL_CHARS:,} characters.",
                    )
            headings = tuple(normalize_cell(cell) for cell in raw)
            continue
        if len(raw) > MAX_COLUMNS:
            raise CsvFileError(
                422,
                f"Row {record_number} has {len(raw)} columns; the limit is {MAX_COLUMNS} columns.",
            )
        for column_index, cell in enumerate(raw):
            if len(cell) > MAX_CELL_CHARS:
                raise CsvFileError(
                    422,
                    f"Row {record_number}, column {column_index + 1} has more than "
                    f"{MAX_CELL_CHARS:,} characters.",
                )
        if len(raw) > len(headings):
            extra = raw[len(headings) :]
            if any(cell.strip() for cell in extra):
                raise CsvFileError(
                    422,
                    f"Row {record_number} has more cells than the header row "
                    f"({len(headings)} columns).",
                )
            raw = raw[: len(headings)]
        if all(not cell.strip() for cell in raw):
            continue
        padded = [*raw, *([""] * (len(headings) - len(raw)))]
        rows.append(CsvRow(row_number=record_number, cells=tuple(padded)))
        raw_rows.append(padded)
        if len(rows) > MAX_ROWS:
            raise CsvFileError(
                422,
                f"Row {record_number}: the file has more than {MAX_ROWS:,} rows.",
            )
    if headings is None:
        raise CsvFileError(422, "The file is empty.")
    if not rows:
        raise CsvFileError(422, "Row 2: the file has no data rows below the header.")
    decimal_comma = _guess_decimal_comma(detected_delimiter, raw_rows)
    return ParsedCsv(
        encoding=detected_encoding,
        delimiter=detected_delimiter,
        decimal_comma=decimal_comma,
        headings=headings,
        rows=tuple(rows),
    )


__all__ = [
    "DELIMITERS",
    "ENCODINGS",
    "MAX_CELL_CHARS",
    "MAX_COLUMNS",
    "MAX_FILE_BYTES",
    "MAX_ROWS",
    "CsvFileError",
    "CsvRow",
    "ParsedCsv",
    "detect_delimiter",
    "parse_csv_bytes",
]
