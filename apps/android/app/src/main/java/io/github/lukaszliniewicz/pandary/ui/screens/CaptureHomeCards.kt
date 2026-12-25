package io.github.lukaszliniewicz.pandary.ui.screens

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.Image
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.LazyRow
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.AddAPhoto
import androidx.compose.material.icons.rounded.LocationOn
import androidx.compose.material.icons.rounded.QrCodeScanner
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.alpha
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import io.github.lukaszliniewicz.pandary.domain.CaptureMode
import io.github.lukaszliniewicz.pandary.domain.CapturePersistenceState
import io.github.lukaszliniewicz.pandary.domain.CaptureProcessingTiming
import io.github.lukaszliniewicz.pandary.domain.CaptureRecord
import io.github.lukaszliniewicz.pandary.domain.CatalogueEntry
import io.github.lukaszliniewicz.pandary.domain.LocationNode
import io.github.lukaszliniewicz.pandary.text.t
import io.github.lukaszliniewicz.pandary.ui.components.StatusPill
import io.github.lukaszliniewicz.pandary.ui.components.StatusTone
import io.github.lukaszliniewicz.pandary.ui.theme.PandaryDesign

@Composable
internal fun CaptureSessionHeader(queueCount: Int, onOpenQueue: () -> Unit) {
    Row(
        modifier = Modifier.fillMaxWidth(),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Text(
            t("Capture"),
            modifier = Modifier.weight(1f).semantics { heading() },
            style = MaterialTheme.typography.titleLarge,
        )
        if (queueCount > 0) {
            StatusPill(
                text = t(
                    "{count, plural, one {# queued} other {# queued}}",
                    "count" to queueCount,
                ),
                tone = StatusTone.Accent,
                modifier = Modifier.clickable(role = Role.Button, onClick = onOpenQueue),
            )
        }
    }
}

@Composable
internal fun CaptureHomeContent(
    currentLocation: LocationNode?,
    lastCapture: CaptureRecord?,
    queueCount: Int,
    mode: CaptureMode,
    processingTiming: CaptureProcessingTiming,
    processingEnabled: Boolean,
    onOpenQueue: () -> Unit,
    onChooseLocation: () -> Unit,
    onStart: () -> Unit,
    onIdentifyAsUsual: () -> Unit,
    modifier: Modifier = Modifier,
    activeDraft: CaptureRecord? = null,
    onReviewEvidence: () -> Unit = onStart,
    onScanLabel: () -> Unit = {},
    onPhotographPlace: (() -> Unit)? = null,
    lastCaptureEntry: CatalogueEntry? = null,
    onOpenRecord: ((String) -> Unit)? = null,
    currentPlaceEntry: CatalogueEntry? = null,
    currentPlaceItems: List<CatalogueEntry> = emptyList(),
) {
    val finalizedLastCapture = lastCapture?.takeIf {
        it.persistenceState == CapturePersistenceState.Finalized
    }
    LazyColumn(
        modifier = modifier.fillMaxSize(),
        contentPadding = PaddingValues(start = 16.dp, top = 14.dp, end = 16.dp, bottom = 24.dp),
        verticalArrangement = Arrangement.spacedBy(13.dp),
    ) {
        item { CaptureSessionHeader(queueCount = queueCount, onOpenQueue = onOpenQueue) }
        activeDraft?.takeIf { it.hasAcknowledgedEvidence() }?.let { draft ->
            item {
                Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
                    Text(t("Current draft"), style = MaterialTheme.typography.titleSmall)
                    CaptureDraftEvidenceSummary(draft, processingEnabled, onReviewEvidence)
                }
            }
        }
        item {
            CaptureHomeTiles(
                mode = mode,
                currentLocation = currentLocation,
                onStart = onStart,
                onScanLabel = onScanLabel,
                onChooseLocation = onChooseLocation,
                onPhotographPlace = onPhotographPlace,
                currentPlaceEntry = currentPlaceEntry?.takeIf { it.id == currentLocation?.id },
            )
        }
        if (currentLocation != null && currentPlaceItems.isNotEmpty()) {
            item {
                InThisPlaceStrip(
                    items = currentPlaceItems,
                    onOpenRecord = onOpenRecord,
                )
            }
        }
        // Identify now is the quiet default; only a paused state earns a line on home.
        if (processingTiming != CaptureProcessingTiming.Now) {
            item {
                val asking = processingTiming == CaptureProcessingTiming.Request
                Row(
                    modifier = Modifier.fillMaxWidth().testTag("identify-paused"),
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    Text(
                        if (asking) {
                            t("The next item is a request")
                        } else {
                            t("New items wait to be identified")
                        },
                        style = MaterialTheme.typography.bodyMedium,
                        color = PandaryDesign.colors.muted,
                        modifier = Modifier.weight(1f),
                    )
                    TextButton(
                        onClick = onIdentifyAsUsual,
                        enabled = processingEnabled,
                    ) { Text(if (asking) t("Not a request") else t("Identify now")) }
                }
            }
        }
        if (finalizedLastCapture != null) {
            val entry = lastCaptureEntry?.takeIf { it.id == finalizedLastCapture.id }
            item {
                Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
                    Text(t("Last capture"), style = MaterialTheme.typography.titleSmall)
                    LastCaptureCard(
                        capture = finalizedLastCapture,
                        entry = entry,
                        onOpen = entry?.let { found ->
                            onOpenRecord?.let { open -> { open(found.id) } }
                        },
                    )
                }
            }
        }
    }
}

/**
 * The four everyday starting points, as large tiles: open the camera, set the place from a
 * box label, choose the place by hand, or photograph the place itself.
 */
@Composable
private fun CaptureHomeTiles(
    mode: CaptureMode,
    currentLocation: LocationNode?,
    onStart: () -> Unit,
    onScanLabel: () -> Unit,
    onChooseLocation: () -> Unit,
    onPhotographPlace: (() -> Unit)?,
    currentPlaceEntry: CatalogueEntry?,
) {
    val tileHeight = homeTileHeight()
    val cover = currentPlaceEntry?.let { rememberEntryThumbnail(it, tileSize = 40.dp) }
    Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
        Row(horizontalArrangement = Arrangement.spacedBy(10.dp)) {
            StartCapturingCard(
                mode = mode,
                onStart = onStart,
                modifier = Modifier.weight(1f),
                height = tileHeight,
            )
            HomeTile(
                icon = Icons.Rounded.QrCodeScanner,
                title = t("Scan label"),
                detail = t("Switch to a box by its label"),
                onClick = onScanLabel,
                modifier = Modifier.weight(1f).testTag("home-scan-label"),
                height = tileHeight,
            )
        }
        Row(horizontalArrangement = Arrangement.spacedBy(10.dp)) {
            HomeTile(
                icon = Icons.Rounded.LocationOn,
                title = currentLocation?.name ?: t("Choose a place"),
                detail = currentLocation?.let { place ->
                    listOfNotNull(t("Saving here"), place.parentPath()).joinToString(" · ")
                } ?: t("Where new captures go"),
                onClick = onChooseLocation,
                modifier = Modifier.weight(1f).testTag("home-choose-place"),
                height = tileHeight,
                titleLines = 2,
                detailLines = 1,
                contentDescription = currentLocation?.let { place ->
                    t(
                        "Save to {place}. Change place.",
                        "place" to place.breadcrumb.trimEnd('.'),
                    )
                } ?: t("Save to no place yet. Change place."),
            )
            HomeTile(
                icon = Icons.Rounded.AddAPhoto,
                title = if (currentLocation == null) {
                    t("Photograph a place")
                } else {
                    t("Photograph this place")
                },
                titleLines = 2,
                detailLines = 1,
                detail = when {
                    currentLocation == null -> t("Choose a place first")
                    onPhotographPlace == null -> t("Once it has synced")
                    cover != null -> t("Retake")
                    else -> t("Outside, then inside")
                },
                leading = cover?.let { image ->
                    {
                        Image(
                            bitmap = image,
                            contentDescription = null,
                            contentScale = ContentScale.Crop,
                            modifier = Modifier.size(40.dp).clip(RoundedCornerShape(10.dp))
                                .testTag("home-place-cover"),
                        )
                    }
                },
                onClick = { onPhotographPlace?.invoke() },
                enabled = onPhotographPlace != null,
                modifier = Modifier.weight(1f).testTag("home-photograph-place"),
                height = tileHeight,
            )
        }
    }
}

private fun LocationNode.parentPath(): String? =
    parentBreadcrumb ?: breadcrumb.substringBeforeLast(" › ", "").takeIf(String::isNotBlank)

@Composable
private fun HomeTile(
    icon: ImageVector,
    title: String,
    detail: String,
    onClick: () -> Unit,
    modifier: Modifier = Modifier,
    enabled: Boolean = true,
    emphasised: Boolean = false,
    height: Dp = HomeTileBaseHeight,
    contentDescription: String? = null,
    titleLines: Int = 1,
    detailLines: Int = 2,
    leading: (@Composable () -> Unit)? = null,
) {
    val container = if (emphasised) {
        MaterialTheme.colorScheme.primaryContainer
    } else {
        MaterialTheme.colorScheme.surface
    }
    val content = if (emphasised) {
        MaterialTheme.colorScheme.onPrimaryContainer
    } else {
        MaterialTheme.colorScheme.onSurface
    }
    Surface(
        modifier = modifier
            .height(height)
            .alpha(if (enabled) 1f else 0.55f)
            .clickable(enabled = enabled, role = Role.Button, onClick = onClick)
            .then(
                if (contentDescription != null) {
                    Modifier.semantics(mergeDescendants = true) {
                        this.contentDescription = contentDescription
                    }
                } else {
                    Modifier
                },
            ),
        shape = MaterialTheme.shapes.extraLarge,
        color = container,
        contentColor = content,
        border = BorderStroke(
            1.dp,
            if (emphasised) {
                MaterialTheme.colorScheme.primary.copy(alpha = 0.35f)
            } else {
                PandaryDesign.colors.line
            },
        ),
    ) {
        Column(
            modifier = Modifier.padding(16.dp),
            verticalArrangement = Arrangement.spacedBy(6.dp),
        ) {
            if (leading != null) {
                leading()
            } else {
                Icon(icon, contentDescription = null, modifier = Modifier.size(26.dp))
                Spacer(Modifier.height(4.dp))
            }
            Text(
                title,
                style = MaterialTheme.typography.titleMedium,
                maxLines = titleLines,
                overflow = TextOverflow.Ellipsis,
            )
            Text(
                detail,
                style = MaterialTheme.typography.bodySmall,
                color = if (emphasised) content.copy(alpha = 0.8f) else PandaryDesign.colors.muted,
                maxLines = detailLines,
                overflow = TextOverflow.Ellipsis,
            )
        }
    }
}

@Composable
internal fun StartCapturingCard(
    mode: CaptureMode,
    onStart: () -> Unit,
    modifier: Modifier = Modifier,
    height: Dp = homeTileHeight(),
) {
    HomeTile(
        icon = mode.icon,
        title = t("Open camera"),
        detail = t("Photos, voice and notes"),
        onClick = onStart,
        emphasised = true,
        height = height,
        modifier = modifier.fillMaxWidth().testTag("start-camera-capture"),
    )
}

private val HomeTileBaseHeight = 140.dp

/** Every home tile has the same height; it grows with the font scale so large text never clips. */
@Composable
private fun homeTileHeight(): Dp =
    HomeTileBaseHeight * LocalDensity.current.fontScale.coerceAtLeast(1f)

/**
 * What is already in the current place, newest first, so the same thing is not photographed
 * twice. Each thumbnail opens its record.
 */
@Composable
private fun InThisPlaceStrip(items: List<CatalogueEntry>, onOpenRecord: ((String) -> Unit)?) {
    Column(
        modifier = Modifier.fillMaxWidth().testTag("home-in-this-place"),
        verticalArrangement = Arrangement.spacedBy(6.dp),
    ) {
        Text(
            t(
                "In this place · {count, number}",
                "count" to items.size,
            ),
            style = MaterialTheme.typography.titleSmall,
        )
        LazyRow(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            items(items.take(IN_THIS_PLACE_LIMIT), key = CatalogueEntry::id) { entry ->
                Box(
                    modifier = Modifier
                        .clip(RoundedCornerShape(12.dp))
                        .then(
                            if (onOpenRecord != null) {
                                Modifier.clickable(role = Role.Button) { onOpenRecord(entry.id) }
                            } else {
                                Modifier
                            },
                        ),
                ) { CatalogueThumbnail(entry) }
            }
        }
    }
}

private const val IN_THIS_PLACE_LIMIT = 12
