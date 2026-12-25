@file:Suppress("MatchingDeclarationName")

package io.github.lukaszliniewicz.pandary.ui.screens

import androidx.compose.foundation.Image
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.LazyRow
import androidx.compose.foundation.lazy.items
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.AddAPhoto
import androidx.compose.material.icons.rounded.Print
import androidx.compose.material.icons.rounded.PushPin
import androidx.compose.material3.Button
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Surface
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
import androidx.compose.ui.graphics.ImageBitmap
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import io.github.lukaszliniewicz.pandary.domain.CapturePhotoPreviewSource
import io.github.lukaszliniewicz.pandary.domain.CatalogueEntry
import io.github.lukaszliniewicz.pandary.domain.CatalogueTitleSource
import io.github.lukaszliniewicz.pandary.domain.LocationNode
import io.github.lukaszliniewicz.pandary.domain.NewLocationRequest
import io.github.lukaszliniewicz.pandary.domain.NodeKindDefinition
import io.github.lukaszliniewicz.pandary.media.ServerPhotoSize
import io.github.lukaszliniewicz.pandary.media.ThumbnailDecodeRequest
import io.github.lukaszliniewicz.pandary.media.rememberServerPhoto
import io.github.lukaszliniewicz.pandary.text.kindName
import io.github.lukaszliniewicz.pandary.text.t
import io.github.lukaszliniewicz.pandary.ui.components.HelpButton
import io.github.lukaszliniewicz.pandary.ui.components.LocalOpenBeside
import io.github.lukaszliniewicz.pandary.ui.components.PandaryCard
import io.github.lukaszliniewicz.pandary.ui.theme.PandaryDesign

/** What a place holds directly: the places nested in it and the records filed in it. */
internal data class PlaceContents(val places: List<LocationNode>, val items: List<CatalogueEntry>)

/**
 * A record filed directly in a place: synced records by their server parent, unsent
 * captures by the place they were taken in. Places, parts of other things, archived and
 * deleted records are not items. Home, Places and the place page all count with this one rule.
 */
internal fun CatalogueEntry.isFiledItem(placeIds: Set<String>): Boolean =
    parentId != null && !isPart && !isContainer && id !in placeIds && !isArchived && !isDeleted

internal fun placeContents(
    placeId: String,
    locations: List<LocationNode>,
    entries: List<CatalogueEntry>,
): PlaceContents {
    val placeIds = locations.mapTo(HashSet(), LocationNode::id)
    return PlaceContents(
        places = locations.filter { it.parentId == placeId },
        items = entries
            .filter { it.parentId == placeId && it.isFiledItem(placeIds) }
            .sortedByDescending(CatalogueEntry::sortTimestamp),
    )
}

/** Items filed directly in each place, by place id. */
internal fun placeItemCounts(
    locations: List<LocationNode>,
    entries: List<CatalogueEntry>,
): Map<String, Int> {
    val placeIds = locations.mapTo(HashSet(), LocationNode::id)
    return entries
        .filter { it.isFiledItem(placeIds) }
        .mapNotNull(CatalogueEntry::parentId)
        .groupingBy { it }
        .eachCount()
}

/** Photos to show as covers: the representative one first, the rest in stored order. */
internal fun CatalogueEntry.coverSources(): List<CapturePhotoPreviewSource> {
    val sources = photoPreviewSources()
    val first = sources.firstOrNull { it.path == localPhotoPath } ?: return sources
    return listOf(first) + sources.filterNot { it == first }
}

@Composable
@Suppress("LongParameterList", "LongMethod")
fun PlaceScreen(
    place: LocationNode,
    entry: CatalogueEntry?,
    locations: List<LocationNode>,
    entries: List<CatalogueEntry>,
    isCurrent: Boolean,
    onSaveHere: () -> Unit,
    onOpenPlace: (String) -> Unit,
    onOpenRecord: (String) -> Unit,
    onCreateLocation: (NewLocationRequest, (LocationNode) -> Unit, (String) -> Unit) -> Unit,
    modifier: Modifier = Modifier,
    creatingLocation: Boolean = false,
    nodeKinds: List<NodeKindDefinition> = emptyList(),
    /** Opens the camera on this place; true when its first photo should become the cover. */
    onPhotograph: ((replaceCover: Boolean) -> Unit)? = null,
    onPrintLabel: (() -> Unit)? = null,
    itemCounts: Map<String, Int>? = null,
) {
    val contents = remember(place.id, locations, entries) {
        placeContents(place.id, locations, entries)
    }
    val covers = remember(entry) { entry?.coverSources().orEmpty() }
    var showCreateDialog by rememberSaveable { mutableStateOf(false) }

    LazyColumn(
        modifier = modifier.fillMaxSize().testTag("place-page"),
        contentPadding = PaddingValues(start = 16.dp, top = 12.dp, end = 16.dp, bottom = 30.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        item {
            val chosen = entry?.representativeMediaId
            val fromServer = rememberServerPhoto(
                chosen.takeIf { covers.isEmpty() },
                ServerPhotoSize.Page,
            )
            when {
                covers.isNotEmpty() -> PlaceCovers(place, covers)

                fromServer != null -> PlaceCover(place, fromServer)

                // A place that has a cover, even one this phone can't show now, keeps it.
                onPhotograph != null -> PhotographCallToAction { onPhotograph(chosen == null) }
            }
        }
        item {
            Column(verticalArrangement = Arrangement.spacedBy(3.dp)) {
                Text(
                    place.name,
                    modifier = Modifier.semantics { heading() },
                    style = MaterialTheme.typography.headlineSmall,
                )
                val parentPath = place.breadcrumb
                    .substringBeforeLast(" › ", missingDelimiterValue = "")
                val kindAndPath = if (parentPath.isBlank()) {
                    kindName(place.kindLabel)
                } else {
                    t(
                        "{kind} · in {parentPath}",
                        "kind" to kindName(place.kindLabel),
                        "parentPath" to parentPath,
                    )
                }
                Text(
                    kindAndPath,
                    style = MaterialTheme.typography.bodyMedium,
                    color = PandaryDesign.colors.muted,
                )
                // The printed label's own code; a synced place without one shows nothing here.
                val code = entry?.labels?.firstOrNull()
                    ?: place.shortCode.takeIf { entry == null }.orEmpty()
                if (code.isNotBlank()) {
                    Text(
                        t("Label {code}", "code" to code),
                        modifier = Modifier.testTag("place-code"),
                        style = MaterialTheme.typography.bodyMedium,
                        color = PandaryDesign.colors.muted,
                    )
                }
            }
        }
        item {
            @Suppress("OPT_IN_USAGE")
            FlowRow(
                horizontalArrangement = Arrangement.spacedBy(8.dp),
                verticalArrangement = Arrangement.spacedBy(4.dp),
            ) {
                if (isCurrent) {
                    Row(
                        modifier = Modifier.height(40.dp).padding(horizontal = 4.dp)
                            .testTag("place-saving-here"),
                        verticalAlignment = Alignment.CenterVertically,
                        horizontalArrangement = Arrangement.spacedBy(6.dp),
                    ) {
                        Icon(
                            Icons.Rounded.PushPin,
                            contentDescription = null,
                            modifier = Modifier.size(18.dp),
                            tint = MaterialTheme.colorScheme.primary,
                        )
                        Text(
                            t("Saving here"),
                            style = MaterialTheme.typography.labelLarge,
                            color = MaterialTheme.colorScheme.primary,
                        )
                    }
                } else {
                    Button(onClick = onSaveHere, modifier = Modifier.testTag("place-save-here")) {
                        Text(t("Save new photos here"))
                    }
                }
                if (onPhotograph != null && covers.isNotEmpty()) {
                    // Extra views only; the cover the place already has stays.
                    OutlinedButton(
                        onClick = { onPhotograph(false) },
                        modifier = Modifier.testTag("place-photograph"),
                    ) {
                        Icon(
                            Icons.Rounded.AddAPhoto,
                            contentDescription = null,
                            modifier = Modifier.size(18.dp),
                        )
                        Text(t("Add photos"), modifier = Modifier.padding(start = 8.dp))
                    }
                }
                if (onPrintLabel != null) {
                    OutlinedButton(
                        onClick = onPrintLabel,
                        modifier = Modifier.testTag("place-print-label"),
                    ) {
                        Icon(
                            Icons.Rounded.Print,
                            contentDescription = null,
                            modifier = Modifier.size(18.dp),
                        )
                        Text(t("Print label"), modifier = Modifier.padding(start = 8.dp))
                    }
                }
                OutlinedButton(
                    onClick = { showCreateDialog = true },
                    enabled = !creatingLocation,
                    modifier = Modifier.testTag("place-add-inside"),
                ) {
                    Text(
                        t("Add place inside {name}", "name" to place.name),
                        maxLines = 1,
                        overflow = TextOverflow.Ellipsis,
                    )
                }
                if (entry != null) {
                    TextButton(
                        onClick = { onOpenRecord(entry.id) },
                        modifier = Modifier.testTag("place-open-record"),
                    ) { Text(t("Open as record")) }
                }
            }
        }
        if (contents.places.isNotEmpty()) {
            item { ContentsHeading(t("Places inside")) }
            items(contents.places, key = { "place-${it.id}" }) { child ->
                PandaryCard(
                    modifier = Modifier.fillMaxWidth().testTag("place-child-${child.id}"),
                    onClick = { onOpenPlace(child.id) },
                ) {
                    Row(
                        modifier = Modifier.padding(12.dp),
                        horizontalArrangement = Arrangement.spacedBy(11.dp),
                        verticalAlignment = Alignment.CenterVertically,
                    ) {
                        Surface(
                            shape = MaterialTheme.shapes.medium,
                            color = PandaryDesign.colors.raised,
                            contentColor = MaterialTheme.colorScheme.primary,
                        ) {
                            Icon(
                                child.placeIcon,
                                contentDescription = null,
                                modifier = Modifier.padding(10.dp).size(20.dp),
                            )
                        }
                        Column(Modifier.weight(1f)) {
                            Text(child.name, style = MaterialTheme.typography.titleMedium)
                            Text(
                                placeRowDetail(
                                    child,
                                    itemCounts?.let { it[child.id] ?: 0 }
                                        ?: child.directCaptureCount,
                                ),
                                style = MaterialTheme.typography.bodyMedium,
                                color = PandaryDesign.colors.muted,
                            )
                        }
                    }
                }
            }
        }
        item {
            Row(verticalAlignment = Alignment.CenterVertically) {
                val count = contents.items.size
                ContentsHeading(
                    if (count ==
                        0
                    ) {
                        t("Items inside")
                    } else {
                        t("Items inside ({count})", "count" to count)
                    },
                    modifier = Modifier.weight(1f),
                )
                HelpButton(
                    title = t("Items inside"),
                    text = t(
                        "Records filed directly in this place. Items in the places inside it are listed on their own pages.",
                    ),
                )
            }
        }
        if (contents.items.isEmpty()) {
            item {
                Text(
                    t("Nothing filed here yet."),
                    style = MaterialTheme.typography.bodyMedium,
                    color = PandaryDesign.colors.muted,
                    modifier = Modifier.testTag("place-no-items"),
                )
            }
        } else {
            items(contents.items, key = { "item-${it.id}" }) { item ->
                PandaryCard(
                    modifier = Modifier.fillMaxWidth().testTag("place-item-${item.id}"),
                    selected = item.id == LocalOpenBeside.current,
                    onClick = { onOpenRecord(item.id) },
                ) {
                    Row(
                        modifier = Modifier.padding(10.dp),
                        horizontalArrangement = Arrangement.spacedBy(11.dp),
                        verticalAlignment = Alignment.CenterVertically,
                    ) {
                        CatalogueThumbnail(item)
                        Column(Modifier.weight(1f)) {
                            Text(
                                item.displayTitle(),
                                style = MaterialTheme.typography.titleMedium,
                                maxLines = 2,
                                overflow = TextOverflow.Ellipsis,
                            )
                            Text(
                                item.state.label,
                                style = MaterialTheme.typography.bodyMedium,
                                color = PandaryDesign.colors.muted,
                            )
                        }
                    }
                }
            }
        }
    }

    if (showCreateDialog) {
        QuickLocationDialog(
            parent = place,
            canUseCurrentLocation = false,
            atTopLevel = false,
            onSetTopLevel = {},
            creatingLocation = creatingLocation,
            nodeKinds = nodeKinds,
            onDismiss = { showCreateDialog = false },
            onCreate = { request, onError ->
                onCreateLocation(request, { showCreateDialog = false }, onError)
            },
        )
    }
}

@Composable
private fun ContentsHeading(text: String, modifier: Modifier = Modifier) {
    Text(
        text,
        modifier = modifier.semantics { heading() },
        style = MaterialTheme.typography.titleMedium,
    )
}

@Composable
private fun PlaceCovers(place: LocationNode, covers: List<CapturePhotoPreviewSource>) {
    val appFilesDir = LocalContext.current.filesDir
    LazyRow(
        modifier = Modifier.fillMaxWidth().testTag("place-covers"),
        horizontalArrangement = Arrangement.spacedBy(8.dp),
    ) {
        items(covers, key = { it.path }) { source ->
            val preview = rememberCataloguePhotoPreview(
                source,
                appFilesDir,
                ThumbnailDecodeRequest(maxLongSidePx = 720),
            )
            PlaceCover(place, preview?.bitmap)
        }
    }
}

@Composable
private fun PlaceCover(place: LocationNode, photo: ImageBitmap?) {
    val frame = Modifier.height(190.dp).width(250.dp).clip(MaterialTheme.shapes.large)
    if (photo != null) {
        Image(
            bitmap = photo,
            contentDescription = t("Photo of {name}", "name" to place.name),
            modifier = frame,
            contentScale = ContentScale.Crop,
        )
    } else {
        Surface(modifier = frame, color = PandaryDesign.colors.raised) {
            Box(contentAlignment = Alignment.Center) {
                Icon(
                    place.placeIcon,
                    contentDescription = null,
                    tint = PandaryDesign.colors.muted,
                )
            }
        }
    }
}

@Composable
private fun PhotographCallToAction(onPhotograph: () -> Unit) {
    PandaryCard(
        modifier = Modifier.fillMaxWidth().testTag("place-photograph-cta"),
        onClick = onPhotograph,
    ) {
        Row(
            modifier = Modifier.fillMaxWidth().padding(16.dp),
            horizontalArrangement = Arrangement.spacedBy(12.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Icon(
                Icons.Rounded.AddAPhoto,
                contentDescription = null,
                tint = MaterialTheme.colorScheme.primary,
            )
            Column(Modifier.weight(1f)) {
                Text(t("Photograph"), style = MaterialTheme.typography.titleMedium)
                Text(
                    t("Outside, then inside"),
                    style = MaterialTheme.typography.bodyMedium,
                    color = PandaryDesign.colors.muted,
                )
            }
        }
    }
}
