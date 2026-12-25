package io.github.lukaszliniewicz.pandary.sync

import io.github.lukaszliniewicz.pandary.data.collectionAuthorityKey
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class CollectionSyncPolicyTest {
    @Test
    fun queuedAuthorityIsHeldForAnotherSessionAndDeliveredWhenItReturns() {
        val held = gate(
            currentAuthority = "authority-b",
            capturedGeneration = 1L,
            currentGeneration = 2L,
        )
        assertEquals(CollectionDeliveryGate.HoldForOtherAuthority, held)

        val returned = gate(
            currentAuthority = "authority-a",
            capturedGeneration = 3L,
            currentGeneration = 3L,
        )
        assertEquals(CollectionDeliveryGate.Deliver, returned)
    }

    @Test
    fun inFlightResponseCannotPublishAfterSessionSwitch() {
        assertEquals(
            CollectionResponseDisposition.PreserveDurableState,
            collectionResponseDisposition(
                completedOperationId = "op-a",
                currentIntentOutboxId = "op-a",
                capturedAuthorityKey = "authority-a",
                currentAuthorityKey = "authority-b",
                capturedSessionGeneration = 1L,
                currentSessionGeneration = 2L,
            ),
        )
    }

    @Test
    fun newerDesiredOperationOwnsSuccessConflictAndTransportOutcomes() {
        assertEquals(
            CollectionResponseDisposition.PreserveNewerIntent,
            collectionResponseDisposition(
                completedOperationId = "op-one",
                currentIntentOutboxId = "op-two",
                capturedAuthorityKey = "authority-a",
                currentAuthorityKey = "authority-a",
                capturedSessionGeneration = 5L,
                currentSessionGeneration = 5L,
            ),
        )
    }

    @Test
    fun tombstoneCleanupOnlyClearsTheMatchingSupersededIntent() {
        assertEquals(
            true,
            shouldClearSupersededCollectionIntent("op-one", "op-one", "Superseded"),
        )
        assertEquals(
            false,
            shouldClearSupersededCollectionIntent("op-two", "op-one", "Superseded"),
        )
        assertEquals(
            false,
            shouldClearSupersededCollectionIntent("op-one", "op-one", "Pending"),
        )
    }

    @Test
    fun cursorNamespaceKeepsSameWorkspaceCursorsSeparateAcrossAuthoritySwitch() {
        val captured = session(serverInstanceId = "server-a", deviceId = "device-a")
        val authorityA = captured.collectionAuthorityKey()
        val authorityB = captured.copy(deviceId = "device-b").collectionAuthorityKey()
        val cursors = mutableMapOf<String, String>()
        val cursorA = catalogueSyncCursorKey(captured.workspaceId, authorityA)
        val cursorB = catalogueSyncCursorKey(captured.workspaceId, authorityB)
        cursors[cursorA] = "a-membership-change"
        assertNotEquals(cursorA, cursorB)

        // B begins from its own (empty) namespace and cannot advance or skip A's
        // membership change merely because both sessions use the same workspace.
        assertNull(cursors[cursorB])
        cursors[cursorB] = "b-membership-change"
        assertEquals("a-membership-change", cursors[cursorA])
        assertEquals("b-membership-change", cursors[cursorB])

        // Returning to A reads the durable A cursor, not B's cursor.
        assertEquals(
            "a-membership-change",
            cursors[catalogueSyncCursorKey(captured.workspaceId, authorityA)],
        )
    }

    @Test
    fun unauthorizedRefreshToAnotherAuthorityAbortsBeforeRetryOrPublication() {
        val captured = session(serverInstanceId = "server-a", deviceId = "device-a")
        val refreshed = captured.copy(serverInstanceId = "server-b", deviceId = "device-b")

        assertTrue(collectionAuthorityBoundaryChanged(captured, refreshed))
        assertEquals(
            CollectionRefreshAction.AbortAndRestartWithRefreshedAuthority,
            collectionRefreshAction(captured, refreshed),
        )
        assertEquals(
            CollectionRefreshAction.RetryCapturedAuthority,
            collectionRefreshAction(captured, captured),
        )
    }

    @Test
    fun visibleIdentityInvalidatesOnDeviceOrServerRotation() {
        val captured = session(serverInstanceId = "server-a", deviceId = "device-a")
        assertFalse(collectionAuthorityBoundaryChanged(captured, captured))
        assertTrue(
            collectionAuthorityBoundaryChanged(captured, captured.copy(deviceId = "device-b")),
        )
        assertTrue(
            collectionAuthorityBoundaryChanged(
                captured,
                captured.copy(serverInstanceId = "server-b"),
            ),
        )
    }

    private fun gate(currentAuthority: String, capturedGeneration: Long, currentGeneration: Long) =
        collectionDeliveryGate(
            operationId = "op-a",
            operationWorkspaceId = "workspace-1",
            operationNodeId = "node-1",
            intentOutboxId = "op-a",
            intentAuthorityKey = "authority-a",
            intentWorkspaceId = "workspace-1",
            intentNodeId = "node-1",
            capturedAuthorityKey = "authority-a",
            currentAuthorityKey = currentAuthority,
            capturedSessionGeneration = capturedGeneration,
            currentSessionGeneration = currentGeneration,
        )

    private fun session(serverInstanceId: String, deviceId: String) = StoredServerSession(
        serverUrl = "https://pandary.example.test",
        accessToken = "access",
        expiresAt = Long.MAX_VALUE,
        accountEmail = "owner@example.test",
        workspaceName = "Home",
        accountId = "account-a",
        workspaceId = "workspace-1",
        deviceId = deviceId,
        serverInstanceId = serverInstanceId,
    )
}
