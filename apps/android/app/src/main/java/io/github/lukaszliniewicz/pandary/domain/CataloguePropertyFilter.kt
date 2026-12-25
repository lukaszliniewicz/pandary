package io.github.lukaszliniewicz.pandary.domain

import io.github.lukaszliniewicz.pandary.text.t
import java.math.BigDecimal
import java.time.LocalDate
import java.time.format.DateTimeParseException
import kotlinx.serialization.EncodeDefault
import kotlinx.serialization.ExperimentalSerializationApi
import kotlinx.serialization.KSerializer
import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.SerializationException
import kotlinx.serialization.descriptors.SerialDescriptor
import kotlinx.serialization.encodeToString
import kotlinx.serialization.encoding.Decoder
import kotlinx.serialization.encoding.Encoder
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonDecoder
import kotlinx.serialization.json.JsonEncoder
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.JsonUnquotedLiteral
import kotlinx.serialization.json.booleanOrNull
import kotlinx.serialization.json.contentOrNull

@Serializable
enum class CatalogueFilterOperator(val wireValue: String) {
    @SerialName("eq")
    Equal("eq"),

    @SerialName("contains")
    Contains("contains"),

    @SerialName("gte")
    AtLeast("gte"),

    @SerialName("lte")
    AtMost("lte"),
}

@Serializable
@OptIn(ExperimentalSerializationApi::class)
data class CataloguePropertyFilter(
    val key: String,
    val operator: CatalogueFilterOperator,
    @Serializable(with = CatalogueFilterValueSerializer::class)
    val value: JsonPrimitive,
    @EncodeDefault(EncodeDefault.Mode.NEVER)
    val unit: String? = null,
)

@OptIn(ExperimentalSerializationApi::class)
private object CatalogueFilterValueSerializer : KSerializer<JsonPrimitive> {
    override val descriptor: SerialDescriptor = JsonPrimitive.serializer().descriptor

    override fun serialize(encoder: Encoder, value: JsonPrimitive) {
        val jsonEncoder = encoder as? JsonEncoder
            ?: throw SerializationException("Catalogue filter values require JSON serialization.")
        if (value === JsonNull) {
            throw SerializationException("Property filter values cannot be null.")
        }
        if (value.isString || booleanValue(value) != null) {
            jsonEncoder.encodeJsonElement(value)
            return
        }
        if (jsonNumericValue(value.content) == null) {
            throw SerializationException("Property filter values must be finite JSON primitives.")
        }
        jsonEncoder.encodeJsonElement(JsonUnquotedLiteral(value.content))
    }

    override fun deserialize(decoder: Decoder): JsonPrimitive {
        val jsonDecoder = decoder as? JsonDecoder
            ?: throw SerializationException("Catalogue filter values require JSON deserialization.")
        val element = jsonDecoder.decodeJsonElement()
        val primitive = element as? JsonPrimitive
            ?: throw SerializationException("Property filter values must be JSON primitives.")
        if (primitive === JsonNull) {
            throw SerializationException("Property filter values cannot be null.")
        }
        if (primitive.isString || booleanValue(primitive) != null) return primitive
        if (jsonNumericValue(primitive.content) == null) {
            throw SerializationException("Property filter values must be finite JSON primitives.")
        }
        return primitive
    }
}

fun catalogueFilterUnits(definition: AttributeDefinition): List<String> {
    if (definition.valueType != "number") return emptyList()
    val rawUnits = definition.valueSchema["units"] as? JsonArray ?: return emptyList()
    return rawUnits.mapNotNull { element ->
        (element as? JsonPrimitive)
            ?.takeIf(JsonPrimitive::isString)
            ?.content
            ?.takeIf(String::isNotBlank)
    }.distinct()
}

fun catalogueFilterDefaultUnit(definition: AttributeDefinition): String? {
    if (definition.valueType != "number") return null
    return (definition.valueSchema["default_unit"] as? JsonPrimitive)
        ?.takeIf(JsonPrimitive::isString)
        ?.content
        ?.takeIf(String::isNotBlank)
}

fun catalogueFilterOperators(valueType: String): List<CatalogueFilterOperator> = when (valueType) {
    "text", "identifier", "enum" -> listOf(
        CatalogueFilterOperator.Equal,
        CatalogueFilterOperator.Contains,
    )

    "number", "date" -> listOf(
        CatalogueFilterOperator.Equal,
        CatalogueFilterOperator.AtLeast,
        CatalogueFilterOperator.AtMost,
    )

    "boolean" -> listOf(CatalogueFilterOperator.Equal)

    else -> emptyList()
}

fun parseCatalogueFilterInput(
    definition: AttributeDefinition,
    operator: CatalogueFilterOperator,
    raw: String,
    unit: String? = null,
): Result<CataloguePropertyFilter> = runCatching {
    require(definition.retiredAt == null) { t("This property is no longer active.") }
    require(definition.facetable) { t("This property is not available as a filter.") }
    require(definition.applicableKindKeys.isNotEmpty()) {
        t("This property does not apply to a catalogue kind.")
    }
    require(definition.stableKey.matches(CANONICAL_PROPERTY_KEY)) {
        t("This property has an invalid key.")
    }
    require(operator in catalogueFilterOperators(definition.valueType)) {
        t("This filter operator is not available for this property type.")
    }

    val trimmed = raw.trim()
    val value = when (definition.valueType) {
        "text", "identifier", "enum" -> {
            require(trimmed.isNotEmpty()) { t("Enter a value for this filter.") }
            require(trimmed.codePointLength() <= MAX_FILTER_VALUE_CHARACTERS) {
                t(
                    "Filter values must be {max} characters or fewer.",
                    "max" to MAX_FILTER_VALUE_CHARACTERS,
                )
            }
            JsonPrimitive(trimmed)
        }

        "number" -> {
            val number = finiteNumericValue(trimmed)
                ?: throw IllegalArgumentException(t("Enter a finite number."))
            JsonPrimitive(number)
        }

        "date" -> {
            val date = try {
                LocalDate.parse(trimmed)
            } catch (error: DateTimeParseException) {
                throw IllegalArgumentException(t("Enter a valid ISO date."), error)
            }
            require(date.year in MIN_FILTER_DATE_YEAR..MAX_FILTER_DATE_YEAR) {
                t("Dates must use years 0001 through 9999.")
            }
            require(date.toString() == trimmed) { t("Enter a canonical ISO date (YYYY-MM-DD).") }
            JsonPrimitive(trimmed)
        }

        "boolean" -> when (trimmed) {
            "true" -> JsonPrimitive(true)
            "false" -> JsonPrimitive(false)
            else -> throw IllegalArgumentException(t("Choose true or false."))
        }

        else -> error("Unsupported catalogue filter type")
    }

    val resolvedUnit = if (definition.valueType == "number") {
        resolveCatalogueFilterUnit(definition, unit)
    } else {
        require(unit == null) { t("Only numeric property filters can carry a unit.") }
        null
    }
    CataloguePropertyFilter(definition.stableKey, operator, value, resolvedUnit).also { filter ->
        validateCatalogueFilters(listOf(filter), tag = null).getOrThrow()
    }
}

private fun resolveCatalogueFilterUnit(
    definition: AttributeDefinition,
    requested: String?,
): String? {
    val units = catalogueFilterUnits(definition)
    if (requested != null) {
        require(requested in units) {
            t("This property does not declare the selected unit.")
        }
        return requested
    }
    if (units.isEmpty()) return null
    val defaultUnit = catalogueFilterDefaultUnit(definition)
    if (defaultUnit != null) {
        require(defaultUnit in units) { t("This property's default unit is not declared.") }
        return defaultUnit
    }
    if (units.size == 1) return units.single()
    throw IllegalArgumentException(t("Choose a unit for this property."))
}

fun validateCatalogueFilters(filters: List<CataloguePropertyFilter>, tag: String?): Result<Unit> =
    runCatching {
        require(filters.size <= MAX_CATALOGUE_PROPERTY_FILTERS) {
            t(
                "Use at most {max} property filters.",
                "max" to MAX_CATALOGUE_PROPERTY_FILTERS,
            )
        }
        require(filters.all { filter -> filter.key.matches(CANONICAL_PROPERTY_KEY) }) {
            t("Property filter keys must use canonical lower-case keys.")
        }
        require(
            filters.map { filter ->
                filter.key to filter.operator
            }.distinct().size == filters.size,
        ) {
            t("A property filter cannot repeat the same key and operator.")
        }
        filters.forEach(::validateFilterValue)
        tag?.let(::validateTag)
        require(
            FILTER_JSON.encodeToString(filters).codePointLength() <= MAX_FILTER_JSON_CHARACTERS,
        ) {
            t(
                "Encoded property filters exceed {max} characters.",
                "max" to MAX_FILTER_JSON_CHARACTERS,
            )
        }
    }

fun filterCatalogueEntriesByProperties(
    entries: List<CatalogueEntry>,
    filters: List<CataloguePropertyFilter>,
    tag: String?,
): List<CatalogueEntry> {
    validateCatalogueFilters(filters, tag).getOrThrow()
    if (filters.isEmpty() && tag == null) return entries
    val normalizedTag = tag?.trim()
    return entries.filter { entry ->
        (
            normalizedTag == null || entry.tags.any { candidate ->
                candidate.equals(normalizedTag, ignoreCase = true)
            }
            ) && filters.all { filter ->
            val attribute = entry.attributeValues
                .firstOrNull { candidate -> candidate.stableKey == filter.key }
            val value = attribute?.value as? JsonPrimitive
            value != null && value !== JsonNull && matches(value, filter, attribute.unit)
        }
    }
}

private fun validateFilterValue(filter: CataloguePropertyFilter) {
    val value = filter.value
    require(value !== JsonNull) { t("Property filter values cannot be null.") }
    if (value.isString) {
        val content = value.contentOrNull.orEmpty()
        require(content.isNotBlank()) { t("Property filter text cannot be blank.") }
        require(content.codePointLength() <= MAX_FILTER_VALUE_CHARACTERS) {
            t(
                "Filter values must be {max} characters or fewer.",
                "max" to MAX_FILTER_VALUE_CHARACTERS,
            )
        }
    }
    filter.unit?.let { unit ->
        require(unit.isNotBlank() && unit.length <= MAX_FILTER_UNIT_CHARACTERS) {
            t(
                "Filter units must be nonblank and at most {max} characters.",
                "max" to MAX_FILTER_UNIT_CHARACTERS,
            )
        }
        require(numericValue(value) != null) {
            t("Unit filters require a finite number value.")
        }
    }

    when (filter.operator) {
        CatalogueFilterOperator.Contains -> require(value.isString) {
            t("Contains filters require a string value.")
        }

        CatalogueFilterOperator.AtLeast, CatalogueFilterOperator.AtMost -> {
            val numeric = numericValue(value)
            require(numeric != null || (value.isString && canonicalDate(value.content))) {
                t("Range filters require a finite number or canonical ISO date.")
            }
        }

        CatalogueFilterOperator.Equal -> require(
            value.isString || booleanValue(value) != null || numericValue(value) != null,
        ) {
            t("Equality filters require a string, boolean, or finite number.")
        }
    }
}

private fun validateTag(tag: String) {
    val trimmed = tag.trim()
    require(trimmed.isNotEmpty()) { t("Tag filters cannot be blank.") }
    require(trimmed.codePointLength() <= MAX_FILTER_VALUE_CHARACTERS) {
        t(
            "Tag filters must be {max} characters or fewer.",
            "max" to MAX_FILTER_VALUE_CHARACTERS,
        )
    }
}

private fun matches(
    actual: JsonPrimitive,
    filter: CataloguePropertyFilter,
    actualUnit: String?,
): Boolean {
    val expected = filter.value
    return when (filter.operator) {
        CatalogueFilterOperator.Equal -> when {
            expected.isString ->
                actual.isString &&
                    actual.content.equals(expected.content, ignoreCase = true)

            booleanValue(expected) != null -> booleanValue(actual) == booleanValue(expected)

            else -> unitMatches(actualUnit, filter) && compareNumbers(actual, expected) == 0
        }

        CatalogueFilterOperator.Contains ->
            actual.isString && expected.isString &&
                actual.content.contains(expected.content, ignoreCase = true)

        CatalogueFilterOperator.AtLeast, CatalogueFilterOperator.AtMost -> {
            val comparison = if (expected.isString) {
                if (!actual.isString || !canonicalDate(actual.content)) return false
                actual.content.compareTo(expected.content)
            } else {
                if (!unitMatches(actualUnit, filter)) return false
                compareNumbers(actual, expected) ?: return false
            }
            if (filter.operator == CatalogueFilterOperator.AtLeast) {
                comparison >= 0
            } else {
                comparison <= 0
            }
        }
    }
}

/** A unit filter matches only values recorded in that exact unit; no conversion occurs. */
private fun unitMatches(actualUnit: String?, filter: CataloguePropertyFilter): Boolean =
    filter.unit == null || actualUnit == filter.unit

private fun compareNumbers(actual: JsonPrimitive, expected: JsonPrimitive): Int? {
    val actualNumber = numericValue(actual) ?: return null
    val expectedNumber = numericValue(expected) ?: return null
    return actualNumber.compareTo(expectedNumber)
}

private fun numericValue(value: JsonPrimitive): BigDecimal? =
    if (value.isString || booleanValue(value) != null) {
        null
    } else {
        jsonNumericValue(value.content)
    }

private fun jsonNumericValue(value: String): BigDecimal? {
    if (!STRICT_JSON_NUMBER.matches(value)) return null
    return finiteNumericValue(value)
}

private fun finiteNumericValue(value: String): BigDecimal? {
    val decimal = value.toBigDecimalOrNull() ?: return null
    val usesFloatingPointSyntax = value.any { character -> character in ".eE" }
    if (usesFloatingPointSyntax && value.toDoubleOrNull()?.isFinite() != true) return null
    return decimal
}

private fun booleanValue(value: JsonPrimitive): Boolean? =
    if (value.isString) null else value.booleanOrNull

private fun canonicalDate(value: String): Boolean = try {
    val date = LocalDate.parse(value)
    date.year in MIN_FILTER_DATE_YEAR..MAX_FILTER_DATE_YEAR && date.toString() == value
} catch (error: DateTimeParseException) {
    false
}

private fun String.codePointLength(): Int = codePointCount(0, length)

private val CANONICAL_PROPERTY_KEY = Regex("^[a-z0-9][a-z0-9_-]{0,79}$")
private val STRICT_JSON_NUMBER = Regex("-?(?:0|[1-9][0-9]*)(?:\\.[0-9]+)?(?:[eE][+-]?[0-9]+)?")
private const val MAX_CATALOGUE_PROPERTY_FILTERS = 12
private const val MAX_FILTER_VALUE_CHARACTERS = 200
private const val MAX_FILTER_UNIT_CHARACTERS = 40
private const val MAX_FILTER_JSON_CHARACTERS = 8192
private const val MIN_FILTER_DATE_YEAR = 1
private const val MAX_FILTER_DATE_YEAR = 9999
private val FILTER_JSON = Json
