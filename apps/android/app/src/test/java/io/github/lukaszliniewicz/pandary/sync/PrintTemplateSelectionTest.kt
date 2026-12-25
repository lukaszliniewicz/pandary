package io.github.lukaszliniewicz.pandary.sync

import io.github.lukaszliniewicz.pandary.data.local.PrinterProfileEntity
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertSame
import org.junit.Test

class PrintTemplateSelectionTest {
    @Test
    fun profilePushUsesThePolicyTemplateInsteadOfItsInventedRevision() {
        val stuck = profile(key = "standard", revision = 2, syncState = "Pending")

        val healed = stuck.healedForTemplate(
            policy = PrintTemplateSelection("standard", 1),
            remoteProfile = null,
            activeTemplates = emptyList(),
            now = 99L,
        )

        assertEquals("standard", healed.defaultTemplateKey)
        assertEquals(1, healed.defaultTemplateRevision)
        assertEquals(3, healed.version)
        assertEquals(99L, healed.updatedAt)
        assertEquals("Pending", healed.syncState)
    }

    @Test
    fun remoteProfileCoversAServerPolicyWithoutTemplateFields() {
        val healed = profile(key = "standard", revision = 2).healedForTemplate(
            policy = null,
            remoteProfile = PrintTemplateSelection("standard", 4),
            activeTemplates = emptyList(),
            now = 1L,
        )

        assertEquals(PrintTemplateSelection("standard", 4), healed.selection())
    }

    @Test
    fun activeTemplateCatalogueCoversAnUnknownPolicyAndProfile() {
        val matching = profile(key = "standard", revision = 2).healedForTemplate(
            policy = null,
            remoteProfile = null,
            activeTemplates = listOf(PrintTemplateSelection("standard", 3)),
            now = 1L,
        )
        val fallback = profile(key = "custom", revision = 7).healedForTemplate(
            policy = null,
            remoteProfile = null,
            activeTemplates = listOf(PrintTemplateSelection("standard", 3)),
            now = 1L,
        )

        assertEquals(PrintTemplateSelection("standard", 3), matching.selection())
        assertEquals(PrintTemplateSelection("standard", 3), fallback.selection())
    }

    @Test
    fun unknownAuthorityLeavesTheProfileExactlyAsItWas() {
        val original = profile(key = "standard", revision = 2, syncState = "Failed")

        val healed = original.healedForTemplate(
            policy = null,
            remoteProfile = null,
            activeTemplates = emptyList(),
            now = 1L,
        )

        assertSame(original, healed)
    }

    @Test
    fun validCustomPinSurvivesADifferentPolicy() {
        val pinned = profile(key = "custom", revision = 3)
        val custom = PrintTemplateSelection("custom", 3)

        val withList = pinned.healedForTemplate(
            policy = PrintTemplateSelection("standard", 1),
            remoteProfile = custom,
            activeTemplates = listOf(PrintTemplateSelection("standard", 1), custom),
            now = 1L,
        )
        val withoutList = pinned.healedForTemplate(
            policy = PrintTemplateSelection("standard", 1),
            remoteProfile = custom,
            activeTemplates = emptyList(),
            now = 1L,
        )

        assertSame(pinned, withList)
        assertSame(pinned, withoutList)
    }

    @Test
    fun remotePinWinsOverAStaleLocalPin() {
        val healed = profile(key = "custom", revision = 2).healedForTemplate(
            policy = PrintTemplateSelection("standard", 1),
            remoteProfile = PrintTemplateSelection("custom", 3),
            activeTemplates = listOf(
                PrintTemplateSelection("standard", 1),
                PrintTemplateSelection("custom", 2),
                PrintTemplateSelection("custom", 3),
            ),
            now = 1L,
        )

        assertEquals(PrintTemplateSelection("custom", 3), healed.selection())
    }

    @Test
    fun legacyRevisionTwoHealsToThePolicy() {
        val healed = profile(key = "standard", revision = 2).healedForTemplate(
            policy = PrintTemplateSelection("standard", 1),
            remoteProfile = null,
            activeTemplates = emptyList(),
            now = 1L,
        )

        assertEquals(PrintTemplateSelection("standard", 1), healed.selection())
    }

    @Test
    fun newProfileWithoutAPinTheServerKnowsTakesThePolicy() {
        val healed = profile(key = "custom", revision = 9).healedForTemplate(
            policy = PrintTemplateSelection("standard", 1),
            remoteProfile = null,
            activeTemplates = listOf(PrintTemplateSelection("standard", 1)),
            now = 1L,
        )

        assertEquals(PrintTemplateSelection("standard", 1), healed.selection())
    }

    @Test
    fun pinTheServerDoesNotListFallsBackToThePolicyEvenWhenItMatchesTheRemote() {
        val missing = PrintTemplateSelection("custom", 5)
        val healed = profile(key = "custom", revision = 5).healedForTemplate(
            policy = PrintTemplateSelection("standard", 1),
            remoteProfile = missing,
            activeTemplates = listOf(PrintTemplateSelection("standard", 1)),
            now = 1L,
        )

        assertEquals(PrintTemplateSelection("standard", 1), healed.selection())
    }

    @Test
    fun storedPolicySelectionRequiresAKeyAndAPositiveRevision() {
        assertEquals(
            PrintTemplateSelection("standard", 1),
            storedPrintTemplateSelection(" standard ", "1"),
        )
        assertNull(storedPrintTemplateSelection(null, "1"))
        assertNull(storedPrintTemplateSelection("standard", null))
        assertNull(storedPrintTemplateSelection("standard", "0"))
        assertNull(storedPrintTemplateSelection(" ", "1"))
        assertNull(storedPrintTemplateSelection("standard", "latest"))
    }

    private fun PrinterProfileEntity.selection() =
        PrintTemplateSelection(defaultTemplateKey, defaultTemplateRevision)

    private fun profile(key: String, revision: Int, syncState: String = "Pending") =
        PrinterProfileEntity(
            id = "019ff900-0000-7000-8000-000000000010",
            workspaceId = "019ff900-0000-7000-8000-000000000003",
            displayName = "Test printer",
            catalogModelKey = "niimbot_b1",
            catalogRevision = "test",
            mediaProfileId = null,
            catalogMediaKey = "niimbot_pre_cut_niimbot_b1_b21_50x30mm",
            assignedAgentId = null,
            defaultTemplateKey = key,
            defaultTemplateRevision = revision,
            settingOverridesJson = "{}",
            version = 2,
            lifecycleState = "active",
            lastTestStatus = "untested",
            lastTestedAt = null,
            simulationOnly = true,
            syncState = syncState,
            createdAt = 1L,
            updatedAt = 1L,
        )
}
