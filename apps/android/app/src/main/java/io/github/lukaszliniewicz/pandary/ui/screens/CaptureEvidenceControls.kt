package io.github.lukaszliniewicz.pandary.ui.screens

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Add
import androidx.compose.material.icons.rounded.Check
import androidx.compose.material.icons.rounded.Close
import androidx.compose.material.icons.rounded.EditNote
import androidx.compose.material.icons.rounded.GraphicEq
import androidx.compose.material.icons.rounded.Mic
import androidx.compose.material.icons.rounded.PhotoCamera
import androidx.compose.material.icons.rounded.Refresh
import androidx.compose.material.icons.rounded.Stop
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.IconButtonDefaults
import androidx.compose.material3.IconToggleButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.clearAndSetSemantics
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.semantics.stateDescription
import androidx.compose.ui.unit.dp
import io.github.lukaszliniewicz.pandary.domain.CaptureMode
import io.github.lukaszliniewicz.pandary.text.t
import io.github.lukaszliniewicz.pandary.text.tc

@Composable
internal fun VoiceCaptureBackdrop(
    isRecording: Boolean,
    seconds: Int,
    mode: CaptureMode,
    showIdleText: Boolean = true,
) {
    Box(
        modifier = Modifier
            .fillMaxSize()
            .background(
                Brush.verticalGradient(
                    listOf(
                        androidx.compose.ui.graphics.Color(0xFF3B2852),
                        androidx.compose.ui.graphics.Color(0xFF18141F),
                        androidx.compose.ui.graphics.Color.Black,
                    ),
                ),
            ),
        contentAlignment = Alignment.Center,
    ) {
        Column(
            horizontalAlignment = Alignment.CenterHorizontally,
            verticalArrangement = Arrangement.spacedBy(14.dp),
        ) {
            Surface(
                shape = CircleShape,
                color =
                    if (isRecording) {
                        MaterialTheme.colorScheme.error
                    } else {
                        MaterialTheme.colorScheme.primary
                    },
            ) {
                Icon(
                    if (isRecording) Icons.Rounded.GraphicEq else mode.icon,
                    contentDescription = null,
                    modifier = Modifier.padding(28.dp).size(58.dp),
                )
            }
            if (isRecording || showIdleText) {
                Text(
                    if (isRecording) {
                        t(
                            "Recording {duration}",
                            "duration" to seconds.formatDuration(),
                        )
                    } else {
                        mode.cameraFirstLabel
                    },
                    style = MaterialTheme.typography.headlineMedium,
                )
                Text(
                    if (isRecording) {
                        t("The camera is off while you speak.")
                    } else {
                        t("No camera preview in this mode.")
                    },
                    style = MaterialTheme.typography.bodyLarge,
                )
            }
        }
    }
}

@Composable
internal fun VoiceRecordingActionSurface(
    onStopRecording: () -> Unit,
    modifier: Modifier = Modifier,
    saveOnStop: Boolean = false,
) {
    val stopLabel = if (saveOnStop) t("Stop and save item") else t("Stop recording")
    Surface(
        modifier = modifier
            .fillMaxWidth()
            .testTag("camera-recording-action-surface"),
        color = androidx.compose.ui.graphics.Color.Black.copy(alpha = 0.78f),
        contentColor = Color.White,
    ) {
        Button(
            onClick = onStopRecording,
            modifier = Modifier
                .fillMaxWidth()
                .heightIn(min = 64.dp)
                .padding(horizontal = 12.dp, vertical = 8.dp)
                .semantics { contentDescription = stopLabel },
            colors = ButtonDefaults.buttonColors(
                containerColor = MaterialTheme.colorScheme.error,
                contentColor = MaterialTheme.colorScheme.onError,
            ),
        ) {
            Icon(Icons.Rounded.Stop, contentDescription = null)
            Text(stopLabel, modifier = Modifier.padding(start = 8.dp))
        }
    }
}

@Composable
internal fun QuickPhotoVoiceToggle(
    checked: Boolean,
    enabled: Boolean,
    onCheckedChange: (Boolean) -> Unit,
) {
    Surface(
        shape = CircleShape,
        color = if (checked) MaterialTheme.colorScheme.primary else Color.Black.copy(alpha = 0.58f),
        contentColor = Color.White,
        border = BorderStroke(1.dp, Color.White.copy(alpha = if (checked) 0.8f else 0.32f)),
    ) {
        IconToggleButton(
            checked = checked,
            enabled = enabled,
            onCheckedChange = onCheckedChange,
            colors = IconButtonDefaults.iconToggleButtonColors(
                contentColor = Color.White,
                checkedContentColor = Color.White,
            ),
            modifier = Modifier.size(48.dp).testTag("quick-photo-voice-toggle").semantics {
                contentDescription = t("Photo + voice")
                stateDescription =
                    if (checked) t("On. Stop recording to save the item.") else t("Off")
            },
        ) {
            Row(
                horizontalArrangement = Arrangement.spacedBy(3.dp),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Icon(
                    Icons.Rounded.PhotoCamera,
                    contentDescription = null,
                    modifier = Modifier.size(20.dp),
                )
                Icon(
                    Icons.Rounded.Mic,
                    contentDescription = null,
                    modifier = Modifier.size(16.dp),
                )
            }
        }
    }
}

@Composable
internal fun PortraitEvidenceActionColumn(
    leading: Boolean,
    actionsEnabled: Boolean,
    voiceControlState: VoiceControlState,
    voiceControlEnabled: Boolean,
    saveEnabled: Boolean,
    discardEnabled: Boolean,
    onVoiceAction: () -> Unit,
    onAddNote: () -> Unit,
    onSaveAndNext: () -> Unit,
    onDiscard: () -> Unit,
    modifier: Modifier = Modifier,
    saveLabel: String = t("Save & next"),
) {
    val voice = @Composable {
        val (label, contentDescription, icon) = when (voiceControlState) {
            VoiceControlState.Add -> Triple(t("Voice"), t("Add voice note"), Icons.Rounded.Mic)

            VoiceControlState.Stop -> Triple(
                tc("recording", "Stop"),
                t("Stop recording"),
                Icons.Rounded.Stop,
            )

            VoiceControlState.RetrySaving -> Triple(
                tc("caption", "Retry"),
                t("Retry saving voice"),
                Icons.Rounded.Refresh,
            )
        }
        EvidenceActionButton(
            label = label,
            contentDescription = contentDescription,
            icon = icon,
            showLabel = false,
            enabled = voiceControlEnabled,
            onClick = onVoiceAction,
        )
    }
    val note = @Composable {
        EvidenceActionButton(
            label = t("Note"),
            contentDescription = t("Add text note"),
            icon = Icons.Rounded.EditNote,
            showLabel = false,
            enabled = actionsEnabled,
            onClick = onAddNote,
        )
    }
    val save = @Composable {
        EvidenceActionButton(
            label = saveLabel,
            contentDescription = if (saveLabel == t("Save & next")) {
                t("Save and start next item")
            } else {
                t("Save evidence and return to catalogue")
            },
            icon = Icons.Rounded.Check,
            showLabel = false,
            enabled = actionsEnabled && saveEnabled,
            caption = if (saveLabel == t("Save & next")) t("Next") else t("Save"),
            onClick = onSaveAndNext,
        )
    }
    val discard = @Composable {
        EvidenceActionButton(
            label = t("Discard"),
            contentDescription = t("Discard active draft"),
            icon = Icons.Rounded.Close,
            showLabel = false,
            enabled = discardEnabled,
            destructive = true,
            caption = t("Discard"),
            onClick = onDiscard,
        )
    }
    Column(
        modifier = modifier
            .testTag(
                if (leading) {
                    "camera-portrait-actions-leading"
                } else {
                    "camera-portrait-actions-trailing"
                },
            ),
        horizontalAlignment = if (leading) Alignment.Start else Alignment.End,
        verticalArrangement = Arrangement.spacedBy(6.dp),
    ) {
        if (leading) {
            voice()
            note()
        } else {
            save()
            discard()
        }
    }
}

@Composable
internal fun LandscapeEvidenceActions(
    actionsEnabled: Boolean,
    voiceControlState: VoiceControlState,
    voiceControlEnabled: Boolean,
    saveEnabled: Boolean,
    discardEnabled: Boolean,
    onVoiceAction: () -> Unit,
    onAddNote: () -> Unit,
    onSaveAndNext: () -> Unit,
    onDiscard: () -> Unit,
    modifier: Modifier = Modifier,
    saveLabel: String = t("Save & next"),
) {
    val voice = @Composable {
        val (label, contentDescription, icon) = when (voiceControlState) {
            VoiceControlState.Add -> Triple(t("Voice"), t("Add voice note"), Icons.Rounded.Mic)

            VoiceControlState.Stop -> Triple(
                tc("recording", "Stop"),
                t("Stop recording"),
                Icons.Rounded.Stop,
            )

            VoiceControlState.RetrySaving -> Triple(
                tc("caption", "Retry"),
                t("Retry saving voice"),
                Icons.Rounded.Refresh,
            )
        }
        EvidenceActionButton(
            label = label,
            contentDescription = contentDescription,
            icon = icon,
            showLabel = false,
            enabled = voiceControlEnabled,
            onClick = onVoiceAction,
        )
    }
    val note = @Composable {
        EvidenceActionButton(
            label = t("Note"),
            contentDescription = t("Add text note"),
            icon = Icons.Rounded.EditNote,
            showLabel = false,
            enabled = actionsEnabled,
            onClick = onAddNote,
        )
    }
    val save = @Composable {
        EvidenceActionButton(
            label = saveLabel,
            contentDescription = if (saveLabel == t("Save & next")) {
                t("Save and start next item")
            } else {
                t("Save evidence and return to catalogue")
            },
            icon = Icons.Rounded.Check,
            showLabel = false,
            enabled = actionsEnabled && saveEnabled,
            caption = if (saveLabel == t("Save & next")) t("Next") else t("Save"),
            onClick = onSaveAndNext,
        )
    }
    val discard = @Composable {
        EvidenceActionButton(
            label = t("Discard"),
            contentDescription = t("Discard active draft"),
            icon = Icons.Rounded.Close,
            showLabel = false,
            enabled = discardEnabled,
            destructive = true,
            caption = t("Discard"),
            onClick = onDiscard,
        )
    }
    Box(
        modifier = modifier
            .fillMaxSize()
            .testTag("capture-evidence-actions-landscape"),
    ) {
        Column(
            modifier = Modifier
                .align(Alignment.CenterEnd)
                .width(LandscapeActionRailWidth)
                .fillMaxHeight()
                .testTag("camera-landscape-action-controls")
                .padding(horizontal = 8.dp, vertical = 8.dp),
            verticalArrangement = Arrangement.spacedBy(8.dp),
            horizontalAlignment = Alignment.CenterHorizontally,
        ) {
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                voice()
                note()
            }
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                save()
                discard()
            }
        }
    }
}

@Composable
internal fun SupplementEvidenceActions(
    enabled: Boolean,
    saveEnabled: Boolean,
    discardEnabled: Boolean,
    voiceControlState: VoiceControlState,
    voiceEnabled: Boolean,
    saveLabel: String,
    onVoice: () -> Unit,
    onPhoto: () -> Unit,
    onNote: () -> Unit,
    onSave: () -> Unit,
    onDiscard: () -> Unit,
) {
    FlowRow(
        modifier = Modifier.fillMaxWidth().testTag("supplement-evidence-actions"),
        horizontalArrangement = Arrangement.Center,
        verticalArrangement = Arrangement.spacedBy(8.dp),
    ) {
        val voiceLabel = if (voiceControlState ==
            VoiceControlState.RetrySaving
        ) {
            t("Retry voice")
        } else {
            t("Voice")
        }
        EvidenceActionButton(
            voiceLabel,
            if (voiceControlState ==
                VoiceControlState.RetrySaving
            ) {
                t("Retry saving voice")
            } else {
                t("Add voice note")
            },
            Icons.Rounded.Mic,
            true,
            voiceEnabled,
            modifier = Modifier.padding(horizontal = 4.dp),
            onClick = onVoice,
        )
        EvidenceActionButton(
            t("Photo"),
            t("Add photo"),
            Icons.Rounded.PhotoCamera,
            true,
            enabled,
            modifier = Modifier.padding(horizontal = 4.dp),
            onClick = onPhoto,
        )
        EvidenceActionButton(
            t("Note"),
            t("Add text note"),
            Icons.Rounded.EditNote,
            true,
            enabled,
            modifier = Modifier.padding(horizontal = 4.dp),
            onClick = onNote,
        )
        EvidenceActionButton(
            saveLabel,
            if (saveLabel == t("Save & next")) {
                t("Save and start next item")
            } else {
                t("Save evidence and return to catalogue")
            },
            Icons.Rounded.Check,
            true,
            enabled && saveEnabled,
            modifier = Modifier.padding(horizontal = 4.dp),
            onClick = onSave,
        )
        EvidenceActionButton(
            t("Discard"),
            t("Discard active draft"),
            Icons.Rounded.Close,
            true,
            discardEnabled,
            modifier = Modifier.padding(horizontal = 4.dp),
            destructive = true,
            onClick = onDiscard,
        )
    }
}

@Composable
private fun EvidenceActionButton(
    label: String,
    contentDescription: String,
    icon: ImageVector,
    showLabel: Boolean,
    enabled: Boolean,
    modifier: Modifier = Modifier,
    destructive: Boolean = false,
    caption: String? = null,
    onClick: () -> Unit,
) {
    if (!showLabel && caption != null) {
        Column(
            modifier = modifier,
            horizontalAlignment = Alignment.CenterHorizontally,
            verticalArrangement = Arrangement.spacedBy(2.dp),
        ) {
            EvidenceActionButton(
                label = label,
                contentDescription = contentDescription,
                icon = icon,
                showLabel = false,
                enabled = enabled,
                destructive = destructive,
                onClick = onClick,
            )
            Text(
                caption,
                style = MaterialTheme.typography.labelSmall,
                color = Color.White.copy(alpha = if (enabled) 0.9f else 0.45f),
                modifier = Modifier.clearAndSetSemantics {},
            )
        }
        return
    }
    if (!showLabel) {
        Surface(
            modifier = modifier
                .size(48.dp)
                .clip(CircleShape)
                .clickable(enabled = enabled, role = Role.Button, onClick = onClick)
                .semantics { this.contentDescription = contentDescription },
            shape = CircleShape,
            color = androidx.compose.ui.graphics.Color.Black.copy(alpha = 0.64f),
            contentColor =
                if (destructive) {
                    MaterialTheme.colorScheme.error
                } else {
                    Color.White
                },
            border = BorderStroke(
                1.dp,
                Color.White.copy(alpha = 0.42f),
            ),
        ) {
            Box(contentAlignment = Alignment.Center) {
                Icon(icon, contentDescription = null, modifier = Modifier.size(20.dp))
            }
        }
        return
    }
    OutlinedButton(
        onClick = onClick,
        enabled = enabled,
        modifier = modifier
            .heightIn(min = 48.dp)
            .semantics { this.contentDescription = contentDescription },
        colors = ButtonDefaults.outlinedButtonColors(
            containerColor = androidx.compose.ui.graphics.Color.Black.copy(alpha = 0.64f),
            contentColor =
                if (destructive) {
                    MaterialTheme.colorScheme.error
                } else {
                    Color.White
                },
            disabledContentColor = Color.White.copy(alpha = 0.42f),
        ),
        border = BorderStroke(1.dp, Color.White.copy(alpha = 0.42f)),
    ) {
        Icon(icon, contentDescription = null, modifier = Modifier.size(18.dp))
        if (showLabel) Text(label, modifier = Modifier.padding(start = 5.dp))
    }
}

@Composable
internal fun DraftAmendmentActions(
    reviewingVoice: Boolean,
    voiceReviewSaving: Boolean,
    voiceReviewNeedsRetry: Boolean,
    onlyDiscard: Boolean,
    onAddPhoto: () -> Unit,
    onAddNote: () -> Unit,
    onUsePhotosOnly: () -> Unit,
    onSaveWithVoice: () -> Unit,
    onRetryVoicePersistence: () -> Unit,
    onDiscard: () -> Unit,
) {
    Column(
        modifier = Modifier
            .fillMaxWidth()
            .testTag("draft-amendment-actions"),
        verticalArrangement = Arrangement.spacedBy(6.dp),
        horizontalAlignment = Alignment.CenterHorizontally,
    ) {
        if (onlyDiscard) {
            Text(t("This empty voice draft still needs to be discarded."))
        } else if (voiceReviewSaving) {
            Text(t("Saving voice locally…"))
        } else if (voiceReviewNeedsRetry) {
            Button(onClick = onRetryVoicePersistence, modifier = Modifier.fillMaxWidth()) {
                Text(t("Retry saving voice"))
            }
        } else if (reviewingVoice) {
            Button(onClick = onSaveWithVoice, modifier = Modifier.fillMaxWidth()) {
                Text(t("Save with voice"))
            }
            TextButton(onClick = onUsePhotosOnly) { Text(t("Use photos only")) }
        } else {
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                OutlinedButton(onClick = onAddPhoto) { Text(t("+ Photo")) }
                OutlinedButton(onClick = onAddNote) { Text(t("Add note")) }
            }
        }
        if (!onlyDiscard && reviewingVoice && !voiceReviewSaving && !voiceReviewNeedsRetry) {
            OutlinedButton(onClick = onAddPhoto) { Text(t("+ Photo")) }
        }
        if (!voiceReviewSaving) {
            TextButton(onClick = onDiscard) {
                Text(t("Discard item"), color = MaterialTheme.colorScheme.error)
            }
        }
    }
}

@Composable
internal fun CameraPrimaryAction(enabled: Boolean, onClick: () -> Unit) {
    Surface(
        modifier = Modifier
            .size(86.dp)
            .clip(CircleShape)
            .clickable(enabled = enabled, role = Role.Button, onClick = onClick)
            .semantics { this.contentDescription = t("Add photo") }
            .testTag("camera-primary-action"),
        shape = CircleShape,
        color = Color.White.copy(alpha = if (enabled) 1f else 0.42f),
        contentColor = androidx.compose.ui.graphics.Color.Black.copy(
            alpha = if (enabled) 1f else 0.52f,
        ),
        border = BorderStroke(5.dp, Color.White.copy(alpha = 0.4f)),
    ) {
        Box(contentAlignment = Alignment.Center) {
            Icon(
                Icons.Rounded.PhotoCamera,
                contentDescription = null,
                modifier = Modifier.size(34.dp),
            )
        }
    }
}

@Composable
internal fun CameraOverlayIconButton(
    onClick: () -> Unit,
    contentDescription: String,
    enabled: Boolean = true,
    selected: Boolean = false,
    content: @Composable () -> Unit,
) {
    Surface(
        shape = CircleShape,
        color = if (selected) {
            MaterialTheme.colorScheme.primary
        } else {
            androidx.compose.ui.graphics.Color.Black.copy(alpha = 0.58f)
        },
        contentColor = if (selected) MaterialTheme.colorScheme.onPrimary else Color.White,
    ) {
        IconButton(onClick = onClick, enabled = enabled, modifier = Modifier.size(48.dp)) {
            Box(
                Modifier
                    .testTag(contentDescription)
                    .semantics { this.contentDescription = contentDescription },
            ) { content() }
        }
    }
}
