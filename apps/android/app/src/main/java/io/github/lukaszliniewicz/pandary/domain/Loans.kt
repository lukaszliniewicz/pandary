package io.github.lukaszliniewicz.pandary.domain

import java.time.LocalDate
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.contentOrNull

const val LENT_TO_KEY = "lent_to"
const val LENT_ON_KEY = "lent_on"
const val DUE_BACK_KEY = "due_back"
const val MAX_BORROWER_LENGTH = 320

/** One loan is spread over these, so they are shown and changed together. */
val LOAN_KEYS = setOf(LENT_TO_KEY, LENT_ON_KEY, DUE_BACK_KEY)

/** Who has a record. Without [lentTo] it only has a date to be back by. */
data class Loan(val lentTo: String?, val lentOn: LocalDate? = null, val dueBack: LocalDate? = null)

/** A record somebody else has at the moment. */
data class LentRecord(val entry: CatalogueEntry, val lentTo: String, val loan: Loan)

/** Null when the record is at home. */
fun loanOf(
    attributeValues: List<CatalogueAttributeValue>,
    definitions: List<AttributeDefinition>,
): Loan? {
    val keys = definitions.dueKeys()
    val values = attributeValues.filter { it.stableKey in keys }
    val lentTo = values.firstOrNull { it.stableKey == LENT_TO_KEY }?.value
        .let { it as? JsonPrimitive }?.contentOrNull?.trim()?.takeIf(String::isNotEmpty)
    val dueBack = values.dateOf(DUE_BACK_KEY)
    if (lentTo == null && dueBack == null) return null
    return Loan(lentTo, values.dateOf(LENT_ON_KEY), dueBack)
}

/** False when "Lent to" is retired or not meant for this kind of record. */
fun canLend(definitions: List<AttributeDefinition>, kindKey: String): Boolean =
    LENT_TO_KEY in definitions.filter { it.appliesTo(kindKey) }.dueKeys()

/** The dates of a loan that are in use for this kind of record. */
fun loanDates(definitions: List<AttributeDefinition>, kindKey: String): Set<String> =
    definitions.filter { it.appliesTo(kindKey) }.dueKeys() intersect
        setOf(LENT_ON_KEY, DUE_BACK_KEY)

/**
 * What the property card offers. Who has a record and since when are changed as a loan, so
 * nobody ends up with another person's return date. A return date on its own, for something
 * borrowed, stays an ordinary property.
 */
fun List<AttributeDefinition>.withoutLoan(
    kindKey: String,
    loan: Loan?,
): List<AttributeDefinition> {
    if (!canLend(this, kindKey)) return this
    val hidden = if (loan?.lentTo == null) setOf(LENT_TO_KEY, LENT_ON_KEY) else LOAN_KEYS
    // A key this workspace uses for another type of value is not part of the loan.
    val ofLoan = dueKeys() intersect hidden
    return filterNot { it.stableKey in ofLoan }
}

/** A loan waiting to sync, as the property changes it stands for; null takes the thing back. */
fun loanChanges(loan: Loan?): List<AttributeChange> = listOf(
    AttributeChange(LENT_TO_KEY, loan?.lentTo?.let(::JsonPrimitive)),
    AttributeChange(LENT_ON_KEY, loan?.lentOn?.let { JsonPrimitive(it.toString()) }),
    AttributeChange(DUE_BACK_KEY, loan?.dueBack?.let { JsonPrimitive(it.toString()) }),
)

/** Everything lent out, by person and then by the date it is due back. */
fun lentRecords(
    entries: List<CatalogueEntry>,
    definitions: List<AttributeDefinition>,
    changes: Map<String, List<AttributeChange>> = emptyMap(),
): List<LentRecord> = entries.asSequence()
    .filter { !it.isArchived && !it.isDeleted }
    .mapNotNull { entry ->
        val values = entry.attributeValues.withChanges(changes[entry.id].orEmpty(), definitions)
        val loan = loanOf(values, definitions) ?: return@mapNotNull null
        loan.lentTo?.let { LentRecord(entry, it, loan) }
    }
    .sortedWith(
        compareBy<LentRecord> { it.lentTo.lowercase() }
            .thenBy(nullsLast()) { it.loan.dueBack }
            .thenBy(nullsLast()) { it.loan.lentOn }
            .thenBy { it.entry.title }
            .thenBy { it.entry.id },
    )
    .toList()
