package io.github.lukaszliniewicz.pandary.ui.screens

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.relocation.BringIntoViewRequester
import androidx.compose.foundation.relocation.bringIntoViewRequester
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Add
import androidx.compose.material.icons.rounded.EditNote
import androidx.compose.material.icons.rounded.Folder
import androidx.compose.material.icons.rounded.GraphicEq
import androidx.compose.material.icons.rounded.Home
import androidx.compose.material.icons.rounded.Inventory2
import androidx.compose.material.icons.rounded.Keyboard
import androidx.compose.material.icons.rounded.Mic
import androidx.compose.material.icons.rounded.PhotoCamera
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.focus.onFocusChanged
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.unit.dp
import io.github.lukaszliniewicz.pandary.domain.CaptureDraft
import io.github.lukaszliniewicz.pandary.domain.CaptureMode
import io.github.lukaszliniewicz.pandary.domain.CaptureProcessingTiming
import io.github.lukaszliniewicz.pandary.domain.LocationKind
import io.github.lukaszliniewicz.pandary.text.t

@Composable
internal fun TextNoteDialog(hasPhoto: Boolean, onDismiss: () -> Unit, onSave: (String) -> Unit) {
    var note by rememberSaveable { mutableStateOf("") }
    val noteScrollState = rememberScrollState()
    val noteRequester = remember { BringIntoViewRequester() }
    var noteFocused by remember { mutableStateOf(false) }
    LaunchedEffect(noteFocused) {
        if (noteFocused) noteRequester.bringIntoView()
    }
    AlertDialog(
        onDismissRequest = onDismiss,
        modifier = Modifier
            .imePadding()
            .testTag("text-note-dialog"),
        icon = { Icon(Icons.Rounded.EditNote, contentDescription = null) },
        title = { Text(if (hasPhoto) t("Add the useful bit") else t("Write a note")) },
        text = {
            Column(
                modifier = Modifier
                    .fillMaxWidth()
                    .height(220.dp)
                    .verticalScroll(noteScrollState),
            ) {
                OutlinedTextField(
                    value = note,
                    onValueChange = { note = it },
                    modifier = Modifier
                        .fillMaxWidth()
                        .testTag("text-note-field")
                        .bringIntoViewRequester(noteRequester)
                        .onFocusChanged { noteFocused = it.isFocused },
                    minLines = 5,
                    maxLines = 5,
                    placeholder = { Text(t("A wrench, not sure what type—please classify…")) },
                )
            }
        },
        confirmButton = {
            Button(onClick = { onSave(note) }, enabled = note.isNotBlank()) { Text(t("Save")) }
        },
        dismissButton = {
            TextButton(onClick = onDismiss) {
                Text(if (hasPhoto) t("Keep photo only") else t("Cancel"))
            }
        },
    )
}

@Composable
internal fun DraftNoteDialog(
    onSaveWithNote: (String) -> Unit,
    onKeepWorking: () -> Unit,
    onAddPhoto: () -> Unit,
    onDiscard: () -> Unit,
    initialNote: String = "",
    enabled: Boolean = true,
    targetTitle: String? = null,
) {
    var note by rememberSaveable { mutableStateOf(initialNote) }
    val noteScrollState = rememberScrollState()
    val noteRequester = remember { BringIntoViewRequester() }
    var noteFocused by remember { mutableStateOf(false) }
    LaunchedEffect(noteFocused) {
        if (noteFocused) noteRequester.bringIntoView()
    }
    AlertDialog(
        onDismissRequest = onKeepWorking,
        modifier = Modifier
            .imePadding()
            .testTag("draft-note-dialog"),
        icon = { Icon(Icons.Rounded.EditNote, contentDescription = null) },
        title = {
            Text(
                targetTitle?.let {
                    t("Note for {title}", "title" to it)
                } ?: t("Add the useful bit"),
            )
        },
        text = {
            Column(
                modifier = Modifier
                    .fillMaxWidth()
                    .height(220.dp)
                    .verticalScroll(noteScrollState),
            ) {
                Text(
                    t("Add context to this item. Review all evidence before saving."),
                    style = MaterialTheme.typography.bodyMedium,
                    modifier = Modifier.padding(bottom = 10.dp),
                )
                OutlinedTextField(
                    value = note,
                    onValueChange = { note = it },
                    enabled = enabled,
                    modifier = Modifier
                        .fillMaxWidth()
                        .testTag("draft-note-field")
                        .bringIntoViewRequester(noteRequester)
                        .onFocusChanged { noteFocused = it.isFocused },
                    minLines = 4,
                    maxLines = 4,
                    placeholder = { Text(t("A wrench, not sure what type—please classify…")) },
                )
            }
        },
        confirmButton = {
            Button(onClick = { onSaveWithNote(note) }, enabled = enabled && note.isNotBlank()) {
                Text(if (initialNote.isBlank()) t("Add note") else t("Update note"))
            }
        },
        dismissButton = {
            FlowRow(
                horizontalArrangement = Arrangement.End,
                verticalArrangement = Arrangement.spacedBy(2.dp),
            ) {
                TextButton(onClick = onKeepWorking) { Text(t("Keep documenting")) }
                TextButton(onClick = onAddPhoto, enabled = enabled) { Text(t("+ Photo")) }
                TextButton(onClick = onDiscard, enabled = enabled) {
                    Text(t("Discard item"), color = MaterialTheme.colorScheme.error)
                }
            }
        },
    )
}

internal fun captureDraftForSave(
    captureId: String,
    locationId: String,
    mode: CaptureMode,
    processingTiming: CaptureProcessingTiming,
    textNote: String? = null,
    photoPaths: List<String> = emptyList(),
    audioPath: String? = null,
    quantity: Int? = null,
): CaptureDraft = CaptureDraft(
    id = captureId,
    locationId = locationId,
    mode = mode,
    processingTiming = processingTiming,
    textNote = textNote,
    photoPaths = photoPaths,
    audioPath = audioPath,
    quantity = quantity,
)

internal val CaptureMode.icon: ImageVector
    get() = when (this) {
        CaptureMode.Snap -> Icons.Rounded.PhotoCamera
        CaptureMode.SnapAndSpeak -> Icons.Rounded.Mic
        CaptureMode.SnapAndWrite -> Icons.Rounded.EditNote
        CaptureMode.Speak -> Icons.Rounded.GraphicEq
        CaptureMode.Write -> Icons.Rounded.Keyboard
    }

internal val LocationKind.captureLocationIcon: ImageVector
    get() = when (this) {
        LocationKind.House, LocationKind.Cottage -> Icons.Rounded.Home

        LocationKind.Room, LocationKind.Garage, LocationKind.Shed, LocationKind.OtherSpace ->
            Icons.Rounded.Folder

        else -> Icons.Rounded.Inventory2
    }
