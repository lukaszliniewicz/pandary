"""Pure record-code helpers: normalisation, prefixes and suffixes."""

from __future__ import annotations

from itertools import islice

import pytest

from pandary.db.models import Node, NodeKind
from pandary.domain.containment import is_container
from pandary.domain.record_codes import (
    MAX_ALLOCATION_ATTEMPTS,
    MAX_CODE_LENGTH,
    MAX_PREFIX_LENGTH,
    RecordCodeError,
    normalize_code,
    prefix_from,
    suffix_candidates,
    typed_code,
)

MACHINE_LABEL_CODE = "8P7K2-MQ4S1-H"
HYPHENATED_UUID = "0199d5e8-318f-7eb8-88d7-78322f1c1852"
COMPACT_UUID = HYPHENATED_UUID.replace("-", "")


def test_normalisation_collapses_whitespace_and_folds_case() -> None:
    normalised = normalize_code("  Spare   Cables ")

    assert normalised.display == "Spare_Cables"
    assert normalised.key == "spare_cables"


def test_normalisation_applies_nfkc_and_keeps_polish_letters() -> None:
    # Compatibility forms fold to their canonical spelling: fullwidth "Box 3".
    full_width = normalize_code("\uff22\uff4f\uff58 \uff13")
    polish = normalize_code("Pudełko Żółw")

    assert full_width.display == "Box_3"
    assert full_width.key == "box_3"
    assert polish.display == "Pudełko_Żółw"
    assert polish.key == "pudełko_żółw"


def test_normalisation_accepts_separators_inside_the_code() -> None:
    normalised = normalize_code("box-12.a_3")

    assert normalised.display == "box-12.a_3"
    assert normalised.key == "box-12.a_3"


def test_normalisation_keeps_the_longest_allowed_code() -> None:
    assert len(normalize_code("a" * MAX_CODE_LENGTH).display) == MAX_CODE_LENGTH


@pytest.mark.parametrize(
    "raw",
    [
        "",
        "   ",
        "__",
        "a b!",
        "_leading",
        "trailing_",
        "trailing-",
        "trailing.",
        "--",
        "a" * (MAX_CODE_LENGTH + 1),
        HYPHENATED_UUID,
        HYPHENATED_UUID.upper(),
        COMPACT_UUID,
        "P1:0000000000000000000000000A",
        "pandary:v1:" + HYPHENATED_UUID,
        MACHINE_LABEL_CODE,
    ],
)
def test_normalisation_rejects_unusable_codes(raw: str) -> None:
    with pytest.raises(RecordCodeError) as error:
        normalize_code(raw)

    assert error.value.code == "invalid_code"
    assert error.value.message


def test_label_payload_shapes_get_their_own_reason() -> None:
    """The payload guard runs before the character rule so it stays reachable."""

    with pytest.raises(RecordCodeError) as error:
        normalize_code("P1:0000000000000000000000000A")

    assert error.value.code == "invalid_code"
    assert "label payload" in error.value.message


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Box", "box"),
        ("Box 3!", "box_3"),
        ("spare  cables", "spare_cables"),
        ("Pudełko", "pudełko"),
        ("", "container"),
        ("___", "container"),
        ("box-12.a", "box_12_a"),
    ],
)
def test_prefix_from_derives_a_comparison_prefix(text: str, expected: str) -> None:
    assert prefix_from(text) == expected


def test_prefix_from_truncates_and_keeps_a_non_empty_prefix() -> None:
    prefix = prefix_from("a" * (MAX_PREFIX_LENGTH + 10))

    assert prefix == "a" * MAX_PREFIX_LENGTH


def test_suffix_candidates_start_with_the_requested_code() -> None:
    assert list(islice(suffix_candidates("spare_cables"), 3)) == [
        "spare_cables",
        "spare_cables2",
        "spare_cables3",
    ]


def test_suffix_candidates_separate_a_trailing_digit() -> None:
    assert list(islice(suffix_candidates("box2"), 3)) == ["box2", "box2_2", "box2_3"]


def test_suffix_candidates_trim_the_base_to_the_code_limit() -> None:
    candidates = list(islice(suffix_candidates("a" * MAX_CODE_LENGTH), 2))

    assert candidates[1] == "a" * (MAX_CODE_LENGTH - 1) + "2"
    assert len(candidates[1]) == MAX_CODE_LENGTH


def test_suffix_candidates_choose_the_separator_after_trimming_the_base() -> None:
    # Trimming drops the trailing digit, so the number joins without a separator
    # rather than producing "..._2".
    assert list(islice(suffix_candidates("a" * 38 + "_2"), 2)) == [
        "a" * 38 + "_2",
        "a" * 38 + "2",
    ]
    # A base that still ends with a digit after trimming keeps the separator.
    assert list(islice(suffix_candidates("a" * 30 + "1" * 10), 2)) == [
        "a" * 30 + "1" * 10,
        "a" * 30 + "1" * 8 + "_2",
    ]


def test_suffix_candidates_skip_reserved_shapes() -> None:
    # 31 hex digits plus a single digit is a UUID-like 32-hex string, which the
    # normaliser refuses; the next candidate has to skip past those numbers.
    assert list(islice(suffix_candidates("a" * 31), 2)) == ["a" * 31, "a" * 31 + "10"]


def test_suffix_candidates_are_bounded() -> None:
    assert len(list(suffix_candidates("box"))) == MAX_ALLOCATION_ATTEMPTS + 1


def _node(*, holds_items: bool = False) -> Node:
    return Node(holds_items=holds_items)


def _kind(*, suggests_children: bool = False, is_structural: bool = False) -> NodeKind:
    return NodeKind(suggests_children=suggests_children, is_structural=is_structural)


@pytest.mark.parametrize(
    ("holds_items", "suggests_children", "is_structural", "expected"),
    [
        (False, False, False, False),
        (True, False, False, True),
        (False, True, False, True),
        (False, False, True, True),
    ],
)
def test_is_container_uses_the_record_or_its_kind(
    holds_items: bool,
    suggests_children: bool,
    is_structural: bool,
    expected: bool,
) -> None:
    node = _node(holds_items=holds_items)
    kind = _kind(suggests_children=suggests_children, is_structural=is_structural)

    assert is_container(node, kind) is expected


@pytest.mark.parametrize(
    ("raw", "expected"),
    [("#12", "12"), (" # box_3 ", "box_3"), ("12", "12"), ("##5", "#5"), ("a#1", "a#1")],
)
def test_typed_code_drops_one_display_marker(raw: str, expected: str) -> None:
    assert typed_code(raw) == expected


def test_assignment_still_refuses_the_display_marker() -> None:
    with pytest.raises(RecordCodeError):
        normalize_code("#12")
