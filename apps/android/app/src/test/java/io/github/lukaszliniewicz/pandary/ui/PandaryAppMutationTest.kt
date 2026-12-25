package io.github.lukaszliniewicz.pandary.ui

import io.github.lukaszliniewicz.pandary.domain.OutboxOperation
import io.github.lukaszliniewicz.pandary.domain.SyncState
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class PandaryAppMutationTest {
    @Test
    fun propertySetAndClearDisableConcurrentCatalogueEditsUntilTerminal() {
        assertTrue(isOpenCatalogueNodeMutation(OutboxOperation.SetNodeAttribute, SyncState.Pending))
        assertTrue(
            isOpenCatalogueNodeMutation(OutboxOperation.ClearNodeAttribute, SyncState.Conflict),
        )
        assertFalse(isOpenCatalogueNodeMutation(OutboxOperation.SetNodeAttribute, SyncState.Synced))
        assertFalse(
            isOpenCatalogueNodeMutation(OutboxOperation.ClearNodeAttribute, SyncState.Superseded),
        )
    }
}
