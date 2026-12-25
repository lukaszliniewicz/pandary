package io.github.lukaszliniewicz.pandary.ui.screens

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.FilterChip
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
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
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import io.github.lukaszliniewicz.pandary.sync.AttributeDefinitionAdminAccess
import io.github.lukaszliniewicz.pandary.sync.AttributeDefinitionAdminState
import io.github.lukaszliniewicz.pandary.sync.AttributeDefinitionCreateRequest
import io.github.lukaszliniewicz.pandary.sync.AttributeDefinitionRevisionRequest
import io.github.lukaszliniewicz.pandary.sync.RemoteAttributeDefinition
import io.github.lukaszliniewicz.pandary.sync.RemoteManagedNodeKind
import io.github.lukaszliniewicz.pandary.sync.supportsPhoneSchemaEditing
import io.github.lukaszliniewicz.pandary.text.kindName
import io.github.lukaszliniewicz.pandary.text.propertyName
import io.github.lukaszliniewicz.pandary.text.t
import io.github.lukaszliniewicz.pandary.ui.components.CheckboxRow
import io.github.lukaszliniewicz.pandary.ui.theme.PandaryDesign
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.put

/**
 * Narrow-safe, online-only administration surface for shared typed properties.
 * Its form stays in saveable Compose state on outages so a failed refresh never
 * discards a carefully prepared schema.
 */
@Composable
internal fun AttributeDefinitionSettingsScreen(
    state: AttributeDefinitionAdminState,
    onRefresh: () -> Unit,
    onCreate: (AttributeDefinitionCreateRequest) -> Unit,
    onRevise: (String, AttributeDefinitionRevisionRequest) -> Unit,
    onRetire: (String, Int) -> Unit,
    onRestore: (String, Int) -> Unit,
    modifier: Modifier = Modifier,
) {
    var editingDefinitionId by rememberSaveable { mutableStateOf<String?>(null) }
    var creating by rememberSaveable { mutableStateOf(false) }
    var stableKey by rememberSaveable { mutableStateOf("") }
    var displayName by rememberSaveable { mutableStateOf("") }
    var valueType by rememberSaveable { mutableStateOf("text") }
    var enumChoices by rememberSaveable { mutableStateOf("") }
    var numberMinimum by rememberSaveable { mutableStateOf("") }
    var numberMaximum by rememberSaveable { mutableStateOf("") }
    var integerOnly by rememberSaveable { mutableStateOf(false) }
    var facetable by rememberSaveable { mutableStateOf(false) }
    var searchable by rememberSaveable { mutableStateOf(true) }
    var displayPriority by rememberSaveable { mutableStateOf("0") }
    var searchWeight by rememberSaveable { mutableStateOf("1") }
    var selectedKinds by rememberSaveable { mutableStateOf(emptySet<String>()) }
    var formError by rememberSaveable { mutableStateOf<String?>(null) }
    var lifecycleTarget by remember { mutableStateOf<LifecycleTarget?>(null) }

    LaunchedEffect(Unit) { onRefresh() }

    fun clearEditor() {
        creating = false
        editingDefinitionId = null
        stableKey = ""
        displayName = ""
        valueType = "text"
        enumChoices = ""
        numberMinimum = ""
        numberMaximum = ""
        integerOnly = false
        facetable = false
        searchable = true
        displayPriority = "0"
        searchWeight = "1"
        selectedKinds = emptySet()
        formError = null
    }

    val editingSource = state.definitions.firstOrNull { it.id == editingDefinitionId }
    // A 409 refresh retires the stale predecessor and publishes its successor. Keep
    // the saved form fields, but bind the explicit retry to the current compatible
    // generation rather than issuing an unwinnable request against the retired row.
    val editing = editingSource?.let { source ->
        state.definitions.firstOrNull { candidate ->
            candidate.key == source.key && candidate.valueType == source.valueType &&
                candidate.retiredAt == null
        } ?: source
    }
    LazyColumn(
        modifier = modifier.padding(horizontal = 16.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        item {
            AttributeDefinitionAccessCard(state = state, onRefresh = onRefresh)
        }
        if (state.access == AttributeDefinitionAdminAccess.Allowed) {
            item {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Text(
                        t("Property definitions"),
                        style = MaterialTheme.typography.titleMedium,
                        fontWeight = FontWeight.SemiBold,
                        modifier = Modifier.weight(1f),
                    )
                    OutlinedButton(
                        onClick = {
                            clearEditor()
                            creating = true
                            selectedKinds = state.nodeKinds.map(RemoteManagedNodeKind::key).toSet()
                        },
                        enabled = !state.busy,
                        modifier = Modifier.testTag("properties-add-definition"),
                    ) { Text(t("Add property")) }
                }
            }
            if (creating || editing != null) {
                item {
                    AttributeDefinitionEditor(
                        existing = editing,
                        stableKey = stableKey,
                        onStableKeyChange = { value ->
                            stableKey = value.lowercase().filter { character ->
                                character in 'a'..'z' || character in '0'..'9' ||
                                    character == '-' || character == '_'
                            }
                        },
                        displayName = displayName,
                        onDisplayNameChange = { displayName = it.take(240) },
                        valueType = valueType,
                        onValueTypeChange = { valueType = it },
                        enumChoices = enumChoices,
                        onEnumChoicesChange = { enumChoices = it },
                        numberMinimum = numberMinimum,
                        onNumberMinimumChange = { numberMinimum = it },
                        numberMaximum = numberMaximum,
                        onNumberMaximumChange = { numberMaximum = it },
                        integerOnly = integerOnly,
                        onIntegerOnlyChange = { integerOnly = it },
                        facetable = facetable,
                        onFacetableChange = { facetable = it },
                        searchable = searchable,
                        onSearchableChange = { searchable = it },
                        displayPriority = displayPriority,
                        onDisplayPriorityChange = { displayPriority = it },
                        searchWeight = searchWeight,
                        onSearchWeightChange = { searchWeight = it },
                        nodeKinds = state.nodeKinds,
                        selectedKinds = selectedKinds,
                        onToggleKind = { key ->
                            selectedKinds =
                                if (key in
                                    selectedKinds
                                ) {
                                    selectedKinds - key
                                } else {
                                    selectedKinds + key
                                }
                        },
                        busy = state.busy,
                        error = formError,
                        onCancel = ::clearEditor,
                        onSubmit = {
                            val result = buildPropertyFormRequest(
                                existing = editing,
                                stableKey = stableKey,
                                displayName = displayName,
                                valueType = valueType,
                                enumChoices = enumChoices,
                                numberMinimum = numberMinimum,
                                numberMaximum = numberMaximum,
                                integerOnly = integerOnly,
                                facetable = facetable,
                                searchable = searchable,
                                displayPriority = displayPriority,
                                searchWeight = searchWeight,
                                selectedKinds = selectedKinds,
                            )
                            result.onSuccess { request ->
                                formError = null
                                when (request) {
                                    is PropertyFormRequest.Create -> onCreate(request.value)

                                    is PropertyFormRequest.Revision -> onRevise(
                                        request.definitionId,
                                        request.value,
                                    )
                                }
                            }.onFailure {
                                formError =
                                    it.message ?: t("Check this property before saving.")
                            }
                        },
                    )
                }
            }
            items(
                items = state.definitions.groupBy(
                    RemoteAttributeDefinition::key,
                ).toSortedMap().toList(),
                key = { it.first },
            ) { (_, revisions) ->
                AttributeDefinitionGroup(
                    revisions = revisions.sortedByDescending(RemoteAttributeDefinition::revision),
                    busy = state.busy,
                    onRevise = { definition ->
                        creating = false
                        editingDefinitionId = definition.id
                        stableKey = definition.key
                        displayName = definition.displayName
                        valueType = definition.valueType
                        enumChoices = definition.valueSchema.enumChoices().joinToString("\n")
                        numberMinimum = definition.valueSchema.numberField("minimum")
                        numberMaximum = definition.valueSchema.numberField("maximum")
                        integerOnly = definition.valueSchema["integer"] == JsonPrimitive(true)
                        facetable = definition.facetable
                        searchable = definition.searchable
                        displayPriority = definition.displayPriority.toString()
                        searchWeight = definition.searchWeight.toString()
                        // Historical definitions can still reference archived
                        // archetypes. They remain visible in history, but a new
                        // revision may target only the active choices rendered by
                        // this form; never retain an invisible archived selection.
                        val activeKindKeys = state.nodeKinds.map(RemoteManagedNodeKind::key).toSet()
                        selectedKinds = definition.applicableKindKeys.filterTo(mutableSetOf()) {
                            it in activeKindKeys
                        }
                        formError = null
                    },
                    onLifecycle = { definition, restoring ->
                        lifecycleTarget = LifecycleTarget(definition, restoring)
                    },
                )
            }
        }
    }

    lifecycleTarget?.let { target ->
        AlertDialog(
            onDismissRequest = { lifecycleTarget = null },
            title = {
                Text(
                    if (target.restoring) {
                        t(
                            "Restore this revision?",
                        )
                    } else {
                        t("Retire this property?")
                    },
                )
            },
            text = {
                Text(
                    if (target.restoring) {
                        t(
                            "Existing record values are preserved. Restoring this older revision replaces the current active revision for {key}.",
                            "key" to target.definition.key,
                        )
                    } else {
                        t(
                            "Existing record values are preserved. Retiring this property removes it from new edits until a revision is restored.",
                        )
                    },
                )
            },
            confirmButton = {
                Button(
                    enabled = !state.busy,
                    onClick = {
                        if (target.restoring) {
                            onRestore(target.definition.id, target.definition.revision)
                        } else {
                            onRetire(target.definition.id, target.definition.revision)
                        }
                        lifecycleTarget = null
                    },
                    modifier = Modifier.testTag(
                        if (target.restoring) {
                            "properties-confirm-restore"
                        } else {
                            "properties-confirm-retire"
                        },
                    ),
                ) { Text(if (target.restoring) t("Restore revision") else t("Retire property")) }
            },
            dismissButton = {
                TextButton(onClick = { lifecycleTarget = null }) { Text(t("Cancel")) }
            },
        )
    }
}

@Composable
private fun AttributeDefinitionAccessCard(
    state: AttributeDefinitionAdminState,
    onRefresh: () -> Unit,
) {
    Card(colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surface)) {
        Column(
            modifier = Modifier.padding(16.dp),
            verticalArrangement = Arrangement.spacedBy(6.dp),
        ) {
            when (state.access) {
                AttributeDefinitionAdminAccess.Loading -> Text(
                    t("Checking your property administration access…"),
                )

                AttributeDefinitionAdminAccess.Allowed -> Text(
                    t(
                        "Owner or administrator access confirmed. Property definitions are shared with the workspace.",
                    ),
                    color = PandaryDesign.colors.muted,
                )

                AttributeDefinitionAdminAccess.AdministratorRequired -> Text(
                    t(
                        "An owner or administrator manages shared properties. Your current session can keep using existing values.",
                    ),
                    color = PandaryDesign.colors.muted,
                )

                AttributeDefinitionAdminAccess.SignInRequired -> Text(
                    t("Sign in to load or manage shared properties."),
                    color = PandaryDesign.colors.muted,
                )

                AttributeDefinitionAdminAccess.Offline -> Text(
                    t(
                        "Can't load properties from the server. Try again, or manage them in the web app.",
                    ),
                    color = PandaryDesign.colors.muted,
                )
            }
            if (state.access != AttributeDefinitionAdminAccess.Offline) {
                state.error?.let {
                    Text(it, color = MaterialTheme.colorScheme.error, fontSize = 12.sp)
                }
            }
            if (state.loading || state.busy) {
                CircularProgressIndicator(modifier = Modifier.padding(top = 4.dp))
            } else if (state.access != AttributeDefinitionAdminAccess.Allowed) {
                OutlinedButton(onClick = onRefresh) { Text(t("Try again")) }
            }
        }
    }
}

@Composable
private fun AttributeDefinitionGroup(
    revisions: List<RemoteAttributeDefinition>,
    busy: Boolean,
    onRevise: (RemoteAttributeDefinition) -> Unit,
    onLifecycle: (RemoteAttributeDefinition, Boolean) -> Unit,
) {
    val active = revisions.firstOrNull { it.retiredAt == null }
    var historyExpanded by rememberSaveable(revisions.first().key) { mutableStateOf(false) }
    val activeUnit = active?.valueSchema?.get("default_unit")
        ?.let { (it as? JsonPrimitive)?.contentOrNull }
        ?.takeIf(String::isNotBlank)
    Card(colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surface)) {
        Column(
            modifier = Modifier.padding(16.dp),
            verticalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            Text(
                propertyName(revisions.first().displayName) +
                    activeUnit?.let { " ($it)" }.orEmpty(),
                fontWeight = FontWeight.SemiBold,
            )
            Text(
                revisions.first().key,
                fontFamily = FontFamily.Monospace,
                fontSize = 12.sp,
                color = PandaryDesign.colors.muted,
            )
            active?.let { definition ->
                Text(
                    listOf(
                        t("Active"),
                        t("r{revision, number}", "revision" to definition.revision),
                        valueTypeLabel(definition.valueType),
                    ).joinToString(" · "),
                    color = PandaryDesign.colors.accent,
                )
                Text(
                    listOfNotNull(
                        definition.applicableKindKeys.joinToString(),
                        if (definition.searchable) t("searchable") else t("not searchable"),
                        if (definition.facetable) t("facetable") else null,
                    ).joinToString(" · "),
                    color = PandaryDesign.colors.muted,
                    fontSize = 12.sp,
                )
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    if (definition.supportsPhoneSchemaEditing()) {
                        OutlinedButton(onClick = {
                            onRevise(definition)
                        }, enabled = !busy) { Text(t("New revision")) }
                    } else {
                        Text(
                            t("Edit this property in the web app"),
                            color = PandaryDesign.colors.muted,
                            fontSize = 12.sp,
                            modifier = Modifier.align(Alignment.CenterVertically),
                        )
                    }
                    TextButton(onClick = {
                        onLifecycle(definition, false)
                    }, enabled = !busy) { Text(t("Retire")) }
                }
            } ?: Text(t("No active revision"), color = PandaryDesign.colors.muted)
            if (revisions.size > 1) {
                TextButton(onClick = { historyExpanded = !historyExpanded }) {
                    Text(
                        if (historyExpanded) {
                            t("Hide revision history")
                        } else {
                            t(
                                "Show {count, plural, one {# older revision} other {# older revisions}}",
                                "count" to revisions.size - 1,
                            )
                        },
                    )
                }
            }
            if (historyExpanded) {
                revisions.filter { it.retiredAt != null }.forEach { revision ->
                    HorizontalDivider()
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Text(
                            listOf(
                                t("r{revision, number}", "revision" to revision.revision),
                                t("retired"),
                            ).joinToString(" · "),
                            color = PandaryDesign.colors.muted,
                            modifier = Modifier.weight(1f),
                        )
                        TextButton(onClick = { onLifecycle(revision, true) }, enabled = !busy) {
                            Text(t("Restore"))
                        }
                    }
                }
            }
        }
    }
}

@Composable
private fun AttributeDefinitionEditor(
    existing: RemoteAttributeDefinition?,
    stableKey: String,
    onStableKeyChange: (String) -> Unit,
    displayName: String,
    onDisplayNameChange: (String) -> Unit,
    valueType: String,
    onValueTypeChange: (String) -> Unit,
    enumChoices: String,
    onEnumChoicesChange: (String) -> Unit,
    numberMinimum: String,
    onNumberMinimumChange: (String) -> Unit,
    numberMaximum: String,
    onNumberMaximumChange: (String) -> Unit,
    integerOnly: Boolean,
    onIntegerOnlyChange: (Boolean) -> Unit,
    facetable: Boolean,
    onFacetableChange: (Boolean) -> Unit,
    searchable: Boolean,
    onSearchableChange: (Boolean) -> Unit,
    displayPriority: String,
    onDisplayPriorityChange: (String) -> Unit,
    searchWeight: String,
    onSearchWeightChange: (String) -> Unit,
    nodeKinds: List<RemoteManagedNodeKind>,
    selectedKinds: Set<String>,
    onToggleKind: (String) -> Unit,
    busy: Boolean,
    error: String?,
    onCancel: () -> Unit,
    onSubmit: () -> Unit,
) {
    Card(colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surface)) {
        Column(
            modifier = Modifier.padding(16.dp),
            verticalArrangement = Arrangement.spacedBy(10.dp),
        ) {
            Text(
                if (existing ==
                    null
                ) {
                    t("New property")
                } else {
                    t("New revision")
                },
                style = MaterialTheme.typography.titleMedium,
            )
            if (existing == null) {
                OutlinedTextField(
                    value = stableKey,
                    onValueChange = onStableKeyChange,
                    label = { Text(t("Canonical key")) },
                    supportingText = {
                        Text(
                            t(
                                "Lowercase letters, numbers, dashes, underscores. This cannot change later.",
                            ),
                        )
                    },
                    singleLine = true,
                    modifier = Modifier.fillMaxWidth().testTag("properties-key-input"),
                )
            } else {
                Text(
                    t("Key: {key}", "key" to existing.key) + " · " +
                        t(
                            "Type: {type}",
                            "type" to valueTypeLabel(existing.valueType),
                        ),
                    color = PandaryDesign.colors.muted,
                    fontSize = 12.sp,
                )
            }
            OutlinedTextField(
                value = displayName,
                onValueChange = onDisplayNameChange,
                label = { Text(t("Display name")) },
                singleLine = true,
                modifier = Modifier.fillMaxWidth().testTag("properties-display-name-input"),
            )
            if (existing == null) {
                Text(t("Value type"), fontSize = 13.sp, fontWeight = FontWeight.SemiBold)
                FlowRow(
                    horizontalArrangement = Arrangement.spacedBy(6.dp),
                    verticalArrangement = Arrangement.spacedBy(6.dp),
                ) {
                    PROPERTY_VALUE_TYPES.forEach { type ->
                        FilterChip(selected = valueType == type, onClick = {
                            onValueTypeChange(type)
                        }, label = { Text(valueTypeLabel(type)) })
                    }
                }
            }
            when (valueType) {
                "enum" -> OutlinedTextField(
                    value = enumChoices,
                    onValueChange = onEnumChoicesChange,
                    label = { Text(t("Choices")) },
                    supportingText = { Text(t("One choice per line, up to 100.")) },
                    minLines = 3,
                    modifier = Modifier.fillMaxWidth(),
                )

                "number" -> {
                    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        OutlinedTextField(
                            value = numberMinimum,
                            onValueChange = onNumberMinimumChange,
                            label = {
                                Text(t("Minimum"))
                            },
                            modifier = Modifier.weight(1f),
                        )
                        OutlinedTextField(
                            value = numberMaximum,
                            onValueChange = onNumberMaximumChange,
                            label = {
                                Text(t("Maximum"))
                            },
                            modifier = Modifier.weight(1f),
                        )
                    }
                    CheckboxRow(t("Whole numbers only"), integerOnly, onIntegerOnlyChange)
                }
            }
            Text(t("Applies to"), fontSize = 13.sp, fontWeight = FontWeight.SemiBold)
            FlowRow(
                horizontalArrangement = Arrangement.spacedBy(6.dp),
                verticalArrangement = Arrangement.spacedBy(6.dp),
            ) {
                nodeKinds.forEach { kind ->
                    FilterChip(
                        selected = kind.key in selectedKinds,
                        onClick = { onToggleKind(kind.key) },
                        label = { Text(kindName(kind.displayName)) },
                    )
                }
            }
            CheckboxRow(t("Searchable"), searchable, onSearchableChange)
            CheckboxRow(t("Available as a filter"), facetable, onFacetableChange)
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                OutlinedTextField(
                    value = displayPriority,
                    onValueChange = onDisplayPriorityChange,
                    label = {
                        Text(t("Display priority"))
                    },
                    modifier = Modifier.weight(1f),
                )
                OutlinedTextField(
                    value = searchWeight,
                    onValueChange = onSearchWeightChange,
                    label = {
                        Text(t("Search weight"))
                    },
                    modifier = Modifier.weight(1f),
                )
            }
            error?.let { Text(it, color = MaterialTheme.colorScheme.error, fontSize = 12.sp) }
            Row(horizontalArrangement = Arrangement.End, modifier = Modifier.fillMaxWidth()) {
                TextButton(onClick = onCancel, enabled = !busy) { Text(t("Cancel")) }
                Spacer(Modifier.width(8.dp))
                Button(
                    onClick = onSubmit,
                    enabled = !busy,
                    modifier = Modifier.testTag("properties-save-definition"),
                ) {
                    Text(if (existing == null) t("Create property") else t("Create revision"))
                }
            }
        }
    }
}

private sealed interface PropertyFormRequest {
    data class Create(val value: AttributeDefinitionCreateRequest) : PropertyFormRequest
    data class Revision(val definitionId: String, val value: AttributeDefinitionRevisionRequest) :
        PropertyFormRequest
}

private fun buildPropertyFormRequest(
    existing: RemoteAttributeDefinition?,
    stableKey: String,
    displayName: String,
    valueType: String,
    enumChoices: String,
    numberMinimum: String,
    numberMaximum: String,
    integerOnly: Boolean,
    facetable: Boolean,
    searchable: Boolean,
    displayPriority: String,
    searchWeight: String,
    selectedKinds: Set<String>,
): Result<PropertyFormRequest> = runCatching {
    val schema = propertySchema(
        existing = existing?.valueSchema,
        valueType = valueType,
        enumChoices = enumChoices,
        minimum = numberMinimum,
        maximum = numberMaximum,
        integerOnly = integerOnly,
    )
    val priority = displayPriority.trim().toIntOrNull()
        ?.takeIf { it in -1_000..1_000 }
        ?: error(t("Display priority must be between -1000 and 1000."))
    val weight = searchWeight.trim().toDoubleOrNull()
        ?.takeIf { it.isFinite() && it in 0.0..10.0 }
        ?: error(t("Search weight must be between 0 and 10."))
    val kinds = selectedKinds.sorted()
    require(kinds.isNotEmpty()) { t("Choose at least one archetype.") }
    require(displayName.trim().isNotEmpty()) { t("Enter a property name.") }
    if (existing == null) {
        require(stableKey.matches(Regex("^[a-z0-9][a-z0-9_-]*$"))) {
            t("Use a lowercase canonical key.")
        }
        PropertyFormRequest.Create(
            AttributeDefinitionCreateRequest(
                stableKey = stableKey,
                displayName = displayName.trim(),
                valueType = valueType,
                valueSchema = schema,
                facetable = facetable,
                searchable = searchable,
                displayPriority = priority,
                searchWeight = weight,
                applicableKindKeys = kinds,
            ),
        )
    } else {
        PropertyFormRequest.Revision(
            existing.id,
            AttributeDefinitionRevisionRequest(
                expectedRevision = existing.revision,
                displayName = displayName.trim().takeIf { it != existing.displayName },
                valueSchema = schema.takeIf { it != existing.valueSchema },
                facetable = facetable.takeIf { it != existing.facetable },
                searchable = searchable.takeIf { it != existing.searchable },
                displayPriority = priority.takeIf { it != existing.displayPriority },
                searchWeight = weight.takeIf { it != existing.searchWeight },
                applicableKindKeys = kinds.takeIf { it != existing.applicableKindKeys.sorted() },
            ),
        )
    }
}

internal fun propertySchema(
    existing: JsonObject?,
    valueType: String,
    enumChoices: String,
    minimum: String,
    maximum: String,
    integerOnly: Boolean,
): JsonObject = when (valueType) {
    "enum" -> {
        val choices = enumChoices.lines().map(String::trim).filter(String::isNotEmpty)
        require(
            choices.size in 1..100 && choices.distinct().size == choices.size &&
                choices.all { it.length <= 160 },
        ) {
            t("Enter 1 to 100 distinct choices.")
        }
        buildJsonObject { put("enum", JsonArray(choices.map(::JsonPrimitive))) }
    }

    "number" -> {
        val lower = minimum.trim().takeIf(String::isNotEmpty)?.toDoubleOrNull()
            ?: if (minimum.isBlank()) null else error(t("Minimum must be numeric."))
        val upper = maximum.trim().takeIf(String::isNotEmpty)?.toDoubleOrNull()
            ?: if (maximum.isBlank()) null else error(t("Maximum must be numeric."))
        require(
            lower?.isFinite() != false && upper?.isFinite() != false &&
                (lower == null || upper == null || lower <= upper),
        ) {
            t("Number bounds are invalid.")
        }
        val unchanged = existing != null && minimum == existing.numberField("minimum") &&
            maximum == existing.numberField("maximum") &&
            integerOnly == (existing["integer"] == JsonPrimitive(true))
        if (unchanged) {
            existing
        } else {
            buildJsonObject {
                lower?.let { put("minimum", JsonPrimitive(it)) }
                upper?.let { put("maximum", JsonPrimitive(it)) }
                if (integerOnly) put("integer", JsonPrimitive(true))
                // A revision replaces the whole schema and this form does not show units,
                // so leaving them out would delete them from the property.
                listOf("units", "default_unit").forEach { key ->
                    existing?.get(key)?.let { put(key, it) }
                }
            }
        }
    }

    else -> JsonObject(emptyMap())
}

private fun JsonObject.enumChoices(): List<String> = (this["enum"] as? JsonArray)
    ?.mapNotNull { (it as? JsonPrimitive)?.content }
    .orEmpty()

private fun JsonObject.numberField(key: String): String = this[key]
    ?.let { (it as? JsonPrimitive)?.content }
    .orEmpty()

private data class LifecycleTarget(
    val definition: RemoteAttributeDefinition,
    val restoring: Boolean,
)

private fun valueTypeLabel(valueType: String): String = when (valueType) {
    "text" -> t("text")
    "number" -> t("number")
    "boolean" -> t("boolean")
    "enum" -> t("enum")
    "date" -> t("date")
    "identifier" -> t("identifier")
    else -> valueType
}

private val PROPERTY_VALUE_TYPES = listOf("text", "number", "boolean", "enum", "date", "identifier")
