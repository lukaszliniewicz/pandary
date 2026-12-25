import httpx
import pytest

from pandary.http_safety import bounded_json


def test_bounded_json_rejects_oversized_or_invalid_external_payloads() -> None:
    with pytest.raises(ValueError, match="byte budget"):
        bounded_json(httpx.Response(200, content=b'{"data":"oversized"}'), maximum_bytes=8)

    with pytest.raises(ValueError, match="invalid JSON"):
        bounded_json(httpx.Response(200, content=b"not-json"), maximum_bytes=100)


def test_bounded_json_returns_valid_payload_within_budget() -> None:
    assert bounded_json(httpx.Response(200, json={"ok": True}), maximum_bytes=100) == {"ok": True}
