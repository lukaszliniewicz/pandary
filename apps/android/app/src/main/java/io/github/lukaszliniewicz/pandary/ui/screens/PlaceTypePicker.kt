package io.github.lukaszliniewicz.pandary.ui.screens

import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.MenuBook
import androidx.compose.material.icons.rounded.ArrowDropDown
import androidx.compose.material.icons.rounded.DoorFront
import androidx.compose.material.icons.rounded.Folder
import androidx.compose.material.icons.rounded.Home
import androidx.compose.material.icons.rounded.Inventory2
import androidx.compose.material.icons.rounded.LocationOn
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.Icon
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.unit.dp
import io.github.lukaszliniewicz.pandary.domain.LocationKind
import io.github.lukaszliniewicz.pandary.domain.LocationNode
import io.github.lukaszliniewicz.pandary.domain.NodeKindDefinition
import io.github.lukaszliniewicz.pandary.domain.canonicalLocationKindKey
import io.github.lukaszliniewicz.pandary.text.Translations
import io.github.lukaszliniewicz.pandary.text.kindName
import io.github.lukaszliniewicz.pandary.text.t

@Composable
internal fun PlaceTypePicker(
    nodeKinds: List<NodeKindDefinition>,
    canonicalKey: String?,
    legacyKind: LocationKind,
    enabled: Boolean,
    onChoose: (LocationKind, String?, Boolean) -> Unit,
) {
    val containers = remember(nodeKinds, Translations.locale) {
        nodeKinds.filter(NodeKindDefinition::isContainer)
            .sortedBy { it.displayName.lowercase(Translations.locale) }
    }
    val selected = containers.firstOrNull { it.key == canonicalKey }
    var expanded by remember { mutableStateOf(false) }
    LaunchedEffect(nodeKinds, canonicalKey, enabled) {
        if (enabled && canonicalKey == null && nodeKinds.isNotEmpty()) {
            val default = containers.firstOrNull {
                it.key == canonicalLocationKindKey(legacyKind.name)
            } ?: containers.firstOrNull()
            default?.let { onChoose(it.legacyKind(), it.key, it.labelByDefault) }
        }
    }
    Box(Modifier.fillMaxWidth()) {
        OutlinedButton(
            onClick = { expanded = true },
            enabled = enabled && (nodeKinds.isEmpty() || containers.isNotEmpty()),
            modifier = Modifier.fillMaxWidth().testTag("place-type-choice"),
        ) {
            Icon(
                selected?.let { placeTypeIcon(it.icon, it.usuallyPortable) }
                    ?: legacyKind.captureLocationIcon,
                contentDescription = null,
            )
            Text(
                selected?.let { kindName(it.displayName) } ?: when {
                    canonicalKey != null -> t("Choose an available type")
                    nodeKinds.isNotEmpty() && containers.isEmpty() -> t("No container types")
                    else -> legacyKind.label
                },
                modifier = Modifier.weight(1f).padding(start = 8.dp),
            )
            Icon(Icons.Rounded.ArrowDropDown, contentDescription = t("Choose place type"))
        }
        DropdownMenu(expanded && enabled, { expanded = false }) {
            if (nodeKinds.isEmpty()) {
                LocationKind.entries.forEach { kind ->
                    DropdownMenuItem(
                        text = { Text(kind.label) },
                        leadingIcon = { Icon(kind.captureLocationIcon, contentDescription = null) },
                        onClick = {
                            expanded = false
                            onChoose(kind, null, kind.isStorage)
                        },
                    )
                }
            } else {
                containers.forEach { kind ->
                    DropdownMenuItem(
                        text = { Text(kindName(kind.displayName)) },
                        leadingIcon = {
                            Icon(
                                placeTypeIcon(kind.icon, kind.usuallyPortable),
                                contentDescription = null,
                            )
                        },
                        onClick = {
                            expanded = false
                            onChoose(kind.legacyKind(), kind.key, kind.labelByDefault)
                        },
                    )
                }
            }
        }
    }
}

internal val LocationNode.placeIcon: ImageVector
    get() = if (kindIcon != null) placeTypeIcon(kindIcon, isStorage) else kind.captureLocationIcon

private fun placeTypeIcon(icon: String?, storage: Boolean): ImageVector = when (icon) {
    "home", "house" -> Icons.Rounded.Home
    "door", "door-open", "room" -> Icons.Rounded.DoorFront
    "book", "book-open", "album" -> Icons.AutoMirrored.Rounded.MenuBook
    "folder", "cabinet", "drawer" -> Icons.Rounded.Folder
    "pin", "map-pin", "location", "place" -> Icons.Rounded.LocationOn
    "box", "archive", "package", "shelf" -> Icons.Rounded.Inventory2
    else -> if (storage) Icons.Rounded.Inventory2 else Icons.Rounded.LocationOn
}

private fun NodeKindDefinition.legacyKind(): LocationKind = when (key) {
    "room" -> LocationKind.Room

    "box" -> LocationKind.Box

    "shelf" -> LocationKind.Shelf

    "cabinet" -> LocationKind.Cabinet

    "drawer" -> LocationKind.Drawer

    "place" -> LocationKind.OtherSpace

    else -> if (isStructural &&
        !usuallyPortable
    ) {
        LocationKind.OtherSpace
    } else {
        LocationKind.OtherStorage
    }
}
