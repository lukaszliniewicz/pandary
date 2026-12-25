package io.github.lukaszliniewicz.pandary.domain

import java.io.IOException
import java.util.UUID
import kotlinx.coroutines.awaitCancellation
import kotlinx.coroutines.runBlocking
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class LabelScanResolverTest {
    private val token = UUID.fromString("018f74d8-8cc8-7db6-b19d-1208a9c05692")
    private val payload = PandaryIdentity.compactLabelPayload(token)
    private val human = PandaryIdentity.humanLabelCode(token)
    private val garage = place("garage", "Garage")

    @Test
    fun roomLabelBoundToAPlaceIsADestination() {
        val sources = FakeSources(
            snapshot(locations = listOf(garage)),
            local = LocalLabelHit("garage"),
        )

        assertEquals(LabelScanResult.Destination(garage), resolve(sources, payload))
        assertEquals(0, sources.serverCalls)
    }

    @Test
    fun roomLabelBoundToACachedContainerIsADestinationToo() {
        val sources = FakeSources(
            snapshot(
                locations = listOf(garage),
                nodes = listOf(syncedContainer("box-1", "Blue box")),
            ),
            local = LocalLabelHit("box-1"),
        )

        val result = resolve(sources, human) as LabelScanResult.Destination

        assertEquals("box-1", result.location.id)
        assertTrue(result.location.isSyncedContainer)
    }

    @Test
    fun aContainerWithoutANameCanBeOpenedButNotCapturedInto() {
        val sources = FakeSources(
            snapshot(nodes = listOf(syncedContainer("box-1", null))),
            local = LocalLabelHit("box-1"),
        )

        val result = resolve(sources, payload) as LabelScanResult.NotOnPhone

        assertEquals("box-1", result.nodeId)
        assertEquals(LabelScanResolver.PLACE_WITHOUT_NAME, result.message)
    }

    @Test
    fun cachedProjectionTokenResolvesWithoutTheServer() {
        val node = syncedRecord("item-1", "Torch", searchTerms = listOf("x", token.toString()))
        val sources = FakeSources(snapshot(nodes = listOf(node)))

        assertEquals(
            LabelScanResult.Record("item-1", "Torch"),
            resolve(
                sources,
                "P1:" + payload.drop(3),
            ),
        )
        assertEquals(0, sources.serverCalls)
    }

    @Test
    fun cachedProjectionHumanCodeMatchesWithoutHyphensOrCase() {
        val node = syncedRecord("item-1", "Torch", labels = listOf(human))
        val sources = FakeSources(snapshot(nodes = listOf(node)))

        val typed = human.replace("-", "").lowercase()

        assertEquals(LabelScanResult.Record("item-1", "Torch"), resolve(sources, typed))
    }

    @Test
    fun serverAnswerIsMappedThroughTheCachedNode() {
        val sources = FakeSources(
            snapshot(locations = listOf(garage)),
            server = ServerLabelLookup.Found(ServerLabelHit("ws", "garage")),
        )

        assertEquals(LabelScanResult.Destination(garage), resolve(sources, token.toString()))
        assertEquals(1, sources.serverCalls)
    }

    @Test
    fun serverLabelFromAnotherWorkspaceIsNotPandary() {
        val sources = FakeSources(
            snapshot(locations = listOf(garage)),
            server = ServerLabelLookup.Found(ServerLabelHit("other", "garage")),
        )

        assertTrue(resolve(sources, payload) is LabelScanResult.NotPandary)
    }

    @Test
    fun serverNotFoundIsNotPandary() {
        val sources = FakeSources(snapshot(), server = ServerLabelLookup.NotFound)

        assertTrue(resolve(sources, payload) is LabelScanResult.NotPandary)
    }

    @Test
    fun offlineUnknownLabelIsNotOnPhone() {
        val sources = FakeSources(snapshot(), server = ServerLabelLookup.Unavailable)

        assertTrue(resolve(sources, payload) is LabelScanResult.NotOnPhone)
    }

    @Test
    fun serverHitForARecordThePhoneLacksIsNotOnPhone() {
        val sources = FakeSources(
            snapshot(),
            server = ServerLabelLookup.Found(ServerLabelHit("ws", "unknown-node")),
        )

        assertTrue(resolve(sources, payload) is LabelScanResult.NotOnPhone)
    }

    @Test
    fun serverFailureAndSlowServerAreNotOnPhone() {
        val throwing = FakeSources(snapshot(), serverFailure = IOException("down"))
        assertTrue(resolve(throwing, payload) is LabelScanResult.NotOnPhone)

        val hanging = FakeSources(snapshot(), hang = true)
        val started = System.nanoTime()
        val result =
            runBlocking { LabelScanResolver(hanging, serverTimeoutMillis = 50).resolve(payload) }
        assertTrue(result is LabelScanResult.NotOnPhone)
        assertTrue((System.nanoTime() - started) / 1_000_000 < 2_000)
    }

    @Test
    fun garbageNeverReachesRoomOrTheServer() {
        val sources = FakeSources(snapshot())

        assertTrue(resolve(sources, "https://example.com") is LabelScanResult.NotPandary)
        assertEquals(0, sources.localCalls)
        assertEquals(0, sources.serverCalls)
    }

    @Test
    fun archivedRecordAndUnboundLabelAreNotPandary() {
        val archived = syncedRecord("item-1", "Torch", labels = listOf(human), archived = true)
        assertTrue(
            resolve(
                FakeSources(snapshot(nodes = listOf(archived))),
                human,
            ) is LabelScanResult.NotPandary,
        )

        val unbound = FakeSources(snapshot(), local = LocalLabelHit(null))
        assertTrue(resolve(unbound, payload) is LabelScanResult.NotPandary)
        assertEquals(0, unbound.serverCalls)
    }

    @Test
    fun containerNotUsableAsADestinationIsNotOnPhone() {
        // A container with no cached detail is not offered as a destination.
        val partial = syncedContainer("box-2", "Partial", validDetail = false)
        val sources = FakeSources(
            snapshot(nodes = listOf(partial)),
            local = LocalLabelHit("box-2"),
        )

        assertFalse(resolve(sources, payload) is LabelScanResult.Destination)
        assertTrue(resolve(sources, payload) is LabelScanResult.NotOnPhone)
    }

    private fun resolve(sources: FakeSources, raw: String): LabelScanResult =
        runBlocking { LabelScanResolver(sources).resolve(raw) }

    private fun snapshot(
        locations: List<LocationNode> = emptyList(),
        nodes: List<SyncedCatalogueNode> = emptyList(),
    ) = PandarySnapshot(
        workspaceId = "ws",
        locations = locations,
        captures = emptyList(),
        syncedNodes = nodes,
        outbox = emptyList(),
        currentLocationId = null,
        captureDestinations = mergeCaptureDestinations(locations, nodes),
    )

    private class FakeSources(
        private val snapshot: PandarySnapshot,
        private val local: LocalLabelHit? = null,
        private val server: ServerLabelLookup = ServerLabelLookup.Unavailable,
        private val serverFailure: Exception? = null,
        private val hang: Boolean = false,
    ) : LabelScanSources {
        var localCalls = 0
        var serverCalls = 0

        override fun snapshot() = snapshot

        override suspend fun localLabel(workspaceId: String, code: LabelCode): LocalLabelHit? {
            localCalls++
            assertEquals("ws", workspaceId)
            return local
        }

        override suspend fun serverLabel(code: LabelCode): ServerLabelLookup {
            serverCalls++
            if (hang) awaitCancellation()
            serverFailure?.let { throw it }
            return server
        }
    }

    private fun place(id: String, name: String) = LocationNode(
        id = id,
        parentId = null,
        name = name,
        kind = LocationKind.Room,
        markerStrategy = MarkerStrategy.MarkLater,
        shortCode = "LOCAL",
        createdAt = 1L,
        breadcrumb = name,
        depth = 0,
        directCaptureCount = 0,
    )

    private fun syncedContainer(id: String, title: String?, validDetail: Boolean = true) =
        syncedNode(id, title, isContainer = true, validDetail = validDetail)

    private fun syncedRecord(
        id: String,
        title: String,
        labels: List<String> = emptyList(),
        searchTerms: List<String> = emptyList(),
        archived: Boolean = false,
    ) = syncedNode(id, title, labels = labels, searchTerms = searchTerms, archived = archived)

    private fun syncedNode(
        id: String,
        title: String?,
        isContainer: Boolean = false,
        validDetail: Boolean = true,
        labels: List<String> = emptyList(),
        searchTerms: List<String> = emptyList(),
        archived: Boolean = false,
    ) = SyncedCatalogueNode(
        id = id,
        parentId = null,
        kindKey = if (isContainer) "box" else "item",
        kindLabel = if (isContainer) "Box" else "Item",
        title = title,
        description = null,
        recordState = if (archived) "archived" else "ready",
        version = 1,
        locationBreadcrumb = "",
        quantity = null,
        representativeMediaId = null,
        representativeMediaUrl = null,
        localRepresentativePath = null,
        labels = labels,
        tags = emptyList(),
        facts = emptyList(),
        searchTerms = searchTerms,
        updatedAt = 1L,
        archivedAt = if (archived) 1L else null,
        deletedAt = null,
        isContainer = isContainer,
        hasValidCachedDetail = validDetail,
    )
}
