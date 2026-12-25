package io.github.lukaszliniewicz.pandary.ui

import android.content.res.Configuration
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.compose.ui.platform.LocalConfiguration
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.assertIsEnabled
import androidx.compose.ui.test.assertIsNotEnabled
import androidx.compose.ui.test.assertTextContains
import androidx.compose.ui.test.junit4.v2.createComposeRule
import androidx.compose.ui.test.onNodeWithContentDescription
import androidx.compose.ui.test.onNodeWithTag
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import androidx.compose.ui.test.performScrollTo
import androidx.compose.ui.test.performTextReplacement
import androidx.compose.ui.unit.Density
import io.github.lukaszliniewicz.pandary.discovery.CompatibleUntrustedServer
import io.github.lukaszliniewicz.pandary.discovery.CredentialAuthorizedServer
import io.github.lukaszliniewicz.pandary.discovery.NearbyPandaryServer
import io.github.lukaszliniewicz.pandary.discovery.ServerDiscoveryState
import io.github.lukaszliniewicz.pandary.sync.MobileBootstrapTarget
import io.github.lukaszliniewicz.pandary.sync.MobileLoginTrust
import io.github.lukaszliniewicz.pandary.sync.PrinterServerState
import io.github.lukaszliniewicz.pandary.ui.screens.ServerLoginDialog
import io.github.lukaszliniewicz.pandary.ui.screens.ServerLoginLaunchMode
import io.github.lukaszliniewicz.pandary.ui.screens.consumeServerLoginLaunchMode
import io.github.lukaszliniewicz.pandary.ui.theme.PandaryTheme
import java.util.UUID
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test

class ServerLoginDialogTest {
    @get:Rule
    val compose = createComposeRule()

    @Test
    fun landscapeServerLoginKeepsCredentialsAndActionsReachable() {
        val landscape = Configuration().apply { orientation = Configuration.ORIENTATION_LANDSCAPE }
        compose.setContent {
            CompositionLocalProvider(LocalConfiguration provides landscape) {
                PandaryTheme {
                    ServerLoginDialog(
                        state = PrinterServerState(),
                        discoveryState = ServerDiscoveryState(),
                        onScan = {},
                        onDismiss = {},
                        onConnect = { _, _, _, _, _, _, _ -> },
                        onRemovePrivateCaPairing = { _, _ -> },
                    )
                }
            }
        }

        compose.onNodeWithTag("server-login-body").assertIsDisplayed()
        compose.onNodeWithTag("server-url-field").assertIsDisplayed()
        compose.onNodeWithTag("server-email-field").assertIsDisplayed()
        compose.onNodeWithTag("server-password-field").assertIsDisplayed()
        compose.onNodeWithTag("server-login-submit").assertIsDisplayed()
        compose.onNodeWithText("Cancel").assertIsDisplayed()
        saveVisualEvidence("login-controls", compose.onNodeWithTag("server-login-dialog"))
    }

    @Test
    fun theCodeStepSendsThePasswordAndTheCodeTogether() {
        var attempt by mutableStateOf(CredentialAttemptState())
        val sent = mutableListOf<Pair<String, String?>>()
        compose.setContent {
            PandaryTheme {
                ServerLoginDialog(
                    state = PrinterServerState(),
                    discoveryState = ServerDiscoveryState(),
                    attempt = attempt,
                    onScan = {},
                    onDismiss = {},
                    onConnect = { _, _, password, _, _, _, code ->
                        sent += password to code
                        attempt = CredentialAttemptState(
                            error = "That code does not work.".takeIf { code != null },
                            codeRequired = true,
                        )
                    },
                    onRemovePrivateCaPairing = { _, _ -> },
                )
            }
        }
        compose.onNodeWithTag("server-url-field")
            .performScrollTo().performTextReplacement("https://pandary.example.test")
        compose.onNodeWithTag("server-email-field")
            .performScrollTo().performTextReplacement("owner@example.test")
        compose.onNodeWithTag("server-password-field")
            .performScrollTo().performTextReplacement("correct horse")
        compose.onNodeWithTag("server-login-submit").performClick()

        compose.onNodeWithTag("server-login-code-submit").assertIsNotEnabled()
        saveVisualEvidence("login-code", compose.onNodeWithTag("server-login-code-dialog"))
        compose.onNodeWithTag("server-login-code").performTextReplacement("000000")
        compose.onNodeWithTag("server-login-code-submit").performClick()

        compose.onNodeWithText("That code does not work.").assertIsDisplayed()
        compose.onNodeWithTag("server-login-code-submit").assertIsNotEnabled()
        compose.onNodeWithTag("server-login-code-kind").performClick()
        compose.onNodeWithTag("server-login-code").performTextReplacement("ABCDE-FGHJK")
        compose.onNodeWithTag("server-login-code-submit").performClick()

        assertEquals(
            listOf(
                "correct horse" to null,
                "correct horse" to "000000",
                "correct horse" to "ABCDE-FGHJK",
            ),
            sent,
        )
    }

    @Test
    fun largeFontPortraitLoginScrollsRequiredFieldsWithoutActionOverlap() {
        val largePortrait = Configuration().apply {
            orientation = Configuration.ORIENTATION_PORTRAIT
            fontScale = 1.45f
            screenWidthDp = 360
            screenHeightDp = 800
        }
        compose.setContent {
            val density = LocalDensity.current.density
            CompositionLocalProvider(
                LocalConfiguration provides largePortrait,
                LocalDensity provides Density(density, largePortrait.fontScale),
            ) {
                PandaryTheme {
                    ServerLoginDialog(
                        state = PrinterServerState(),
                        discoveryState = ServerDiscoveryState(),
                        onScan = {},
                        onDismiss = {},
                        onConnect = { _, _, _, _, _, _, _ -> },
                        onRemovePrivateCaPairing = { _, _ -> },
                    )
                }
            }
        }

        val body = compose.onNodeWithTag("server-login-body").fetchSemanticsNode().boundsInRoot
        val submit = compose.onNodeWithTag("server-login-submit").fetchSemanticsNode().boundsInRoot
        val cancel = compose.onNodeWithTag("server-login-cancel").fetchSemanticsNode().boundsInRoot
        val actions = listOf(submit, cancel)
        val actionTop = actions.minOf { it.top }
        assertTrue("scroll body must finish before fixed actions", body.bottom <= actionTop)

        listOf("server-url-field", "server-email-field", "server-password-field").forEach { tag ->
            compose.onNodeWithTag(tag).performScrollTo()
            val field = compose.onNodeWithTag(
                tag,
            ).assertIsDisplayed().fetchSemanticsNode().boundsInRoot
            actions.forEach { action ->
                assertTrue(
                    "$tag must not be obscured by a fixed action",
                    field.bottom <= action.top || field.top >= action.bottom,
                )
            }
        }
        compose.onNodeWithTag("server-login-submit").assertIsDisplayed()
        compose.onNodeWithTag("server-login-cancel").assertIsDisplayed()
        saveVisualEvidence("login-enlarged-text", compose.onNodeWithTag("server-login-dialog"))
    }

    @Test
    fun selectingPreviouslyPairedServerCarriesItsIdentityIntoExplicitSignIn() {
        val id = UUID.randomUUID().toString()
        var selectedUrl: String? = null
        var selectedId: String? = null
        compose.setContent {
            PandaryTheme {
                ServerLoginDialog(
                    state = PrinterServerState(),
                    discoveryState = ServerDiscoveryState(
                        credentialAuthorizedServers = listOf(
                            CredentialAuthorizedServer(
                                NearbyPandaryServer(
                                    serviceName = "Pandary Garage",
                                    instanceId = id,
                                    serverUrl = "http://192.168.1.164:8080",
                                    secure = false,
                                    version = "0.1.0",
                                ),
                            ),
                        ),
                    ),
                    onScan = {},
                    onDismiss = {},
                    onConnect = { url, _, _, instanceId, _, _, _ ->
                        selectedUrl = url
                        selectedId = instanceId
                    },
                    onRemovePrivateCaPairing = { _, _ -> },
                )
            }
        }

        compose.onNodeWithTag("server-connection-options").performScrollTo().performClick()

        compose.onNodeWithTag("paired-nearby-server-$id").performScrollTo().performClick()
        compose.onNodeWithTag("server-url-field")
            .assertTextContains("192.168.1.164", substring = true)
        compose.onNodeWithTag(
            "server-email-field",
        ).performScrollTo().performTextReplacement("user@example.test")
        compose.onNodeWithTag(
            "server-password-field",
        ).performScrollTo().performTextReplacement("password1234")
        compose.onNodeWithText("Sign in & sync").performClick()

        assertEquals("http://192.168.1.164:8080", selectedUrl)
        assertEquals(id, selectedId)
    }

    @Test
    fun editingManualAddressClearsDiscoveredIdentity() {
        val id = UUID.randomUUID().toString()
        var selectedId: String? = "not-called"
        compose.setContent {
            PandaryTheme {
                ServerLoginDialog(
                    state = PrinterServerState(),
                    discoveryState = ServerDiscoveryState(
                        credentialAuthorizedServers = listOf(
                            CredentialAuthorizedServer(
                                NearbyPandaryServer(
                                    serviceName = "Pandary Garage",
                                    instanceId = id,
                                    serverUrl = "https://pandary.local",
                                    secure = true,
                                    version = "0.1.0",
                                ),
                            ),
                        ),
                    ),
                    onScan = {},
                    onDismiss = {},
                    onConnect = { _, _, _, instanceId, _, _, _ -> selectedId = instanceId },
                    onRemovePrivateCaPairing = { _, _ -> },
                )
            }
        }

        compose.onNodeWithTag("server-connection-options").performScrollTo().performClick()

        compose.onNodeWithTag("paired-nearby-server-$id").performScrollTo().performClick()
        compose.onNodeWithTag("server-url-field").performScrollTo()
            .performTextReplacement("https://pandary-manual.example")
        compose.onNodeWithTag(
            "server-email-field",
        ).performScrollTo().performTextReplacement("user@example.test")
        compose.onNodeWithTag(
            "server-password-field",
        ).performScrollTo().performTextReplacement("password1234")
        compose.onNodeWithText("Sign in & sync").performClick()

        assertNull(selectedId)
    }

    @Test
    fun compatibleUnpairedDiscoveryCannotPrefillOrEnableCredentialSignIn() {
        val id = UUID.randomUUID().toString()
        var connectCalls = 0
        compose.setContent {
            PandaryTheme {
                ServerLoginDialog(
                    state = PrinterServerState(),
                    discoveryState = ServerDiscoveryState(
                        compatibleUntrustedServers = listOf(
                            CompatibleUntrustedServer(
                                NearbyPandaryServer(
                                    serviceName = "Pandary Garage",
                                    instanceId = id,
                                    serverUrl = "https://attacker.example.test",
                                    secure = true,
                                    version = "0.1.0",
                                ),
                            ),
                        ),
                    ),
                    onScan = {},
                    onDismiss = {},
                    onConnect = { _, _, _, _, _, _, _ -> connectCalls += 1 },
                    onRemovePrivateCaPairing = { _, _ -> },
                )
            }
        }

        compose.onNodeWithTag("server-connection-options").performScrollTo().performClick()

        compose.onNodeWithText(
            "1 compatible nearby server was found but is not trusted or selected automatically.",
        )
            .assertExists()
        compose.onNodeWithTag("paired-nearby-server-$id").assertDoesNotExist()
        compose.onNodeWithText("attacker.example.test", substring = true).assertDoesNotExist()
        compose.onNodeWithTag(
            "server-email-field",
        ).performScrollTo().performTextReplacement("user@example.test")
        compose.onNodeWithTag(
            "server-password-field",
        ).performScrollTo().performTextReplacement("password1234")
        compose.onNodeWithText("Sign in & sync").assertIsNotEnabled()
        compose.runOnIdle { assertEquals(0, connectCalls) }
    }

    @Test
    fun manuallyTypedPublicHttpsOriginCanStillReachExplicitSignIn() {
        var selectedUrl: String? = null
        var selectedId: String? = "not-called"
        var selectedTrust: MobileLoginTrust? = null
        compose.setContent {
            PandaryTheme {
                ServerLoginDialog(
                    state = PrinterServerState(),
                    discoveryState = ServerDiscoveryState(),
                    onScan = {},
                    onDismiss = {},
                    onConnect = { url, _, _, instanceId, _, trust, _ ->
                        selectedUrl = url
                        selectedId = instanceId
                        selectedTrust = trust
                    },
                    onRemovePrivateCaPairing = { _, _ -> },
                )
            }
        }

        compose.onNodeWithTag("server-url-field").performScrollTo()
            .performTextReplacement("https://pandary.example.test")
        compose.onNodeWithTag(
            "server-email-field",
        ).performScrollTo().performTextReplacement("user@example.test")
        compose.onNodeWithTag(
            "server-password-field",
        ).performScrollTo().performTextReplacement("password1234")
        compose.onNodeWithText("Sign in & sync").performClick()

        assertEquals("https://pandary.example.test", selectedUrl)
        assertNull(selectedId)
        assertEquals(MobileLoginTrust.PlatformPki, selectedTrust)
    }

    @Test
    fun textEntryKeepsTheLoginFrameAndPrimaryActionAvailable() {
        compose.setContent {
            PandaryTheme {
                ServerLoginDialog(
                    state = PrinterServerState(),
                    discoveryState = ServerDiscoveryState(),
                    onScan = {},
                    onDismiss = {},
                    onConnect = { _, _, _, _, _, _, _ -> },
                    onRemovePrivateCaPairing = { _, _ -> },
                )
            }
        }

        compose.onNodeWithTag("server-url-field").performScrollTo()
            .performTextReplacement("https://pandary.example.test")
        compose.onNodeWithTag("server-email-field").performScrollTo()
            .performTextReplacement("owner@example.test")
        compose.onNodeWithTag("server-password-field").performScrollTo()
            .performTextReplacement("correct-horse-battery-staple")

        compose.onNodeWithTag("server-login-dialog").assertIsDisplayed()
        compose.onNodeWithTag("server-email-field")
            .assertTextContains("owner@example.test")
        compose.onNodeWithTag("server-login-submit").assertIsEnabled().assertIsDisplayed()
    }

    @Test
    fun passwordCanBeReviewedAndIsSubmittedExactlyWithoutWorkspaceSelection() {
        val exactPassword = " Spécial phrase 42! "
        var submittedPassword: String? = null
        compose.setContent {
            PandaryTheme {
                ServerLoginDialog(
                    state = PrinterServerState(),
                    discoveryState = ServerDiscoveryState(),
                    onScan = {},
                    onDismiss = {},
                    onConnect = { _, _, password, _, _, _, _ -> submittedPassword = password },
                    onRemovePrivateCaPairing = { _, _ -> },
                )
            }
        }

        compose.onNodeWithText("Workspace slug", substring = true).assertDoesNotExist()
        compose.onNodeWithTag("server-url-field").performScrollTo()
            .performTextReplacement("https://pandary.example.test")
        compose.onNodeWithTag("server-email-field").performScrollTo()
            .performTextReplacement("owner@example.test")
        compose.onNodeWithTag(
            "server-password-field",
        ).performScrollTo().performTextReplacement(exactPassword)
        compose.onNodeWithContentDescription("Show password").performClick()
        compose.onNodeWithContentDescription("Hide password").assertIsDisplayed()
        compose.onNodeWithTag("server-login-submit").performClick()

        compose.runOnIdle { assertEquals(exactPassword, submittedPassword) }
    }

    @Test
    fun selectedSecurePairingCanOpenOwnerSetupWithItsExactStoredIdentity() {
        val id = UUID.randomUUID().toString()
        var target: MobileBootstrapTarget? = null
        compose.setContent {
            PandaryTheme {
                ServerLoginDialog(
                    state = PrinterServerState(),
                    discoveryState = ServerDiscoveryState(
                        credentialAuthorizedServers = listOf(
                            CredentialAuthorizedServer(
                                NearbyPandaryServer(
                                    serviceName = "Pandary Garage",
                                    instanceId = id,
                                    serverUrl = "https://pandary.local",
                                    secure = true,
                                    version = "0.1.0",
                                ),
                            ),
                        ),
                    ),
                    onScan = {},
                    onDismiss = {},
                    onConnect = { _, _, _, _, _, _, _ -> },
                    onRemovePrivateCaPairing = { _, _ -> },
                    onCheckOwnerSetup = { target = it },
                )
            }
        }

        compose.onNodeWithTag("server-connection-options").performScrollTo().performClick()

        compose.onNodeWithTag("paired-nearby-server-$id").performScrollTo().performClick()
        compose.onNodeWithTag(
            "check-owner-setup",
        ).performScrollTo().assertIsEnabled().performClick()

        assertEquals(MobileBootstrapTarget.StoredPairing("https://pandary.local", id), target)
    }

    @Test
    fun debugHttpAndCompatibleUntrustedDiscoveryCannotOpenOwnerSetup() {
        compose.setContent {
            PandaryTheme {
                ServerLoginDialog(
                    state = PrinterServerState(),
                    discoveryState = ServerDiscoveryState(
                        compatibleUntrustedServers = listOf(
                            CompatibleUntrustedServer(
                                NearbyPandaryServer(
                                    serviceName = "Pandary Untrusted",
                                    instanceId = UUID.randomUUID().toString(),
                                    serverUrl = "https://attacker.example.test",
                                    secure = true,
                                    version = "0.1.0",
                                ),
                            ),
                        ),
                    ),
                    onScan = {},
                    onDismiss = {},
                    onConnect = { _, _, _, _, _, _, _ -> },
                    onRemovePrivateCaPairing = { _, _ -> },
                )
            }
        }

        compose.onNodeWithTag("server-connection-options").performScrollTo().performClick()

        compose.onNodeWithTag("check-owner-setup").assertIsNotEnabled()
        compose.onNodeWithTag("server-url-field").performScrollTo()
            .performTextReplacement("http://192.168.1.20:8080")
        compose.onNodeWithTag("check-owner-setup").assertIsNotEnabled()
    }

    @Test
    fun pairingQrLaunchModeIsConsumedBeforeTheDialogRequestsItsExistingScanner() {
        var mode = ServerLoginLaunchMode.PairingQr
        var consumptions = 0
        var scannerRequests = 0

        consumeServerLoginLaunchMode(
            launchMode = mode,
            onLaunchModeConsumed = {
                consumptions += 1
                mode = ServerLoginLaunchMode.Manual
            },
            onRequestPairingQrScanner = { scannerRequests += 1 },
        )
        consumeServerLoginLaunchMode(
            launchMode = mode,
            onLaunchModeConsumed = { consumptions += 1 },
            onRequestPairingQrScanner = { scannerRequests += 1 },
        )

        assertEquals(ServerLoginLaunchMode.Manual, mode)
        assertEquals(1, consumptions)
        assertEquals(1, scannerRequests)
    }

    @Test
    fun lanDiscoveryDoesNotOpenThePairingCameraWithoutAnExplicitQrAction() {
        compose.setContent {
            PandaryTheme {
                ServerLoginDialog(
                    state = PrinterServerState(),
                    discoveryState = ServerDiscoveryState(scanning = true),
                    onScan = {},
                    onDismiss = {},
                    onConnect = { _, _, _, _, _, _, _ -> },
                    onRemovePrivateCaPairing = { _, _ -> },
                )
            }
        }

        compose.onNodeWithTag("scan-pairing-qr").performScrollTo().assertIsDisplayed()
        compose.onNodeWithTag("pairing-qr-camera-preview").assertDoesNotExist()
    }
}
