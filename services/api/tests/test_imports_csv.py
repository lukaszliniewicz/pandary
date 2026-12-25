from __future__ import annotations

import csv

import pytest

from pandary.imports.csv_file import (
    MAX_FILE_BYTES,
    MAX_ROWS,
    CsvFileError,
    detect_delimiter,
    parse_csv_bytes,
)
from pandary.imports.values import normalize_cell


def _error(data: bytes, **kwargs: object) -> CsvFileError:
    with pytest.raises(CsvFileError) as captured:
        parse_csv_bytes(data, **kwargs)  # type: ignore[arg-type]
    return captured.value


def test_parse_quotes_and_line_breaks_in_cells() -> None:
    data = b'Name,Notes\r\n"Lamp, brass","Line one\nLine two"\r\n"Quoted ""inner""",plain\r\n'
    parsed = parse_csv_bytes(data)
    assert parsed.encoding == "utf-8"
    assert parsed.delimiter == ","
    assert parsed.headings == ("Name", "Notes")
    assert parsed.row_count == 2
    assert parsed.rows[0].row_number == 2
    assert parsed.rows[0].cells == ("Lamp, brass", "Line one\nLine two")
    assert parsed.rows[1].row_number == 3
    assert parsed.rows[1].cells == ('Quoted "inner"', "plain")


def test_detect_delimiters_outside_quotes_including_tabs() -> None:
    assert detect_delimiter('"Last, first";Notes\nDoe;hello\n') == ";"
    assert detect_delimiter("Name\tPlace\nLamp\tShelf\n") == "\t"
    assert detect_delimiter('Name,Notes\n"A; B",plain\n') == ","


def test_semicolon_delimiter_and_decimal_comma_guess() -> None:
    parsed = parse_csv_bytes(b"Name;Price;Quantity\nLamp;12,5;3\n")
    assert parsed.delimiter == ";"
    assert parsed.decimal_comma is True
    comma_only = parse_csv_bytes(b"Name,Price\nLamp,12.5\n")
    assert comma_only.decimal_comma is False
    semicolon_point = parse_csv_bytes(b"Name;Price\nLamp;12.5\n")
    assert semicolon_point.decimal_comma is False


def test_encodings_bom_and_polish_letters() -> None:
    text = "Nazwa;Opis\nŻółw;Łódź\n"
    cp1250 = parse_csv_bytes(text.encode("cp1250"))
    assert cp1250.encoding == "windows-1250"
    assert cp1250.rows[0].cells == ("Żółw", "Łódź")
    utf8 = parse_csv_bytes(text.encode("utf-8"))
    assert utf8.encoding == "utf-8"
    assert utf8.rows[0].cells == ("Żółw", "Łódź")
    bom = parse_csv_bytes(b"\xef\xbb\xbf" + text.encode("utf-8"))
    assert bom.encoding == "utf-8"
    assert bom.headings[0] == "Nazwa"
    utf16 = parse_csv_bytes(text.encode("utf-16"))
    assert utf16.encoding == "utf-16"
    assert utf16.rows[0].cells == ("Żółw", "Łódź")
    explicit = parse_csv_bytes(text.encode("cp1250"), encoding="windows-1250")
    assert explicit.encoding == "windows-1250"


def test_broken_encodings_nul_bytes_and_empty_files() -> None:
    assert _error(b"Name,Notes\n\x81,ok\n").status_code == 422
    error = _error(b"Name\n\xff\xff\n", encoding="utf-8")
    assert error.status_code == 422
    assert _error(b"Name,Notes\nA\x00B,ok\n").status_code == 422
    assert _error(b"").status_code == 422
    assert _error(b"\nName,Notes\nA,ok\n").status_code == 422
    assert _error(b"Name,Notes\n").status_code == 422
    assert _error(b'Name,Notes\n"unclosed,ok\n').status_code == 422


def test_file_row_column_and_cell_limits_report_the_row() -> None:
    too_large = b"a" * (MAX_FILE_BYTES + 1)
    error = _error(too_large)
    assert error.status_code == 413
    assert "5 MB" in error.message

    header = ",".join(f"C{index}" for index in range(101))
    error = _error((header + "\nvalue\n").encode())
    assert error.status_code == 422
    assert "Row 1" in error.message

    many_rows = ["Name"]
    many_rows.extend(f"item {index}" for index in range(MAX_ROWS + 1))
    error = _error(("\n".join(many_rows) + "\n").encode())
    assert error.status_code == 422
    assert f"Row {MAX_ROWS + 2}" in error.message

    long_cell = "x" * 20_001
    error = _error(f"Name,Notes\nLamp,{long_cell}\n".encode())
    assert error.status_code == 422
    assert "Row 2" in error.message

    error = _error(b"Name,Notes\nLamp,ok,extra\n")
    assert error.status_code == 422
    assert "Row 2" in error.message


def test_empty_rows_are_skipped_and_row_numbers_count_records() -> None:
    parsed = parse_csv_bytes(b'Name,Notes\r\n\r\nLamp,ok\r\n,,\r\n"Multi\nline",yes\r\n')
    assert [row.row_number for row in parsed.rows] == [3, 5]
    assert parsed.rows[1].cells == ("Multi\nline", "yes")


def test_headings_and_cells_are_trimmed_with_the_formula_guard() -> None:
    parsed = parse_csv_bytes(b" '=Name , Notes \r\n '=Lamp , 'hello\r\n")
    assert parsed.headings == ("=Name", "Notes")
    assert normalize_cell(parsed.rows[0].cells[0]) == "=Lamp"
    assert normalize_cell(parsed.rows[0].cells[1]) == "'hello"


def test_parse_does_not_change_the_process_field_size_limit() -> None:
    original = csv.field_size_limit()
    csv.field_size_limit(200_000)
    try:
        parse_csv_bytes(b"Name\nLamp\n")
        assert csv.field_size_limit() == 200_000
    finally:
        csv.field_size_limit(original)
