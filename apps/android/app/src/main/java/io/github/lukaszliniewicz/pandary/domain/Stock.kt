package io.github.lukaszliniewicz.pandary.domain

import kotlin.math.floor
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.contentOrNull

const val QUANTITY_KEY = "quantity"
const val MINIMUM_QUANTITY_KEY = "minimum_quantity"
const val TO_BUY_KEY = "to_buy"
const val MAX_QUANTITY = 1_000_000

/** What the stock line shows, so the properties below it need not repeat it. */
val STOCK_KEYS = setOf(MINIMUM_QUANTITY_KEY, TO_BUY_KEY)

/** How many of a thing there are, and how many there should be. */
data class Stock(
    /** Null when nobody counted; then it is one thing. */
    val quantity: Int? = null,
    val minimum: Int? = null,
    /** What a person put on the list, whatever the minimum says. */
    val toBuy: Int? = null,
) {
    val left: Int get() = quantity ?: 1

    /** False for a record that is only counted. */
    val isKept: Boolean get() = minimum != null || toBuy != null

    /** How many to buy now: up to the minimum, or what was asked for if that is more. */
    val buy: Int
        get() = if (isKept) maxOf((minimum ?: 0) - left, toBuy ?: 0, 0) else 0

    /** The stock once [changes] have synced: units added, or used when negative. */
    fun counted(changes: List<Int>): Stock = changes.fold(this) { stock, by ->
        stock.copy(
            quantity = (stock.left.toLong() + by).coerceIn(0L, MAX_QUANTITY.toLong()).toInt(),
            // What was bought no longer has to be.
            toBuy = if (by > 0) stock.toBuy?.minus(by)?.takeIf { it > 0 } else stock.toBuy,
        )
    }
}

/** A record kept in stock or put on the shopping list. */
data class StockedRecord(val entry: CatalogueEntry, val stock: Stock)

/** The stock among confirmed values; [Stock.isKept] says whether there is one. */
fun stockOf(
    attributeValues: List<CatalogueAttributeValue>,
    definitions: List<AttributeDefinition>,
): Stock {
    val keys = definitions.numbersInUse()
    fun number(key: String): Int? = attributeValues
        .firstOrNull { it.stableKey == key && key in keys }
        ?.let { it.value as? JsonPrimitive }?.contentOrNull?.toDoubleOrNull()
        ?.let { floor(it).toInt() }
    return Stock(number(QUANTITY_KEY), number(MINIMUM_QUANTITY_KEY), number(TO_BUY_KEY))
}

/** False when "Keep at least" or the quantity is retired or not meant for this kind of record. */
fun canStock(definitions: List<AttributeDefinition>, kindKey: String): Boolean =
    definitions.filter { it.appliesTo(kindKey) }.numbersInUse()
        .containsAll(setOf(QUANTITY_KEY, MINIMUM_QUANTITY_KEY))

/** The numbers of [next] that differ from [before]; null clears one. */
fun stockChanges(before: Stock, next: Stock): Map<String, Int?> = buildMap {
    if (next.quantity != before.quantity) put(QUANTITY_KEY, next.quantity)
    if (next.minimum != before.minimum) put(MINIMUM_QUANTITY_KEY, next.minimum)
    if (next.toBuy != before.toBuy) put(TO_BUY_KEY, next.toBuy)
}

/**
 * The same rules as the server's list, so it is here offline too: what to buy first, then
 * what there is enough of. [changes] and [counts] are still waiting to sync, by record.
 */
fun stockedRecords(
    entries: List<CatalogueEntry>,
    definitions: List<AttributeDefinition>,
    changes: Map<String, List<AttributeChange>> = emptyMap(),
    counts: Map<String, List<Int>> = emptyMap(),
): List<StockedRecord> = entries.asSequence()
    .filter { !it.isArchived && !it.isDeleted }
    .mapNotNull { entry ->
        val values = entry.attributeValues.withChanges(changes[entry.id].orEmpty(), definitions)
        StockedRecord(entry, stockOf(values, definitions).counted(counts[entry.id].orEmpty()))
            .takeIf { it.stock.isKept }
    }
    .sortedWith(
        compareBy<StockedRecord> { it.stock.buy == 0 }
            .thenBy { it.entry.title.lowercase() }
            .thenBy { it.entry.id },
    )
    .toList()

private fun List<AttributeDefinition>.numbersInUse(): Set<String> =
    filter { it.retiredAt == null && it.valueType == "number" }.mapTo(mutableSetOf()) {
        it.stableKey
    }
