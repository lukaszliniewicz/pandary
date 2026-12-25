package io.github.lukaszliniewicz.pandary.sync

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotEquals
import org.junit.Assert.assertThrows
import org.junit.Test

class PrinterAgentIdentityTest {
    @Test
    fun `different accounts in one workspace have different agent namespaces`() {
        val owner = session(accountId = OWNER_ACCOUNT_ID, deviceId = DEVICE_A)
        val member = session(accountId = MEMBER_ACCOUNT_ID, deviceId = DEVICE_B)

        assertNotEquals(owner.printAgentSettingBaseKey(), member.printAgentSettingBaseKey())
    }

    @Test
    fun `canonical device rotation keeps the same account agent namespace`() {
        val before = session(accountId = OWNER_ACCOUNT_ID, deviceId = DEVICE_A)
        val after = session(accountId = OWNER_ACCOUNT_ID, deviceId = DEVICE_B)

        assertEquals(before.printAgentSettingBaseKey(), after.printAgentSettingBaseKey())
        assertNotEquals(
            before.printAgentAuthority(WORKSPACE_ID).canonicalDeviceId,
            after.printAgentAuthority(WORKSPACE_ID).canonicalDeviceId,
        )
    }

    @Test
    fun `different server installations have different agent namespaces`() {
        val oldServer = session(serverInstanceId = SERVER_A)
        val replacementServer = session(serverInstanceId = SERVER_B)

        assertNotEquals(
            oldServer.printAgentSettingBaseKey(),
            replacementServer.printAgentSettingBaseKey(),
        )
    }

    @Test
    fun `missing server installation identity fails closed`() {
        val legacy = session(serverInstanceId = null)

        assertThrows(IllegalArgumentException::class.java) {
            legacy.printAgentSettingBaseKey()
        }
    }

    @Test
    fun `queue authority changes across accounts in the same workspace`() {
        val owner = session(accountId = OWNER_ACCOUNT_ID, deviceId = DEVICE_A)
        val member = session(accountId = MEMBER_ACCOUNT_ID, deviceId = DEVICE_B)

        assertNotEquals(owner.printerQueueAuthority(), member.printerQueueAuthority())
    }

    @Test
    fun `qualified authority rejects a mismatched workspace`() {
        val stored = session()

        assertThrows(IllegalArgumentException::class.java) {
            stored.printAgentAuthority("0198d903-704d-7a00-a062-41df48cc9599")
        }
    }

    private fun session(
        serverInstanceId: String? = SERVER_A,
        accountId: String = OWNER_ACCOUNT_ID,
        deviceId: String = DEVICE_A,
    ) = StoredServerSession(
        serverUrl = "https://pandary.invalid",
        accessToken = "access",
        expiresAt = Long.MAX_VALUE,
        accountEmail = "owner@example.test",
        workspaceName = "Field Lab",
        accountId = accountId,
        workspaceId = WORKSPACE_ID,
        deviceId = deviceId,
        serverInstanceId = serverInstanceId,
    )

    companion object {
        private const val SERVER_A = "0198d903-704d-7a00-a062-41df48cc9501"
        private const val SERVER_B = "0198d903-704d-7a00-a062-41df48cc9502"
        private const val WORKSPACE_ID = "0198d903-704d-7a00-a062-41df48cc9503"
        private const val OWNER_ACCOUNT_ID = "0198d903-704d-7a00-a062-41df48cc9504"
        private const val MEMBER_ACCOUNT_ID = "0198d903-704d-7a00-a062-41df48cc9505"
        private const val DEVICE_A = "0198d903-704d-7a00-a062-41df48cc9506"
        private const val DEVICE_B = "0198d903-704d-7a00-a062-41df48cc9507"
    }
}
