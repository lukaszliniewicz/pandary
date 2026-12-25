package io.github.lukaszliniewicz.pandary.domain

import java.math.BigInteger
import java.util.Locale
import java.util.UUID

/**
 * What a scanned or typed string says about a physical label. A [Token] carries the full
 * 128-bit label token; a [HumanCode] is the short check code printed beside the QR.
 */
sealed interface LabelCode {
    data class Token(val uuid: UUID) : LabelCode {
        /** Lower-case canonical form, the one cached projections and Room store. */
        val canonical: String get() = uuid.toString()
    }

    /** `XXXXX-XXXXX-C`, always upper-case and hyphenated. */
    data class HumanCode(val code: String) : LabelCode
}

/**
 * Parses what a QR scan or a typed code can contain, mirroring the server's
 * `parse_label_payload` (services/api/src/pandary/label_payload.py) and the fallback in
 * `GET /labels/{identifier}`: a `P1:` payload, a legacy `pandary:v1:<uuid>` payload or a
 * raw UUID is a token; anything else that has the shape of a human code is a human code.
 * The architecture doc defines no URL form of a label, so none is accepted.
 */
object LabelCodeParser {
    private const val CROCKFORD = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
    private const val CHECK_ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ*~\$=U"
    private const val COMPACT_PREFIX = "P1:"
    private const val LEGACY_PREFIX = "pandary:v1:"
    private const val COMPACT_LENGTH = 26
    private const val MAX_INPUT_LENGTH = 256
    private val uuidHex = Regex("[0-9a-fA-F]{32}")

    fun parse(raw: String): LabelCode? {
        val normalized = raw.trim()
        if (normalized.isEmpty() || normalized.length > MAX_INPUT_LENGTH) return null
        if (normalized.uppercase(Locale.ROOT).startsWith(COMPACT_PREFIX)) {
            // The server answers a malformed compact payload with "no such label".
            return parseCompact(normalized.substring(COMPACT_PREFIX.length))?.let(LabelCode::Token)
        }
        val uuidText = if (normalized.startsWith(LEGACY_PREFIX, ignoreCase = true)) {
            normalized.substring(LEGACY_PREFIX.length)
        } else {
            normalized
        }
        parseUuid(uuidText)?.let { return LabelCode.Token(it) }
        return parseHumanCode(normalized)?.let(LabelCode::HumanCode)
    }

    private fun parseCompact(encodedRaw: String): UUID? {
        val encoded = encodedRaw.uppercase(Locale.ROOT)
        if (encoded.length != COMPACT_LENGTH) return null
        var value = BigInteger.ZERO
        for (character in encoded) {
            val digit = when (character) {
                'O' -> 0
                'I', 'L' -> 1
                else -> CROCKFORD.indexOf(character)
            }
            if (digit < 0) return null
            value = value.shiftLeft(5).or(BigInteger.valueOf(digit.toLong()))
        }
        if (value.bitLength() > 128) return null
        val high = value.shiftRight(64).toLong()
        val low = value.toLong()
        return UUID(high, low)
    }

    /** Python's `uuid.UUID(str)`: optional `urn:`/`uuid:`, braces and hyphens, 32 hex digits. */
    private fun parseUuid(text: String): UUID? {
        val hex = text
            .replace("urn:", "")
            .replace("uuid:", "")
            .trim('{', '}')
            .replace("-", "")
        if (!uuidHex.matches(hex)) return null
        return UUID(
            BigInteger(hex.substring(0, 16), 16).toLong(),
            BigInteger(hex.substring(16), 16).toLong(),
        )
    }

    private fun parseHumanCode(text: String): String? {
        val compact = text.uppercase(Locale.ROOT).replace("-", "").replace(" ", "")
        if (compact.length != 11) return null
        if (!compact.take(10).all { it in CROCKFORD }) return null
        if (compact.last() !in CHECK_ALPHABET) return null
        return "${compact.take(5)}-${compact.substring(5, 10)}-${compact.last()}"
    }
}
