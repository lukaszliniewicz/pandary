package io.github.lukaszliniewicz.pandary.ui

import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.assertIsEnabled
import androidx.compose.ui.test.assertIsNotEnabled
import androidx.compose.ui.test.assertTextContains
import androidx.compose.ui.test.junit4.v2.createComposeRule
import androidx.compose.ui.test.onNodeWithTag
import androidx.compose.ui.test.performClick
import androidx.compose.ui.test.performScrollTo
import androidx.compose.ui.test.performTextInput
import io.github.lukaszliniewicz.pandary.discovery.ServerDiscoveryState
import io.github.lukaszliniewicz.pandary.sync.PrinterServerState
import io.github.lukaszliniewicz.pandary.ui.screens.AccountScreen
import io.github.lukaszliniewicz.pandary.ui.theme.PandaryTheme
import org.junit.Rule
import org.junit.Test

class CredentialDialogTest {
    @get:Rule
    val compose = createComposeRule()

    @Test
    fun aRefusedSignInKeepsTheFormAndAnAcceptedOneClosesIt() {
        // An earlier account is remembered, and connecting clears it from the server state.
        var server by mutableStateOf(
            PrinterServerState(
                serverUrl = "https://old.example",
                accountEmail = "old@example.test",
            ),
        )
        var attempt by mutableStateOf(CredentialAttemptState())
        showAccount(
            server = { server },
            attempt = { attempt },
            onAttempt = { attempt = it },
            onServer = { server = it },
        )

        compose.onNodeWithTag("connect-server").performClick()
        compose.onNodeWithTag("server-password-field").performScrollTo()
            .performTextInput("wrong password")
        compose.onNodeWithTag("server-login-submit").performClick()
        compose.onNodeWithTag("server-login-submit").assertIsNotEnabled()

        compose.runOnIdle {
            attempt = CredentialAttemptState(error = "The password is not correct.")
        }
        compose.onNodeWithTag("credential-attempt-error").assertIsDisplayed()
        compose.onNodeWithTag("server-email-field").assertTextContains("old@example.test")
        compose.onNodeWithTag("server-login-submit").assertIsEnabled()

        compose.runOnIdle { attempt = CredentialAttemptState(succeeded = true) }
        compose.onNodeWithTag("server-login-dialog").assertDoesNotExist()
    }

    @Test
    fun aFormRestoredOverASignedInAccountCloses() {
        var server by mutableStateOf(PrinterServerState())
        showAccount(server = { server }, attempt = { CredentialAttemptState() })
        compose.onNodeWithTag("connect-server").performClick()
        compose.onNodeWithTag("server-login-dialog").assertIsDisplayed()

        compose.runOnIdle {
            server = PrinterServerState(status = "connected", authenticated = true)
        }

        compose.onNodeWithTag("server-login-dialog").assertDoesNotExist()
    }

    private fun showAccount(
        server: () -> PrinterServerState,
        attempt: () -> CredentialAttemptState,
        onAttempt: (CredentialAttemptState) -> Unit = {},
        onServer: (PrinterServerState) -> Unit = {},
    ) {
        compose.setContent {
            PandaryTheme {
                AccountScreen(
                    serverState = server(),
                    serverDiscoveryState = ServerDiscoveryState(),
                    ownerSetupState = OwnerSetupUiState(),
                    accountSecurityState = AccountSecurityUiState(),
                    credentialAttempt = attempt(),
                    onLeaveCredentialAttempt = { onAttempt(CredentialAttemptState()) },
                    onConnectServer = { url, _, _, _, _, _, _ ->
                        onAttempt(CredentialAttemptState(running = true))
                        onServer(PrinterServerState(status = "connecting", serverUrl = url))
                    },
                    onRemovePrivateCaPairing = { _, _ -> },
                    onStartServerDiscovery = {},
                    onStopServerDiscovery = {},
                    onChangeServerPassword = { _, _ -> },
                    onSyncServer = {},
                    onDisconnectServer = {},
                    onRefreshAccountSecurity = {},
                    onRevokeAccountSession = {},
                    onRevokeAccountDevice = {},
                    onInspectOwnerSetup = {},
                    onRefreshOwnerSetup = {},
                    onSubmitOwnerSetup = { _, _, _, _, _ -> },
                    onClearOwnerSetup = {},
                )
            }
        }
    }
}
