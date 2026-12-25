package io.github.lukaszliniewicz.pandary.data

import android.content.Context
import androidx.room.Room
import androidx.test.core.app.ApplicationProvider
import androidx.test.ext.junit.runners.AndroidJUnit4
import io.github.lukaszliniewicz.pandary.data.local.NodeCollectionIntentEntity
import io.github.lukaszliniewicz.pandary.data.local.OutboxEntity
import io.github.lukaszliniewicz.pandary.data.local.PandaryDatabase
import io.github.lukaszliniewicz.pandary.domain.OutboxOperation
import io.github.lukaszliniewicz.pandary.domain.SyncState
import kotlinx.coroutines.runBlocking
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith

@RunWith(AndroidJUnit4::class)
class CollectionDaoTest {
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
    fun eligibleCollectionsAreNamespacedByIntentAuthority() = runBlocking {
        val dao = database.pandaryDao()
        val operation = collectionOperation("op-a")
        dao.insertOutbox(operation)
        dao.upsertNodeCollectionIntent(intent("op-a", "authority-a"))

        assertEquals(
            emptyList<OutboxEntity>(),
            dao.eligibleOperations("workspace-1", "authority-b", 10L, 10),
        )
        assertEquals(
            listOf(operation),
            dao.eligibleOperations("workspace-1", "authority-a", 10L, 10),
        )
    }

    @Test
    fun tombstoneCleanupSupersedesAttemptZeroAndClearsOnlySupersededIntent() = runBlocking {
        val dao = database.pandaryDao()
        val pending = collectionOperation("op-pending")
        val retained = collectionOperation("op-retained").copy(state = SyncState.Synced.name)
        dao.insertOutbox(pending)
        dao.insertOutbox(retained)
        dao.upsertNodeCollectionIntent(intent("op-pending", "authority-a"))
        dao.upsertNodeCollectionIntent(intent("op-retained", "authority-a"))

        dao.supersedeUnattemptedNodeMutationsAndClearCollectionIntent(
            workspaceId = "workspace-1",
            nodeId = "node-1",
            now = 20L,
            reason = "tombstoned",
            message = "The server record was deleted",
        )

        assertEquals(SyncState.Superseded.name, dao.getOutbox("op-pending")?.state)
        assertNull(dao.getNodeCollectionIntentByOutboxId("op-pending"))
        assertNotNull(dao.getNodeCollectionIntentByOutboxId("op-retained"))
    }

    private fun collectionOperation(id: String) = OutboxEntity(
        id = id,
        workspaceId = "workspace-1",
        aggregateType = "node_collection_membership",
        aggregateId = "node-1",
        operation = OutboxOperation.ReplaceNodeCollections.name,
        payloadJson = "{}",
        createdAt = 1L,
        availableAt = 1L,
        state = SyncState.Pending.name,
    )

    private fun intent(outboxId: String, authorityKey: String) = NodeCollectionIntentEntity(
        authorityKey = authorityKey,
        workspaceId = "workspace-1",
        nodeId = "node-1",
        desiredCollectionIdsJson = "[]",
        expectedMembershipVersion = 1,
        state = SyncState.Pending.name,
        outboxId = outboxId,
        updatedAt = 1L,
    )
}
