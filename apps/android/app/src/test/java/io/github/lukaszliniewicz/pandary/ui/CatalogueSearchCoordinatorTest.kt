package io.github.lukaszliniewicz.pandary.ui

import io.github.lukaszliniewicz.pandary.data.search.CatalogueImageSearchRequest
import io.github.lukaszliniewicz.pandary.data.search.CatalogueSearchApi
import io.github.lukaszliniewicz.pandary.data.search.CatalogueSearchMode
import io.github.lukaszliniewicz.pandary.data.search.CatalogueSearchRepository
import io.github.lukaszliniewicz.pandary.data.search.CatalogueSemanticSource
import io.github.lukaszliniewicz.pandary.data.search.CatalogueTextSearchRequest
import io.github.lukaszliniewicz.pandary.data.search.RemoteCatalogueSearchResponse
import io.github.lukaszliniewicz.pandary.domain.CatalogueFilterOperator
import io.github.lukaszliniewicz.pandary.domain.CataloguePropertyFilter
import io.github.lukaszliniewicz.pandary.domain.CatalogueScope
import io.github.lukaszliniewicz.pandary.domain.PandarySnapshot
import io.github.lukaszliniewicz.pandary.sync.StoredServerSession
import java.util.concurrent.atomic.AtomicReference
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.NonCancellable
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.withContext
import kotlinx.coroutines.withTimeout
import kotlinx.serialization.json.JsonPrimitive
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertSame
import org.junit.Assert.assertTrue
import org.junit.Test

class CatalogueSearchCoordinatorTest {
    @Test
    fun lastImagePageKeepsItsBytesForFilterRefinementAndTextReleasesThem() = runBlocking {
        val requests = Channel<CatalogueImageSearchRequest>(Channel.UNLIMITED)
        val api = api { request ->
            requests.send(request)
            response("image")
        }
        withCoordinator(api) { coordinator, _ ->
            val bytes = byteArrayOf(1, 2, 3)
            coordinator.searchImage(bytes, "image/png", "album.png", CatalogueScope.Everything)
            val initial = withTimeout(5_000) { requests.receive() }
            awaitCompleted(coordinator)
            assertFalse(coordinator.state.value.hasMore)
            assertTrue(coordinator.state.value.retainedImageQuery)
            val filters = listOf(
                CataloguePropertyFilter(
                    "colour",
                    CatalogueFilterOperator.Equal,
                    JsonPrimitive("red"),
                ),
            )
            assertTrue(
                coordinator.refineImage(CatalogueScope.Items, "stamps", "grandpa", filters, "rare"),
            )
            val refined = withTimeout(5_000) { requests.receive() }
            awaitCompleted(coordinator)
            assertSame(initial.bytes, refined.bytes)
            assertEquals(0, refined.offset)
            assertEquals("stamps", refined.categoryId)
            assertEquals("grandpa", refined.collectionId)
            assertEquals(filters, refined.propertyFilters)
            assertEquals("rare", refined.tag)
            coordinator.searchText(
                "stamp",
                CatalogueSearchMode.Lexical,
                CatalogueSemanticSource.entries.toSet(),
                CatalogueScope.Everything,
            )
            awaitCompleted(coordinator)
            assertFalse(coordinator.state.value.retainedImageQuery)
            assertFalse(
                coordinator.refineImage(CatalogueScope.Items, null, null, emptyList(), null),
            )
        }
    }

    @Test
    fun imagePagingKeepsCriteriaAndLastPageCanStillBeRefined() = runBlocking {
        val requests = Channel<CatalogueImageSearchRequest>(Channel.UNLIMITED)
        val api = api { request ->
            requests.send(request)
            response("image", hasMore = request.offset == 0)
        }
        withCoordinator(api) { coordinator, _ ->
            val filters = listOf(
                CataloguePropertyFilter(
                    "quantity",
                    CatalogueFilterOperator.AtLeast,
                    JsonPrimitive(2),
                ),
            )
            coordinator.searchImage(
                byteArrayOf(1),
                "image/png",
                "album.png",
                CatalogueScope.Items,
                "stamps",
                "grandpa",
                filters,
                "rare",
            )
            withTimeout(5_000) { requests.receive() }
            awaitCompleted(coordinator)
            coordinator.loadMore()
            val page = withTimeout(5_000) { requests.receive() }
            awaitCompleted(coordinator)
            assertEquals(100, page.offset)
            assertEquals(filters, page.propertyFilters)
            assertEquals("stamps", page.categoryId)
            assertEquals("grandpa", page.collectionId)
            assertEquals("rare", page.tag)
            assertFalse(coordinator.state.value.hasMore)
            assertTrue(coordinator.state.value.retainedImageQuery)
        }
    }

    @Test
    fun authorityChangeFencesDelayedResultsAndReleasesImageEvenForTheSameWorkspace() = runBlocking {
        val entered = CompletableDeferred<Unit>()
        val release = CompletableDeferred<Unit>()
        val exited = CompletableDeferred<Unit>()
        val api = api {
            withContext(NonCancellable) {
                entered.complete(Unit)
                release.await()
                exited.complete(Unit)
                response("image")
            }
        }
        withCoordinator(api) { coordinator, snapshot ->
            coordinator.searchImage(byteArrayOf(1), "image/png", "old.png", CatalogueScope.Items)
            withTimeout(5_000) { entered.await() }
            snapshot.set(snapshot.get().copy(authorityKey = "https://new.example.test"))
            coordinator.resetForWorkspace("workspace", "https://new.example.test")
            release.complete(Unit)
            withTimeout(5_000) { exited.await() }
            assertFalse(coordinator.state.value.active)
            assertFalse(
                coordinator.refineImage(CatalogueScope.Items, null, null, emptyList(), null),
            )
            coordinator.searchText(
                "new",
                CatalogueSearchMode.Lexical,
                emptySet(),
                CatalogueScope.Items,
            )
            awaitCompleted(coordinator)
            assertEquals("https://new.example.test", coordinator.state.value.authorityKey)
            assertEquals("new", coordinator.state.value.query)
            assertEquals(null, coordinator.state.value.imageName)
        }
    }

    private suspend fun awaitCompleted(coordinator: CatalogueSearchCoordinator) {
        withTimeout(5_000) { coordinator.state.first { it.active && !it.loading } }
    }

    private suspend fun withCoordinator(
        api: CatalogueSearchApi,
        block: suspend (CatalogueSearchCoordinator, AtomicReference<PandarySnapshot>) -> Unit,
    ) {
        val scope = CoroutineScope(SupervisorJob() + Dispatchers.Default)
        val snapshot = AtomicReference(
            PandarySnapshot(
                workspaceId = "workspace",
                authorityKey = "https://old.example.test",
                locations = emptyList(),
                captures = emptyList(),
                outbox = emptyList(),
                currentLocationId = null,
            ),
        )
        val repository = CatalogueSearchRepository(
            activeSession = {
                StoredServerSession(
                    serverUrl = snapshot.get().authorityKey!!,
                    workspaceId = "workspace",
                    accessToken = "fixture-token",
                    expiresAt = Long.MAX_VALUE,
                    accountEmail = "fixture@example.test",
                    workspaceName = "Fixture",
                )
            },
            refreshAfterUnauthorized = { null },
            apiFactory = { api },
        )
        val coordinator = CatalogueSearchCoordinator(scope, repository, snapshot::get, {
            CatalogueCorpusState(
                workspaceId = "workspace",
                authorityKey = snapshot.get().authorityKey,
                isReady = true,
            )
        })
        try {
            block(coordinator, snapshot)
        } finally {
            scope.cancel()
        }
    }

    private fun api(
        onImage: suspend (CatalogueImageSearchRequest) -> RemoteCatalogueSearchResponse,
    ) = object : CatalogueSearchApi {
        override suspend fun search(request: CatalogueTextSearchRequest) = response("lexical")
        override suspend fun searchByImage(request: CatalogueImageSearchRequest) = onImage(request)
    }

    private fun response(mode: String, hasMore: Boolean = false) = RemoteCatalogueSearchResponse(
        requestedMode = mode,
        appliedMode = mode,
        semanticState = "ready",
        limit = 100,
        offset = if (hasMore) 0 else 100,
        hasMore = hasMore,
    )
}
