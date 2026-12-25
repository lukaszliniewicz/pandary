package io.github.lukaszliniewicz.pandary.ui.screens

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.border
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Button
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.unit.dp
import io.github.lukaszliniewicz.pandary.domain.LabelScanResult
import io.github.lukaszliniewicz.pandary.text.t

/** What the camera says while it waits for, checks or explains a scanned label. */
internal sealed interface LabelScanStatus {
    data object Waiting : LabelScanStatus

    data object Checking : LabelScanStatus

    data class Problem(val message: String) : LabelScanStatus

    data class Record(val nodeId: String, val title: String) : LabelScanStatus
}

/** Maps a resolved label to the overlay; a destination is handled by the caller instead. */
internal fun LabelScanResult.toScanStatus(): LabelScanStatus? = when (this) {
    is LabelScanResult.Destination -> null
    is LabelScanResult.Record -> LabelScanStatus.Record(nodeId, title)
    is LabelScanResult.NotOnPhone -> LabelScanStatus.Problem(message)
    is LabelScanResult.NotPandary -> LabelScanStatus.Problem(message)
}

/** A label is only looked up when the camera is not already busy with, or showing, another. */
internal fun LabelScanStatus.acceptsNewCode(): Boolean =
    this == LabelScanStatus.Waiting || this is LabelScanStatus.Problem

/** Label scanning inside the capture session: the camera stays bound, only its chrome changes. */
internal data class CameraLabelScan(
    val status: LabelScanStatus,
    val onOpenRecord: ((String) -> Unit)?,
    val onScanAgain: () -> Unit,
    val onStop: () -> Unit,
)

/** A square guide over the middle of the preview; QR codes decode anywhere in the frame. */
@Composable
internal fun LabelScanReticle(modifier: Modifier = Modifier) {
    BoxWithConstraints(modifier.fillMaxSize(), contentAlignment = Alignment.Center) {
        val side = minOf(maxWidth, maxHeight) * 0.62f
        Box(
            Modifier
                .size(side)
                .border(
                    BorderStroke(3.dp, Color.White.copy(alpha = 0.85f)),
                    RoundedCornerShape(24.dp),
                )
                .testTag("label-scan-reticle"),
        )
    }
}

@Composable
internal fun LabelScanStatusCard(
    status: LabelScanStatus,
    onOpenRecord: ((String) -> Unit)?,
    onScanAgain: () -> Unit,
    modifier: Modifier = Modifier,
) {
    Surface(
        modifier = modifier.fillMaxWidth().testTag("label-scan-status"),
        shape = MaterialTheme.shapes.large,
        color = MaterialTheme.colorScheme.surface.copy(alpha = 0.94f),
        contentColor = MaterialTheme.colorScheme.onSurface,
    ) {
        Column(
            modifier = Modifier.padding(horizontal = 16.dp, vertical = 12.dp),
            verticalArrangement = Arrangement.spacedBy(6.dp),
        ) {
            when (status) {
                LabelScanStatus.Waiting -> Text(t("Point the camera at a box or shelf label."))

                LabelScanStatus.Checking -> Text(t("Checking the label…"))

                is LabelScanStatus.Problem -> {
                    Text(status.message)
                    TextButton(onClick = onScanAgain) { Text(t("Scan another label")) }
                }

                is LabelScanStatus.Record -> {
                    Text(
                        t(
                            "This label is on {title}, an item rather than a place.",
                            "title" to status.title,
                        ),
                    )
                    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        if (onOpenRecord != null) {
                            Button(onClick = { onOpenRecord(status.nodeId) }) {
                                Text(t("Open item"))
                            }
                        }
                        TextButton(onClick = onScanAgain) { Text(t("Scan another label")) }
                    }
                }
            }
        }
    }
}

/** Replaces the shutter row while scanning, so a stray tap cannot try to take a photo. */
@Composable
internal fun LabelScanStopButton(onStop: () -> Unit, modifier: Modifier = Modifier) {
    OutlinedButton(
        onClick = onStop,
        modifier = modifier.testTag("label-scan-stop"),
        border = BorderStroke(1.dp, Color.White.copy(alpha = 0.7f)),
    ) {
        Text(t("Back to photos"), color = Color.White)
    }
}
