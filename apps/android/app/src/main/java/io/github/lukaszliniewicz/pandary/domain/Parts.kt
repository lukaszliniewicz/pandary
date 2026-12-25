package io.github.lukaszliniewicz.pandary.domain

import io.github.lukaszliniewicz.pandary.text.t

private const val PATH_SEPARATOR = " › "

/** Where the record is: its place, or "Part of Sensor, in Living room". */
fun CatalogueEntry.whereText(): String {
    if (!isPart || locationBreadcrumb.isBlank()) return locationBreadcrumb
    val whole = locationBreadcrumb.substringAfterLast(PATH_SEPARATOR)
    val around = locationBreadcrumb.substringBeforeLast(PATH_SEPARATOR, missingDelimiterValue = "")
    return if (around.isEmpty()) {
        t("Part of {whole}", "whole" to whole)
    } else {
        t("Part of {whole}, in {around}", "whole" to whole, "around" to around)
    }
}

/** More than one of the same: a part is one of them, and the rest stay. */
val CatalogueEntry.isLot: Boolean get() = quantityIsCanonical && (quantity ?: 1) > 1

private fun CatalogueEntry.isThingHere(): Boolean =
    source == CatalogueEntrySource.Canonical && isCachedCanonical && hasValidCachedDetail &&
        !isStructural && !isArchived && !isDeleted

/** What is fitted in the record now. */
fun fittedIn(wholeId: String, entries: List<CatalogueEntry>): List<CatalogueEntry> = entries
    .filter { it.parentId == wholeId && it.isPart && !it.isArchived && !it.isDeleted }
    .sortedBy { it.title.lowercase() }

/** The things the record can be fitted into. Its own parts are not among them. */
fun thingsToFitInto(entry: CatalogueEntry, entries: List<CatalogueEntry>): List<CatalogueEntry> {
    val parents = parentsOf(entries)
    return entries.filter { whole ->
        whole.isThingHere() && whole.id != entry.id &&
            !(entry.isPart && whole.id == entry.parentId) &&
            !isDescendantIn(whole.id, entry.id, parents::get)
    }
}

/** What can be fitted in the record: any thing that is not in it yet, and not around it. */
fun thingsThatFit(whole: CatalogueEntry, entries: List<CatalogueEntry>): List<CatalogueEntry> {
    val parents = parentsOf(entries)
    return entries.filter { part ->
        part.isThingHere() && part.id != whole.id &&
            !(part.isPart && part.parentId == whole.id) &&
            !isDescendantIn(whole.id, part.id, parents::get)
    }
}

private fun parentsOf(entries: List<CatalogueEntry>): Map<String, String?> =
    entries.associate { it.id to it.parentId }
