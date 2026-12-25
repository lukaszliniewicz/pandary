package io.github.lukaszliniewicz.pandary.ui.screens

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.unit.dp
import io.github.lukaszliniewicz.pandary.domain.CatalogueEntry
import io.github.lukaszliniewicz.pandary.domain.NodeReclassificationRecord
import io.github.lukaszliniewicz.pandary.domain.SyncState
import io.github.lukaszliniewicz.pandary.text.t
import io.github.lukaszliniewicz.pandary.ui.components.StatusPill
import io.github.lukaszliniewicz.pandary.ui.components.StatusTone
import io.github.lukaszliniewicz.pandary.ui.theme.PandaryDesign

/** Where an "Ask AI again" request stands. Shown in the status dialog, only once one exists. */
@Composable
internal fun ReclassificationStatusContent(
    entry: CatalogueEntry,
    cachedOnDevice: Boolean,
    reclassification: NodeReclassificationRecord?,
    pendingOperation: SyncState?,
    onRefresh: (() -> Unit)?,
) {
    Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
        Text(t("Ask AI again"), style = MaterialTheme.typography.titleSmall)
        pendingOperation?.let { state ->
            StatusPill(processingDeliveryLabel(state), processingDeliveryTone(state))
        } ?: reclassification?.let { correction ->
            StatusPill(
                reclassificationStateLabel(correction.state),
                when (correction.state) {
                    "generating" -> StatusTone.Accent
                    "proposed", "accepted" -> StatusTone.Positive
                    "failed", "stale" -> StatusTone.Warning
                    else -> StatusTone.Neutral
                },
            )
        }
        Text(
            reclassificationStatusCopy(entry, cachedOnDevice, reclassification, pendingOperation),
            style = MaterialTheme.typography.bodyMedium,
            color = PandaryDesign.colors.muted,
        )
        if (reclassification != null && onRefresh != null) {
            TextButton(
                onClick = onRefresh,
                modifier = Modifier.testTag("catalogue-refresh-reclassification-action"),
            ) { Text(t("Refresh status")) }
        }
    }
}
