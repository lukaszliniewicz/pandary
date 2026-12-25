package io.github.lukaszliniewicz.pandary.ui.screens

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.relocation.BringIntoViewRequester
import androidx.compose.foundation.relocation.bringIntoViewRequester
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.focus.onFocusChanged
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.input.KeyboardCapitalization
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.text.input.VisualTransformation
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import io.github.lukaszliniewicz.pandary.sync.MobileBootstrapCoordinatorState
import io.github.lukaszliniewicz.pandary.sync.MobileBootstrapTarget
import io.github.lukaszliniewicz.pandary.sync.OwnerSignInRecovery
import io.github.lukaszliniewicz.pandary.text.t
import io.github.lukaszliniewicz.pandary.ui.OWNER_SETUP_CAPABILITY_MAX_LENGTH
import io.github.lukaszliniewicz.pandary.ui.OWNER_SETUP_EMAIL_MAX_LENGTH
import io.github.lukaszliniewicz.pandary.ui.OWNER_SETUP_PASSWORD_MAX_LENGTH
import io.github.lukaszliniewicz.pandary.ui.OWNER_SETUP_PASSWORD_MIN_LENGTH
import io.github.lukaszliniewicz.pandary.ui.OWNER_SETUP_TEXT_MAX_LENGTH
import io.github.lukaszliniewicz.pandary.ui.OwnerSetupPhase
import io.github.lukaszliniewicz.pandary.ui.OwnerSetupUiState
import io.github.lukaszliniewicz.pandary.ui.isValidOwnerSetupEmail
import io.github.lukaszliniewicz.pandary.ui.isValidOwnerSetupForm
import io.github.lukaszliniewicz.pandary.ui.isValidOwnerSetupPassword
import io.github.lukaszliniewicz.pandary.ui.theme.PandaryDesign

/**
 * The setup capability is never represented in [OwnerSetupUiState].  It is a
 * normal composable-local value, masked while visible and scrubbed before its
 * only callback.  In particular, it is intentionally not rememberSaveable.
 */
@Composable
internal fun OwnerSetupDialog(
    state: OwnerSetupUiState,
    onDismiss: () -> Unit,
    onRefresh: () -> Unit,
    onSubmit: (
        email: String,
        password: String,
        displayName: String,
        workspaceName: String,
        bootstrapCapability: String?,
    ) -> Unit,
    onSignIn: (MobileBootstrapTarget) -> Unit,
) {
    val target = state.target ?: return
    val targetKey = ownerTargetKey(target)
    var email by rememberSaveable(targetKey) { mutableStateOf("") }
    var password by remember(target) { mutableStateOf("") }
    var passwordVisible by rememberSaveable(target) { mutableStateOf(false) }
    var displayName by rememberSaveable(targetKey) { mutableStateOf("") }
    var workspaceName by rememberSaveable(targetKey) { mutableStateOf("") }
    var bootstrapCapability by remember(target) { mutableStateOf("") }
    var bootstrapCapabilityVisible by remember(target) { mutableStateOf(false) }
    val scrollState = rememberScrollState()
    val emailRequester = remember { BringIntoViewRequester() }
    val passwordRequester = remember { BringIntoViewRequester() }
    val displayNameRequester = remember { BringIntoViewRequester() }
    val workspaceRequester = remember { BringIntoViewRequester() }
    val capabilityRequester = remember { BringIntoViewRequester() }
    var focusedRequester by remember { mutableStateOf<BringIntoViewRequester?>(null) }

    DisposableEffect(target) {
        onDispose {
            password = ""
            bootstrapCapability = ""
        }
    }
    LaunchedEffect(state.phase) {
        if (state.phase !is OwnerSetupPhase.Status ||
            state.phase.status !is MobileBootstrapCoordinatorState.Available
        ) {
            bootstrapCapability = ""
        }
    }
    LaunchedEffect(focusedRequester) {
        focusedRequester?.bringIntoView()
    }

    fun fieldModifier(tag: String, requester: BringIntoViewRequester): Modifier = Modifier
        .fillMaxWidth()
        .testTag(tag)
        .bringIntoViewRequester(requester)
        .onFocusChanged { focus ->
            if (focus.isFocused) focusedRequester = requester
        }

    val available = (state.phase as? OwnerSetupPhase.Status)
        ?.status as? MobileBootstrapCoordinatorState.Available
    val canSubmit = available?.let { current ->
        current.status.acceptsOwnerCreation && isValidOwnerSetupForm(
            email = email,
            password = password,
            displayName = displayName,
            workspaceName = workspaceName,
            bootstrapCapability = bootstrapCapability,
            setupCodeRequired = current.status.bootstrapTokenRequired,
        )
    } == true

    AlertDialog(
        modifier = Modifier
            .imePadding()
            .testTag("owner-setup-dialog"),
        onDismissRequest = {
            if (state.phase !is OwnerSetupPhase.Submitting) onDismiss()
        },
        title = { Text(ownerSetupTitle(state.phase)) },
        text = {
            Column(
                modifier = Modifier
                    .fillMaxWidth()
                    .heightIn(max = 320.dp)
                    .verticalScroll(scrollState),
                verticalArrangement = Arrangement.spacedBy(9.dp),
            ) {
                Text(
                    target.origin,
                    color = PandaryDesign.colors.muted,
                    fontSize = 10.sp,
                )
                ownerSetupExpiry(state.phase)?.let { expiry ->
                    Text(
                        t("Setup expires {expiry}", "expiry" to expiry),
                        color = PandaryDesign.colors.muted,
                        fontSize = 10.sp,
                    )
                }
                when (val phase = state.phase) {
                    OwnerSetupPhase.Hidden -> Unit

                    OwnerSetupPhase.Loading -> {
                        CircularProgressIndicator(
                            modifier = Modifier.testTag("owner-setup-loading"),
                        )
                        Text(
                            t(
                                "Checking whether this verified server still accepts first-owner setup…",
                            ),
                            color = PandaryDesign.colors.muted,
                            fontSize = 11.sp,
                        )
                    }

                    OwnerSetupPhase.Submitting -> {
                        CircularProgressIndicator(
                            modifier = Modifier.testTag("owner-setup-submitting"),
                        )
                        Text(
                            t(
                                "Creating the first owner. Do not close the app until this finishes.",
                            ),
                            color = PandaryDesign.colors.muted,
                            fontSize = 11.sp,
                        )
                    }

                    is OwnerSetupPhase.Status -> {
                        val status = phase.status
                        if (status is MobileBootstrapCoordinatorState.Available &&
                            status.status.acceptsOwnerCreation
                        ) {
                            Text(
                                t(
                                    "Create the first account for this Pandary server. This phone will sign in when setup succeeds.",
                                ),
                                color = PandaryDesign.colors.muted,
                                fontSize = 11.sp,
                            )
                            status.detail?.let { detail ->
                                Text(
                                    detail,
                                    color = MaterialTheme.colorScheme.error,
                                    fontSize = 10.sp,
                                )
                            }
                            OutlinedTextField(
                                value = email,
                                onValueChange = {
                                    email = it.take(OWNER_SETUP_EMAIL_MAX_LENGTH + 1)
                                },
                                modifier = fieldModifier("owner-setup-email", emailRequester),
                                label = { Text(t("Owner email")) },
                                keyboardOptions = KeyboardOptions(
                                    capitalization = KeyboardCapitalization.None,
                                    autoCorrectEnabled = false,
                                    keyboardType = KeyboardType.Email,
                                    imeAction = ImeAction.Next,
                                ),
                                isError = email.isNotEmpty() && !isValidOwnerSetupEmail(email),
                                supportingText = {
                                    Text(
                                        t(
                                            "Use one @ and a dotted domain (up to {maxLength, plural, one {# character} other {# characters}})",
                                            "maxLength" to OWNER_SETUP_EMAIL_MAX_LENGTH,
                                        ),
                                    )
                                },
                                singleLine = true,
                            )
                            OutlinedTextField(
                                value = password,
                                onValueChange = {
                                    password =
                                        it.take(OWNER_SETUP_PASSWORD_MAX_LENGTH + 1)
                                },
                                modifier = fieldModifier("owner-setup-password", passwordRequester),
                                label = { Text(t("Account password")) },
                                isError =
                                    password.isNotEmpty() && !isValidOwnerSetupPassword(password),
                                supportingText = {
                                    Text(
                                        t(
                                            "{minLength, number}–{maxLength, plural, one {# character} other {# characters}}",
                                            "minLength" to OWNER_SETUP_PASSWORD_MIN_LENGTH,
                                            "maxLength" to OWNER_SETUP_PASSWORD_MAX_LENGTH,
                                        ),
                                    )
                                },
                                visualTransformation = if (passwordVisible) {
                                    VisualTransformation.None
                                } else {
                                    PasswordVisualTransformation()
                                },
                                keyboardOptions = KeyboardOptions(
                                    autoCorrectEnabled = false,
                                    keyboardType = KeyboardType.Password,
                                    imeAction = ImeAction.Next,
                                ),
                                trailingIcon = {
                                    PasswordVisibilityButton(
                                        visible = passwordVisible,
                                        onToggle = { passwordVisible = !passwordVisible },
                                        testTag = "owner-setup-password-visibility",
                                        showMessage = t("Show account password"),
                                        hideMessage = t("Hide account password"),
                                    )
                                },
                                singleLine = true,
                            )
                            OutlinedTextField(
                                value = displayName,
                                onValueChange = {
                                    displayName =
                                        it.take(OWNER_SETUP_TEXT_MAX_LENGTH + 1)
                                },
                                modifier = fieldModifier(
                                    "owner-setup-display-name",
                                    displayNameRequester,
                                ),
                                label = { Text(t("Display name (optional)")) },
                                isError = displayName.trim().length > OWNER_SETUP_TEXT_MAX_LENGTH,
                                supportingText = {
                                    Text(
                                        t(
                                            "Up to {maxLength, plural, one {# character} other {# characters}}",
                                            "maxLength" to OWNER_SETUP_TEXT_MAX_LENGTH,
                                        ),
                                    )
                                },
                                singleLine = true,
                            )
                            OutlinedTextField(
                                value = workspaceName,
                                onValueChange = {
                                    workspaceName =
                                        it.take(OWNER_SETUP_TEXT_MAX_LENGTH + 1)
                                },
                                modifier = fieldModifier(
                                    "owner-setup-workspace",
                                    workspaceRequester,
                                ),
                                label = { Text(t("First workspace")) },
                                isError = workspaceName.isNotEmpty() &&
                                    workspaceName.trim().length !in 1..OWNER_SETUP_TEXT_MAX_LENGTH,
                                supportingText = {
                                    Text(
                                        t(
                                            "1–{maxLength, plural, one {# character} other {# characters}}",
                                            "maxLength" to OWNER_SETUP_TEXT_MAX_LENGTH,
                                        ),
                                    )
                                },
                                singleLine = true,
                            )
                            if (status.status.bootstrapTokenRequired) {
                                OutlinedTextField(
                                    value = bootstrapCapability,
                                    onValueChange = {
                                        bootstrapCapability =
                                            it.take(OWNER_SETUP_CAPABILITY_MAX_LENGTH + 1)
                                    },
                                    modifier = fieldModifier(
                                        "owner-setup-capability",
                                        capabilityRequester,
                                    ),
                                    label = { Text(t("Server setup code")) },
                                    isError =
                                        bootstrapCapability.length >
                                            OWNER_SETUP_CAPABILITY_MAX_LENGTH,
                                    supportingText = {
                                        Text(
                                            t(
                                                "Up to {maxLength, plural, one {# character} other {# characters}}",
                                                "maxLength" to
                                                    OWNER_SETUP_CAPABILITY_MAX_LENGTH,
                                            ),
                                        )
                                    },
                                    visualTransformation = if (bootstrapCapabilityVisible) {
                                        VisualTransformation.None
                                    } else {
                                        PasswordVisualTransformation()
                                    },
                                    keyboardOptions = KeyboardOptions(
                                        autoCorrectEnabled = false,
                                        keyboardType = KeyboardType.Password,
                                        imeAction = ImeAction.Done,
                                    ),
                                    trailingIcon = {
                                        PasswordVisibilityButton(
                                            visible = bootstrapCapabilityVisible,
                                            onToggle = {
                                                bootstrapCapabilityVisible =
                                                    !bootstrapCapabilityVisible
                                            },
                                            testTag = "owner-setup-capability-visibility",
                                            showMessage = t("Show server setup code"),
                                            hideMessage = t("Hide server setup code"),
                                        )
                                    },
                                    singleLine = true,
                                )
                            } else {
                                Text(
                                    t(
                                        "This development server explicitly allows code-free first-owner setup.",
                                    ),
                                    color = PandaryDesign.colors.muted,
                                    fontSize = 10.sp,
                                )
                            }
                        } else {
                            OwnerSetupRecoveryCopy(status, onRefresh, onSignIn, target)
                        }
                    }

                    is OwnerSetupPhase.SignInRequired -> OwnerCreatedRecoveryCopy(
                        phase.recovery,
                        target,
                        onSignIn,
                    )
                }
            }
        },
        confirmButton = {
            when (state.phase) {
                is OwnerSetupPhase.Status -> if (available != null &&
                    available.status.acceptsOwnerCreation
                ) {
                    Button(
                        modifier = Modifier.testTag("owner-setup-submit"),
                        enabled = canSubmit,
                        onClick = {
                            val capability = bootstrapCapability.trim().takeIf(String::isNotEmpty)
                            bootstrapCapability = ""
                            onSubmit(email, password, displayName, workspaceName, capability)
                        },
                    ) { Text(t("Create first owner")) }
                }

                else -> Unit
            }
        },
        dismissButton = {
            if (state.phase !is OwnerSetupPhase.Submitting) {
                TextButton(onClick = onDismiss) { Text(t("Close")) }
            }
        },
    )
}

@Composable
private fun OwnerSetupRecoveryCopy(
    state: MobileBootstrapCoordinatorState,
    onRefresh: () -> Unit,
    onSignIn: (MobileBootstrapTarget) -> Unit,
    target: MobileBootstrapTarget,
) {
    when (state) {
        is MobileBootstrapCoordinatorState.Expired -> {
            Text(t("The server setup code expired. Reissue it on the server, then check again."))
            TextButton(onClick = onRefresh) { Text(t("Check again")) }
        }

        is MobileBootstrapCoordinatorState.Revoked -> {
            Text(
                t("The server setup code was revoked. Reissue it on the server, then check again."),
            )
            TextButton(onClick = onRefresh) { Text(t("Check again")) }
        }

        is MobileBootstrapCoordinatorState.Consumed -> {
            Text(t("This setup code was already used. Sign in with the owner account instead."))
            TextButton(onClick = { onSignIn(target) }) { Text(t("Sign in")) }
        }

        is MobileBootstrapCoordinatorState.Bootstrapped -> {
            Text(t("This server already has an owner. Sign in instead of creating another one."))
            TextButton(onClick = { onSignIn(target) }) { Text(t("Sign in")) }
        }

        is MobileBootstrapCoordinatorState.Unavailable -> {
            Text(
                state.detail
                    ?: t(
                        "This server cannot be used for owner setup. Choose a verified pairing or a public HTTPS server.",
                    ),
            )
            TextButton(onClick = onRefresh) { Text(t("Check again")) }
        }

        MobileBootstrapCoordinatorState.Loading,
        is MobileBootstrapCoordinatorState.Available,
        -> Unit
    }
}

@Composable
private fun OwnerCreatedRecoveryCopy(
    recovery: OwnerSignInRecovery,
    target: MobileBootstrapTarget,
    onSignIn: (MobileBootstrapTarget) -> Unit,
) {
    val copy = when (recovery) {
        OwnerSignInRecovery.CREATED_ELSEWHERE ->
            t("Another owner was created. Sign in instead; do not retry first-owner setup.")

        OwnerSignInRecovery.PAIRING_NOT_SAVED ->
            t(
                "The owner was created, but this phone needs the pairing code again before ordinary sign-in.",
            )

        OwnerSignInRecovery.LOCAL_SESSION_NOT_SAVED ->
            t("The owner was created, but this phone could not save its session. Sign in instead.")
    }
    Text(copy)
    TextButton(onClick = { onSignIn(target) }) {
        Text(
            if (recovery ==
                OwnerSignInRecovery.PAIRING_NOT_SAVED
            ) {
                t("Re-pair & sign in")
            } else {
                t("Sign in")
            },
        )
    }
}

private fun ownerSetupTitle(phase: OwnerSetupPhase): String = when (phase) {
    OwnerSetupPhase.Hidden,
    OwnerSetupPhase.Loading,
    -> t("Check first-owner setup")

    OwnerSetupPhase.Submitting -> t("Creating first owner")

    is OwnerSetupPhase.SignInRequired -> t("Sign in required")

    is OwnerSetupPhase.Status -> when (phase.status) {
        is MobileBootstrapCoordinatorState.Available -> t("Set up first owner")
        is MobileBootstrapCoordinatorState.Expired -> t("Setup code expired")
        is MobileBootstrapCoordinatorState.Revoked -> t("Setup code revoked")
        is MobileBootstrapCoordinatorState.Consumed -> t("Setup code already used")
        is MobileBootstrapCoordinatorState.Bootstrapped -> t("Owner already exists")
        is MobileBootstrapCoordinatorState.Unavailable -> t("Owner setup unavailable")
        MobileBootstrapCoordinatorState.Loading -> t("Check first-owner setup")
    }
}

private fun ownerSetupExpiry(phase: OwnerSetupPhase): String? =
    (phase as? OwnerSetupPhase.Status)?.status.let { status ->
        when (status) {
            is MobileBootstrapCoordinatorState.Available -> status.status.expiresAt

            is MobileBootstrapCoordinatorState.Expired -> status.status.expiresAt

            is MobileBootstrapCoordinatorState.Consumed -> status.status.expiresAt

            is MobileBootstrapCoordinatorState.Revoked -> status.status.expiresAt

            is MobileBootstrapCoordinatorState.Unavailable,
            is MobileBootstrapCoordinatorState.Bootstrapped,
            MobileBootstrapCoordinatorState.Loading,
            null,
            -> null
        }
    }

private fun ownerTargetKey(target: MobileBootstrapTarget): String = when (target) {
    is MobileBootstrapTarget.StoredPairing -> "stored:${target.origin}:${target.instanceId}"

    is MobileBootstrapTarget.NewPairing ->
        "new:${target.origin}:${target.expectedInstanceId.orEmpty()}"

    is MobileBootstrapTarget.PublicPki ->
        "public:${target.origin}:${target.expectedInstanceId.orEmpty()}"
}
