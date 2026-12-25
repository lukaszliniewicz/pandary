package io.github.lukaszliniewicz.pandary.ui

import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.semantics.SemanticsProperties
import androidx.compose.ui.semantics.getOrNull
import androidx.compose.ui.test.SemanticsMatcher
import androidx.compose.ui.test.SemanticsNodeInteraction
import androidx.compose.ui.test.assert
import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.assertIsEnabled
import androidx.compose.ui.test.assertIsNotEnabled
import androidx.compose.ui.test.junit4.StateRestorationTester
import androidx.compose.ui.test.junit4.v2.createComposeRule
import androidx.compose.ui.test.onNodeWithContentDescription
import androidx.compose.ui.test.onNodeWithTag
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import androidx.compose.ui.test.performScrollTo
import androidx.compose.ui.test.performTextReplacement
import androidx.compose.ui.text.input.ImeAction
import androidx.test.espresso.Espresso.onView
import androidx.test.espresso.action.ViewActions.pressBack
import androidx.test.espresso.matcher.RootMatchers.isDialog
import androidx.test.espresso.matcher.ViewMatchers.isRoot
import io.github.lukaszliniewicz.pandary.sync.MobileBootstrapCoordinatorState
import io.github.lukaszliniewicz.pandary.sync.MobileBootstrapState
import io.github.lukaszliniewicz.pandary.sync.MobileBootstrapStatus
import io.github.lukaszliniewicz.pandary.sync.MobileBootstrapTarget
import io.github.lukaszliniewicz.pandary.sync.OwnerSignInRecovery
import io.github.lukaszliniewicz.pandary.ui.screens.OwnerSetupDialog
import io.github.lukaszliniewicz.pandary.ui.theme.PandaryTheme
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import org.junit.Assert.assertEquals
import org.junit.Rule
import org.junit.Test

class OwnerSetupDialogTest {
    @get:Rule
    val compose = createComposeRule()

    @Test
    fun availableCodeRequiredShowsMaskedCodeAndOnlyEnablesCompleteSubmission() {
        var submitted = 0
        render(
            available(
                tokenRequired = true,
                detail = "The server rejected the setup code. Enter it again and resubmit.",
            ),
            onSubmit = { submitted += 1 },
        )

        compose.onNodeWithText(ORIGIN).assertIsDisplayed()
        compose.onNodeWithText("Setup expires $EXPIRES_AT").assertIsDisplayed()
        compose.onNodeWithText("The server rejected the setup code. Enter it again and resubmit.")
            .assertIsDisplayed()
        // The dialog body scrolls inside a fixed 320 dp viewport, so lower fields need a scroll.
        compose.onNodeWithTag("owner-setup-capability").performScrollTo().assertIsDisplayed()
        compose.onNodeWithText("10–1,024 characters").performScrollTo().assertIsDisplayed()
        compose.onNodeWithTag("owner-setup-submit").assertIsNotEnabled()
        completeOwnerFields()
        compose.onNodeWithTag("owner-setup-submit").assertIsNotEnabled()
        compose.onNodeWithTag(
            "owner-setup-capability",
        ).performTextReplacement("temporary-test-code")
        compose.onNodeWithTag("owner-setup-submit").assertIsEnabled().performClick()
        compose.runOnIdle { assertEquals(1, submitted) }
    }

    @Test
    fun explicitCodeFreeAvailableStatusOmitsCodeAndShowsBoundOriginAndExpiry() {
        render(available(tokenRequired = false))

        compose.onNodeWithText("Set up first owner").assertIsDisplayed()
        compose.onNodeWithText(ORIGIN).assertIsDisplayed()
        compose.onNodeWithText("Setup expires $EXPIRES_AT").assertIsDisplayed()
        compose.onNodeWithTag("owner-setup-capability").assertDoesNotExist()
        compose.onNodeWithTag("owner-setup-email").performTextReplacement("owner@example.test")
        compose.onNodeWithTag("owner-setup-password").performTextReplacement("123456789")
        compose.onNodeWithTag("owner-setup-workspace").performTextReplacement("Home")
        compose.onNodeWithTag("owner-setup-submit").assertIsNotEnabled()
        compose.onNodeWithTag("owner-setup-password").performTextReplacement("1234567890")
        compose.onNodeWithTag("owner-setup-submit").assertIsEnabled()
    }

    @Test
    fun ownerEmailUsesNextImeActionForEmailEntry() {
        render(available(tokenRequired = false))

        val semantics = compose.onNodeWithTag("owner-setup-email").fetchSemanticsNode().config
        assertEquals(ImeAction.Next, semantics[SemanticsProperties.ImeAction])
    }

    @Test
    fun ownerPasswordAndSetupCodeHaveIndependentVisibilityControls() {
        render(available(tokenRequired = true))

        compose.onNodeWithContentDescription("Show account password")
            .performScrollTo().assertIsDisplayed().performClick()
        compose.onNodeWithContentDescription("Hide account password")
            .performScrollTo().assertIsDisplayed()
        compose.onNodeWithContentDescription("Show server setup code")
            .performScrollTo().assertIsDisplayed().performClick()
        compose.onNodeWithContentDescription("Hide server setup code")
            .performScrollTo().assertIsDisplayed()
        compose.onNodeWithContentDescription("Hide account password")
            .performScrollTo().assertIsDisplayed()
    }

    @Test
    fun oversizeCredentialsStayInvalidInsteadOfBeingSilentlyChangedToValidValues() {
        render(available(tokenRequired = false))
        completeOwnerFields()

        compose.onNodeWithTag("owner-setup-password")
            .performTextReplacement("p".repeat(1_025))
        compose.onNodeWithTag("owner-setup-submit").assertIsNotEnabled()

        compose.onNodeWithTag("owner-setup-password")
            .performTextReplacement("correct-horse-battery-staple")
        compose.onNodeWithTag("owner-setup-email")
            .performTextReplacement("a".repeat(309) + "@example.com")
        compose.onNodeWithTag("owner-setup-submit").assertIsNotEnabled()
    }

    @Test
    fun terminalLifecycleStatesNeverRenderOwnerFieldsAndOfferBoundedRecovery() {
        lateinit var setState: (OwnerSetupUiState) -> Unit
        var refreshes = 0
        var signIns = 0
        compose.setContent {
            var current by remember {
                mutableStateOf(
                    OwnerSetupUiState(TARGET, OwnerSetupPhase.Status(expired())),
                )
            }
            setState = { current = it }
            PandaryTheme {
                OwnerSetupDialog(
                    state = current,
                    onDismiss = {},
                    onRefresh = { refreshes += 1 },
                    onSubmit = { _, _, _, _, _ -> },
                    onSignIn = { signIns += 1 },
                )
            }
        }

        val terminals = listOf(
            "Setup code expired" to expired(),
            "Setup code revoked" to revoked(),
            "Setup code already used" to consumed(),
            "Owner setup unavailable" to unavailable(),
            "Owner already exists" to bootstrapped(),
        )
        terminals.forEach { (title, terminal) ->
            compose.runOnIdle {
                setState(OwnerSetupUiState(TARGET, OwnerSetupPhase.Status(terminal)))
            }
            compose.onNodeWithText(title).assertIsDisplayed()
            compose.onNodeWithTag("owner-setup-email").assertDoesNotExist()
            compose.onNodeWithTag("owner-setup-password").assertDoesNotExist()
            compose.onNodeWithTag("owner-setup-workspace").assertDoesNotExist()
            compose.onNodeWithTag("owner-setup-capability").assertDoesNotExist()
            compose.onNodeWithTag("owner-setup-submit").assertDoesNotExist()
        }
        compose.runOnIdle {
            setState(OwnerSetupUiState(TARGET, OwnerSetupPhase.Status(unavailable())))
        }
        compose.onNodeWithText("Check again").performClick()
        compose.runOnIdle { assertEquals(1, refreshes) }
        compose.runOnIdle {
            setState(
                OwnerSetupUiState(
                    TARGET,
                    OwnerSetupPhase.SignInRequired(
                        OwnerSignInRecovery.CREATED_ELSEWHERE,
                        bootstrapped(),
                    ),
                ),
            )
        }
        compose.onNodeWithText("Sign in").performClick()
        compose.runOnIdle { assertEquals(1, signIns) }
    }

    @Test
    fun setupCapabilityIsNotRestoredButNonsecretFieldsAre() {
        val restorationTester = StateRestorationTester(compose)
        restorationTester.setContent {
            PandaryTheme {
                OwnerSetupDialog(
                    state = OwnerSetupUiState(
                        TARGET,
                        OwnerSetupPhase.Status(available(tokenRequired = true)),
                    ),
                    onDismiss = {},
                    onRefresh = {},
                    onSubmit = { _, _, _, _, _ -> },
                    onSignIn = {},
                )
            }
        }

        compose.onNodeWithTag("owner-setup-email").performTextReplacement("owner@example.test")
        compose.onNodeWithTag(
            "owner-setup-capability",
        ).performTextReplacement("transient-test-code")
        restorationTester.emulateSavedInstanceStateRestore()

        compose.onNodeWithTag("owner-setup-email").assertEditableText("owner@example.test")
        compose.onNodeWithTag("owner-setup-capability").assertEditableText("")
    }

    @Test
    fun changingExactNewPairingTargetClearsTransientSetupCapability() {
        lateinit var setState: (OwnerSetupUiState) -> Unit
        compose.setContent {
            var current by remember {
                mutableStateOf(
                    OwnerSetupUiState(
                        MobileBootstrapTarget.NewPairing(
                            ORIGIN,
                            "public-pairing-a",
                            INSTALLATION_ID,
                        ),
                        OwnerSetupPhase.Status(available(tokenRequired = true)),
                    ),
                )
            }
            setState = { current = it }
            PandaryTheme {
                OwnerSetupDialog(
                    state = current,
                    onDismiss = {},
                    onRefresh = {},
                    onSubmit = { _, _, _, _, _ -> },
                    onSignIn = {},
                )
            }
        }

        compose.onNodeWithTag(
            "owner-setup-capability",
        ).performTextReplacement("transient-test-code")
        compose.runOnIdle {
            setState(
                OwnerSetupUiState(
                    MobileBootstrapTarget.NewPairing(ORIGIN, "public-pairing-b", INSTALLATION_ID),
                    OwnerSetupPhase.Status(available(tokenRequired = true)),
                ),
            )
        }

        compose.onNodeWithTag("owner-setup-capability").assertEditableText("")
    }

    @Test
    fun submittingStateHasNoCloseAffordanceAndIgnoresSystemBack() {
        var dismisses = 0
        compose.setContent {
            PandaryTheme {
                OwnerSetupDialog(
                    state = OwnerSetupUiState(TARGET, OwnerSetupPhase.Submitting),
                    onDismiss = { dismisses += 1 },
                    onRefresh = {},
                    onSubmit = { _, _, _, _, _ -> },
                    onSignIn = {},
                )
            }
        }
        compose.onNodeWithText("Close").assertDoesNotExist()
        // Aimed at the dialog: the activity behind it never gets focus back.
        onView(isRoot()).inRoot(isDialog()).perform(pressBack())
        compose.onNodeWithText("Creating first owner").assertIsDisplayed()
        compose.runOnIdle { assertEquals(0, dismisses) }
    }

    private fun render(state: MobileBootstrapCoordinatorState, onSubmit: () -> Unit = {}) {
        compose.setContent {
            PandaryTheme {
                OwnerSetupDialog(
                    state = OwnerSetupUiState(TARGET, OwnerSetupPhase.Status(state)),
                    onDismiss = {},
                    onRefresh = {},
                    onSubmit = { _, _, _, _, _ -> onSubmit() },
                    onSignIn = {},
                )
            }
        }
    }

    private fun completeOwnerFields() {
        compose.onNodeWithTag("owner-setup-email").performTextReplacement("owner@example.test")
        compose.onNodeWithTag(
            "owner-setup-password",
        ).performTextReplacement("correct-horse-battery-staple")
        compose.onNodeWithTag("owner-setup-workspace").performTextReplacement("Home")
    }

    private fun available(
        tokenRequired: Boolean,
        detail: String? = null,
    ): MobileBootstrapCoordinatorState.Available = MobileBootstrapCoordinatorState.Available(
        status(MobileBootstrapState.AVAILABLE, tokenRequired),
        detail,
    )

    private fun expired(): MobileBootstrapCoordinatorState.Expired =
        MobileBootstrapCoordinatorState.Expired(
            status(MobileBootstrapState.EXPIRED, tokenRequired = true),
        )

    private fun consumed(): MobileBootstrapCoordinatorState.Consumed =
        MobileBootstrapCoordinatorState.Consumed(
            status(MobileBootstrapState.CONSUMED, tokenRequired = true),
        )

    private fun revoked(): MobileBootstrapCoordinatorState.Revoked =
        MobileBootstrapCoordinatorState.Revoked(
            status(MobileBootstrapState.REVOKED, tokenRequired = true),
        )

    private fun unavailable(): MobileBootstrapCoordinatorState.Unavailable =
        MobileBootstrapCoordinatorState.Unavailable(MobileBootstrapStatus.unavailable())

    private fun bootstrapped(): MobileBootstrapCoordinatorState.Bootstrapped =
        MobileBootstrapCoordinatorState.Bootstrapped(
            MobileBootstrapStatus.fromRaw(
                buildJsonObject {
                    put("bootstrapped", true)
                    put("bootstrap_token_required", false)
                    put("bootstrap_available", false)
                    put("bootstrap_state", MobileBootstrapState.BOOTSTRAPPED.wireValue)
                    put("expires_at", JsonNull)
                    put("installation_id", INSTALLATION_ID)
                    put("canonical_origin", ORIGIN)
                },
            ),
        )

    private fun status(
        state: MobileBootstrapState,
        tokenRequired: Boolean,
    ): MobileBootstrapStatus = MobileBootstrapStatus.fromRaw(
        buildJsonObject {
            put("bootstrapped", false)
            put("bootstrap_token_required", tokenRequired)
            put("bootstrap_available", state == MobileBootstrapState.AVAILABLE)
            put("bootstrap_state", state.wireValue)
            put("expires_at", EXPIRES_AT)
            put("installation_id", INSTALLATION_ID)
            put("canonical_origin", ORIGIN)
        },
    )

    private companion object {
        const val ORIGIN = "https://pandary.example.test"
        const val INSTALLATION_ID = "018f159f-7ce2-7dc1-b15e-4c4f96a20613"
        const val EXPIRES_AT = "2026-08-11T12:00:00Z"
        val TARGET = MobileBootstrapTarget.PublicPki(ORIGIN, INSTALLATION_ID)
    }
}

/** Compares only the typed value; `assertTextEquals` also counts the label and supporting text. */
private fun SemanticsNodeInteraction.assertEditableText(expected: String) = assert(
    SemanticsMatcher("editable text is '$expected'") { node ->
        node.config.getOrNull(SemanticsProperties.EditableText)?.text == expected
    },
)
