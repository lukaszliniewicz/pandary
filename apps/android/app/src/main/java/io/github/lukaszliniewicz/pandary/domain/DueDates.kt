package io.github.lukaszliniewicz.pandary.domain

import io.github.lukaszliniewicz.pandary.text.t
import java.time.DateTimeException
import java.time.LocalDate
import java.time.Period
import java.time.temporal.ChronoUnit
import kotlin.math.abs
import kotlin.math.roundToInt
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.contentOrNull

const val LAST_SERVICED_KEY = "last_serviced"
const val DUE_SOON_DAYS = 60L

private const val WARRANTY_KEY = "warranty_until"
private const val EXPIRY_KEY = "best_before"
private const val SERVICE_INTERVAL_KEY = "service_interval"
private const val PURCHASE_DATE_KEY = "purchase_date"

private val DUE_VALUE_TYPES = mapOf(
    WARRANTY_KEY to "date",
    EXPIRY_KEY to "date",
    SERVICE_INTERVAL_KEY to "number",
    LAST_SERVICED_KEY to "date",
    PURCHASE_DATE_KEY to "date",
    LENT_TO_KEY to "text",
    LENT_ON_KEY to "date",
    DUE_BACK_KEY to "date",
)

/** Beyond this an interval is a slip of the keyboard, and date arithmetic could overflow. */
private const val MAX_INTERVAL = 10_000

enum class DueReason { Warranty, Expiry, Service, Loan }

/** One date on one record that needs attention; [loan] is what is due back, if that is it. */
data class DueDate(
    val entry: CatalogueEntry,
    val reason: DueReason,
    val on: LocalDate,
    val loan: Loan? = null,
)

/** When a record is next serviced; [on] is null while nothing says when the interval starts. */
data class NextService(val on: LocalDate?)

/**
 * The same rules as the server's list, so it is here offline too: an ended warranty is over,
 * while something expired or overdue stays until it is dealt with. [changes] are the property
 * changes still waiting to sync, by record.
 */
fun dueDates(
    entries: List<CatalogueEntry>,
    definitions: List<AttributeDefinition>,
    today: LocalDate,
    changes: Map<String, List<AttributeChange>> = emptyMap(),
): List<DueDate> {
    val last = today.plusDays(DUE_SOON_DAYS)
    val keys = definitions.dueKeys()
    return entries.asSequence()
        .filter { !it.isArchived && !it.isDeleted }
        .flatMap { entry ->
            val values = entry.attributeValues
                .withChanges(changes[entry.id].orEmpty(), definitions)
                .filter { it.stableKey in keys }
            listOfNotNull(
                values.dateOf(WARRANTY_KEY)?.takeIf { it >= today }
                    ?.let { DueDate(entry, DueReason.Warranty, it) },
                values.dateOf(EXPIRY_KEY)?.let { DueDate(entry, DueReason.Expiry, it) },
                nextService(values, definitions)?.on
                    ?.let { DueDate(entry, DueReason.Service, it) },
                loanOf(values, definitions)?.let { loan ->
                    loan.dueBack?.let { DueDate(entry, DueReason.Loan, it, loan) }
                },
            )
        }
        .filter { it.on <= last }
        .sortedWith(compareBy({ it.on }, { it.entry.title }, { it.entry.id }, { it.reason }))
        .toList()
}

/** Null when the record has no service interval. */
fun nextService(
    attributeValues: List<CatalogueAttributeValue>,
    definitions: List<AttributeDefinition>,
): NextService? {
    val keys = definitions.dueKeys()
    val values = attributeValues.filter { it.stableKey in keys }
    val interval = values.firstOrNull { it.stableKey == SERVICE_INTERVAL_KEY } ?: return null
    val amount = (interval.value as? JsonPrimitive)?.contentOrNull?.toIntOrNull()
        ?.takeIf { it in 1..MAX_INTERVAL }
        ?: return null
    val period = when (interval.unit) {
        "days" -> Period.ofDays(amount)
        "weeks" -> Period.ofWeeks(amount)
        "months" -> Period.ofMonths(amount)
        "years" -> Period.ofYears(amount)
        else -> return null
    }
    val start = values.dateOf(LAST_SERVICED_KEY) ?: values.dateOf(PURCHASE_DATE_KEY)
    return NextService(start?.plus(period))
}

/** False when the workspace retired the property a service is recorded in. */
fun canRecordService(definitions: List<AttributeDefinition>): Boolean =
    LAST_SERVICED_KEY in definitions.dueKeys()

/** "3 days ago", "Today", "In 5 weeks". */
fun dueWhen(on: LocalDate, today: LocalDate): String {
    val days = ChronoUnit.DAYS.between(today, on)
    val distance = abs(days)
    if (days == 0L) return t("Today")
    if (days == 1L) return t("Tomorrow")
    val count = when {
        distance < DAYS_AS_DAYS -> distance.toInt()
        distance < DAYS_AS_WEEKS -> (distance / DAYS_PER_WEEK).roundToInt()
        distance < DAYS_AS_MONTHS -> (distance / DAYS_PER_MONTH).roundToInt()
        else -> (distance / DAYS_PER_YEAR).roundToInt()
    }
    val past = days < 0
    return when {
        distance < DAYS_AS_DAYS && past ->
            t("{count, plural, one {# day ago} other {# days ago}}", "count" to count)

        distance < DAYS_AS_DAYS ->
            t("{count, plural, one {In # day} other {In # days}}", "count" to count)

        distance < DAYS_AS_WEEKS && past ->
            t("{count, plural, one {# week ago} other {# weeks ago}}", "count" to count)

        distance < DAYS_AS_WEEKS ->
            t("{count, plural, one {In # week} other {In # weeks}}", "count" to count)

        distance < DAYS_AS_MONTHS && past ->
            t("{count, plural, one {# month ago} other {# months ago}}", "count" to count)

        distance < DAYS_AS_MONTHS ->
            t("{count, plural, one {In # month} other {In # months}}", "count" to count)

        past -> t("{count, plural, one {# year ago} other {# years ago}}", "count" to count)

        else -> t("{count, plural, one {In # year} other {In # years}}", "count" to count)
    }
}

/** The properties still in use with the meaning expected here; a workspace can have its own. */
internal fun List<AttributeDefinition>.dueKeys(): Set<String> =
    filter { it.retiredAt == null && DUE_VALUE_TYPES[it.stableKey] == it.valueType }
        .mapTo(mutableSetOf()) { it.stableKey }

internal fun List<CatalogueAttributeValue>.dateOf(key: String): LocalDate? =
    (firstOrNull { it.stableKey == key }?.value as? JsonPrimitive)?.contentOrNull?.let { text ->
        try {
            LocalDate.parse(text)
        } catch (_: DateTimeException) {
            null
        }
    }

private const val DAYS_AS_DAYS = 14
private const val DAYS_AS_WEEKS = 60
private const val DAYS_AS_MONTHS = 730
private const val DAYS_PER_WEEK = 7.0
private const val DAYS_PER_MONTH = 30.44
private const val DAYS_PER_YEAR = 365.25
