package io.github.lukaszliniewicz.pandary.ui.screens

import io.github.lukaszliniewicz.pandary.domain.AttributeDefinition
import io.github.lukaszliniewicz.pandary.domain.CatalogueAttributeValue
import io.github.lukaszliniewicz.pandary.domain.CatalogueCollection
import io.github.lukaszliniewicz.pandary.domain.CatalogueCropDerivativeState
import io.github.lukaszliniewicz.pandary.domain.CatalogueCropDerivativeStatus
import io.github.lukaszliniewicz.pandary.domain.CatalogueFact
import io.github.lukaszliniewicz.pandary.domain.SyncState
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

class CatalogueDetailPresentationTest {
    @Test
    fun archivedCollectionMembershipIsExplicitlyMarkedAsHistory() {
        val active = CatalogueCollection("active", "Field test inbox", revision = 1)
        val archived = active.copy(archivedAt = "2026-08-22T08:04:57Z")

        assertEquals("Field test inbox", collectionMembershipLabel(active))
        assertEquals("Field test inbox · Archived", collectionMembershipLabel(archived))
    }

    @Test
    fun removingTheLastCollectionStillHasVisiblePendingAndConflictCopy() {
        assertTrue(hasPendingCollectionChange(SyncState.Pending.name))
        assertEquals(
            "Waiting to remove from all collections",
            collectionPendingStatusLabel(emptySet(), SyncState.Pending.name),
        )
        assertEquals(
            "Collection conflict needs your decision",
            collectionPendingStatusLabel(emptySet(), SyncState.Conflict.name),
        )
    }

    @Test
    fun longServerTextHasABoundedPreviewWithoutChangingTheUnderlyingValue() {
        val serverDescription = "x".repeat(100_000)

        val preview = detailPreviewText(serverDescription, DETAIL_DESCRIPTION_MAX_CHARS)

        assertEquals(DETAIL_DESCRIPTION_MAX_CHARS, preview.length)
        assertTrue(preview.endsWith("…"))
        assertEquals(100_000, serverDescription.length)
    }

    @Test
    fun cropStatusCopyKeepsOriginalEvidenceAndCoverTruthHonestWithoutPromisingRetry() {
        val pending = cropDerivativeStatusCopy(
            CatalogueCropDerivativeStatus(CatalogueCropDerivativeState.Pending),
        )
        val activeReady = cropDerivativeStatusCopy(
            CatalogueCropDerivativeStatus(
                CatalogueCropDerivativeState.Ready,
                activeRepresentative = true,
            ),
        )
        val inactiveReady = cropDerivativeStatusCopy(
            CatalogueCropDerivativeStatus(
                CatalogueCropDerivativeState.Ready,
                activeRepresentative = false,
            ),
        )
        val fallback = cropDerivativeStatusCopy(
            CatalogueCropDerivativeStatus(CatalogueCropDerivativeState.Fallback),
        )
        val superseded = cropDerivativeStatusCopy(
            CatalogueCropDerivativeStatus(CatalogueCropDerivativeState.Superseded),
        )

        assertEquals(
            "The original image remains available while the crop is prepared.",
            pending.detail,
        )
        assertEquals("The cropped image is active", activeReady.title)
        assertEquals("The crop is ready to use", inactiveReady.title)
        assertEquals("The original image is retained", fallback.title)
        assertTrue(fallback.detail.contains("original image remains available", ignoreCase = true))
        assertTrue(!fallback.detail.contains("retry", ignoreCase = true))
        assertEquals("No crop is needed now", superseded.title)
    }

    @Test
    fun onlyExactlyRepresentedFactsAreFoldedIntoEditableProperties() {
        val colour = AttributeDefinition(
            id = "colour", stableKey = "colour", revision = 1,
            displayName = "Colour", valueType = "text", valueSchema = JsonObject(emptyMap()),
            facetable = false, searchable = true, displayPriority = 1, searchWeight = 1.0,
            applicableKindKeys = listOf("item"), isSystem = true,
            retiredAt = null, mutationPinSupported = true,
        )
        val current = CatalogueFact("colour", "Colour", "blue")
        val olderAccepted = CatalogueFact("colour", "Colour", "red")
        val sameLabelDifferentKey = CatalogueFact("cover_colour", "Colour", "blue")
        val withoutDefinition = CatalogueFact("material", "Material", "steel")
        val values = listOf(
            CatalogueAttributeValue("colour", "Colour", JsonPrimitive("blue")),
            CatalogueAttributeValue("material", "Material", JsonPrimitive("steel")),
        )
        val facts = listOf(current, olderAccepted, sameLabelDifferentKey, withoutDefinition)

        assertEquals(
            listOf(olderAccepted, sameLabelDifferentKey, withoutDefinition),
            additionalDetailFacts(facts, listOf(colour), values),
        )
        assertEquals(facts, additionalDetailFacts(facts, emptyList(), values))
    }
}
