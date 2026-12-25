package io.github.lukaszliniewicz.pandary.ui.screens

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.RadioButton
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import io.github.lukaszliniewicz.pandary.data.MAX_PROCESS_CONTEXT_NOTE_LENGTH
import io.github.lukaszliniewicz.pandary.domain.CatalogueEntry
import io.github.lukaszliniewicz.pandary.domain.CatalogueEvidenceImage
import io.github.lukaszliniewicz.pandary.domain.RecordState
import io.github.lukaszliniewicz.pandary.text.t
import io.github.lukaszliniewicz.pandary.ui.theme.PandaryDesign

@Composable
internal fun ReclassificationDialog(
    entry: CatalogueEntry,
    onDismiss: () -> Unit,
    onRequest: (observationId: String, correctionNote: String?) -> Unit,
) {
    val sources = entry.evidenceImages.map(CatalogueEvidenceImage::observationId).distinct()
    var selectedSourceId by rememberSaveable(entry.id) { mutableStateOf(sources.singleOrNull()) }
    var correctionNote by rememberSaveable(entry.id) { mutableStateOf("") }
    val trimmedNote = correctionNote.trim()
    val noteIsValid = correctionNote.length <= MAX_PROCESS_CONTEXT_NOTE_LENGTH
    AlertDialog(
        onDismissRequest = onDismiss,
        modifier = Modifier.imePadding().testTag("catalogue-reclassify-dialog"),
        title = { Text(t("Ask AI again")) },
        text = {
            Column(
                modifier = Modifier
                    .fillMaxWidth()
                    .heightIn(max = 380.dp)
                    .verticalScroll(rememberScrollState()),
                verticalArrangement = Arrangement.spacedBy(10.dp),
            ) {
                Text(
                    t(
                        "Pick a photo and say what looks wrong. The item stays as it is until " +
                            "you accept the new answer in Review on the web.",
                    ),
                    style = MaterialTheme.typography.bodySmall,
                    color = PandaryDesign.colors.muted,
                )
                sources.forEachIndexed { index, sourceId ->
                    Row(
                        verticalAlignment = Alignment.CenterVertically,
                        modifier = Modifier.fillMaxWidth(),
                    ) {
                        RadioButton(
                            selected = selectedSourceId == sourceId,
                            onClick = { selectedSourceId = sourceId },
                            modifier = Modifier.testTag("catalogue-reclassify-source-$sourceId"),
                        )
                        Text(
                            t("Photo {number}", "number" to index + 1),
                            style = MaterialTheme.typography.bodyMedium,
                        )
                    }
                }
                OutlinedTextField(
                    value = correctionNote,
                    onValueChange = {
                        correctionNote = it.take(MAX_PROCESS_CONTEXT_NOTE_LENGTH + 1)
                    },
                    modifier = Modifier
                        .fillMaxWidth()
                        .testTag("catalogue-reclassify-note"),
                    label = { Text(t("What should the AI reconsider? (optional)")) },
                    placeholder = {
                        Text(t("For example: this is a Bluetooth printer, not a power bank"))
                    },
                    supportingText = {
                        Text(
                            t(
                                "Up to {maximum} characters",
                                "maximum" to MAX_PROCESS_CONTEXT_NOTE_LENGTH,
                            ),
                        )
                    },
                    isError = !noteIsValid,
                    minLines = 3,
                    maxLines = 5,
                    keyboardOptions = KeyboardOptions(
                        keyboardType = KeyboardType.Text,
                        imeAction = ImeAction.Done,
                    ),
                )
            }
        },
        confirmButton = {
            Button(
                onClick = {
                    selectedSourceId?.let { source ->
                        onRequest(source, trimmedNote.ifBlank { null })
                    }
                },
                enabled = selectedSourceId != null && noteIsValid,
                modifier = Modifier.testTag("catalogue-reclassify-confirm"),
            ) { Text(t("Ask again")) }
        },
        dismissButton = { TextButton(onClick = onDismiss) { Text(t("Cancel")) } },
    )
}

@Composable
internal fun ProcessCanonicalNodeDialog(
    entry: CatalogueEntry,
    onDismiss: () -> Unit,
    onProcess: (observationId: String, contextNote: String?) -> Unit,
) {
    val sources = entry.processingObservationIds
    var selectedSourceId by rememberSaveable(entry.id) { mutableStateOf(sources.singleOrNull()) }
    var contextNote by rememberSaveable(entry.id) { mutableStateOf("") }
    val trimmedContext = contextNote.trim()
    val contextIsValid = contextNote.length <= MAX_PROCESS_CONTEXT_NOTE_LENGTH
    AlertDialog(
        onDismissRequest = onDismiss,
        modifier = Modifier.imePadding().testTag("catalogue-process-dialog"),
        title = {
            Text(
                if (entry.state == RecordState.Captured) {
                    t("Identify this item")
                } else {
                    t("Identify the new photos and notes")
                },
            )
        },
        text = {
            Column(
                modifier = Modifier
                    .fillMaxWidth()
                    .heightIn(max = 360.dp)
                    .verticalScroll(rememberScrollState()),
                verticalArrangement = Arrangement.spacedBy(10.dp),
            ) {
                Text(
                    t(
                        "Pick what Pandary should use. A hint here guides this run only and is " +
                            "not saved on the item.",
                    ),
                    style = MaterialTheme.typography.bodySmall,
                    color = PandaryDesign.colors.muted,
                )
                sources.forEachIndexed { index, sourceId ->
                    Row(
                        verticalAlignment = Alignment.CenterVertically,
                        modifier = Modifier.fillMaxWidth(),
                    ) {
                        RadioButton(
                            selected = selectedSourceId == sourceId,
                            onClick = { selectedSourceId = sourceId },
                            modifier = Modifier.testTag("catalogue-process-source-$sourceId"),
                        )
                        Text(
                            if (sources.size ==
                                1
                            ) {
                                t("Everything captured")
                            } else {
                                t("Capture {number}", "number" to index + 1)
                            },
                            style = MaterialTheme.typography.bodyMedium,
                            maxLines = 2,
                            overflow = TextOverflow.Ellipsis,
                        )
                    }
                }
                OutlinedTextField(
                    value = contextNote,
                    onValueChange = { contextNote = it.take(MAX_PROCESS_CONTEXT_NOTE_LENGTH + 1) },
                    modifier = Modifier
                        .fillMaxWidth()
                        .testTag("catalogue-process-context"),
                    label = { Text(t("Hint (optional)")) },
                    supportingText = {
                        Text(
                            t(
                                "Up to {maximum} characters",
                                "maximum" to MAX_PROCESS_CONTEXT_NOTE_LENGTH,
                            ),
                        )
                    },
                    isError = !contextIsValid,
                    minLines = 3,
                    maxLines = 5,
                    keyboardOptions = KeyboardOptions(
                        keyboardType = KeyboardType.Text,
                        imeAction = ImeAction.Done,
                    ),
                )
            }
        },
        confirmButton = {
            Button(
                onClick = {
                    selectedSourceId?.let { source ->
                        onProcess(source, trimmedContext.ifBlank { null })
                    }
                },
                enabled = selectedSourceId != null && contextIsValid,
                modifier = Modifier.testTag("catalogue-process-confirm"),
            ) { Text(t("Identify")) }
        },
        dismissButton = { TextButton(onClick = onDismiss) { Text(t("Cancel")) } },
    )
}
