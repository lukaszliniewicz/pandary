package io.github.lukaszliniewicz.pandary.domain

import java.util.UUID
import org.junit.Assert.assertEquals
import org.junit.Test

class IdentityTest {
    @Test
    fun compactPayloadMatchesTheServerVector() {
        val token = UUID.fromString("018f74d8-8cc8-7db6-b19d-1208a9c05692")

        assertEquals(
            "P1:01HXTDH368FPVB378J12MW0NMJ",
            PandaryIdentity.compactLabelPayload(token),
        )
        assertEquals("067Q9-P4CS1-=", PandaryIdentity.humanLabelCode(token))
    }
}
