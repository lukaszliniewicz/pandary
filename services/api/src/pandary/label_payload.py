import uuid

CROCKFORD_ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
CHECK_ALPHABET = CROCKFORD_ALPHABET + "*~$=U"
COMPACT_PAYLOAD_PREFIX = "P1:"
COMPACT_TOKEN_LENGTH = 26
_CROCKFORD_VALUES = {value: index for index, value in enumerate(CROCKFORD_ALPHABET)}
_CROCKFORD_VALUES.update({"O": 0, "I": 1, "L": 1})


def human_label_code(token: uuid.UUID) -> str:
    value = int.from_bytes(token.bytes[:7], "big") >> 6
    encoded = ""
    for _ in range(10):
        encoded = CROCKFORD_ALPHABET[value & 31] + encoded
        value >>= 5
    checksum = CHECK_ALPHABET[token.int % len(CHECK_ALPHABET)]
    return f"{encoded[:5]}-{encoded[5:]}-{checksum}"


def compact_label_payload(token: uuid.UUID) -> str:
    """Encode every UUID bit using QR's efficient uppercase alphanumeric mode."""

    value = token.int
    encoded = ["0"] * COMPACT_TOKEN_LENGTH
    for index in range(COMPACT_TOKEN_LENGTH - 1, -1, -1):
        encoded[index] = CROCKFORD_ALPHABET[value & 31]
        value >>= 5
    if value:
        raise ValueError("UUID does not fit the compact label payload")
    return f"{COMPACT_PAYLOAD_PREFIX}{''.join(encoded)}"


def printed_label_payload(token: uuid.UUID, payload_version: int) -> str:
    """Return the QR payload a label of this payload version carries."""

    if payload_version >= 2:
        return compact_label_payload(token)
    return f"pandary:v1:{token}"


def parse_label_payload(value: str) -> uuid.UUID:
    """Parse current compact payloads, legacy Pandary payloads, or a raw UUID."""

    normalized = value.strip()
    if normalized.upper().startswith(COMPACT_PAYLOAD_PREFIX):
        encoded = normalized[len(COMPACT_PAYLOAD_PREFIX) :].upper()
        if len(encoded) != COMPACT_TOKEN_LENGTH:
            raise ValueError("Compact label payload has the wrong length")
        integer = 0
        for character in encoded:
            try:
                digit = _CROCKFORD_VALUES[character]
            except KeyError as error:
                raise ValueError("Compact label payload contains an invalid character") from error
            integer = (integer << 5) | digit
        if integer >= 1 << 128:
            raise ValueError("Compact label payload exceeds the UUID range")
        return uuid.UUID(int=integer)
    if normalized.casefold().startswith("pandary:v1:"):
        normalized = normalized.split(":", 2)[2]
    return uuid.UUID(normalized)
