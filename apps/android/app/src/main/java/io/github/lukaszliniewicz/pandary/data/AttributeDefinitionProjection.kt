package io.github.lukaszliniewicz.pandary.data

import io.github.lukaszliniewicz.pandary.data.local.AttributeDefinitionEntity
import io.github.lukaszliniewicz.pandary.domain.AttributeDefinition
import io.github.lukaszliniewicz.pandary.domain.CatalogueAttributeValue
import io.github.lukaszliniewicz.pandary.printing.PrinterJson
import io.github.lukaszliniewicz.pandary.sync.RemoteAttributeDefinition
import io.github.lukaszliniewicz.pandary.sync.RemoteNodeDetail
import kotlinx.serialization.decodeFromString
import kotlinx.serialization.encodeToString
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.jsonPrimitive

internal fun RemoteAttributeDefinition.toEntity(workspaceId: String): AttributeDefinitionEntity =
    AttributeDefinitionEntity(
        workspaceId = workspaceId,
        stableKey = key,
        definitionId = id,
        revision = revision,
        displayName = displayName,
        valueType = valueType,
        valueSchemaJson = PrinterJson.format.encodeToString(valueSchema),
        facetable = facetable,
        searchable = searchable,
        displayPriority = displayPriority,
        searchWeight = searchWeight,
        applicableKindKeysJson = PrinterJson.format.encodeToString(applicableKindKeys),
        isSystem = isSystem,
        retiredAt = retiredAt,
        mutationPinSupported = mutationPinSupported,
    )

internal fun AttributeDefinitionEntity.toDomainOrNull(): AttributeDefinition? = runCatching {
    AttributeDefinition(
        id = definitionId,
        stableKey = stableKey,
        revision = revision,
        displayName = displayName,
        valueType = valueType,
        valueSchema = PrinterJson.format.decodeFromString(valueSchemaJson),
        facetable = facetable,
        searchable = searchable,
        displayPriority = displayPriority,
        searchWeight = searchWeight,
        applicableKindKeys = PrinterJson.format.decodeFromString<List<String>>(
            applicableKindKeysJson,
        ),
        isSystem = isSystem,
        retiredAt = retiredAt,
        mutationPinSupported = mutationPinSupported,
    )
}.getOrNull()

/**
 * Server responses preserve attribute history. The phone renders only its current
 * effective value per stable key but leaves the full JSON untouched in Room for sync
 * reconciliation and future schema support.
 */
internal fun RemoteNodeDetail.currentAttributeValues(): List<CatalogueAttributeValue> = attributes
    .asSequence()
    .filter { raw -> raw.isAcceptedCanonicalValue() }
    .mapNotNull { raw ->
        val stableKey = raw["key"]?.jsonPrimitive?.contentOrNull ?: return@mapNotNull null
        val value = raw["value"] ?: return@mapNotNull null
        val unit = (raw["unit"] as? JsonPrimitive)
            ?.takeIf(JsonPrimitive::isString)
            ?.contentOrNull
            ?.trim()
            ?.takeIf(String::isNotEmpty)
        CatalogueAttributeValue(
            stableKey = stableKey,
            displayName = raw["display_name"]?.jsonPrimitive?.contentOrNull ?: stableKey,
            value = value,
            unit = unit,
        )
    }
    // The detail route returns the current value last when historical values are
    // retained. Preserve that server order and render one editable row per key.
    .toList()
    .groupBy(CatalogueAttributeValue::stableKey)
    .values
    .map { values -> values.last() }
