package io.github.lukaszliniewicz.pandary.ui.screens

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.rounded.Edit
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.FilterChip
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import io.github.lukaszliniewicz.pandary.domain.AttributeDefinition
import io.github.lukaszliniewicz.pandary.domain.CatalogueAttributeValue
import io.github.lukaszliniewicz.pandary.domain.MAX_MOBILE_ATTRIBUTE_TEXT_LENGTH
import io.github.lukaszliniewicz.pandary.domain.NextService
import io.github.lukaszliniewicz.pandary.domain.SyncState
import io.github.lukaszliniewicz.pandary.domain.attributeDisplayValue
import io.github.lukaszliniewicz.pandary.domain.displayText
import io.github.lukaszliniewicz.pandary.domain.dueWhen
import io.github.lukaszliniewicz.pandary.domain.isMoneyProperty
import io.github.lukaszliniewicz.pandary.domain.parseMobileAttributeInput
import io.github.lukaszliniewicz.pandary.text.propertyName
import io.github.lukaszliniewicz.pandary.text.t
import io.github.lukaszliniewicz.pandary.ui.components.PandaryCard
import io.github.lukaszliniewicz.pandary.ui.theme.PandaryDesign
import kotlinx.serialization.json.JsonElement

@Composable
internal fun AttributePropertiesCard(
    definitions: List<AttributeDefinition>,
    values: List<CatalogueAttributeValue>,
    pendingMutation: SyncState?,
    canEdit: Boolean,
    onEdit: (AttributeDefinition) -> Unit,
    /** Keys whose value the Details section already shows, so they are not repeated. */
    shownElsewhere: Set<String> = emptySet(),
    nextService: NextService? = null,
    onServiced: (() -> Unit)? = null,
) {
    val valuesByKey = values.associateBy(CatalogueAttributeValue::stableKey)
    var showAll by rememberSaveable { mutableStateOf(false) }
    val visibleDefinitions =
        propertiesToShow(definitions, valuesByKey.keys, showAll, shownElsewhere)
    val totalCount = definitions.size
    Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
        Text(t("Properties"), style = MaterialTheme.typography.titleMedium)
        if (pendingMutation != null) {
            Text(
                t(
                    "A change is waiting in Queue. Finish it there before changing another property.",
                ),
                style = MaterialTheme.typography.bodySmall,
                color = PandaryDesign.colors.muted,
            )
        }
        PandaryCard(modifier = Modifier.fillMaxWidth().testTag("catalogue-properties-card")) {
            Column(
                modifier = Modifier.padding(16.dp),
                verticalArrangement = Arrangement.spacedBy(12.dp),
            ) {
                nextService?.let { NextServiceRow(it, canEdit, onServiced) }
                visibleDefinitions.forEach { definition ->
                    val current = valuesByKey[definition.stableKey]
                    Row(
                        modifier = Modifier
                            .fillMaxWidth()
                            .testTag("catalogue-property-${definition.stableKey}"),
                        horizontalArrangement = Arrangement.spacedBy(12.dp),
                        verticalAlignment = Alignment.CenterVertically,
                    ) {
                        Column(modifier = Modifier.weight(1f)) {
                            Text(
                                detailPreviewText(
                                    propertyName(definition.displayName),
                                    DETAIL_ROW_LABEL_MAX_CHARS,
                                ),
                                style = MaterialTheme.typography.titleSmall,
                            )
                            Text(
                                current?.let {
                                    detailPreviewText(it.displayText, DETAIL_ROW_VALUE_MAX_CHARS)
                                } ?: t("Not set"),
                                style = MaterialTheme.typography.bodyMedium,
                                color = if (current ==
                                    null
                                ) {
                                    PandaryDesign.colors.muted
                                } else {
                                    MaterialTheme.colorScheme.onSurface
                                },
                                maxLines = 4,
                                overflow = TextOverflow.Ellipsis,
                            )
                            if (!definition.supportsMobileEditing) {
                                Text(
                                    if (!definition.mutationPinSupported) {
                                        t("Read-only on this phone until the server is updated.")
                                    } else {
                                        t("Read-only on this phone.")
                                    },
                                    style = MaterialTheme.typography.bodySmall,
                                    color = PandaryDesign.colors.muted,
                                    modifier = Modifier.testTag(
                                        "catalogue-property-read-only-${definition.stableKey}",
                                    ),
                                )
                            }
                        }
                        if (definition.supportsMobileEditing) {
                            TextButton(
                                onClick = { onEdit(definition) },
                                enabled = canEdit,
                                modifier = Modifier.testTag(
                                    "catalogue-property-edit-${definition.stableKey}",
                                ),
                            ) { Text(t("Edit")) }
                        }
                    }
                }
                if (totalCount > visibleDefinitions.size || showAll) {
                    TextButton(
                        onClick = { showAll = !showAll },
                        modifier = Modifier.testTag("catalogue-properties-toggle"),
                    ) {
                        Text(
                            if (showAll) {
                                t("Show fewer")
                            } else {
                                t(
                                    "All properties ({totalCount})",
                                    "totalCount" to totalCount,
                                )
                            },
                        )
                    }
                }
            }
        }
    }
}

@Composable
private fun NextServiceRow(service: NextService, canEdit: Boolean, onServiced: (() -> Unit)?) {
    val today = rememberToday()
    Row(
        modifier = Modifier.fillMaxWidth().testTag("catalogue-next-service"),
        horizontalArrangement = Arrangement.spacedBy(12.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Column(Modifier.weight(1f)) {
            Text(t("Next service"), style = MaterialTheme.typography.titleSmall)
            Text(
                service.on?.let { date ->
                    listOf(longDate(date), dueWhen(date, today)).joinToString(" · ")
                } ?: t("Add when it was last serviced to see the date."),
                style = MaterialTheme.typography.bodyMedium,
            )
        }
        if (onServiced != null) {
            TextButton(
                onClick = onServiced,
                enabled = canEdit,
                modifier = Modifier.testTag("catalogue-serviced-today"),
            ) { Text(t("Serviced today")) }
        }
    }
}

/** Properties with a value, or every property once the person asks for all of them. */
internal fun propertiesToShow(
    definitions: List<AttributeDefinition>,
    keysWithValues: Set<String>,
    showAll: Boolean,
    shownElsewhere: Set<String> = emptySet(),
): List<AttributeDefinition> = definitions
    .filter {
        showAll ||
            (it.stableKey in keysWithValues && normalisedDetailKey(it.stableKey) !in shownElsewhere)
    }
    .sortedBy { if (it.isMoneyProperty) 0 else 1 }

@Composable
internal fun AttributePropertyEditDialog(
    definition: AttributeDefinition,
    currentValue: CatalogueAttributeValue?,
    onDismiss: () -> Unit,
    onSet: (value: JsonElement, unit: String?) -> Unit,
    onClear: () -> Unit,
) {
    val units = definition.units
    var unit by rememberSaveable(definition.stableKey, currentValue?.unit) {
        mutableStateOf(
            // Without a list there is nothing to choose from, so the recorded unit is kept.
            currentValue?.unit?.takeIf { units.isEmpty() || it in units }
                ?: definition.defaultUnit
                ?: units.firstOrNull(),
        )
    }
    var raw by rememberSaveable(definition.stableKey, currentValue?.value) {
        mutableStateOf(
            currentValue?.let {
                if (definition.isMoneyProperty) {
                    it.value.toString()
                } else {
                    attributeDisplayValue(
                        it.value,
                    )
                }
            }.orEmpty(),
        )
    }
    val parsed = parseMobileAttributeInput(definition, raw)
    val validationDetail = parsed.exceptionOrNull()?.message.takeUnless {
        definition.isMoneyProperty && raw.isBlank()
    }
    AlertDialog(
        onDismissRequest = onDismiss,
        modifier = Modifier.imePadding().testTag("catalogue-property-dialog"),
        title = {
            Text(
                t(
                    "Edit {property}",
                    "property" to
                        detailPreviewText(
                            propertyName(definition.displayName),
                            DETAIL_ROW_LABEL_MAX_CHARS,
                        ),
                ),
            )
        },
        text = {
            Column(
                modifier = Modifier.verticalScroll(rememberScrollState()),
                verticalArrangement = Arrangement.spacedBy(10.dp),
            ) {
                Text(
                    t("Saved on this phone first, then sent to Pandary."),
                    style = MaterialTheme.typography.bodySmall,
                    color = PandaryDesign.colors.muted,
                )
                if (definition.isMoneyProperty) {
                    CatalogueMoneyFields(
                        raw = raw,
                        allowEstimate = definition.stableKey == "resale_value",
                        onChange = { raw = it },
                    )
                    validationDetail?.let {
                        Text(
                            it,
                            color = MaterialTheme.colorScheme.error,
                            modifier = Modifier.testTag("catalogue-money-validation"),
                        )
                    }
                } else if (definition.valueType == "boolean") {
                    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        TextButton(
                            onClick = { raw = "true" },
                            modifier = Modifier.testTag("catalogue-property-boolean-true"),
                        ) { Text(t("Yes")) }
                        TextButton(
                            onClick = { raw = "false" },
                            modifier = Modifier.testTag("catalogue-property-boolean-false"),
                        ) { Text(t("No")) }
                    }
                } else {
                    OutlinedTextField(
                        value = raw,
                        onValueChange = { value ->
                            raw = value.take(MAX_MOBILE_ATTRIBUTE_TEXT_LENGTH + 1)
                        },
                        modifier = Modifier.fillMaxWidth().testTag("catalogue-property-value"),
                        label = {
                            Text(
                                when (definition.valueType) {
                                    "number" -> t("Number")
                                    "date" -> t("Date (YYYY-MM-DD)")
                                    "enum" -> t("Value")
                                    "identifier" -> t("Identifier")
                                    else -> t("Value")
                                },
                            )
                        },
                        supportingText = validationDetail?.let { detail -> { Text(detail) } },
                        isError = validationDetail != null,
                        keyboardOptions = KeyboardOptions(
                            keyboardType = if (definition.valueType == "number") {
                                KeyboardType.Decimal
                            } else {
                                KeyboardType.Text
                            },
                        ),
                        singleLine = definition.valueType != "text",
                    )
                    if (units.isNotEmpty()) {
                        FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                            units.forEach { option ->
                                FilterChip(
                                    selected = unit == option,
                                    onClick = { unit = option },
                                    label = { Text(option) },
                                    modifier = Modifier.testTag("catalogue-property-unit-$option"),
                                )
                            }
                        }
                    }
                }
                definition.valueSchema["enum"]?.let { options ->
                    val display = attributeDisplayValue(options)
                    if (definition.valueType == "enum" && display.isNotBlank()) {
                        Text(
                            t("Available: {options}", "options" to display),
                            style = MaterialTheme.typography.bodySmall,
                            color = PandaryDesign.colors.muted,
                        )
                    }
                }
            }
        },
        confirmButton = {
            Button(
                onClick = { onSet(parsed.getOrThrow(), unit) },
                enabled = parsed.isSuccess,
                modifier = Modifier.testTag("catalogue-property-save"),
            ) { Text(t("Save")) }
        },
        dismissButton = {
            Row(horizontalArrangement = Arrangement.spacedBy(4.dp)) {
                if (currentValue != null) {
                    TextButton(
                        onClick = onClear,
                        modifier = Modifier.testTag("catalogue-property-clear"),
                    ) { Text(t("Clear")) }
                }
                TextButton(onClick = onDismiss) { Text(t("Cancel")) }
            }
        },
    )
}
