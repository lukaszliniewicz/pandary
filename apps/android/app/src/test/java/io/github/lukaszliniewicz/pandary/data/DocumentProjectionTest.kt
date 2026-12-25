package io.github.lukaszliniewicz.pandary.data

import io.github.lukaszliniewicz.pandary.data.local.SyncedNodeEntity
import io.github.lukaszliniewicz.pandary.printing.PrinterJson
import io.github.lukaszliniewicz.pandary.sync.RemoteNodeDetail
import io.github.lukaszliniewicz.pandary.sync.RemoteNodeKind
import java.nio.charset.StandardCharsets
import kotlinx.serialization.decodeFromString
import kotlinx.serialization.encodeToString
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import kotlinx.serialization.json.putJsonArray
import kotlinx.serialization.json.putJsonObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNotSame
import org.junit.Assert.assertNull
import org.junit.Assert.assertSame
import org.junit.Assert.assertTrue
import org.junit.Test

class DocumentProjectionTest {
    @Test
    fun legacyDetailOmitsOptionalDocumentWhileExplicitNullStaysDistinguishable() {
        val detail = RemoteNodeDetail(
            id = NODE_ID,
            parentId = null,
            kind = RemoteNodeKind("item", "Item"),
            provisionalName = "Legacy record",
            description = null,
            recordState = "ready",
            version = 1,
            properties = buildJsonObject {},
            createdAt = "2026-10-09T10:00:00Z",
            updatedAt = "2026-10-09T10:01:00Z",
            archivedAt = null,
        )

        val legacyJson = PrinterJson.format.encodeToString(detail)
        val decodedLegacy = PrinterJson.format.decodeFromString<RemoteNodeDetail>(legacyJson)
        val explicitNullJson = PrinterJson.format.encodeToString(
            detail.copy(documentPayload = JsonNull),
        )
        val decodedExplicitNull =
            PrinterJson.format.decodeFromString<RemoteNodeDetail>(explicitNullJson)

        assertFalse(legacyJson.contains("\"document\""))
        assertNull(decodedLegacy.document)
        assertFalse(decodedLegacy.documentFieldWasProvided)
        assertNull(decodedExplicitNull.document)
        assertTrue(decodedExplicitNull.documentFieldWasProvided)
    }

    @Test
    fun rejectsWrongNodeSourcePairsAndMalformedPageIdentity() {
        val revision = fullRevision(
            id = revisionId(1),
            nodeId = NODE_ID,
            sources = listOf(source(0, OBSERVATION_ID, MEDIA_ID)),
            pages = listOf(page(0, text = "page")),
            pageCount = 1,
        )
        val raw = document(current = revision)

        assertNull(projectDocument(raw, otherNodeId())?.current)
        assertNull(projectDocument(raw, NODE_ID, emptySet())?.current)

        val malformed = fullRevision(
            id = revisionId(2),
            nodeId = NODE_ID,
            sources = listOf(source(0, OBSERVATION_ID, MEDIA_ID)),
            pages = listOf(page(1, text = "wrong page")),
            pageCount = 1,
        )
        assertNull(projectDocument(document(current = malformed), NODE_ID)?.current)
    }

    @Test
    fun keepsPageOrderAndLastPageTextWithUnreadableStatusAndUnexpectedFields() {
        val sources = (0 until 40).map { source(it, OBSERVATION_ID, MEDIA_ID) }
        val pages = (0 until 40).reversed().map { index ->
            page(
                index,
                text = "page ${index + 1} text",
                status = if (index == 39) "unreadable" else "readable",
                html = if (index == 0) "<script>not executed here</script>" else null,
            )
        }
        val revision = fullRevision(
            id = revisionId(3),
            nodeId = NODE_ID,
            sources = sources,
            pages = pages,
            pageCount = 40,
            extra = buildJsonObject { put("new_server_field", "ignored") },
        )

        val projected = projectDocument(document(current = revision), NODE_ID)
            ?: error("Expected valid bounded document")
        val current = projected.current ?: error("Expected a selected current document")

        assertEquals(40, current.pageCount)
        assertEquals(32, current.pages.size)
        assertEquals(pageId(0), current.pages.first().pageId)
        assertEquals(pageId(39), current.pages.last().pageId)
        assertEquals("page 40 text", current.pages.last().plainText)
        assertEquals("unreadable", current.pages.last().status.name.lowercase())
        assertEquals("<script>not executed here</script>", current.pages.first().html)
        assertTrue(current.isPartial)
        assertTrue(projected.cachePartial)
        assertTrue(projected.searchTextIsPartial)
    }

    @Test
    fun acceptsOnlyStringMetadataAndMarksUnsupportedValuesPartial() {
        val pageId = pageId(0)
        val metadata = buildJsonObject {
            putJsonObject("title") {
                put("value", "Document title")
                putJsonArray("source_page_ids") { add(JsonPrimitive(pageId)) }
            }
            putJsonObject("number") {
                put("value", 42)
                putJsonArray("source_page_ids") { add(JsonPrimitive(pageId)) }
            }
            putJsonObject("too_long") {
                put("value", "x".repeat(2_001))
                putJsonArray("source_page_ids") { add(JsonPrimitive(pageId)) }
            }
            putJsonObject("unattributed") {
                put("value", "unattributed value")
                putJsonArray("source_page_ids") { }
            }
        }
        val revision = fullRevision(
            id = revisionId(4),
            nodeId = NODE_ID,
            sources = listOf(source(0, OBSERVATION_ID, MEDIA_ID)),
            pages = listOf(page(0, text = "page text")),
            pageCount = 1,
            metadata = metadata,
        )

        val document = projectDocument(document(current = revision), NODE_ID)
            ?: error("Expected a projected document")
        val current = document.current ?: error("Expected a selected current document")

        assertEquals(setOf("title"), current.metadata.keys)
        assertEquals("Document title", current.metadata["title"]?.value)
        assertTrue(current.isPartial)
        assertEquals(
            listOf("page text", "Document title"),
            documentSearchProjection(document).terms,
        )
    }

    @Test
    fun bodylessHistorySummaryRetainsPageCountWithoutInvalidatingTheDocument() {
        val summary = summaryRevision(
            id = revisionId(12),
            nodeId = NODE_ID,
            createdAt = "2026-10-08T10:00:00Z",
            pageCount = 9,
        )

        val projected = projectDocument(document(history = listOf(summary)), NODE_ID)
            ?: error("Expected a document with a historical summary")
        val history = projected.revisions.single()

        assertEquals(9, history.pageCount)
        assertTrue(history.pages.isEmpty())
        assertTrue(history.isPartial)
        assertFalse(projected.historyIsPartial)
    }

    @Test
    fun aFormerCurrentRevisionIsHistoryWhenPandaryReportsNoCurrent() {
        // The shape after the record's photos change or it is archived: no current, and
        // the revision that was current still flagged so in the history list.
        val formerCurrent = summaryRevision(
            id = revisionId(30),
            nodeId = NODE_ID,
            createdAt = "2026-10-10T10:00:00Z",
            pageCount = 2,
            isCurrent = true,
        )
        val older = summaryRevision(
            id = revisionId(29),
            nodeId = NODE_ID,
            createdAt = "2026-10-09T10:00:00Z",
            pageCount = 1,
        )

        val projected = projectDocument(document(history = listOf(formerCurrent, older)), NODE_ID)
            ?: error("A document without a current revision must still be shown")

        assertEquals(null, projected.current)
        assertEquals(listOf(revisionId(30), revisionId(29)), projected.revisions.map { it.id })
        assertTrue(projected.revisions.none { it.isCurrent })
    }

    @Test
    fun inclusiveRevisionSummariesAreNotExposedAsHistory() {
        val current = fullRevision(
            id = revisionId(20),
            nodeId = NODE_ID,
            reviewState = "accepted",
            isCurrent = true,
            createdAt = "2026-10-09T10:00:00Z",
            sources = listOf(source(0, OBSERVATION_ID, MEDIA_ID)),
            pages = listOf(page(0, text = "accepted current body")),
            pageCount = 1,
            plainText = "accepted current body",
            sourceDigest = "d".repeat(64),
        )
        val pending = fullRevision(
            id = revisionId(21),
            nodeId = NODE_ID,
            reviewState = "proposed",
            isCurrent = false,
            createdAt = "2026-10-09T11:00:00Z",
            sources = listOf(source(1, OBSERVATION_ID, MEDIA_ID)),
            pages = listOf(page(1, text = "separate pending body")),
            pageCount = 1,
            plainText = "separate pending body",
            sourceDigest = "e".repeat(64),
        )
        val inclusiveHistory = listOf(
            summaryRevision(
                id = revisionId(20),
                nodeId = NODE_ID,
                createdAt = "2026-10-09T10:00:00Z",
                pageCount = 1,
                isCurrent = true,
                sourceDigest = "d".repeat(64),
            ),
            summaryRevision(
                id = revisionId(21),
                nodeId = NODE_ID,
                createdAt = "2026-10-09T11:00:00Z",
                pageCount = 1,
                reviewState = "proposed",
                sourceDigest = "e".repeat(64),
            ),
            summaryRevision(
                id = revisionId(22),
                nodeId = NODE_ID,
                createdAt = "2026-10-08T10:00:00Z",
                pageCount = 5,
            ),
        )

        val projected = projectDocument(
            document(
                current = current,
                history = inclusiveHistory,
                pending = listOf(pending),
            ),
            NODE_ID,
        ) ?: error("Expected an inclusive revision response to project")

        assertEquals(revisionId(20), projected.current?.id)
        assertEquals(listOf(revisionId(22)), projected.revisions.map { it.id })
        assertEquals(revisionId(21), projected.pendingRevisions.single().id)
        assertEquals("separate pending body", projected.pendingRevisions.single().plainText)
        assertFalse(projected.historyIsPartial)

        val cached = boundedDocumentForCache(
            document(
                current = current,
                history = inclusiveHistory,
                pending = listOf(pending),
            ),
            NODE_ID,
        ) as? JsonObject ?: error("Expected an inclusive response to cache")
        assertEquals(revisionId(20), (cached["current"] as JsonObject).requiredText("id"))
        assertEquals(
            listOf(revisionId(22)),
            (cached["revisions"] as JsonArray).map { (it as JsonObject).requiredText("id") },
        )
        assertEquals(
            revisionId(21),
            ((cached["pending_revisions"] as JsonArray).single() as JsonObject)
                .requiredText("id"),
        )
    }

    @Test
    fun proposedCurrentBodyWinsOverInclusivePendingAndHistorySummariesAfterCacheRoundTrip() {
        val current = fullRevision(
            id = revisionId(23),
            nodeId = NODE_ID,
            reviewState = "proposed",
            isCurrent = true,
            createdAt = "2026-10-09T12:00:00Z",
            sources = listOf(source(0, OBSERVATION_ID, MEDIA_ID)),
            pages = listOf(page(0, text = "current-only proposal body")),
            pageCount = 1,
            plainText = "current-only proposal body",
            sourceDigest = "f".repeat(64),
        )
        val summary = summaryRevision(
            id = revisionId(23),
            nodeId = NODE_ID,
            createdAt = "2026-10-09T12:00:00Z",
            pageCount = 1,
            reviewState = "proposed",
            isCurrent = true,
            sourceDigest = "f".repeat(64),
        )
        val wireDocument = document(
            current = current,
            history = listOf(summary),
            pending = listOf(summary),
        )

        val projected = projectDocument(wireDocument, NODE_ID)
            ?: error("Expected a proposed current body to project")
        val currentRevision = projected.current ?: error("Expected a proposed current revision")

        assertEquals(revisionId(23), currentRevision.id)
        assertEquals("current-only proposal body", currentRevision.plainText)
        assertEquals(revisionId(23), projected.pendingRevisions.single().id)
        assertEquals("current-only proposal body", projected.pendingRevisions.single().plainText)
        assertTrue(projected.revisions.isEmpty())

        val cached = boundedDocumentForCache(wireDocument, NODE_ID) as? JsonObject
            ?: error("Expected a bounded cache document")
        assertEquals(JsonNull, cached["current"])
        val cachedPending = (cached["pending_revisions"] as JsonArray).single() as JsonObject
        assertEquals(JsonPrimitive(true), cachedPending["body_available"])
        assertEquals("current-only proposal body", cachedPending.requiredText("plain_text"))

        val roundTrip = projectDocument(cached, NODE_ID)
            ?: error("Expected the proposed current body to survive cache round-trip")
        assertEquals(revisionId(23), roundTrip.current?.id)
        assertEquals("current-only proposal body", roundTrip.current?.plainText)
        assertTrue(
            documentSearchProjection(roundTrip).terms.joinToString(" ")
                .contains("current-only proposal body"),
        )
    }

    @Test
    fun conflictingInclusiveHeadersAndRepeatedListIdentitiesAreRejected() {
        val current = fullRevision(
            id = revisionId(24),
            nodeId = NODE_ID,
            isCurrent = true,
            sourceDigest = "a".repeat(64),
        )
        val conflictingDigest = summaryRevision(
            id = revisionId(24),
            nodeId = NODE_ID,
            createdAt = "2026-10-09T09:00:00Z",
            pageCount = 0,
            isCurrent = true,
            sourceDigest = "b".repeat(64),
        )
        val conflictingReviewState = summaryRevision(
            id = revisionId(24),
            nodeId = NODE_ID,
            createdAt = "2026-10-09T09:00:00Z",
            pageCount = 0,
            reviewState = "edited",
            isCurrent = true,
            sourceDigest = "a".repeat(64),
        )
        val conflictingNode = summaryRevision(
            id = revisionId(24),
            nodeId = otherNodeId(),
            createdAt = "2026-10-09T09:00:00Z",
            pageCount = 0,
            isCurrent = true,
            sourceDigest = "a".repeat(64),
        )
        val repeated = summaryRevision(
            id = revisionId(25),
            nodeId = NODE_ID,
            createdAt = "2026-10-08T10:00:00Z",
            pageCount = 1,
        )

        assertNull(
            projectDocument(
                document(current = current, history = listOf(conflictingDigest)),
                NODE_ID,
            ),
        )
        assertNull(
            projectDocument(
                document(current = current, history = listOf(conflictingReviewState)),
                NODE_ID,
            ),
        )
        assertNull(
            projectDocument(
                document(current = current, history = listOf(conflictingNode)),
                NODE_ID,
            ),
        )
        assertNull(projectDocument(document(history = listOf(repeated, repeated)), NODE_ID))
    }

    @Test
    fun preservesAcceptedCurrentAndBoundsPendingAndHistoryCache() {
        val current = fullRevision(
            id = revisionId(5),
            nodeId = NODE_ID,
            reviewState = "accepted",
            isCurrent = true,
            createdAt = "2026-10-09T10:00:00Z",
            plainText = "c".repeat(5 * 1024 * 1024),
        )
        val history = (0 until 25).map { index ->
            summaryRevision(
                id = revisionId(100 + index),
                nodeId = NODE_ID,
                createdAt = "2026-10-01T00:00:${index.toString().padStart(2, '0')}Z",
                pageCount = 7,
            )
        }
        val pending = listOf(
            fullRevision(
                id = revisionId(6),
                nodeId = NODE_ID,
                reviewState = "proposed",
                isCurrent = true,
                createdAt = "2026-10-09T11:00:00Z",
                plainText = "older proposal",
            ),
            fullRevision(
                id = revisionId(7),
                nodeId = NODE_ID,
                reviewState = "proposed",
                isCurrent = false,
                createdAt = "2026-10-09T12:00:00Z",
                plainText = "z".repeat(5 * 1024 * 1024),
            ),
        )

        val cached = boundedDocumentForCache(
            document(current = current, history = history, pending = pending),
            NODE_ID,
        ) as? JsonObject ?: error("Expected bounded document cache payload")
        val currentJson = cached["current"] as? JsonObject
            ?: error("Expected accepted current body")
        val historyJson = cached["revisions"] as? JsonArray
            ?: error("Expected historical summaries")
        val pendingJson = cached["pending_revisions"] as? JsonArray
            ?: error("Expected pending revisions")
        val latestPending = pendingJson.first() as? JsonObject
            ?: error("Expected latest pending summary or body")
        val olderPending = pendingJson.last() as? JsonObject
            ?: error("Expected older pending summary")

        assertEquals(revisionId(5), currentJson.requiredText("id"))
        assertEquals(20, historyJson.size)
        assertTrue(historyJson.all { (it as JsonObject).array("pages").isEmpty() })
        assertTrue(historyJson.all { (it as JsonObject).int("page_count") == 7 })
        assertEquals(revisionId(7), latestPending.requiredText("id"))
        assertEquals(JsonPrimitive(true), latestPending["body_available"])
        assertTrue(latestPending.requiredText("plain_text").length < 5 * 1024 * 1024)
        assertEquals(JsonPrimitive(false), olderPending["body_available"])
        assertEquals(JsonPrimitive(true), cached["history_is_partial"])
        assertTrue(
            currentJson.toString().toByteArray(StandardCharsets.UTF_8).size <=
                MAX_DOCUMENT_REVISION_CACHE_BYTES,
        )
        assertTrue(
            latestPending.toString().toByteArray(StandardCharsets.UTF_8).size <=
                MAX_DOCUMENT_REVISION_CACHE_BYTES,
        )

        val roundTrip = projectDocument(cached, NODE_ID) ?: error("Expected cached document")
        assertEquals(revisionId(5), roundTrip.current?.id)
        assertEquals(revisionId(7), roundTrip.pendingRevisions.first().id)
        assertTrue(roundTrip.cachePartial)
        val search = documentSearchProjection(roundTrip)
        assertTrue(search.isPartial)
        assertTrue(search.terms.sumOf(String::length) <= MAX_DOCUMENT_SEARCH_CHARS)
    }

    @Test
    fun staleCachedDetailVersionCannotExposeItsDocument() {
        val payload = document(
            current = fullRevision(
                id = revisionId(8),
                nodeId = NODE_ID,
                reviewState = "accepted",
                isCurrent = true,
                plainText = "old version body",
            ),
        )
        val detail = RemoteNodeDetail(
            id = NODE_ID,
            parentId = null,
            kind = RemoteNodeKind("item", "Item"),
            provisionalName = "Scanned record",
            description = null,
            recordState = "ready",
            version = 5,
            properties = buildJsonObject {},
            createdAt = "2026-10-09T10:00:00Z",
            updatedAt = "2026-10-09T10:01:00Z",
            archivedAt = null,
            documentPayload = payload,
        )
        val entity = SyncedNodeEntity(
            id = NODE_ID,
            workspaceId = WORKSPACE_ID,
            parentId = null,
            kindKey = "item",
            title = detail.provisionalName,
            recordState = detail.recordState,
            version = 4,
            detailJson = PrinterJson.format.encodeToString(detail),
            updatedAt = 1L,
        )

        val projected = projectSyncedCatalogueNodes(listOf(entity), emptyList()).single()

        assertFalse(projected.hasValidCachedDetail)
        assertNull(projected.document)
    }

    @Test
    fun sameNodeUuidInDifferentWorkspacesKeepsEachWorkspaceDocument() {
        val first = syncedNode(
            workspaceId = WORKSPACE_ID,
            revisionId = revisionId(10),
            body = "workspace one",
        )
        val second = syncedNode(
            workspaceId = otherWorkspaceId(),
            revisionId = revisionId(11),
            body = "workspace two",
        )

        val projected = projectSyncedCatalogueNodes(listOf(first, second), emptyList())

        assertEquals(
            revisionId(10),
            projected[0].document?.current?.id,
        )
        assertEquals(
            revisionId(11),
            projected[1].document?.current?.id,
        )
    }

    @Test
    fun rejectedOrSupersededRevisionsAreNeverSelected() {
        val rejected = fullRevision(
            id = revisionId(9),
            nodeId = NODE_ID,
            reviewState = "rejected",
            isCurrent = false,
        )

        val projected = projectDocument(document(current = rejected), NODE_ID)

        assertNotNull(projected)
        assertNull(projected?.current)
    }

    @Test
    fun cachedDocumentProjectionReusesUnchangedNodesAndMissesWhenAnyReadInputChanges() {
        val cache = DocumentProjectionCache()
        val entity = syncedNode(
            workspaceId = WORKSPACE_ID,
            revisionId = revisionId(20),
            body = "first body",
        )
        val first = projectSyncedCatalogueNodes(
            listOf(entity),
            emptyList(),
            documentCache = cache,
            cacheScope = "server-a|account-a|workspace-a",
        ).single()
        val repeated = projectSyncedCatalogueNodes(
            listOf(entity),
            emptyList(),
            documentCache = cache,
            cacheScope = "server-a|account-a|workspace-a",
        ).single()
        assertSame(first.document, repeated.document)
        assertEquals(1, cache.size)

        // Same node id and version, but changed cached detail must never reuse the document.
        val changedDetail = entity.copy(
            detailJson = entity.detailJson.replace("first body", "changed body"),
        )
        val changed = projectSyncedCatalogueNodes(
            listOf(changedDetail),
            emptyList(),
            documentCache = cache,
            cacheScope = "server-a|account-a|workspace-a",
        ).single()
        assertNotSame(first.document, changed.document)
        assertEquals("changed body", changed.document?.current?.plainText)

        // A workspace change is a different key and a different document.
        val otherWorkspace = syncedNode(
            workspaceId = otherWorkspaceId(),
            revisionId = revisionId(21),
            body = "workspace two",
        )
        val other = projectSyncedCatalogueNodes(
            listOf(otherWorkspace),
            emptyList(),
            documentCache = cache,
            cacheScope = "server-a|account-a|workspace-a",
        ).single()
        assertNotSame(first.document, other.document)
        assertEquals("workspace two", other.document?.current?.plainText)

        // A changed account or server scope drops everything retained for the old scope.
        val otherScope = projectSyncedCatalogueNodes(
            listOf(entity),
            emptyList(),
            documentCache = cache,
            cacheScope = "server-b|account-b|workspace-a",
        ).single()
        assertNotSame(first.document, otherScope.document)
        assertEquals(1, cache.size)

        // A scope change with no nodes to project (sign-out) still drops old documents.
        assertTrue(
            projectSyncedCatalogueNodes(
                emptyList(),
                emptyList(),
                documentCache = cache,
                cacheScope = "server-c|account-c|workspace-a",
            ).isEmpty(),
        )
        assertEquals(0, cache.size)
        val afterClear = projectSyncedCatalogueNodes(
            listOf(entity),
            emptyList(),
            documentCache = cache,
            cacheScope = "server-b|account-b|workspace-a",
        ).single()
        assertNotSame(otherScope.document, afterClear.document)

        // The cache is bounded: an evicted node is projected again rather than retained.
        val bounded = DocumentProjectionCache(maxEntries = 2)
        val computations = mutableListOf<String>()
        fun project(id: String) = bounded.project(
            scope = "scope",
            workspaceId = "workspace",
            nodeId = id,
            version = 1,
            kindKey = "item",
            detailJson = "detail-$id",
        ) {
            computations += id
            null
        }
        project("a")
        project("b")
        project("a")
        project("c")
        project("b")
        assertEquals(listOf("a", "b", "c", "b"), computations)
        assertEquals(2, bounded.size)
    }

    private fun document(
        current: JsonObject? = null,
        history: List<JsonObject> = emptyList(),
        pending: List<JsonObject> = emptyList(),
    ) = buildJsonObject {
        put("current", current ?: JsonNull)
        put("revisions", JsonArray(history))
        put("pending_revisions", JsonArray(pending))
    }

    private fun fullRevision(
        id: String,
        nodeId: String,
        reviewState: String = "accepted",
        isCurrent: Boolean = true,
        createdAt: String = "2026-10-09T09:00:00Z",
        sources: List<JsonObject> = emptyList(),
        pages: List<JsonObject> = emptyList(),
        pageCount: Int = sources.size,
        plainText: String = "",
        sourceDigest: String = "a".repeat(64),
        metadata: JsonObject = buildJsonObject {},
        extra: JsonObject = buildJsonObject {},
    ) = buildJsonObject {
        put("id", id)
        put("node_id", nodeId)
        put("supersedes_id", JsonNull)
        put("stage_run_id", JsonNull)
        put("source_kind", "model")
        put("review_state", reviewState)
        put("is_current", isCurrent)
        put("completeness", "complete")
        put("created_at", createdAt)
        put("source_digest", sourceDigest)
        put("source_manifest", JsonArray(sources))
        put("metadata", metadata)
        put("pages", JsonArray(pages))
        put("page_count", pageCount)
        put("plain_text", plainText)
        extra.forEach { (key, value) -> put(key, value) }
    }

    private fun summaryRevision(
        id: String,
        nodeId: String,
        createdAt: String,
        pageCount: Int,
        reviewState: String = "accepted",
        isCurrent: Boolean = false,
        sourceDigest: String = "b".repeat(64),
    ) = buildJsonObject {
        put("id", id)
        put("node_id", nodeId)
        put("supersedes_id", JsonNull)
        put("stage_run_id", JsonNull)
        put("source_kind", "model")
        put("review_state", reviewState)
        put("is_current", isCurrent)
        put("completeness", "complete")
        put("created_at", createdAt)
        put("source_digest", sourceDigest)
        put("page_count", pageCount)
        put("body_available", false)
        put("pages", JsonArray(emptyList()))
        put("plain_text", "")
    }

    private fun source(position: Int, observationId: String, mediaId: String) = buildJsonObject {
        put("page_id", pageId(position))
        put("observation_id", observationId)
        put("media_asset_id", mediaId)
        put("original_sha256", "c".repeat(64))
        put("position", position)
    }

    private fun page(index: Int, text: String, status: String = "readable", html: String? = null) =
        buildJsonObject {
            put("page_id", pageId(index))
            put("status", status)
            put("html", html?.let(::JsonPrimitive) ?: JsonNull)
            put("markdown", JsonNull)
            put("plain_text", text)
            putJsonArray("uncertainties") { }
        }

    private fun pageId(index: Int) =
        "01990000-0000-7000-8000-${index.toString(16).padStart(12, '0')}"

    private fun revisionId(index: Int) =
        "01991111-0000-7000-8000-${index.toString(16).padStart(12, '0')}"

    private fun otherNodeId() = "01992222-0000-7000-8000-000000000099"

    private fun otherWorkspaceId() = "01994444-0000-7000-8000-000000000002"

    private fun syncedNode(
        workspaceId: String,
        revisionId: String,
        body: String,
    ): SyncedNodeEntity {
        val detail = RemoteNodeDetail(
            id = NODE_ID,
            parentId = null,
            kind = RemoteNodeKind("item", "Item"),
            provisionalName = "Scanned record",
            description = null,
            recordState = "ready",
            version = 5,
            properties = buildJsonObject {},
            createdAt = "2026-10-09T10:00:00Z",
            updatedAt = "2026-10-09T10:01:00Z",
            archivedAt = null,
            documentPayload = document(
                current = fullRevision(
                    id = revisionId,
                    nodeId = NODE_ID,
                    reviewState = "accepted",
                    isCurrent = true,
                    plainText = body,
                ),
            ),
        )
        return SyncedNodeEntity(
            id = NODE_ID,
            workspaceId = workspaceId,
            parentId = null,
            kindKey = "item",
            title = detail.provisionalName,
            recordState = detail.recordState,
            version = detail.version,
            detailJson = PrinterJson.format.encodeToString(detail),
            updatedAt = 1L,
        )
    }

    private fun JsonObject.requiredText(key: String): String =
        this[key]?.let { (it as JsonPrimitive).content } ?: error("Missing $key")

    private fun JsonObject.array(key: String): JsonArray =
        this[key] as? JsonArray ?: error("Missing $key array")

    private fun JsonObject.int(key: String): Int =
        (this[key] as? JsonPrimitive)?.content?.toInt() ?: error("Missing $key integer")

    private companion object {
        const val NODE_ID = "01993333-0000-7000-8000-000000000001"
        const val WORKSPACE_ID = "01994444-0000-7000-8000-000000000001"
        const val OBSERVATION_ID = "01995555-0000-7000-8000-000000000001"
        const val MEDIA_ID = "01996666-0000-7000-8000-000000000001"
    }
}
