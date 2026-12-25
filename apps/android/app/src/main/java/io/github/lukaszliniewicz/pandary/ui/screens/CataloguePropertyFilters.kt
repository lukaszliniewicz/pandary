package io.github.lukaszliniewicz.pandary.ui.screens

import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.ArrowDropDown
import androidx.compose.material.icons.rounded.Close
import androidx.compose.material.icons.rounded.LocationOn
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.AssistChip
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.FilterChip
import androidx.compose.material3.Icon
import androidx.compose.material3.InputChip
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.RadioButton
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import io.github.lukaszliniewicz.pandary.data.search.CatalogueFilterValuesOutcome
import io.github.lukaszliniewicz.pandary.data.search.CatalogueFilterValuesRequest
import io.github.lukaszliniewicz.pandary.domain.AttributeDefinition
import io.github.lukaszliniewicz.pandary.domain.CatalogueFilterOperator
import io.github.lukaszliniewicz.pandary.domain.CataloguePropertyFilter
import io.github.lukaszliniewicz.pandary.domain.CatalogueScope
import io.github.lukaszliniewicz.pandary.domain.LocationNode
import io.github.lukaszliniewicz.pandary.domain.catalogueFilterDefaultUnit
import io.github.lukaszliniewicz.pandary.domain.catalogueFilterOperators
import io.github.lukaszliniewicz.pandary.domain.catalogueFilterUnits
import io.github.lukaszliniewicz.pandary.domain.parseCatalogueFilterInput
import io.github.lukaszliniewicz.pandary.domain.validateCatalogueFilters
import io.github.lukaszliniewicz.pandary.text.propertyName
import io.github.lukaszliniewicz.pandary.text.t
import io.github.lukaszliniewicz.pandary.ui.theme.PandaryDesign
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.currentCoroutineContext
import kotlinx.coroutines.delay
import kotlinx.coroutines.ensureActive
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonPrimitive

internal val CatalogueFilterOperator.label: String
    get() = when (this) {
        CatalogueFilterOperator.Equal -> t("Equals")
        CatalogueFilterOperator.Contains -> t("Contains")
        CatalogueFilterOperator.AtLeast -> t("At least")
        CatalogueFilterOperator.AtMost -> t("At most")
    }

internal fun typedTag(draft: String): String? = draft.trim().takeIf { it.isNotEmpty() }

@Composable
internal fun CataloguePropertyFilters(
    definitions: List<AttributeDefinition>,
    filters: List<CataloguePropertyFilter>,
    tag: String?,
    tagDraft: String,
    scope: CatalogueScope,
    workspaceId: String?,
    authorityKey: String?,
    categoryId: String?,
    collectionId: String?,
    onFilters: (List<CataloguePropertyFilter>) -> Unit,
    onTagDraft: (String) -> Unit,
    onTag: (String?) -> Unit,
    onValues: (
        suspend (CatalogueFilterValuesRequest, CatalogueScope) ->
        CatalogueFilterValuesOutcome
    )? = null,
) {
    val available = remember(definitions) {
        definitions.filter { definition ->
            definition.retiredAt == null && definition.facetable &&
                definition.applicableKindKeys.isNotEmpty() &&
                catalogueFilterOperators(definition.valueType).isNotEmpty()
        }.sortedWith(
            compareBy<AttributeDefinition> {
                it.displayPriority
            }.thenBy { it.displayName },
        )
    }
    var selectedKey by rememberSaveable { mutableStateOf<String?>(null) }
    val selected = available.firstOrNull { it.stableKey == selectedKey }
    var propertyMenu by remember { mutableStateOf(false) }
    var operatorName by rememberSaveable { mutableStateOf(CatalogueFilterOperator.Equal.name) }
    var operatorMenu by remember { mutableStateOf(false) }
    val units = remember(selected) { selected?.let(::catalogueFilterUnits).orEmpty() }
    val defaultUnit = remember(selected) { selected?.let(::catalogueFilterDefaultUnit) }
    val unitsKey = remember(units) { units.joinToString("\u0000") }
    var chosenUnit by rememberSaveable(selectedKey, defaultUnit, unitsKey) {
        mutableStateOf(defaultUnit ?: units.singleOrNull())
    }
    var unitMenu by remember { mutableStateOf(false) }
    var raw by rememberSaveable(selectedKey) { mutableStateOf("") }
    var error by remember(selectedKey) { mutableStateOf<String?>(null) }
    val tagError = remember(filters, tagDraft) {
        validateCatalogueFilters(filters, typedTag(tagDraft)).exceptionOrNull()?.message
    }
    val applyTag = { if (tagError == null) onTag(typedTag(tagDraft)) }
    val operators = selected?.let { catalogueFilterOperators(it.valueType) }.orEmpty()
    val operator = operators.firstOrNull { it.name == operatorName }
        ?: CatalogueFilterOperator.Equal
    val suggestionContext = CatalogueFilterValuesRequest(
        key = selectedKey,
        query = raw,
        categoryId = categoryId,
        collectionId = collectionId,
        propertyFilters = filters,
        tag = tag,
    )

    Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
        if (filters.isNotEmpty() || tag != null) {
            FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                filters.forEach { filter ->
                    val name = definitions.firstOrNull { it.stableKey == filter.key }
                        ?.displayName?.let(::propertyName) ?: filter.key
                    val filterValue = filter.value.content +
                        filter.unit?.let { unit -> " $unit" }.orEmpty()
                    val label = when (filter.operator) {
                        CatalogueFilterOperator.Equal -> t(
                            "{name} equals {filterValue}",
                            "name" to name,
                            "filterValue" to filterValue,
                        )

                        CatalogueFilterOperator.Contains -> t(
                            "{name} contains {filterValue}",
                            "name" to name,
                            "filterValue" to filterValue,
                        )

                        CatalogueFilterOperator.AtLeast -> t(
                            "{name} at least {filterValue}",
                            "name" to name,
                            "filterValue" to filterValue,
                        )

                        CatalogueFilterOperator.AtMost -> t(
                            "{name} at most {filterValue}",
                            "name" to name,
                            "filterValue" to filterValue,
                        )
                    }
                    InputChip(
                        selected = true,
                        onClick = { onFilters(filters - filter) },
                        label = {
                            Text(
                                label,
                                maxLines = 2,
                                overflow = TextOverflow.Ellipsis,
                            )
                        },
                        trailingIcon = {
                            Icon(
                                Icons.Rounded.Close,
                                contentDescription = t("Remove {name} filter", "name" to name),
                                modifier = Modifier.size(16.dp),
                            )
                        },
                        modifier = Modifier.testTag(
                            "catalogue-applied-${filter.key}-${filter.operator.wireValue}",
                        ),
                    )
                }
                tag?.let { applied ->
                    InputChip(
                        selected = true,
                        onClick = { onTag(null) },
                        label = {
                            Text(
                                t("Tag: {tag}", "tag" to applied),
                                maxLines = 2,
                                overflow = TextOverflow.Ellipsis,
                            )
                        },
                        trailingIcon = {
                            Icon(
                                Icons.Rounded.Close,
                                contentDescription = t("Remove tag filter"),
                                modifier = Modifier.size(16.dp),
                            )
                        },
                        modifier = Modifier.testTag("catalogue-applied-tag"),
                    )
                }
            }
        }
        if (available.isNotEmpty()) {
            Box {
                OutlinedButton(
                    onClick = { propertyMenu = true },
                    modifier = Modifier.testTag("catalogue-property-choice"),
                ) {
                    Text(selected?.displayName?.let(::propertyName) ?: t("Choose a property"))
                    Icon(Icons.Rounded.ArrowDropDown, contentDescription = null)
                }
                DropdownMenu(propertyMenu, { propertyMenu = false }) {
                    available.forEach { definition ->
                        DropdownMenuItem(
                            text = { Text(propertyName(definition.displayName)) },
                            onClick = {
                                selectedKey = definition.stableKey
                                operatorName = CatalogueFilterOperator.Equal.name
                                propertyMenu = false
                            },
                        )
                    }
                }
            }
            selected?.let { definition ->
                if (operators.size > 1) {
                    Box {
                        OutlinedButton(
                            onClick = { operatorMenu = true },
                            modifier = Modifier.testTag("catalogue-filter-operator"),
                        ) {
                            Text(operator.label)
                            Icon(Icons.Rounded.ArrowDropDown, contentDescription = null)
                        }
                        DropdownMenu(operatorMenu, { operatorMenu = false }) {
                            operators.forEach { option ->
                                DropdownMenuItem(text = { Text(option.label) }, onClick = {
                                    operatorName = option.name
                                    operatorMenu = false
                                    error = null
                                })
                            }
                        }
                    }
                }
                if (definition.valueType == "number" && units.isNotEmpty()) {
                    Box {
                        OutlinedButton(
                            onClick = { unitMenu = true },
                            modifier = Modifier.testTag("catalogue-filter-unit"),
                        ) {
                            Text(chosenUnit ?: t("Choose unit"))
                            Icon(Icons.Rounded.ArrowDropDown, contentDescription = null)
                        }
                        DropdownMenu(unitMenu, { unitMenu = false }) {
                            units.forEach { option ->
                                DropdownMenuItem(
                                    text = { Text(option) },
                                    onClick = {
                                        chosenUnit = option
                                        unitMenu = false
                                        error = null
                                    },
                                )
                            }
                        }
                    }
                }
                if (definition.valueType == "boolean") {
                    FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        listOf("true" to t("Yes"), "false" to t("No")).forEach { (value, label) ->
                            FilterChip(
                                selected = raw == value,
                                onClick = {
                                    raw = value
                                    error =
                                        null
                                },
                                label = { Text(label) },
                            )
                        }
                    }
                } else {
                    OutlinedTextField(
                        value = raw,
                        onValueChange = {
                            raw = it
                            error = null
                        },
                        label = {
                            Text(
                                if (definition.valueType ==
                                    "date"
                                ) {
                                    t("Date (YYYY-MM-DD)")
                                } else {
                                    t("Value")
                                },
                            )
                        },
                        singleLine = true,
                        isError = error != null,
                        modifier = Modifier.fillMaxWidth().testTag("catalogue-filter-value"),
                    )
                }
                if (definition.valueType in setOf("text", "identifier", "enum", "date")) {
                    val enumValues = (definition.valueSchema["enum"] as? JsonArray)
                        ?.mapNotNull {
                            (it as? JsonPrimitive)?.takeIf { value -> value.isString }?.content
                        }
                        .orEmpty()
                    CatalogueValueSuggestions(
                        request = suggestionContext,
                        scope = scope,
                        workspaceId = workspaceId,
                        authorityKey = authorityKey,
                        onValues = onValues,
                        fallbackValues = enumValues,
                        onChoose = {
                            raw = it
                            error = null
                        },
                    )
                }
                error?.let {
                    Text(
                        it,
                        color = MaterialTheme.colorScheme.error,
                        style = MaterialTheme.typography.bodySmall,
                    )
                }
                OutlinedButton(
                    onClick = {
                        val candidate = parseCatalogueFilterInput(
                            definition,
                            operator,
                            raw,
                            chosenUnit,
                        )
                        candidate.onSuccess { filter ->
                            val updated = filters.filterNot {
                                it.key == filter.key && it.operator == filter.operator
                            } + filter
                            validateCatalogueFilters(updated, tag).onSuccess {
                                onFilters(updated)
                                error = null
                            }.onFailure { error = it.message }
                        }.onFailure { error = it.message }
                    },
                    enabled = raw.isNotBlank(),
                    modifier = Modifier.testTag("catalogue-filter-apply"),
                ) { Text(t("Apply property filter")) }
            }
        } else {
            Text(
                t("Connect and sync to load property filters."),
                style = MaterialTheme.typography.bodySmall,
            )
        }
        OutlinedTextField(
            value = tagDraft,
            onValueChange = onTagDraft,
            label = { Text(t("Tag")) },
            singleLine = true,
            isError = tagError != null,
            keyboardOptions = KeyboardOptions(imeAction = ImeAction.Done),
            keyboardActions = KeyboardActions(
                onDone = {
                    applyTag()
                    defaultKeyboardAction(ImeAction.Done)
                },
            ),
            modifier = Modifier.fillMaxWidth().testTag("catalogue-tag-value"),
        )
        CatalogueValueSuggestions(
            request = suggestionContext.copy(field = "tag", key = null, query = tagDraft),
            scope = scope,
            workspaceId = workspaceId,
            authorityKey = authorityKey,
            onValues = onValues,
            onChoose = onTagDraft,
        )
        tagError?.let {
            Text(
                it,
                color = MaterialTheme.colorScheme.error,
                style = MaterialTheme.typography.bodySmall,
            )
        }
        OutlinedButton(
            onClick = applyTag,
            modifier = Modifier.testTag("catalogue-tag-apply"),
        ) { Text(if (tagDraft.isBlank() && tag != null) t("Clear tag") else t("Apply tag filter")) }
    }
}

/**
 * Narrows the result list to one place and everything below it. Entries carry a
 * breadcrumb path rather than a place id, so the choice is matched against that path.
 */
@Composable
internal fun CataloguePlaceFilter(
    places: List<LocationNode>,
    selectedId: String?,
    onSelect: (String?) -> Unit,
) {
    val selected = places.firstOrNull { it.id == selectedId }
    var open by remember { mutableStateOf(false) }
    Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
        selected?.let { place ->
            InputChip(
                selected = true,
                onClick = { onSelect(null) },
                label = {
                    Text(
                        t("In: {breadcrumb}", "breadcrumb" to place.breadcrumb),
                        maxLines = 2,
                        overflow = TextOverflow.Ellipsis,
                    )
                },
                trailingIcon = {
                    Icon(
                        Icons.Rounded.Close,
                        contentDescription = t("Remove place filter"),
                        modifier = Modifier.size(16.dp),
                    )
                },
                modifier = Modifier.testTag("catalogue-applied-place"),
            )
        }
        OutlinedButton(
            onClick = { open = true },
            modifier = Modifier.fillMaxWidth().testTag("catalogue-place-filter"),
        ) {
            Icon(
                Icons.Rounded.LocationOn,
                contentDescription = null,
                modifier = Modifier.size(18.dp),
            )
            Text(
                if (selected == null) t("In: place") else t("Change place"),
                modifier = Modifier.padding(start = 8.dp),
            )
        }
    }
    if (open) {
        val ordered = remember(places) {
            places.sortedWith(
                compareBy<LocationNode> { it.breadcrumb.lowercase() }.thenBy { it.id },
            )
        }
        AlertDialog(
            onDismissRequest = { open = false },
            title = { Text(t("Show items in")) },
            text = {
                LazyColumn(modifier = Modifier.heightIn(max = 420.dp)) {
                    item {
                        PlaceChoiceRow(
                            title = t("Any place"),
                            detail = null,
                            selected = selectedId == null,
                            testTag = "catalogue-place-option-any",
                            onSelect = {
                                onSelect(null)
                                open = false
                            },
                        )
                    }
                    items(ordered, key = LocationNode::id) { place ->
                        PlaceChoiceRow(
                            title = place.name,
                            detail = place.breadcrumb.takeIf { it != place.name },
                            selected = place.id == selectedId,
                            testTag = "catalogue-place-option-${place.id}",
                            onSelect = {
                                onSelect(place.id)
                                open = false
                            },
                        )
                    }
                }
            },
            confirmButton = { TextButton(onClick = { open = false }) { Text(t("Close")) } },
        )
    }
}

@Composable
private fun PlaceChoiceRow(
    title: String,
    detail: String?,
    selected: Boolean,
    testTag: String,
    onSelect: () -> Unit,
) {
    Row(
        modifier = Modifier
            .fillMaxWidth()
            .clickable(onClick = onSelect)
            .padding(horizontal = 4.dp, vertical = 6.dp)
            .testTag(testTag),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(6.dp),
    ) {
        RadioButton(selected = selected, onClick = onSelect)
        Column(Modifier.weight(1f)) {
            Text(
                title,
                style = MaterialTheme.typography.titleSmall,
                maxLines = 1,
                overflow = TextOverflow.Ellipsis,
            )
            detail?.let {
                Text(
                    it,
                    style = MaterialTheme.typography.bodySmall,
                    color = PandaryDesign.colors.muted,
                    maxLines = 2,
                    overflow = TextOverflow.Ellipsis,
                )
            }
        }
    }
}

@Composable
private fun CatalogueValueSuggestions(
    request: CatalogueFilterValuesRequest,
    scope: CatalogueScope,
    workspaceId: String?,
    authorityKey: String?,
    onValues: (
        suspend (CatalogueFilterValuesRequest, CatalogueScope) ->
        CatalogueFilterValuesOutcome
    )?,
    onChoose: (String) -> Unit,
    fallbackValues: List<String> = emptyList(),
) {
    var outcome by remember { mutableStateOf<CatalogueFilterValuesOutcome?>(null) }
    LaunchedEffect(request, scope, workspaceId, authorityKey, onValues) {
        outcome = null
        if (onValues == null ||
            request.query.codePointCount(0, request.query.length) > 200
        ) {
            return@LaunchedEffect
        }
        if (request.field == "property" && request.key == null) return@LaunchedEffect
        delay(200)
        try {
            val result = onValues(request, scope)
            currentCoroutineContext().ensureActive()
            outcome = result
        } catch (error: Exception) {
            if (error is CancellationException) throw error
        }
    }
    val values = (outcome?.suggestions?.map { it.value }.orEmpty() + fallbackValues)
        .filter { it.contains(request.query.trim(), ignoreCase = true) }
        .distinct().take(8)
    if (values.isNotEmpty()) {
        FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
            values.forEach { value ->
                AssistChip(onClick = { onChoose(value) }, label = { Text(value) })
            }
        }
        if (outcome?.hasMore == true || values.size == 8) {
            Text(t("Type to narrow the suggestions."), style = MaterialTheme.typography.bodySmall)
        }
    }
}
