package io.github.lukaszliniewicz.pandary.data.search

import io.github.lukaszliniewicz.pandary.domain.CatalogueCategoryAssignment
import io.github.lukaszliniewicz.pandary.domain.CatalogueCropDerivativeState
import io.github.lukaszliniewicz.pandary.domain.CatalogueCropDerivativeStatus
import io.github.lukaszliniewicz.pandary.domain.CatalogueEntry
import io.github.lukaszliniewicz.pandary.domain.CatalogueEntrySource
import io.github.lukaszliniewicz.pandary.domain.CatalogueEvidenceAudio
import io.github.lukaszliniewicz.pandary.domain.CatalogueObservationNoteEvidence
import io.github.lukaszliniewicz.pandary.domain.CatalogueScope
import io.github.lukaszliniewicz.pandary.domain.CatalogueTranscriptEvidence
import io.github.lukaszliniewicz.pandary.domain.CatalogueTranscriptKind
import io.github.lukaszliniewicz.pandary.domain.RecordState
import io.github.lukaszliniewicz.pandary.printing.PrinterJson
import io.github.lukaszliniewicz.pandary.sync.StoredServerSession
import java.util.concurrent.TimeUnit
import kotlinx.coroutines.awaitCancellation
import kotlinx.coroutines.runBlocking
import kotlinx.serialization.encodeToString
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import okhttp3.OkHttpClient
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import okhttp3.mockwebserver.SocketPolicy
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test

class CatalogueSearchRepositoryTest {
    private lateinit var server: MockWebServer

    @Before
    fun startServer() {
        server = MockWebServer()
        server.start()
    }

    @After
    fun stopServer() {
        server.shutdown()
    }

    @Test
    fun projectsServerRankingAndKeepsLocalEvidenceAndPendingCaptures() = runBlocking {
        val cached = entry(
            id = "canonical",
            source = CatalogueEntrySource.Canonical,
            title = "Cached wrench",
            localNote = "keep this note",
            localPhotoPath = "/phone/wrench.jpg",
            canonicalObservationNotes = listOf("note recorded on another phone"),
            canonicalObservationEvidence = listOf(
                CatalogueObservationNoteEvidence(
                    observationId = "00000000-0000-0000-0000-000000000101",
                    text = "note recorded on another phone",
                ),
            ),
            evidenceAudio = listOf(
                CatalogueEvidenceAudio(
                    mediaId = "00000000-0000-0000-0000-000000000102",
                    observationId = "00000000-0000-0000-0000-000000000101",
                    mimeType = "audio/mp4",
                    role = "original",
                    position = 0,
                    localPath = null,
                ),
            ),
            transcriptHistory = listOf(
                CatalogueTranscriptEvidence(
                    id = "00000000-0000-0000-0000-000000000103",
                    observationId = "00000000-0000-0000-0000-000000000101",
                    value = "generated transcription",
                    sourceKind = "model",
                    confidence = 0.9,
                    reviewState = "accepted",
                    stageRunId = null,
                    supersedesId = null,
                    isCurrent = true,
                    createdAt = "2026-08-13T10:00:00Z",
                    transcriptKind = CatalogueTranscriptKind.Generated,
                ),
            ),
            transcriptHistoryCount = 2,
            transcriptHistoryTruncated = true,
            transcriptHistoryIsPartial = true,
            cropDerivativeStatus = CatalogueCropDerivativeStatus(
                state = CatalogueCropDerivativeState.Ready,
                activeRepresentative = false,
            ),
        )
        val pending = entry(
            id = "pending",
            source = CatalogueEntrySource.Local,
            title = "Unsent red wrench",
        )
        server.enqueue(
            jsonResponse(
                emptyResponse(
                    results = listOf(
                        remoteResult(
                            id = "canonical",
                            title = "Server-ranked adjustable wrench",
                            score = 0.42,
                        ),
                    ),
                ),
            ),
        )

        val outcome = repository().searchText(
            request = CatalogueTextSearchRequest("red wrench"),
            scope = CatalogueScope.Everything,
            localCorpus = listOf(cached, pending),
            activeWorkspaceId = WORKSPACE_ID,
        )

        assertEquals(CatalogueSearchOrigin.Server, outcome.origin)
        assertEquals(listOf("canonical", "pending"), outcome.entries.map(CatalogueEntry::id))
        with(outcome.entries.first()) {
            assertEquals("Server-ranked adjustable wrench", title)
            assertEquals("keep this note", localNote)
            assertEquals("/phone/wrench.jpg", localPhotoPath)
            assertEquals(listOf("note recorded on another phone"), canonicalObservationNotes)
            assertEquals(
                "00000000-0000-0000-0000-000000000101",
                canonicalObservationEvidence.single().observationId,
            )
            assertEquals("00000000-0000-0000-0000-000000000102", evidenceAudio.single().mediaId)
            assertEquals("generated transcription", transcriptHistory.single().value)
            assertEquals(2, transcriptHistoryCount)
            assertTrue(transcriptHistoryTruncated)
            assertTrue(transcriptHistoryIsPartial)
            assertEquals(CatalogueCropDerivativeState.Ready, cropDerivativeStatus?.state)
            assertEquals(false, cropDerivativeStatus?.activeRepresentative)
            assertEquals(0.42, score)
            assertEquals(listOf("full_text"), matchReasons)
            assertTrue(isCachedCanonical)
        }
        assertEquals(CatalogueEntrySource.Local, outcome.entries.last().source)
    }

    @Test
    fun remoteResultDoesNotResurrectStaleLocalCategoryAuthority() = runBlocking {
        val staleCategory = CatalogueCategoryAssignment(
            categoryId = "category-old",
            stableKey = "old",
            displayName = "Old category",
            fullPath = listOf("Old category"),
            governanceState = "governed",
            reviewState = "accepted",
            isCanonical = true,
        )
        val cached = entry(
            id = "canonical",
            source = CatalogueEntrySource.Canonical,
            title = "Cached item",
            categories = listOf(staleCategory),
            searchTerms = listOf("Old category", "retained note"),
        )
        server.enqueue(
            jsonResponse(
                emptyResponse(
                    results = listOf(
                        remoteResult(
                            id = "canonical",
                            title = "Server item",
                            score = 1.0,
                            taxonomyPaths = emptyList(),
                        ),
                    ),
                ),
            ),
        )

        val outcome = repository().searchText(
            request = CatalogueTextSearchRequest("server item"),
            scope = CatalogueScope.Everything,
            localCorpus = listOf(cached),
            activeWorkspaceId = WORKSPACE_ID,
        )

        val result = outcome.entries.single()
        assertTrue(result.categories.isEmpty())
        assertTrue("Old category" !in result.searchTerms)
        assertTrue("retained note" in result.searchTerms)
    }

    @Test
    fun unauthorizedSearchFallsBackToTheWorkspaceLocalCorpus() = runBlocking {
        server.enqueue(MockResponse().setResponseCode(401).setBody("{\"detail\":\"expired\"}"))
        val local = entry(title = "Local cable")
        val outcome = repository(refresh = { null }).searchText(
            request = CatalogueTextSearchRequest("cable"),
            scope = CatalogueScope.Everything,
            localCorpus = listOf(local),
            activeWorkspaceId = WORKSPACE_ID,
        )

        assertEquals(CatalogueSearchOrigin.LocalUnauthorized, outcome.origin)
        assertEquals(listOf(local), outcome.entries)
        assertTrue(outcome.detail.orEmpty().contains("expired"))
    }

    @Test
    fun unauthorizedSearchRefreshesOnceAndRetriesWithTheRotatedAccessToken() = runBlocking {
        server.enqueue(MockResponse().setResponseCode(401).setBody("{\"detail\":\"expired\"}"))
        server.enqueue(jsonResponse(emptyResponse()))

        val outcome = repository(
            refresh = { session(accessToken = "rotated-token") },
        ).searchText(
            request = CatalogueTextSearchRequest("cable"),
            scope = CatalogueScope.Everything,
            localCorpus = emptyList(),
            activeWorkspaceId = WORKSPACE_ID,
        )

        assertEquals(CatalogueSearchOrigin.Server, outcome.origin)
        assertEquals("Bearer token", server.takeRequest().getHeader("Authorization"))
        assertEquals("Bearer rotated-token", server.takeRequest().getHeader("Authorization"))
        assertEquals(2, server.requestCount)
    }

    @Test
    fun stalledRefreshIsCoveredByTheWholeSearchDeadline() = runBlocking {
        server.enqueue(MockResponse().setResponseCode(401).setBody("{\"detail\":\"expired\"}"))
        val local = entry(title = "Local cable")
        val started = System.nanoTime()

        val outcome = repository(
            // A cold JVM may spend more than 200 ms initialising OkHttp before the
            // local 401 reaches MockWebServer. Keep the deadline short enough to
            // exercise the stalled refresh, but long enough to observe that first
            // request deterministically on shared/loaded development hosts.
            requestTimeoutMillis = 2_000,
            refresh = { awaitCancellation() },
        ).searchText(
            request = CatalogueTextSearchRequest("cable"),
            scope = CatalogueScope.Everything,
            localCorpus = listOf(local),
            activeWorkspaceId = WORKSPACE_ID,
        )

        val elapsedMillis = TimeUnit.NANOSECONDS.toMillis(System.nanoTime() - started)
        assertEquals(CatalogueSearchOrigin.LocalOffline, outcome.origin)
        assertEquals(listOf(local), outcome.entries)
        assertTrue("refresh timeout took ${elapsedMillis}ms", elapsedMillis < 5_000)
        assertTrue(outcome.detail.orEmpty().contains("timed out"))
        assertEquals(1, server.requestCount)
    }

    @Test
    fun refreshedWorkspaceMismatchBlocksTheRetry() = runBlocking {
        server.enqueue(MockResponse().setResponseCode(401).setBody("{\"detail\":\"expired\"}"))
        val local = entry(title = "Workspace A cable")

        val outcome = repository(
            refresh = { session(workspaceId = "workspace-b", accessToken = "rotated-token") },
        ).searchText(
            request = CatalogueTextSearchRequest("cable"),
            scope = CatalogueScope.Everything,
            localCorpus = listOf(local),
            activeWorkspaceId = WORKSPACE_ID,
        )

        assertEquals(CatalogueSearchOrigin.LocalWorkspaceMismatch, outcome.origin)
        assertEquals(listOf(local), outcome.entries)
        assertEquals(1, server.requestCount)
    }

    @Test
    fun disconnectedNetworkFallsBackWithoutRetrying() = runBlocking {
        server.enqueue(MockResponse().setSocketPolicy(SocketPolicy.DISCONNECT_AT_START))
        val local = entry(title = "Local cable")
        val outcome = repository().searchText(
            request = CatalogueTextSearchRequest("cable"),
            scope = CatalogueScope.Everything,
            localCorpus = listOf(local),
            activeWorkspaceId = WORKSPACE_ID,
        )

        assertEquals(CatalogueSearchOrigin.LocalOffline, outcome.origin)
        assertEquals(listOf(local), outcome.entries)
        assertEquals(1, server.requestCount)
    }

    @Test
    fun timeoutIsBoundedAndFallsBackToLocalSearch() = runBlocking {
        server.enqueue(MockResponse().setSocketPolicy(SocketPolicy.NO_RESPONSE))
        val local = entry(title = "Local cable")
        val started = System.nanoTime()

        val outcome = repository(callTimeoutMillis = 150).searchText(
            request = CatalogueTextSearchRequest("cable"),
            scope = CatalogueScope.Everything,
            localCorpus = listOf(local),
            activeWorkspaceId = WORKSPACE_ID,
        )

        val elapsedMillis = TimeUnit.NANOSECONDS.toMillis(System.nanoTime() - started)
        assertEquals(CatalogueSearchOrigin.LocalOffline, outcome.origin)
        assertEquals(listOf(local), outcome.entries)
        assertTrue("timeout took ${elapsedMillis}ms", elapsedMillis < 2_000)
        assertTrue(outcome.detail.orEmpty().contains("timed out"))
    }

    @Test
    fun exposesTheNextServerOffsetWithoutCountingLocalPendingRows() = runBlocking {
        server.enqueue(
            jsonResponse(
                emptyResponse(
                    results = listOf(remoteResult("canonical", "Server wrench", 0.8)),
                    limit = 100,
                    offset = 200,
                    hasMore = true,
                ),
            ),
        )
        val pending = entry(
            id = "pending",
            source = CatalogueEntrySource.Local,
            title = "Unsent wrench",
        )

        val outcome = repository().searchText(
            request = CatalogueTextSearchRequest("wrench", offset = 200),
            scope = CatalogueScope.Everything,
            localCorpus = listOf(pending),
            activeWorkspaceId = WORKSPACE_ID,
        )

        assertTrue(outcome.hasMore)
        assertEquals(300, outcome.nextOffset)
        assertEquals(listOf("canonical", "pending"), outcome.entries.map(CatalogueEntry::id))
    }

    @Test
    fun blankServerPageDoesNotAppendUnrankedCanonicalCacheAheadOfPagination() = runBlocking {
        server.enqueue(
            jsonResponse(
                emptyResponse(
                    results = listOf(remoteResult("server-first", "Server first", 0.8)),
                    limit = 1,
                    hasMore = true,
                ),
            ),
        )
        val unrankedCached = entry(
            id = "later-canonical",
            source = CatalogueEntrySource.Canonical,
            title = "Later cached record",
        )
        val pending = entry(
            id = "pending",
            source = CatalogueEntrySource.Local,
            title = "Unsent record",
        )

        val outcome = repository().searchText(
            request = CatalogueTextSearchRequest("", limit = 1),
            scope = CatalogueScope.Everything,
            localCorpus = listOf(unrankedCached, pending),
            activeWorkspaceId = WORKSPACE_ID,
        )

        assertEquals(listOf("server-first", "pending"), outcome.entries.map(CatalogueEntry::id))
        assertEquals(1, outcome.nextOffset)
    }

    @Test
    fun unavailableEmbeddingFallsBackToTheCanonicalLocalSearch() = runBlocking {
        server.enqueue(
            jsonResponse(
                emptyResponse(
                    requested = "semantic",
                    applied = "lexical",
                    semanticState = "unavailable",
                    semanticDetail = "No active text or multimodal embedding projection",
                ),
            ),
        )
        val local = entry(title = "Amber drinking glass")

        val outcome = repository().searchText(
            request = CatalogueTextSearchRequest(
                query = "amber glass",
                mode = CatalogueSearchMode.Semantic,
                semanticSources = setOf(CatalogueSemanticSource.Description),
            ),
            scope = CatalogueScope.Everything,
            localCorpus = listOf(local),
            activeWorkspaceId = WORKSPACE_ID,
        )

        assertEquals(CatalogueSearchOrigin.LocalSemanticUnavailable, outcome.origin)
        assertEquals(listOf(local), outcome.entries)
        assertTrue(outcome.detail.orEmpty().contains("No active"))
    }

    @Test
    fun unavailableImageEmbeddingKeepsCachedAndPendingRecordsVisible() = runBlocking {
        server.enqueue(
            jsonResponse(
                emptyResponse(
                    requested = "image",
                    applied = "image",
                    semanticState = "unavailable",
                    semanticDetail = "No active image or multimodal embedding projection",
                ),
            ),
        )
        val cached = entry(id = "cached", title = "Cached glass")
        val pending = entry(
            id = "pending",
            source = CatalogueEntrySource.Local,
            title = "Unsent photo",
        )

        val outcome = repository().searchImage(
            request = CatalogueImageSearchRequest(byteArrayOf(1, 2), "image/jpeg"),
            scope = CatalogueScope.Everything,
            localCorpus = listOf(cached, pending),
            activeWorkspaceId = WORKSPACE_ID,
        )

        assertEquals(CatalogueSearchOrigin.LocalSemanticUnavailable, outcome.origin)
        assertEquals(listOf("cached", "pending"), outcome.entries.map(CatalogueEntry::id))
        assertTrue(outcome.detail.orEmpty().contains("No active image"))
    }

    @Test
    fun successfulImageSearchDoesNotPresentUnrelatedPendingCapturesAsMatches() = runBlocking {
        server.enqueue(
            jsonResponse(
                emptyResponse(
                    requested = "image",
                    applied = "image",
                    results = listOf(
                        remoteResult(
                            id = "matched",
                            title = "Matching amber glass",
                            score = 0.91,
                        ),
                    ),
                ),
            ),
        )
        val cachedMatch = entry(id = "matched", title = "Cached glass")
        val unrelatedPending = entry(
            id = "pending",
            source = CatalogueEntrySource.Local,
            title = "Unsent box note",
        )

        val outcome = repository().searchImage(
            request = CatalogueImageSearchRequest(byteArrayOf(1, 2), "image/jpeg"),
            scope = CatalogueScope.Everything,
            localCorpus = listOf(cachedMatch, unrelatedPending),
            activeWorkspaceId = WORKSPACE_ID,
        )

        assertEquals(CatalogueSearchOrigin.Server, outcome.origin)
        assertEquals(listOf("matched"), outcome.entries.map(CatalogueEntry::id))
    }

    @Test
    fun unsentTextAndImageSearchesNeverTransmitTheirQueryOrPhoto() = runBlocking {
        val pending = entry(
            id = "pending",
            source = CatalogueEntrySource.Local,
            title = "Private unsent wrench",
        )
        val repository = repository()

        val text = repository.searchText(
            request = CatalogueTextSearchRequest("private wrench"),
            scope = CatalogueScope.Unsent,
            localCorpus = listOf(pending),
            activeWorkspaceId = WORKSPACE_ID,
        )
        val image = repository.searchImage(
            request = CatalogueImageSearchRequest(byteArrayOf(9, 8, 7), "image/jpeg"),
            scope = CatalogueScope.Unsent,
            localCorpus = listOf(pending),
            activeWorkspaceId = WORKSPACE_ID,
        )

        assertEquals(CatalogueSearchOrigin.LocalScopeOnly, text.origin)
        assertEquals(CatalogueSearchOrigin.LocalScopeOnly, image.origin)
        assertEquals(listOf(pending), text.entries)
        assertEquals(listOf(pending), image.entries)
        assertEquals(0, server.requestCount)
    }

    @Test
    fun workspaceMismatchBlocksTheRequestBeforeItCanLeak() = runBlocking {
        val local = entry(title = "Workspace A cable")
        val outcome = repository(sessionWorkspaceId = "workspace-b").searchText(
            request = CatalogueTextSearchRequest("cable"),
            scope = CatalogueScope.Everything,
            localCorpus = listOf(local),
            activeWorkspaceId = WORKSPACE_ID,
        )

        assertEquals(CatalogueSearchOrigin.LocalWorkspaceMismatch, outcome.origin)
        assertEquals(listOf(local), outcome.entries)
        assertEquals(0, server.requestCount)
    }

    @Test
    fun archivedScopeIsFailClosedLocalForTextAndImageSearch() = runBlocking {
        val archived = entry(id = "archived", title = "Retired lantern").copy(
            state = RecordState.Archived,
            isArchived = true,
        )

        val text = repository().searchText(
            request = CatalogueTextSearchRequest("retired", mode = CatalogueSearchMode.Semantic),
            scope = CatalogueScope.Archived,
            localCorpus = listOf(archived),
            activeWorkspaceId = WORKSPACE_ID,
        )
        val image = repository().searchImage(
            request = CatalogueImageSearchRequest(byteArrayOf(7, 8, 9), "image/jpeg"),
            scope = CatalogueScope.Archived,
            localCorpus = listOf(archived),
            activeWorkspaceId = WORKSPACE_ID,
        )

        assertEquals(CatalogueSearchOrigin.LocalScopeOnly, text.origin)
        assertEquals(CatalogueSearchOrigin.LocalScopeOnly, image.origin)
        assertEquals(listOf(archived), text.entries)
        assertEquals(listOf(archived), image.entries)
        assertTrue(text.detail.orEmpty().contains("no query was sent"))
        assertTrue(image.detail.orEmpty().contains("no image was sent"))
        assertEquals(0, server.requestCount)
    }

    @Test
    fun remoteOnlySearchRowsDoNotInventCanonicalObservationNotes() = runBlocking {
        server.enqueue(
            jsonResponse(
                emptyResponse(
                    results = listOf(remoteResult("remote-only", "Remote wrench", 0.8)),
                ),
            ),
        )

        val outcome = repository().searchText(
            request = CatalogueTextSearchRequest("wrench"),
            scope = CatalogueScope.Everything,
            localCorpus = emptyList(),
            activeWorkspaceId = WORKSPACE_ID,
        )

        assertEquals(emptyList<String>(), outcome.entries.single().canonicalObservationNotes)
        assertTrue(!outcome.entries.single().isCachedCanonical)
    }

    private fun repository(
        sessionWorkspaceId: String = WORKSPACE_ID,
        callTimeoutMillis: Long = 1_000,
        requestTimeoutMillis: Long = 2_000,
        refresh: suspend (String) -> StoredServerSession? = { null },
    ): CatalogueSearchRepository {
        val session = session(sessionWorkspaceId)
        val client = OkHttpClient.Builder()
            .callTimeout(callTimeoutMillis, TimeUnit.MILLISECONDS)
            .connectTimeout(callTimeoutMillis, TimeUnit.MILLISECONDS)
            .readTimeout(callTimeoutMillis, TimeUnit.MILLISECONDS)
            .retryOnConnectionFailure(false)
            .build()
        return CatalogueSearchRepository(
            activeSession = { session },
            refreshAfterUnauthorized = refresh,
            apiFactory = { active ->
                PandaryCatalogueSearchApi(active.serverUrl, active.accessToken, client)
            },
            requestTimeoutMillis = requestTimeoutMillis,
        )
    }

    private fun session(workspaceId: String = WORKSPACE_ID, accessToken: String = "token") =
        StoredServerSession(
            serverUrl = server.url("/").toString(),
            accessToken = accessToken,
            expiresAt = Long.MAX_VALUE,
            accountEmail = "person@example.test",
            workspaceName = "Test workspace",
            workspaceId = workspaceId,
        )

    private fun entry(
        id: String = "local",
        source: CatalogueEntrySource = CatalogueEntrySource.Canonical,
        title: String,
        localNote: String? = null,
        localPhotoPath: String? = null,
        canonicalObservationNotes: List<String> = emptyList(),
        canonicalObservationEvidence: List<CatalogueObservationNoteEvidence> = emptyList(),
        evidenceAudio: List<CatalogueEvidenceAudio> = emptyList(),
        transcriptHistory: List<CatalogueTranscriptEvidence> = emptyList(),
        transcriptHistoryCount: Int = transcriptHistory.size,
        transcriptHistoryTruncated: Boolean = false,
        transcriptHistoryIsPartial: Boolean = false,
        cropDerivativeStatus: CatalogueCropDerivativeStatus? = null,
        categories: List<CatalogueCategoryAssignment> = emptyList(),
        searchTerms: List<String> = emptyList(),
    ) = CatalogueEntry(
        id = id,
        source = source,
        title = title,
        kindKey = "item",
        kindLabel = "Item",
        state = if (source == CatalogueEntrySource.Local) {
            RecordState.WaitingToUpload
        } else {
            RecordState.Ready
        },
        locationBreadcrumb = "Home › Garage",
        description = null,
        localNote = localNote,
        quantity = null,
        localPhotoPath = localPhotoPath,
        representativeMediaId = null,
        representativeMediaUrl = null,
        audioPath = null,
        labels = emptyList(),
        tags = emptyList(),
        facts = emptyList(),
        searchTerms = searchTerms,
        sortTimestamp = 10,
        canonicalObservationNotes = canonicalObservationNotes,
        canonicalObservationEvidence = canonicalObservationEvidence,
        evidenceAudio = evidenceAudio,
        evidenceAudioCount = evidenceAudio.size,
        transcriptHistory = transcriptHistory,
        transcriptHistoryCount = transcriptHistoryCount,
        transcriptHistoryTruncated = transcriptHistoryTruncated,
        transcriptHistoryIsPartial = transcriptHistoryIsPartial,
        cropDerivativeStatus = cropDerivativeStatus,
        categories = categories,
    )

    private companion object {
        const val WORKSPACE_ID = "workspace-a"
    }
}

internal fun emptyResponse(
    requested: String = "lexical",
    applied: String = requested,
    semanticState: String = if (requested == "lexical") "not_requested" else "ready",
    semanticDetail: String? = null,
    results: List<RemoteCatalogueSearchResult> = emptyList(),
    limit: Int = 100,
    offset: Int = 0,
    hasMore: Boolean = false,
) = RemoteCatalogueSearchResponse(
    query = "query",
    requestedMode = requested,
    appliedMode = applied,
    semanticState = semanticState,
    semanticDetail = semanticDetail,
    results = results,
    limit = limit,
    offset = offset,
    hasMore = hasMore,
)

private fun remoteResult(
    id: String,
    title: String,
    score: Double,
    taxonomyPaths: List<kotlinx.serialization.json.JsonElement> = listOf(JsonPrimitive("Tools")),
) = RemoteCatalogueSearchResult(
    id = id,
    parentId = "garage",
    kind = RemoteCatalogueKind(
        id = "kind-item",
        key = "item",
        displayName = "Item",
        usuallyPortable = true,
    ),
    title = title,
    description = "Chrome vanadium steel",
    recordState = "ready",
    version = 4,
    breadcrumb = listOf(
        RemoteCatalogueBreadcrumb("home", "Home", "house"),
        RemoteCatalogueBreadcrumb("garage", "Garage", "room"),
        RemoteCatalogueBreadcrumb(id, title, "item"),
    ),
    representativeMediaId = "media-1",
    taxonomyPaths = taxonomyPaths,
    attributes = buildJsonObject { put("material", "steel") },
    tags = listOf(JsonPrimitive("repair")),
    score = score,
    matchReasons = listOf("full_text"),
    createdAt = "2026-08-08T10:00:00Z",
    updatedAt = "2026-08-08T11:00:00Z",
)

internal fun jsonResponse(response: RemoteCatalogueSearchResponse): MockResponse = MockResponse()
    .setResponseCode(200)
    .setHeader("Content-Type", "application/json")
    .setBody(PrinterJson.format.encodeToString(response))
