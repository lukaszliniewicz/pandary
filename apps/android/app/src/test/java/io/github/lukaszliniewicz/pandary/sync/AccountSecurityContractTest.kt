package io.github.lukaszliniewicz.pandary.sync

import org.junit.Assert.assertEquals
import org.junit.Assert.assertThrows
import org.junit.Assert.assertTrue
import org.junit.Test

class AccountSecurityContractTest {
    @Test
    fun snapshotAcceptsOnlyCanonicalRecordsForTheActiveAccount() {
        val snapshot = accountSecuritySnapshot(
            accountId = ACCOUNT_ID,
            sessions = listOf(
                RemoteIdentitySession(
                    id = SESSION_ID,
                    accountId = ACCOUNT_ID,
                    accountEmail = "member@example.test",
                    deviceId = DEVICE_ID,
                    deviceName = "  Pixel  ",
                    clientKind = "mobile",
                    createdAt = "2026-08-12T10:00:00Z",
                    lastUsedAt = "2026-08-12T10:30:00Z",
                    expiresAt = "2026-08-12T11:00:00Z",
                    refreshExpiresAt = "2026-11-10T10:00:00Z",
                    revokedAt = null,
                    current = true,
                ),
            ),
            devices = listOf(
                RemoteIdentityDevice(
                    id = DEVICE_ID,
                    accountId = ACCOUNT_ID,
                    accountEmail = "member@example.test",
                    displayName = "  Pixel  ",
                    platform = "android",
                    appVersion = "0.2",
                    apiVersion = "v1",
                    lastSeenAt = "2026-08-12T10:30:00Z",
                    revokedAt = null,
                    createdAt = "2026-08-11T10:00:00Z",
                    current = true,
                ),
            ),
        )

        assertEquals("Pixel", snapshot.sessions.single().deviceName)
        assertEquals("Pixel", snapshot.devices.single().displayName)
        assertTrue(snapshot.sessions.single().current)
        assertTrue(snapshot.devices.single().current)
    }

    @Test
    fun snapshotRejectsCrossAccountAndMalformedServerData() {
        val session = RemoteIdentitySession(
            id = SESSION_ID,
            accountId = "019ff900-0000-7000-8000-000000000099",
            accountEmail = "other@example.test",
            deviceId = null,
            deviceName = null,
            clientKind = "web",
            createdAt = "2026-08-12T10:00:00Z",
            lastUsedAt = null,
            expiresAt = "2026-08-12T11:00:00Z",
            refreshExpiresAt = null,
            revokedAt = null,
            current = false,
        )

        assertThrows(IllegalArgumentException::class.java) {
            accountSecuritySnapshot(ACCOUNT_ID, listOf(session), emptyList())
        }
        assertThrows(IllegalArgumentException::class.java) {
            accountSecuritySnapshot(
                ACCOUNT_ID,
                listOf(session.copy(accountId = ACCOUNT_ID, createdAt = "not-a-time")),
                emptyList(),
            )
        }
    }

    @Test
    fun revocationTargetsFailClosedForCurrentRevokedOrMissingRecords() {
        val activeSession = AccountSession(
            id = SESSION_ID,
            deviceName = "Phone",
            clientKind = "mobile",
            createdAt = 1,
            lastUsedAt = 2,
            expiresAt = 3,
            refreshExpiresAt = 4,
            revokedAt = null,
            current = true,
        )
        val activeDevice = AccountDevice(
            id = DEVICE_ID,
            displayName = "Phone",
            platform = "android",
            appVersion = null,
            lastSeenAt = 2,
            revokedAt = null,
            createdAt = 1,
            current = false,
        )
        val snapshot = AccountSecuritySnapshot(
            sessions = listOf(activeSession),
            devices = listOf(activeDevice),
        )

        assertThrows(IllegalArgumentException::class.java) {
            revocableAccountSession(snapshot, SESSION_ID)
        }
        assertThrows(IllegalArgumentException::class.java) {
            revocableAccountDevice(snapshot, DEVICE_ID, DEVICE_ID)
        }
        assertThrows(IllegalArgumentException::class.java) {
            revocableAccountSession(snapshot, "019ff900-0000-7000-8000-000000000099")
        }
        assertThrows(IllegalArgumentException::class.java) {
            revocableAccountDevice(
                snapshot.copy(devices = listOf(activeDevice.copy(revokedAt = 4))),
                DEVICE_ID,
                "",
            )
        }
    }

    private companion object {
        const val ACCOUNT_ID = "019ff900-0000-7000-8000-000000000010"
        const val SESSION_ID = "019ff900-0000-7000-8000-000000000011"
        const val DEVICE_ID = "019ff900-0000-7000-8000-000000000012"
    }
}
