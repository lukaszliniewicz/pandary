from pandary.security import hash_password, token_digest, verify_password


def test_password_hash_is_salted_and_verifiable() -> None:
    first = hash_password("a sufficiently long password")
    second = hash_password("a sufficiently long password")

    assert first != second
    assert verify_password("a sufficiently long password", first)
    assert not verify_password("the wrong password", first)


def test_malformed_password_hash_fails_closed() -> None:
    assert not verify_password("password", "not-a-supported-hash")
    assert not verify_password("password", "scrypt$n=2,r=1,p=1$bad$bad")


def test_session_digest_is_keyed() -> None:
    assert token_digest("token", "secret-one") == token_digest("token", "secret-one")
    assert token_digest("token", "secret-one") != token_digest("token", "secret-two")
