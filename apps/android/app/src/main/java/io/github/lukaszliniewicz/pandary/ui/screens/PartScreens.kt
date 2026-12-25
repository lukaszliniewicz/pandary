package io.github.lukaszliniewicz.pandary.ui.screens

import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.selection.selectable
import androidx.compose.foundation.selection.selectableGroup
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Build
import androidx.compose.material.icons.rounded.Check
import androidx.compose.material.icons.rounded.Search
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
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
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import io.github.lukaszliniewicz.pandary.domain.CatalogueEntry
import io.github.lukaszliniewicz.pandary.domain.CatalogueScope
import io.github.lukaszliniewicz.pandary.domain.LeftAs
import io.github.lukaszliniewicz.pandary.domain.isLot
import io.github.lukaszliniewicz.pandary.domain.searchCatalogueEntries
import io.github.lukaszliniewicz.pandary.domain.whereText
import io.github.lukaszliniewicz.pandary.text.t
import io.github.lukaszliniewicz.pandary.ui.components.PandaryCard
import io.github.lukaszliniewicz.pandary.ui.theme.PandaryDesign

/** What the record is fitted in, on its page, with the way out. */
@Composable
internal fun PartOfCard(
    wholeTitle: String,
    /** The place it goes back to; null when it never had one. */
    keptBefore: String?,
    canTakeOut: Boolean,
    onOpen: (() -> Unit)?,
    onTakeOut: (() -> Unit)?,
) {
    PandaryCard(modifier = Modifier.fillMaxWidth().testTag("catalogue-part-of")) {
        Column(Modifier.padding(start = 16.dp, top = 14.dp, end = 16.dp, bottom = 6.dp)) {
            Row(
                modifier = Modifier
                    .fillMaxWidth()
                    .clickable(enabled = onOpen != null) { onOpen?.invoke() },
                horizontalArrangement = Arrangement.spacedBy(12.dp),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Icon(Icons.Rounded.Build, contentDescription = null)
                Column {
                    Text(
                        detailPreviewText(
                            t("Part of {wholeTitle}", "wholeTitle" to wholeTitle),
                            DETAIL_ROW_LABEL_MAX_CHARS,
                        ),
                        style = MaterialTheme.typography.titleMedium,
                    )
                    keptBefore?.let {
                        Text(
                            t("Kept in {place} before", "place" to it),
                            style = MaterialTheme.typography.bodyMedium,
                            color = PandaryDesign.colors.muted,
                        )
                    }
                }
            }
            onTakeOut?.let {
                // In line with the text beside the icon.
                TextButton(
                    onClick = it,
                    enabled = canTakeOut,
                    contentPadding = PaddingValues(end = 12.dp),
                    modifier = Modifier.padding(start = 36.dp).testTag("catalogue-take-out"),
                ) { Text(if (keptBefore == null) t("Take out…") else t("Take out")) }
            }
        }
    }
}

/** What the record is made of. Each part opens its own record. */
@Composable
internal fun PartsCard(
    parts: List<CatalogueEntry>,
    onOpen: (CatalogueEntry) -> Unit,
    onAdd: (() -> Unit)?,
) {
    RecordSection(t("Parts"), modifier = Modifier.testTag("catalogue-parts")) {
        PandaryCard(modifier = Modifier.fillMaxWidth()) {
            Column(Modifier.padding(vertical = 6.dp)) {
                parts.forEach { part ->
                    Row(
                        modifier = Modifier
                            .fillMaxWidth()
                            .clickable { onOpen(part) }
                            .padding(horizontal = 16.dp, vertical = 8.dp)
                            .testTag("catalogue-part-${part.id}"),
                        horizontalArrangement = Arrangement.spacedBy(12.dp),
                        verticalAlignment = Alignment.CenterVertically,
                    ) {
                        CatalogueThumbnail(part, size = 44.dp)
                        Text(
                            part.cardTitle(),
                            style = MaterialTheme.typography.titleSmall,
                            maxLines = 2,
                            overflow = TextOverflow.Ellipsis,
                        )
                    }
                }
                onAdd?.let {
                    TextButton(
                        onClick = it,
                        modifier = Modifier.padding(start = 4.dp)
                            .testTag("catalogue-add-part"),
                    ) { Text(t("Add a part…")) }
                }
            }
        }
    }
}

/** Finds one record on this phone and chooses it. */
@Composable
internal fun PickRecordDialog(
    title: String,
    confirm: String,
    choices: List<CatalogueEntry>,
    onDismiss: () -> Unit,
    onPick: (CatalogueEntry) -> Unit,
    /** Whether the chosen one becomes a part, so that only one of a lot goes. */
    takesFromLots: Boolean = false,
) {
    var query by rememberSaveable { mutableStateOf("") }
    var chosenId by rememberSaveable { mutableStateOf<String?>(null) }
    val found = remember(choices, query) {
        searchCatalogueEntries(choices, query, CatalogueScope.Items)
    }
    val chosen = choices.firstOrNull { it.id == chosenId }
    AlertDialog(
        onDismissRequest = onDismiss,
        modifier = Modifier.imePadding().testTag("pick-record-dialog"),
        title = { Text(detailPreviewText(title, DETAIL_ROW_LABEL_MAX_CHARS)) },
        text = {
            Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                OutlinedTextField(
                    value = query,
                    onValueChange = { query = it },
                    modifier = Modifier.fillMaxWidth().testTag("pick-record-query"),
                    leadingIcon = { Icon(Icons.Rounded.Search, contentDescription = null) },
                    placeholder = { Text(t("Name or code")) },
                    singleLine = true,
                )
                if (found.isEmpty()) {
                    Text(
                        t("Nothing on this phone matches."),
                        color = PandaryDesign.colors.muted,
                    )
                }
                LazyColumn(Modifier.heightIn(max = 380.dp).selectableGroup()) {
                    items(found, key = CatalogueEntry::id) { entry ->
                        PickRow(entry, entry.id == chosenId, takesFromLots) { chosenId = entry.id }
                    }
                }
            }
        },
        confirmButton = {
            Button(
                onClick = { chosen?.let(onPick) },
                enabled = chosen != null,
                modifier = Modifier.testTag("pick-record-confirm"),
            ) { Text(confirm) }
        },
        dismissButton = { TextButton(onClick = onDismiss) { Text(t("Cancel")) } },
    )
}

@Composable
private fun PickRow(
    entry: CatalogueEntry,
    chosen: Boolean,
    takesFromLots: Boolean,
    onChoose: () -> Unit,
) {
    val muted = PandaryDesign.colors.muted
    Row(
        modifier = Modifier
            .fillMaxWidth()
            .clip(RoundedCornerShape(12.dp))
            .then(
                if (chosen) {
                    Modifier.background(MaterialTheme.colorScheme.secondaryContainer)
                } else {
                    Modifier
                },
            )
            .selectable(selected = chosen, role = Role.RadioButton, onClick = onChoose)
            .padding(8.dp)
            .testTag("pick-record-${entry.id}"),
        horizontalArrangement = Arrangement.spacedBy(12.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        CatalogueThumbnail(entry, size = 48.dp)
        Column(Modifier.weight(1f)) {
            Text(
                entry.cardTitle(),
                style = MaterialTheme.typography.titleSmall,
                maxLines = 2,
                overflow = TextOverflow.Ellipsis,
            )
            Text(
                entry.whereText().ifBlank { t("No place") },
                style = MaterialTheme.typography.bodySmall,
                color = muted,
                maxLines = 1,
                overflow = TextOverflow.Ellipsis,
            )
            if (takesFromLots && entry.isLot) {
                Text(
                    t(
                        "You have {quantity, number}. One is taken from them, which needs a connection.",
                        "quantity" to entry.quantity,
                    ),
                    style = MaterialTheme.typography.bodySmall,
                    color = muted,
                )
            }
        }
        if (chosen) Icon(Icons.Rounded.Check, contentDescription = null)
    }
}

/** Asks what became of a thing before it is archived. No answer is needed. */
@Composable
internal fun ArchiveDialog(
    /** Fitted parts leave with the thing they are in. */
    partCount: Int,
    onDismiss: () -> Unit,
    onArchive: (LeftAs?) -> Unit,
) {
    var reason by rememberSaveable { mutableStateOf<LeftAs?>(null) }
    AlertDialog(
        onDismissRequest = onDismiss,
        modifier = Modifier.testTag("catalogue-archive-confirmation"),
        title = { Text(t("Archive this item?")) },
        text = {
            Column(Modifier.verticalScroll(rememberScrollState())) {
                Text(t("What happened to it?"), style = MaterialTheme.typography.titleSmall)
                Column(Modifier.padding(vertical = 4.dp).selectableGroup()) {
                    (listOf<LeftAs?>(null) + LeftAs.choices).forEach { choice ->
                        Row(
                            modifier = Modifier
                                .fillMaxWidth()
                                .selectable(
                                    selected = reason == choice,
                                    role = Role.RadioButton,
                                    onClick = { reason = choice },
                                )
                                .padding(vertical = 8.dp)
                                .testTag("catalogue-archive-${choice?.wireValue ?: "no-reason"}"),
                            horizontalArrangement = Arrangement.spacedBy(12.dp),
                            verticalAlignment = Alignment.CenterVertically,
                        ) {
                            RadioButton(selected = reason == choice, onClick = null)
                            Text(choice?.label ?: t("Nothing in particular"))
                        }
                    }
                }
                Text(
                    listOfNotNull(
                        t(
                            "It leaves Find once Pandary confirms. You can restore it later from Archived.",
                        ),
                        when (partCount) {
                            0 -> null

                            else -> t(
                                "{partCount, plural, one {Its part goes with it.} other {Its # parts go with it.}}",
                                "partCount" to partCount,
                            )
                        },
                    ).joinToString(" "),
                    color = PandaryDesign.colors.muted,
                )
            }
        },
        confirmButton = {
            Button(
                onClick = { onArchive(reason) },
                modifier = Modifier.testTag("catalogue-archive-confirm"),
            ) { Text(t("Archive")) }
        },
        dismissButton = { TextButton(onClick = onDismiss) { Text(t("Cancel")) } },
    )
}
