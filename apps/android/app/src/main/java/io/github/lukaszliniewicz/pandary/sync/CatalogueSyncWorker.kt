package io.github.lukaszliniewicz.pandary.sync

import android.content.Context
import androidx.work.BackoffPolicy
import androidx.work.Constraints
import androidx.work.CoroutineWorker
import androidx.work.ExistingPeriodicWorkPolicy
import androidx.work.ExistingWorkPolicy
import androidx.work.ListenableWorker
import androidx.work.NetworkType
import androidx.work.OneTimeWorkRequestBuilder
import androidx.work.PeriodicWorkRequestBuilder
import androidx.work.WorkManager
import androidx.work.WorkerParameters
import io.github.lukaszliniewicz.pandary.PandaryApplication
import java.util.concurrent.TimeUnit
import kotlinx.coroutines.CancellationException

class CatalogueSyncWorker(applicationContext: Context, workerParameters: WorkerParameters) :
    CoroutineWorker(applicationContext, workerParameters) {
    override suspend fun doWork(): Result {
        val application = applicationContext as? PandaryApplication ?: return Result.failure()
        return catalogueSyncWorkerResult(
            execute = {
                application.ensureInitialized()
                var totalPushed = 0
                var totalPulled = 0
                var latest = CatalogueSyncDrainResult()
                var batches = 0
                while (batches < MAX_BATCHES_PER_RUN) {
                    batches += 1
                    latest = application.catalogueSyncDrainer.drainAvailable()
                    totalPushed += latest.pushed
                    totalPulled += latest.pulled
                    if (latest.retryAfterMillis != null ||
                        (latest.pushed == 0 && latest.pulled == 0)
                    ) {
                        break
                    }
                }
                application.syncAttentionNotifier.update()
                latest.copy(pushed = totalPushed, pulled = totalPulled)
            },
            scheduleRetry = { delay ->
                CatalogueSyncWork.enqueueRetry(applicationContext, delay)
            },
        )
    }

    private companion object {
        const val MAX_BATCHES_PER_RUN = 4
    }
}

internal suspend fun catalogueSyncWorkerResult(
    execute: suspend () -> CatalogueSyncDrainResult,
    scheduleRetry: (Long) -> Unit,
): ListenableWorker.Result = try {
    execute().retryAfterMillis?.let(scheduleRetry)
    ListenableWorker.Result.success()
} catch (error: CancellationException) {
    throw error
} catch (_: Exception) {
    ListenableWorker.Result.retry()
}

object CatalogueSyncWork {
    private const val IMMEDIATE_WORK = "pandary-catalogue-sync-now"
    private const val RETRY_WORK = "pandary-catalogue-sync-retry"
    private const val PERIODIC_WORK = "pandary-catalogue-sync-periodic"

    private val connectedConstraint = Constraints.Builder()
        .setRequiredNetworkType(NetworkType.CONNECTED)
        .build()

    fun enqueueImmediate(context: Context) {
        WorkManager.getInstance(context.applicationContext).enqueueUniqueWork(
            IMMEDIATE_WORK,
            ExistingWorkPolicy.KEEP,
            oneTimeRequest(),
        )
    }

    /**
     * Retry work has its own unique name because a running immediate worker cannot reliably enqueue
     * another `KEEP` request under its own name. Replacing this delayed request also lets a newer
     * server Retry-After value become the single authoritative wake-up.
     */
    fun enqueueRetry(context: Context, delayMillis: Long) {
        WorkManager.getInstance(context.applicationContext).enqueueUniqueWork(
            RETRY_WORK,
            ExistingWorkPolicy.REPLACE,
            oneTimeRequest(delayMillis),
        )
    }

    fun schedulePeriodic(context: Context) {
        val request = PeriodicWorkRequestBuilder<CatalogueSyncWorker>(15, TimeUnit.MINUTES)
            .setConstraints(connectedConstraint)
            .setBackoffCriteria(BackoffPolicy.EXPONENTIAL, 30, TimeUnit.SECONDS)
            .build()
        WorkManager.getInstance(context.applicationContext).enqueueUniquePeriodicWork(
            PERIODIC_WORK,
            ExistingPeriodicWorkPolicy.KEEP,
            request,
        )
    }

    private fun oneTimeRequest(delayMillis: Long = 0) =
        OneTimeWorkRequestBuilder<CatalogueSyncWorker>()
            .setConstraints(connectedConstraint)
            .setInitialDelay(delayMillis.coerceAtLeast(0), TimeUnit.MILLISECONDS)
            .setBackoffCriteria(BackoffPolicy.EXPONENTIAL, 30, TimeUnit.SECONDS)
            .build()
}
