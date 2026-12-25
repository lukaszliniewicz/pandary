package io.github.lukaszliniewicz.pandary.sync

import java.io.IOException
import java.util.concurrent.atomic.AtomicInteger
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.coroutines.runBlocking
import kotlinx.serialization.json.buildJsonObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertSame
import org.junit.Assert.assertTrue
import org.junit.Test

class PullNodePrefetchTest {
    @Test
    fun boundsConcurrentNodeGetsAndReturnsEveryNode() = runBlocking {
        val active = AtomicInteger(0)
        val maximum = AtomicInteger(0)
        val ids = (1..12).map { index -> "node-$index" }

        val results = prefetchPullNodeDetails(ids, maxConcurrency = 4) { nodeId ->
            val current = active.incrementAndGet()
            maximum.accumulateAndGet(current, ::maxOf)
            delay(25)
            active.decrementAndGet()
            node(nodeId)
        }

        assertEquals(ids.toSet(), results.keys)
        assertTrue(results.values.all { it.isSuccess })
        assertTrue("maximum was ${maximum.get()}", maximum.get() <= 4)
        assertTrue("expected bounded parallelism", maximum.get() > 1)
    }

    @Test
    fun stopsStartingFetchesAfterTheFirstFailure() = runBlocking {
        val started = AtomicInteger(0)
        val ids = (1..100).map { index -> "node-$index" }

        val results = prefetchPullNodeDetails(ids, maxConcurrency = 4) {
            started.incrementAndGet()
            throw IOException("connection lost")
        }

        assertTrue("started ${started.get()}", started.get() in 1..4)
        assertTrue(results.isNotEmpty())
        assertTrue(results.size <= 4)
        assertTrue(results.values.all { it.isFailure })
    }

    @Test
    fun capturesOneFailedNodeWithoutFailingItsSiblings() = runBlocking {
        val failure = IOException("one node failed")
        val results = prefetchPullNodeDetails(
            listOf("missing", "ok", "failed"),
            maxConcurrency = 3,
        ) { nodeId ->
            when (nodeId) {
                "missing" -> null

                "failed" -> {
                    delay(10)
                    throw failure
                }

                else -> {
                    delay(20)
                    node(nodeId)
                }
            }
        }

        assertEquals("ok", results.getValue("ok").getOrThrow()?.id)
        assertSame(failure, results.getValue("failed").exceptionOrNull())
        assertNull(results.getValue("missing").getOrThrow())
    }

    @Test
    fun cancellationStopsPendingFetchesAndPropagates() = runBlocking {
        val fetched = AtomicInteger(0)
        val started = CompletableDeferred<Unit>()
        val release = CompletableDeferred<Unit>()
        val job = launch(Dispatchers.Default) {
            prefetchPullNodeDetails(
                listOf("first", "second", "third"),
                maxConcurrency = 1,
            ) {
                fetched.incrementAndGet()
                started.complete(Unit)
                release.await()
                null
            }
        }

        started.await()
        job.cancel()
        job.join()

        assertTrue(job.isCancelled)
        assertEquals(1, fetched.get())
        val cancelled = runCatching {
            prefetchPullNodeDetails(listOf("a"), maxConcurrency = 1) {
                throw CancellationException("cancelled fetch")
            }
        }.exceptionOrNull()
        assertTrue(cancelled is CancellationException)
    }

    private fun node(id: String) = RemoteNodeDetail(
        id = id,
        parentId = null,
        kind = RemoteNodeKind("item", "Item"),
        provisionalName = id,
        description = null,
        recordState = "ready",
        version = 1,
        properties = buildJsonObject {},
        createdAt = "2026-08-04T10:00:00Z",
        updatedAt = "2026-08-04T10:00:00Z",
        archivedAt = null,
    )
}
