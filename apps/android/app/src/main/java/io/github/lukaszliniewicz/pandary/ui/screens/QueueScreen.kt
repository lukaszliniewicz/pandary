package io.github.lukaszliniewicz.pandary.ui.screens

import android.Manifest
import android.content.Intent
import android.os.Build
import android.os.SystemClock
import android.provider.Settings
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.Image
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Archive
import androidx.compose.material.icons.rounded.CheckCircle
import androidx.compose.material.icons.rounded.CloudDone
import androidx.compose.material.icons.rounded.Inventory2
import androidx.compose.material.icons.rounded.PhotoCamera
import androidx.compose.material.icons.rounded.Print
import androidx.compose.material.icons.rounded.Schedule
import androidx.compose.material.icons.rounded.Sync
import androidx.compose.material.icons.rounded.Warning
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableLongStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.LifecycleEventObserver
import androidx.lifecycle.compose.LocalLifecycleOwner
import io.github.lukaszliniewicz.pandary.domain.CapturePhotoPreviewSource
import io.github.lukaszliniewicz.pandary.domain.CaptureRecord
import io.github.lukaszliniewicz.pandary.domain.OutboxOperation
import io.github.lukaszliniewicz.pandary.domain.OutboxRecord
import io.github.lukaszliniewicz.pandary.domain.SyncActivityRecord
import io.github.lukaszliniewicz.pandary.domain.SyncState
import io.github.lukaszliniewicz.pandary.media.ThumbnailDecodeRequest
import io.github.lukaszliniewicz.pandary.media.tilePixels
import io.github.lukaszliniewicz.pandary.sync.SyncAttentionNotifier
import io.github.lukaszliniewicz.pandary.text.Translations
import io.github.lukaszliniewicz.pandary.text.t
import io.github.lukaszliniewicz.pandary.ui.components.IconTile
import io.github.lukaszliniewicz.pandary.ui.components.PandaryCard
import io.github.lukaszliniewicz.pandary.ui.components.StatusPill
import io.github.lukaszliniewicz.pandary.ui.components.StatusTone
import io.github.lukaszliniewicz.pandary.ui.theme.PandaryDesign
import java.time.Instant
import java.time.LocalDate
import java.time.ZoneId
import java.time.format.DateTimeFormatter

@Composable
fun QueueScreen(
    entries: List<OutboxRecord>,
    recentActivity: List<SyncActivityRecord>,
    onRetry: (String) -> Unit,
    onResolveConflict: (String, Boolean) -> Unit,
    modifier: Modifier = Modifier,
    /** Called while the list is on screen, so that these changes are not announced again. */
    onShown: () -> Unit = {},
    onOpenRecovery: () -> Unit = {},
    authenticated: Boolean = true,
    inactiveWorkspaceRetainedCount: Int = 0,
    captures: List<CaptureRecord> = emptyList(),
    /** Record names by node id, so server changes read as the thing they changed. */
    entityNames: Map<String, String> = emptyMap(),
) {
    var showHistory by rememberSaveable { mutableStateOf(false) }
    val attention = entries
        .filter { it.state in setOf(SyncState.Failed, SyncState.Conflict) }
        .sortedByDescending(OutboxRecord::createdAt)
    val waiting = entries.filter {
        it.state in setOf(SyncState.Pending, SyncState.Syncing, SyncState.Retrying)
    }
    val completed = entries.filterNot(::isUnresolvedQueueEntry)
    val serverHistory = recentActivity.take(12)
    val capturesById = remember(captures) { captures.associateBy(CaptureRecord::id) }
    val historyDays = remember(completed, serverHistory) {
        queueHistoryDays(
            completed.map(QueueHistoryRow::Outbox) + serverHistory.map(QueueHistoryRow::Server),
        )
    }
    val attentionIds = attention.map(OutboxRecord::id)
    LaunchedEffect(attentionIds) { onShown() }
    LazyColumn(
        modifier = modifier.fillMaxSize(),
        contentPadding = PaddingValues(start = 16.dp, top = 12.dp, end = 16.dp, bottom = 30.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        item { QueueStatusCard(attention.size + waiting.size, attention.size) }
        if (authenticated && inactiveWorkspaceRetainedCount > 0) {
            item {
                InactiveWorkspaceNotice(
                    retainedCount = inactiveWorkspaceRetainedCount,
                    onOpenRecovery = onOpenRecovery,
                )
            }
        }
        if (attention.isNotEmpty()) {
            item { QueueSectionHeading(t("Needs attention")) }
            items(attention, key = OutboxRecord::id) { entry ->
                QueueEntryCard(entry, onRetry, onResolveConflict)
            }
        }
        if (waiting.isNotEmpty()) {
            item { QueueSectionHeading(t("Waiting or sending")) }
            items(waiting, key = OutboxRecord::id) { entry ->
                QueueEntryCard(entry, onRetry, onResolveConflict)
            }
        }
        item { QueueNotificationOffer() }
        if (historyDays.isNotEmpty()) {
            item {
                TextButton(
                    onClick = { showHistory = !showHistory },
                    modifier = Modifier.testTag("queue-history-toggle"),
                ) {
                    Text(
                        if (showHistory) {
                            t("Hide history")
                        } else {
                            t("History · {count}", "count" to historyDays.sumOf { it.rows.size })
                        },
                    )
                }
            }
            if (showHistory) {
                historyDays.forEach { day ->
                    item(key = "day-${day.date}") { QueueDayHeading(day.date) }
                    items(day.rows, key = QueueHistoryRow::key) { row ->
                        when (row) {
                            is QueueHistoryRow.Outbox -> QueueHistoryEntry(
                                entry = row.entry,
                                photoPath = row.entry.photoPath
                                    ?: capturesById[row.entry.aggregateId]?.photoPath,
                            )

                            is QueueHistoryRow.Server -> QueueServerActivityEntry(
                                row.activity,
                                entityNames[row.activity.entityId],
                            )
                        }
                    }
                }
            }
        }
    }
}

/** Nobody reads the question and refuses it this fast. */
private const val UNASKED_ANSWER_MILLIS = 700L

/** Offers notifications while the phone does not allow them, and disappears once it does. */
@Composable
private fun QueueNotificationOffer() {
    val context = LocalContext.current
    val lifecycleOwner = LocalLifecycleOwner.current
    var allowed by remember { mutableStateOf(SyncAttentionNotifier.canNotify(context)) }
    DisposableEffect(lifecycleOwner) {
        // It may have been changed in the phone's settings.
        val observer = LifecycleEventObserver { _, event ->
            if (event == Lifecycle.Event.ON_RESUME) {
                allowed = SyncAttentionNotifier.canNotify(context)
            }
        }
        lifecycleOwner.lifecycle.addObserver(observer)
        onDispose { lifecycleOwner.lifecycle.removeObserver(observer) }
    }
    if (allowed) return
    val openSettings = {
        context.startActivity(
            Intent(Settings.ACTION_APP_NOTIFICATION_SETTINGS)
                .putExtra(Settings.EXTRA_APP_PACKAGE, context.packageName),
        )
    }
    var askedAt by remember { mutableLongStateOf(0L) }
    val launcher = rememberLauncherForActivityResult(
        ActivityResultContracts.RequestPermission(),
    ) { granted ->
        allowed = SyncAttentionNotifier.canNotify(context)
        // After two refusals Android answers at once, without asking. Only its settings help then.
        val answeredItself = SystemClock.elapsedRealtime() - askedAt < UNASKED_ANSWER_MILLIS
        if (!allowed && (granted || answeredItself)) openSettings()
    }
    TextButton(
        onClick = {
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
                askedAt = SystemClock.elapsedRealtime()
                launcher.launch(Manifest.permission.POST_NOTIFICATIONS)
            } else {
                openSettings()
            }
        },
        modifier = Modifier.testTag("queue-notifications"),
    ) {
        Text(t("Notify me when a change needs attention"))
    }
}

@Composable
private fun QueueSectionHeading(text: String) {
    Text(text, style = MaterialTheme.typography.titleMedium)
}

@Composable
private fun QueueDayHeading(date: LocalDate) {
    Text(
        queueDayLabel(date, LocalDate.now()),
        style = MaterialTheme.typography.titleSmall,
        color = PandaryDesign.colors.muted,
        modifier = Modifier.padding(top = 4.dp),
    )
}

@Composable
private fun QueueHistoryEntry(entry: OutboxRecord, photoPath: String?) {
    PandaryCard(modifier = Modifier.fillMaxWidth()) {
        Row(
            modifier = Modifier.padding(13.dp),
            horizontalArrangement = Arrangement.spacedBy(12.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            QueueThumbnail(
                photoPath = photoPath,
                fallback = queueEntryIcon(entry),
                fallbackDescription = null,
            )
            Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(2.dp)) {
                Text(
                    queueEntryTitle(entry),
                    style = MaterialTheme.typography.titleSmall,
                    maxLines = 2,
                )
                Text(
                    "${queueOperationLabel(entry.operation)} · ${queueClockTime(entry.createdAt)}",
                    style = MaterialTheme.typography.bodySmall,
                    color = PandaryDesign.colors.muted,
                )
            }
        }
    }
}

@Composable
private fun QueueServerActivityEntry(activity: SyncActivityRecord, name: String?) {
    PandaryCard(modifier = Modifier.fillMaxWidth()) {
        Row(
            modifier = Modifier.padding(13.dp),
            horizontalArrangement = Arrangement.spacedBy(12.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            IconTile(Icons.Rounded.CloudDone, contentDescription = null)
            Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(2.dp)) {
                Text(
                    name ?: t("Item no longer on this phone"),
                    style = MaterialTheme.typography.titleSmall,
                    maxLines = 1,
                    overflow = TextOverflow.Ellipsis,
                )
                Text(
                    "${serverActivityLabel(
                        activity.operation,
                    )} · ${queueClockTime(activity.createdAt)}",
                    style = MaterialTheme.typography.bodySmall,
                    color = PandaryDesign.colors.muted,
                )
            }
        }
    }
}

@Composable
private fun QueueThumbnail(
    photoPath: String?,
    fallback: ImageVector,
    fallbackDescription: String?,
) {
    val context = LocalContext.current
    val density = LocalDensity.current.density
    val request = remember(density) {
        ThumbnailDecodeRequest(
            maxLongSidePx = 640,
            minShortSidePx = tilePixels(44f, density),
        )
    }
    val preview = rememberCataloguePhotoPreview(
        source = photoPath?.let { CapturePhotoPreviewSource(it, sha256 = null, byteSize = null) },
        appFilesDir = context.filesDir,
        request = request,
    )
    Surface(
        modifier = Modifier.size(44.dp),
        shape = MaterialTheme.shapes.medium,
        color = PandaryDesign.colors.raised,
        border = BorderStroke(1.dp, PandaryDesign.colors.line),
    ) {
        val bitmap = preview?.bitmap
        if (bitmap != null) {
            Image(
                bitmap = bitmap,
                contentDescription = null,
                contentScale = ContentScale.Crop,
            )
        } else {
            Box(contentAlignment = Alignment.Center) {
                Icon(
                    fallback,
                    contentDescription = fallbackDescription,
                    modifier = Modifier.size(20.dp),
                    tint = PandaryDesign.colors.muted,
                )
            }
        }
    }
}

@Composable
private fun InactiveWorkspaceNotice(retainedCount: Int, onOpenRecovery: () -> Unit) {
    Surface(
        modifier = Modifier.fillMaxWidth(),
        shape = MaterialTheme.shapes.large,
        color = PandaryDesign.colors.warningWash,
        contentColor = PandaryDesign.colors.warning,
    ) {
        Row(
            modifier = Modifier.padding(15.dp),
            horizontalArrangement = Arrangement.spacedBy(12.dp),
            verticalAlignment = Alignment.Top,
        ) {
            Icon(Icons.Rounded.Warning, contentDescription = null, modifier = Modifier.size(24.dp))
            Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                Text(
                    text =
                        t(
                            "{retainedCount, plural, one {# item is safely kept from another workspace. It won’t sync to this workspace.} other {# items are safely kept from another workspace. They won’t sync to this workspace.}} Switch back to the original workspace to continue.",
                            "retainedCount" to retainedCount,
                        ),
                    style = MaterialTheme.typography.bodyMedium,
                )
                TextButton(onClick = onOpenRecovery) {
                    Text(t("Recover local copies"))
                }
            }
        }
    }
}

@Composable
private fun QueueStatusCard(queueCount: Int, attentionCount: Int) {
    Surface(
        modifier = Modifier.fillMaxWidth(),
        shape = MaterialTheme.shapes.large,
        color = MaterialTheme.colorScheme.primaryContainer,
        contentColor = MaterialTheme.colorScheme.onPrimaryContainer,
    ) {
        Row(
            modifier = Modifier.padding(13.dp),
            horizontalArrangement = Arrangement.spacedBy(12.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Icon(
                if (attentionCount > 0) Icons.Rounded.Warning else Icons.Rounded.Sync,
                contentDescription = null,
                modifier = Modifier.size(22.dp),
            )
            Column(Modifier.weight(1f)) {
                Text(
                    if (queueCount == 0) {
                        t("No queued actions")
                    } else {
                        t(
                            "{queueCount, plural, one {# action} other {# actions}} remaining",
                            "queueCount" to queueCount,
                        )
                    },
                    style = MaterialTheme.typography.titleMedium,
                )
                if (attentionCount > 0) {
                    Text(
                        t(
                            "{attentionCount, plural, one {# needs} other {# need}} attention",
                            "attentionCount" to attentionCount,
                        ),
                        style = MaterialTheme.typography.bodySmall,
                    )
                }
            }
        }
    }
}

@Composable
private fun QueueEntryCard(
    entry: OutboxRecord,
    onRetry: (String) -> Unit,
    onResolveConflict: (String, Boolean) -> Unit,
) {
    PandaryCard(modifier = Modifier.fillMaxWidth()) {
        Row(
            modifier = Modifier.padding(13.dp),
            horizontalArrangement = Arrangement.spacedBy(12.dp),
            verticalAlignment = Alignment.Top,
        ) {
            IconTile(icon = queueEntryIcon(entry), contentDescription = null)
            Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                Text(queueEntryTitle(entry), style = MaterialTheme.typography.titleMedium)
                Text(
                    entry.detail,
                    style = MaterialTheme.typography.bodyMedium,
                    color = PandaryDesign.colors.muted,
                )
                Text(
                    queueOperationLabel(entry.operation),
                    style = MaterialTheme.typography.labelMedium,
                    color = PandaryDesign.colors.faint,
                )
                queueIssueCopy(entry)?.let { error ->
                    Text(
                        error,
                        style = MaterialTheme.typography.bodySmall,
                        color = MaterialTheme.colorScheme.error,
                    )
                }
                when (entry.state) {
                    SyncState.Conflict -> Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                        TextButton(onClick = { onResolveConflict(entry.id, false) }) {
                            Text(
                                if (entry.operation == OutboxOperation.ProcessNode) {
                                    t("Use Pandary status")
                                } else {
                                    t("Use server")
                                },
                            )
                        }
                        if (entry.operation !in setOf(
                                OutboxOperation.ProcessNode,
                                OutboxOperation.RetryProcessingRun,
                                OutboxOperation.RequestReclassification,
                            )
                        ) {
                            TextButton(onClick = {
                                onResolveConflict(entry.id, true)
                            }) { Text(t("Keep mine")) }
                        }
                    }

                    SyncState.Failed -> TextButton(onClick = {
                        onRetry(entry.id)
                    }) { Text(t("Try again")) }

                    else -> Unit
                }
            }
            val (status, tone) = when (entry.state) {
                SyncState.Pending -> t("Waiting") to StatusTone.Neutral
                SyncState.Syncing -> t("Sending") to StatusTone.Accent
                SyncState.Retrying -> t("Retrying") to StatusTone.Neutral
                SyncState.Synced -> t("Synced") to StatusTone.Positive
                SyncState.Failed -> t("Needs attention") to StatusTone.Warning
                SyncState.Conflict -> t("Conflict") to StatusTone.Warning
                SyncState.Superseded -> t("Resolved") to StatusTone.Neutral
            }
            StatusPill(status, tone)
        }
    }
}

internal fun isUnresolvedQueueEntry(entry: OutboxRecord): Boolean =
    entry.state !in setOf(SyncState.Synced, SyncState.Superseded)

/** A history row is either queued work that finished or a change reported by the server. */
internal sealed interface QueueHistoryRow {
    val key: String
    val createdAt: Long

    data class Outbox(val entry: OutboxRecord) : QueueHistoryRow {
        override val key: String get() = entry.id
        override val createdAt: Long get() = entry.createdAt
    }

    data class Server(val activity: SyncActivityRecord) : QueueHistoryRow {
        override val key: String get() = "server-${activity.id}"
        override val createdAt: Long get() = activity.createdAt
    }
}

internal data class QueueHistoryDay(val date: LocalDate, val rows: List<QueueHistoryRow>)

/** Newest day first, newest row first inside each day, so failures surface above older work. */
internal fun queueHistoryDays(
    rows: List<QueueHistoryRow>,
    zone: ZoneId = ZoneId.systemDefault(),
): List<QueueHistoryDay> = rows
    .sortedByDescending(QueueHistoryRow::createdAt)
    .groupBy { row ->
        Instant.ofEpochMilli(row.createdAt).atZone(zone).toLocalDate()
    }
    .entries
    .sortedByDescending { it.key }
    .map { (date, dayRows) -> QueueHistoryDay(date, dayRows) }

internal fun queueDayLabel(date: LocalDate, today: LocalDate): String = when (date) {
    today -> t("Today")
    today.minusDays(1) -> t("Yesterday")
    else -> QUEUE_DAY_FORMATTER.format(date)
}

internal fun queueClockTime(epochMillis: Long, zone: ZoneId = ZoneId.systemDefault()): String =
    QUEUE_TIME_FORMATTER.format(Instant.ofEpochMilli(epochMillis).atZone(zone))

internal fun queueEntryTitle(entry: OutboxRecord): String {
    // Evidence for a record is stored under this English title.
    val target = entry.title.removePrefix("Add to ")
    return when {
        entry.operation == OutboxOperation.AppendObservation && target != entry.title ->
            t("Add to “{title}”", "title" to captureTitle(target))

        entry.title == "Evidence" -> t("Photos")

        else -> captureTitle(entry.title)
    }
}

/**
 * Plain words for every queued operation. The `when` is exhaustive on purpose: a new
 * [OutboxOperation] must be named here before it can ship.
 */
internal fun queueOperationLabel(operation: OutboxOperation): String = when (operation) {
    OutboxOperation.CreateLocation -> t("Place added")
    OutboxOperation.UpsertLocation -> t("Place saved")
    OutboxOperation.CreateObservation -> t("Capture saved")
    OutboxOperation.UpsertCapture -> t("Capture saved")
    OutboxOperation.AppendObservation -> t("Photos added")
    OutboxOperation.UploadMedia -> t("Photo uploaded")
    OutboxOperation.EditNode -> t("Details saved")
    OutboxOperation.SetNodeAttribute -> t("Property saved")
    OutboxOperation.ClearNodeAttribute -> t("Property cleared")
    OutboxOperation.SetNodeLoan -> t("Loan saved")
    OutboxOperation.SetNodeStock -> t("Stock saved")
    OutboxOperation.ChangeNodeQuantity -> t("Count changed")
    OutboxOperation.MoveNode -> t("Item moved")
    OutboxOperation.ReplaceNodeCollections -> t("Collections updated")
    OutboxOperation.SplitNode -> t("Count split")
    OutboxOperation.SetRepresentativeMedia -> t("Cover photo changed")
    OutboxOperation.ArchiveNode -> t("Item archived")
    OutboxOperation.RestoreNode -> t("Item restored")
    OutboxOperation.ProcessNode -> t("Photos identified")
    OutboxOperation.RetryProcessingRun -> t("Identification retried")
    OutboxOperation.RequestReclassification -> t("AI check requested")
    OutboxOperation.BindLabel -> t("Label assigned")
    OutboxOperation.PrintLabel -> t("Label printed")
    OutboxOperation.ResolveConflict -> t("Conflict resolved")
}

/** Plain words for what the server recorded; unknown operations fall back to their own name. */
internal fun serverActivityLabel(operation: String): String = when (operation.lowercase()) {
    "create", "created" -> t("Added")
    "update", "updated" -> t("Updated")
    "delete", "deleted" -> t("Removed")
    "evidence_added" -> t("Photos received")
    "evidence_removed" -> t("Photo removed")
    "model_proposals_added" -> t("AI suggestions ready")
    "proposals_reviewed" -> t("Suggestions reviewed")
    "transcription_proposed" -> t("Voice note transcribed")
    "crop_derivative_ready" -> t("Photo cropped")
    "representative_media_updated" -> t("Cover photo changed")
    "photo_order_updated" -> t("Photos reordered")
    "moved" -> t("Moved")
    "archived" -> t("Archived")
    "restored" -> t("Restored")
    "replaced" -> t("Replaced")
    "attribute_updated" -> t("Property saved")
    "attribute_cleared" -> t("Property cleared")
    "tag_added" -> t("Tag added")
    "tag_removed" -> t("Tag removed")
    "taxon_added", "taxon_removed", "taxa_replaced" -> t("Category changed")
    "label_bound" -> t("Label assigned")
    "label_revoked" -> t("Label removed")
    "label_marking_updated" -> t("Label updated")
    "book_bound" -> t("Book details linked")
    "reclassification_accepted" -> t("AI check accepted")
    "split_result_created" -> t("Split into a new item")
    "split_source_archived" -> t("Split into items")
    "merge_target_updated" -> t("Merged")
    "merge_source_archived" -> t("Merged into another item")
    "document_revision_proposed" -> t("Document text ready")
    "document_corrected" -> t("Document text corrected")
    else -> operation.replace('_', ' ').replaceFirstChar { it.titlecase() }
}

private fun queueEntryIcon(entry: OutboxRecord): ImageVector = when {
    entry.state == SyncState.Synced || entry.state == SyncState.Superseded ->
        Icons.Rounded.CheckCircle

    entry.state == SyncState.Failed || entry.state == SyncState.Conflict ->
        Icons.Rounded.Warning

    else -> when (entry.operation) {
        OutboxOperation.PrintLabel, OutboxOperation.BindLabel -> Icons.Rounded.Print

        OutboxOperation.UpsertLocation,
        OutboxOperation.CreateLocation,
        OutboxOperation.EditNode,
        OutboxOperation.SetNodeAttribute,
        OutboxOperation.ClearNodeAttribute,
        OutboxOperation.SetNodeLoan,
        OutboxOperation.SetNodeStock,
        OutboxOperation.ChangeNodeQuantity,
        OutboxOperation.MoveNode,
        OutboxOperation.ReplaceNodeCollections,
        OutboxOperation.SplitNode,
        OutboxOperation.SetRepresentativeMedia,
        -> Icons.Rounded.Inventory2

        OutboxOperation.ArchiveNode,
        OutboxOperation.RestoreNode,
        -> Icons.Rounded.Archive

        OutboxOperation.ProcessNode,
        OutboxOperation.RetryProcessingRun,
        OutboxOperation.RequestReclassification,
        -> Icons.Rounded.Sync

        OutboxOperation.UpsertCapture,
        OutboxOperation.CreateObservation,
        OutboxOperation.AppendObservation,
        OutboxOperation.UploadMedia,
        -> Icons.Rounded.PhotoCamera

        OutboxOperation.ResolveConflict -> Icons.Rounded.Warning
    }
}

internal fun queueIssueCopy(entry: OutboxRecord): String? = when {
    entry.waitingForFailedStep ->
        t(
            "Waiting for an earlier step in this chain that needs attention. Try again there first, and this work will continue.",
        )

    entry.state != SyncState.Conflict -> entry.lastError

    entry.operation == OutboxOperation.ReplaceNodeCollections ->
        t(
            "Pandary's Collection memberships changed after this edit was saved. Use server to discard the phone's edit, or Keep mine to apply it to the latest server version.",
        )

    entry.operation == OutboxOperation.ProcessNode ->
        t("Pandary already has newer processing status for this record. Use Pandary status below.")

    entry.operation == OutboxOperation.AppendObservation ->
        t(
            "Pandary could not accept this addition as it stands. Use server to discard the queued addition (its photos and notes stay on this phone), or Keep mine to add it to the record again.",
        )

    entry.operation == OutboxOperation.SetNodeLoan ->
        t(
            "Pandary could not save this loan: the record changed there, or a loan property is no longer in use. Use server to discard it, or Keep mine to send it again.",
        )

    entry.operation == OutboxOperation.ChangeNodeQuantity ->
        t(
            "Pandary could not count this: the quantity is no longer in use for this record. Use server to discard it, or Keep mine to send it again.",
        )

    entry.operation in
        setOf(OutboxOperation.RetryProcessingRun, OutboxOperation.RequestReclassification) ->
        t(
            "Pandary changed this work before the queued request arrived. Use the current server status below.",
        )

    else ->
        t(
            "Pandary changed this record before the queued update arrived. Use server to discard the phone's edit, or Keep mine to apply it to the latest server version.",
        )
}

private val QUEUE_DAY_FORMATTER: DateTimeFormatter
    get() =
        DateTimeFormatter.ofPattern("d MMM yyyy", Translations.locale)

private val QUEUE_TIME_FORMATTER: DateTimeFormatter
    get() =
        DateTimeFormatter.ofPattern("HH:mm", Translations.locale)
