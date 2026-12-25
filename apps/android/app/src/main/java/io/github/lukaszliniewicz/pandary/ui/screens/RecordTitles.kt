package io.github.lukaszliniewicz.pandary.ui.screens

import io.github.lukaszliniewicz.pandary.domain.CatalogueEntry
import io.github.lukaszliniewicz.pandary.domain.CatalogueTitleSource
import io.github.lukaszliniewicz.pandary.text.t

/** One honest phrase for every placeholder title the phone or the server may produce. */
internal val NOT_NAMED_YET get() = t("Not named yet")

private val placeholderTitles =
    setOf("unclassified photo", "unclassified item", "untitled item")

internal fun isPlaceholderTitle(value: String): Boolean {
    val trimmed = value.trim()
    return trimmed.isEmpty() || trimmed.lowercase() in placeholderTitles
}

/** A capture's title. Until it has a name the phone stores one of these, in English. */
internal fun captureTitle(stored: String): String = when {
    isPlaceholderTitle(stored) -> NOT_NAMED_YET
    stored == "Photo with spoken note" -> t("Photo with spoken note")
    stored == "Photo with written note" -> t("Photo with written note")
    stored == "Spoken note" -> t("Spoken note")
    stored == "Written note" -> t("Written note")
    else -> stored.trim()
}

/** The title to show for a record, with placeholders replaced by [NOT_NAMED_YET]. */
internal fun CatalogueEntry.displayTitle(): String =
    if (titleSource == CatalogueTitleSource.Placeholder || isPlaceholderTitle(title)) {
        NOT_NAMED_YET
    } else {
        captureTitle(title)
    }
