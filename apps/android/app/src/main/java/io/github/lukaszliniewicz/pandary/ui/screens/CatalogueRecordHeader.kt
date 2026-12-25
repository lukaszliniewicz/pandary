package io.github.lukaszliniewicz.pandary.ui.screens

import androidx.compose.foundation.clickable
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
import androidx.compose.foundation.lazy.LazyRow
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.CallSplit
import androidx.compose.material.icons.rounded.Description
import androidx.compose.material.icons.rounded.Edit
import androidx.compose.material.icons.rounded.EditNote
import androidx.compose.material.icons.rounded.KeyboardArrowDown
import androidx.compose.material.icons.rounded.LocationOn
import androidx.compose.material.icons.rounded.Mic
import androidx.compose.material.icons.rounded.MoreHoriz
import androidx.compose.material.icons.rounded.PhotoCamera
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import io.github.lukaszliniewicz.pandary.domain.AttributeDefinition
import io.github.lukaszliniewicz.pandary.domain.CatalogueAttributeValue
import io.github.lukaszliniewicz.pandary.domain.CatalogueCategoryAssignment
import io.github.lukaszliniewicz.pandary.domain.CatalogueCollection
import io.github.lukaszliniewicz.pandary.domain.CatalogueEntry
import io.github.lukaszliniewicz.pandary.domain.CatalogueEntrySource
import io.github.lukaszliniewicz.pandary.domain.CatalogueEvidenceImage
import io.github.lukaszliniewicz.pandary.domain.CatalogueFact
import io.github.lukaszliniewicz.pandary.domain.CatalogueSuggestion
import io.github.lukaszliniewicz.pandary.domain.CatalogueTitleSource
import io.github.lukaszliniewicz.pandary.domain.LeftAs
import io.github.lukaszliniewicz.pandary.domain.NodeReclassificationRecord
import io.github.lukaszliniewicz.pandary.domain.OutboxOperation
import io.github.lukaszliniewicz.pandary.domain.ProcessingRunRecord
import io.github.lukaszliniewicz.pandary.domain.RecordState
import io.github.lukaszliniewicz.pandary.domain.SyncState
import io.github.lukaszliniewicz.pandary.domain.attributeDisplayValue
import io.github.lukaszliniewicz.pandary.domain.canEditCanonicalOnThisPhone
import io.github.lukaszliniewicz.pandary.media.SplitCropLocalSource
import io.github.lukaszliniewicz.pandary.media.retainedPhotoManifestOrNull
import io.github.lukaszliniewicz.pandary.sync.ReviewDecisionRequest
import io.github.lukaszliniewicz.pandary.text.t
import io.github.lukaszliniewicz.pandary.ui.components.IconTile
import io.github.lukaszliniewicz.pandary.ui.components.PandaryCard
import io.github.lukaszliniewicz.pandary.ui.components.StatusPill
import io.github.lukaszliniewicz.pandary.ui.components.StatusTone
import io.github.lukaszliniewicz.pandary.ui.theme.PandaryDesign
import java.io.File
import kotlinx.coroutines.delay
import kotlinx.serialization.json.JsonElement

/** The page title section of a record: name, status, place and any sync note. */
@Composable
internal fun RecordHeader(
    entry: CatalogueEntry,
    quantity: Int?,
    cachedOnDevice: Boolean,
    canEditName: Boolean,
    canChangePlace: Boolean,
    pendingNodeMutation: SyncState?,
    pendingNodeOperation: OutboxOperation?,
    onEditName: () -> Unit,
    onChangePlace: () -> Unit,
    onShowStatus: () -> Unit,
) {
    val name = recordDisplayName(entry)
    val hasName = name != NOT_NAMED_YET
    val note = detailEditAvailabilityCopy(
        entry,
        cachedOnDevice,
        pendingNodeMutation,
        pendingNodeOperation,
    )
    Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
        Row(
            horizontalArrangement = Arrangement.spacedBy(8.dp),
            verticalAlignment = Alignment.Top,
        ) {
            Text(
                text = detailPreviewText(name, DETAIL_TITLE_MAX_CHARS),
                style = MaterialTheme.typography.titleLarge,
                color = if (hasName) {
                    MaterialTheme.colorScheme.onSurface
                } else {
                    PandaryDesign.colors.muted
                },
                maxLines = 2,
                overflow = TextOverflow.Ellipsis,
                modifier = Modifier
                    .weight(1f, fill = false)
                    .clickable(enabled = canEditName, onClick = onEditName)
                    .testTag("catalogue-detail-name"),
            )
            if (entry.titleSource == CatalogueTitleSource.Suggested) {
                AiTag(Modifier.padding(top = 6.dp))
            }
        }
        Row(
            horizontalArrangement = Arrangement.spacedBy(8.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            val label = detailPreviewText(
                entry.state.label,
                DETAIL_VALUE_MAX_CHARS,
            )
            val tone = when {
                entry.source == CatalogueEntrySource.Local -> StatusTone.Accent
                entry.state == RecordState.NeedsReview -> StatusTone.Warning
                else -> StatusTone.Neutral
            }
            if (entry.source == CatalogueEntrySource.Canonical && cachedOnDevice) {
                Box(
                    Modifier
                        .clip(CircleShape)
                        .clickable(onClick = onShowStatus)
                        .testTag("catalogue-status-badge"),
                ) { StatusPill(label, tone, icon = Icons.Rounded.KeyboardArrowDown) }
            } else {
                StatusPill(label, tone)
            }
            quantity?.let { StatusPill(t("Count {count}", "count" to it), StatusTone.Neutral) }
        }
        Row(
            modifier = Modifier
                .fillMaxWidth()
                .clickable(enabled = canChangePlace, onClick = onChangePlace),
            horizontalArrangement = Arrangement.spacedBy(8.dp),
            verticalAlignment = Alignment.Top,
        ) {
            Icon(
                Icons.Rounded.LocationOn,
                contentDescription = t("Place"),
                modifier = Modifier.size(20.dp).padding(top = 2.dp),
                tint = PandaryDesign.colors.muted,
            )
            Text(
                text = detailPreviewText(
                    entry.locationBreadcrumb.ifBlank { t("No place yet") },
                    DETAIL_ROW_VALUE_MAX_CHARS,
                ),
                style = MaterialTheme.typography.bodyLarge,
                maxLines = 3,
                overflow = TextOverflow.Ellipsis,
                modifier = Modifier.testTag("catalogue-detail-place"),
            )
        }
        note?.let {
            Text(
                text = it,
                style = MaterialTheme.typography.bodyMedium,
                color = PandaryDesign.colors.muted,
            )
        }
    }
}

/** The name to show: the real one, or "Not named yet" for any placeholder title. */
internal fun recordDisplayName(entry: CatalogueEntry): String = entry.displayTitle()

private fun detailEditAvailabilityCopy(
    entry: CatalogueEntry,
    cachedOnDevice: Boolean,
    pendingNodeMutation: SyncState?,
    pendingNodeOperation: OutboxOperation?,
): String? = when {
    pendingNodeMutation != null -> when (pendingNodeMutation) {
        SyncState.Conflict -> if (pendingNodeOperation.isLifecycleOperation()) {
            t(
                "This archive or restore clashes with a change on the server. Open Queue to choose what to keep.",
            )
        } else {
            t("Your change clashes with one on the server. Open Queue to choose what to keep.")
        }

        SyncState.Failed -> if (pendingNodeOperation.isLifecycleOperation()) {
            t("This archive or restore needs attention in Queue. Nothing has changed yet.")
        } else {
            t("A change needs attention in Queue before this item can be edited again.")
        }

        SyncState.Syncing -> when {
            pendingNodeOperation.isLifecycleOperation() ->
                t("Sending your archive or restore to Pandary…")

            pendingNodeOperation == OutboxOperation.MoveNode -> t("Sending your move to Pandary…")

            pendingNodeOperation == OutboxOperation.SplitNode -> t("Sending your split to Pandary…")

            pendingNodeOperation == OutboxOperation.SetRepresentativeMedia ->
                t("Sending your cover choice to Pandary…")

            else -> t("Sending your edit to Pandary…")
        }

        SyncState.Pending, SyncState.Retrying -> when {
            pendingNodeOperation.isLifecycleOperation() ->
                t("Saved on this phone. The current copy stays until Pandary confirms it.")

            pendingNodeOperation == OutboxOperation.MoveNode ->
                t("Move saved on this phone. Waiting to be sent.")

            pendingNodeOperation == OutboxOperation.SplitNode ->
                t("Split saved on this phone. Waiting for Pandary to create both items.")

            pendingNodeOperation == OutboxOperation.SetRepresentativeMedia ->
                t("Cover choice saved on this phone. Waiting for Pandary to confirm it.")

            else -> t("Saved on this phone. Waiting to be sent.")
        }

        SyncState.Synced, SyncState.Superseded -> null
    }

    entry.source != CatalogueEntrySource.Canonical ->
        t("Not sent to Pandary yet, so it can't be edited here.")

    !cachedOnDevice -> t("This result is from the server and isn't kept on this phone yet.")

    entry.isDeleted -> t("Deleted on Pandary. It can't be changed from this phone.")

    entry.isArchived -> listOfNotNull(
        entry.leftAs?.let(::leftAsReasonLabel) ?: t("Archived"),
        t("Restore it from More to bring it back to Find."),
    ).joinToString(". ")

    !entry.canEditCanonicalOnThisPhone(cachedOnDevice) -> t("This item can't be edited here.")

    else -> null
}

private fun OutboxOperation?.isLifecycleOperation(): Boolean = this in setOf(
    OutboxOperation.ArchiveNode,
    OutboxOperation.RestoreNode,
)

internal fun leftAsReasonLabel(leftAs: LeftAs): String = when (leftAs) {
    LeftAs.WornOut -> t("Worn out")
    LeftAs.ThrownAway -> t("Thrown away")
    LeftAs.Sold -> t("Sold")
    LeftAs.GivenAway -> t("Given away")
    LeftAs.Lost -> t("Lost")
    LeftAs.TakenApart -> t("Taken apart")
}
