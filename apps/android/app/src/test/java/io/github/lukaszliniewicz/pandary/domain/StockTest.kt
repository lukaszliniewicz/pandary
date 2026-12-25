package io.github.lukaszliniewicz.pandary.domain

import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class StockTest {
    @Test
    fun buysUpToTheMinimumOrWhatWasAskedForIfThatIsMore() {
        assertEquals(2, Stock(quantity = 2, minimum = 4).buy)
        assertEquals(0, Stock(quantity = 4, minimum = 4).buy)
        assertEquals(3, Stock(quantity = 9, minimum = 4, toBuy = 3).buy)
        assertEquals(3, Stock(quantity = 1, minimum = 4, toBuy = 2).buy)
        // Nobody counted it, so there is one.
        assertEquals(1, Stock(minimum = 2).buy)
        // A count of its own asks for nothing.
        assertEquals(0, Stock(quantity = 0).buy)
        assertFalse(Stock(quantity = 0).isKept)
    }

    @Test
    fun countsAddUpStopAtNoneAndTakeWhatWasBoughtOffTheList() {
        val tape = Stock(quantity = 1, minimum = 2, toBuy = 5)
        assertEquals(tape.copy(quantity = 0), tape.counted(listOf(-1, -1)))
        assertEquals(tape.copy(quantity = 3, toBuy = 2), tape.counted(listOf(-1, -1, 3)))
        assertEquals(tape.copy(quantity = 7, toBuy = null), tape.counted(listOf(6)))
        assertEquals(MAX_QUANTITY, tape.counted(listOf(MAX_QUANTITY, MAX_QUANTITY)).quantity)
        assertEquals(tape, tape.counted(emptyList()))
    }

    @Test
    fun listsWhatToBuyFirstWithWhatIsWaitingToSync() {
        val entries = listOf(
            entry("tape", number("quantity", 5), number("minimum_quantity", 2)),
            entry("glue", number("quantity", 1), number("minimum_quantity", 3)),
            entry("counted", number("quantity", 9)),
            entry("archived", number("minimum_quantity", 3)).copy(isArchived = true),
            entry("bulbs"),
        )
        val stocked = stockedRecords(
            entries,
            definitions,
            changes = mapOf("bulbs" to listOf(AttributeChange("to_buy", JsonPrimitive(2)))),
            counts = mapOf("tape" to listOf(-1, -3)),
        )

        assertEquals(listOf("bulbs", "glue", "tape"), stocked.map { it.entry.id })
        assertEquals(listOf(2, 2, 1), stocked.map { it.stock.buy })
        val bought = stockedRecords(entries, definitions, counts = mapOf("glue" to listOf(2)))
        assertEquals(listOf("glue" to 0, "tape" to 0), bought.map { it.entry.id to it.stock.buy })
    }

    @Test
    fun aPropertyThatMeansSomethingElseHereIsLeftAlone() {
        val own = listOf(
            definition("quantity", "number"),
            definition("minimum_quantity", "number").copy(retiredAt = "2026-12-01"),
            definition("to_buy", "text"),
        )
        val values = listOf(
            number("quantity", 2),
            number("minimum_quantity", 4),
            CatalogueAttributeValue("to_buy", "To buy", JsonPrimitive("3")),
        )

        assertEquals(Stock(quantity = 2), stockOf(values, own))
        assertFalse(canStock(own, "item"))
        assertTrue(canStock(definitions, "item"))
        assertFalse(canStock(definitions, "room"))
    }

    @Test
    fun savesOnlyTheNumbersThatChanged() {
        val before = Stock(quantity = null, minimum = 4, toBuy = 3)
        assertEquals(
            mapOf("quantity" to 1, "to_buy" to null),
            stockChanges(before, Stock(quantity = 1, minimum = 4)),
        )
        assertTrue(stockChanges(before, before).isEmpty())
    }

    private val definitions = listOf(
        definition("quantity", "number"),
        definition("minimum_quantity", "number"),
        definition("to_buy", "number"),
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

    private fun number(key: String, value: Int) =
        CatalogueAttributeValue(key, key, JsonPrimitive(value))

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
