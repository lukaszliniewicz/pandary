package io.github.lukaszliniewicz.pandary.ui.screens

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.unit.dp
import io.github.lukaszliniewicz.pandary.domain.CatalogueCropDerivativeState
import io.github.lukaszliniewicz.pandary.domain.CatalogueCropDerivativeStatus
import io.github.lukaszliniewicz.pandary.domain.CatalogueEntry
import io.github.lukaszliniewicz.pandary.domain.CatalogueEntrySource
import io.github.lukaszliniewicz.pandary.domain.CatalogueProcessingSummary
import io.github.lukaszliniewicz.pandary.domain.CatalogueProcessingSummaryRun
import io.github.lukaszliniewicz.pandary.domain.NodeReclassificationRecord
import io.github.lukaszliniewicz.pandary.domain.ProcessingRunRecord
import io.github.lukaszliniewicz.pandary.domain.SyncState
import io.github.lukaszliniewicz.pandary.text.t
import io.github.lukaszliniewicz.pandary.text.tc
import io.github.lukaszliniewicz.pandary.ui.components.StatusPill
import io.github.lukaszliniewicz.pandary.ui.components.StatusTone
import io.github.lukaszliniewicz.pandary.ui.theme.PandaryDesign

/**
 * What is happening to this record, shown when its status badge is tapped. It holds
 * everything that used to be three separate cards: identification, crop preparation
 * and an AI correction in progress.
 */
@Composable
internal fun RecordStatusDialog(
    entry: CatalogueEntry,
    stateLabel: String,
    cachedOnDevice: Boolean,
    processingRun: ProcessingRunRecord?,
    processingSummary: CatalogueProcessingSummary?,
    pendingProcessingOperation: SyncState?,
    pendingProcessingRetry: SyncState?,
    cropStatus: CatalogueCropDerivativeStatus?,
    reclassification: NodeReclassificationRecord?,
    pendingReclassificationOperation: SyncState?,
    onProcess: (() -> Unit)?,
    onRefresh: (() -> Unit)?,
    onRetry: (() -> Unit)?,
    onRefreshCrop: (() -> Unit)?,
    onRefreshReclassification: (() -> Unit)?,
    onDismiss: () -> Unit,
) {
    AlertDialog(
        onDismissRequest = onDismiss,
        modifier = Modifier.testTag("catalogue-status-dialog"),
        title = { Text(stateLabel) },
        text = {
            Column(
                modifier = Modifier.verticalScroll(rememberScrollState()),
                verticalArrangement = Arrangement.spacedBy(12.dp),
            ) {
                ProcessingStatusContent(
                    entry = entry,
                    cachedOnDevice = cachedOnDevice,
                    processingRun = processingRun,
                    processingSummary = processingSummary,
                    pendingProcessingOperation = pendingProcessingOperation,
                    pendingProcessingRetry = pendingProcessingRetry,
                    onProcess = onProcess?.let { process ->
                        {
                            onDismiss()
                            process()
                        }
                    },
                    onRefresh = onRefresh,
                    onRetry = onRetry,
                )
                cropStatus?.let { status ->
                    CropStatusContent(status, onRefreshCrop)
                }
                if (reclassification != null || pendingReclassificationOperation != null) {
                    ReclassificationStatusContent(
                        entry = entry,
                        cachedOnDevice = cachedOnDevice,
                        reclassification = reclassification,
                        pendingOperation = pendingReclassificationOperation,
                        onRefresh = onRefreshReclassification,
                    )
                }
            }
        },
        confirmButton = { TextButton(onClick = onDismiss) { Text(t("Close")) } },
    )
}

@Composable
private fun CropStatusContent(status: CatalogueCropDerivativeStatus, onRefresh: (() -> Unit)?) {
    val copy = cropDerivativeStatusCopy(status)
    Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
        Text(tc("heading", "Crop"), style = MaterialTheme.typography.titleSmall)
        StatusPill(
            copy.label,
            when (status.state) {
                CatalogueCropDerivativeState.Pending -> StatusTone.Accent
                CatalogueCropDerivativeState.Ready -> StatusTone.Positive
                CatalogueCropDerivativeState.Fallback -> StatusTone.Warning
                CatalogueCropDerivativeState.Superseded -> StatusTone.Neutral
            },
        )
        Text(
            copy.detail,
            style = MaterialTheme.typography.bodyMedium,
            color = PandaryDesign.colors.muted,
        )
        onRefresh?.let { refresh ->
            TextButton(
                onClick = refresh,
                modifier = Modifier.testTag("catalogue-refresh-crop-derivative-action"),
            ) { Text(t("Refresh crop status")) }
        }
    }
}

@Composable
private fun ProcessingStatusContent(
    entry: CatalogueEntry,
    cachedOnDevice: Boolean,
    processingRun: ProcessingRunRecord?,
    processingSummary: CatalogueProcessingSummary?,
    pendingProcessingOperation: SyncState?,
    pendingProcessingRetry: SyncState?,
    onProcess: (() -> Unit)?,
    onRefresh: (() -> Unit)?,
    onRetry: (() -> Unit)?,
) {
    Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
        Text(
            processingStatusCopy(
                entry = entry,
                cachedOnDevice = cachedOnDevice,
                run = processingRun,
                summary = processingSummary,
                pendingOperation = pendingProcessingOperation,
                pendingRetry = pendingProcessingRetry,
            ),
            style = MaterialTheme.typography.bodyMedium,
            color = PandaryDesign.colors.muted,
        )
        when {
            pendingProcessingOperation != null -> StatusPill(
                processingDeliveryLabel(pendingProcessingOperation),
                processingDeliveryTone(pendingProcessingOperation),
            )

            processingSummary?.activeRun != null -> ServerProcessingSummaryPill(
                processingSummary.activeRun,
            )

            processingSummary?.hasUnrepresentedActiveRun == true -> StatusPill(
                t("Pandary is identifying this item"),
                StatusTone.Warning,
            )

            processingSummary?.latestRun != null -> ServerProcessingSummaryPill(
                processingSummary.latestRun,
            )

            processingRun != null -> StatusPill(
                processingRunStateLabel(processingRun.state),
                processingRunStateTone(processingRun),
            )

            else -> Unit
        }
        when {
            processingSummary == null && entry.source == CatalogueEntrySource.Canonical &&
                cachedOnDevice -> TextButton(
                onClick = { onRefresh?.invoke() },
                enabled = onRefresh != null,
                modifier = Modifier.testTag("catalogue-refresh-processing-detail-action"),
            ) { Text(t("Refresh first")) }

            onProcess != null -> Button(
                onClick = onProcess,
                modifier = Modifier
                    .fillMaxWidth()
                    .testTag("catalogue-process-action"),
            ) { Text(t("Identify")) }

            pendingProcessingRetry != null -> StatusPill(
                processingDeliveryLabel(pendingProcessingRetry),
                processingDeliveryTone(pendingProcessingRetry),
            )

            onRetry != null -> Button(
                onClick = onRetry,
                modifier = Modifier
                    .fillMaxWidth()
                    .testTag("catalogue-retry-processing-action"),
            ) { Text(t("Try again")) }

            processingSummary?.latestRun?.retryAllowed == true &&
                processingRun?.id == processingSummary.latestRun.id &&
                !processingRun.retryIdempotencySupported ->
                Text(
                    t("Trying again from the phone needs a newer Pandary server."),
                    style = MaterialTheme.typography.bodySmall,
                    color = PandaryDesign.colors.muted,
                )

            else -> Unit
        }
        if ((processingRun != null || processingSummary != null) && onRefresh != null) {
            TextButton(
                onClick = onRefresh,
                modifier = Modifier.testTag("catalogue-refresh-processing-action"),
            ) { Text(t("Refresh status")) }
        }
    }
}

@Composable
private fun ServerProcessingSummaryPill(run: CatalogueProcessingSummaryRun) {
    Row(
        horizontalArrangement = Arrangement.spacedBy(8.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        StatusPill(
            processingRunStateLabel(run.state),
            when {
                run.isActive -> StatusTone.Accent
                run.state == "succeeded" -> StatusTone.Positive
                run.retryAllowed -> StatusTone.Warning
                else -> StatusTone.Neutral
            },
        )
    }
}
