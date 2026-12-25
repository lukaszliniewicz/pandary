package io.github.lukaszliniewicz.pandary.ui.screens

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.autofill.ContentType
import androidx.compose.ui.focus.FocusRequester
import androidx.compose.ui.focus.focusRequester
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.contentType
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.unit.dp
import io.github.lukaszliniewicz.pandary.text.t
import io.github.lukaszliniewicz.pandary.ui.CredentialAttemptState

/** The step after a right password, for an account that also asks for a code. */
@Composable
internal fun ServerLoginCodeDialog(
    email: String,
    attempt: CredentialAttemptState,
    onDismiss: () -> Unit,
    onSubmit: (String) -> Unit,
) {
    var code by remember { mutableStateOf("") }
    var recovery by remember { mutableStateOf(false) }
    val focus = remember { FocusRequester() }
    val submittable = !attempt.running && code.isNotBlank()

    LaunchedEffect(Unit) { focus.requestFocus() }
    // A refused code is of no further use: each one works for 30 seconds, and once.
    LaunchedEffect(attempt.error, attempt.running) {
        if (attempt.error != null && !attempt.running) code = ""
    }

    AlertDialog(
        onDismissRequest = onDismiss,
        modifier = Modifier.imePadding().testTag("server-login-code-dialog"),
        title = { Text(if (recovery) t("Enter a recovery code") else t("Enter your code")) },
        text = {
            Column(verticalArrangement = Arrangement.spacedBy(9.dp)) {
                CredentialAttemptError(attempt)
                Text(
                    if (recovery) {
                        t("Use one of the codes you saved when you turned this on. It works once.")
                    } else {
                        t(
                            "Open your authenticator app and enter the code for {email}.",
                            "email" to email,
                        )
                    },
                )
                OutlinedTextField(
                    value = code,
                    onValueChange = { code = it },
                    modifier = Modifier
                        .fillMaxWidth()
                        .focusRequester(focus)
                        .semantics { contentType = ContentType.SmsOtpCode }
                        .testTag("server-login-code"),
                    label = { Text(if (recovery) t("Recovery code") else t("Code from the app")) },
                    keyboardOptions = KeyboardOptions(
                        autoCorrectEnabled = false,
                        keyboardType = if (recovery) KeyboardType.Ascii else KeyboardType.Number,
                        imeAction = ImeAction.Done,
                    ),
                    keyboardActions = KeyboardActions(
                        onDone = { if (submittable) onSubmit(code) },
                    ),
                    singleLine = true,
                )
                TextButton(
                    modifier = Modifier.testTag("server-login-code-kind"),
                    onClick = {
                        recovery = !recovery
                        code = ""
                    },
                ) { Text(if (recovery) t("Use the app instead") else t("Use a recovery code")) }
            }
        },
        confirmButton = {
            Button(
                modifier = Modifier.testTag("server-login-code-submit"),
                enabled = submittable,
                onClick = { onSubmit(code) },
            ) { Text(if (attempt.running) t("Signing in…") else t("Sign in & sync")) }
        },
        dismissButton = {
            TextButton(onClick = onDismiss) { Text(t("Cancel")) }
        },
    )
}
