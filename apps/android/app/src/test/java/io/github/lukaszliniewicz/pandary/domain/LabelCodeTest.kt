package io.github.lukaszliniewicz.pandary.domain

import java.util.UUID
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

class LabelCodeTest {
    private val token = UUID.fromString("018f74d8-8cc8-7db6-b19d-1208a9c05692")
    private val expected = LabelCode.Token(token)

    @Test
    fun compactPayloadMatchesTheServerVector() {
        assertEquals(expected, LabelCodeParser.parse("P1:01HXTDH368FPVB378J12MW0NMJ"))
    }

    @Test
    fun compactPayloadIsCaseInsensitiveAndTrimmed() {
        assertEquals(expected, LabelCodeParser.parse("  p1:01hxtdh368fpvb378j12mw0nmj\n"))
    }

    @Test
    fun crockfordAliasesAreAccepted() {
        // O reads as 0, I and L read as 1.
        assertEquals(
            LabelCodeParser.parse("P1:01HXTDH368FPVB378J12MW0NMJ"),
            LabelCodeParser.parse("P1:OLHXTDH368FPVB378J12MW0NMJ"),
        )
        assertEquals(
            LabelCodeParser.parse("P1:01HXTDH368FPVB378J12MW0NMJ"),
            LabelCodeParser.parse("P1:OIHXTDH368FPVB378J12MW0NMJ"),
        )
    }

    @Test
    fun malformedCompactPayloadsAreRejected() {
        assertNull(LabelCodeParser.parse("P1:"))
        assertNull(LabelCodeParser.parse("P1:01HXTDH368FPVB378J12MW0NM"))
        assertNull(LabelCodeParser.parse("P1:01HXTDH368FPVB378J12MW0NMJJ"))
        // U is not in the Crockford alphabet.
        assertNull(LabelCodeParser.parse("P1:U1HXTDH368FPVB378J12MW0NMJ"))
        // First digit above 7 overflows 128 bits.
        assertNull(LabelCodeParser.parse("P1:81HXTDH368FPVB378J12MW0NMJ"))
    }

    @Test
    fun largestCompactValueRoundTrips() {
        val max = UUID(-1L, -1L)
        assertEquals(
            LabelCode.Token(max),
            LabelCodeParser.parse(PandaryIdentity.compactLabelPayload(max)),
        )
    }

    @Test
    fun legacyPayloadAndRawUuidAreTokens() {
        assertEquals(expected, LabelCodeParser.parse("pandary:v1:$token"))
        assertEquals(expected, LabelCodeParser.parse("PANDARY:V1:${token.toString().uppercase()}"))
        assertEquals(expected, LabelCodeParser.parse(token.toString()))
        assertEquals(expected, LabelCodeParser.parse(token.toString().replace("-", "")))
        assertEquals(expected, LabelCodeParser.parse("{$token}"))
        assertEquals(expected, LabelCodeParser.parse("urn:uuid:$token"))
    }

    @Test
    fun humanCodesParseWithOrWithoutHyphensAndAnyCase() {
        val code = LabelCode.HumanCode("067Q9-P4CS1-=")
        assertEquals(code, LabelCodeParser.parse("067Q9-P4CS1-="))
        assertEquals(code, LabelCodeParser.parse("067q9p4cs1="))
        assertEquals(code, LabelCodeParser.parse(" 067Q9 P4CS1 = "))
        assertEquals(
            LabelCode.HumanCode("ABCDE-FGHJK-M"),
            LabelCodeParser.parse("abcde-fghjk-m"),
        )
    }

    @Test
    fun otherTextIsNotAPandaryLabel() {
        assertNull(LabelCodeParser.parse(""))
        assertNull(LabelCodeParser.parse("   "))
        assertNull(LabelCodeParser.parse("https://example.com/labels/067Q9-P4CS1-="))
        assertNull(LabelCodeParser.parse("pandary://pair?code=abc"))
        assertNull(LabelCodeParser.parse("9780306406157"))
        assertNull(LabelCodeParser.parse("067Q9-P4CS1"))
        assertNull(LabelCodeParser.parse("067Q9-P4CS1-=="))
        assertNull(LabelCodeParser.parse("x".repeat(1_000)))
    }

    @Test
    fun generatedCodesRoundTripThroughTheAndroidEncoder() {
        repeat(200) {
            val generated = PandaryIdentity.newUuidV7()
            assertEquals(
                LabelCode.Token(generated),
                LabelCodeParser.parse(PandaryIdentity.compactLabelPayload(generated)),
            )
            assertEquals(
                LabelCode.HumanCode(PandaryIdentity.humanLabelCode(generated)),
                LabelCodeParser.parse(PandaryIdentity.humanLabelCode(generated)),
            )
            assertEquals(
                LabelCode.HumanCode(PandaryIdentity.humanLabelCode(generated)),
                LabelCodeParser.parse(
                    PandaryIdentity.humanLabelCode(generated).replace("-", "").lowercase(),
                ),
            )
        }
    }
}
