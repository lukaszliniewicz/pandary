package io.github.lukaszliniewicz.pandary.ui

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class CatalogueCorpusReadinessTest {
    @Test
    fun placeholderStaysUnreadyUntilARepositorySnapshotIsObserved() {
        val placeholder = initialRepositorySnapshotState()

        assertFalse(placeholder.isReady)
        assertFalse(placeholder.toCatalogueCorpusState().isReady)

        val observed = repositorySnapshotState(
            placeholder.snapshot.copy(workspaceId = "workspace-after-room-emission"),
        )

        assertTrue(observed.isReady)
        assertTrue(observed.toCatalogueCorpusState().isReady)
        assertEquals("workspace-after-room-emission", observed.toCatalogueCorpusState().workspaceId)
    }
}
