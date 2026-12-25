package io.github.lukaszliniewicz.pandary.ui.screens

import androidx.activity.compose.BackHandler
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.ArrowBack
import androidx.compose.material.icons.rounded.Add
import androidx.compose.material.icons.rounded.Check
import androidx.compose.material.icons.rounded.Close
import androidx.compose.material.icons.rounded.Search
import androidx.compose.material3.Button
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.RadioButton
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import io.github.lukaszliniewicz.pandary.domain.LocationKind
import io.github.lukaszliniewicz.pandary.domain.LocationNode
import io.github.lukaszliniewicz.pandary.domain.MarkerStrategy
import io.github.lukaszliniewicz.pandary.domain.NewLocationRequest
import io.github.lukaszliniewicz.pandary.domain.NodeKindDefinition
import io.github.lukaszliniewicz.pandary.text.t
import io.github.lukaszliniewicz.pandary.ui.theme.PandaryDesign

/** The second line in the place picker: only server boxes carry one (code and parent path). */
internal fun pickerDisambiguation(location: LocationNode): String? {
    if (!location.isSyncedContainer) return null
    return buildList {
        location.shortCode.takeIf(String::isNotBlank)?.let { code -> add("#$code") }
        location.parentBreadcrumb?.takeIf(String::isNotBlank)?.let(::add)
    }.joinToString(" · ").takeIf(String::isNotEmpty)
}

/** Below this many places the whole list is quicker to read than a search. */
private const val PLACE_SEARCH_THRESHOLD = 8

/** Every typed word must appear in the place's name, code or path; order does not matter. */
internal fun matchingPlaces(locations: List<LocationNode>, query: String): List<LocationNode> {
    val words = query.trim().split(Regex("\\s+")).filter(String::isNotEmpty)
    if (words.isEmpty()) return locations
    return locations.filter { location ->
        val text = listOfNotNull(
            location.name,
            location.shortCode,
            location.breadcrumb,
            location.parentBreadcrumb,
        ).joinToString(" ")
        words.all { text.contains(it, ignoreCase = true) }
    }
}

/** Inside the camera the picker stays a sheet, so the live view is one swipe away. */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
internal fun LocationPickerSheet(
    locations: List<LocationNode>,
    currentLocation: LocationNode?,
    onDismiss: () -> Unit,
    onSelect: (LocationNode) -> Unit,
    onNewLocation: () -> Unit,
) {
    ModalBottomSheet(onDismissRequest = onDismiss) {
        LocationPickerList(
            locations = locations,
            currentLocation = currentLocation,
            onSelect = onSelect,
            onNewLocation = onNewLocation,
            listModifier = Modifier.heightIn(max = 470.dp),
        )
    }
}

/** From the capture home the picker has the whole screen: long trees need the room. */
@Composable
internal fun LocationPickerPage(
    locations: List<LocationNode>,
    currentLocation: LocationNode?,
    onBack: () -> Unit,
    onSelect: (LocationNode) -> Unit,
    onNewLocation: () -> Unit,
    modifier: Modifier = Modifier,
) {
    BackHandler(onBack = onBack)
    Column(modifier.fillMaxSize().testTag("location-picker-page")) {
        Row(
            modifier = Modifier.fillMaxWidth().padding(start = 4.dp, end = 16.dp, top = 8.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            IconButton(onClick = onBack) {
                Icon(Icons.AutoMirrored.Rounded.ArrowBack, contentDescription = t("Back"))
            }
            Text(t("Choose a place"), style = MaterialTheme.typography.titleLarge)
        }
        LocationPickerList(
            locations = locations,
            currentLocation = currentLocation,
            onSelect = onSelect,
            onNewLocation = onNewLocation,
            modifier = Modifier.weight(1f),
            listModifier = Modifier.weight(1f),
        )
    }
}

@Composable
private fun LocationPickerList(
    locations: List<LocationNode>,
    currentLocation: LocationNode?,
    onSelect: (LocationNode) -> Unit,
    onNewLocation: () -> Unit,
    modifier: Modifier = Modifier,
    listModifier: Modifier = Modifier,
) {
    var query by rememberSaveable { mutableStateOf("") }
    val searching = query.isNotBlank()
    val visible = remember(locations, query) { matchingPlaces(locations, query) }
    Column(modifier.fillMaxWidth().padding(horizontal = 18.dp)) {
        if (locations.size > PLACE_SEARCH_THRESHOLD) {
            OutlinedTextField(
                value = query,
                onValueChange = { query = it },
                modifier = Modifier
                    .fillMaxWidth()
                    .padding(bottom = 8.dp)
                    .testTag("location-picker-search"),
                label = { Text(t("Search places")) },
                leadingIcon = { Icon(Icons.Rounded.Search, contentDescription = null) },
                trailingIcon = if (query.isEmpty()) {
                    null
                } else {
                    {
                        IconButton(onClick = { query = "" }) {
                            Icon(Icons.Rounded.Close, contentDescription = t("Clear search"))
                        }
                    }
                },
                singleLine = true,
            )
        }
        LazyColumn(
            modifier = Modifier.fillMaxWidth().then(listModifier),
            verticalArrangement = Arrangement.spacedBy(6.dp),
        ) {
            if (visible.isEmpty() && searching) {
                item {
                    Text(
                        t("No place matches “{query}”.", "query" to query.trim()),
                        modifier = Modifier.padding(vertical = 12.dp),
                        color = PandaryDesign.colors.muted,
                    )
                }
            }
            items(visible, key = LocationNode::id) { location ->
                Row(
                    modifier = Modifier
                        .fillMaxWidth()
                        .clickable { onSelect(location) }
                        .padding(
                            // Results are out of their tree, so an indent would mean nothing.
                            start = if (searching) 0.dp else (location.depth * 15).dp,
                            top = 9.dp,
                            bottom = 9.dp,
                        ),
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    Icon(
                        location.placeIcon,
                        contentDescription = null,
                        tint = MaterialTheme.colorScheme.primary,
                    )
                    Column(Modifier.weight(1f).padding(start = 10.dp)) {
                        Text(location.name, style = MaterialTheme.typography.titleMedium)
                        // The icon already says room or box; only a server box needs more,
                        // so two boxes with the same name can be told apart.
                        val detail = pickerDisambiguation(location)
                            ?: location.breadcrumb.takeIf { searching && it != location.name }
                        detail?.let {
                            Text(
                                it,
                                style = MaterialTheme.typography.bodyMedium,
                                color = PandaryDesign.colors.muted,
                            )
                        }
                    }
                    if (currentLocation?.id == location.id) {
                        Icon(
                            Icons.Rounded.Check,
                            contentDescription = t("Saving here"),
                            tint = MaterialTheme.colorScheme.primary,
                        )
                    }
                }
            }
        }
        OutlinedButton(
            onClick = onNewLocation,
            modifier = Modifier.fillMaxWidth().padding(top = 12.dp, bottom = 24.dp),
        ) {
            Icon(Icons.Rounded.Add, contentDescription = null)
            Text(
                currentLocation?.takeUnless(LocationNode::isSyncedContainer)
                    ?.let { t("Add place inside {name}", "name" to it.name) } ?: t("Add place"),
                modifier = Modifier.padding(start = 8.dp),
                maxLines = 1,
                overflow = TextOverflow.Ellipsis,
            )
        }
    }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
internal fun NewLocationSheet(
    parent: LocationNode?,
    onDismiss: () -> Unit,
    onCreate: (NewLocationRequest, () -> Unit, (String) -> Unit) -> Unit,
    creatingLocation: Boolean = false,
    nodeKinds: List<NodeKindDefinition> = emptyList(),
) {
    var name by rememberSaveable { mutableStateOf("") }
    var kindName by rememberSaveable { mutableStateOf(LocationKind.Box.name) }
    var markerName by rememberSaveable { mutableStateOf(MarkerStrategy.PrintLabel.name) }
    var canonicalKindKey by rememberSaveable { mutableStateOf<String?>(null) }
    var validationError by rememberSaveable { mutableStateOf<String?>(null) }
    var submitted by remember { mutableStateOf(false) }
    var callbackActive by remember { mutableStateOf(true) }
    DisposableEffect(Unit) { onDispose { callbackActive = false } }
    val pending = submitted || creatingLocation
    val kind = LocationKind.valueOf(kindName)
    val marker = MarkerStrategy.valueOf(markerName)
    val supportsMarker = canonicalKindKey != null || kind.isStorage
    val typeReady = (nodeKinds.isEmpty() && canonicalKindKey == null) ||
        nodeKinds.any { it.key == canonicalKindKey && it.isContainer }

    ModalBottomSheet(onDismissRequest = onDismiss) {
        Column(
            modifier = Modifier
                .fillMaxWidth()
                .imePadding()
                .verticalScroll(rememberScrollState())
                .padding(start = 18.dp, end = 18.dp, bottom = 26.dp),
            verticalArrangement = Arrangement.spacedBy(13.dp),
        ) {
            Text(t("New place"), style = MaterialTheme.typography.titleLarge)
            Text(
                if (parent ==
                    null
                ) {
                    t("At the top level")
                } else {
                    t(
                        "Inside {breadcrumb}",
                        "breadcrumb" to parent.breadcrumb,
                    )
                },
                style = MaterialTheme.typography.bodyMedium,
                color = PandaryDesign.colors.muted,
            )
            OutlinedTextField(
                value = name,
                onValueChange = {
                    name = it
                    validationError = null
                },
                modifier = Modifier.fillMaxWidth(),
                enabled = !pending,
                singleLine = true,
                label = { Text(t("Unique name here")) },
                placeholder = { Text(t("Blue box, Shelf 4, Drawer 2…")) },
            )
            PlaceTypePicker(
                nodeKinds = nodeKinds,
                canonicalKey = canonicalKindKey,
                legacyKind = kind,
                enabled = !pending,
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
                HorizontalDivider(color = PandaryDesign.colors.line)
                Text(t("How will you recognise it?"), style = MaterialTheme.typography.titleMedium)
                MarkerStrategy.entries.forEach { option ->
                    Row(
                        modifier = Modifier.fillMaxWidth().clickable(enabled = !pending) {
                            markerName =
                                option.name
                        },
                        verticalAlignment = Alignment.CenterVertically,
                    ) {
                        RadioButton(selected = marker == option, enabled = !pending, onClick = {
                            markerName =
                                option.name
                        })
                        Column(Modifier.padding(start = 4.dp)) {
                            Text(option.label, style = MaterialTheme.typography.bodyLarge)
                            if (option == MarkerStrategy.PrintLabel) {
                                Text(
                                    t("It prints on your label printer once one is set up."),
                                    style = MaterialTheme.typography.bodyMedium,
                                    color = PandaryDesign.colors.muted,
                                )
                            }
                        }
                    }
                }
            } else {
                Text(
                    t("Rooms and areas need no label. Their name only has to be unique here."),
                    style = MaterialTheme.typography.bodyMedium,
                    color = PandaryDesign.colors.muted,
                )
            }
            validationError?.let { message ->
                Text(
                    text = message,
                    color = MaterialTheme.colorScheme.error,
                    style = MaterialTheme.typography.bodyMedium,
                )
            }
            Button(
                onClick = {
                    if (pending || !typeReady) return@Button
                    submitted = true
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
                        {
                            if (callbackActive) {
                                submitted = false
                                onDismiss()
                            }
                        },
                        { error ->
                            if (callbackActive) {
                                submitted = false
                                validationError = error
                            }
                        },
                    )
                },
                enabled = name.isNotBlank() && typeReady && !pending,
                modifier = Modifier.fillMaxWidth().height(54.dp),
            ) {
                Text(if (pending) t("Creating…") else t("Create and enter"))
            }
        }
    }
}
