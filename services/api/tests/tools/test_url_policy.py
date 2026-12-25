import pytest

from pandary.tools.url_policy import UnsafeUrlError, validate_public_https_url


def test_public_https_url_is_canonicalized() -> None:
    result = validate_public_https_url("https://Example.COM./book?id=1#ignored")
    assert result.url == "https://example.com/book?id=1"
    assert result.hostname == "example.com"


@pytest.mark.parametrize(
    "url",
    [
        "http://example.com/page",
        "https://user:secret@example.com/page",
        "https://localhost/page",
        "https://printer.local/page",
        "https://127.0.0.1/page",
        "https://10.0.0.2/page",
        "https://[::1]/page",
        "https://[::ffff:127.0.0.1]/page",
        "https://[64:ff9b::a00:1]/page",
        "https://[2002:7f00:1::]/page",
        "https://2130706433/page",
        "https://example.com:8443/page",
        "https://[::1/page",
    ],
)
def test_local_ambiguous_or_non_https_urls_are_rejected(url: str) -> None:
    with pytest.raises(UnsafeUrlError):
        validate_public_https_url(url)


def test_domain_allowlist_accepts_subdomains_and_rejects_suffix_tricks() -> None:
    allowed = frozenset({"example.com"})
    assert (
        validate_public_https_url(
            "https://catalogue.example.com/book",
            allowed_domains=allowed,
        ).hostname
        == "catalogue.example.com"
    )
    with pytest.raises(UnsafeUrlError):
        validate_public_https_url(
            "https://example.com.attacker.test/book",
            allowed_domains=allowed,
        )
