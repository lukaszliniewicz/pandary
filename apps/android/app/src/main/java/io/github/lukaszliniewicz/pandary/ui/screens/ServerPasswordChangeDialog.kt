package io.github.lukaszliniewicz.pandary.ui.screens

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.text.input.VisualTransformation
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import io.github.lukaszliniewicz.pandary.text.t
import io.github.lukaszliniewicz.pandary.ui.CredentialAttemptState
import io.github.lukaszliniewicz.pandary.ui.theme.PandaryDesign

/** Why the last attempt failed, read out by TalkBack when it appears. */
@Composable
internal fun CredentialAttemptError(attempt: CredentialAttemptState) {
    val message = attempt.error ?: return
    Text(
        message,
        modifier = Modifier
            .testTag("credential-attempt-error")
            .semantics { liveRegion = LiveRegionMode.Polite },
        color = MaterialTheme.colorScheme.error,
        style = MaterialTheme.typography.bodyMedium,
    )
}

@Composable
internal fun ServerPasswordChangeDialog(
    attempt: CredentialAttemptState = CredentialAttemptState(),
    onDismiss: () -> Unit,
    onChange: (String, String) -> Unit,
) {
    // Credentials are deliberately composable-local rather than saveable instance state.
    var currentPassword by remember { mutableStateOf("") }
    var newPassword by remember { mutableStateOf("") }
    var confirmation by remember { mutableStateOf("") }
    var currentPasswordVisible by remember { mutableStateOf(false) }
    var newPasswordVisible by remember { mutableStateOf(false) }
    var confirmationVisible by remember { mutableStateOf(false) }
    val valid = !attempt.running && currentPassword.isNotBlank() &&
        newPassword.length >= 10 &&
        newPassword != currentPassword &&
        confirmation == newPassword

    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text(t("Replace temporary password")) },
        text = {
            Column(
                modifier = Modifier.verticalScroll(rememberScrollState()),
                verticalArrangement = Arrangement.spacedBy(9.dp),
            ) {
                CredentialAttemptError(attempt)
                Text(
                    t(
                        "Your password is sent only to this Pandary server and is never stored on the phone. The refreshed session remains encrypted with Android Keystore.",
                    ),
                    color = PandaryDesign.colors.muted,
                    fontSize = 11.sp,
                )
                OutlinedTextField(
                    value = currentPassword,
                    onValueChange = { currentPassword = it },
                    modifier = Modifier.fillMaxWidth().testTag("server-current-password"),
                    label = { Text(t("Temporary password")) },
                    visualTransformation = if (currentPasswordVisible) {
                        VisualTransformation.None
                    } else {
                        PasswordVisualTransformation()
                    },
                    keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Password),
                    trailingIcon = {
                        PasswordVisibilityButton(
                            visible = currentPasswordVisible,
                            onToggle = { currentPasswordVisible = !currentPasswordVisible },
                            testTag = "server-current-password-visibility",
                            showMessage = t("Show temporary password"),
                            hideMessage = t("Hide temporary password"),
                        )
                    },
                    singleLine = true,
                )
                OutlinedTextField(
                    value = newPassword,
                    onValueChange = { newPassword = it },
                    modifier = Modifier.fillMaxWidth().testTag("server-new-password"),
                    label = { Text(t("New password")) },
                    supportingText = { Text(t("At least 10 characters")) },
                    visualTransformation = if (newPasswordVisible) {
                        VisualTransformation.None
                    } else {
                        PasswordVisualTransformation()
                    },
                    keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Password),
                    trailingIcon = {
                        PasswordVisibilityButton(
                            visible = newPasswordVisible,
                            onToggle = { newPasswordVisible = !newPasswordVisible },
                            testTag = "server-new-password-visibility",
                            showMessage = t("Show new password"),
                            hideMessage = t("Hide new password"),
                        )
                    },
                    singleLine = true,
                )
                OutlinedTextField(
                    value = confirmation,
                    onValueChange = { confirmation = it },
                    modifier = Modifier.fillMaxWidth().testTag("server-password-confirmation"),
                    label = { Text(t("Repeat new password")) },
                    isError = confirmation.isNotEmpty() && confirmation != newPassword,
                    visualTransformation = if (confirmationVisible) {
                        VisualTransformation.None
                    } else {
                        PasswordVisualTransformation()
                    },
                    keyboardOptions = KeyboardOptions(
                        keyboardType = KeyboardType.Password,
                        imeAction = ImeAction.Done,
                    ),
                    trailingIcon = {
                        PasswordVisibilityButton(
                            visible = confirmationVisible,
                            onToggle = { confirmationVisible = !confirmationVisible },
                            testTag = "server-password-confirmation-visibility",
                            showMessage = t("Show password confirmation"),
                            hideMessage = t("Hide password confirmation"),
                        )
                    },
                    singleLine = true,
                )
            }
        },
        confirmButton = {
            Button(
                enabled = valid,
                onClick = { onChange(currentPassword, newPassword) },
            ) { Text(if (attempt.running) t("Changing…") else t("Change & sync")) }
        },
        dismissButton = { TextButton(onClick = onDismiss) { Text(t("Cancel")) } },
    )
}
