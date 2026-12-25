package io.github.lukaszliniewicz.pandary.domain

import io.github.lukaszliniewicz.pandary.sync.NORMALIZED_ORIENTATION_V1
import io.github.lukaszliniewicz.pandary.sync.NodeSplitCrop
import java.math.BigDecimal
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class SplitDraftTest {
    @Test
    fun divideDraftAllocatesStablePartIdsAndPreservesEnteredQuantitiesAfterAddAndRemove() {
        val ids = idSequence()
        val draft = SplitDraft.create(source(quantity = 5), allocateId = ids::next)

        assertEquals(ManualSplitMode.DivideQuantity, draft.mode)
        assertEquals(listOf("3", "2"), draft.parts.map(SplitDraftPart::quantityText))
        val expanded = draft.addPart(ids.next())

        assertEquals(listOf("3", "2", ""), expanded.parts.map(SplitDraftPart::quantityText))
        assertEquals(
            draft.parts.map(SplitDraftPart::id),
            expanded.parts.take(2).map(SplitDraftPart::id),
        )
        assertEquals(draft.editorId, expanded.editorId)
        assertTrue(expanded.validationMessage().orEmpty().contains("needs a quantity"))

        val reduced = expanded.removePart(expanded.parts.last().id)
        assertEquals(draft.parts.map(SplitDraftPart::id), reduced.parts.map(SplitDraftPart::id))
        assertEquals(draft.editorId, reduced.editorId)
        assertEquals(5, reduced.requireValidManualSplit().parts.sumOf { it.quantity ?: 0 })
    }

    @Test
    fun createDistinctDefaultsWithoutAcceptedQuantityAndKeepsQuantityOptional() {
        val ids = idSequence()
        val draft = SplitDraft.create(source(quantity = null), allocateId = ids::next)
            .copy(
                note = "  Separate found parts  ",
                parts = listOf(
                    SplitDraftPart(ids.next(), "  Left bracket  ", description = "  zinc  "),
                    SplitDraftPart(ids.next(), "Right bracket", quantityText = "4"),
                ),
            )

        val valid = draft.requireValidManualSplit()

        assertEquals(ManualSplitMode.CreateDistinctItems, valid.mode)
        assertFalse(valid.inheritSourceFacts)
        assertEquals("Left bracket", valid.parts[0].name)
        assertEquals("zinc", valid.parts[0].description)
        assertNull(valid.parts[0].quantity)
        assertEquals(4, valid.parts[1].quantity)
        assertEquals("Separate found parts", valid.note)
    }

    @Test
    fun divideRejectsMissingOrUnconservedQuantitiesAndUnknownRepresentative() {
        val ids = idSequence()
        val base = SplitDraft.create(source(quantity = 3), allocateId = ids::next)

        val unconserved = base.copy(
            parts = base.parts.map { part ->
                part.copy(quantityText = "1")
            },
        )
        assertTrue(unconserved.validationMessage().orEmpty().contains("add up"))

        val missing = base.copy(
            parts = base.parts.mapIndexed { index, part ->
                if (index == 0) part.copy(quantityText = "") else part
            },
        )
        assertTrue(missing.validationMessage().orEmpty().contains("needs a quantity"))

        val unknownImage = base.copy(
            parts = base.parts.mapIndexed { index, part ->
                if (index == 0) part.copy(representativeMediaId = id(99)) else part
            },
        )
        assertTrue(unknownImage.validationMessage().orEmpty().contains("cached record"))
    }

    @Test
    fun distinctModeAllowsFiftyResultsButNoMore() {
        val ids = idSequence()
        var draft = SplitDraft.create(source(quantity = null), allocateId = ids::next)
        repeat(MAX_SPLIT_PARTS - MIN_SPLIT_PARTS) {
            draft = draft.addPart(ids.next())
        }

        assertEquals(MAX_SPLIT_PARTS, draft.parts.size)
        assertFalse(draft.canAddPart())
        assertTrue(draft.validationMessage() == null)
    }

    @Test
    fun manualCropRequiresExactLocallySyncedEvidenceAndClearsRepresentative() {
        val ids = idSequence()
        val evidenceId = id(50)
        val draft = SplitDraft.create(
            source(quantity = null, cropCapable = true),
            allocateId = ids::next,
        )
        val cropped = draft.copy(
            parts = draft.parts.mapIndexed { index, part ->
                if (index == 0) {
                    part.copy(
                        representativeMediaId = null,
                        crop = crop(evidenceId),
                    )
                } else {
                    part
                }
            },
        ).requireValidManualSplit()

        assertEquals(evidenceId, requireNotNull(cropped.parts.first().crop).sourceMediaId)
        assertEquals(evidenceId, requireNotNull(cropped.parts.first().cropSource).mediaId)

        val both = draft.copy(
            parts = draft.parts.mapIndexed { index, part ->
                if (index ==
                    0
                ) {
                    part.copy(representativeMediaId = evidenceId, crop = crop(evidenceId))
                } else {
                    part
                }
            },
        )
        assertTrue(both.validationMessage().orEmpty().contains("both an original representative"))

        val remoteOnly = draft.copy(
            source = source(quantity = null),
            parts = draft.parts.mapIndexed {
                    index,
                    part,
                ->
                if (index == 0) part.copy(crop = crop(evidenceId)) else part
            },
        )
        assertTrue(
            remoteOnly.validationMessage().orEmpty().contains("not available for a safe crop"),
        )
    }

    private fun source(quantity: Int?, cropCapable: Boolean = false) = SplitDraftSource(
        workspaceId = "workspace-a",
        nodeId = id(1),
        expectedVersion = 7,
        kindKey = "item",
        kindLabel = "Item",
        title = "Cable ties",
        canonicalQuantity = quantity,
        evidenceImages = listOf(
            SplitDraftEvidenceImage(
                id(50),
                "image/jpeg · evidence 1",
                localPath = if (cropCapable) "/safe/captures/photos/photo.jpg" else null,
                localUploadId = if (cropCapable) id(60) else null,
                localSha256 = if (cropCapable) "a".repeat(64) else null,
                localByteSize = if (cropCapable) 5L else null,
            ),
        ),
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
