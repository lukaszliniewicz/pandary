package io.github.lukaszliniewicz.pandary.ui

import io.github.lukaszliniewicz.pandary.domain.CaptureRecoveryCandidate
import io.github.lukaszliniewicz.pandary.domain.CaptureRecoveryEligibility
import io.github.lukaszliniewicz.pandary.domain.CaptureRecoveryManifestConflictException
import io.github.lukaszliniewicz.pandary.domain.CaptureRecoveryPlan
import io.github.lukaszliniewicz.pandary.domain.CaptureRecoveryPlanState
import io.github.lukaszliniewicz.pandary.domain.CaptureRecoveryPreflightException
import io.github.lukaszliniewicz.pandary.sync.CaptureRecoveryDrainResult
import io.github.lukaszliniewicz.pandary.text.t
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.launch

enum class CaptureRecoveryUiPhase {
    Locked,
    Loading,
    Ready,
    Planning,
    PlanReady,
    ExistingPlanBound,
    Draining,
    Completed,
    Error,
}

/**
 * Recovery state is deliberately a short-lived ViewModel projection. It only
 * contains candidate/plan metadata; source media paths remain in Room's
 * app-private dispatch tables and are never copied into UI state.
 */
data class CaptureRecoveryUiState(
    val phase: CaptureRecoveryUiPhase = CaptureRecoveryUiPhase.Locked,
    val unlocked: Boolean = false,
    val activeWorkspaceId: String? = null,
    val candidates: List<CaptureRecoveryCandidate> = emptyList(),
    val selectedSourceCaptureId: String? = null,
    val selectedTargetLocationId: String? = null,
    /** The immutable plan, including its persisted target location if existing. */
    val plan: CaptureRecoveryPlan? = null,
    /** A safe, user-facing summary. Raw exception messages are never retained. */
    val detail: String? = null,
    val lastDrainState: CaptureRecoveryPlanState? = null,
    val lastDrainRetryable: Boolean = false,
    val lastUploadedMediaCount: Int = 0,
)

/**
 * Coordinates the explicit, credential-gated recovery flow. It has no
 * background trigger and does not discover or drain plans on its own.
 */
class CaptureRecoveryCoordinator(
    private val scope: CoroutineScope,
    private val loadCandidates: suspend (
        targetWorkspaceId: String,
    ) -> List<CaptureRecoveryCandidate>,
    private val createPlan: suspend (
        sourceWorkspaceId: String,
        sourceCaptureId: String,
        targetWorkspaceId: String,
        targetLocationId: String,
    ) -> CaptureRecoveryPlan,
    private val drainPlan: suspend (planId: String) -> CaptureRecoveryDrainResult,
    private val activeWorkspaceId: () -> String?,
    private val activeTargetLocationIds: () -> Set<String>,
) {
    private val mutableState = MutableStateFlow(CaptureRecoveryUiState())
    val state: StateFlow<CaptureRecoveryUiState> = mutableState.asStateFlow()

    private var generation = 0L
    private var job: Job? = null

    /**
     * The caller must invoke this only after Android caller authentication has
     * succeeded. Until then this coordinator performs no candidate query.
     */
    fun loadAfterUnlockGranted(targetWorkspaceId: String) {
        val workspaceId = targetWorkspaceId.trim()
        if (workspaceId.isEmpty() || activeWorkspaceId() != workspaceId) {
            clearSynchronously()
            return
        }
        val token = beginGeneration()
        mutableState.value = CaptureRecoveryUiState(
            phase = CaptureRecoveryUiPhase.Loading,
            unlocked = true,
            activeWorkspaceId = workspaceId,
        )
        job = scope.launch {
            try {
                val candidates = loadCandidates(workspaceId)
                if (!isCurrent(token, workspaceId)) return@launch
                mutableState.value = CaptureRecoveryUiState(
                    phase = CaptureRecoveryUiPhase.Ready,
                    unlocked = true,
                    activeWorkspaceId = workspaceId,
                    candidates = candidates,
                )
            } catch (error: CancellationException) {
                throw error
            } catch (error: Throwable) {
                if (!isCurrent(token, workspaceId)) return@launch
                mutableState.value = CaptureRecoveryUiState(
                    phase = CaptureRecoveryUiPhase.Error,
                    unlocked = true,
                    activeWorkspaceId = workspaceId,
                    detail = safeRecoveryError(error),
                )
            }
        }
    }

    fun selectCandidate(sourceCaptureId: String) {
        // A new selection invalidates any prior load/plan callback before we
        // inspect the candidate, including an invalid/stale UI callback.
        beginGeneration()
        val current = mutableState.value
        val candidate = current.candidates.firstOrNull { it.sourceCaptureId == sourceCaptureId }
            ?: return
        if (candidate.eligibility != CaptureRecoveryEligibility.Candidate) {
            mutableState.value = current.copy(
                phase = CaptureRecoveryUiPhase.Error,
                detail = t("This capture is not available for safe recovery."),
            )
            return
        }
        mutableState.value = current.copy(
            phase = CaptureRecoveryUiPhase.Ready,
            selectedSourceCaptureId = candidate.sourceCaptureId,
            selectedTargetLocationId = null,
            plan = null,
            detail = null,
            lastDrainState = null,
            lastDrainRetryable = false,
            lastUploadedMediaCount = 0,
        )
    }

    fun selectTargetLocation(locationId: String) {
        val current = mutableState.value
        if (!current.unlocked || current.activeWorkspaceId != activeWorkspaceId()) return
        if (locationId !in activeTargetLocationIds()) {
            mutableState.value = current.copy(
                phase = CaptureRecoveryUiPhase.Error,
                detail = t("Choose a location in the active workspace."),
            )
            return
        }
        val boundPlan = current.plan?.takeIf { it.wasExisting }
        if (boundPlan != null && boundPlan.targetLocationId != locationId) {
            // Keep the persisted location selected so the UI cannot imply that
            // a different choice will be used by the immutable plan.
            beginGeneration()
            mutableState.value = current.copy(
                phase = CaptureRecoveryUiPhase.ExistingPlanBound,
                selectedTargetLocationId = boundPlan.targetLocationId,
                detail = t(
                    "A saved recovery is bound to its existing location. Resume it or review it again.",
                ),
            )
            return
        }
        beginGeneration()
        mutableState.value = current.copy(
            phase = CaptureRecoveryUiPhase.Ready,
            selectedTargetLocationId = locationId,
            detail = null,
        )
    }

    fun createSelectedPlan() {
        val current = mutableState.value
        val workspaceId = current.activeWorkspaceId
        val sourceCaptureId = current.selectedSourceCaptureId
        val targetLocationId = current.selectedTargetLocationId
        val candidate = current.candidates.firstOrNull { it.sourceCaptureId == sourceCaptureId }
        if (
            !current.unlocked ||
            workspaceId == null ||
            workspaceId != activeWorkspaceId() ||
            candidate == null ||
            candidate.eligibility != CaptureRecoveryEligibility.Candidate ||
            targetLocationId == null ||
            targetLocationId !in activeTargetLocationIds()
        ) {
            mutableState.value = current.copy(
                phase = CaptureRecoveryUiPhase.Error,
                detail = t("Choose an eligible capture and an active-workspace location first."),
            )
            return
        }

        val token = beginGeneration()
        mutableState.value = current.copy(
            phase = CaptureRecoveryUiPhase.Planning,
            detail = null,
        )
        job = scope.launch {
            try {
                val plan = createPlan(
                    candidate.sourceWorkspaceId,
                    candidate.sourceCaptureId,
                    workspaceId,
                    targetLocationId,
                )
                if (!isCurrent(token, workspaceId)) return@launch
                val existing = plan.wasExisting
                val terminal = plan.state == CaptureRecoveryPlanState.Failed ||
                    plan.state == CaptureRecoveryPlanState.Conflict
                val completed = plan.state == CaptureRecoveryPlanState.Completed
                mutableState.value = current.copy(
                    phase = when {
                        completed -> CaptureRecoveryUiPhase.Completed
                        terminal -> CaptureRecoveryUiPhase.Error
                        existing -> CaptureRecoveryUiPhase.ExistingPlanBound
                        else -> CaptureRecoveryUiPhase.PlanReady
                    },
                    plan = plan,
                    // If an existing plan was returned, expose only its
                    // persisted location. The requested location is not used.
                    selectedTargetLocationId = plan.targetLocationId,
                    detail = when {
                        completed -> t("Recovery completed.")

                        terminal ->
                            t(
                                "This saved recovery cannot continue. Review the retained capture again.",
                            )

                        existing ->
                            t(
                                "A saved recovery is bound to its existing location. Resume it explicitly to continue.",
                            )

                        else ->
                            t(
                                "Recovery plan is ready. Continue explicitly when you want to send it.",
                            )
                    },
                )
            } catch (error: CancellationException) {
                throw error
            } catch (error: Throwable) {
                if (!isCurrent(token, workspaceId)) return@launch
                mutableState.value = current.copy(
                    phase = CaptureRecoveryUiPhase.Error,
                    detail = safeRecoveryError(error),
                )
            }
        }
    }

    /** Resumes an existing bound plan only after an explicit caller action. */
    fun resumeBoundPlan() {
        val plan = mutableState.value.plan ?: run {
            mutableState.value = mutableState.value.copy(
                phase = CaptureRecoveryUiPhase.Error,
                detail = t("Choose a recovery plan first."),
            )
            return
        }
        drainPlanExplicitly(plan.id)
    }

    /** Explicit plan-ID entry point; it is never invoked by background work. */
    fun drainPlanExplicitly(planId: String) {
        val current = mutableState.value
        val plan = current.plan
        if (current.phase == CaptureRecoveryUiPhase.Draining) return
        if (!current.unlocked || current.activeWorkspaceId != activeWorkspaceId()) return
        if (plan == null || plan.id != planId) {
            mutableState.value = current.copy(
                phase = CaptureRecoveryUiPhase.Error,
                detail = t("Choose the recovery plan you want to resume."),
            )
            return
        }
        if (
            plan.state == CaptureRecoveryPlanState.Failed ||
            plan.state == CaptureRecoveryPlanState.Conflict ||
            plan.state == CaptureRecoveryPlanState.Completed
        ) {
            mutableState.value = current.copy(
                phase = if (plan.state == CaptureRecoveryPlanState.Completed) {
                    CaptureRecoveryUiPhase.Completed
                } else {
                    CaptureRecoveryUiPhase.Error
                },
                detail = if (plan.state == CaptureRecoveryPlanState.Completed) {
                    t("Recovery completed.")
                } else {
                    t("This saved recovery cannot continue. Review the retained capture again.")
                },
            )
            return
        }

        val workspaceId = current.activeWorkspaceId ?: return
        val token = beginGeneration()
        mutableState.value = current.copy(
            phase = CaptureRecoveryUiPhase.Draining,
            detail = null,
        )
        job = scope.launch {
            try {
                val result = drainPlan(planId)
                if (!isCurrent(token, workspaceId)) return@launch
                val state = result.state
                val completed = state == CaptureRecoveryPlanState.Completed
                val terminal = state == null ||
                    state == CaptureRecoveryPlanState.Failed ||
                    state == CaptureRecoveryPlanState.Conflict
                mutableState.value = current.copy(
                    phase = when {
                        completed -> CaptureRecoveryUiPhase.Completed
                        terminal -> CaptureRecoveryUiPhase.Error
                        else -> CaptureRecoveryUiPhase.PlanReady
                    },
                    // A null state is authoritative "plan not found". Drop the
                    // stale binding so no queued/non-UI callback can dispatch it again.
                    plan = state?.let { plan.copy(state = it) },
                    detail = if (completed) {
                        t("Recovery completed.")
                    } else if (terminal) {
                        t("This saved recovery cannot continue. Review the retained capture again.")
                    } else if (result.retryable) {
                        t("Recovery can be retried when the connection is available.")
                    } else {
                        t("Recovery needs attention before it can continue.")
                    },
                    lastDrainState = state,
                    lastDrainRetryable = result.retryable,
                    lastUploadedMediaCount = result.uploadedMediaCount,
                )
            } catch (error: CancellationException) {
                throw error
            } catch (error: Throwable) {
                if (!isCurrent(token, workspaceId)) return@launch
                mutableState.value = current.copy(
                    phase = CaptureRecoveryUiPhase.Error,
                    detail = safeRecoveryError(error),
                )
            }
        }
    }

    /** Clear before sign-out, identity changes, workspace changes, or backgrounding. */
    fun clearSynchronously() {
        generation += 1
        job?.cancel()
        job = null
        mutableState.value = CaptureRecoveryUiState()
    }

    /** Clears only when the active workspace really changed. */
    fun onActiveWorkspaceChanged(workspaceId: String?) {
        if (mutableState.value.activeWorkspaceId != null &&
            mutableState.value.activeWorkspaceId != workspaceId
        ) {
            clearSynchronously()
        }
    }

    private fun beginGeneration(): Long {
        generation += 1
        job?.cancel()
        job = null
        return generation
    }

    private fun isCurrent(token: Long, workspaceId: String): Boolean = token == generation &&
        mutableState.value.unlocked &&
        mutableState.value.activeWorkspaceId == workspaceId &&
        activeWorkspaceId() == workspaceId
}

private fun safeRecoveryError(error: Throwable): String = when (error) {
    is CaptureRecoveryManifestConflictException ->
        t("This capture changed after its saved recovery was created. Review it again.")

    is CaptureRecoveryPreflightException ->
        t("This capture is not available for safe recovery.")

    else -> t("Recovery is temporarily unavailable. Try again.")
}
