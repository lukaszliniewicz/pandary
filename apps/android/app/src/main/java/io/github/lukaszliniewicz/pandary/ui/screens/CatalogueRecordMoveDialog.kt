package io.github.lukaszliniewicz.pandary.ui.screens

import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.QrCodeScanner
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.RadioButton
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.unit.dp
import io.github.lukaszliniewicz.pandary.domain.CatalogueEntry
import io.github.lukaszliniewicz.pandary.domain.CatalogueEntrySource
import io.github.lukaszliniewicz.pandary.domain.LabelScanResult
import io.github.lukaszliniewicz.pandary.domain.isDescendantIn
import io.github.lukaszliniewicz.pandary.text.kindName
import io.github.lukaszliniewicz.pandary.text.t
import io.github.lukaszliniewicz.pandary.ui.theme.PandaryDesign

@Composable
internal fun MoveCanonicalItemDialog(
    entry: CatalogueEntry,
    cachedEntries: List<CatalogueEntry>,
    onDismiss: () -> Unit,
    onMove: (String?) -> Unit,
    onResolveLabel: ResolveLabel? = null,
) {
    var scanning by rememberSaveable(entry.id) { mutableStateOf(false) }
    var scannedParentId by rememberSaveable(entry.id) { mutableStateOf<String?>(null) }
    var selectedParentId by rememberSaveable(entry.id, entry.parentId) {
        mutableStateOf(entry.parentId)
    }
    val sortedDestinations = remember(entry.id, entry.parentId, cachedEntries) {
        catalogueMoveDestinations(entry, cachedEntries)
    }
    if (scanning && onResolveLabel != null) {
        CodeScannerDialog(
            title = t("Scan where it goes"),
            hint = t("Point the camera at the label on the box or shelf."),
            onDismiss = { scanning = false },
            onCode = { code, answer ->
                onResolveLabel(code) { result ->
                    val problem = moveScanProblem(result, entry, sortedDestinations)
                    answer(
                        if (problem != null) {
                            ScanAnswer.Refused(problem)
                        } else {
                            ScanAnswer.Use {
                                scannedParentId = result.nodeId
                                selectedParentId = result.nodeId
                                scanning = false
                            }
                        },
                    )
                }
            },
        )
    }
    AlertDialog(
        onDismissRequest = onDismiss,
        modifier = Modifier.testTag("catalogue-move-dialog"),
        title = { Text(t("Move this item")) },
        text = {
            Column(
                modifier = Modifier
                    .fillMaxWidth()
                    .heightIn(max = 420.dp)
                    .verticalScroll(rememberScrollState()),
                verticalArrangement = Arrangement.spacedBy(6.dp),
            ) {
                Text(
                    t(
                        "Choose an active place or container stored on this phone. The move is saved locally first and Queue handles conflicts.",
                    ),
                    style = MaterialTheme.typography.bodyMedium,
                    color = PandaryDesign.colors.muted,
                )
                if (onResolveLabel != null) {
                    OutlinedButton(
                        onClick = { scanning = true },
                        modifier = Modifier.fillMaxWidth().testTag("catalogue-move-scan"),
                    ) {
                        Icon(Icons.Rounded.QrCodeScanner, contentDescription = null)
                        Text(" ${t("Scan where it goes")}")
                    }
                }
                // A scanned place can be far down the list, so it is also shown here.
                sortedDestinations.firstOrNull { it.id == scannedParentId }?.let { scanned ->
                    MoveDestinationRow(
                        id = scanned.id,
                        title = detailPreviewText(scanned.title, DETAIL_ROW_LABEL_MAX_CHARS),
                        detail = t("Scanned just now"),
                        selected = selectedParentId == scanned.id,
                        onSelect = { selectedParentId = scanned.id },
                    )
                }
                MoveDestinationRow(
                    id = null,
                    title = t("Loose / unassigned"),
                    detail = t("No containing place"),
                    selected = selectedParentId == null,
                    onSelect = { selectedParentId = null },
                )
                sortedDestinations.filter { it.id != scannedParentId }.forEach { destination ->
                    MoveDestinationRow(
                        id = destination.id,
                        title = detailPreviewText(destination.title, DETAIL_ROW_LABEL_MAX_CHARS),
                        detail = destination.locationBreadcrumb.ifBlank {
                            kindName(destination.kindLabel)
                        },
                        selected = selectedParentId == destination.id,
                        onSelect = { selectedParentId = destination.id },
                    )
                }
            }
        },
        confirmButton = {
            Button(
                onClick = { onMove(selectedParentId) },
                enabled = selectedParentId != entry.parentId,
                modifier = Modifier.testTag("catalogue-move-confirm"),
            ) { Text(t("Save move")) }
        },
        dismissButton = { TextButton(onClick = onDismiss) { Text(t("Cancel")) } },
    )
}

/** What is wrong with a scanned destination, or null when the record can go there. */
internal fun moveScanProblem(
    result: LabelScanResult,
    entry: CatalogueEntry,
    destinations: List<CatalogueEntry>,
): String? {
    val nodeId = result.nodeId
    return when {
        nodeId == null -> result.problem

        nodeId == entry.id -> t("That label is on what you are moving.")

        nodeId == entry.parentId -> t("It is already there.")

        destinations.any { it.id == nodeId } -> null

        result is LabelScanResult.Record ->
            t("That label is on {title}, which cannot hold other things.", "title" to result.title)

        else -> t("It cannot go there: that place is inside it, or has not reached this phone yet.")
    }
}

/**
 * The one move-destination rule shared by the dialog and its JVM test. ADR 0020 makes
 * containment a per-record capability, so a photographed Box or a promoted Item can
 * receive records even though it is not a structural place. A record's own descendants
 * are excluded whenever the cached parent links can prove the relationship; the parent
 * map is built from every cached entry, not only the ones offered, so an archived or
 * uncached container in the chain cannot hide a deeper descendant.
 */
internal fun catalogueMoveDestinations(
    entry: CatalogueEntry,
    entries: List<CatalogueEntry>,
): List<CatalogueEntry> {
    val candidates = entries
        .asSequence()
        .filter { destination ->
            destination.id != entry.id && destination.isContainer &&
                !destination.isArchived && !destination.isDeleted &&
                destination.source == CatalogueEntrySource.Canonical &&
                destination.isCachedCanonical
        }
        .distinctBy(CatalogueEntry::id)
        .toList()
    val parentById = entries.associate { cached -> cached.id to cached.parentId } +
        (entry.id to entry.parentId)
    return candidates
        .filterNot { destination ->
            isDescendantIn(destination.id, entry.id) { id -> parentById[id] }
        }
        .sortedWith(
            compareBy<CatalogueEntry> { it.locationBreadcrumb.lowercase() }
                .thenBy { it.title.lowercase() }
                .thenBy(CatalogueEntry::id),
        )
}

@Composable
private fun MoveDestinationRow(
    id: String?,
    title: String,
    detail: String,
    selected: Boolean,
    onSelect: () -> Unit,
) {
    Row(
        modifier = Modifier
            .fillMaxWidth()
            .clip(RoundedCornerShape(12.dp))
            .clickable(onClick = onSelect)
            .padding(horizontal = 8.dp, vertical = 10.dp)
            .testTag("catalogue-move-destination-${id ?: "root"}"),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(8.dp),
    ) {
        RadioButton(selected = selected, onClick = onSelect)
        Column(modifier = Modifier.weight(1f)) {
            Text(title, style = MaterialTheme.typography.titleSmall)
            Text(
                detailPreviewText(detail, DETAIL_ROW_VALUE_MAX_CHARS),
                style = MaterialTheme.typography.bodySmall,
                color = PandaryDesign.colors.muted,
            )
        }
    }
}
