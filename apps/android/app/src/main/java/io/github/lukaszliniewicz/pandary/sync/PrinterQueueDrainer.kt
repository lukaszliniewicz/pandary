package io.github.lukaszliniewicz.pandary.sync

import androidx.room.withTransaction
import io.github.lukaszliniewicz.pandary.data.ACTIVE_WORKSPACE_KEY
import io.github.lukaszliniewicz.pandary.data.local.PandaryDatabase
import io.github.lukaszliniewicz.pandary.data.local.PrintAttemptEntity
import io.github.lukaszliniewicz.pandary.data.local.PrintJobEntity
import io.github.lukaszliniewicz.pandary.domain.PandaryIdentity
import io.github.lukaszliniewicz.pandary.domain.SyncState
import io.github.lukaszliniewicz.pandary.printing.ActivePrintRegistry
import io.github.lukaszliniewicz.pandary.printing.PrinterJson
import io.github.lukaszliniewicz.pandary.printing.RemotePrintExecutor
import io.github.lukaszliniewicz.pandary.printing.driver.PrinterExecutionException
import io.github.lukaszliniewicz.pandary.printing.driver.physicalPrintInterruptionIfNoBytes
import io.github.lukaszliniewicz.pandary.text.t
import java.io.IOException
import java.time.Instant
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive

data class PrinterQueueDrainResult(
    val processedJobs: Int = 0,
    val retryRecommended: Boolean = false,
    val continuationRecommended: Boolean = false,
    val lastError: String? = null,
)

private enum class DrainAction {
    CONTINUE,
    RETRY,
    STOP,
}

private class UnsafeRemotePrintJob(message: String) : IllegalStateException(message)

class PrinterQueueDrainer(
    private val database: PandaryDatabase,
    private val printExecutor: RemotePrintExecutor,
    private val sessionStore: SecureSessionStore,
    private val sessionManager: MobileSessionManager = MobileSessionManager(sessionStore),
    private val activePrints: ActivePrintRegistry = ActivePrintRegistry.shared,
    private val apiFactory: (StoredServerSession) -> PrinterQueueApi = { session ->
        PandaryPrinterApi(
            session.serverUrl,
            session.accessToken,
            client = clientForStoredServerSession(session),
            serverInstanceId = session.serverInstanceId,
        )
    },
) {
    private val dao = database.printingDao()
    private val catalogueDao = database.pandaryDao()
    private val mutex = Mutex()
    private var activeDrainAuthority: PrinterQueueAuthority? = null

    suspend fun drainAvailable(maxJobs: Int = DEFAULT_MAX_JOBS): PrinterQueueDrainResult =
        mutex.withLock {
            require(maxJobs in 1..20)
            val session = try {
                sessionManager.activeSession()
            } catch (error: Throwable) {
                return@withLock apiFailure(error)
            } ?: return@withLock PrinterQueueDrainResult(
                lastError = t("The mobile session expired."),
            )
            if (session.mustChangePassword) {
                return@withLock PrinterQueueDrainResult(
                    lastError = t("Change the temporary account password before synchronizing."),
                )
            }
            activeDrainAuthority = try {
                session.printerQueueAuthority()
            } catch (error: IllegalArgumentException) {
                return@withLock PrinterQueueDrainResult(lastError = error.message)
            }
            val workspaceId = session.workspaceId
            if (!workspaceStillCurrent(workspaceId)) {
                return@withLock PrinterQueueDrainResult(
                    lastError = t(
                        "The active workspace changed. Reopen printing before queue work resumes.",
                    ),
                )
            }
            val agentId = dao.getPrintSetting(
                workspaceId,
                session.printAgentSettingBaseKey(),
            )?.value
                ?: return@withLock PrinterQueueDrainResult(
                    lastError = t("Android print agent identity is not initialized."),
                )
            val api = apiFactory(session)
            try {
                if (!workspaceStillCurrent(workspaceId)) {
                    return@withLock PrinterQueueDrainResult(
                        lastError = t(
                            "The active workspace changed before the print agent heartbeat.",
                        ),
                    )
                }
                api.heartbeatAgent(agentId)
            } catch (error: Throwable) {
                return@withLock apiFailure(error)
            }

            var processed = 0
            var lastError: String? = null

            for (job in dao.getLeasedRemotePrintJobs(workspaceId)) {
                if (processed >= maxJobs) break
                if (!workspaceStillCurrent(workspaceId)) {
                    return@withLock PrinterQueueDrainResult(
                        processedJobs = processed,
                        lastError = t(
                            "The active workspace changed; the remaining print jobs were left untouched.",
                        ),
                    )
                }
                if (activePrints.isActive(workspaceId, job.id)) continue
                val current = dao.getPrintJob(workspaceId, job.id) ?: continue
                if (activePrints.isActive(workspaceId, current.id)) continue
                val leaseExpiresAt = current.leaseExpiresAt ?: continue
                if (leaseExpiresAt <= System.currentTimeMillis()) continue
                val action = when (current.state) {
                    "printed", "outcome_unknown", "needs_attention" -> {
                        reconcileTerminalJob(api, current)
                    }

                    "claimed" -> processClaimedJob(api, current)

                    "connecting", "sending", "awaiting_completion" -> {
                        markInterruptedRemoteJobUnknown(current)
                        reconcileTerminalJob(
                            api,
                            requireNotNull(dao.getPrintJob(workspaceId, current.id)),
                        )
                    }

                    else -> DrainAction.CONTINUE
                }
                processed += 1
                if (action == DrainAction.RETRY) {
                    return@withLock PrinterQueueDrainResult(
                        processedJobs = processed,
                        retryRecommended = true,
                        lastError = dao.getPrintJob(workspaceId, job.id)?.lastErrorDetail,
                    )
                }
                if (action == DrainAction.STOP) {
                    return@withLock PrinterQueueDrainResult(
                        processedJobs = processed,
                        lastError = dao.getPrintJob(workspaceId, job.id)?.lastErrorDetail,
                    )
                }
            }

            while (processed < maxJobs) {
                if (!workspaceStillCurrent(workspaceId)) {
                    return@withLock PrinterQueueDrainResult(
                        processedJobs = processed,
                        lastError = t(
                            "The active workspace changed; no more print jobs were claimed.",
                        ),
                    )
                }
                val claimed = try {
                    api.claimJobs(
                        agentId,
                        PrintJobClaimRequest(limit = 1, leaseSeconds = LEASE_SECONDS),
                    ).firstOrNull()
                } catch (error: Throwable) {
                    val failure = apiFailure(error)
                    return@withLock failure.copy(processedJobs = processed)
                } ?: break

                val localJob = try {
                    persistClaim(workspaceId, claimed)
                } catch (error: UnsafeRemotePrintJob) {
                    lastError = error.message
                    rejectUnsafeClaim(api, claimed, error.message.orEmpty())
                    processed += 1
                    continue
                }
                processed += 1
                when (processClaimedJob(api, localJob)) {
                    DrainAction.CONTINUE -> Unit

                    DrainAction.RETRY -> return@withLock PrinterQueueDrainResult(
                        processedJobs = processed,
                        retryRecommended = true,
                        lastError = dao.getPrintJob(workspaceId, localJob.id)?.lastErrorDetail,
                    )

                    DrainAction.STOP -> return@withLock PrinterQueueDrainResult(
                        processedJobs = processed,
                        lastError = dao.getPrintJob(workspaceId, localJob.id)?.lastErrorDetail,
                    )
                }
            }
            PrinterQueueDrainResult(
                processedJobs = processed,
                continuationRecommended = processed >= maxJobs,
                lastError = lastError,
            )
        }

    private suspend fun persistClaim(
        workspaceId: String,
        claimed: RemoteClaimedPrintJob,
    ): PrintJobEntity = database.withTransaction {
        val remote = claimed.job
        val existingById = dao.getPrintJob(workspaceId, remote.id)
        val existingByServerId = dao.getPrintJobByServerId(workspaceId, remote.id)
        val existingByOperation = dao.getPrintJobByClientOperationId(
            workspaceId,
            remote.clientOperationId,
        )
        val existing = existingByServerId ?: existingById
        if (existingById != null && existingById.serverId != remote.id) {
            throw UnsafeRemotePrintJob("A local job already uses the server job identity.")
        }
        if (existingByServerId != null && existingByServerId.id != remote.id) {
            throw UnsafeRemotePrintJob("The server job is linked to another local record.")
        }
        if (existingByOperation != null && existingByOperation.id != remote.id) {
            throw UnsafeRemotePrintJob("The print operation identity is already in use.")
        }
        if (existing != null && existing.contentSha256 != remote.contentSha256) {
            throw UnsafeRemotePrintJob("The frozen server job changed after it was stored.")
        }
        if (existing?.state in setOf("printed", "outcome_unknown")) {
            throw UnsafeRemotePrintJob(
                "The server offered a job whose local delivery may already have occurred.",
            )
        }

        val profileId = remote.printerProfileId?.takeIf {
            dao.getPrinterProfile(workspaceId, it) != null
        }
        val labelId = remote.labelId?.takeIf { dao.getLabel(workspaceId, it) != null }
        val value = PrintJobEntity(
            id = remote.id,
            workspaceId = workspaceId,
            serverId = remote.id,
            labelId = labelId,
            printerProfileId = profileId,
            clientOperationId = remote.clientOperationId,
            kind = remote.kind,
            copies = remote.copies,
            state = "claimed",
            documentSnapshotJson = remote.documentSnapshot.toString(),
            templateSnapshotJson = normalizeRemoteTemplate(remote.templateSnapshot).toString(),
            mediaSnapshotJson = normalizeRemoteMedia(remote.mediaSnapshot).toString(),
            profileSnapshotJson = remote.profileSnapshot.toString(),
            contentSha256 = remote.contentSha256,
            attemptCount = remote.attemptCount,
            leaseToken = claimed.leaseToken,
            leaseExpiresAt = instantMillis(claimed.leaseExpiresAt),
            printedAt = remote.printedAt?.let(::instantMillis),
            lastErrorCode = remote.lastErrorCode,
            lastErrorDetail = remote.lastErrorDetail,
            syncState = SyncState.Pending.name,
            createdAt = instantMillis(remote.createdAt),
            updatedAt = instantMillis(remote.updatedAt),
        )
        dao.upsertPrintJob(value)
        value
    }

    private suspend fun processClaimedJob(
        api: PrinterQueueApi,
        initialJob: PrintJobEntity,
    ): DrainAction {
        if (!workspaceStillCurrent(initialJob.workspaceId)) return DrainAction.STOP
        val leaseToken = initialJob.leaseToken ?: return DrainAction.STOP
        val driverKey = runCatching {
            PrinterJson.format.parseToJsonElement(initialJob.profileSnapshotJson)
                .jsonObject["driver_key"]
                ?.jsonPrimitive
                ?.contentOrNull
        }.getOrNull().orEmpty()
        if (driverKey.isBlank()) {
            return failClaimWithoutPrinting(
                api = api,
                job = initialJob,
                driverKey = "invalid_frozen_profile",
                detail = t("The frozen print profile has no driver key."),
            )
        }
        val driverVersionResult = runCatching { printExecutor.driverVersion(driverKey) }
        driverVersionResult.exceptionOrNull()?.rethrowIfCancellation()
        val driverVersion = driverVersionResult.getOrDefault("unavailable")
        val intent = ensureAttemptIntent(initialJob, driverKey, driverVersion)

        val remoteAttempt = try {
            if (!workspaceStillCurrent(initialJob.workspaceId)) return DrainAction.STOP
            api.startAttempt(
                initialJob.id,
                PrintAttemptStartRequest(
                    id = intent.id,
                    leaseToken = leaseToken,
                    driverKey = driverKey,
                    driverVersion = driverVersion,
                ),
            ).also {
                if (intent.errorCode == "send_transition_unconfirmed") return@also
                if (!workspaceStillCurrent(initialJob.workspaceId)) {
                    throw IllegalStateException(
                        t("The active workspace changed before the print attempt connected."),
                    )
                }
                api.transitionAttempt(
                    initialJob.id,
                    intent.id,
                    PrintAttemptTransitionRequest(leaseToken, "connecting"),
                )
            }
        } catch (error: Throwable) {
            return handleControlPlaneFailure(initialJob, error)
        }
        markRemoteAttemptActive(initialJob, intent, remoteAttempt)

        var beforeSendInvoked = false
        var sendAuthorized = false
        return try {
            if (!workspaceStillCurrent(initialJob.workspaceId)) return DrainAction.STOP
            printExecutor.printRemote(initialJob.id, intent.id) {
                if (!workspaceStillCurrent(initialJob.workspaceId)) {
                    throw IllegalStateException(
                        t("The active workspace changed before printing began."),
                    )
                }
                beforeSendInvoked = true
                api.transitionAttempt(
                    initialJob.id,
                    intent.id,
                    PrintAttemptTransitionRequest(leaseToken, "sending"),
                )
                sendAuthorized = true
            }
            val attempt = dao.getPrintAttempt(initialJob.workspaceId, intent.id)
                ?: return markMissingLocalResultUnknown(initialJob, intent)
            if (attempt.state != "printed") {
                return finishAttempt(api, initialJob, attempt, retryable = false)
            }
            try {
                if (!workspaceStillCurrent(initialJob.workspaceId)) return DrainAction.STOP
                api.transitionAttempt(
                    initialJob.id,
                    intent.id,
                    PrintAttemptTransitionRequest(leaseToken, "awaiting_completion"),
                )
            } catch (error: Throwable) {
                return handleTerminalReportFailure(initialJob, error)
            }
            finishAttempt(api, initialJob, attempt, retryable = false)
        } catch (error: Throwable) {
            error.rethrowIfCancellation()
            val recordedAttempt = dao.getPrintAttempt(initialJob.workspaceId, intent.id)
            val knownBytesSent = maxOf(
                recordedAttempt?.bytesSent ?: 0,
                (error as? PrinterExecutionException)?.bytesSent ?: 0,
            )
            error.physicalPrintInterruptionIfNoBytes(knownBytesSent)?.let { interruption ->
                throw interruption
            }
            if (knownBytesSent == 0 && beforeSendInvoked && !sendAuthorized) {
                resetAfterUnconfirmedSendTransition(initialJob, intent, error)
                return DrainAction.RETRY
            }
            val attempt = recordedAttempt ?: synthesizeFailedAttempt(initialJob, intent, error)
            val bytesSent = maxOf(
                attempt.bytesSent,
                (error as? PrinterExecutionException)?.bytesSent ?: 0,
            )
            val outcomeUnknown = bytesSent > 0 || attempt.state == "outcome_unknown"
            val terminal = attempt.copy(
                state = if (outcomeUnknown) "outcome_unknown" else "failed",
                finishedAt = attempt.finishedAt ?: System.currentTimeMillis(),
                bytesSent = bytesSent,
                completionConfidence = if (outcomeUnknown) "unknown" else "none",
                errorCode = if (outcomeUnknown) {
                    "print_outcome_unknown"
                } else if ((error as? PrinterExecutionException)?.retryable == false) {
                    "print_configuration_invalid"
                } else if (beforeSendInvoked) {
                    "printer_unavailable"
                } else {
                    "print_configuration_invalid"
                },
                errorDetail = error.message ?: t("Physical printing failed."),
            )
            persistTerminalAttempt(initialJob, terminal)
            finishAttempt(
                api = api,
                job = requireNotNull(dao.getPrintJob(initialJob.workspaceId, initialJob.id)),
                attempt = terminal,
                retryable = !outcomeUnknown && beforeSendInvoked && sendAuthorized &&
                    (error as? PrinterExecutionException)?.retryable != false,
            )
        }
    }

    private suspend fun ensureAttemptIntent(
        job: PrintJobEntity,
        driverKey: String,
        driverVersion: String,
    ): PrintAttemptEntity = database.withTransaction {
        val existing = dao.getPrintAttemptsForJob(job.workspaceId, job.id)
            .maxByOrNull(PrintAttemptEntity::sequence)
            ?.takeIf { it.sequence == job.attemptCount + 1 || it.state == "remote_start_pending" }
        if (existing != null &&
            existing.state == "remote_start_pending"
        ) {
            return@withTransaction existing
        }
        val value = PrintAttemptEntity(
            id = PandaryIdentity.newUuidV7().toString(),
            workspaceId = job.workspaceId,
            jobId = job.id,
            sequence = job.attemptCount + 1,
            state = "remote_start_pending",
            driverKey = driverKey,
            driverVersion = driverVersion,
            startedAt = System.currentTimeMillis(),
            finishedAt = null,
            bytesSent = 0,
            completionConfidence = "none",
            errorCode = null,
            errorDetail = null,
            diagnosticsJson = "{}",
        )
        dao.upsertPrintAttempt(value)
        value
    }

    private suspend fun markRemoteAttemptActive(
        job: PrintJobEntity,
        intent: PrintAttemptEntity,
        remote: RemotePrintAttempt,
    ) = database.withTransaction {
        dao.upsertPrintAttempt(
            intent.copy(
                sequence = remote.sequence,
                state = "started",
                driverKey = remote.driverKey,
                driverVersion = remote.driverVersion,
                startedAt = instantMillis(remote.startedAt),
            ),
        )
        dao.upsertPrintJob(
            job.copy(
                state = "connecting",
                attemptCount = remote.sequence,
                lastErrorCode = null,
                lastErrorDetail = null,
                updatedAt = System.currentTimeMillis(),
            ),
        )
    }

    private suspend fun reconcileTerminalJob(
        api: PrinterQueueApi,
        job: PrintJobEntity,
    ): DrainAction {
        if (!workspaceStillCurrent(job.workspaceId)) return DrainAction.STOP
        val attempt = dao.getPrintAttemptsForJob(job.workspaceId, job.id)
            .maxByOrNull(PrintAttemptEntity::sequence)
            ?: return DrainAction.STOP
        return finishAttempt(
            api = api,
            job = job,
            attempt = attempt,
            retryable = attempt.state == "failed" &&
                attempt.bytesSent == 0 &&
                attempt.errorCode == "printer_unavailable",
        )
    }

    private suspend fun finishAttempt(
        api: PrinterQueueApi,
        job: PrintJobEntity,
        attempt: PrintAttemptEntity,
        retryable: Boolean,
    ): DrainAction {
        if (!workspaceStillCurrent(job.workspaceId)) return DrainAction.STOP
        val leaseToken = job.leaseToken ?: return DrainAction.STOP
        val state = when {
            attempt.state == "printed" -> "printed"
            attempt.state == "outcome_unknown" || attempt.bytesSent > 0 -> "outcome_unknown"
            else -> "failed"
        }
        return try {
            val remote = api.finishAttempt(
                job.id,
                attempt.id,
                PrintAttemptFinishRequest(
                    leaseToken = leaseToken,
                    state = state,
                    bytesSent = attempt.bytesSent,
                    completionConfidence = serverCompletionConfidence(
                        attempt.completionConfidence,
                    ),
                    retryable = retryable && state == "failed",
                    errorCode = attempt.errorCode,
                    errorDetail = attempt.errorDetail,
                    diagnostics = decodeDiagnostics(attempt.diagnosticsJson),
                ),
            )
            applyRemoteResult(job, remote)
            if (remote.state == "queued") DrainAction.RETRY else DrainAction.CONTINUE
        } catch (error: Throwable) {
            handleTerminalReportFailure(job, error)
        }
    }

    private suspend fun failClaimWithoutPrinting(
        api: PrinterQueueApi,
        job: PrintJobEntity,
        driverKey: String,
        detail: String,
    ): DrainAction {
        if (!workspaceStillCurrent(job.workspaceId)) return DrainAction.STOP
        val leaseToken = job.leaseToken ?: return DrainAction.STOP
        val intent = ensureAttemptIntent(job, driverKey, "unavailable")
        return try {
            if (!workspaceStillCurrent(job.workspaceId)) return DrainAction.STOP
            val remote = api.startAttempt(
                job.id,
                PrintAttemptStartRequest(intent.id, leaseToken, driverKey, "unavailable"),
            )
            val failed = intent.copy(
                sequence = remote.sequence,
                state = "failed",
                finishedAt = System.currentTimeMillis(),
                errorCode = "print_configuration_invalid",
                errorDetail = detail,
            )
            persistTerminalAttempt(job, failed)
            finishAttempt(
                api,
                requireNotNull(dao.getPrintJob(job.workspaceId, job.id)),
                failed,
                retryable = false,
            )
        } catch (error: Throwable) {
            handleControlPlaneFailure(job, error)
        }
    }

    private suspend fun rejectUnsafeClaim(
        api: PrinterQueueApi,
        claimed: RemoteClaimedPrintJob,
        detail: String,
    ) {
        val driverKey = claimed.job.profileSnapshot["driver_key"]
            ?.jsonPrimitive
            ?.contentOrNull
            ?.takeIf(String::isNotBlank)
            ?: return
        val versionResult = runCatching { printExecutor.driverVersion(driverKey) }
        versionResult.exceptionOrNull()?.rethrowIfCancellation()
        val version = versionResult.getOrDefault("unavailable")
        val attemptId = PandaryIdentity.newUuidV7().toString()
        try {
            api.startAttempt(
                claimed.job.id,
                PrintAttemptStartRequest(
                    attemptId,
                    claimed.leaseToken,
                    driverKey,
                    version,
                ),
            )
            api.finishAttempt(
                claimed.job.id,
                attemptId,
                PrintAttemptFinishRequest(
                    leaseToken = claimed.leaseToken,
                    state = "outcome_unknown",
                    bytesSent = 0,
                    completionConfidence = "none",
                    errorCode = "unsafe_remote_replay",
                    errorDetail = detail,
                ),
            )
        } catch (error: Throwable) {
            error.rethrowIfCancellation()
        }
    }

    private suspend fun synthesizeFailedAttempt(
        job: PrintJobEntity,
        intent: PrintAttemptEntity,
        error: Throwable,
    ): PrintAttemptEntity {
        val value = intent.copy(
            state = "failed",
            finishedAt = System.currentTimeMillis(),
            errorCode = "print_configuration_invalid",
            errorDetail = error.message ?: t("Physical printing failed."),
        )
        persistTerminalAttempt(job, value)
        return value
    }

    private suspend fun persistTerminalAttempt(job: PrintJobEntity, attempt: PrintAttemptEntity) =
        database.withTransaction {
            val now = System.currentTimeMillis()
            dao.upsertPrintAttempt(attempt)
            dao.upsertPrintJob(
                job.copy(
                    state = when {
                        attempt.state == "printed" -> "printed"

                        attempt.state == "outcome_unknown" || attempt.bytesSent > 0 ->
                            "outcome_unknown"

                        else -> "needs_attention"
                    },
                    attemptCount = maxOf(job.attemptCount, attempt.sequence),
                    printedAt = if (attempt.state == "printed") now else job.printedAt,
                    lastErrorCode = attempt.errorCode,
                    lastErrorDetail = attempt.errorDetail,
                    syncState = SyncState.Pending.name,
                    updatedAt = now,
                ),
            )
        }

    private suspend fun resetAfterUnconfirmedSendTransition(
        job: PrintJobEntity,
        intent: PrintAttemptEntity,
        error: Throwable,
    ) = database.withTransaction {
        val now = System.currentTimeMillis()
        dao.upsertPrintAttempt(
            intent.copy(
                state = "remote_start_pending",
                finishedAt = null,
                bytesSent = 0,
                completionConfidence = "none",
                errorCode = "send_transition_unconfirmed",
                errorDetail = error.message,
            ),
        )
        dao.upsertPrintJob(
            job.copy(
                state = "claimed",
                lastErrorCode = "send_transition_unconfirmed",
                lastErrorDetail = t(
                    "No printer bytes were sent; the server transition will be reconciled.",
                ),
                updatedAt = now,
            ),
        )
    }

    internal suspend fun markInterruptedRemoteJobUnknown(job: PrintJobEntity) =
        database.withTransaction {
            val current = dao.getPrintJob(job.workspaceId, job.id) ?: return@withTransaction
            if (current.state !in INTERRUPTIBLE_REMOTE_PRINT_STATES) return@withTransaction
            val now = System.currentTimeMillis()
            val attempt = dao.getPrintAttemptsForJob(current.workspaceId, current.id)
                .maxByOrNull(PrintAttemptEntity::sequence)
            if (attempt != null && attempt.state !in TERMINAL_ATTEMPT_STATES) {
                dao.upsertPrintAttempt(
                    attempt.copy(
                        state = "outcome_unknown",
                        finishedAt = now,
                        completionConfidence = "unknown",
                        errorCode = "interrupted_after_start",
                        errorDetail = t("The app stopped while this remote print was active."),
                    ),
                )
            }
            dao.upsertPrintJob(
                current.copy(
                    state = "outcome_unknown",
                    lastErrorCode = "interrupted_after_start",
                    lastErrorDetail = t(
                        "Printing was interrupted; confirm the physical label before retrying.",
                    ),
                    updatedAt = now,
                ),
            )
        }

    private suspend fun markMissingLocalResultUnknown(
        job: PrintJobEntity,
        intent: PrintAttemptEntity,
    ): DrainAction {
        val unknown = intent.copy(
            state = "outcome_unknown",
            finishedAt = System.currentTimeMillis(),
            completionConfidence = "unknown",
            errorCode = "local_print_result_missing",
            errorDetail = t("The physical print returned without a durable attempt result."),
        )
        persistTerminalAttempt(job, unknown)
        return DrainAction.RETRY
    }

    private suspend fun applyRemoteResult(local: PrintJobEntity, remote: RemotePrintJob) =
        database.withTransaction {
            dao.upsertPrintJob(
                local.copy(
                    state = remote.state,
                    attemptCount = remote.attemptCount,
                    leaseToken = null,
                    leaseExpiresAt = null,
                    printedAt = remote.printedAt?.let(::instantMillis),
                    lastErrorCode = remote.lastErrorCode,
                    lastErrorDetail = remote.lastErrorDetail,
                    syncState = SyncState.Synced.name,
                    updatedAt = instantMillis(remote.updatedAt),
                ),
            )
        }

    private suspend fun handleControlPlaneFailure(
        job: PrintJobEntity,
        error: Throwable,
    ): DrainAction {
        error.rethrowIfCancellation()
        if (error is PandaryApiException && error.statusCode == 409) {
            markExpiredLeaseUnknown(job, error.message)
            return DrainAction.CONTINUE
        }
        if (error is PandaryApiException && error.statusCode == 401) {
            sessionStore.clear()
            return DrainAction.STOP
        }
        return if (error is IOException && error !is PandaryApiException) {
            DrainAction.RETRY
        } else {
            DrainAction.STOP
        }
    }

    private suspend fun handleTerminalReportFailure(
        job: PrintJobEntity,
        error: Throwable,
    ): DrainAction {
        error.rethrowIfCancellation()
        if (error is PandaryApiException && error.statusCode == 409) {
            markExpiredLeaseUnknown(job, error.message)
            return DrainAction.CONTINUE
        }
        if (error is PandaryApiException && error.statusCode == 401) {
            sessionStore.clear()
            return DrainAction.STOP
        }
        return if (error is IOException && error !is PandaryApiException) {
            DrainAction.RETRY
        } else {
            DrainAction.STOP
        }
    }

    private suspend fun markExpiredLeaseUnknown(job: PrintJobEntity, detail: String?) =
        database.withTransaction {
            val now = System.currentTimeMillis()
            val attempt = dao.getPrintAttemptsForJob(job.workspaceId, job.id)
                .maxByOrNull(PrintAttemptEntity::sequence)
            if (attempt != null && attempt.state != "printed") {
                dao.upsertPrintAttempt(
                    attempt.copy(
                        state = "outcome_unknown",
                        finishedAt = attempt.finishedAt ?: now,
                        completionConfidence = "unknown",
                        errorCode = "remote_print_lease_expired",
                        errorDetail = detail,
                    ),
                )
            }
            dao.upsertPrintJob(
                job.copy(
                    state = "outcome_unknown",
                    leaseToken = null,
                    leaseExpiresAt = null,
                    lastErrorCode = "remote_print_lease_expired",
                    lastErrorDetail = t(
                        "The server lease expired after processing began; the job will not auto-reprint.",
                    ),
                    syncState = SyncState.Synced.name,
                    updatedAt = now,
                ),
            )
        }

    private fun apiFailure(error: Throwable): PrinterQueueDrainResult {
        error.rethrowIfCancellation()
        if (error is PandaryApiException && error.statusCode == 401) sessionStore.clear()
        return PrinterQueueDrainResult(
            retryRecommended = error is IOException &&
                (error !is PandaryApiException || error.statusCode >= 500),
            lastError = error.message ?: t("Could not reach the Pandary print queue."),
        )
    }

    private fun decodeDiagnostics(value: String): JsonObject = runCatching {
        PrinterJson.format.parseToJsonElement(value).jsonObject
    }.getOrDefault(JsonObject(emptyMap()))

    /**
     * A worker may outlive an account/workspace switch. Check both the durable
     * local selection and encrypted mobile session before every remote/physical
     * continuation; a stale worker must leave the old row untouched.
     */
    private suspend fun workspaceStillCurrent(workspaceId: String): Boolean {
        val capturedAuthority = activeDrainAuthority ?: return false
        if (capturedAuthority.workspaceId != workspaceId) return false
        val activeWorkspace = catalogueDao.getSetting(ACTIVE_WORKSPACE_KEY)
            ?.value
            ?.trim()
            ?.takeIf(String::isNotEmpty)
        if (activeWorkspace != workspaceId) return false
        val currentSession = runCatching {
            sessionManager.activeSession()?.printerQueueAuthority() == capturedAuthority
        }
        currentSession.exceptionOrNull()?.rethrowIfCancellation()
        return currentSession.getOrDefault(false)
    }

    companion object {
        private const val LEASE_SECONDS = 300
        private const val DEFAULT_MAX_JOBS = 20
        private val TERMINAL_ATTEMPT_STATES = setOf("printed", "failed", "outcome_unknown")
        private val INTERRUPTIBLE_REMOTE_PRINT_STATES =
            setOf("connecting", "sending", "awaiting_completion")
    }
}

private fun Throwable.rethrowIfCancellation() {
    if (this is CancellationException) throw this
}

internal fun normalizeRemoteTemplate(value: JsonObject): JsonObject =
    value["specification"] as? JsonObject ?: value

internal fun normalizeRemoteMedia(value: JsonObject): JsonObject = if ("vendor" in value) {
    value
} else {
    JsonObject(value + ("vendor" to JsonPrimitive("custom")))
}

internal fun serverCompletionConfidence(value: String): String = when (value) {
    "confirmed", "printer_ack" -> "printer_ack"
    "transport_ack" -> "transport_ack"
    "assumed" -> "assumed"
    else -> "none"
}

private fun instantMillis(value: String): Long = Instant.parse(value).toEpochMilli()
