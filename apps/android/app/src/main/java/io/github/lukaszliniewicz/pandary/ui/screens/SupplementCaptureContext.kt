package io.github.lukaszliniewicz.pandary.ui.screens

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.EditNote
import androidx.compose.material.icons.rounded.Mic
import androidx.compose.material.icons.rounded.PhotoCamera
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import io.github.lukaszliniewicz.pandary.domain.CaptureMode
import io.github.lukaszliniewicz.pandary.domain.CaptureProcessingTiming
import io.github.lukaszliniewicz.pandary.domain.CatalogueEntry
import io.github.lukaszliniewicz.pandary.text.t
import io.github.lukaszliniewicz.pandary.ui.components.PandaryCard
import io.github.lukaszliniewicz.pandary.ui.theme.PandaryDesign

/** A UI destination; the repository independently freezes and validates its identity. */
data class SupplementCaptureContext(
    val nodeId: String,
    val title: String,
    val workspaceId: String,
    val authorityKey: String,
    val initialMode: CaptureMode = CaptureMode.Speak,
    val autoStart: Boolean = false,
    val position: Int = 1,
    val total: Int = 1,
    val nextTitle: String? = null,
    /** A photo of a place: its first image is made the place's cover once it has synced. */
    val placePhoto: Boolean = false,
)

internal fun CatalogueEntry.canSupplementOnThisPhone(): Boolean =
    isCachedCanonical && hasValidCachedDetail && !isArchived && !isDeleted

@Composable
internal fun SupplementDestinationCard(
    context: SupplementCaptureContext,
    modifier: Modifier = Modifier,
) {
    PandaryCard(modifier = modifier.fillMaxWidth().testTag("supplement-destination")) {
        Column(
            modifier = Modifier.padding(16.dp),
            verticalArrangement = Arrangement.spacedBy(5.dp),
        ) {
            Text(t("Adding to"), style = MaterialTheme.typography.labelMedium)
            Text(
                context.title,
                style = MaterialTheme.typography.titleLarge,
                maxLines = 3,
                overflow = TextOverflow.Ellipsis,
                modifier = Modifier.testTag("supplement-target-title"),
            )
            if (context.total > 1) {
                Text(
                    t(
                        "Item {position} of {total}",
                        "position" to context.position,
                        "total" to context.total,
                    ),
                    style = MaterialTheme.typography.labelMedium,
                    color = PandaryDesign.colors.muted,
                )
            }
            context.nextTitle?.let { next ->
                Text(
                    t("Next: {next}", "next" to next),
                    style = MaterialTheme.typography.bodySmall,
                    color = PandaryDesign.colors.muted,
                    maxLines = 2,
                    overflow = TextOverflow.Ellipsis,
                )
            }
        }
    }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
internal fun SupplementSettingsSheet(
    context: SupplementCaptureContext,
    processingTiming: CaptureProcessingTiming,
    enabled: Boolean,
    onTiming: (CaptureProcessingTiming) -> Unit,
    onDismiss: () -> Unit,
) {
    ModalBottomSheet(onDismissRequest = onDismiss) {
        Column(
            modifier = Modifier.padding(18.dp),
            verticalArrangement = Arrangement.spacedBy(12.dp),
        ) {
            SupplementDestinationCard(context)
            ProcessingTimingSelector(processingTiming, enabled, onTiming)
        }
    }
}

@Composable
internal fun SupplementCaptureHome(
    context: SupplementCaptureContext,
    enabled: Boolean,
    processingTiming: CaptureProcessingTiming,
    onVoice: () -> Unit,
    onPhoto: () -> Unit,
    onNote: () -> Unit,
    onTiming: (CaptureProcessingTiming) -> Unit,
    modifier: Modifier = Modifier,
) {
    Column(
        modifier = modifier.padding(16.dp),
        verticalArrangement = Arrangement.spacedBy(14.dp),
    ) {
        SupplementDestinationCard(context)
        FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            OutlinedButton(onClick = onVoice, enabled = enabled) {
                Icon(Icons.Rounded.Mic, contentDescription = null)
                Text(t("Voice"), modifier = Modifier.padding(start = 6.dp))
            }
            OutlinedButton(onClick = onPhoto, enabled = enabled) {
                Icon(Icons.Rounded.PhotoCamera, contentDescription = null)
                Text(t("Photo"), modifier = Modifier.padding(start = 6.dp))
            }
            OutlinedButton(onClick = onNote, enabled = enabled) {
                Icon(Icons.Rounded.EditNote, contentDescription = null)
                Text(t("Note"), modifier = Modifier.padding(start = 6.dp))
            }
        }
        ProcessingTimingSelector(processingTiming, enabled, onTiming)
    }
}
