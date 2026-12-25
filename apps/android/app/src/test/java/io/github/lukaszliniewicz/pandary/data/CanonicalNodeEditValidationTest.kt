package io.github.lukaszliniewicz.pandary.data

import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

class CanonicalNodeEditValidationTest {
    @Test
    fun nameUsesTheServerTrimmedOneToThreeHundredTwentyCharacterContract() {
        assertEquals("Field printer", canonicalNodeName("  Field printer  "))
        assertTrue(runCatching { canonicalNodeName(" ") }.isFailure)
        assertTrue(runCatching { canonicalNodeName("n".repeat(321)) }.isFailure)
    }

    @Test
    fun repositoryKeepsTheOneHundredThousandCharacterDescriptionContract() {
        val serverLimit = "d".repeat(MAX_CANONICAL_NODE_DESCRIPTION_LENGTH)
        assertEquals(serverLimit, canonicalNodeDescription(serverLimit))
        assertTrue(
            runCatching {
                canonicalNodeDescription(serverLimit + "d")
            }.exceptionOrNull()?.message.orEmpty().contains("100000"),
        )
    }
}
