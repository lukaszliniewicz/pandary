package io.github.lukaszliniewicz.pandary.ui.screens

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.selection.selectable
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Add
import androidx.compose.material.icons.rounded.ChevronRight
import androidx.compose.material.icons.rounded.LocationOn
import androidx.compose.material.icons.rounded.Remove
import androidx.compose.material3.Button
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.RadioButton
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.unit.dp
import io.github.lukaszliniewicz.pandary.domain.CaptureProcessingTiming
import io.github.lukaszliniewicz.pandary.domain.LocationNode
import io.github.lukaszliniewicz.pandary.text.t
import io.github.lukaszliniewicz.pandary.ui.components.PandaryCard
import io.github.lukaszliniewicz.pandary.ui.theme.PandaryDesign

@Composable
private fun QuantitySelector(quantity: Int?, enabled: Boolean, onQuantityChange: (Int?) -> Unit) {
    Row(
        modifier = Modifier.fillMaxWidth().padding(horizontal = 4.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(4.dp),
    ) {
        Row(
            modifier = Modifier.weight(1f),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            Text(
                if (quantity ==
                    null
                ) {
                    t("Count · Auto")
                } else {
                    t("Count · ×{quantity, number}", "quantity" to quantity)
                },
                style = MaterialTheme.typography.labelMedium,
                color = PandaryDesign.colors.faint,
            )
            Text(
                if (quantity == null) t("Pandary counts the units") else t("Set by you"),
                style = MaterialTheme.typography.bodyMedium,
                color = PandaryDesign.colors.faint,
            )
        }
        if (quantity == null) {
            TextButton(onClick = { onQuantityChange(1) }, enabled = enabled) {
                Text(t("Set"))
            }
        } else {
            IconButton(
                onClick = { onQuantityChange(quantity - 1) },
                enabled = enabled && quantity > 1,
            ) {
                Icon(Icons.Rounded.Remove, contentDescription = t("Remove one unit"))
            }
            IconButton(
                onClick = { onQuantityChange(quantity + 1) },
                enabled = enabled && quantity < 1_000_000,
            ) {
                Icon(Icons.Rounded.Add, contentDescription = t("Add one unit"))
            }
            TextButton(onClick = { onQuantityChange(null) }, enabled = enabled) {
                Text(t("Auto"))
            }
        }
    }
}

@Composable
internal fun ProcessingTimingSelector(
    timing: CaptureProcessingTiming,
    enabled: Boolean,
    onSelect: (CaptureProcessingTiming) -> Unit,
) {
    PandaryCard(modifier = Modifier.fillMaxWidth()) {
        Column(
            modifier = Modifier.padding(13.dp),
            verticalArrangement = Arrangement.spacedBy(4.dp),
        ) {
            FlowRow(
                horizontalArrangement = Arrangement.spacedBy(12.dp),
            ) {
                CaptureProcessingTiming.entries.forEach { option ->
                    Row(
                        modifier = Modifier
                            .heightIn(min = 48.dp)
                            .testTag("processing-timing-${option.name.lowercase()}")
                            .selectable(
                                selected = timing == option,
                                enabled = enabled,
                                role = Role.RadioButton,
                                onClick = { onSelect(option) },
                            )
                            .padding(horizontal = 4.dp),
                        verticalAlignment = Alignment.CenterVertically,
                    ) {
                        RadioButton(selected = timing == option, onClick = null, enabled = enabled)
                        Text(
                            option.label,
                            modifier = Modifier.padding(start = 7.dp),
                            style = MaterialTheme.typography.titleSmall,
                        )
                    }
                }
            }
            Text(
                timing.detail,
                style = MaterialTheme.typography.bodySmall,
                color = PandaryDesign.colors.muted,
            )
            if (!enabled) {
                Text(
                    t("Timing is locked until this capture is saved."),
                    style = MaterialTheme.typography.bodySmall,
                    color = PandaryDesign.colors.muted,
                )
            }
        }
    }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
internal fun CaptureSessionSettingsSheet(
    currentLocation: LocationNode?,
    quantity: Int?,
    processingTiming: CaptureProcessingTiming,
    editingActiveDraft: Boolean,
    enabled: Boolean,
    onDismiss: () -> Unit,
    onChooseLocation: () -> Unit,
    onCreateLocation: () -> Unit,
    onQuantityChange: (Int?) -> Unit,
    onTimingChange: (CaptureProcessingTiming) -> Unit,
) {
    ModalBottomSheet(onDismissRequest = onDismiss) {
        Column(
            modifier = Modifier
                .fillMaxWidth()
                .verticalScroll(rememberScrollState())
                .padding(horizontal = 18.dp, vertical = 6.dp),
            verticalArrangement = Arrangement.spacedBy(13.dp),
        ) {
            Text(t("Capture settings"), style = MaterialTheme.typography.titleLarge)
            if (editingActiveDraft) {
                Text(
                    t("Changes apply to this item."),
                    style = MaterialTheme.typography.bodyMedium,
                    color = PandaryDesign.colors.muted,
                )
            }
            PandaryCard(modifier = Modifier.fillMaxWidth(), onClick = onChooseLocation) {
                Row(
                    modifier = Modifier.padding(13.dp),
                    horizontalArrangement = Arrangement.spacedBy(10.dp),
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    Icon(Icons.Rounded.LocationOn, contentDescription = null)
                    Text(
                        currentLocation?.breadcrumb ?: t("Choose a place"),
                        style = MaterialTheme.typography.titleMedium,
                        modifier = Modifier.weight(1f),
                    )
                    Icon(Icons.Rounded.ChevronRight, contentDescription = null)
                }
            }
            QuantitySelector(
                quantity = quantity,
                enabled = enabled,
                onQuantityChange = onQuantityChange,
            )
            ProcessingTimingSelector(
                timing = processingTiming,
                enabled = enabled,
                onSelect = onTimingChange,
            )
            OutlinedButton(
                onClick = onCreateLocation,
                enabled = enabled,
                modifier = Modifier.fillMaxWidth(),
            ) {
                Icon(Icons.Rounded.Add, contentDescription = null)
                Text(t("New place"), modifier = Modifier.padding(start = 8.dp))
            }
            Button(
                onClick = onDismiss,
                modifier = Modifier.fillMaxWidth().padding(bottom = 22.dp),
            ) { Text(t("Done")) }
        }
    }
}
