package io.github.lukaszliniewicz.pandary.printing

import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class ActivePrintRegistryTest {
    @Test
    fun printOwnershipIsScopedToWorkspaceAndJobUntilEveryOwnerEnds() {
        val registry = ActivePrintRegistry()

        val first = registry.begin("ws-1", "job-1")
        val second = registry.begin("ws-1", "job-1")
        assertTrue(registry.isActive("ws-1", "job-1"))
        assertFalse(registry.isActive("ws-2", "job-1"))
        assertFalse(registry.isActive("ws-1", "job-2"))

        registry.end("ws-1", "job-1", first)
        assertTrue(registry.isActive("ws-1", "job-1"))

        registry.end("ws-1", "job-1", second)
        assertFalse(registry.isActive("ws-1", "job-1"))
    }

    @Test
    fun endingAnUnknownOrAlreadyEndedOwnerLeavesOtherPrintsActive() {
        val registry = ActivePrintRegistry()
        val token = registry.begin("ws-1", "job-1")

        registry.end("ws-1", "job-1", token + 999)
        assertTrue(registry.isActive("ws-1", "job-1"))

        registry.end("ws-1", "job-1", token)
        registry.end("ws-1", "job-1", token)
        assertFalse(registry.isActive("ws-1", "job-1"))
    }
}
