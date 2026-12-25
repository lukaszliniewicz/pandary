package io.github.lukaszliniewicz.pandary.ui

import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class OwnerSetupValidationTest {
    @Test
    fun emailAccepts320CharactersAndRejectsOversizeOrMalformedValues() {
        val localAtLimit = "a".repeat(308)
        val emailAtLimit = "$localAtLimit@example.com"

        assertTrue(isValidOwnerSetupEmail(emailAtLimit))
        assertFalse(isValidOwnerSetupEmail("a".repeat(309) + "@example.com"))
        listOf(
            "ownerexample.com",
            "owner@@example.com",
            "@example.com",
            "owner@example",
            "owner@.example.com",
            "owner@example.com.",
        ).forEach { malformed -> assertFalse(isValidOwnerSetupEmail(malformed)) }
    }

    @Test
    fun passwordHonorsServerBounds() {
        assertTrue(isValidOwnerSetupPassword("p".repeat(10)))
        assertTrue(isValidOwnerSetupPassword("p".repeat(1_024)))
        assertFalse(isValidOwnerSetupPassword("p".repeat(9)))
        assertFalse(isValidOwnerSetupPassword("p".repeat(1_025)))
    }

    @Test
    fun formKeepsWorkspaceAndSetupCodeRequirementsCentralized() {
        assertTrue(
            isValidOwnerSetupForm(
                email = "owner@example.com",
                password = "p".repeat(10),
                displayName = "Owner",
                workspaceName = "Home",
                bootstrapCapability = "temporary-test-code",
                setupCodeRequired = true,
            ),
        )
        assertFalse(
            isValidOwnerSetupForm(
                email = "owner@example.com",
                password = "p".repeat(10),
                displayName = "Owner",
                workspaceName = " ",
                bootstrapCapability = null,
                setupCodeRequired = true,
            ),
        )
        assertFalse(
            isValidOwnerSetupForm(
                email = "owner@example.com",
                password = "p".repeat(10),
                displayName = "Owner",
                workspaceName = "Home",
                bootstrapCapability = "c".repeat(OWNER_SETUP_CAPABILITY_MAX_LENGTH + 1),
                setupCodeRequired = true,
            ),
        )
    }
}
