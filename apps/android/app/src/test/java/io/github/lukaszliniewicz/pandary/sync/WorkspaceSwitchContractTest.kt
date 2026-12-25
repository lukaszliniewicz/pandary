package io.github.lukaszliniewicz.pandary.sync

import org.junit.Assert.assertEquals
import org.junit.Assert.assertThrows
import org.junit.Test

class WorkspaceSwitchContractTest {
    @Test
    fun membershipsRequireOneExactCurrentWorkspace() {
        val memberships = listOf(
            membership(WORKSPACE_A, current = true),
            membership(WORKSPACE_B, current = false),
        )

        assertEquals(memberships, validatedWorkspaceMemberships(session(), memberships))
        assertThrows(IllegalArgumentException::class.java) {
            validatedWorkspaceMemberships(
                session(),
                memberships.map { it.copy(current = false) },
            )
        }
        assertThrows(IllegalArgumentException::class.java) {
            validatedWorkspaceMemberships(
                session(),
                listOf(membership(WORKSPACE_B, current = true)),
            )
        }
    }

    @Test
    fun switchAuthenticationMustStayOnTheAccountAndExactTarget() {
        val target = membership(WORKSPACE_B, current = false).copy(role = "admin")
        val auth = authentication(target).copy(role = "admin")

        assertEquals(NEW_DEVICE_ID, validatedWorkspaceSwitchDeviceId(session(), target, auth))
        assertThrows(IllegalArgumentException::class.java) {
            validatedWorkspaceSwitchDeviceId(
                session(),
                target,
                auth.copy(workspace = auth.workspace.copy(id = WORKSPACE_C)),
            )
        }
        assertThrows(IllegalArgumentException::class.java) {
            validatedWorkspaceSwitchDeviceId(session(), target, auth.copy(deviceId = OLD_DEVICE_ID))
        }
    }

    private fun session() = StoredServerSession(
        serverUrl = "https://pandary.example.test",
        accessToken = "old-access",
        expiresAt = Long.MAX_VALUE,
        accountEmail = "owner@example.test",
        workspaceName = "A",
        accountId = ACCOUNT_ID,
        workspaceId = WORKSPACE_A,
        deviceId = OLD_DEVICE_ID,
        refreshToken = "old-refresh",
        refreshExpiresAt = Long.MAX_VALUE,
        role = "owner",
    )

    private fun membership(id: String, current: Boolean) = MobileWorkspaceMembership(
        id = id,
        name = if (id == WORKSPACE_A) "A" else "B",
        slug = if (id == WORKSPACE_A) "a" else "b",
        role = "owner",
        membershipId = if (id == WORKSPACE_A) MEMBERSHIP_A else MEMBERSHIP_B,
        membershipVersion = 1,
        current = current,
    )

    private fun authentication(target: MobileWorkspaceMembership) = MobileAuthResponse(
        account = RemoteAccount(ACCOUNT_ID, "owner@example.test"),
        workspace = RemoteWorkspace(target.id, target.name, target.slug),
        deviceId = NEW_DEVICE_ID,
        expiresAt = "2030-01-01T00:00:00Z",
        refreshExpiresAt = "2030-02-01T00:00:00Z",
        role = target.role,
        accessToken = "new-access",
        refreshToken = "new-refresh",
        tokenType = "bearer",
    )

    private companion object {
        const val ACCOUNT_ID = "11111111-1111-4111-8111-111111111111"
        const val WORKSPACE_A = "22222222-2222-4222-8222-222222222222"
        const val WORKSPACE_B = "33333333-3333-4333-8333-333333333333"
        const val WORKSPACE_C = "44444444-4444-4444-8444-444444444444"
        const val MEMBERSHIP_A = "55555555-5555-4555-8555-555555555555"
        const val MEMBERSHIP_B = "66666666-6666-4666-8666-666666666666"
        const val OLD_DEVICE_ID = "77777777-7777-4777-8777-777777777777"
        const val NEW_DEVICE_ID = "88888888-8888-4888-8888-888888888888"
    }
}
