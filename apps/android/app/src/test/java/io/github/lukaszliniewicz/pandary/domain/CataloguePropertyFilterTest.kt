package io.github.lukaszliniewicz.pandary.domain

import java.math.BigDecimal
import java.time.format.DateTimeParseException
import kotlinx.serialization.ExperimentalSerializationApi
import kotlinx.serialization.SerializationException
import kotlinx.serialization.decodeFromString
import kotlinx.serialization.encodeToString
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.JsonUnquotedLiteral
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class CataloguePropertyFilterTest {
    @Test
    fun exposesOperatorsAndPreservesTypedInput() {
        assertEquals(
            listOf(CatalogueFilterOperator.Equal, CatalogueFilterOperator.Contains),
            catalogueFilterOperators("text"),
        )
        assertEquals(
            listOf(
                CatalogueFilterOperator.Equal,
                CatalogueFilterOperator.AtLeast,
                CatalogueFilterOperator.AtMost,
            ),
            catalogueFilterOperators("number"),
        )
        assertEquals(listOf(CatalogueFilterOperator.Equal), catalogueFilterOperators("boolean"))
        assertTrue(catalogueFilterOperators("unknown").isEmpty())

        assertEquals("eq", CatalogueFilterOperator.Equal.wireValue)
        assertEquals("contains", CatalogueFilterOperator.Contains.wireValue)
        assertEquals("gte", CatalogueFilterOperator.AtLeast.wireValue)
        assertEquals("lte", CatalogueFilterOperator.AtMost.wireValue)

        val text = parseCatalogueFilterInput(
            definition("text"),
            CatalogueFilterOperator.Contains,
            "  Steel  ",
        ).getOrThrow()
        assertTrue(text.value.isString)
        assertEquals("Steel", text.value.content)

        val number = parseCatalogueFilterInput(
            definition("number"),
            CatalogueFilterOperator.AtLeast,
            "12.50",
        ).getOrThrow()
        assertFalse(number.value.isString)
        assertEquals(BigDecimal("12.50"), number.value.content.toBigDecimal())

        val date = parseCatalogueFilterInput(
            definition("date"),
            CatalogueFilterOperator.Equal,
            "2026-10-07",
        ).getOrThrow()
        assertTrue(date.value.isString)

        val boolean = parseCatalogueFilterInput(
            definition("boolean"),
            CatalogueFilterOperator.Equal,
            "false",
        ).getOrThrow()
        assertFalse(boolean.value.isString)
        assertEquals("false", boolean.value.content)
    }

    @Test
    fun validatesActiveFacetableApplicableDefinitionsWithoutMutationPinsOrSchemaBounds() {
        val unpinned = definition("number").copy(
            mutationPinSupported = false,
            valueSchema = JsonObject(mapOf("minimum" to JsonPrimitive(100))),
        )
        assertEquals(
            BigDecimal("2"),
            parseCatalogueFilterInput(unpinned, CatalogueFilterOperator.Equal, "2")
                .getOrThrow().value.content.toBigDecimal(),
        )
        assertTrue(
            parseCatalogueFilterInput(
                unpinned.copy(retiredAt = "2026-01-01T00:00:00Z"),
                CatalogueFilterOperator.Equal,
                "2",
            ).isFailure,
        )
        assertTrue(
            parseCatalogueFilterInput(
                unpinned.copy(facetable = false),
                CatalogueFilterOperator.Equal,
                "2",
            ).isFailure,
        )
        assertTrue(
            parseCatalogueFilterInput(
                unpinned.copy(applicableKindKeys = emptyList()),
                CatalogueFilterOperator.Equal,
                "2",
            ).isFailure,
        )
        assertTrue(
            parseCatalogueFilterInput(
                definition("text"),
                CatalogueFilterOperator.AtLeast,
                "abc",
            ).isFailure,
        )
        assertEquals(
            "legacy-option",
            parseCatalogueFilterInput(
                definition("enum", schema = JsonObject(emptyMap())),
                CatalogueFilterOperator.Equal,
                "legacy-option",
            ).getOrThrow().value.content,
        )
    }

    @Test
    fun rejectsInvalidDatesBooleansNumbersAndTextBounds() {
        val invalidDate = parseCatalogueFilterInput(
            definition("date"),
            CatalogueFilterOperator.Equal,
            "2026-2-07",
        )
        assertTrue(invalidDate.isFailure)
        val dateError = requireNotNull(invalidDate.exceptionOrNull())
        assertTrue(dateError is IllegalArgumentException)
        assertTrue(dateError.cause is DateTimeParseException)

        assertTrue(
            parseCatalogueFilterInput(
                definition("boolean"),
                CatalogueFilterOperator.Equal,
                "TRUE",
            ).isFailure,
        )
        assertTrue(
            parseCatalogueFilterInput(
                definition("number"),
                CatalogueFilterOperator.Equal,
                "NaN",
            ).isFailure,
        )
        assertTrue(
            parseCatalogueFilterInput(
                definition("number"),
                CatalogueFilterOperator.Equal,
                "1e999",
            ).isFailure,
        )
        assertEquals(
            BigDecimal("1.25e3"),
            parseCatalogueFilterInput(
                definition("number"),
                CatalogueFilterOperator.Equal,
                "1.25e3",
            ).getOrThrow().value.content.toBigDecimal(),
        )
        assertEquals(
            BigDecimal("9".repeat(400)),
            parseCatalogueFilterInput(
                definition("number"),
                CatalogueFilterOperator.Equal,
                "9".repeat(400),
            ).getOrThrow().value.content.toBigDecimal(),
        )
        assertTrue(
            parseCatalogueFilterInput(
                definition("text"),
                CatalogueFilterOperator.Equal,
                " ".repeat(201),
            ).isFailure,
        )
    }

    @Test
    fun numericInputNormalizesCommonNotationBeforeStrictJsonEncoding() {
        for ((input, canonical) in listOf(".5" to "0.5", "+1" to "1", "001" to "1")) {
            val parsed = parseCatalogueFilterInput(
                definition("number"),
                CatalogueFilterOperator.Equal,
                input,
            ).getOrThrow()
            assertEquals(canonical, parsed.value.content)
            assertTrue(Json.encodeToString(parsed).contains("\"value\":$canonical"))
        }
    }

    @Test
    fun roundTripsLargeIntegerAndFiniteExponentTokensWithoutQuotingOrRounding() {
        val positiveInteger = "9".repeat(400)
        val negativeInteger = "-" + "8".repeat(400)
        val filters = listOf(
            filter(key = "positive", value = JsonPrimitive(BigDecimal(positiveInteger))),
            filter(key = "negative", value = JsonPrimitive(BigDecimal(negativeInteger))),
            filter(key = "exponent", value = JsonPrimitive(BigDecimal("1.25e3"))),
            filter(key = "text", value = JsonPrimitive("steel")),
            filter(key = "enabled", value = JsonPrimitive(false)),
        )

        val encoded = Json.encodeToString(filters)
        assertTrue(encoded.contains("\"value\":$positiveInteger"))
        assertTrue(encoded.contains("\"value\":$negativeInteger"))
        assertTrue(encoded.contains("\"value\":1.25E+3"))
        assertTrue(encoded.contains("\"value\":\"steel\""))
        assertTrue(encoded.contains("\"value\":false"))

        val decoded = Json.decodeFromString<List<CataloguePropertyFilter>>(encoded)
        assertEquals(
            listOf(positiveInteger, negativeInteger, "1.25E+3", "steel", "false"),
            decoded.map {
                it.value.content
            },
        )
        assertTrue(decoded.take(3).none { it.value.isString })
        assertTrue(decoded[3].value.isString)
        assertFalse(decoded[4].value.isString)
    }

    @Test
    @OptIn(ExperimentalSerializationApi::class)
    fun rejectsInvalidRawLiteralAndNullObjectOrNonFiniteFilterValues() {
        val malformedLiteral = filter(value = JsonUnquotedLiteral("01"))
        assertTrue(
            runCatching { Json.encodeToString(malformedLiteral) }
                .exceptionOrNull() is SerializationException,
        )

        listOf(
            """{"key":"material","operator":"eq","value":null}""",
            """{"key":"material","operator":"eq","value":{}}""",
            """{"key":"material","operator":"eq","value":1e999}""",
        ).forEach { encoded ->
            assertTrue(
                runCatching { Json.decodeFromString<CataloguePropertyFilter>(encoded) }
                    .exceptionOrNull() is SerializationException,
            )
        }
    }

    @Test
    fun rejectsDatesOutsidePythonSupportedYearRange() {
        listOf("0000-01-01", "+10000-01-01").forEach { unsupportedYear ->
            assertTrue(
                parseCatalogueFilterInput(
                    definition("date"),
                    CatalogueFilterOperator.Equal,
                    unsupportedYear,
                ).isFailure,
            )
        }
        listOf("0001-01-01", "9999-12-31").forEach { supportedYear ->
            assertTrue(
                parseCatalogueFilterInput(
                    definition("date"),
                    CatalogueFilterOperator.Equal,
                    supportedYear,
                ).isSuccess,
            )
        }
        assertTrue(
            validateCatalogueFilters(
                listOf(
                    filter(
                        value = JsonPrimitive("0000-01-01"),
                        operator = CatalogueFilterOperator.AtLeast,
                    ),
                ),
                null,
            ).isFailure,
        )
    }

    @Test
    fun validatesKeysCountDuplicatesStringsTagsAndEncodedJsonSize() {
        assertTrue(validateCatalogueFilters(listOf(filter(key = "Upper")), null).isFailure)
        assertTrue(validateCatalogueFilters(listOf(filter(key = "-bad")), null).isFailure)
        assertTrue(validateCatalogueFilters(listOf(filter(key = "k".repeat(81))), null).isFailure)
        assertTrue(
            validateCatalogueFilters(
                (1..13).map { index -> filter(key = "key_$index") },
                null,
            ).isFailure,
        )
        assertTrue(
            validateCatalogueFilters(
                listOf(filter(key = "material"), filter(key = "material")),
                null,
            ).isFailure,
        )
        assertTrue(
            validateCatalogueFilters(
                listOf(filter(value = JsonPrimitive(" "))),
                null,
            ).isFailure,
        )
        assertTrue(
            validateCatalogueFilters(
                listOf(filter(value = JsonNull)),
                null,
            ).isFailure,
        )
        assertTrue(
            validateCatalogueFilters(
                listOf(filter(value = JsonPrimitive("v".repeat(201)))),
                null,
            ).isFailure,
        )
        assertTrue(validateCatalogueFilters(emptyList(), "  ").isFailure)
        assertTrue(validateCatalogueFilters(emptyList(), "x".repeat(201)).isFailure)
        assertTrue(
            validateCatalogueFilters(
                listOf(filter(value = JsonPrimitive(BigDecimal("1e999")))),
                null,
            ).isFailure,
        )
        assertTrue(
            validateCatalogueFilters(
                listOf(filter(value = JsonPrimitive(BigDecimal("9".repeat(400))))),
                null,
            ).isSuccess,
        )

        val oversizedNumber = JsonPrimitive(BigDecimal("9".repeat(8_200)))
        assertTrue(
            validateCatalogueFilters(
                listOf(filter(value = oversizedNumber)),
                null,
            ).isFailure,
        )
    }

    @Test
    fun validatesRangeAndBooleanWireTypes() {
        assertTrue(
            validateCatalogueFilters(
                listOf(
                    filter(operator = CatalogueFilterOperator.Contains, value = JsonPrimitive(3)),
                ),
                null,
            ).isFailure,
        )
        assertTrue(
            validateCatalogueFilters(
                listOf(
                    filter(operator = CatalogueFilterOperator.AtLeast, value = JsonPrimitive(true)),
                ),
                null,
            ).isFailure,
        )
        assertTrue(
            validateCatalogueFilters(
                listOf(filter(value = JsonPrimitive(Double.POSITIVE_INFINITY))),
                null,
            ).isFailure,
        )
        assertTrue(
            validateCatalogueFilters(
                listOf(
                    filter(
                        value = JsonPrimitive("not-a-date"),
                        operator = CatalogueFilterOperator.AtMost,
                    ),
                ),
                null,
            ).isFailure,
        )
    }

    @Test
    fun countsUnicodeCodePointsForValuesTagsAndEncodedJson() {
        val fullLengthText = "ą".repeat(199) + "😀"
        assertEquals(200, fullLengthText.codePointCount(0, fullLengthText.length))
        assertTrue(
            parseCatalogueFilterInput(
                definition("text"),
                CatalogueFilterOperator.Equal,
                fullLengthText,
            ).isSuccess,
        )
        assertTrue(
            validateCatalogueFilters(emptyList(), "😀".repeat(200)).isSuccess,
        )
        assertTrue(
            validateCatalogueFilters(
                listOf(filter(value = JsonPrimitive("ą😀".repeat(100)))),
                null,
            ).isSuccess,
        )

        fun encodedLength(numberDigits: Int): Int {
            val filters = listOf(
                filter("unicode", value = JsonPrimitive("ą😀".repeat(100))),
                filter("payload", value = JsonPrimitive(BigDecimal("9".repeat(numberDigits)))),
            )
            val encoded = Json.encodeToString(filters)
            return encoded.codePointCount(0, encoded.length)
        }

        var low = 1
        var high = MAX_FILTER_JSON_CHARACTERS_FOR_TEST
        while (low < high) {
            val middle = (low + high + 1) / 2
            if (encodedLength(middle) <= MAX_FILTER_JSON_CHARACTERS_FOR_TEST) {
                low = middle
            } else {
                high = middle - 1
            }
        }
        val withinLimit = listOf(
            filter("unicode", value = JsonPrimitive("ą😀".repeat(100))),
            filter("payload", value = JsonPrimitive(BigDecimal("9".repeat(low)))),
        )
        val atLimit = Json.encodeToString(withinLimit)
        assertEquals(
            MAX_FILTER_JSON_CHARACTERS_FOR_TEST,
            atLimit.codePointCount(0, atLimit.length),
        )
        assertTrue(validateCatalogueFilters(withinLimit, null).isSuccess)

        val overLimit = listOf(
            filter("unicode", value = JsonPrimitive("ą😀".repeat(100))),
            filter("payload", value = JsonPrimitive(BigDecimal("9".repeat(low + 1)))),
        )
        assertTrue(validateCatalogueFilters(overLimit, null).isFailure)
    }

    @Test
    fun offlineMatchingUsesOnlyCanonicalTypedValuesAndAndsFilters() {
        val accepted = entry(
            "accepted",
            listOf(
                CatalogueAttributeValue("material", "Material", JsonPrimitive("Steel alloy")),
                CatalogueAttributeValue("weight", "Weight", JsonPrimitive(12.5)),
                CatalogueAttributeValue("received", "Received", JsonPrimitive("2026-10-07")),
                CatalogueAttributeValue("available", "Available", JsonPrimitive(false)),
            ),
            tags = listOf("Workshop"),
        )
        val wrongType = entry(
            "wrong-type",
            listOf(CatalogueAttributeValue("weight", "Weight", JsonPrimitive("12.5"))),
            tags = listOf("Workshop"),
        )
        val missing = entry("missing", emptyList(), title = "Steel alloy")
        val filters = listOf(
            filter(
                "material",
                value = JsonPrimitive("steel"),
                operator = CatalogueFilterOperator.Contains,
            ),
            filter("weight", value = JsonPrimitive(12), operator = CatalogueFilterOperator.AtLeast),
            filter(
                "received",
                value = JsonPrimitive("2026-01-01"),
                operator = CatalogueFilterOperator.AtLeast,
            ),
            filter("available", value = JsonPrimitive(false)),
        )

        assertEquals(
            listOf("accepted"),
            filterCatalogueEntriesByProperties(
                listOf(accepted, wrongType, missing),
                filters,
                tag = " workshop ",
            ).map(CatalogueEntry::id),
        )
        assertEquals(
            listOf("accepted"),
            filterCatalogueEntriesByProperties(
                listOf(accepted, wrongType, missing),
                listOf(filter("weight", value = JsonPrimitive(12.5))),
                tag = null,
            ).map(CatalogueEntry::id),
        )
        assertTrue(
            filterCatalogueEntriesByProperties(
                listOf(missing),
                listOf(filter("material", value = JsonPrimitive("steel"))),
                tag = null,
            ).isEmpty(),
        )
    }

    @Test
    fun numericFiltersResolveAndKeepTheirUnitWithoutConvertingValues() {
        val capacity = definition(
            "number",
            JsonObject(
                mapOf(
                    "units" to JsonArray(
                        listOf(JsonPrimitive("GB"), JsonPrimitive("TB")),
                    ),
                    "default_unit" to JsonPrimitive("GB"),
                ),
            ),
        ).copy(stableKey = "capacity")
        val defaulted = parseCatalogueFilterInput(
            capacity,
            CatalogueFilterOperator.Equal,
            "1",
        ).getOrThrow()
        assertEquals("GB", defaulted.unit)
        val explicit = parseCatalogueFilterInput(
            capacity,
            CatalogueFilterOperator.AtLeast,
            "1",
            unit = "TB",
        ).getOrThrow()
        assertEquals("TB", explicit.unit)
        assertEquals(listOf("GB", "TB"), catalogueFilterUnits(capacity))
        assertEquals("GB", catalogueFilterDefaultUnit(capacity))

        val ambiguous = definition(
            "number",
            JsonObject(
                mapOf(
                    "units" to JsonArray(
                        listOf(JsonPrimitive("GB"), JsonPrimitive("TB")),
                    ),
                ),
            ),
        )
        assertTrue(
            parseCatalogueFilterInput(ambiguous, CatalogueFilterOperator.Equal, "1").isFailure,
        )
        val soleUnit = definition(
            "number",
            JsonObject(mapOf("units" to JsonArray(listOf(JsonPrimitive("kg"))))),
        )
        assertEquals(
            "kg",
            parseCatalogueFilterInput(soleUnit, CatalogueFilterOperator.Equal, "1")
                .getOrThrow().unit,
        )
        assertTrue(
            parseCatalogueFilterInput(
                capacity,
                CatalogueFilterOperator.Equal,
                "1",
                unit = "MiB",
            ).isFailure,
        )
        assertTrue(
            parseCatalogueFilterInput(
                definition("text"),
                CatalogueFilterOperator.Equal,
                "steel",
                unit = "GB",
            ).isFailure,
        )

        val encoded = Json.encodeToString(explicit)
        assertTrue(encoded.contains("\"unit\":\"TB\""))
        val unitless = parseCatalogueFilterInput(
            definition("number"),
            CatalogueFilterOperator.Equal,
            "1",
        ).getOrThrow()
        assertNull(unitless.unit)
        assertFalse(Json.encodeToString(unitless).contains("\"unit\""))
        assertTrue(
            validateCatalogueFilters(
                listOf(
                    CataloguePropertyFilter(
                        "capacity",
                        CatalogueFilterOperator.Equal,
                        JsonPrimitive(1),
                        unit = " ",
                    ),
                ),
                null,
            ).isFailure,
        )

        val entries = listOf(
            entry(
                "gb",
                listOf(
                    CatalogueAttributeValue(
                        "capacity",
                        "Capacity",
                        JsonPrimitive(1),
                        unit = "GB",
                    ),
                ),
            ),
            entry(
                "tb",
                listOf(
                    CatalogueAttributeValue(
                        "capacity",
                        "Capacity",
                        JsonPrimitive(1),
                        unit = "TB",
                    ),
                ),
            ),
            entry(
                "legacy",
                listOf(CatalogueAttributeValue("capacity", "Capacity", JsonPrimitive(1))),
            ),
        )
        assertEquals(
            listOf("gb"),
            filterCatalogueEntriesByProperties(entries, listOf(defaulted), tag = null)
                .map(CatalogueEntry::id),
        )
        assertEquals(
            listOf("tb"),
            filterCatalogueEntriesByProperties(entries, listOf(explicit), tag = null)
                .map(CatalogueEntry::id),
        )
    }

    private fun definition(type: String, schema: JsonObject = JsonObject(emptyMap())) =
        AttributeDefinition(
            id = "definition-$type",
            stableKey = "property-$type",
            revision = 1,
            displayName = "Property $type",
            valueType = type,
            valueSchema = schema,
            facetable = true,
            searchable = true,
            displayPriority = 0,
            searchWeight = 1.0,
            applicableKindKeys = listOf("item"),
            isSystem = false,
            retiredAt = null,
            mutationPinSupported = true,
        )

    private fun filter(
        key: String = "material",
        operator: CatalogueFilterOperator = CatalogueFilterOperator.Equal,
        value: JsonPrimitive = JsonPrimitive("steel"),
    ) = CataloguePropertyFilter(key, operator, value)

    private fun entry(
        id: String,
        attributeValues: List<CatalogueAttributeValue>,
        title: String = "Unrelated title",
        tags: List<String> = emptyList(),
    ) = CatalogueEntry(
        id = id,
        source = CatalogueEntrySource.Canonical,
        title = title,
        kindKey = "item",
        kindLabel = "Item",
        state = RecordState.Ready,
        locationBreadcrumb = "Home",
        description = null,
        localNote = null,
        quantity = null,
        localPhotoPath = null,
        representativeMediaId = null,
        representativeMediaUrl = null,
        audioPath = null,
        labels = emptyList(),
        tags = tags,
        facts = listOf(CatalogueFact("material", "Material", "Steel alloy")),
        attributeValues = attributeValues,
        searchTerms = emptyList(),
        sortTimestamp = 0,
    )

    private companion object {
        const val MAX_FILTER_JSON_CHARACTERS_FOR_TEST = 8192
    }
}
