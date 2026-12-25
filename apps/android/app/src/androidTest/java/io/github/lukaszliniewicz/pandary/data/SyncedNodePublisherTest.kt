package io.github.lukaszliniewicz.pandary.data

import android.content.Context
import androidx.room.Room
import androidx.test.core.app.ApplicationProvider
import androidx.test.ext.junit.runners.AndroidJUnit4
import io.github.lukaszliniewicz.pandary.data.local.CaptureEntity
import io.github.lukaszliniewicz.pandary.data.local.LocationEntity
import io.github.lukaszliniewicz.pandary.data.local.NodeCollectionMembershipEntity
import io.github.lukaszliniewicz.pandary.data.local.PandaryDatabase
import io.github.lukaszliniewicz.pandary.data.local.SettingEntity
import io.github.lukaszliniewicz.pandary.data.local.SyncedNodeEntity
import io.github.lukaszliniewicz.pandary.domain.LocationNames
import io.github.lukaszliniewicz.pandary.printing.PrinterJson
import io.github.lukaszliniewicz.pandary.sync.RemoteNodeCollection
import io.github.lukaszliniewicz.pandary.sync.RemoteNodeDetail
import io.github.lukaszliniewicz.pandary.sync.RemoteNodeKind
import kotlinx.coroutines.runBlocking
import kotlinx.serialization.decodeFromString
import kotlinx.serialization.encodeToString
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import kotlinx.serialization.json.putJsonArray
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith

@RunWith(AndroidJUnit4::class)
class SyncedNodePublisherTest {
    private lateinit var database: PandaryDatabase

    @Before
    fun setUp() {
        val context = ApplicationProvider.getApplicationContext<Context>()
        database = Room.inMemoryDatabaseBuilder(context, PandaryDatabase::class.java)
            .allowMainThreadQueries()
            .build()
    }

    @After
    fun tearDown() {
        database.close()
    }

    @Test
    fun newerMembershipsPublishWithoutReplacingNewerNodeAndKeepRowsConsistent() = runBlocking {
        val dao = database.pandaryDao()
        val existing = remoteNode(
            version = 8,
            membershipVersion = 3,
            title = "Accepted node revision",
            collections = listOf(collection(COLLECTION_OLD, "Older collection set")),
        )
        dao.upsertSyncedNode(existing.toEntity())
        dao.upsertNodeCollectionMemberships(
            listOf(membership(COLLECTION_OLD, "Older collection set")),
        )
        dao.upsertLocation(
            LocationEntity(
                id = NODE_ID,
                workspaceId = WORKSPACE_ID,
                parentId = null,
                parentScope = "root",
                name = "Old local location",
                normalizedName = "old local location",
                kind = "Room",
                markerStrategy = "None",
                shortCode = "OLDLOC",
                createdAt = 1L,
            ),
        )
        dao.upsertCapture(
            CaptureEntity(
                id = NODE_ID,
                workspaceId = WORKSPACE_ID,
                locationId = NODE_ID,
                mode = "Observation",
                title = "Old local capture",
                textNote = null,
                photoPath = null,
                audioPath = null,
                quantity = null,
                createdAt = 1L,
                updatedAt = 1L,
                syncState = "Pending",
            ),
        )
        val incoming = remoteNode(
            version = 7,
            membershipVersion = 4,
            title = "Stale node revision",
            collections = listOf(collection(COLLECTION_NEW, "New accepted membership")),
        )

        val accepted = SyncedNodePublisher(database, now = { 99L }).publish(WORKSPACE_ID, incoming)

        assertEquals(8, accepted.version)
        assertEquals("Accepted node revision", accepted.provisionalName)
        assertEquals(4, accepted.collectionMembershipVersion)
        assertEquals(listOf(COLLECTION_NEW), accepted.collections.map(RemoteNodeCollection::id))
        val row = requireNotNull(dao.getSyncedNode(WORKSPACE_ID, NODE_ID))
        val stored = PrinterJson.format.decodeFromString<RemoteNodeDetail>(row.detailJson)
        assertEquals(accepted, stored)
        assertEquals(accepted.version, row.version)
        assertEquals(accepted.collectionMembershipVersion, row.collectionMembershipVersion)
        assertEquals(
            listOf(COLLECTION_NEW),
            dao.getNodeCollectionMemberships(WORKSPACE_ID, WORKSPACE_ID, NODE_ID)
                .map(NodeCollectionMembershipEntity::collectionId),
        )
        val location = requireNotNull(dao.getLocationInWorkspace(WORKSPACE_ID, NODE_ID))
        assertEquals("Accepted node revision", location.name)
        assertEquals(8, location.serverVersion)
        assertEquals(1_000L, location.updatedAt)
        assertEquals("Synced", location.syncState)
        val capture = requireNotNull(dao.getCaptureInWorkspace(WORKSPACE_ID, NODE_ID))
        assertEquals("Accepted node revision", capture.title)
        assertEquals(8, capture.serverVersion)
        assertEquals(1_000L, capture.updatedAt)
        assertEquals("Synced", capture.syncState)
    }

    @Test
    fun aServerRenameOntoASiblingsNameStillPublishes() = runBlocking {
        val dao = database.pandaryDao()
        fun place(id: String, name: String, shortCode: String) = LocationEntity(
            id = id,
            workspaceId = WORKSPACE_ID,
            parentId = null,
            parentScope = LocationNames.ROOT_SCOPE,
            name = name,
            normalizedName = LocationNames.normalizedName(name),
            kind = "Room",
            markerStrategy = "None",
            shortCode = shortCode,
            createdAt = 1L,
        )
        dao.upsertLocation(place("sibling-place", "Garage", "GARAGE"))
        dao.upsertLocation(place(NODE_ID, "Shed", "SHEDXX"))

        // Pandary allows the duplicate name; the phone must not abort the sync page.
        SyncedNodePublisher(database, now = { 99L }).publish(
            WORKSPACE_ID,
            remoteNode(
                version = 2,
                membershipVersion = 1,
                title = "Garage",
                collections = emptyList(),
            ),
        )

        val renamed = requireNotNull(dao.getLocationInWorkspace(WORKSPACE_ID, NODE_ID))
        assertEquals("Garage", renamed.name)
        assertEquals(
            "sibling-place",
            dao.findSibling(WORKSPACE_ID, LocationNames.ROOT_SCOPE, "garage")?.id,
        )

        // Once the clash is gone, the plain key comes back.
        dao.upsertLocation(place("sibling-place", "Workshop", "GARAGE"))
        SyncedNodePublisher(database, now = { 99L }).publish(
            WORKSPACE_ID,
            remoteNode(
                version = 3,
                membershipVersion = 1,
                title = "Garage",
                collections = emptyList(),
            ),
        )
        assertEquals(
            NODE_ID,
            dao.findSibling(WORKSPACE_ID, LocationNames.ROOT_SCOPE, "garage")?.id,
        )
    }

    @Test
    fun newerNodePublishesWithoutReplacingNewerMemberships() = runBlocking {
        val dao = database.pandaryDao()
        val existing = remoteNode(
            version = 7,
            membershipVersion = 9,
            title = "Older node revision",
            collections = listOf(collection(COLLECTION_OLD, "Newer accepted membership")),
        )
        dao.upsertSyncedNode(existing.toEntity())
        dao.upsertNodeCollectionMemberships(
            listOf(membership(COLLECTION_OLD, "Newer accepted membership")),
        )
        val incoming = remoteNode(
            version = 8,
            membershipVersion = 8,
            title = "New node revision",
            collections = listOf(collection(COLLECTION_NEW, "Stale membership set")),
        )

        val accepted = SyncedNodePublisher(database).publish(WORKSPACE_ID, incoming)

        assertEquals(8, accepted.version)
        assertEquals("New node revision", accepted.provisionalName)
        assertEquals(9, accepted.collectionMembershipVersion)
        assertEquals(listOf(COLLECTION_OLD), accepted.collections.map(RemoteNodeCollection::id))
        val row = requireNotNull(dao.getSyncedNode(WORKSPACE_ID, NODE_ID))
        val stored = PrinterJson.format.decodeFromString<RemoteNodeDetail>(row.detailJson)
        assertEquals(accepted, stored)
        assertEquals(accepted.version, row.version)
        assertEquals(accepted.collectionMembershipVersion, row.collectionMembershipVersion)
        assertEquals(
            listOf(COLLECTION_OLD),
            dao.getNodeCollectionMemberships(WORKSPACE_ID, WORKSPACE_ID, NODE_ID)
                .map(NodeCollectionMembershipEntity::collectionId),
        )
    }

    @Test
    fun equalVersionsAcceptIncomingNodeAndMembershipComponents() = runBlocking {
        val dao = database.pandaryDao()
        dao.upsertSyncedNode(
            remoteNode(
                2,
                5,
                "Old equal revision",
                listOf(collection(COLLECTION_OLD, "Old")),
            ).toEntity(),
        )
        val incoming =
            remoteNode(2, 5, "Incoming equal revision", listOf(collection(COLLECTION_NEW, "New")))

        val accepted = SyncedNodePublisher(database).publish(WORKSPACE_ID, incoming)

        assertEquals(incoming, accepted)
        val row = requireNotNull(dao.getSyncedNode(WORKSPACE_ID, NODE_ID))
        assertEquals(2, row.version)
        assertEquals(5, row.collectionMembershipVersion)
        assertEquals(
            incoming,
            PrinterJson.format.decodeFromString<RemoteNodeDetail>(row.detailJson),
        )
        assertEquals(
            listOf(COLLECTION_NEW),
            dao.getNodeCollectionMemberships(WORKSPACE_ID, WORKSPACE_ID, NODE_ID)
                .map(NodeCollectionMembershipEntity::collectionId),
        )
    }

    @Test
    fun malformedJsonNeededForRetainedComponentFailsWithoutPublishing() = runBlocking {
        val dao = database.pandaryDao()
        val existing = remoteNode(
            8,
            3,
            "Stored node",
            emptyList(),
        ).toEntity().copy(detailJson = "{}")
        dao.upsertSyncedNode(existing)
        val incoming =
            remoteNode(7, 4, "Stale node", listOf(collection(COLLECTION_NEW, "Incoming")))

        val error = runCatching {
            SyncedNodePublisher(database).publish(WORKSPACE_ID, incoming)
        }.exceptionOrNull()

        assertTrue(error is IllegalStateException)
        assertEquals(existing, dao.getSyncedNode(WORKSPACE_ID, NODE_ID))
        assertTrue(dao.getNodeCollectionMemberships(WORKSPACE_ID, WORKSPACE_ID, NODE_ID).isEmpty())
    }

    @Test
    fun foreignAuthorityAndActiveTombstoneCannotPublishLiveDetail() = runBlocking {
        val dao = database.pandaryDao()
        val authority = "authority-a"
        dao.upsertSetting(SettingEntity(ACTIVE_AUTHORITY_KEY, authority))
        val tombstone = SyncedNodeEntity(
            id = DOCUMENT_NODE_ID,
            workspaceId = WORKSPACE_ID,
            parentId = null,
            kindKey = "unknown",
            title = null,
            recordState = "deleted",
            version = 3,
            detailJson = "{}",
            deletedAt = 10L,
            tombstoneId = TOMBSTONE_ID,
            tombstoneDeletionVersion = 3,
            tombstonePurgeAfter = 20L,
            updatedAt = 10L,
            collectionMembershipVersion = 2,
        )
        dao.upsertSyncedNode(tombstone)
        val incoming = remoteNode(4, 2, "Restored node", emptyList()).copy(
            id = DOCUMENT_NODE_ID,
            observations = listOf(documentSourceObservation()),
            documentPayload = documentPayload(
                currentRevisionId = DOCUMENT_CURRENT_REVISION_ID,
                pendingRevisionId = DOCUMENT_PENDING_REVISION_ID,
            ),
        )
        val publisher = SyncedNodePublisher(database)

        val foreignAuthorityError = runCatching {
            publisher.publish(WORKSPACE_ID, incoming, collectionAuthorityKey = "authority-b")
        }.exceptionOrNull()
        assertTrue(foreignAuthorityError is IllegalStateException)
        assertEquals(tombstone, dao.getSyncedNode(WORKSPACE_ID, DOCUMENT_NODE_ID))

        val tombstoneError = runCatching {
            publisher.publish(WORKSPACE_ID, incoming, collectionAuthorityKey = authority)
        }.exceptionOrNull()
        assertTrue(tombstoneError is IllegalArgumentException)
        assertEquals(tombstone, dao.getSyncedNode(WORKSPACE_ID, DOCUMENT_NODE_ID))

        val restored = publisher.publish(
            WORKSPACE_ID,
            incoming,
            collectionAuthorityKey = authority,
            allowAuthoritativeTombstoneClear = true,
        )
        assertEquals("Restored node", restored.provisionalName)
        val restoredRow = requireNotNull(dao.getSyncedNode(WORKSPACE_ID, DOCUMENT_NODE_ID))
        assertNull(restoredRow.tombstoneId)
        assertNull(restoredRow.deletedAt)
        val restoredDetail = PrinterJson.format.decodeFromString<RemoteNodeDetail>(
            restoredRow.detailJson,
        )
        val restoredDocument = requireNotNull(
            projectDocument(
                restoredDetail.document,
                DOCUMENT_NODE_ID,
                canonicalDocumentSourcePairs(restoredDetail.observations),
            ),
        )
        assertEquals(DOCUMENT_CURRENT_REVISION_ID, restoredDocument.current?.id)
        assertEquals(DOCUMENT_PENDING_REVISION_ID, restoredDocument.pendingRevisions.single().id)
    }

    @Test
    fun incompleteTombstoneMarkersFailClosedUntilAnAuthoritativeReceipt() = runBlocking {
        val dao = database.pandaryDao()
        val incomplete = remoteNode(3, 2, "Deleted record", emptyList()).toEntity().copy(
            recordState = "deleted",
            tombstoneId = TOMBSTONE_ID,
        )
        dao.upsertSyncedNode(incomplete)
        val error = runCatching {
            SyncedNodePublisher(
                database,
            ).publish(WORKSPACE_ID, remoteNode(4, 2, "Live GET", emptyList()))
        }.exceptionOrNull()
        assertTrue(error is IllegalArgumentException)
        assertEquals(incomplete, dao.getSyncedNode(WORKSPACE_ID, NODE_ID))
    }

    @Test
    fun publishPersistsCurrentAndPendingDocumentBodiesInAuthoritativeDetail() = runBlocking {
        val dao = database.pandaryDao()
        val incoming = remoteNode(6, 4, "Scanned document", emptyList()).copy(
            id = DOCUMENT_NODE_ID,
            observations = listOf(documentSourceObservation()),
            documentPayload = documentPayload(
                currentRevisionId = DOCUMENT_CURRENT_REVISION_ID,
                pendingRevisionId = DOCUMENT_PENDING_REVISION_ID,
            ),
        )

        SyncedNodePublisher(database).publish(WORKSPACE_ID, incoming)

        val row = requireNotNull(dao.getSyncedNode(WORKSPACE_ID, DOCUMENT_NODE_ID))
        val cached = PrinterJson.format.decodeFromString<RemoteNodeDetail>(row.detailJson)
        val projected = requireNotNull(
            projectDocument(
                cached.document,
                DOCUMENT_NODE_ID,
                canonicalDocumentSourcePairs(cached.observations),
            ),
        )

        assertTrue(cached.documentFieldWasProvided)
        assertEquals(
            DOCUMENT_CURRENT_REVISION_ID,
            projected.current?.id,
        )
        assertEquals("accepted", projected.current?.reviewState?.name?.lowercase())
        assertEquals(
            listOf("First page body", "Second page body"),
            projected.current?.pages?.map { page -> page.plainText },
        )
        assertEquals(DOCUMENT_PENDING_REVISION_ID, projected.pendingRevisions.single().id)
        assertEquals("proposed", projected.pendingRevisions.single().reviewState.name.lowercase())
        assertFalse(projected.current?.id == projected.pendingRevisions.single().id)
        assertEquals("Pending proposal body", projected.pendingRevisions.single().plainText)
    }

    @Test
    fun staleVersionAndLegacyOmissionRetainDocumentUntilExplicitNullClearsIt() = runBlocking {
        val dao = database.pandaryDao()
        val publisher = SyncedNodePublisher(database)
        val observations = listOf(documentSourceObservation())
        val original = remoteNode(8, 4, "Accepted document", emptyList()).copy(
            id = DOCUMENT_NODE_ID,
            observations = observations,
            documentPayload = documentPayload(
                currentRevisionId = DOCUMENT_CURRENT_REVISION_ID,
                pendingRevisionId = DOCUMENT_PENDING_REVISION_ID,
            ),
        )
        dao.upsertSyncedNode(original.toEntity())

        publisher.publish(
            WORKSPACE_ID,
            remoteNode(7, 4, "Stale document", emptyList()).copy(
                id = DOCUMENT_NODE_ID,
                observations = observations,
                documentPayload = documentPayload(
                    currentRevisionId = DOCUMENT_COMPETING_REVISION_ID,
                    currentPlainText = "Stale replacement body",
                ),
            ),
        )
        var cached = PrinterJson.format.decodeFromString<RemoteNodeDetail>(
            requireNotNull(dao.getSyncedNode(WORKSPACE_ID, DOCUMENT_NODE_ID)).detailJson,
        )
        var projected = requireNotNull(
            projectDocument(
                cached.document,
                DOCUMENT_NODE_ID,
                canonicalDocumentSourcePairs(cached.observations),
            ),
        )
        assertEquals(8, cached.version)
        assertEquals(DOCUMENT_CURRENT_REVISION_ID, projected.current?.id)
        assertEquals("First page body\nSecond page body", projected.current?.plainText)
        assertEquals(DOCUMENT_PENDING_REVISION_ID, projected.pendingRevisions.single().id)

        val sameVersionLegacy = remoteNode(8, 4, "Legacy response", emptyList()).copy(
            id = DOCUMENT_NODE_ID,
            observations = observations,
        )
        assertFalse(sameVersionLegacy.documentFieldWasProvided)
        publisher.publish(WORKSPACE_ID, sameVersionLegacy)

        cached = PrinterJson.format.decodeFromString<RemoteNodeDetail>(
            requireNotNull(dao.getSyncedNode(WORKSPACE_ID, DOCUMENT_NODE_ID)).detailJson,
        )
        projected = requireNotNull(
            projectDocument(
                cached.document,
                DOCUMENT_NODE_ID,
                canonicalDocumentSourcePairs(cached.observations),
            ),
        )
        assertTrue(cached.documentFieldWasProvided)
        assertEquals(DOCUMENT_CURRENT_REVISION_ID, projected.current?.id)
        assertEquals("First page body\nSecond page body", projected.current?.plainText)

        publisher.publish(
            WORKSPACE_ID,
            sameVersionLegacy.copy(documentPayload = JsonNull),
        )
        val explicitlyClearedRow = requireNotNull(
            dao.getSyncedNode(WORKSPACE_ID, DOCUMENT_NODE_ID),
        )
        val explicitlyCleared = PrinterJson.format.decodeFromString<RemoteNodeDetail>(
            explicitlyClearedRow.detailJson,
        )
        assertNull(explicitlyCleared.document)
        assertTrue(explicitlyCleared.documentFieldWasProvided)
        assertTrue(explicitlyClearedRow.detailJson.contains("\"document\""))
    }

    private fun RemoteNodeDetail.toEntity() = SyncedNodeEntity(
        id = id,
        workspaceId = WORKSPACE_ID,
        parentId = parentId,
        kindKey = kind.key,
        title = provisionalName,
        recordState = recordState,
        version = version,
        representativeMediaId = representativeMediaId,
        detailJson = PrinterJson.format.encodeToString(this),
        archivedAt = archivedAt?.let { 1L },
        updatedAt = 1L,
        collectionMembershipVersion = collectionMembershipVersion,
    )

    private fun membership(collectionId: String, name: String) = NodeCollectionMembershipEntity(
        authorityKey = WORKSPACE_ID,
        workspaceId = WORKSPACE_ID,
        nodeId = NODE_ID,
        collectionId = collectionId,
        collectionName = name,
        acceptedAt = 1L,
    )

    private fun collection(id: String, name: String) = RemoteNodeCollection(
        id = id,
        displayName = name,
        revision = 1,
    )

    private fun remoteNode(
        version: Int,
        membershipVersion: Int,
        title: String,
        collections: List<RemoteNodeCollection>,
    ) = RemoteNodeDetail(
        id = NODE_ID,
        parentId = null,
        kind = RemoteNodeKind("item", "Item"),
        provisionalName = title,
        description = null,
        recordState = "ready",
        version = version,
        collectionMembershipVersion = membershipVersion,
        collections = collections,
        properties = buildJsonObject { put("android_location_kind", "House") },
        createdAt = "2026-10-07T10:00:00Z",
        updatedAt = "1970-01-01T00:00:01Z",
        archivedAt = null,
    )

    private fun documentSourceObservation() = buildJsonObject {
        put("id", DOCUMENT_OBSERVATION_ID)
        putJsonArray("media") {
            add(
                buildJsonObject {
                    put("id", DOCUMENT_MEDIA_ID)
                },
            )
        }
    }

    private fun documentPayload(
        currentRevisionId: String,
        currentPlainText: String = "First page body\nSecond page body",
        pendingRevisionId: String? = null,
    ): JsonObject = buildJsonObject {
        put(
            "current",
            documentRevision(
                revisionId = currentRevisionId,
                reviewState = "accepted",
                isCurrent = true,
                pageBodies = listOf(
                    DOCUMENT_PAGE_ONE_ID to "First page body",
                    DOCUMENT_PAGE_TWO_ID to "Second page body",
                ),
                plainText = currentPlainText,
            ),
        )
        putJsonArray("revisions") { }
        putJsonArray("pending_revisions") {
            pendingRevisionId?.let { revisionId ->
                add(
                    documentRevision(
                        revisionId = revisionId,
                        reviewState = "proposed",
                        isCurrent = false,
                        pageBodies = listOf(DOCUMENT_PENDING_PAGE_ID to "Pending proposal body"),
                        plainText = "Pending proposal body",
                    ),
                )
            }
        }
    }

    private fun documentRevision(
        revisionId: String,
        reviewState: String,
        isCurrent: Boolean,
        pageBodies: List<Pair<String, String>>,
        plainText: String,
    ): JsonObject = buildJsonObject {
        put("id", revisionId)
        put("node_id", DOCUMENT_NODE_ID)
        put("supersedes_id", JsonNull)
        put("stage_run_id", JsonNull)
        put("source_kind", "model")
        put("review_state", reviewState)
        put("is_current", isCurrent)
        put("completeness", "complete")
        put("created_at", "2026-10-09T09:00:00Z")
        put("source_digest", "a".repeat(64))
        put("metadata", buildJsonObject { })
        put("plain_text", plainText)
        put("page_count", pageBodies.size)
        putJsonArray("source_manifest") {
            pageBodies.forEachIndexed { position, (pageId, _) ->
                add(
                    buildJsonObject {
                        put("page_id", pageId)
                        put("observation_id", DOCUMENT_OBSERVATION_ID)
                        put("media_asset_id", DOCUMENT_MEDIA_ID)
                        put("original_sha256", "b".repeat(64))
                        put("position", position)
                    },
                )
            }
        }
        putJsonArray("pages") {
            pageBodies.forEach { (pageId, body) ->
                add(
                    buildJsonObject {
                        put("page_id", pageId)
                        put("status", "readable")
                        put("html", JsonNull)
                        put("markdown", JsonNull)
                        put("plain_text", body)
                        putJsonArray("uncertainties") { }
                    },
                )
            }
        }
    }

    private companion object {
        const val NODE_ID = "node-publisher"
        const val DOCUMENT_NODE_ID = "01993333-0000-7000-8000-000000000001"
        const val DOCUMENT_CURRENT_REVISION_ID = "01993333-0000-7000-8000-000000000002"
        const val DOCUMENT_PENDING_REVISION_ID = "01993333-0000-7000-8000-000000000003"
        const val DOCUMENT_COMPETING_REVISION_ID = "01993333-0000-7000-8000-000000000004"
        const val DOCUMENT_PAGE_ONE_ID = "01993333-0000-7000-8000-000000000005"
        const val DOCUMENT_PAGE_TWO_ID = "01993333-0000-7000-8000-000000000006"
        const val DOCUMENT_PENDING_PAGE_ID = "01993333-0000-7000-8000-000000000007"
        const val DOCUMENT_OBSERVATION_ID = "01995555-0000-7000-8000-000000000001"
        const val DOCUMENT_MEDIA_ID = "01996666-0000-7000-8000-000000000001"
        const val WORKSPACE_ID = "workspace-publisher"
        const val COLLECTION_OLD = "collection-old"
        const val COLLECTION_NEW = "collection-new"
        const val TOMBSTONE_ID = "tombstone-publisher"
    }
}
