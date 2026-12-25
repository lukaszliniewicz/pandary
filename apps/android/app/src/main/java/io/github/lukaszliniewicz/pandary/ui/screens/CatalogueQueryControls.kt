package io.github.lukaszliniewicz.pandary.ui.screens

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.ArrowDropDown
import androidx.compose.material.icons.rounded.Check
import androidx.compose.material.icons.rounded.Tune
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.unit.dp
import io.github.lukaszliniewicz.pandary.data.search.CatalogueSearchMode
import io.github.lukaszliniewicz.pandary.text.t
import io.github.lukaszliniewicz.pandary.ui.components.HelpButton

internal val CatalogueSearchMode.label: String
    get() = when (this) {
        CatalogueSearchMode.Lexical -> t("Exact words")
        CatalogueSearchMode.Hybrid -> t("Best match")
        CatalogueSearchMode.Semantic -> t("Similar meaning")
    }

private val SEARCH_MODES_HELP get() =
    t(
        "Exact words finds your words in names, notes and label text. Similar meaning also finds things described differently, so 'heat gun' finds an infrared thermometer. Best match uses both.",
    )

/** Keeps every query action reachable without clipping the last search mode. */
@Composable
internal fun CatalogueQueryControls(
    mode: CatalogueSearchMode,
    imageMode: Boolean,
    filterCount: Int,
    onMode: (CatalogueSearchMode) -> Unit,
    onToggleFilters: () -> Unit,
) {
    var modeMenu by remember { mutableStateOf(false) }
    FlowRow(
        modifier = Modifier.fillMaxWidth(),
        horizontalArrangement = Arrangement.spacedBy(6.dp),
        verticalArrangement = Arrangement.spacedBy(0.dp),
    ) {
        Box {
            OutlinedButton(
                onClick = { modeMenu = true },
                modifier = Modifier.testTag("catalogue-search-mode"),
                contentPadding = PaddingValues(horizontal = 10.dp),
            ) {
                Text(if (imageMode) t("Photo") else mode.label, maxLines = 1)
                Icon(Icons.Rounded.ArrowDropDown, contentDescription = t("Choose search mode"))
            }
            DropdownMenu(expanded = modeMenu, onDismissRequest = { modeMenu = false }) {
                Row(
                    modifier = Modifier
                        .fillMaxWidth()
                        .padding(start = 16.dp, end = 4.dp),
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    Text(
                        t("Search modes"),
                        style = MaterialTheme.typography.labelLarge,
                    )
                    Spacer(Modifier.weight(1f))
                    HelpButton(title = t("Search modes"), text = SEARCH_MODES_HELP)
                }
                HorizontalDivider()
                CatalogueSearchMode.entries.forEach { option ->
                    DropdownMenuItem(
                        text = { Text(option.label) },
                        trailingIcon = {
                            if (!imageMode && option == mode) {
                                Icon(Icons.Rounded.Check, contentDescription = t("Selected"))
                            }
                        },
                        onClick = {
                            modeMenu = false
                            onMode(option)
                        },
                    )
                }
            }
        }
        OutlinedButton(
            onClick = onToggleFilters,
            modifier = Modifier.testTag("catalogue-toggle-filters"),
            contentPadding = PaddingValues(horizontal = 10.dp),
        ) {
            Icon(Icons.Rounded.Tune, contentDescription = null, modifier = Modifier.size(17.dp))
            Spacer(Modifier.width(4.dp))
            Text(
                if (filterCount > 0) {
                    t("Filters ({filterCount, number})", "filterCount" to filterCount)
                } else {
                    t("Filters")
                },
            )
        }
    }
}
