package io.github.lukaszliniewicz.pandary.sync

import java.time.Instant
import org.junit.Assert.assertEquals
import org.junit.Test

class AuthoritativeDeviceIdContractTest {
    @Test
    fun authenticatedSessionUsesServerAssignedDeviceInsteadOfSubmittedHint() {
        assertEquals(
            AUTHORITATIVE_DEVICE_ID,
            authoritativeMobileDeviceId(
                authentication(deviceId = AUTHORITATIVE_DEVICE_ID),
                SUBMITTED_DEVICE_ID,
            ),
        )
    }

    @Test
    fun sameServerAssignedDevicePreservesExistingIdentity() {
        assertEquals(
            SUBMITTED_DEVICE_ID,
            authoritativeMobileDeviceId(
                authentication(deviceId = SUBMITTED_DEVICE_ID),
                SUBMITTED_DEVICE_ID,
            ),
        )
    }

    @Test
    fun absentServerAssignmentKeepsSubmittedHintForOlderResponses() {
        assertEquals(
            SUBMITTED_DEVICE_ID,
            authoritativeMobileDeviceId(authentication(deviceId = null), SUBMITTED_DEVICE_ID),
        )
    }

    private fun authentication(deviceId: String?) = MobileAuthResponse(
        account = RemoteAccount(
            id = "0198d903-704d-7a00-a062-41df48cc9502",
            email = "owner@example.test",
        ),
        workspace = RemoteWorkspace(
            id = "0198d903-704d-7a00-a062-41df48cc9503",
            name = "Home",
            slug = "home",
        ),
        deviceId = deviceId,
        expiresAt = Instant.parse("2030-01-01T00:00:00Z").toString(),
        refreshExpiresAt = Instant.parse("2030-02-01T00:00:00Z").toString(),
        role = "owner",
        accessToken = "access-token",
        refreshToken = "refresh-token",
        tokenType = "bearer",
    )

    private companion object {
        const val SUBMITTED_DEVICE_ID = "0198d903-704d-7a00-a062-41df48cc9510"
        const val AUTHORITATIVE_DEVICE_ID = "0198d903-704d-7a00-a062-41df48cc9511"
    }
}
