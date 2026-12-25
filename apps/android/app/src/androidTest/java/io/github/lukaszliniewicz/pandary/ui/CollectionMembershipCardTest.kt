package io.github.lukaszliniewicz.pandary.ui

import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.junit4.v2.createComposeRule
import androidx.compose.ui.test.onNodeWithTag
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import androidx.compose.ui.test.performScrollTo
import io.github.lukaszliniewicz.pandary.domain.CatalogueCollection
import io.github.lukaszliniewicz.pandary.domain.CatalogueEntry
import io.github.lukaszliniewicz.pandary.domain.CatalogueEntrySource
import io.github.lukaszliniewicz.pandary.domain.RecordState
import io.github.lukaszliniewicz.pandary.ui.screens.CollectionMembershipCard
import io.github.lukaszliniewicz.pandary.ui.theme.PandaryTheme
import org.junit.Assert.assertEquals
import org.junit.Rule
import org.junit.Test

class CollectionMembershipCardTest {
    @get:Rule
    val compose = createComposeRule()

    @Test
    fun theLastOfManyCollectionsCanBeChosen() {
        var saved: Set<String>? = null
        compose.setContent {
            PandaryTheme {
                CollectionMembershipCard(
                    entry = entry(),
                    availableCollections = (1..40).map { number ->
                        CatalogueCollection("collection-$number", "Collection $number", 1)
                    },
                    onReplace = { saved = it },
                    onUseServer = null,
                    onKeepMine = null,
                )
            }
        }

        compose.onNodeWithTag("catalogue-collections-edit").performClick()
        compose.onNodeWithText("Collection 40").performScrollTo().assertIsDisplayed()
        compose.onNodeWithText("Collection 40").performClick()
        compose.onNodeWithText("Save").performClick()

        compose.runOnIdle { assertEquals(setOf("collection-40"), saved) }
    }

    private fun entry() = CatalogueEntry(
        id = "lamp",
        source = CatalogueEntrySource.Canonical,
        title = "Lamp",
        kindKey = "item",
        kindLabel = "Item",
        state = RecordState.Ready,
        locationBreadcrumb = "Garage",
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
        isCachedCanonical = true,
    )
}
