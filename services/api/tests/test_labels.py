import uuid

import pytest

from pandary.api.labels import (
    CHECK_ALPHABET,
    compact_label_payload,
    human_label_code,
    parse_label_payload,
)
from pandary.label_payload import printed_label_payload


def test_human_label_code_is_stable_and_has_a_checksum() -> None:
    token = uuid.UUID("018f74d8-8cc8-7db6-b19d-1208a9c05692")
    code = human_label_code(token)

    assert code == human_label_code(token)
    compact = code.replace("-", "")
    assert len(compact) == 11
    assert compact[-1] == CHECK_ALPHABET[token.int % len(CHECK_ALPHABET)]


def test_compact_payload_preserves_every_uuid_bit() -> None:
    token = uuid.UUID("018f74d8-8cc8-7db6-b19d-1208a9c05692")

    payload = compact_label_payload(token)

    assert payload == "P1:01HXTDH368FPVB378J12MW0NMJ"
    assert len(payload) == 29
    assert parse_label_payload(payload) == token
    assert parse_label_payload(payload.lower()) == token


def test_parser_keeps_legacy_labels_working() -> None:
    token = uuid.UUID("018f74d8-8cc8-7db6-b19d-1208a9c05692")

    assert parse_label_payload(str(token)) == token
    assert parse_label_payload(f"pandary:v1:{token}") == token


@pytest.mark.parametrize(
    "payload",
    [
        "P1:TOO-SHORT",
        "P1:01HXTDH368FPVB372J12MW0NM!",
        "P1:ZZZZZZZZZZZZZZZZZZZZZZZZZZ",
    ],
)
def test_parser_rejects_malformed_or_out_of_range_payloads(payload: str) -> None:
    with pytest.raises(ValueError):
        parse_label_payload(payload)


def test_printed_payload_follows_the_label_payload_version() -> None:
    token = uuid.UUID("018f74d8-8cc8-7db6-b19d-1208a9c05692")

    assert printed_label_payload(token, 2) == compact_label_payload(token)
    assert printed_label_payload(token, 1) == f"pandary:v1:{token}"
