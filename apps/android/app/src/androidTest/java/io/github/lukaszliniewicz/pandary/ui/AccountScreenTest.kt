package io.github.lukaszliniewicz.pandary.ui

import androidx.compose.runtime.mutableStateOf
import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.junit4.v2.createComposeRule
import androidx.compose.ui.test.onNodeWithTag
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import io.github.lukaszliniewicz.pandary.discovery.ServerDiscoveryState
import io.github.lukaszliniewicz.pandary.sync.MobileBootstrapTarget
import io.github.lukaszliniewicz.pandary.sync.MobileWorkspaceMembership
import io.github.lukaszliniewicz.pandary.sync.PrinterServerState
import io.github.lukaszliniewicz.pandary.ui.AccountSecurityUiState
import io.github.lukaszliniewicz.pandary.ui.OwnerSetupUiState
import io.github.lukaszliniewicz.pandary.ui.screens.AccountScreen
import io.github.lukaszliniewicz.pandary.ui.screens.ServerConnectionCard
import io.github.lukaszliniewicz.pandary.ui.screens.WorkspaceSwitcherCard
import io.github.lukaszliniewicz.pandary.ui.theme.PandaryTheme
import org.junit.Assert.assertEquals
import org.junit.Rule
import org.junit.Test

class AccountScreenTest {
    @get:Rule
    val compose = createComposeRule()

    @Test
    fun signedOutAccountRouteStartsDiscoveryAndPresentsSeparateConnectionActions() {
        var scans = 0
        compose.setContent {
            PandaryTheme {
                AccountScreen(
                    serverState = PrinterServerState(),
                    serverDiscoveryState = ServerDiscoveryState(),
                    ownerSetupState = OwnerSetupUiState(),
                    accountSecurityState = AccountSecurityUiState(),
                    onConnectServer = { _, _, _, _, _, _, _ -> },
                    onRemovePrivateCaPairing = { _, _ -> },
                    onStartServerDiscovery = { scans += 1 },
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

        compose.onNodeWithText("Pandary account").assertIsDisplayed()
        compose.onNodeWithText("Connect server").assertIsDisplayed()
        compose.onNodeWithText("Scan connection QR").assertIsDisplayed()
        compose.onNodeWithText("Search nearby servers").assertIsDisplayed()
        compose.onNodeWithText(
            "Nearby search finds advertised internal-LAN servers. Domain servers are connected " +
                "by connection QR or exact public HTTPS address. Use Connect server to select " +
                "a remembered paired server.",
        ).assertIsDisplayed()
        compose.runOnIdle { assertEquals(1, scans) }
    }

    @Test
    fun signedOutCardKeepsConnectionQrAndLanSearchCallbacksSeparate() {
        var connections = 0
        var pairingQrScans = 0
        var nearbySearches = 0
        compose.setContent {
            PandaryTheme {
                ServerConnectionCard(
                    state = PrinterServerState(),
                    discoveryState = ServerDiscoveryState(),
                    onConnect = { connections += 1 },
                    onScanPairingQr = { pairingQrScans += 1 },
                    onSearchNearbyServers = { nearbySearches += 1 },
                    onChangePassword = {},
                    onSync = {},
                    onDisconnect = {},
                )
            }
        }

        compose.onNodeWithTag("connect-server").performClick()
        compose.onNodeWithTag("scan-pairing-qr-from-account").performClick()
        compose.onNodeWithTag("search-nearby-servers").performClick()

        compose.runOnIdle {
            assertEquals(1, connections)
            assertEquals(1, pairingQrScans)
            assertEquals(1, nearbySearches)
        }
    }

    @Test
    fun signedInAccountRouteShowsIdentityWithoutOpeningLogin() {
        compose.setContent {
            PandaryTheme {
                AccountScreen(
                    serverState = PrinterServerState(
                        status = "connected",
                        serverUrl = "https://pandary.example",
                        authenticated = true,
                        accountEmail = "member@example.test",
                        workspaceName = "Garage",
                    ),
                    serverDiscoveryState = ServerDiscoveryState(),
                    ownerSetupState = OwnerSetupUiState(),
                    accountSecurityState = AccountSecurityUiState(),
                    onConnectServer = { _, _, _, _, _, _, _ -> },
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

        compose.onNodeWithText("Pandary account").assertIsDisplayed()
        compose.onNodeWithText("member@example.test").assertIsDisplayed()
        compose.onNodeWithText("Workspace: Garage (member)").assertIsDisplayed()
        compose.onNodeWithText("Connect Pandary server").assertDoesNotExist()
    }

    @Test
    fun workspaceCardDistinguishesCurrentMembershipAndSwitchAction() {
        var requestedWorkspace: String? = null
        compose.setContent {
            PandaryTheme {
                WorkspaceSwitcherCard(
                    state = WorkspaceSwitcherUiState(
                        loaded = true,
                        memberships = listOf(
                            MobileWorkspaceMembership(
                                id = "11111111-1111-4111-8111-111111111111",
                                name = "Home",
                                slug = "home",
                                role = "owner",
                                membershipId = "22222222-2222-4222-8222-222222222222",
                                membershipVersion = 1,
                                current = true,
                            ),
                            MobileWorkspaceMembership(
                                id = "33333333-3333-4333-8333-333333333333",
                                name = "Workshop",
                                slug = "workshop",
                                role = "member",
                                membershipId = "44444444-4444-4444-8444-444444444444",
                                membershipVersion = 1,
                                current = false,
                            ),
                        ),
                    ),
                    onRefresh = {},
                    onSwitch = { requestedWorkspace = it },
                )
            }
        }

        compose.onNodeWithText("Current · owner").assertIsDisplayed()
        compose.onNodeWithText("Workshop").assertIsDisplayed()
        compose.onNodeWithText("Switch").performClick()
        compose.runOnIdle {
            assertEquals("33333333-3333-4333-8333-333333333333", requestedWorkspace)
        }
    }

    @Test
    fun leavingAndReturningAccountScreenPreservesInFlightOwnerSetupWithoutClearing() {
        val visible = mutableStateOf(true)
        var clears = 0
        val ownerSetup = OwnerSetupUiState(
            MobileBootstrapTarget.PublicPki("https://pandary.example.test"),
            OwnerSetupPhase.Submitting,
        )
        compose.setContent {
            if (visible.value) {
                PandaryTheme {
                    AccountScreen(
                        serverState = PrinterServerState(),
                        serverDiscoveryState = ServerDiscoveryState(),
                        ownerSetupState = ownerSetup,
                        accountSecurityState = AccountSecurityUiState(),
                        onConnectServer = { _, _, _, _, _, _, _ -> },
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
                        onClearOwnerSetup = { clears += 1 },
                    )
                }
            }
        }

        compose.onNodeWithText("Creating first owner").assertIsDisplayed()
        compose.runOnIdle { visible.value = false }
        compose.runOnIdle { assertEquals(0, clears) }
        compose.runOnIdle { visible.value = true }
        compose.onNodeWithText("Creating first owner").assertIsDisplayed()
        compose.runOnIdle { assertEquals(0, clears) }
    }
}
