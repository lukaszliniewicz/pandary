from pandary.api.conditional import etag_matches

ETAG = '"sha256-abc"'


def test_etag_matches_by_weak_comparison() -> None:
    assert etag_matches('"sha256-abc"', ETAG)
    assert etag_matches('W/"sha256-abc"', ETAG)
    assert etag_matches('"other", W/"sha256-abc"', ETAG)
    assert etag_matches("*", ETAG)


def test_etag_does_not_match_other_tags_or_no_header() -> None:
    assert not etag_matches(None, ETAG)
    assert not etag_matches("", ETAG)
    assert not etag_matches('"sha256-abd"', ETAG)
    assert not etag_matches("sha256-abc", ETAG)
