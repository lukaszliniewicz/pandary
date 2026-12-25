package io.github.lukaszliniewicz.pandary.ui.screens

import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.RowScope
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
import io.github.lukaszliniewicz.pandary.domain.CaptureMode
import io.github.lukaszliniewicz.pandary.domain.CatalogueAttributeValue
import io.github.lukaszliniewicz.pandary.domain.CatalogueCategoryAssignment
import io.github.lukaszliniewicz.pandary.domain.CatalogueCollection
import io.github.lukaszliniewicz.pandary.domain.CatalogueEntry
import io.github.lukaszliniewicz.pandary.domain.CatalogueEntrySource
import io.github.lukaszliniewicz.pandary.domain.CatalogueEvidenceImage
import io.github.lukaszliniewicz.pandary.domain.CatalogueFact
import io.github.lukaszliniewicz.pandary.domain.CatalogueSuggestion
import io.github.lukaszliniewicz.pandary.domain.CatalogueTitleSource
import io.github.lukaszliniewicz.pandary.domain.NodeReclassificationRecord
import io.github.lukaszliniewicz.pandary.domain.OutboxOperation
import io.github.lukaszliniewicz.pandary.domain.ProcessingRunRecord
import io.github.lukaszliniewicz.pandary.domain.SyncState
import io.github.lukaszliniewicz.pandary.domain.attributeDisplayValue
import io.github.lukaszliniewicz.pandary.domain.hasStoredCoverSelection
import io.github.lukaszliniewicz.pandary.media.SplitCropLocalSource
import io.github.lukaszliniewicz.pandary.media.retainedPhotoManifestOrNull
import io.github.lukaszliniewicz.pandary.sync.ReviewDecisionRequest
import io.github.lukaszliniewicz.pandary.text.t
import io.github.lukaszliniewicz.pandary.ui.components.IconTile
import io.github.lukaszliniewicz.pandary.ui.components.PandaryCard
import io.github.lukaszliniewicz.pandary.ui.components.SectionHeading
import io.github.lukaszliniewicz.pandary.ui.components.StatusPill
import io.github.lukaszliniewicz.pandary.ui.components.StatusTone
import io.github.lukaszliniewicz.pandary.ui.theme.PandaryDesign
import java.io.File
import kotlinx.coroutines.delay
import kotlinx.serialization.json.JsonElement

/** What the record page offers now. An action that is null is not shown. */
internal class RecordActions(
    val edit: (() -> Unit)?,
    val move: (() -> Unit)?,
    val lend: (() -> Unit)?,
    val stock: (() -> Unit)?,
    val share: (() -> Unit)?,
    val fitInto: (() -> Unit)?,
    val addPart: (() -> Unit)?,
    val split: (() -> Unit)?,
    val chooseCover: (() -> Unit)?,
    val identify: (() -> Unit)?,
    val askAgain: (() -> Unit)?,
    val printLabel: (() -> Unit)?,
    val archiveOrRestore: (() -> Unit)?,
) {
    val hasMore: Boolean = listOf(
        lend,
        stock,
        share,
        fitInto,
        addPart,
        split,
        chooseCover,
        identify,
        askAgain,
        printLabel,
        archiveOrRestore,
    ).any { it != null }

    val hasAny: Boolean = edit != null || move != null || hasMore
}

/** Adds a voice note, photo or written note to the record. */
@Composable
internal fun SupplementActionsRow(onSupplement: (CaptureMode) -> Unit) {
    ActionRow(t("Add")) {
        ActionButton(
            label = t("Voice"),
            icon = Icons.Rounded.Mic,
            tag = "catalogue-detail-add-voice",
            modifier = Modifier.weight(1f),
        ) { onSupplement(CaptureMode.Speak) }
        ActionButton(
            label = t("Photo"),
            icon = Icons.Rounded.PhotoCamera,
            tag = "catalogue-detail-add-photo",
            modifier = Modifier.weight(1f),
        ) { onSupplement(CaptureMode.Snap) }
        ActionButton(
            label = t("Note"),
            icon = Icons.Rounded.EditNote,
            tag = "catalogue-detail-add-note",
            modifier = Modifier.weight(1f),
        ) { onSupplement(CaptureMode.Write) }
    }
}

@Composable
internal fun RecordActionsRow(entry: CatalogueEntry, actions: RecordActions) {
    ActionRow(t("Edit")) {
        actions.edit?.let { edit ->
            ActionButton(
                label = t("Edit"),
                icon = Icons.Rounded.Edit,
                tag = "catalogue-edit-action",
                modifier = Modifier.weight(1f),
                onClick = edit,
            )
        }
        actions.move?.let { move ->
            ActionButton(
                label = t("Move"),
                icon = Icons.Rounded.LocationOn,
                tag = "catalogue-move-action",
                modifier = Modifier.weight(1f),
                onClick = move,
            )
        }
        if (actions.hasMore) MoreActions(entry, actions, Modifier.weight(1f))
    }
}

@Composable
private fun MoreActions(entry: CatalogueEntry, actions: RecordActions, modifier: Modifier) {
    var expanded by rememberSaveable(entry.id) { mutableStateOf(false) }

    val close = { expanded = false }

    Box(modifier) {
        ActionButton(
            label = t("More"),
            icon = Icons.Rounded.MoreHoriz,
            tag = "catalogue-record-actions",
            modifier = Modifier.fillMaxWidth(),
        ) { expanded = true }
        DropdownMenu(expanded = expanded, onDismissRequest = close) {
            MoreItem(t("Lend"), "catalogue-lend-action", actions.lend, close)
            MoreItem(t("Stock"), "catalogue-stock-action", actions.stock, close)
            MoreItem(t("Share"), "catalogue-share-action", actions.share, close)
            MoreItem(t("Fit into…"), "catalogue-fit-action", actions.fitInto, close)
            MoreItem(t("Add a part…"), "catalogue-add-part-action", actions.addPart, close)
            MoreItem(t("Split into items"), "catalogue-split-action", actions.split, close)
            MoreItem(
                if (entry.hasStoredCoverSelection() ||
                    entry.representativeMediaSource in setOf("manual", "unknown")
                ) {
                    t("Change cover photo")
                } else {
                    t("Choose cover photo")
                },
                "catalogue-cover-action",
                actions.chooseCover,
                close,
            )
            MoreItem(t("Identify"), "catalogue-process-menu-action", actions.identify, close)
            MoreItem(t("Ask AI again"), "catalogue-reclassify-action", actions.askAgain, close)
            MoreItem(t("Print label"), "catalogue-label-action", actions.printLabel, close)
            MoreItem(
                if (entry.isArchived) t("Restore item") else t("Archive item"),
                "catalogue-lifecycle-action",
                actions.archiveOrRestore,
                close,
            )
        }
    }
}

/** One line of the More menu; nothing when its action is not available. */
@Composable
private fun MoreItem(label: String, tag: String, action: (() -> Unit)?, closeMenu: () -> Unit) {
    if (action == null) return
    DropdownMenuItem(
        text = { Text(label) },
        modifier = Modifier.testTag(tag),
        onClick = {
            closeMenu()
            action()
        },
    )
}

@Composable
private fun ActionRow(title: String, buttons: @Composable RowScope.() -> Unit) {
    Column(verticalArrangement = Arrangement.spacedBy(4.dp)) {
        SectionHeading(title)
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp), content = buttons)
    }
}

/** One button style for the Voice/Photo/Note and Edit/Move/More rows. */
@Composable
private fun ActionButton(
    label: String,
    icon: ImageVector,
    tag: String,
    modifier: Modifier = Modifier,
    onClick: () -> Unit,
) {
    OutlinedButton(
        onClick = onClick,
        modifier = modifier.testTag(tag),
        contentPadding = PaddingValues(horizontal = 8.dp, vertical = 10.dp),
    ) {
        Icon(icon, contentDescription = null, modifier = Modifier.size(18.dp))
        Text(label, modifier = Modifier.padding(start = 6.dp), maxLines = 1)
    }
}
