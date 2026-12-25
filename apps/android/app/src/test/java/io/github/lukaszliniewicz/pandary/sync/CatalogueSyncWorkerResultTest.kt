package io.github.lukaszliniewicz.pandary.sync

import androidx.work.CoroutineWorker
import androidx.work.ListenableWorker
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.runBlocking
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertSame
import org.junit.Assert.assertTrue
import org.junit.Test

class CatalogueSyncWorkerResultTest {
    @Test
    fun mapsSuccessfulDrainToSuccessWithoutSchedulingRetry() = runBlocking {
        var scheduledDelay: Long? = null

        val result = catalogueSyncWorkerResult(
            execute = { CatalogueSyncDrainResult() },
            scheduleRetry = { scheduledDelay = it },
        )

        assertTrue(result is ListenableWorker.Result.Success)
        assertNull(scheduledDelay)
    }

    @Test
    fun schedulesRetryAfterThenReturnsSuccess() = runBlocking {
        val scheduledDelays = mutableListOf<Long>()

        val result = catalogueSyncWorkerResult(
            execute = { CatalogueSyncDrainResult(retryAfterMillis = 1_250L) },
            scheduleRetry = { scheduledDelays.add(it) },
        )

        assertTrue(result is ListenableWorker.Result.Success)
        assertEquals(listOf(1_250L), scheduledDelays)
    }

    @Test
    fun mapsExecutionFailureToRetry() = runBlocking {
        val result = catalogueSyncWorkerResult(
            execute = { throw IllegalStateException("synthetic drain failure") },
            scheduleRetry = { error("failure must not schedule a delayed job") },
        )

        assertTrue(result is ListenableWorker.Result.Retry)
    }

    @Test
    fun rethrowsCancellationWithoutSchedulingRetry() = runBlocking {
        val cancellation = CancellationException("synthetic cancellation")
        var scheduledDelay: Long? = null

        val thrown = runCatching {
            catalogueSyncWorkerResult(
                execute = { throw cancellation },
                scheduleRetry = { scheduledDelay = it },
            )
        }.exceptionOrNull()

        assertSame(cancellation, thrown)
        assertNull(scheduledDelay)
    }
}
