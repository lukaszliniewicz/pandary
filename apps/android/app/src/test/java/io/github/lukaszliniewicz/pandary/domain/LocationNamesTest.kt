package io.github.lukaszliniewicz.pandary.domain

import org.junit.Assert.assertEquals
import org.junit.Test

class LocationNamesTest {
    @Test
    fun normalizationCollapsesWhitespaceAndIgnoresCase() {
        assertEquals("Blue Cabinet", LocationNames.displayName("  Blue\t\nCabinet  "))
        assertEquals("blue cabinet", LocationNames.normalizedName(" BLUE   CABINET "))
    }

    @Test
    fun normalizationUsesUnicodeCompatibilityForm() {
        assertEquals("shelf 4", LocationNames.normalizedName("Ｓｈｅｌｆ ４"))
    }

    @Test
    fun rootAndChildScopesAreDistinct() {
        assertEquals(LocationNames.ROOT_SCOPE, LocationNames.parentScope(null))
        assertEquals("parent-id", LocationNames.parentScope("parent-id"))
    }
}
