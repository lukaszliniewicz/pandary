package io.github.lukaszliniewicz.pandary.domain

import java.time.LocalDate
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class LoansTest {
    private val today = LocalDate.of(2026, 12, 23)

    @Test
    fun listsWhoHasWhatByPersonAndDate() {
        val lent = lentRecords(
            listOf(
                entry("tent", value("lent_to", "Tom"), value("lent_on", "2026-12-02")),
                entry("novel", value("lent_to", "anna"), value("lent_on", "2026-11-05")),
                entry("drill", value("lent_to", "Anna"), value("due_back", "2026-12-20")),
                entry("library", value("due_back", "2026-12-30")),
                entry("archived", value("lent_to", "Anna")).copy(isArchived = true),
                entry("home"),
            ),
            definitions,
        )

        assertEquals(listOf("drill", "novel", "tent"), lent.map { it.entry.id })
        assertEquals(Loan("Tom", LocalDate.of(2026, 12, 2)), lent.last().loan)
    }

    @Test
    fun remindsOfAReturnAlsoWithoutABorrower() {
        val dates = dueDates(
            listOf(
                entry("late", value("lent_to", "Anna"), value("due_back", "2026-12-01")),
                entry("library", value("due_back", "2026-12-30")),
                entry("far", value("lent_to", "Tom"), value("due_back", "2027-06-01")),
                entry("open", value("lent_to", "Tom")),
            ),
            definitions,
            today,
        )

        assertEquals(listOf("late", "library"), dates.map { it.entry.id })
        assertTrue(dates.all { it.reason == DueReason.Loan })
        assertEquals("Anna", dates.first().loan?.lentTo)
        assertNull(dates.last().loan?.lentTo)
    }

    @Test
    fun aLoanWaitingToSyncReplacesTheOneBeforeWhole() {
        val drill = entry(
            "drill",
            value("lent_to", "Anna"),
            value("lent_on", "2026-12-01"),
            value("due_back", "2026-12-20"),
        )
        val lentAgain = mapOf("drill" to loanChanges(Loan("Tom", today)))
        val returned = mapOf("drill" to loanChanges(null))

        assertEquals(
            Loan("Tom", today),
            lentRecords(listOf(drill), definitions, lentAgain).single().loan,
        )
        assertTrue(dueDates(listOf(drill), definitions, today, lentAgain).isEmpty())
        assertTrue(lentRecords(listOf(drill), definitions, returned).isEmpty())
    }

    @Test
    fun lendingNeedsThePropertyInUseForThisKind() {
        assertTrue(canLend(definitions, "item"))
        assertFalse(canLend(definitions, "room"))
        assertFalse(canLend(definitions.filterNot { it.stableKey == "lent_to" }, "item"))
        assertFalse(canLend(definitions.map { it.copy(retiredAt = "2026-12-01") }, "item"))
    }

    @Test
    fun whoHasARecordIsNotOfferedAsAPropertyOfItsOwn() {
        fun offered(loan: Loan?) = definitions.withoutLoan("item", loan).map { it.stableKey }

        assertEquals(listOf("due_back"), offered(null))
        assertEquals(listOf("due_back"), offered(Loan(null, dueBack = today)))
        assertEquals(emptyList<String>(), offered(Loan("Anna")))
        val withoutBorrower = definitions.drop(1)
        assertEquals(withoutBorrower, withoutBorrower.withoutLoan("item", null))
        val ownText = listOf(definitions.first(), definition("lent_on", "text"))
        assertEquals(ownText.drop(1), ownText.withoutLoan("item", Loan("Anna")))
        assertEquals(setOf("lent_on", "due_back"), loanDates(definitions, "item"))
        assertEquals(setOf("lent_on"), loanDates(definitions.dropLast(1), "item"))
    }

    private val definitions = listOf(
        definition("lent_to", "text"),
        definition("lent_on", "date"),
        definition("due_back", "date"),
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

    private fun value(key: String, value: String) =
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
