package io.github.lukaszliniewicz.pandary.sync

import android.content.Context
import androidx.work.BackoffPolicy
import androidx.work.Constraints
import androidx.work.CoroutineWorker
import androidx.work.ExistingPeriodicWorkPolicy
import androidx.work.ExistingWorkPolicy
import androidx.work.NetworkType
import androidx.work.OneTimeWorkRequestBuilder
import androidx.work.PeriodicWorkRequestBuilder
import androidx.work.WorkManager
import androidx.work.WorkerParameters
import io.github.lukaszliniewicz.pandary.PandaryApplication
import java.util.concurrent.TimeUnit

class PrinterQueueWorker(applicationContext: Context, workerParameters: WorkerParameters) :
    CoroutineWorker(applicationContext, workerParameters) {
    override suspend fun doWork(): Result {
        val application = applicationContext as? PandaryApplication ?: return Result.failure()
        return runCatching {
            application.ensureInitialized()
            var result = application.printerQueueDrainer.drainAvailable()
            var completedBatches = 1
            while (
                result.continuationRecommended &&
                !result.retryRecommended &&
                completedBatches < MAX_BATCHES_PER_RUN
            ) {
                result = application.printerQueueDrainer.drainAvailable()
                completedBatches += 1
            }
            result
        }.fold(
            onSuccess = { result ->
                if (result.retryRecommended || result.continuationRecommended) {
                    Result.retry()
                } else {
                    Result.success()
                }
            },
            onFailure = { Result.retry() },
        )
    }

    private companion object {
        const val MAX_BATCHES_PER_RUN = 5
    }
}

object PrinterQueueWork {
    private const val IMMEDIATE_WORK = "pandary-printer-queue-now"
    private const val PERIODIC_WORK = "pandary-printer-queue-periodic"

    private val connectedConstraint = Constraints.Builder()
        .setRequiredNetworkType(NetworkType.CONNECTED)
        .build()

    fun enqueueImmediate(context: Context, delaySeconds: Long = 0) {
        val request = OneTimeWorkRequestBuilder<PrinterQueueWorker>()
            .setConstraints(connectedConstraint)
            .setInitialDelay(delaySeconds, TimeUnit.SECONDS)
            .setBackoffCriteria(BackoffPolicy.EXPONENTIAL, 30, TimeUnit.SECONDS)
            .build()
        WorkManager.getInstance(context.applicationContext).enqueueUniqueWork(
            IMMEDIATE_WORK,
            ExistingWorkPolicy.KEEP,
            request,
        )
    }

    fun schedulePeriodic(context: Context) {
        val request = PeriodicWorkRequestBuilder<PrinterQueueWorker>(15, TimeUnit.MINUTES)
            .setConstraints(connectedConstraint)
            .setBackoffCriteria(BackoffPolicy.EXPONENTIAL, 30, TimeUnit.SECONDS)
            .build()
        WorkManager.getInstance(context.applicationContext).enqueueUniquePeriodicWork(
            PERIODIC_WORK,
            ExistingPeriodicWorkPolicy.KEEP,
            request,
        )
    }
}
