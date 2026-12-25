package io.github.lukaszliniewicz.pandary.sync

import io.github.lukaszliniewicz.pandary.domain.SyncState
import io.github.lukaszliniewicz.pandary.domain.outboxWaitsForFailedStep
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class DependentChainTest {
    @Test
    fun aFailedCaptureStepLeavesEveryMediaUploadQueued() {
        val children = mapOf("capture" to listOf("photo-1", "photo-2", "voice-1"))

        val chain = collectTransitiveDependentIds("capture") { id -> children[id].orEmpty() }

        assertEquals(listOf("photo-1", "photo-2", "voice-1"), chain)
        // Each media row waits behind the failed CreateObservation instead of being cut.
        assertTrue(
            outboxWaitsForFailedStep(
                state = SyncState.Pending.name,
                dependencyId = "capture",
                dependencyState = SyncState.Failed.name,
            ),
        )
        // Retrying that CreateObservation clears the block for the whole chain.
        assertFalse(
            outboxWaitsForFailedStep(
                state = SyncState.Pending.name,
                dependencyId = "capture",
                dependencyState = SyncState.Pending.name,
            ),
        )
    }

    @Test
    fun aFailedPlaceStepLeavesItsQueuedCapturesAndTheirMediaQueued() {
        val children = mapOf(
            "place" to listOf("capture-a", "capture-b"),
            "capture-a" to listOf("photo-a1", "photo-a2"),
            "capture-b" to listOf("photo-b1"),
        )

        val chain = collectTransitiveDependentIds("place") { id -> children[id].orEmpty() }

        assertEquals(
            listOf("capture-a", "capture-b", "photo-a1", "photo-a2", "photo-b1"),
            chain,
        )
        listOf("capture-a", "capture-b").forEach { captureId ->
            assertTrue(captureId in chain)
        }
        assertTrue(
            outboxWaitsForFailedStep(
                state = SyncState.Pending.name,
                dependencyId = "place",
                dependencyState = SyncState.Failed.name,
            ),
        )
    }

    @Test
    fun aFailedFirstAttachmentLeavesTheRestOfTheAddedEvidenceChainQueued() {
        val children = mapOf(
            "photo-1" to listOf("photo-2"),
            "photo-2" to listOf("photo-3"),
            "photo-3" to listOf("append"),
            "append" to listOf("process"),
        )

        val chain = collectTransitiveDependentIds("photo-1") { id -> children[id].orEmpty() }

        assertEquals(listOf("photo-2", "photo-3", "append", "process"), chain)
        // The append and its processing request wait for the retried first attachment.
        assertTrue(
            outboxWaitsForFailedStep(
                state = SyncState.Pending.name,
                dependencyId = "photo-3",
                dependencyState = SyncState.Failed.name,
            ),
        )
        assertTrue(
            outboxWaitsForFailedStep(
                state = SyncState.Pending.name,
                dependencyId = "append",
                dependencyState = SyncState.Failed.name,
            ),
        )
    }

    @Test
    fun aUserDiscardSettlesADiamondChainExactlyOnce() {
        val children = mapOf(
            "capture" to listOf("photo-1", "photo-2"),
            "photo-1" to listOf("append"),
            "photo-2" to listOf("append"),
            "append" to listOf("process"),
        )

        val chain = collectTransitiveDependentIds("capture") { id -> children[id].orEmpty() }

        assertEquals(listOf("photo-1", "photo-2", "append", "process"), chain)
        assertEquals(chain.distinct().size, chain.size)
    }

    @Test
    fun theDrainContinuesPastTerminalFailuresButNotPastTransientOnes() {
        assertTrue(shouldContinueAfterFailure(AppendEvidenceMismatchException("x", "mismatch")))
        assertTrue(shouldContinueAfterFailure(PandaryApiException(422, "Unknown destination")))
        assertTrue(shouldContinueAfterFailure(PandaryApiException(409, "Node is archived")))
        assertFalse(shouldContinueAfterFailure(java.io.IOException("offline")))
        assertFalse(shouldContinueAfterFailure(PandaryApiException(503, "Try later")))
        // A failure that has used up its retries no longer holds the drain either.
        val guard = IllegalStateException("never clears")
        assertFalse(shouldContinueAfterFailure(guard, attempt = 1))
        assertTrue(shouldContinueAfterFailure(guard, attempt = MAX_UNEXPLAINED_RETRIES))
    }

    @Test
    fun aResentCaptureSkipsTheDestinationRead() {
        assertTrue(shouldCheckCaptureDestination(attemptCount = 0))
        assertFalse(shouldCheckCaptureDestination(attemptCount = 1))
        assertFalse(shouldCheckCaptureDestination(attemptCount = 4))
    }
}
