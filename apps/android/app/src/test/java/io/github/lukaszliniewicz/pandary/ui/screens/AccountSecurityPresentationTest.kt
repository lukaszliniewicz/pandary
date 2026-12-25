package io.github.lukaszliniewicz.pandary.ui.screens

import io.github.lukaszliniewicz.pandary.sync.AccountDevice
import io.github.lukaszliniewicz.pandary.sync.AccountSecuritySnapshot
import io.github.lukaszliniewicz.pandary.sync.AccountSession
import org.junit.Assert.assertEquals
import org.junit.Test

class AccountSecurityPresentationTest {
    @Test
    fun signedInCountIgnoresRevokedSessions() {
        val snapshot = AccountSecuritySnapshot(
            sessions = listOf(
                session(id = "one", revokedAt = null),
                session(id = "two", revokedAt = null),
                session(id = "three", revokedAt = 5L),
            ),
        )

        assertEquals(2, activeSignInCount(snapshot))
    }

    @Test
    fun signedInCountFallsBackToDevicesWhenNoSessionsAreReported() {
        val snapshot = AccountSecuritySnapshot(
            devices = listOf(
                device(id = "one", revokedAt = null),
                device(id = "two", revokedAt = 7L),
            ),
        )

        assertEquals(1, activeSignInCount(snapshot))
    }

    @Test
    fun webLinkOpensTheSessionsTabOnTheServerThatSignedThisPhoneIn() {
        assertEquals(
            "https://pandary.example/account?tab=sessions",
            accountWebUrl("https://pandary.example/"),
        )
        assertEquals(
            "https://pandary.example/account?tab=sessions",
            accountWebUrl(" https://pandary.example "),
        )
    }

    private fun session(id: String, revokedAt: Long?) = AccountSession(
        id = id,
        deviceName = "Browser",
        clientKind = "web",
        createdAt = 1L,
        lastUsedAt = null,
        expiresAt = 2L,
        refreshExpiresAt = null,
        revokedAt = revokedAt,
        current = false,
    )

    private fun device(id: String, revokedAt: Long?) = AccountDevice(
        id = id,
        displayName = "Pixel",
        platform = "android",
        appVersion = "0.2",
        lastSeenAt = null,
        revokedAt = revokedAt,
        createdAt = 1L,
        current = false,
    )
}
