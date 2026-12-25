package io.github.lukaszliniewicz.pandary.sync

import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertTrue
import org.junit.Test

class OwnerSetupOutcomeStateTest {
    @Test
    fun terminalAndRaceOutcomesAlwaysClearTransientConnectionState() {
        val expired = status(MobileBootstrapState.EXPIRED)
        val revoked = status(MobileBootstrapState.REVOKED)
        val bootstrapped = status(
            state = MobileBootstrapState.BOOTSTRAPPED,
            bootstrapped = true,
            tokenRequired = false,
            available = false,
            expiresAt = null,
        )
        val outcomes = listOf(
            MobileBootstrapOutcome.State(MobileBootstrapCoordinatorState.Expired(expired)),
            MobileBootstrapOutcome.State(MobileBootstrapCoordinatorState.Revoked(revoked)),
            MobileBootstrapOutcome.State(
                MobileBootstrapCoordinatorState.Unavailable(
                    MobileBootstrapStatus.unavailable(),
                    "The selected server cannot be used for owner setup.",
                ),
            ),
            MobileBootstrapOutcome.OwnerCreatedSignInRequired(
                recovery = OwnerSignInRecovery.CREATED_ELSEWHERE,
                authoritativeState = MobileBootstrapCoordinatorState.Bootstrapped(bootstrapped),
            ),
        )

        outcomes.forEach { outcome ->
            val state = ownerSetupOutcomeState(ORIGIN, "owner@example.test", outcome)

            assertEquals("disconnected", state.status)
            assertFalse(state.authenticated)
            assertEquals(ORIGIN, state.serverUrl)
            assertEquals("owner@example.test", state.accountEmail)
            assertNotNull(state.lastError)
            assertFalse(requireNotNull(state.lastError).contains("capability"))
        }
        assertTrue(
            ownerSetupOutcomeState(ORIGIN, "owner@example.test", outcomes.last()).lastError!!
                .contains("sign in", ignoreCase = true),
        )
    }

    @Test
    fun correctableAvailableOutcomeRetainsOnlyItsBoundedSafeDetail() {
        val available = status(MobileBootstrapState.AVAILABLE, available = true)
        val detail = "The server rejected the setup code. Enter it again and resubmit."

        val state = ownerSetupOutcomeState(
            ORIGIN,
            "owner@example.test",
            MobileBootstrapOutcome.State(
                MobileBootstrapCoordinatorState.Available(available, detail),
            ),
        )

        assertEquals("disconnected", state.status)
        assertFalse(state.authenticated)
        assertEquals(detail, state.lastError)
    }

    private companion object {
        const val ORIGIN = "https://pandary.example"
        const val INSTALLATION_ID = "0198d903-704d-7a00-a062-41df48cc9501"
        const val EXPIRES_AT = "2026-08-11T12:00:00Z"

        fun status(
            state: MobileBootstrapState,
            bootstrapped: Boolean = false,
            tokenRequired: Boolean = true,
            available: Boolean = false,
            expiresAt: String? = EXPIRES_AT,
        ): MobileBootstrapStatus = MobileBootstrapStatus.fromRaw(
            buildJsonObject {
                put("bootstrapped", bootstrapped)
                put("bootstrap_token_required", tokenRequired)
                put("bootstrap_available", available)
                put("bootstrap_state", state.wireValue)
                if (expiresAt == null) put("expires_at", JsonNull) else put("expires_at", expiresAt)
                put("installation_id", INSTALLATION_ID)
                put("canonical_origin", ORIGIN)
            },
        )
    }
}
