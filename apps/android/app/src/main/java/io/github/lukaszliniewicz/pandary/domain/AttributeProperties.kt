package io.github.lukaszliniewicz.pandary.domain

import io.github.lukaszliniewicz.pandary.text.t
import java.math.BigDecimal
import java.time.LocalDate
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.booleanOrNull
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.jsonPrimitive

/**
 * An active, workspace-scoped server definition retained verbatim enough for this
 * phone to render and validate its supported controls while offline. `valueSchema`
 * deliberately stays as JSON: Android must not invent semantics for newly added
 * server-side schema members.
 */
data class AttributeDefinition(
    val id: String,
    val stableKey: String,
    val revision: Int,
    val displayName: String,
    val valueType: String,
    val valueSchema: JsonObject,
    val facetable: Boolean,
    val searchable: Boolean,
    val displayPriority: Int,
    val searchWeight: Double,
    val applicableKindKeys: List<String>,
    val isSystem: Boolean,
    val retiredAt: String?,
    val mutationPinSupported: Boolean,
) {
    fun appliesTo(kindKey: String): Boolean = kindKey in applicableKindKeys

    /** The units a number can be given in; empty when it is a plain number. */
    val units: List<String>
        get() = if (valueType == "number") valueSchema.stringList("units") else emptyList()

    /** The unit the server assumes when none is sent. */
    val defaultUnit: String?
        get() = (valueSchema["default_unit"] as? JsonPrimitive)?.contentOrNull
            ?.takeIf { it in units }

    val supportsMobileEditing: Boolean
        get() = mutationPinSupported &&
            (valueType in MOBILE_EDITABLE_ATTRIBUTE_TYPES || isMoneyProperty)
}

/** "6 months": a number means little without its unit. */
val CatalogueAttributeValue.displayText: String
    get() = listOfNotNull(attributeDisplayValue(value), unit).joinToString(" ")

/** A current canonical attribute value projected from the complete cached node JSON. */
data class CatalogueAttributeValue(
    val stableKey: String,
    val displayName: String,
    val value: JsonElement,
    /** Server-recorded unit for a numeric value; null when the value is unitless. */
    val unit: String? = null,
)

/** A property change saved on this phone that the server has not seen; no [value] clears it. */
data class AttributeChange(
    val stableKey: String,
    val value: JsonElement?,
    val unit: String? = null,
)

/** The values as they will be once [changes] have synced. */
fun List<CatalogueAttributeValue>.withChanges(
    changes: List<AttributeChange>,
    definitions: List<AttributeDefinition>,
): List<CatalogueAttributeValue> = changes.fold(this) { values, change ->
    val others = values.filterNot { it.stableKey == change.stableKey }
    val value = change.value ?: return@fold others
    val name = definitions.firstOrNull { it.stableKey == change.stableKey }?.displayName
    others +
        CatalogueAttributeValue(change.stableKey, name ?: change.stableKey, value, change.unit)
}

val MOBILE_EDITABLE_ATTRIBUTE_TYPES: Set<String> = setOf(
    "text",
    "number",
    "boolean",
    "enum",
    "date",
    "identifier",
)

const val MAX_MOBILE_ATTRIBUTE_TEXT_LENGTH = 10_000
const val MAX_MOBILE_ATTRIBUTE_IDENTIFIER_LENGTH = 320

/**
 * Returns the exact JSON primitive the API expects, or a local validation message.
 * The server remains authoritative; this merely keeps an offline queue from storing
 * values the known current definition already rejects.
 */
fun parseMobileAttributeInput(definition: AttributeDefinition, raw: String): Result<JsonElement> =
    runCatching {
        require(definition.supportsMobileEditing) {
            t(
                "{name} uses a type this phone can only show.",
                "name" to definition.displayName,
            )
        }
        if (definition.isMoneyProperty) return@runCatching parseMoneyAttributeInput(definition, raw)
        when (definition.valueType) {
            "text" -> JsonPrimitive(normalizedAttributeText(raw, MAX_MOBILE_ATTRIBUTE_TEXT_LENGTH))

            "identifier" -> JsonPrimitive(
                normalizedAttributeText(raw, MAX_MOBILE_ATTRIBUTE_IDENTIFIER_LENGTH),
            )

            "enum" -> {
                val candidate = normalizedAttributeText(raw, MAX_MOBILE_ATTRIBUTE_TEXT_LENGTH)
                val options = definition.valueSchema.stringList("enum")
                require(options.isEmpty() || candidate in options) {
                    t("Choose one of the values offered by Pandary.")
                }
                JsonPrimitive(candidate)
            }

            "number" -> numericAttributeValue(definition, raw)

            "boolean" -> when (raw.trim().lowercase()) {
                "true" -> JsonPrimitive(true)
                "false" -> JsonPrimitive(false)
                else -> throw IllegalArgumentException(t("Choose yes or no."))
            }

            "date" -> JsonPrimitive(
                LocalDate.parse(raw.trim()).toString(),
            )

            else -> error("Unsupported mobile attribute type")
        }
    }

/** The repository repeats this validation before persisting a durable mutation. */
fun validateMobileAttributeValue(
    definition: AttributeDefinition,
    requested: JsonElement,
): Result<JsonElement> = runCatching {
    require(requested !is JsonNull) { t("Clear this property instead.") }
    if (definition.isMoneyProperty) {
        require(definition.supportsMobileEditing) {
            t("Update the server before editing this value.")
        }
        return@runCatching validateMoneyAttributeValue(
            requested,
            allowEstimate = definition.stableKey == "resale_value",
        )
    }
    val primitive = requested as? JsonPrimitive
        ?: throw IllegalArgumentException(t("This property needs one simple value."))
    when (definition.valueType) {
        "boolean" -> {
            require(primitive.booleanOrNull != null) { t("Choose yes or no.") }
            JsonPrimitive(requireNotNull(primitive.booleanOrNull))
        }

        "number" -> numericAttributeValue(definition, primitive.content)

        "date" -> JsonPrimitive(LocalDate.parse(primitive.content).toString())

        "text", "identifier", "enum" -> parseMobileAttributeInput(
            definition,
            primitive.content,
        ).getOrThrow()

        else -> throw IllegalArgumentException(
            t(
                "{name} uses a type this phone can only show.",
                "name" to definition.displayName,
            ),
        )
    }
}

fun attributeDisplayValue(value: JsonElement): String = when (value) {
    JsonNull -> t("Not set")

    is JsonPrimitive -> value.content

    is JsonArray -> value.joinToString(", ") { attributeDisplayValue(it) }

    is JsonObject -> moneyDisplayValue(value) ?: value.entries.joinToString(", ") { (key, item) ->
        "$key: ${attributeDisplayValue(item)}"
    }
}

/**
 * JSON numbers may return from FastAPI/PostgreSQL with an equivalent but shorter
 * decimal spelling (`1.20` becomes `1.2`). Keep strings lexical, but reconcile
 * non-string numeric primitives by value so an acknowledged mutation is not
 * misreported as a conflict after response loss.
 */
fun attributeValuesEquivalent(expected: JsonElement?, actual: JsonElement?): Boolean {
    if (expected == actual) return true
    val expectedPrimitive = expected as? JsonPrimitive ?: return false
    val actualPrimitive = actual as? JsonPrimitive ?: return false
    if (expectedPrimitive.isString || actualPrimitive.isString) return false
    val expectedNumber = expectedPrimitive.content.toBigDecimalOrNull() ?: return false
    val actualNumber = actualPrimitive.content.toBigDecimalOrNull() ?: return false
    return expectedNumber.compareTo(actualNumber) == 0
}

private fun normalizedAttributeText(raw: String, maxLength: Int): String =
    raw.trim().also { value ->
        require(value.isNotEmpty()) { t("Enter a value or clear this property.") }
        require(value.length <= maxLength) { t("This value is too long for this phone to queue.") }
    }

private fun numericAttributeValue(definition: AttributeDefinition, raw: String): JsonPrimitive {
    val parsed = raw.trim().toBigDecimalOrNull()
        ?: throw IllegalArgumentException(t("Enter a valid number."))
    require(parsed.abs() <= MAX_ABSOLUTE_MOBILE_ATTRIBUTE_NUMBER) {
        t("This number is too large for this phone to queue.")
    }
    val integerOnly = definition.valueSchema["integer"]?.jsonPrimitive?.booleanOrNull == true
    require(!integerOnly || parsed.stripTrailingZeros().scale() <= 0) {
        t("This property accepts whole numbers only.")
    }
    definition.valueSchema.decimal("minimum")?.let { minimum ->
        require(parsed >= minimum) {
            t(
                "This value must be at least {minimum}.",
                "minimum" to minimum.stripTrailingZeros(),
            )
        }
    }
    definition.valueSchema.decimal("maximum")?.let { maximum ->
        require(parsed <= maximum) {
            t(
                "This value must be at most {maximum}.",
                "maximum" to maximum.stripTrailingZeros(),
            )
        }
    }
    return if (integerOnly) {
        JsonPrimitive(parsed.longValueExact())
    } else {
        JsonPrimitive(parsed)
    }
}

private fun JsonObject.stringList(name: String): List<String> = (this[name] as? JsonArray)
    ?.mapNotNull { element -> (element as? JsonPrimitive)?.contentOrNull }
    .orEmpty()

private fun JsonObject.decimal(name: String): BigDecimal? = this[name]
    ?.let { element -> (element as? JsonPrimitive)?.contentOrNull }
    ?.toBigDecimalOrNull()

private val MAX_ABSOLUTE_MOBILE_ATTRIBUTE_NUMBER = BigDecimal("1000000000000000")
