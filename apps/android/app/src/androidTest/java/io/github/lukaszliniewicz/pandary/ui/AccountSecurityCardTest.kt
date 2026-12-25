package io.github.lukaszliniewicz.pandary.ui

import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.junit4.v2.createComposeRule
import androidx.compose.ui.test.onNodeWithTag
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import io.github.lukaszliniewicz.pandary.sync.AccountDevice
import io.github.lukaszliniewicz.pandary.sync.AccountSecuritySnapshot
import io.github.lukaszliniewicz.pandary.sync.AccountSession
import io.github.lukaszliniewicz.pandary.ui.screens.AccountSecurityCard
import io.github.lukaszliniewicz.pandary.ui.theme.PandaryTheme
import org.junit.Assert.assertEquals
import org.junit.Rule
import org.junit.Test

class AccountSecurityCardTest {
    @get:Rule
    val compose = createComposeRule()

    @Test
    fun currentPhoneCannotBeRevokedAndOtherSessionNeedsConfirmation() {
        var revokedSession: String? = null
        compose.setContent {
            PandaryTheme {
                AccountSecurityCard(
                    state = AccountSecurityUiState(
                        loaded = true,
                        snapshot = AccountSecuritySnapshot(
                            sessions = listOf(
                                AccountSession(
                                    id = SESSION_ID,
                                    deviceName = "Firefox on laptop",
                                    clientKind = "web",
                                    createdAt = 1_754_992_800_000,
                                    lastUsedAt = 1_754_994_600_000,
                                    expiresAt = 1_754_996_400_000,
                                    refreshExpiresAt = null,
                                    revokedAt = null,
                                    current = false,
                                ),
                            ),
                            devices = listOf(
                                AccountDevice(
                                    id = DEVICE_ID,
                                    displayName = "This Pixel",
                                    platform = "android",
                                    appVersion = "0.2",
                                    lastSeenAt = 1_754_994_600_000,
                                    revokedAt = null,
                                    createdAt = 1_754_906_400_000,
                                    current = true,
                                ),
                            ),
                        ),
                    ),
                    onRefresh = {},
                    onRevokeSession = { revokedSession = it },
                    onRevokeDevice = {},
                )
            }
        }

        compose.onNodeWithText("Signed in on 1 device").assertIsDisplayed()
        compose.onNodeWithTag("toggle-account-devices").performClick()
        compose.onNodeWithText("Firefox on laptop").assertIsDisplayed()
        compose.onNodeWithText("This Pixel").assertIsDisplayed()
        compose.onNodeWithText("Current").assertIsDisplayed()
        compose.onNodeWithText("Revoke").performClick()
        compose.onNodeWithText("End session?").assertIsDisplayed()
        compose.onNodeWithTag("confirm-account-revocation").performClick()
        compose.runOnIdle { assertEquals(SESSION_ID, revokedSession) }
        compose.onNodeWithText("End session?").assertDoesNotExist()
    }

    private companion object {
        const val SESSION_ID = "019ff900-0000-7000-8000-000000000011"
        const val DEVICE_ID = "019ff900-0000-7000-8000-000000000012"
    }
}
