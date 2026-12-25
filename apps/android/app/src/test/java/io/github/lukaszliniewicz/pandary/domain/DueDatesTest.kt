package io.github.lukaszliniewicz.pandary.domain

import java.time.LocalDate
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class DueDatesTest {
    private val today = LocalDate.of(2026, 12, 23)

    @Test
    fun listsWhatIsOverdueAndWhatComesSoonInOrder() {
        val dates = dueDates(
            listOf(
                entry("drill", date("warranty_until", "2027-01-10")),
                entry("old-drill", date("warranty_until", "2026-12-22")),
                entry("last-day", date("warranty_until", "2026-12-23")),
                entry("soup", date("best_before", "2024-05-01")),
                entry("far", date("best_before", "2027-02-22")),
                entry("edge", date("best_before", "2027-02-21")),
                entry("boiler", interval(1, "years"), date("last_serviced", "2025-12-01")),
                entry("archived", date("best_before", "2024-05-01")).copy(isArchived = true),
                entry("plain"),
            ),
            definitions,
            today,
        )

        assertEquals(
            listOf("soup", "boiler", "last-day", "drill", "edge"),
            dates.map { it.entry.id },
        )
        assertEquals(LocalDate.of(2026, 12, 1), dates[1].on)
        assertEquals(DueReason.Service, dates[1].reason)
    }

    @Test
    fun aServiceCountsFromTheLastOneOrElseThePurchase() {
        fun next(vararg values: CatalogueAttributeValue) = nextService(values.toList(), definitions)

        assertNull(next())
        assertEquals(NextService(null), next(interval(6, "months")))
        assertEquals(
            LocalDate.of(2026, 7, 10),
            next(interval(6, "months"), date("purchase_date", "2026-01-10"))?.on,
        )
        assertEquals(
            LocalDate.of(2026, 2, 28),
            next(interval(1, "months"), date("last_serviced", "2026-01-31"))?.on,
        )
        assertNull(next(interval(6, "fortnights")))
        assertNull(next(interval(1_000_000_000, "weeks"), date("last_serviced", "2026-01-31")))
    }

    @Test
    fun leavesOutPropertiesThatWereRetiredOrMeanSomethingElseHere() {
        val entries = listOf(
            entry("soup", date("best_before", "2024-05-01")),
            entry(
                "boiler",
                interval(1, "years"),
                date("purchase_date", "2025-12-30"),
                date("last_serviced", "2020-01-01"),
            ),
        )
        val changed = definitions.mapNotNull {
            when (it.stableKey) {
                "best_before" -> it.copy(valueType = "text")
                "last_serviced" -> null
                else -> it
            }
        }

        assertEquals(
            listOf("boiler" to LocalDate.of(2026, 12, 30)),
            dueDates(entries, changed, today).map { it.entry.id to it.on },
        )
        assertTrue(canRecordService(definitions))
        assertFalse(canRecordService(changed))
    }

    @Test
    fun aServiceRecordedOfflineCountsBeforeItSyncs() {
        val boiler = entry("boiler", interval(1, "years"), date("last_serviced", "2025-12-01"))
        val soup = entry("soup", date("best_before", "2024-05-01"))

        assertEquals(
            emptyList<DueDate>(),
            dueDates(
                listOf(boiler, soup),
                definitions,
                today,
                mapOf(
                    "boiler" to listOf(
                        AttributeChange("last_serviced", JsonPrimitive("2026-12-23")),
                    ),
                    "soup" to listOf(AttributeChange("best_before", null)),
                ),
            ),
        )
    }

    @Test
    fun saysHowFarAwayADateIs() {
        fun at(text: String) = dueWhen(LocalDate.parse(text), today)
        assertEquals("Today", at("2026-12-23"))
        assertEquals("Tomorrow", at("2026-12-24"))
        assertEquals("1 day ago", at("2026-12-22"))
        assertEquals("In 4 weeks", at("2027-01-20"))
        assertEquals("In 6 months", at("2027-06-23"))
        assertEquals("3 years ago", at("2023-12-23"))
    }

    private val definitions = listOf(
        definition("warranty_until", "date"),
        definition("best_before", "date"),
        definition("service_interval", "number"),
        definition("last_serviced", "date"),
        definition("purchase_date", "date"),
    )

    private fun definition(key: String, type: String) = AttributeDefinition(
        id = "definition-$key",
        stableKey = key,
        revision = 1,
        displayName = key,
        valueType = type,
        valueSchema = JsonObject(emptyMap()),
        facetable = true,
        searchable = true,
        displayPriority = 1,
        searchWeight = 1.0,
        applicableKindKeys = listOf("item"),
        isSystem = true,
        retiredAt = null,
        mutationPinSupported = true,
    )

    private fun date(key: String, value: String) =
        CatalogueAttributeValue(key, key, JsonPrimitive(value))

    private fun interval(amount: Int, unit: String) =
        CatalogueAttributeValue("service_interval", "Service every", JsonPrimitive(amount), unit)

    private fun entry(id: String, vararg values: CatalogueAttributeValue) = CatalogueEntry(
        id = id,
        source = CatalogueEntrySource.Canonical,
        title = id,
        kindKey = "item",
        kindLabel = "Item",
        state = RecordState.Ready,
        locationBreadcrumb = "",
        description = null,
        localNote = null,
        quantity = null,
        localPhotoPath = null,
        representativeMediaId = null,
        representativeMediaUrl = null,
        audioPath = null,
        labels = emptyList(),
        tags = emptyList(),
        facts = emptyList(),
        attributeValues = values.toList(),
        searchTerms = emptyList(),
        sortTimestamp = 0,
    )
}
