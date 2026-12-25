package io.github.lukaszliniewicz.pandary.ui.screens

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.rounded.Edit
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.unit.dp
import io.github.lukaszliniewicz.pandary.domain.CatalogueCollection
import io.github.lukaszliniewicz.pandary.domain.CatalogueEntry
import io.github.lukaszliniewicz.pandary.domain.SyncState
import io.github.lukaszliniewicz.pandary.text.t
import io.github.lukaszliniewicz.pandary.ui.components.CheckboxRow
import io.github.lukaszliniewicz.pandary.ui.components.PandaryCard
import io.github.lukaszliniewicz.pandary.ui.components.StatusPill
import io.github.lukaszliniewicz.pandary.ui.components.StatusTone
import io.github.lukaszliniewicz.pandary.ui.theme.PandaryDesign

@Composable
internal fun CollectionMembershipCard(
    entry: CatalogueEntry,
    availableCollections: List<CatalogueCollection>,
    onReplace: (Set<String>) -> Unit,
    onUseServer: (() -> Unit)?,
    onKeepMine: (() -> Unit)?,
) {
    var editing by rememberSaveable(entry.id) { mutableStateOf(false) }
    val hasPendingCollectionChange = hasPendingCollectionChange(entry.pendingCollectionState)
    var selectedIds by rememberSaveable(entry.id, entry.collectionMembershipVersion) {
        mutableStateOf<Set<String>>(
            entry.collections.filter {
                it.archivedAt == null
            }.map { it.id }.toSet(),
        )
    }
    Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
        Text(t("Collections"), style = MaterialTheme.typography.titleMedium)
        if (hasPendingCollectionChange) {
            Text(
                if (entry.pendingCollectionState == SyncState.Conflict.name) {
                    t("Pandary changed this item first. Keep its collections or use yours.")
                } else {
                    t("Your change is waiting to be sent. The saved collections stay shown.")
                },
                style = MaterialTheme.typography.bodySmall,
                color = PandaryDesign.colors.muted,
            )
        }
        PandaryCard(modifier = Modifier.fillMaxWidth()) {
            Column(
                modifier = Modifier.padding(16.dp),
                verticalArrangement = Arrangement.spacedBy(8.dp),
            ) {
                entry.collections.forEach { collection ->
                    Text(
                        collectionMembershipLabel(collection),
                        style = MaterialTheme.typography.bodyMedium,
                    )
                }
                if (hasPendingCollectionChange) {
                    StatusPill(
                        collectionPendingStatusLabel(
                            entry.pendingCollectionIds,
                            entry.pendingCollectionState,
                        ),
                        StatusTone.Warning,
                    )
                    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        onUseServer?.let { useServer ->
                            TextButton(
                                onClick = useServer,
                                modifier = Modifier.heightIn(min = 48.dp),
                            ) {
                                Text(t("Use server"))
                            }
                        }
                        onKeepMine?.let { keepMine ->
                            TextButton(
                                onClick = keepMine,
                                modifier = Modifier.heightIn(min = 48.dp),
                            ) {
                                Text(t("Keep mine"))
                            }
                        }
                    }
                }
                TextButton(
                    onClick = { editing = true },
                    modifier = Modifier
                        .heightIn(min = 48.dp)
                        .testTag("catalogue-collections-edit"),
                ) {
                    val label = if (entry.collections.isEmpty()) {
                        t("Add to collections")
                    } else {
                        t("Edit")
                    }
                    Text(label)
                }
            }
        }
    }
    if (editing) {
        AlertDialog(
            onDismissRequest = { editing = false },
            title = { Text(t("Collections")) },
            text = {
                Column(
                    modifier = Modifier
                        .heightIn(max = 440.dp)
                        .verticalScroll(rememberScrollState())
                        .testTag("record-collections-list"),
                ) {
                    if (availableCollections.isEmpty()) {
                        Text(t("No active collections are available from Pandary yet."))
                    }
                    availableCollections.forEach { collection ->
                        CheckboxRow(
                            label = collection.displayName,
                            checked = collection.id in selectedIds,
                            onCheckedChange = { checked ->
                                selectedIds = if (checked) {
                                    selectedIds + collection.id
                                } else {
                                    selectedIds - collection.id
                                }
                            },
                        )
                    }
                }
            },
            confirmButton = {
                Button(onClick = {
                    onReplace(selectedIds)
                    editing = false
                }) { Text(t("Save")) }
            },
            dismissButton = { TextButton(onClick = { editing = false }) { Text(t("Cancel")) } },
        )
    }
}

internal fun collectionMembershipLabel(collection: CatalogueCollection): String =
    if (collection.archivedAt ==
        null
    ) {
        collection.displayName
    } else {
        "${collection.displayName} · ${t("Archived")}"
    }

internal fun hasPendingCollectionChange(state: String?): Boolean = state != null

internal fun collectionPendingStatusLabel(pendingIds: Set<String>, state: String?): String = when {
    state == SyncState.Conflict.name -> t("Collection conflict needs your decision")

    pendingIds.isEmpty() -> t("Waiting to remove from all collections")

    else ->
        t(
            "Waiting to save {count, plural, one {# collection selection} other {# collection selections}}",
            "count" to pendingIds.size,
        )
}
