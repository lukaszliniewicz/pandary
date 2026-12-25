package io.github.lukaszliniewicz.pandary.ui.screens

import io.github.lukaszliniewicz.pandary.domain.AttributeDefinition
import io.github.lukaszliniewicz.pandary.domain.CatalogueCategoryAssignment
import io.github.lukaszliniewicz.pandary.domain.CatalogueDocument
import io.github.lukaszliniewicz.pandary.domain.CatalogueEntry
import io.github.lukaszliniewicz.pandary.domain.CatalogueEntrySource
import io.github.lukaszliniewicz.pandary.domain.CatalogueEvidenceImage
import io.github.lukaszliniewicz.pandary.domain.CatalogueFact
import io.github.lukaszliniewicz.pandary.domain.CatalogueSuggestion
import io.github.lukaszliniewicz.pandary.domain.CatalogueTitleSource
import io.github.lukaszliniewicz.pandary.domain.RecordState
import io.github.lukaszliniewicz.pandary.sync.ReviewDecisionRequest
import io.github.lukaszliniewicz.pandary.ui.newSuggestionDecisionOperationId
import kotlinx.serialization.json.JsonObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class CatalogueRecordDetailsTest {
    private fun suggestion(
        key: String,
        value: String,
        confidence: Double? = 0.95,
        state: String? = "proposed",
        id: String? = "00000000-0000-0000-0000-0000000000${key.length.toString().padStart(2, '0')}",
        subject: String? = "attribute",
    ) = CatalogueSuggestion(
        key = key,
        label = key.replaceFirstChar { it.titlecase() },
        value = value,
        source = "model",
        confidence = confidence,
        reviewState = state,
        proposalId = id,
        subjectType = subject,
    )

    @Test
    fun detailsListTheFixedValuesInOrderAndKeepConfirmedBeforeSuggested() {
        val record = entry(
            facts = listOf(CatalogueFact("brand", "Brand", "TASI")),
            suggestions = listOf(
                suggestion("colour", "red and black"),
                suggestion("brand", "Tasi Corp"),
                suggestion("model", "TA601C"),
            ),
        )

        val rows = recordDetails(record).rows

        assertEquals(
            listOf("Brand" to true, "Brand" to false, "Model" to false, "Colour" to false),
            rows.map { it.label to it.isConfirmed },
        )
        assertEquals(setOf("brand"), recordDetails(record).confirmedKeys)
        assertEquals("TASI", rows[0].value)
        assertEquals("Tasi Corp", rows[1].value)
    }

    @Test
    fun aSuggestionEqualToTheConfirmedValueIsNotRepeated() {
        val record = entry(
            facts = listOf(CatalogueFact("colour", "Colour", "red")),
            suggestions = listOf(suggestion("colour", "red")),
        )

        assertEquals(listOf(true), recordDetails(record).rows.map { it.isConfirmed })
    }

    @Test
    fun titleAndSearchDescriptionAreHiddenAndTextOnTheItemIsSeparate() {
        val record = entry(
            suggestions = listOf(
                suggestion("title", "Name", subject = "field"),
                suggestion("search_description", "For search", subject = "field"),
                suggestion("ocr_text", "TASI TA601C", subject = "field"),
                suggestion("description", "A thermometer", subject = "field"),
            ),
        )

        val details = recordDetails(record)

        assertEquals(listOf("Description"), details.rows.map { it.label })
        assertEquals("TASI TA601C", details.textOnItem?.value)
        assertFalse(details.textOnItem!!.isConfirmed)
        // "Accept all" still covers the ones the page does not show, or the record would
        // stay unconfirmed on the server.
        assertEquals(4, details.decidable.size)
    }

    @Test
    fun categoriesAndDescriptionComeFromTheirOwnSources() {
        val record = entry(
            description = "Handheld thermometer",
            categories = listOf(
                CatalogueCategoryAssignment(
                    categoryId = "c",
                    stableKey = "tools",
                    displayName = "Tools",
                    fullPath = listOf("Hardware", "Tools"),
                    isCanonical = true,
                ),
            ),
        )

        val rows = recordDetails(record).rows

        assertEquals(listOf("Category", "Description"), rows.map { it.label })
        assertEquals("Hardware › Tools", rows[0].value)
        assertEquals("Handheld thermometer", rows[1].value)
    }

    @Test
    fun otherSuggestionsKeepTheirOwnLabelAfterTheFixedOnes() {
        val record = entry(
            suggestions = listOf(
                suggestion("material", "steel"),
                suggestion("brand", "TASI"),
            ),
        )

        assertEquals(listOf("Brand", "Material"), recordDetails(record).rows.map { it.label })
    }

    @Test
    fun confidenceIsOnlyMentionedBelowEightyPercent() {
        assertNull(suggestionConfidenceLabel(0.99))
        assertNull(suggestionConfidenceLabel(0.8))
        assertNull(suggestionConfidenceLabel(null))
        assertEquals("62% sure", suggestionConfidenceLabel(0.62))
    }

    @Test
    fun onlyProposedValuesWithAnIdentityCanBeDecidedOnThePhone() {
        val record = entry(
            suggestions = listOf(
                suggestion("brand", "A"),
                suggestion("model", "B", state = "needs_review"),
                suggestion("colour", "C", id = null),
                suggestion("material", "D", subject = null),
            ),
        )

        val decidable = recordDetails(record).decidable

        assertEquals(listOf("brand"), decidable.map { it.key })
        assertEquals(
            listOf(ReviewDecisionRequest(decidable[0].proposalId!!, "attribute", "reject")),
            suggestionDecisions(decidable, "reject"),
        )
    }

    @Test
    fun everyTapGetsItsOwnOperationId() {
        val first = newSuggestionDecisionOperationId()
        val second = newSuggestionDecisionOperationId()

        assertNotEquals(first, second)
        assertEquals(first, java.util.UUID.fromString(first).toString())
    }

    @Test
    fun acceptAllSendsEachProposalOnceEvenWhenSeveralRowsShareIt() {
        val binding = "00000000-0000-0000-0000-0000000000c1"
        val record = entry(
            suggestions = listOf(
                suggestion("book_title", "A book", id = binding, subject = "book_binding"),
                suggestion("book_subtitle", "Sub", id = binding, subject = "book_binding"),
                suggestion("book_work_title", "Work", id = binding, subject = "book_binding"),
                suggestion("brand", "A"),
            ),
        )

        val decidable = recordDetails(record).decidable

        assertEquals(listOf("book_title", "brand"), decidable.map { it.key })
        assertEquals(
            listOf(binding, "00000000-0000-0000-0000-000000000005"),
            suggestionDecisions(record.suggestions, "accept").map { it.proposalId },
        )
    }

    @Test
    fun placeholderTitlesReadAsNotNamedYet() {
        assertEquals(
            "Not named yet",
            recordDisplayName(
                entry(title = "Untitled item", titleSource = CatalogueTitleSource.Placeholder),
            ),
        )
        assertEquals("Not named yet", recordDisplayName(entry(title = "Unclassified photo")))
        assertEquals("Field lantern", recordDisplayName(entry(title = "Field lantern")))
    }

    @Test
    fun galleryCounterIsOneBasedAndTheCoverIsRecognised() {
        assertEquals("1/4", galleryCounterLabel(0, 4))
        assertEquals("4/4", galleryCounterLabel(3, 4))
        val record = entry(representativeMediaId = "cover")
        val photos = listOf(
            GalleryPhoto(
                io.github.lukaszliniewicz.pandary.domain.CapturePhotoPreviewSource("/a.jpg"),
                "other",
            ),
            GalleryPhoto(
                io.github.lukaszliniewicz.pandary.domain.CapturePhotoPreviewSource("/b.jpg"),
                "cover",
            ),
            GalleryPhoto(
                io.github.lukaszliniewicz.pandary.domain.CapturePhotoPreviewSource("/c.jpg"),
                null,
            ),
        )
        assertEquals(listOf(false, true, false), photos.map { it.isCoverOf(record) })
        assertEquals(1, photos.initialGalleryPage(record))
        assertEquals(0, photos.initialGalleryPage(entry()))
    }

    @Test
    fun missingPhotoMessageSaysWhyThereIsNothingToShow() {
        assertEquals("No photo yet.", noPhotoMessage(entry()))
        assertEquals(
            "This photo is on Pandary, not on this phone.",
            noPhotoMessage(entry(representativeMediaId = "m")),
        )
        assertEquals(
            "The saved photo can't be opened on this phone.",
            noPhotoMessage(entry(localPhotoPath = "/x.jpg")),
        )
    }

    @Test
    fun propertiesShowOnlyThoseWithValuesUntilAllAreRequested() {
        val defs = listOf("price", "colour", "serial").map { key ->
            AttributeDefinition(
                id = key,
                stableKey = key,
                revision = 1,
                displayName = key,
                valueType = "text",
                valueSchema = JsonObject(emptyMap()),
                facetable = false,
                searchable = true,
                displayPriority = 1,
                searchWeight = 1.0,
                applicableKindKeys = listOf("item"),
                isSystem = true,
                retiredAt = null,
                mutationPinSupported = true,
            )
        }

        assertEquals(
            listOf("colour"),
            propertiesToShow(defs, setOf("colour"), showAll = false).map { it.stableKey },
        )
        assertEquals(3, propertiesToShow(defs, setOf("colour"), showAll = true).size)
        assertTrue(propertiesToShow(defs, emptySet(), showAll = false).isEmpty())
        // A value the Details section already shows is not repeated while collapsed.
        assertEquals(
            listOf("serial"),
            propertiesToShow(
                defs,
                setOf("colour", "serial"),
                showAll = false,
                shownElsewhere = setOf("colour"),
            ).map { it.stableKey },
        )
        assertEquals(
            3,
            propertiesToShow(defs, setOf("colour"), true, setOf("colour")).size,
        )
    }

    @Test
    fun aDocumentWithNoRevisionStaysHidden() {
        val none = CatalogueDocument(
            current = null,
            revisions = emptyList(),
            pendingRevisions = emptyList(),
            cachePartial = false,
            historyIsPartial = false,
            searchTextIsPartial = false,
        )
        assertFalse(none.hasReadableRevision())
    }

    private fun entry(
        title: String = "Field lantern",
        titleSource: CatalogueTitleSource = CatalogueTitleSource.Accepted,
        description: String? = null,
        facts: List<CatalogueFact> = emptyList(),
        suggestions: List<CatalogueSuggestion> = emptyList(),
        categories: List<CatalogueCategoryAssignment> = emptyList(),
        representativeMediaId: String? = null,
        localPhotoPath: String? = null,
        evidenceImages: List<CatalogueEvidenceImage> = emptyList(),
    ) = CatalogueEntry(
        id = "entry-1",
        source = CatalogueEntrySource.Canonical,
        title = title,
        kindKey = "item",
        kindLabel = "Item",
        state = RecordState.Ready,
        locationBreadcrumb = "Garage",
        description = description,
        localNote = null,
        quantity = null,
        localPhotoPath = localPhotoPath,
        representativeMediaId = representativeMediaId,
        representativeMediaUrl = null,
        audioPath = null,
        labels = emptyList(),
        tags = emptyList(),
        facts = facts,
        suggestions = suggestions,
        searchTerms = emptyList(),
        sortTimestamp = 0L,
        categories = categories,
        evidenceImages = evidenceImages,
        titleSource = titleSource,
    )
}
