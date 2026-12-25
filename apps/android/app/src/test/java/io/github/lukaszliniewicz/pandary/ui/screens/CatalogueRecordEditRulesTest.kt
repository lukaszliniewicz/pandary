package io.github.lukaszliniewicz.pandary.ui.screens

import io.github.lukaszliniewicz.pandary.domain.CatalogueEntry
import io.github.lukaszliniewicz.pandary.domain.CatalogueEntrySource
import io.github.lukaszliniewicz.pandary.domain.CatalogueTitleSource
import io.github.lukaszliniewicz.pandary.domain.RecordState
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class CatalogueRecordEditRulesTest {
    @Test
    fun anEditStartsFromTheVisibleNameButNeverFromThePlaceholder() {
        assertEquals("Blue box", entry("Blue box", CatalogueTitleSource.Accepted).editableName())
        assertEquals(
            "Cable zip bag",
            entry("Cable zip bag", CatalogueTitleSource.Suggested).editableName(),
        )
        assertEquals("", entry("Untitled item", CatalogueTitleSource.Placeholder).editableName())
    }

    @Test
    fun savingASuggestedNameUnchangedAdoptsIt() {
        val accepted = entry("Blue box", CatalogueTitleSource.Accepted)
        assertFalse(accepted.nameEditChangesRecord("Blue box"))
        assertTrue(accepted.nameEditChangesRecord("Green box"))

        val suggested = entry("Cable zip bag", CatalogueTitleSource.Suggested)
        assertTrue(suggested.nameEditChangesRecord("Cable zip bag"))
        assertTrue(suggested.nameEditChangesRecord("Cable bag"))

        assertTrue(
            entry("Untitled item", CatalogueTitleSource.Placeholder)
                .nameEditChangesRecord("Cable bag"),
        )
    }

    private fun entry(title: String, titleSource: CatalogueTitleSource) = CatalogueEntry(
        id = "bag",
        source = CatalogueEntrySource.Canonical,
        title = title,
        titleSource = titleSource,
        kindKey = "item",
        kindLabel = "Item",
        state = RecordState.Ready,
        locationBreadcrumb = "House › Electronics 1",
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
        searchTerms = emptyList(),
        sortTimestamp = 0,
    )
}
