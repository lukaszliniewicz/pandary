package io.github.lukaszliniewicz.pandary.domain

import io.github.lukaszliniewicz.pandary.sync.NORMALIZED_ORIENTATION_V1
import io.github.lukaszliniewicz.pandary.sync.NodeSplitCrop
import io.github.lukaszliniewicz.pandary.sync.RemoteManagedNodeKind
import java.math.BigDecimal
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class ReviewSplitDraftTest {
    @Test
    fun proposalSeedPinsPositionsKindsAndOnlyAssignedCachedEvidence() {
        val ids = idSequence()
        val draft = sourceEntry().newProposalSplitDraft(
            workspaceId = "workspace-a",
            proposal = proposal(),
            activeKinds = listOf(kind("item", "Item"), kind("book", "Book")),
            allocateId = ids::next,
        )

        assertTrue(draft.isProposal)
        assertEquals(ManualSplitMode.CreateDistinctItems, draft.mode)
        assertEquals(listOf(0, 1), draft.parts.map(SplitDraftPart::proposalPosition))
        assertEquals(listOf("book", "item"), draft.parts.map { it.kindKey })
        assertEquals(listOf(id(30)), draft.parts.first().allowedEvidenceMediaIds)
        assertNull(draft.parts.first().representativeMediaId)
        assertTrue(draft.parts.first().hasWebOnlyCrop)
        assertNull(draft.parts.first().crop)
        assertFalse(draft.canAddPart())
        assertTrue(draft.validationMessage() == null)
        val unchanged = draft.requireValidSplit()
        assertTrue(
            unchanged.parts.all { part ->
                part.name == null && part.description == null && part.quantity == null &&
                    part.kindKey == null && part.representativeMediaId == null
            },
        )
    }

    @Test
    fun acceptsServerKindGrammarAndFailsClosedWhenAssignedEvidenceIsNotProjected() {
        val validKind = sourceEntry().copy(kindKey = "3d-print", kindLabel = "3D print")
            .newProposalSplitDraft(
                workspaceId = "workspace-a",
                proposal = proposal().copy(
                    nodeKindKey = "3d-print",
                    items = proposal().items.map { item -> item.copy(kindKey = "3d-print") },
                ),
                activeKinds = listOf(kind("3d-print", "3D print")),
                allocateId = idSequence()::next,
            )
        assertTrue(validKind.validationMessage() == null)

        val missingEvidence = runCatching {
            sourceEntry().newProposalSplitDraft(
                workspaceId = "workspace-a",
                proposal = proposal().copy(
                    items = proposal().items.mapIndexed { index, item ->
                        if (index == 0) item.copy(mediaAssetIds = listOf(id(99))) else item
                    },
                ),
                activeKinds = listOf(kind("item", "Item"), kind("book", "Book")),
                allocateId = idSequence()::next,
            )
        }.exceptionOrNull()
        assertTrue(missingEvidence?.message.orEmpty().contains("web"))
    }

    @Test
    fun proposalSeedFailsClosedForUnavailableKindAndValidationRejectsPositionChanges() {
        val unavailable = runCatching {
            sourceEntry().newProposalSplitDraft(
                workspaceId = "workspace-a",
                proposal = proposal().copy(
                    items = proposal().items.map {
                        it.copy(kindKey = "archived")
                    },
                ),
                activeKinds = listOf(kind("item", "Item")),
                allocateId = idSequence()::next,
            )
        }.exceptionOrNull()
        assertTrue(unavailable?.message.orEmpty().contains("unavailable"))

        val draft = sourceEntry().newProposalSplitDraft(
            workspaceId = "workspace-a",
            proposal = proposal(),
            activeKinds = listOf(kind("item", "Item"), kind("book", "Book")),
            allocateId = idSequence()::next,
        )
        val invalid = draft.copy(parts = draft.parts.map { it.copy(proposalPosition = 0) })
        assertTrue(invalid.validationMessage().orEmpty().contains("position"))
    }

    @Test
    fun onlyChangedProposalFieldsBecomeUserOverrides() {
        val draft = sourceEntry().newProposalSplitDraft(
            workspaceId = "workspace-a",
            proposal = proposal(),
            activeKinds = listOf(kind("item", "Item"), kind("book", "Book")),
            allocateId = idSequence()::next,
        )
        val edited = draft.copy(
            parts = draft.parts.mapIndexed { index, part ->
                if (index ==
                    0
                ) {
                    part.copy(name = "Edited book", representativeMediaId = id(30))
                } else {
                    part
                }
            },
        ).requireValidSplit()

        assertEquals("Edited book", edited.parts.first().name)
        assertEquals(id(30), edited.parts.first().representativeMediaId)
        assertNull(edited.parts.first().description)
        assertNull(edited.parts.first().quantity)
        assertNull(edited.parts.first().kindKey)
        assertTrue(
            edited.parts.last().let { part ->
                part.name == null && part.description == null && part.quantity == null &&
                    part.kindKey == null
            },
        )
    }

    @Test
    fun suggestedProposalCropStaysAdvisoryUntilExplicitlyAppliedAndCannotUseOtherEvidence() {
        val suggested = crop(id(30))
        val proposal = proposal().copy(
            items = proposal().items.mapIndexed { index, item ->
                if (index == 0) item.copy(containsCrop = false, suggestedCrop = suggested) else item
            },
        )
        val draft = sourceEntry(cropCapable = true).newProposalSplitDraft(
            workspaceId = "workspace-a",
            proposal = proposal,
            activeKinds = listOf(kind("item", "Item"), kind("book", "Book")),
            allocateId = idSequence()::next,
        )

        assertEquals(suggested, draft.parts.first().suggestedCrop)
        assertNull(draft.parts.first().crop)
        assertNull(draft.requireValidSplit().parts.first().crop)

        val applied = draft.copy(
            parts = draft.parts.mapIndexed { index, part ->
                if (index == 0) part.copy(crop = suggested) else part
            },
        ).requireValidSplit()
        assertEquals(suggested, applied.parts.first().crop)

        val unassigned = draft.copy(
            parts = draft.parts.mapIndexed { index, part ->
                if (index == 0) part.copy(crop = crop(id(31))) else part
            },
        )
        assertTrue(unassigned.validationMessage().orEmpty().contains("assigned"))
    }

    private fun sourceEntry(cropCapable: Boolean = false) = CatalogueEntry(
        id = id(2),
        source = CatalogueEntrySource.Canonical,
        title = "Desk capture",
        kindKey = "item",
        kindLabel = "Item",
        state = RecordState.Ready,
        locationBreadcrumb = "Home",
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
        version = 7,
        isCachedCanonical = true,
        hasValidCachedDetail = true,
        evidenceImages = listOf(
            CatalogueEvidenceImage(
                id(30), id(10), "image/jpeg", "photo", 0,
                localPath = if (cropCapable) "/safe/captures/photos/source.jpg" else null,
                localUploadId = if (cropCapable) id(60) else null,
                localSha256 = if (cropCapable) "b".repeat(64) else null,
                localByteSize = if (cropCapable) 5L else null,
            ),
            CatalogueEvidenceImage(id(31), id(10), "image/jpeg", "photo", 1, null),
        ),
    )

    private fun proposal() = ReviewDecompositionProposal(
        id = id(1),
        nodeId = id(2),
        nodeTitle = "Desk capture",
        nodeKindKey = "item",
        representativeMediaId = null,
        sourceKind = "model",
        confidence = 0.8,
        evidenceNote = null,
        evidenceMediaIds = listOf(id(30)),
        createdAt = "2026-08-14T10:00:00Z",
        items = listOf(
            ReviewDecompositionItem(0, "Book", "", 1, "book", listOf(id(30)), true),
            ReviewDecompositionItem(1, "Cable", "", null, null, emptyList(), false),
        ),
    )

    private fun kind(key: String, label: String) = RemoteManagedNodeKind(
        id = id(if (key == "item") 50 else 51),
        key = key,
        displayName = label,
        version = 1,
    )

    private fun crop(mediaId: String) = NodeSplitCrop(
        sourceMediaId = mediaId,
        coordinateSpace = NORMALIZED_ORIENTATION_V1,
        rect = SplitCropGeometry.rect(
            BigDecimal.ZERO,
            BigDecimal.ZERO,
            BigDecimal.ONE,
            BigDecimal.ONE,
        ),
    )

    private fun idSequence(): Iterator<String> = object : Iterator<String> {
        private var next = 100
        override fun hasNext(): Boolean = true
        override fun next(): String = id(next++)
    }

    private fun id(value: Int): String =
        "00000000-0000-0000-0000-${value.toString().padStart(12, '0')}"
}
