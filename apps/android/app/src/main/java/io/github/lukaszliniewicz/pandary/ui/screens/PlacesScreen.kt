@file:Suppress("MatchingDeclarationName")

package io.github.lukaszliniewicz.pandary.ui.screens

import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.LazyListState
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Add
import androidx.compose.material.icons.rounded.ArrowDropDown
import androidx.compose.material.icons.rounded.ExpandLess
import androidx.compose.material.icons.rounded.ExpandMore
import androidx.compose.material.icons.rounded.PushPin
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableLongStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.selected
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import io.github.lukaszliniewicz.pandary.domain.CatalogueEntry
import io.github.lukaszliniewicz.pandary.domain.LocationKind
import io.github.lukaszliniewicz.pandary.domain.LocationNode
import io.github.lukaszliniewicz.pandary.domain.MarkerStrategy
import io.github.lukaszliniewicz.pandary.domain.NewLocationRequest
import io.github.lukaszliniewicz.pandary.domain.NodeKindDefinition
import io.github.lukaszliniewicz.pandary.text.kindName
import io.github.lukaszliniewicz.pandary.text.t
import io.github.lukaszliniewicz.pandary.ui.components.LocalOpenBeside
import io.github.lukaszliniewicz.pandary.ui.theme.PandaryDesign

/** One visible line of the Places list. */
internal data class PlaceListRow(
    val location: LocationNode,
    val hasChildren: Boolean,
    val expanded: Boolean,
)

private const val MAX_PLACE_DEPTH = 64

/**
 * The rows to show given which places are expanded. A place is visible when every ancestor
 * that is present in [locations] is expanded; a place whose parent is unknown shows at the top.
 */
internal fun visiblePlaceRows(
    locations: List<LocationNode>,
    expandedIds: Set<String>,
): List<PlaceListRow> {
    val byId = locations.associateBy(LocationNode::id)
    val parentsWithChildren = locations.mapNotNullTo(HashSet()) {
        it.parentId?.takeIf(byId::containsKey)
    }
    fun visible(location: LocationNode): Boolean {
        var parent = location.parentId?.let(byId::get)
        var steps = 0
        while (parent != null && steps++ < MAX_PLACE_DEPTH) {
            if (parent.id !in expandedIds) return false
            parent = parent.parentId?.let(byId::get)
        }
        return true
    }
    return locations.filter(::visible).map {
        PlaceListRow(it, it.id in parentsWithChildren, it.id in expandedIds)
    }
}

/** The place and every place above it: opening these reveals [locationId] in the list. */
internal fun placeAncestorIds(locationId: String?, locations: List<LocationNode>): Set<String> {
    val byId = locations.associateBy(LocationNode::id)
    val result = LinkedHashSet<String>()
    var parent = locationId?.let(byId::get)?.parentId?.let(byId::get)
    while (parent != null && result.add(parent.id) && result.size < MAX_PLACE_DEPTH) {
        parent = parent.parentId?.let(byId::get)
    }
    return result
}

/** "Box · 26 items" */
internal fun placeRowDetail(
    location: LocationNode,
    count: Int = location.directCaptureCount,
): String {
    val items = when (count) {
        0 -> t("No items")

        else -> t(
            "{count, plural, one {# item} other {# items}}",
            "count" to count,
        )
    }
    return "${kindName(location.kindLabel)} · $items"
}

private fun markerChoiceLabel(strategy: MarkerStrategy): String = when (strategy) {
    MarkerStrategy.PrintLabel -> t("Marker: Print a label")
    MarkerStrategy.WriteCode -> t("Marker: Write the short code")
    MarkerStrategy.PhotoAndDescription -> t("Marker: Use a reference photo")
    MarkerStrategy.MarkLater -> t("Marker: Mark it later")
}

@Composable
fun PlacesScreen(
    locations: List<LocationNode>,
    currentLocation: LocationNode?,
    onOpenPlace: (String) -> Unit,
    onCreateLocation: (NewLocationRequest, (LocationNode) -> Unit, (String) -> Unit) -> Unit,
    modifier: Modifier = Modifier,
    creatingLocation: Boolean = false,
    nodeKinds: List<NodeKindDefinition> = emptyList(),
    placeEntries: Map<String, CatalogueEntry> = emptyMap(),
    /** Items per place from [placeItemCounts]; null falls back to this phone's captures. */
    itemCounts: Map<String, Int>? = null,
    listState: LazyListState = rememberLazyListState(),
) {
    var showCreateDialog by rememberSaveable { mutableStateOf(false) }
    var createAtTopLevel by rememberSaveable { mutableStateOf(false) }
    var createDialogGeneration by rememberSaveable { mutableLongStateOf(0L) }
    // A list rather than a set so the state survives process death in a Bundle.
    var expandedList by rememberSaveable {
        mutableStateOf(placeAncestorIds(currentLocation?.id, locations).toList())
    }
    val expandedIds = remember(expandedList) { expandedList.toSet() }
    val rows = remember(locations, expandedIds) { visiblePlaceRows(locations, expandedIds) }

    LazyColumn(
        state = listState,
        modifier = modifier.fillMaxSize(),
        contentPadding = PaddingValues(start = 16.dp, top = 12.dp, end = 16.dp, bottom = 30.dp),
    ) {
        item {
            Row(
                modifier = Modifier.fillMaxWidth().padding(bottom = 8.dp),
                horizontalArrangement = Arrangement.End,
            ) {
                Button(
                    onClick = {
                        createAtTopLevel = false
                        createDialogGeneration += 1
                        showCreateDialog = true
                    },
                    modifier = Modifier.testTag("add-place"),
                ) {
                    Icon(Icons.Rounded.Add, contentDescription = null)
                    Text(
                        t("Add place"),
                        modifier = Modifier.padding(start = 8.dp),
                    )
                }
            }
        }
        items(rows, key = { it.location.id }) { row ->
            val location = row.location
            LocationTreeRow(
                row = row,
                selected = currentLocation?.id == location.id,
                onOpen = { onOpenPlace(location.id) },
                onToggle = {
                    expandedList = if (row.expanded) {
                        expandedList - location.id
                    } else {
                        expandedList + location.id
                    }
                },
                entry = placeEntries[location.id],
                itemCount = itemCounts?.let { it[location.id] ?: 0 } ?: location.directCaptureCount,
            )
            HorizontalDivider(color = PandaryDesign.colors.line)
        }
    }

    if (showCreateDialog) {
        QuickLocationDialog(
            parent = if (createAtTopLevel) null else currentLocation,
            canUseCurrentLocation = currentLocation != null,
            atTopLevel = createAtTopLevel,
            onSetTopLevel = { createAtTopLevel = it },
            creatingLocation = creatingLocation,
            nodeKinds = nodeKinds,
            onDismiss = { showCreateDialog = false },
            onCreate = { request, onError ->
                val submittedGeneration = createDialogGeneration
                onCreateLocation(
                    request,
                    {
                        if (showCreateDialog &&
                            createDialogGeneration == submittedGeneration
                        ) {
                            showCreateDialog = false
                        }
                    },
                    { error ->
                        if (showCreateDialog &&
                            createDialogGeneration == submittedGeneration
                        ) {
                            onError(error)
                        }
                    },
                )
            },
        )
    }
}

@Composable
private fun LocationTreeRow(
    row: PlaceListRow,
    selected: Boolean,
    onOpen: () -> Unit,
    onToggle: () -> Unit,
    entry: CatalogueEntry? = null,
    itemCount: Int = row.location.directCaptureCount,
) {
    val location = row.location
    Row(
        modifier = Modifier
            .fillMaxWidth()
            .clickable(onClick = onOpen)
            .testTag("place-row-${location.id}")
            .then(
                if (location.id == LocalOpenBeside.current) {
                    Modifier
                        .background(
                            MaterialTheme.colorScheme.primaryContainer,
                            MaterialTheme.shapes.medium,
                        )
                        .semantics { this.selected = true }
                } else {
                    Modifier
                },
            )
            .padding(start = (location.depth.coerceIn(0, 6) * 20).dp, top = 8.dp, bottom = 8.dp),
        horizontalArrangement = Arrangement.spacedBy(11.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        val cover = entry?.let { rememberEntryThumbnail(it, tileSize = 44.dp) }
        if (cover != null) {
            Image(
                bitmap = cover,
                contentDescription = t("Photo of {name}", "name" to location.name),
                modifier = Modifier
                    .size(44.dp)
                    .clip(MaterialTheme.shapes.medium)
                    .testTag("place-cover-${location.id}"),
                contentScale = ContentScale.Crop,
            )
        } else {
            Surface(
                shape = MaterialTheme.shapes.medium,
                color = PandaryDesign.colors.raised,
                contentColor = MaterialTheme.colorScheme.primary,
            ) {
                Icon(
                    location.placeIcon,
                    contentDescription = null,
                    modifier = Modifier.padding(10.dp).size(20.dp),
                )
            }
        }
        Column(Modifier.weight(1f)) {
            Row(
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(6.dp),
            ) {
                Text(
                    location.name,
                    modifier = Modifier.weight(1f, fill = false),
                    style = MaterialTheme.typography.titleMedium,
                    maxLines = 2,
                    overflow = TextOverflow.Ellipsis,
                )
                if (selected) {
                    Icon(
                        Icons.Rounded.PushPin,
                        contentDescription = t("Saving here"),
                        modifier = Modifier.size(16.dp),
                        tint = MaterialTheme.colorScheme.primary,
                    )
                }
            }
            Text(
                placeRowDetail(location, itemCount),
                style = MaterialTheme.typography.bodyMedium,
                color = PandaryDesign.colors.muted,
            )
        }
        if (row.hasChildren) {
            IconButton(
                onClick = onToggle,
                modifier = Modifier.testTag("place-expand-${location.id}"),
            ) {
                Icon(
                    if (row.expanded) Icons.Rounded.ExpandLess else Icons.Rounded.ExpandMore,
                    contentDescription = if (row.expanded) {
                        t("Collapse {name}", "name" to location.name)
                    } else {
                        t("Expand {name}", "name" to location.name)
                    },
                    tint = PandaryDesign.colors.muted,
                )
            }
        }
    }
}

@Composable
internal fun QuickLocationDialog(
    parent: LocationNode?,
    canUseCurrentLocation: Boolean,
    atTopLevel: Boolean,
    onSetTopLevel: (Boolean) -> Unit,
    onDismiss: () -> Unit,
    onCreate: (NewLocationRequest, (String) -> Unit) -> Unit,
    creatingLocation: Boolean,
    nodeKinds: List<NodeKindDefinition>,
) {
    var name by rememberSaveable { mutableStateOf("") }
    var kindName by rememberSaveable { mutableStateOf(LocationKind.Room.name) }
    var markerName by rememberSaveable { mutableStateOf(MarkerStrategy.MarkLater.name) }
    var canonicalKindKey by rememberSaveable { mutableStateOf<String?>(null) }
    var markerExpanded by remember { mutableStateOf(false) }
    var validationError by rememberSaveable { mutableStateOf<String?>(null) }
    val kind = LocationKind.valueOf(kindName)
    val marker = MarkerStrategy.valueOf(markerName)
    val supportsMarker = canonicalKindKey != null || kind.isStorage
    val typeReady = (nodeKinds.isEmpty() && canonicalKindKey == null) ||
        nodeKinds.any { it.key == canonicalKindKey && it.isContainer }
    var submitting by remember { mutableStateOf(false) }
    var callbackActive by remember { mutableStateOf(true) }
    DisposableEffect(Unit) {
        onDispose { callbackActive = false }
    }

    AlertDialog(
        onDismissRequest = onDismiss,
        modifier = Modifier.imePadding().testTag("create-place-dialog"),
        title = { Text(t("Add place")) },
        text = {
            Column(
                modifier = Modifier.verticalScroll(rememberScrollState()),
                verticalArrangement = Arrangement.spacedBy(12.dp),
            ) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Text(
                        parent?.breadcrumb?.let { t("Inside {place}", "place" to it) }
                            ?: t("Top level"),
                        modifier = Modifier.weight(1f),
                        style = MaterialTheme.typography.bodyMedium,
                    )
                    if (canUseCurrentLocation) {
                        TextButton(
                            onClick = { onSetTopLevel(!atTopLevel) },
                            enabled = !submitting && !creatingLocation,
                            modifier = Modifier.testTag("create-place-parent-toggle"),
                        ) {
                            Text(if (atTopLevel) t("Use selected place") else t("Top level"))
                        }
                    }
                }
                OutlinedTextField(
                    value = name,
                    onValueChange = {
                        name = it
                        validationError = null
                    },
                    modifier = Modifier.fillMaxWidth().testTag("create-place-name"),
                    enabled = !submitting && !creatingLocation,
                    singleLine = true,
                    label = { Text(t("Name")) },
                )
                PlaceTypePicker(
                    nodeKinds = nodeKinds,
                    canonicalKey = canonicalKindKey,
                    legacyKind = kind,
                    enabled = !submitting && !creatingLocation,
                    onChoose = { legacy, key, labelByDefault ->
                        kindName = legacy.name
                        canonicalKindKey = key
                        markerName = if (labelByDefault) {
                            MarkerStrategy.PrintLabel.name
                        } else {
                            MarkerStrategy.MarkLater.name
                        }
                        validationError = null
                    },
                )
                if (supportsMarker) {
                    androidx.compose.foundation.layout.Box(Modifier.fillMaxWidth()) {
                        OutlinedButton(
                            onClick = { markerExpanded = true },
                            enabled = !submitting && !creatingLocation,
                            modifier = Modifier.fillMaxWidth(),
                        ) {
                            Text(
                                markerChoiceLabel(marker),
                                modifier = Modifier.weight(1f),
                            )
                            Icon(Icons.Rounded.ArrowDropDown, contentDescription = null)
                        }
                        DropdownMenu(
                            expanded = markerExpanded,
                            onDismissRequest = { markerExpanded = false },
                        ) {
                            MarkerStrategy.entries.forEach { option ->
                                DropdownMenuItem(
                                    text = { Text(option.label) },
                                    onClick = {
                                        markerName = option.name
                                        validationError = null
                                        markerExpanded = false
                                    },
                                )
                            }
                        }
                    }
                    if (marker == MarkerStrategy.PrintLabel) {
                        Text(
                            t("The print job will wait safely until a printer is configured."),
                            style = MaterialTheme.typography.bodyMedium,
                            color = PandaryDesign.colors.muted,
                        )
                    }
                }
                validationError?.let { message ->
                    Text(
                        message,
                        color = MaterialTheme.colorScheme.error,
                        style = MaterialTheme.typography.bodyMedium,
                    )
                }
            }
        },
        confirmButton = {
            Button(
                modifier = Modifier.testTag("create-place-submit"),
                onClick = {
                    if (submitting || creatingLocation || !typeReady) return@Button
                    submitting = true
                    validationError = null
                    onCreate(
                        NewLocationRequest(
                            parentId = parent?.id,
                            name = name,
                            kind = kind,
                            markerStrategy =
                                if (supportsMarker) marker else MarkerStrategy.MarkLater,
                            canonicalKindKey = canonicalKindKey,
                        ),
                    ) { error ->
                        if (callbackActive) {
                            submitting = false
                            validationError = error
                        }
                    }
                },
                enabled = name.isNotBlank() && typeReady && !submitting && !creatingLocation,
            ) {
                Text(
                    if (submitting ||
                        creatingLocation
                    ) {
                        t("Creating…")
                    } else {
                        t("Create and enter")
                    },
                )
            }
        },
        dismissButton = { TextButton(onClick = onDismiss) { Text(t("Cancel")) } },
    )
}
