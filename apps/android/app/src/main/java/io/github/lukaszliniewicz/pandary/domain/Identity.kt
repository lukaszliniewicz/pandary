package io.github.lukaszliniewicz.pandary.domain

import java.math.BigInteger
import java.nio.ByteBuffer
import java.security.SecureRandom
import java.text.Normalizer
import java.util.Locale
import java.util.UUID

private const val CROCKFORD_ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
private const val CHECK_ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ*~\$=U"
private const val SHORT_CODE_BITS = 50
private val repeatedWhitespace = Regex("\\s+")

object PandaryIdentity {
    private val secureRandom = SecureRandom()

    fun newUuidV7(nowMillis: Long = System.currentTimeMillis()): UUID {
        require(nowMillis >= 0) { "UUIDv7 timestamps must be non-negative" }
        val random = ByteArray(10).also(secureRandom::nextBytes)
        val bytes = ByteArray(16)

        for (index in 0 until 6) {
            bytes[index] = (nowMillis ushr (40 - index * 8)).toByte()
        }
        bytes[6] = (0x70 or (random[0].toInt() and 0x0F)).toByte()
        bytes[7] = random[1]
        bytes[8] = (0x80 or (random[2].toInt() and 0x3F)).toByte()
        random.copyInto(bytes, destinationOffset = 9, startIndex = 3, endIndex = 10)

        val buffer = ByteBuffer.wrap(bytes)
        return UUID(buffer.long, buffer.long)
    }

    fun shortCode(uuid: UUID): String {
        val mask = (1L shl SHORT_CODE_BITS) - 1
        var value = (uuid.mostSignificantBits xor uuid.leastSignificantBits) and mask
        val encoded = CharArray(10)
        for (index in encoded.indices.reversed()) {
            encoded[index] = CROCKFORD_ALPHABET[(value and 31L).toInt()]
            value = value ushr 5
        }
        val body = encoded.concatToString()
        val checksum = body.foldIndexed(0) { index, accumulator, character ->
            (accumulator + (index + 1) * CROCKFORD_ALPHABET.indexOf(character)) % 32
        }
        return "PND-${body.take(5)}-${body.drop(5)}-${CROCKFORD_ALPHABET[checksum]}"
    }

    fun compactLabelPayload(uuid: UUID): String {
        var value = BigInteger(1, uuid.toBytes())
        val encoded = CharArray(26)
        for (index in encoded.indices.reversed()) {
            encoded[index] = CROCKFORD_ALPHABET[value.and(BigInteger.valueOf(31)).toInt()]
            value = value.shiftRight(5)
        }
        check(value == BigInteger.ZERO) { "UUID does not fit the compact label payload." }
        return "P1:${encoded.concatToString()}"
    }

    fun humanLabelCode(uuid: UUID): String {
        var value = BigInteger(1, uuid.toBytes()).shiftRight(78)
        val encoded = CharArray(10)
        for (index in encoded.indices.reversed()) {
            encoded[index] = CROCKFORD_ALPHABET[value.and(BigInteger.valueOf(31)).toInt()]
            value = value.shiftRight(5)
        }
        val body = encoded.concatToString()
        val checksum = BigInteger(1, uuid.toBytes())
            .mod(BigInteger.valueOf(CHECK_ALPHABET.length.toLong()))
            .toInt()
        return "${body.take(5)}-${body.drop(5)}-${CHECK_ALPHABET[checksum]}"
    }

    private fun UUID.toBytes(): ByteArray = ByteBuffer.allocate(16)
        .putLong(mostSignificantBits)
        .putLong(leastSignificantBits)
        .array()
}

object LocationNames {
    const val ROOT_SCOPE = "__pandary_root__"

    fun displayName(raw: String): String = Normalizer
        .normalize(raw, Normalizer.Form.NFKC)
        .trim()
        .replace(repeatedWhitespace, " ")

    fun normalizedName(raw: String): String = displayName(raw).lowercase(Locale.ROOT)

    fun parentScope(parentId: String?): String = parentId ?: ROOT_SCOPE
}
