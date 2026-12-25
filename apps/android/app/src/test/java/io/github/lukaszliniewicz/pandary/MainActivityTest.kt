package io.github.lukaszliniewicz.pandary

import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class MainActivityTest {
    @Test
    fun recoveryAuthCallbackRequiresTheCurrentForegroundWorkspaceAndPrompt() {
        assertTrue(
            recoveryAuthCallbackMayUnlock(
                promptToken = 3L,
                currentToken = 3L,
                destinationWorkspaceId = "workspace-a",
                expectedWorkspaceId = "workspace-a",
                hostInForeground = true,
                lifecycleStarted = true,
                authenticated = true,
                activeWorkspaceId = "workspace-a",
            ),
        )
        assertFalse(valid(token = 2L))
        assertFalse(valid(hostInForeground = false))
        assertFalse(valid(lifecycleStarted = false))
        assertFalse(valid(authenticated = false))
        assertFalse(valid(activeWorkspaceId = "workspace-b"))
        assertFalse(valid(destinationWorkspaceId = null))
    }

    @Test
    fun sameDestinationCanUnlockAgainAfterBackgroundClearAndResume() {
        val destinationWorkspaceId = "workspace-a"
        assertFalse(
            valid(destinationWorkspaceId = destinationWorkspaceId, hostInForeground = false),
        )
        assertTrue(valid(destinationWorkspaceId = destinationWorkspaceId, hostInForeground = true))
    }

    @Test
    fun hostStopClearsOnlyForARealBackgroundTransition() {
        assertTrue(shouldClearRecoveryForHostStop(isChangingConfigurations = false))
        assertFalse(shouldClearRecoveryForHostStop(isChangingConfigurations = true))
    }

    private fun valid(
        token: Long = 3L,
        destinationWorkspaceId: String? = "workspace-a",
        hostInForeground: Boolean = true,
        lifecycleStarted: Boolean = true,
        authenticated: Boolean = true,
        activeWorkspaceId: String? = "workspace-a",
    ) = recoveryAuthCallbackMayUnlock(
        promptToken = token,
        currentToken = 3L,
        destinationWorkspaceId = destinationWorkspaceId,
        expectedWorkspaceId = "workspace-a",
        hostInForeground = hostInForeground,
        lifecycleStarted = lifecycleStarted,
        authenticated = authenticated,
        activeWorkspaceId = activeWorkspaceId,
    )
}
