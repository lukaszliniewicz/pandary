package io.github.lukaszliniewicz.pandary.ui.screens

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.unit.dp
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogProperties
import io.github.lukaszliniewicz.pandary.text.t

@Composable
internal fun CaptureDraftCloseDialog(
    saveEnabled: Boolean,
    onSaveAndClose: () -> Unit,
    onKeepDraftAndClose: () -> Unit,
    onDiscard: () -> Unit,
) {
    Dialog(
        onDismissRequest = onKeepDraftAndClose,
        properties = DialogProperties(usePlatformDefaultWidth = false),
    ) {
        BoxWithConstraints(
            modifier = Modifier
                .fillMaxSize()
                .testTag("capture-draft-close-dialog-window")
                .padding(horizontal = 24.dp, vertical = 24.dp),
            contentAlignment = Alignment.Center,
        ) {
            Surface(
                modifier = Modifier
                    .fillMaxWidth()
                    .widthIn(max = 560.dp)
                    .heightIn(max = maxHeight * 0.9f)
                    .testTag("capture-draft-close-dialog"),
                shape = MaterialTheme.shapes.extraLarge,
                color = MaterialTheme.colorScheme.surface,
                contentColor = MaterialTheme.colorScheme.onSurface,
            ) {
                Column(
                    modifier = Modifier
                        .fillMaxWidth()
                        .verticalScroll(rememberScrollState())
                        .padding(24.dp),
                    verticalArrangement = Arrangement.spacedBy(16.dp),
                ) {
                    Text(t("Leave this draft?"), style = MaterialTheme.typography.headlineSmall)
                    Text(
                        if (saveEnabled) {
                            t(
                                "Your evidence is saved locally. Finish it now, keep it for later, or discard it.",
                            )
                        } else {
                            t(
                                "A voice note is still being protected. Keep the draft to retry it later, or discard it.",
                            )
                        },
                    )
                    Column(
                        modifier = Modifier.fillMaxWidth(),
                        verticalArrangement = Arrangement.spacedBy(8.dp),
                    ) {
                        Button(
                            onClick = onSaveAndClose,
                            enabled = saveEnabled,
                            modifier = Modifier.fillMaxWidth(),
                        ) { Text(t("Save & close")) }
                        TextButton(
                            onClick = onKeepDraftAndClose,
                            modifier = Modifier.fillMaxWidth(),
                        ) { Text(t("Keep draft & close")) }
                        TextButton(
                            onClick = onDiscard,
                            modifier = Modifier.fillMaxWidth(),
                        ) {
                            Text(t("Discard"), color = MaterialTheme.colorScheme.error)
                        }
                    }
                }
            }
        }
    }
}

@Composable
internal fun RecordingCloseConfirmationDialog(
    onKeepRecording: () -> Unit,
    onCancelRecordingAndClose: () -> Unit,
) {
    AlertDialog(
        modifier = Modifier.testTag("recording-close-confirmation"),
        onDismissRequest = onKeepRecording,
        title = { Text(t("Cancel recording and close?")) },
        text = {
            Text(
                t(
                    "The in-progress recording will be cancelled and its audio will not be saved. Existing draft evidence remains safe.",
                ),
            )
        },
        confirmButton = {
            Button(onClick = onCancelRecordingAndClose) { Text(t("Cancel recording")) }
        },
        dismissButton = {
            TextButton(onClick = onKeepRecording) { Text(t("Keep recording")) }
        },
    )
}
