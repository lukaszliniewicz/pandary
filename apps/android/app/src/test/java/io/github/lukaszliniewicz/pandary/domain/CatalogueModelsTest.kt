package io.github.lukaszliniewicz.pandary.domain

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class CatalogueModelsTest {
    @Test
    fun supplementalSourcesRemainRetainedWithoutCreatingACatalogueEntry() {
        val supplement = capture("source", "Add to Glasses", photos = listOf("/phone/new.jpg"))
            .copy(targetNodeId = "target", targetNodeTitle = "Glasses")
        val generic = capture("generic", "Loose cable")
        val result = mergeCatalogueEntries(listOf(supplement, generic), listOf(node("target")))
        assertEquals(setOf("generic", "target"), result.map(CatalogueEntry::id).toSet())
        assertNull(result.single { it.id == "target" }.localNote)
        assertEquals(listOf("/phone/new.jpg"), supplement.photoPaths)
    }

    @Test
    fun aRecordWithoutAnAcceptedNameShowsAndFindsItsSuggestedOne() {
        val entries = mergeCatalogueEntries(
            emptyList(),
            listOf(
                node("bag", title = null).copy(suggestedTitle = "Cable zip bag"),
                node("nameless", title = null),
                node("named", title = "Blue box").copy(suggestedTitle = "Green box"),
            ),
        ).associateBy(CatalogueEntry::id)

        assertEquals("Cable zip bag", entries.getValue("bag").title)
        assertEquals(CatalogueTitleSource.Suggested, entries.getValue("bag").titleSource)
        assertEquals("Untitled item", entries.getValue("nameless").title)
        assertEquals(CatalogueTitleSource.Placeholder, entries.getValue("nameless").titleSource)
        assertEquals("Blue box", entries.getValue("named").title)
        assertEquals(CatalogueTitleSource.Accepted, entries.getValue("named").titleSource)
        assertEquals(
            listOf("bag"),
            searchCatalogueEntries(entries.values.toList(), "zip bag", CatalogueScope.Everything)
                .map(CatalogueEntry::id),
        )
    }

    @Test
    fun canonicalRecordReplacesItsRoughCaptureButKeepsLocalEvidence() {
        val capture = capture(
            id = "same-id",
            title = "Photo with spoken note",
            note = "three old glasses from grandmother",
            photos = listOf("/phone/first.jpg", "/phone/second.jpg"),
            audio = "/phone/note.m4a",
        )
        val node = node(
            id = "same-id",
            title = "Three vintage amber glasses",
            quantity = 3,
            representativeMediaId = "media-2",
            localRepresentativePath = "/phone/second.jpg",
            labels = listOf("ABC12-DEF34-X"),
        )

        val entries = mergeCatalogueEntries(listOf(capture), listOf(node))

        assertEquals(1, entries.size)
        with(entries.single()) {
            assertEquals(CatalogueEntrySource.Canonical, source)
            assertEquals("Three vintage amber glasses", title)
            assertEquals("three old glasses from grandmother", localNote)
            assertEquals("/phone/second.jpg", localPhotoPath)
            assertEquals("/phone/note.m4a", audioPath)
            assertEquals(3, quantity)
            assertEquals(listOf("ABC12-DEF34-X"), labels)
            assertTrue(isCachedCanonical)
        }
    }

    @Test
    fun authoritativeArchivedOrDeletedNodesDoNotResurfaceAsLocalDuplicates() {
        val archived = node(id = "archived", archivedAt = 400L)
        val deleted = node(id = "deleted", recordState = "deleted", deletedAt = 500L)
        // A legacy 404 is deliberately not represented as an authoritative deletion,
        // but it must still hide its stale projection until a live detail is fetched.
        val missing = node(id = "missing", recordState = "missing")
        val offline = capture(id = "offline", title = "Loose cable")

        val entries = mergeCatalogueEntries(
            captures = listOf(
                capture(id = "archived", title = "Old source"),
                capture(id = "deleted", title = "Deleted source"),
                capture(id = "missing", title = "Missing source"),
                offline,
            ),
            syncedNodes = listOf(archived, deleted, missing),
        )

        assertEquals(listOf("offline"), entries.map(CatalogueEntry::id))
        assertEquals(CatalogueEntrySource.Local, entries.single().source)
    }

    @Test
    fun archivedScopeUsesOnlyCanonicalArchivedRecordsAndNeverDeletedTombstones() {
        val archived = node(id = "archived", title = "Retired lantern", archivedAt = 400L)
        val active = node(id = "active", title = "Field lantern")
        val deleted = node(id = "deleted", title = "Removed lantern", deletedAt = 500L)

        val normal = mergeCatalogueEntries(emptyList(), listOf(archived, active, deleted))
        val archivedOnly = mergeCatalogueEntries(
            emptyList(),
            listOf(archived, active, deleted),
            archivedOnly = true,
        )

        assertEquals(listOf("active"), normal.map(CatalogueEntry::id))
        assertEquals(listOf("archived"), archivedOnly.map(CatalogueEntry::id))
        assertTrue(archivedOnly.single().isArchived)
        assertFalse(archivedOnly.single().isDeleted)
        assertEquals(
            listOf("archived"),
            searchCatalogueEntries(archivedOnly, "retired", CatalogueScope.Archived)
                .map(CatalogueEntry::id),
        )
    }

    @Test
    fun offlineSearchUsesCanonicalFactsLocationTagsAndLabelsWithAndSemantics() {
        val node = node(
            id = "019f-node-wrench",
            title = "Adjustable wrench",
            location = "House › Garage › Red cabinet",
            labels = listOf("WRNCH-00001-X"),
            tags = listOf("plumbing"),
            facts = listOf(
                CatalogueFact("colour", "Colour", "Żółto-czerwony"),
                CatalogueFact("material", "Material", "Chrome vanadium steel"),
            ),
        )
        val entries = mergeCatalogueEntries(emptyList(), listOf(node))

        assertEquals(
            1,
            searchCatalogueEntries(entries, "zolto garage wrench", CatalogueScope.Everything).size,
        )
        assertEquals(
            1,
            searchCatalogueEntries(entries, "chrome plumbing", CatalogueScope.Items).size,
        )
        assertEquals(
            1,
            searchCatalogueEntries(entries, "wrnch-00001", CatalogueScope.Everything).size,
        )
        assertEquals(
            1,
            searchCatalogueEntries(entries, "019f-node", CatalogueScope.Everything).size,
        )
        assertTrue(
            searchCatalogueEntries(entries, "green wrench", CatalogueScope.Everything).isEmpty(),
        )
        assertTrue(searchCatalogueEntries(entries, "wrench", CatalogueScope.Places).isEmpty())
    }

    @Test
    fun anExactCurrentOrFormerCodeMatchIsRankedFirst() {
        val coded = node(
            id = "box-twelve",
            title = "Spare cables",
            code = "12",
            formerCodes = listOf("box_3"),
        ).copy(updatedAt = 100L)
        val decoy = node(id = "cable-reel", title = "12 m cable reel").copy(updatedAt = 900L)
        val entries = mergeCatalogueEntries(emptyList(), listOf(coded, decoy))

        // Recency alone puts the decoy first; an exact code match must outrank it.
        assertEquals(listOf("cable-reel", "box-twelve"), entries.map(CatalogueEntry::id))
        assertEquals(
            listOf("box-twelve", "cable-reel"),
            searchCatalogueEntries(entries, " 12 ", CatalogueScope.Everything)
                .map(CatalogueEntry::id),
        )
        assertEquals(
            listOf("box-twelve"),
            searchCatalogueEntries(entries, "BOX_3", CatalogueScope.Items)
                .map(CatalogueEntry::id),
        )
        // The chip shows "#12"; searching that exact display form reaches the record.
        assertEquals(
            listOf("box-twelve"),
            searchCatalogueEntries(entries, " #12 ", CatalogueScope.Everything)
                .map(CatalogueEntry::id),
        )
        assertEquals(
            listOf("box-twelve"),
            searchCatalogueEntries(entries, "#box_3", CatalogueScope.Items)
                .map(CatalogueEntry::id),
        )
        assertTrue(searchCatalogueEntries(entries, "13", CatalogueScope.Everything).isEmpty())
    }

    @Test
    fun notesScopeIncludesAndSearchesCachedCanonicalObservationText() {
        val entries = mergeCatalogueEntries(
            emptyList(),
            listOf(
                node(
                    id = "cross-client-note",
                    title = "Unlabeled storage box",
                    canonicalObservationNotes = listOf("Stored behind the blue shelf."),
                ),
            ),
        )

        assertEquals(
            listOf("cross-client-note"),
            searchCatalogueEntries(entries, "", CatalogueScope.Notes).map { it.id },
        )
        assertEquals(
            listOf("cross-client-note"),
            searchCatalogueEntries(entries, "blue shelf", CatalogueScope.Notes).map { it.id },
        )
        assertTrue(searchCatalogueEntries(entries, "red drawer", CatalogueScope.Notes).isEmpty())
    }

    @Test
    fun unsentCaptureStaysUsefulWithoutServerMetadata() {
        val entry = mergeCatalogueEntries(
            captures = listOf(
                capture(
                    id = "offline",
                    title = "Unknown wrench",
                    note = "probably for plumbing",
                    photos = listOf("/phone/wrench.jpg"),
                    quantity = 2,
                ),
            ),
            syncedNodes = emptyList(),
        ).single()

        assertEquals(RecordState.WaitingToUpload, entry.state)
        assertEquals("Garage", entry.locationBreadcrumb)
        assertEquals(2, entry.quantity)
        assertTrue(entry.hasPhoto)
        assertEquals(
            listOf(entry),
            searchCatalogueEntries(listOf(entry), "unknown plumbing", CatalogueScope.Unsent),
        )
        assertNull(entry.representativeMediaId)
        assertFalse(entry.source == CatalogueEntrySource.Canonical)
        assertFalse(entry.isCachedCanonical)
    }

    @Test
    fun capturePhotoSourcesStaySeparateFromCanonicalEvidenceAcrossMerge() {
        val previewSources = listOf(
            CapturePhotoPreviewSource(
                path = "/phone/unsent.jpg",
                sha256 = "a".repeat(64),
                byteSize = 120L,
            ),
        )
        val capture = capture(
            id = "captured",
            title = "Unsent item",
            photos = listOf("/phone/unsent.jpg"),
        ).copy(photoPreviewSources = previewSources)
        val local = mergeCatalogueEntries(listOf(capture), emptyList()).single()

        assertEquals(previewSources, local.localCapturePhotoSources)
        assertTrue(local.evidenceImages.isEmpty())
        assertNull(local.representativeMediaId)

        val serverEvidence = CatalogueEvidenceImage(
            mediaId = "server-media",
            observationId = "server-observation",
            mimeType = "image/jpeg",
            role = "source",
            position = 0,
        )
        val canonicalNode = node(id = "captured").copy(
            evidenceImages = listOf(serverEvidence),
            evidenceImageCount = 1,
        )
        val canonical = mergeCatalogueEntries(listOf(capture), listOf(canonicalNode)).single()

        assertEquals(previewSources, canonical.localCapturePhotoSources)
        assertEquals(listOf(serverEvidence), canonical.evidenceImages)
        assertEquals(1, canonical.evidenceImageCount)
        assertEquals("server-media", canonical.evidenceImages.single().mediaId)
        assertNull(canonical.representativeMediaId)

        val canonicalWithoutLocalCapture =
            mergeCatalogueEntries(emptyList(), listOf(canonicalNode)).single()
        assertTrue(canonicalWithoutLocalCapture.localCapturePhotoSources.isEmpty())
        assertEquals(listOf(serverEvidence), canonicalWithoutLocalCapture.evidenceImages)
        assertEquals(1, canonicalWithoutLocalCapture.evidenceImageCount)
    }

    @Test
    fun itemAndPlaceScopesUseServerKindStructureInsteadOfHardCodedKindNames() {
        val tool = node(
            id = "tool",
            title = "Custom tool kind",
            kindKey = "workshop_tool",
            isStructural = false,
        )
        val shelf = node(
            id = "shelf",
            title = "Custom rack kind",
            kindKey = "bespoke_rack",
            isStructural = true,
        )
        val entries = mergeCatalogueEntries(emptyList(), listOf(tool, shelf))

        assertEquals(
            listOf("tool"),
            searchCatalogueEntries(entries, "", CatalogueScope.Items).map {
                it.id
            },
        )
        assertEquals(
            listOf("shelf"),
            searchCatalogueEntries(entries, "", CatalogueScope.Places).map {
                it.id
            },
        )
    }

    @Test
    fun cachedProcessSourcesRemainExactAndNeverAppearOnUnsentCaptures() {
        val sourceId = "0198ca25-1111-7000-8000-000000000005"
        val canonical = node(
            id = "captured",
            recordState = "captured",
            processingObservationIds = listOf(sourceId),
        )

        val entry = mergeCatalogueEntries(emptyList(), listOf(canonical)).single()

        assertEquals("garage", entry.parentId)
        assertEquals(listOf(sourceId), entry.processingObservationIds)
        assertTrue(
            mergeCatalogueEntries(listOf(capture(id = "unsent", title = "Photo")), emptyList())
                .single().processingObservationIds.isEmpty(),
        )
    }

    @Test
    fun whatTheServerSaysDecidesWhetherARecordCanBeIdentified() {
        val offered = listOf("captured", "needs_review", "ready", "processing", "draft")
            .associateWith { state ->
                val node = node(
                    id = state,
                    recordState = state,
                    processingObservationIds = listOf("photo"),
                )
                mergeCatalogueEntries(emptyList(), listOf(node)).single()
                    .canProcessCanonicalOnThisPhone(cachedOnDevice = true)
            }

        assertEquals(setOf("captured", "needs_review", "ready"), offered.filterValues { it }.keys)
    }

    @Test
    fun activeDraftsAreExcludedFromCatalogueMerging() {
        val draft = capture(id = "draft", title = "Half-finished photo").copy(
            persistenceState = CapturePersistenceState.Draft,
        )

        assertTrue(mergeCatalogueEntries(listOf(draft), emptyList()).isEmpty())
    }

    private fun capture(
        id: String,
        title: String,
        note: String? = null,
        photos: List<String> = emptyList(),
        audio: String? = null,
        quantity: Int? = null,
    ) = CaptureRecord(
        id = id,
        locationId = "garage",
        locationBreadcrumb = "Garage",
        mode = CaptureMode.SnapAndSpeak,
        title = title,
        textNote = note,
        photoPaths = photos,
        audioPath = audio,
        quantity = quantity,
        createdAt = 100L,
        syncState = SyncState.Pending,
    )

    private fun node(
        id: String,
        title: String? = "Canonical item",
        recordState: String = "ready",
        location: String = "House › Garage",
        quantity: Int? = null,
        representativeMediaId: String? = null,
        localRepresentativePath: String? = null,
        labels: List<String> = emptyList(),
        tags: List<String> = emptyList(),
        facts: List<CatalogueFact> = emptyList(),
        searchTerms: List<String> = emptyList(),
        kindKey: String = "item",
        isStructural: Boolean = false,
        isContainer: Boolean = false,
        code: String? = null,
        formerCodes: List<String> = emptyList(),
        archivedAt: Long? = null,
        deletedAt: Long? = null,
        canonicalObservationNotes: List<String> = emptyList(),
        processingObservationIds: List<String> = emptyList(),
    ) = SyncedCatalogueNode(
        id = id,
        parentId = "garage",
        kindKey = kindKey,
        kindLabel = kindKey,
        title = title,
        description = null,
        recordState = recordState,
        version = 3,
        locationBreadcrumb = location,
        quantity = quantity,
        representativeMediaId = representativeMediaId,
        representativeMediaUrl = representativeMediaId?.let { "/api/v1/media/$it" },
        localRepresentativePath = localRepresentativePath,
        labels = labels,
        tags = tags,
        facts = facts,
        searchTerms = searchTerms,
        updatedAt = 200L,
        archivedAt = archivedAt,
        deletedAt = deletedAt,
        isStructural = isStructural,
        isContainer = isContainer,
        code = code,
        formerCodes = formerCodes,
        canonicalObservationNotes = canonicalObservationNotes,
        processingObservationIds = processingObservationIds,
    )
}
