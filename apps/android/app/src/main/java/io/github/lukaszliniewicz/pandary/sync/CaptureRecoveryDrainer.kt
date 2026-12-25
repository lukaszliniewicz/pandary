package io.github.lukaszliniewicz.pandary.sync

import io.github.lukaszliniewicz.pandary.data.CaptureRecoveryDispatchMedia
import io.github.lukaszliniewicz.pandary.data.CaptureRecoveryDispatchPlan
import io.github.lukaszliniewicz.pandary.data.PandaryRepository
import io.github.lukaszliniewicz.pandary.domain.CaptureMode
import io.github.lukaszliniewicz.pandary.domain.CaptureRecoveryPlan
import io.github.lukaszliniewicz.pandary.domain.CaptureRecoveryPlanState
import io.github.lukaszliniewicz.pandary.domain.CaptureRecoveryPreflightException
import io.github.lukaszliniewicz.pandary.domain.CaptureRecoveryPreflightFailure
import java.io.File
import java.io.IOException
import java.time.Instant
import java.util.UUID
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock

/** A response that cannot safely be reconciled with the immutable local plan. */
class CaptureRecoveryProtocolException(message: String) : IOException(message)

/** The authenticated session changed workspace while this recovery was running. */
class CaptureRecoveryWorkspaceException(message: String) : IllegalStateException(message)

data class CaptureRecoveryDrainResult(
    val planId: String,
    val state: CaptureRecoveryPlanState?,
    val receiptId: String? = null,
    val uploadedMediaCount: Int = 0,
    val retryable: Boolean = false,
    val error: String? = null,
)

/**
 * Explicit plan-ID recovery dispatcher. It is intentionally separate from the
 * ordinary outbox drainer: no candidate or recovery plan is discovered or sent
 * in the background.
 */
class CaptureRecoveryDrainer(
    private val repository: PandaryRepository,
    private val sessionManager: MobileSessionManager,
    private val apiFactory: (StoredServerSession) -> CatalogueSyncApi = { session ->
        PandaryPrinterApi(
            session.serverUrl,
            session.accessToken,
            client = clientForStoredServerSession(session),
            serverInstanceId = session.serverInstanceId,
        )
    },
    private val now: () -> Long = System::currentTimeMillis,
) {
    private val mutex = Mutex()

    suspend fun drain(planId: String): CaptureRecoveryDrainResult = mutex.withLock {
        require(planId.isNotBlank()) { "A capture recovery plan ID is required" }
        val initial = repository.captureRecoveryPlan(planId)
            ?: return@withLock CaptureRecoveryDrainResult(
                planId = planId,
                state = null,
                error = "Capture recovery plan was not found",
            )
        if (initial.state == CaptureRecoveryPlanState.Completed) {
            return@withLock CaptureRecoveryDrainResult(
                planId = planId,
                state = initial.state,
                error = null,
            )
        }
        if (
            initial.state == CaptureRecoveryPlanState.Failed ||
            initial.state == CaptureRecoveryPlanState.Conflict
        ) {
            // Failed and Conflict are durable and terminal for this immutable
            // plan. PreflightFailed is separate: restoring the exact original
            // is allowed to re-open the same stable identities safely.
            return@withLock resultFor(
                initial,
                IllegalStateException(
                    "Capture recovery cannot retry this immutable plan; create a new plan",
                ),
                retryable = false,
            )
        }

        val context = try {
            val session = requireTargetWorkspace(initial.targetWorkspaceId)
            RecoverySessionContext(session, apiFactory(session))
        } catch (error: Throwable) {
            if (error is CancellationException) throw error
            return@withLock resultFor(initial, error, retryable = true)
        }

        val prepared = try {
            // This is deliberately before the receipt POST/replay and includes
            // note-only plans (which have no local file to inspect).
            repository.prepareCaptureRecoveryDispatch(planId)
        } catch (error: CaptureRecoveryPreflightException) {
            repository.updateCaptureRecoveryState(
                planId,
                expectedStates = CaptureRecoveryPlanState.entries.toSet(),
                state = CaptureRecoveryPlanState.PreflightFailed,
                updatedAt = now(),
            )
            return@withLock resultFor(
                initial,
                error,
                retryable = false,
                stateOverride = CaptureRecoveryPlanState.PreflightFailed,
            )
        } catch (error: Throwable) {
            if (error is CancellationException) throw error
            return@withLock resultFor(initial, error, retryable = true)
        }

        try {
            validateLocalPlan(prepared)
        } catch (error: CaptureRecoveryProtocolException) {
            repository.updateCaptureRecoveryState(
                planId,
                expectedStates = CaptureRecoveryPlanState.entries.toSet(),
                state = CaptureRecoveryPlanState.Conflict,
                updatedAt = now(),
            )
            return@withLock resultFor(
                prepared.plan,
                error,
                retryable = false,
                stateOverride = CaptureRecoveryPlanState.Conflict,
            )
        }

        if (prepared.plan.state == CaptureRecoveryPlanState.PreflightFailed) {
            // Retry keeps every persisted identity and client upload ID. Only
            // a repaired local preflight re-opens the plan; server/protocol
            // failures remain terminal and cannot loop an immutable request.
            repository.updateCaptureRecoveryState(
                planId,
                expectedStates = setOf(CaptureRecoveryPlanState.PreflightFailed),
                state = CaptureRecoveryPlanState.Planned,
                updatedAt = now(),
            )
        }

        val request = prepared.plan.toRecoveryRequest(prepared.media)
        var receipt: RemoteCaptureRecoveryView
        try {
            receipt = call(context, prepared.plan.targetWorkspaceId) {
                it.createCaptureRecovery(request)
            }.also { validateRecoveryView(it, prepared.plan, request) }
        } catch (error: CaptureRecoveryPreflightException) {
            repository.updateCaptureRecoveryState(
                planId,
                expectedStates = CaptureRecoveryPlanState.entries.toSet(),
                state = CaptureRecoveryPlanState.PreflightFailed,
                updatedAt = now(),
            )
            return@withLock resultFor(
                prepared.plan,
                error,
                retryable = false,
                stateOverride = CaptureRecoveryPlanState.PreflightFailed,
            )
        } catch (error: CaptureRecoveryProtocolException) {
            repository.updateCaptureRecoveryState(
                planId,
                expectedStates = CaptureRecoveryPlanState.entries.toSet(),
                state = CaptureRecoveryPlanState.Conflict,
                updatedAt = now(),
            )
            return@withLock resultFor(
                prepared.plan,
                error,
                retryable = false,
                stateOverride = CaptureRecoveryPlanState.Conflict,
            )
        } catch (error: PandaryApiException) {
            if (error.statusCode == 409) {
                repository.updateCaptureRecoveryState(
                    planId,
                    expectedStates = CaptureRecoveryPlanState.entries.toSet(),
                    state = CaptureRecoveryPlanState.Conflict,
                    updatedAt = now(),
                )
                return@withLock resultFor(
                    prepared.plan,
                    error,
                    retryable = false,
                    stateOverride = CaptureRecoveryPlanState.Conflict,
                )
            }
            if (error.statusCode == 422) {
                repository.updateCaptureRecoveryState(
                    planId,
                    expectedStates = CaptureRecoveryPlanState.entries.toSet(),
                    state = CaptureRecoveryPlanState.Failed,
                    updatedAt = now(),
                )
                return@withLock resultFor(
                    prepared.plan,
                    error,
                    retryable = false,
                    stateOverride = CaptureRecoveryPlanState.Failed,
                )
            }
            return@withLock resultFor(prepared.plan, error, retryable = true)
        } catch (error: Throwable) {
            if (error is CancellationException) throw error
            return@withLock resultFor(prepared.plan, error, retryable = true)
        }

        repository.updateCaptureRecoveryState(
            planId,
            expectedStates = setOf(
                CaptureRecoveryPlanState.Planned,
                CaptureRecoveryPlanState.MetadataAccepted,
                CaptureRecoveryPlanState.Uploading,
            ),
            state = CaptureRecoveryPlanState.MetadataAccepted,
            updatedAt = now(),
        )
        if (receipt.state == RECOVERY_COMPLETED) {
            try {
                requireCompletedRecovery(receipt, prepared.plan, request)
                repository.updateCaptureRecoveryState(
                    planId,
                    expectedStates = CaptureRecoveryPlanState.entries.toSet(),
                    state = CaptureRecoveryPlanState.Completed,
                    updatedAt = now(),
                )
                return@withLock CaptureRecoveryDrainResult(
                    planId = planId,
                    state = CaptureRecoveryPlanState.Completed,
                    receiptId = receipt.id,
                )
            } catch (error: CaptureRecoveryProtocolException) {
                repository.updateCaptureRecoveryState(
                    planId,
                    expectedStates = CaptureRecoveryPlanState.entries.toSet(),
                    state = CaptureRecoveryPlanState.Conflict,
                    updatedAt = now(),
                )
                return@withLock resultFor(
                    prepared.plan,
                    error,
                    retryable = false,
                    receiptId = receipt.id,
                    stateOverride = CaptureRecoveryPlanState.Conflict,
                )
            }
        }

        if (prepared.media.isEmpty()) {
            // The current server completes note-only receipts during create, but
            // keep the explicit completion call for a future accepted response.
            try {
                receipt = call(context, prepared.plan.targetWorkspaceId) {
                    it.completeCaptureRecovery(receipt.id)
                }.also { validateRecoveryView(it, prepared.plan, request) }
                requireCompletedRecovery(receipt, prepared.plan, request)
            } catch (error: CaptureRecoveryProtocolException) {
                repository.updateCaptureRecoveryState(
                    planId,
                    expectedStates = CaptureRecoveryPlanState.entries.toSet(),
                    state = CaptureRecoveryPlanState.Conflict,
                    updatedAt = now(),
                )
                return@withLock resultFor(
                    prepared.plan,
                    error,
                    retryable = false,
                    receiptId = receipt.id,
                    stateOverride = CaptureRecoveryPlanState.Conflict,
                )
            } catch (error: PandaryApiException) {
                if (error.statusCode == 409) {
                    repository.updateCaptureRecoveryState(
                        planId,
                        expectedStates = CaptureRecoveryPlanState.entries.toSet(),
                        state = CaptureRecoveryPlanState.Conflict,
                        updatedAt = now(),
                    )
                    return@withLock resultFor(
                        prepared.plan,
                        error,
                        retryable = false,
                        receiptId = receipt.id,
                        stateOverride = CaptureRecoveryPlanState.Conflict,
                    )
                }
                if (error.statusCode == 422) {
                    repository.updateCaptureRecoveryState(
                        planId,
                        expectedStates = CaptureRecoveryPlanState.entries.toSet(),
                        state = CaptureRecoveryPlanState.Failed,
                        updatedAt = now(),
                    )
                    return@withLock resultFor(
                        prepared.plan,
                        error,
                        retryable = false,
                        receiptId = receipt.id,
                        stateOverride = CaptureRecoveryPlanState.Failed,
                    )
                }
                return@withLock resultFor(prepared.plan, error, retryable = true, receipt.id)
            } catch (error: Throwable) {
                if (error is CancellationException) throw error
                return@withLock resultFor(prepared.plan, error, retryable = true, receipt.id)
            }
            repository.updateCaptureRecoveryState(
                planId,
                expectedStates = CaptureRecoveryPlanState.entries.toSet(),
                state = CaptureRecoveryPlanState.Completed,
                updatedAt = now(),
            )
            return@withLock CaptureRecoveryDrainResult(
                planId = planId,
                state = CaptureRecoveryPlanState.Completed,
                receiptId = receipt.id,
            )
        }

        repository.updateCaptureRecoveryState(
            planId,
            expectedStates = setOf(
                CaptureRecoveryPlanState.MetadataAccepted,
                CaptureRecoveryPlanState.Uploading,
            ),
            state = CaptureRecoveryPlanState.Uploading,
            updatedAt = now(),
        )
        var uploaded = 0
        try {
            prepared.media.forEach { media ->
                var upload = call(context, prepared.plan.targetWorkspaceId) {
                    it.createUploadSession(
                        UploadSessionRequest(
                            clientUploadId = media.manifest.clientUploadId,
                            ingestionEntryId = prepared.plan.targetEntryId,
                            expectedSha256 = media.manifest.sha256,
                            expectedSize = media.manifest.byteSize,
                            mimeType = media.manifest.mimeType,
                        ),
                    )
                }
                validateUploadSession(upload, media, prepared.plan.targetEntryId)
                if (upload.status != UPLOAD_COMMITTED) {
                    // This is intentionally immediately before the binary PUT;
                    // receipt metadata and upload-session creation carry no path.
                    val latestMedia = repository.verifyCaptureRecoveryMediaForUpload(
                        planId,
                        media.manifest.id,
                    )
                    protocolCheck(
                        latestMedia.manifest == media.manifest,
                        "media manifest changed during upload",
                    )
                    upload = call(context, prepared.plan.targetWorkspaceId) {
                        it.uploadMedia(
                            "/api/v1/media/uploads/${canonicalUploadSessionId(upload.id)}",
                            File(latestMedia.sourcePath),
                        )
                    }
                    validateUploadSession(upload, media, prepared.plan.targetEntryId)
                    require(upload.status == UPLOAD_COMMITTED) {
                        "The server did not commit recovered media"
                    }
                }
                validateCommittedMedia(upload, media)
                uploaded += 1
            }
        } catch (error: CaptureRecoveryPreflightException) {
            repository.updateCaptureRecoveryState(
                planId,
                expectedStates = CaptureRecoveryPlanState.entries.toSet(),
                state = CaptureRecoveryPlanState.PreflightFailed,
                updatedAt = now(),
            )
            return@withLock resultFor(
                prepared.plan,
                error,
                retryable = false,
                receiptId = receipt.id,
                uploadedMediaCount = uploaded,
                stateOverride = CaptureRecoveryPlanState.PreflightFailed,
            )
        } catch (error: CaptureRecoveryProtocolException) {
            repository.updateCaptureRecoveryState(
                planId,
                expectedStates = CaptureRecoveryPlanState.entries.toSet(),
                state = CaptureRecoveryPlanState.Conflict,
                updatedAt = now(),
            )
            return@withLock resultFor(
                prepared.plan,
                error,
                retryable = false,
                receiptId = receipt.id,
                uploadedMediaCount = uploaded,
                stateOverride = CaptureRecoveryPlanState.Conflict,
            )
        } catch (error: PandaryApiException) {
            if (error.statusCode == 409) {
                repository.updateCaptureRecoveryState(
                    planId,
                    expectedStates = CaptureRecoveryPlanState.entries.toSet(),
                    state = CaptureRecoveryPlanState.Conflict,
                    updatedAt = now(),
                )
                return@withLock resultFor(
                    prepared.plan,
                    error,
                    retryable = false,
                    receiptId = receipt.id,
                    uploadedMediaCount = uploaded,
                    stateOverride = CaptureRecoveryPlanState.Conflict,
                )
            }
            if (error.statusCode == 422) {
                repository.updateCaptureRecoveryState(
                    planId,
                    expectedStates = CaptureRecoveryPlanState.entries.toSet(),
                    state = CaptureRecoveryPlanState.Failed,
                    updatedAt = now(),
                )
                return@withLock resultFor(
                    prepared.plan,
                    error,
                    retryable = false,
                    receiptId = receipt.id,
                    uploadedMediaCount = uploaded,
                    stateOverride = CaptureRecoveryPlanState.Failed,
                )
            }
            return@withLock resultFor(
                prepared.plan,
                error,
                retryable = true,
                receiptId = receipt.id,
                uploadedMediaCount = uploaded,
                stateOverride = CaptureRecoveryPlanState.Uploading,
            )
        } catch (error: Throwable) {
            if (error is CancellationException) throw error
            return@withLock resultFor(
                prepared.plan,
                error,
                retryable = true,
                receiptId = receipt.id,
                uploadedMediaCount = uploaded,
                stateOverride = CaptureRecoveryPlanState.Uploading,
            )
        }

        try {
            receipt = call(context, prepared.plan.targetWorkspaceId) {
                it.completeCaptureRecovery(receipt.id)
            }.also { validateRecoveryView(it, prepared.plan, request) }
            requireCompletedRecovery(receipt, prepared.plan, request)
        } catch (error: CaptureRecoveryProtocolException) {
            repository.updateCaptureRecoveryState(
                planId,
                expectedStates = CaptureRecoveryPlanState.entries.toSet(),
                state = CaptureRecoveryPlanState.Conflict,
                updatedAt = now(),
            )
            return@withLock resultFor(
                prepared.plan,
                error,
                retryable = false,
                receiptId = receipt.id,
                uploadedMediaCount = uploaded,
                stateOverride = CaptureRecoveryPlanState.Conflict,
            )
        } catch (error: PandaryApiException) {
            if (error.statusCode == 409) {
                repository.updateCaptureRecoveryState(
                    planId,
                    expectedStates = CaptureRecoveryPlanState.entries.toSet(),
                    state = CaptureRecoveryPlanState.Conflict,
                    updatedAt = now(),
                )
                return@withLock resultFor(
                    prepared.plan,
                    error,
                    retryable = false,
                    receiptId = receipt.id,
                    uploadedMediaCount = uploaded,
                    stateOverride = CaptureRecoveryPlanState.Conflict,
                )
            }
            if (error.statusCode == 422) {
                repository.updateCaptureRecoveryState(
                    planId,
                    expectedStates = CaptureRecoveryPlanState.entries.toSet(),
                    state = CaptureRecoveryPlanState.Failed,
                    updatedAt = now(),
                )
                return@withLock resultFor(
                    prepared.plan,
                    error,
                    retryable = false,
                    receiptId = receipt.id,
                    uploadedMediaCount = uploaded,
                    stateOverride = CaptureRecoveryPlanState.Failed,
                )
            }
            return@withLock resultFor(
                prepared.plan,
                error,
                retryable = true,
                receiptId = receipt.id,
                uploadedMediaCount = uploaded,
                stateOverride = CaptureRecoveryPlanState.Uploading,
            )
        } catch (error: Throwable) {
            if (error is CancellationException) throw error
            return@withLock resultFor(
                prepared.plan,
                error,
                retryable = true,
                receiptId = receipt.id,
                uploadedMediaCount = uploaded,
                stateOverride = CaptureRecoveryPlanState.Uploading,
            )
        }
        repository.updateCaptureRecoveryState(
            planId,
            expectedStates = CaptureRecoveryPlanState.entries.toSet(),
            state = CaptureRecoveryPlanState.Completed,
            updatedAt = now(),
        )
        CaptureRecoveryDrainResult(
            planId = planId,
            state = CaptureRecoveryPlanState.Completed,
            receiptId = receipt.id,
            uploadedMediaCount = uploaded,
        )
    }

    private suspend fun requireTargetWorkspace(targetWorkspaceId: String): StoredServerSession {
        val session = sessionManager.activeSession()
            ?: throw CaptureRecoveryWorkspaceException("Sign in to recover this capture")
        if (session.workspaceId != targetWorkspaceId) {
            throw CaptureRecoveryWorkspaceException(
                "Capture recovery requires the target workspace to remain active",
            )
        }
        return session
    }

    private suspend fun <T> call(
        context: RecoverySessionContext,
        targetWorkspaceId: String,
        operation: suspend (CatalogueSyncApi) -> T,
    ): T {
        ensureContextWorkspace(context, targetWorkspaceId)
        return try {
            val result = operation(context.api)
            ensureContextWorkspace(context, targetWorkspaceId)
            result
        } catch (error: PandaryApiException) {
            if (error.statusCode != 401) throw error
            val refreshed = sessionManager.refreshAfterUnauthorized(context.session.accessToken)
                ?: throw error
            if (refreshed.workspaceId != targetWorkspaceId) {
                throw CaptureRecoveryWorkspaceException(
                    "The session changed workspace while refreshing capture recovery",
                )
            }
            context.session = refreshed
            context.api = apiFactory(refreshed)
            val result = operation(context.api)
            ensureContextWorkspace(context, targetWorkspaceId)
            result
        }
    }

    private suspend fun ensureContextWorkspace(
        context: RecoverySessionContext,
        targetWorkspaceId: String,
    ) {
        val active = requireTargetWorkspace(targetWorkspaceId)
        if (
            active.serverUrl != context.session.serverUrl ||
            active.accessToken != context.session.accessToken
        ) {
            context.session = active
            context.api = apiFactory(active)
        }
    }

    private fun validateRecoveryView(
        response: RemoteCaptureRecoveryView,
        plan: CaptureRecoveryPlan,
        request: CaptureRecoveryCreateRequest,
    ) {
        protocolCheck(response.sourceWorkspaceId == request.sourceWorkspaceId, "source workspace")
        protocolCheck(response.sourceCaptureId == request.sourceCaptureId, "source capture")
        protocolCheck(response.manifestDigest == request.manifestDigest, "manifest digest")
        protocolCheck(response.targetBatchId == request.targetBatchId, "target batch")
        protocolCheck(
            response.targetClientOperationId == request.targetClientOperationId,
            "target client operation",
        )
        protocolCheck(response.targetEntryId == request.targetEntryId, "target entry")
        protocolCheck(
            response.targetClientEntryId == request.targetClientEntryId,
            "target client entry",
        )
        protocolCheck(response.targetNodeId == request.targetNodeId, "target node")
        protocolCheck(
            response.targetObservationId == request.targetObservationId,
            "target observation",
        )
        protocolCheck(response.destinationNodeId == request.destinationNodeId, "destination")
        protocolCheck(response.expectedMediaCount == request.media.size, "expected media count")
        protocolCheck(response.media.size == request.media.size, "media manifest count")
        response.media.zip(request.media).forEach { (remote, expected) ->
            protocolCheck(
                remote.clientUploadId == expected.clientUploadId,
                "client upload identity",
            )
            protocolCheck(remote.expectedSha256 == expected.expectedSha256, "media digest")
            protocolCheck(remote.expectedSize == expected.expectedSize, "media size")
            protocolCheck(remote.mimeType == expected.mimeType, "media MIME")
        }
        protocolCheck(
            response.state == RECOVERY_ACCEPTED || response.state == RECOVERY_COMPLETED,
            "recovery state",
        )
        protocolCheck(
            response.attachedMediaCount in 0..response.expectedMediaCount,
            "attached media count",
        )
        protocolCheck(response.id.isNotBlank(), "receipt identity")
        // Keep this check explicit so a future caller cannot accidentally pass a
        // response validated against a different immutable plan.
        protocolCheck(plan.targetEntryId == request.targetEntryId, "plan target entry")
    }

    private fun validateLocalPlan(prepared: CaptureRecoveryDispatchPlan) {
        protocolCheck(prepared.plan.processingIntent == "none", "processing intent")
        val identities = listOf(
            prepared.plan.targetBatchId,
            prepared.plan.targetClientOperationId,
            prepared.plan.targetEntryId,
            prepared.plan.targetClientEntryId,
            prepared.plan.targetNodeId,
            prepared.plan.targetObservationId,
        )
        protocolCheck(identities.all(String::isNotBlank), "target identities")
        protocolCheck(identities.distinct().size == identities.size, "target identities are fresh")
        protocolCheck(
            prepared.plan.sourceWorkspaceId != prepared.plan.targetWorkspaceId,
            "workspace boundary",
        )
        protocolCheck(
            prepared.media.map {
                it.manifest.clientUploadId
            }.distinct().size == prepared.media.size,
            "upload identities",
        )
    }

    private fun requireCompletedRecovery(
        response: RemoteCaptureRecoveryView,
        plan: CaptureRecoveryPlan,
        request: CaptureRecoveryCreateRequest,
    ) {
        validateRecoveryView(response, plan, request)
        protocolCheck(response.state == RECOVERY_COMPLETED, "completed recovery state")
        protocolCheck(
            response.attachedMediaCount == response.expectedMediaCount,
            "completed media count",
        )
    }

    private fun validateUploadSession(
        response: RemoteUploadSession,
        media: CaptureRecoveryDispatchMedia,
        targetEntryId: String,
    ) {
        canonicalUploadSessionId(response.id)
        protocolCheck(
            response.clientUploadId == media.manifest.clientUploadId,
            "upload client identity",
        )
        protocolCheck(response.ingestionEntryId == targetEntryId, "upload target entry")
        protocolCheck(response.expectedSha256 == media.manifest.sha256, "upload digest")
        protocolCheck(response.expectedSize == media.manifest.byteSize, "upload size")
        protocolCheck(response.mimeType == media.manifest.mimeType, "upload MIME")
        protocolCheck(
            response.status in setOf("pending", "uploading", UPLOAD_COMMITTED),
            "upload state",
        )
    }

    private fun validateCommittedMedia(
        response: RemoteUploadSession,
        media: CaptureRecoveryDispatchMedia,
    ) {
        val asset = response.media
        protocolCheck(response.status == UPLOAD_COMMITTED, "committed upload state")
        protocolCheck(asset != null, "committed media identity")
        protocolCheck(asset!!.sha256 == media.manifest.sha256, "committed media digest")
        protocolCheck(asset.byteSize == media.manifest.byteSize, "committed media size")
        protocolCheck(asset.mimeType == media.manifest.mimeType, "committed media MIME")
        protocolCheck(asset.status == "available", "committed media availability")
    }

    private fun protocolCheck(condition: Boolean, field: String) {
        if (!condition) throw CaptureRecoveryProtocolException("Recovery response mismatch: $field")
    }

    private fun canonicalUploadSessionId(value: String): String {
        val normalized = value.trim()
        val parsed = runCatching { UUID.fromString(normalized) }.getOrNull()
        protocolCheck(parsed != null && parsed.toString() == normalized, "upload session identity")
        return normalized
    }

    private fun resultFor(
        plan: CaptureRecoveryPlan,
        error: Throwable,
        retryable: Boolean,
        receiptId: String? = null,
        uploadedMediaCount: Int = 0,
        stateOverride: CaptureRecoveryPlanState? = null,
    ) = CaptureRecoveryDrainResult(
        planId = plan.id,
        state = stateOverride ?: plan.state,
        receiptId = receiptId,
        uploadedMediaCount = uploadedMediaCount,
        retryable = retryable,
        error = error.message ?: error::class.simpleName,
    )

    private data class RecoverySessionContext(
        var session: StoredServerSession,
        var api: CatalogueSyncApi,
    )

    private companion object {
        const val RECOVERY_ACCEPTED = "accepted"
        const val RECOVERY_COMPLETED = "completed"
        const val UPLOAD_COMMITTED = "committed"
    }
}

private fun CaptureRecoveryPlan.toRecoveryRequest(media: List<CaptureRecoveryDispatchMedia>) =
    CaptureRecoveryCreateRequest(
        sourceWorkspaceId = sourceWorkspaceId,
        sourceCaptureId = sourceCaptureId,
        manifestDigest = sourceManifestSha256,
        targetBatchId = targetBatchId,
        targetClientOperationId = targetClientOperationId,
        targetEntryId = targetEntryId,
        targetClientEntryId = targetClientEntryId,
        targetNodeId = targetNodeId,
        targetObservationId = targetObservationId,
        destinationNodeId = targetLocationId,
        kind = recoveryKind(sourceMode),
        provisionalName = sourceTitle.takeIf(String::isNotBlank),
        note = sourceTextNote,
        capturedAt = Instant.ofEpochMilli(sourceCreatedAt).toString(),
        quantity = sourceQuantity,
        media = media.map { item ->
            CaptureRecoveryMediaRequest(
                clientUploadId = item.manifest.clientUploadId,
                expectedSha256 = item.manifest.sha256,
                expectedSize = item.manifest.byteSize,
                mimeType = item.manifest.mimeType,
            )
        },
    )

private fun recoveryKind(mode: CaptureMode): String = when (mode) {
    CaptureMode.Snap -> "photo"
    CaptureMode.Speak -> "audio"
    CaptureMode.Write -> "note"
    CaptureMode.SnapAndSpeak, CaptureMode.SnapAndWrite -> "mixed"
}
