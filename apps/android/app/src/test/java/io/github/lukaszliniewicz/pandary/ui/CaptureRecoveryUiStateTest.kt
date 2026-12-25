package io.github.lukaszliniewicz.pandary.ui

import io.github.lukaszliniewicz.pandary.domain.CaptureMode
import io.github.lukaszliniewicz.pandary.domain.CaptureRecoveryCandidate
import io.github.lukaszliniewicz.pandary.domain.CaptureRecoveryEligibility
import io.github.lukaszliniewicz.pandary.domain.CaptureRecoveryPlan
import io.github.lukaszliniewicz.pandary.domain.CaptureRecoveryPlanState
import io.github.lukaszliniewicz.pandary.sync.CaptureRecoveryDrainResult
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class CaptureRecoveryUiStateTest {
    @Test
    fun lockedStateDoesNotQueryCandidates() {
        var loads = 0
        val coordinator = coordinator(
            loadCandidates = {
                loads += 1
                listOf(candidate())
            },
        )

        assertEquals(CaptureRecoveryUiPhase.Locked, coordinator.state.value.phase)
        assertFalse(coordinator.state.value.unlocked)
        assertEquals(0, loads)
    }

    @Test
    fun staleUnlockLoadCannotRepublishAfterWorkspaceAndAuthGenerationChange() {
        val first = CompletableDeferred<List<CaptureRecoveryCandidate>>()
        val second = CompletableDeferred<List<CaptureRecoveryCandidate>>()
        var activeWorkspace = WORKSPACE_A
        val coordinator = coordinator(
            activeWorkspace = { activeWorkspace },
            loadCandidates = { workspaceId ->
                if (workspaceId == WORKSPACE_A) first.await() else second.await()
            },
        )

        coordinator.loadAfterUnlockGranted(WORKSPACE_A)
        activeWorkspace = WORKSPACE_B
        coordinator.loadAfterUnlockGranted(WORKSPACE_B)
        first.complete(listOf(candidate(sourceWorkspaceId = WORKSPACE_A)))
        second.complete(listOf(candidate(sourceWorkspaceId = WORKSPACE_B)))

        assertEquals(CaptureRecoveryUiPhase.Ready, coordinator.state.value.phase)
        assertEquals(WORKSPACE_B, coordinator.state.value.activeWorkspaceId)
        assertEquals(WORKSPACE_B, coordinator.state.value.candidates.single().sourceWorkspaceId)
        coordinator.clearSynchronously()
    }

    @Test
    fun clearSynchronouslyRemovesUnlockedStateOnWorkspaceOrSignOutBoundary() {
        val coordinator = coordinator()
        coordinator.loadAfterUnlockGranted(WORKSPACE_A)
        assertTrue(coordinator.state.value.unlocked)

        coordinator.onActiveWorkspaceChanged(WORKSPACE_B)
        assertEquals(CaptureRecoveryUiPhase.Locked, coordinator.state.value.phase)
        assertFalse(coordinator.state.value.unlocked)

        coordinator.loadAfterUnlockGranted(WORKSPACE_B)
        coordinator.clearSynchronously()
        assertEquals(CaptureRecoveryUiState(), coordinator.state.value)
    }

    @Test
    fun existingPlanBoundToACannotPretendSelectedBWillBeUsed() {
        var requestedTarget: String? = null
        var drains = 0
        val bound = plan(targetLocationId = LOCATION_A, wasExisting = true)
        val coordinator = coordinator(
            createPlan = { _, _, _, targetLocationId ->
                requestedTarget = targetLocationId
                bound
            },
            drainPlan = {
                drains += 1
                CaptureRecoveryDrainResult(it, CaptureRecoveryPlanState.Completed)
            },
        )
        coordinator.loadAfterUnlockGranted(WORKSPACE_A)
        coordinator.selectCandidate(CAPTURE_ID)
        coordinator.selectTargetLocation(LOCATION_B)
        coordinator.createSelectedPlan()

        assertEquals(LOCATION_B, requestedTarget)
        assertEquals(CaptureRecoveryUiPhase.ExistingPlanBound, coordinator.state.value.phase)
        assertEquals(LOCATION_A, coordinator.state.value.plan?.targetLocationId)
        assertEquals(LOCATION_A, coordinator.state.value.selectedTargetLocationId)
        assertTrue(coordinator.state.value.detail.orEmpty().contains("bound"))
        assertEquals(0, drains)
    }

    @Test
    fun explicitPlanIdDrainIsTheOnlyPathThatInvokesDrainer() {
        var drains = 0
        var drainedId: String? = null
        val planned = plan(targetLocationId = LOCATION_A, wasExisting = false)
        val coordinator = coordinator(
            createPlan = { _, _, _, _ -> planned },
            drainPlan = { planId ->
                drains += 1
                drainedId = planId
                CaptureRecoveryDrainResult(planId, CaptureRecoveryPlanState.Completed)
            },
        )
        coordinator.loadAfterUnlockGranted(WORKSPACE_A)
        coordinator.selectCandidate(CAPTURE_ID)
        coordinator.selectTargetLocation(LOCATION_A)
        coordinator.createSelectedPlan()
        assertEquals(0, drains)

        coordinator.drainPlanExplicitly(planned.id)
        assertEquals(1, drains)
        assertEquals(planned.id, drainedId)
        assertEquals(CaptureRecoveryUiPhase.Completed, coordinator.state.value.phase)
        assertEquals(CaptureRecoveryPlanState.Completed, coordinator.state.value.lastDrainState)
    }

    @Test
    fun repeatedContinueWhileDrainIsActiveDoesNotRestartIt() {
        val drain = CompletableDeferred<CaptureRecoveryDrainResult>()
        var drains = 0
        val planned = plan(targetLocationId = LOCATION_A, wasExisting = false)
        val coordinator = coordinator(
            createPlan = { _, _, _, _ -> planned },
            drainPlan = {
                drains += 1
                drain.await()
            },
        )
        coordinator.loadAfterUnlockGranted(WORKSPACE_A)
        coordinator.selectCandidate(CAPTURE_ID)
        coordinator.selectTargetLocation(LOCATION_A)
        coordinator.createSelectedPlan()

        coordinator.drainPlanExplicitly(planned.id)
        coordinator.drainPlanExplicitly(planned.id)

        assertEquals(1, drains)
        assertEquals(CaptureRecoveryUiPhase.Draining, coordinator.state.value.phase)
        drain.complete(CaptureRecoveryDrainResult(planned.id, CaptureRecoveryPlanState.Completed))
        assertEquals(CaptureRecoveryUiPhase.Completed, coordinator.state.value.phase)
    }

    @Test
    fun terminalDrainStateIsAuthoritativeAndCannotDispatchAgain() {
        var drains = 0
        val planned = plan(targetLocationId = LOCATION_A, wasExisting = false)
        val coordinator = coordinator(
            createPlan = { _, _, _, _ -> planned },
            drainPlan = { planId ->
                drains += 1
                CaptureRecoveryDrainResult(planId, CaptureRecoveryPlanState.Conflict)
            },
        )
        coordinator.loadAfterUnlockGranted(WORKSPACE_A)
        coordinator.selectCandidate(CAPTURE_ID)
        coordinator.selectTargetLocation(LOCATION_A)
        coordinator.createSelectedPlan()

        coordinator.drainPlanExplicitly(planned.id)
        coordinator.drainPlanExplicitly(planned.id)

        assertEquals(1, drains)
        assertEquals(CaptureRecoveryUiPhase.Error, coordinator.state.value.phase)
        assertEquals(CaptureRecoveryPlanState.Conflict, coordinator.state.value.plan?.state)
        assertEquals(CaptureRecoveryPlanState.Conflict, coordinator.state.value.lastDrainState)
    }

    @Test
    fun missingPlanOutcomeDropsStaleBindingAndCannotDispatchAgain() {
        var drains = 0
        val planned = plan(targetLocationId = LOCATION_A, wasExisting = false)
        val coordinator = coordinator(
            createPlan = { _, _, _, _ -> planned },
            drainPlan = { planId ->
                drains += 1
                CaptureRecoveryDrainResult(planId, state = null)
            },
        )
        coordinator.loadAfterUnlockGranted(WORKSPACE_A)
        coordinator.selectCandidate(CAPTURE_ID)
        coordinator.selectTargetLocation(LOCATION_A)
        coordinator.createSelectedPlan()

        coordinator.drainPlanExplicitly(planned.id)
        coordinator.drainPlanExplicitly(planned.id)

        assertEquals(1, drains)
        assertEquals(CaptureRecoveryUiPhase.Error, coordinator.state.value.phase)
        assertEquals(null, coordinator.state.value.plan)
        assertEquals(null, coordinator.state.value.lastDrainState)
    }

    @Test
    fun existingTerminalPlanIsNotPresentedAsResumable() {
        val terminal = plan(
            targetLocationId = LOCATION_A,
            wasExisting = true,
            state = CaptureRecoveryPlanState.Failed,
        )
        val coordinator = coordinator(createPlan = { _, _, _, _ -> terminal })
        coordinator.loadAfterUnlockGranted(WORKSPACE_A)
        coordinator.selectCandidate(CAPTURE_ID)
        coordinator.selectTargetLocation(LOCATION_B)
        coordinator.createSelectedPlan()

        assertEquals(CaptureRecoveryUiPhase.Error, coordinator.state.value.phase)
        assertEquals(CaptureRecoveryPlanState.Failed, coordinator.state.value.plan?.state)
    }

    private fun coordinator(
        activeWorkspace: () -> String? = { WORKSPACE_A },
        loadCandidates: suspend (
            String,
        ) -> List<CaptureRecoveryCandidate> = { listOf(candidate()) },
        createPlan: suspend (String, String, String, String) -> CaptureRecoveryPlan =
            { _, _, _, targetLocationId -> plan(targetLocationId, wasExisting = false) },
        drainPlan: suspend (String) -> CaptureRecoveryDrainResult =
            { id -> CaptureRecoveryDrainResult(id, CaptureRecoveryPlanState.Completed) },
    ): CaptureRecoveryCoordinator {
        val scope = CoroutineScope(SupervisorJob() + Dispatchers.Unconfined)
        return CaptureRecoveryCoordinator(
            scope = scope,
            loadCandidates = loadCandidates,
            createPlan = createPlan,
            drainPlan = drainPlan,
            activeWorkspaceId = activeWorkspace,
            activeTargetLocationIds = { setOf(LOCATION_A, LOCATION_B) },
        )
    }

    private fun candidate(sourceWorkspaceId: String = WORKSPACE_A) = CaptureRecoveryCandidate(
        sourceWorkspaceId = sourceWorkspaceId,
        sourceCaptureId = CAPTURE_ID,
        sourceLocationId = LOCATION_A,
        title = "Recovered item",
        mode = CaptureMode.Snap,
        createdAt = 1L,
        mediaCount = 1,
        eligibility = CaptureRecoveryEligibility.Candidate,
    )

    private fun plan(
        targetLocationId: String,
        wasExisting: Boolean,
        state: CaptureRecoveryPlanState = CaptureRecoveryPlanState.Planned,
    ) = CaptureRecoveryPlan(
        id = PLAN_ID,
        targetWorkspaceId = WORKSPACE_A,
        targetLocationId = targetLocationId,
        sourceWorkspaceId = WORKSPACE_B,
        sourceCaptureId = CAPTURE_ID,
        sourceLocationId = LOCATION_A,
        sourceMode = CaptureMode.Snap,
        sourceTitle = "Recovered item",
        sourceTextNote = null,
        sourceQuantity = null,
        sourceCreatedAt = 1L,
        sourceManifestSha256 = "a".repeat(64),
        targetBatchId = "batch",
        targetClientOperationId = "operation",
        targetEntryId = "entry",
        targetClientEntryId = "client-entry",
        targetNodeId = "node",
        targetObservationId = "observation",
        processingIntent = "none",
        state = state,
        media = emptyList(),
        createdAt = 1L,
        updatedAt = 1L,
        wasExisting = wasExisting,
    )

    private companion object {
        const val WORKSPACE_A = "11111111-1111-4111-8111-111111111111"
        const val WORKSPACE_B = "22222222-2222-4222-8222-222222222222"
        const val CAPTURE_ID = "33333333-3333-4333-8333-333333333333"
        const val LOCATION_A = "44444444-4444-4444-8444-444444444444"
        const val LOCATION_B = "55555555-5555-4555-8555-555555555555"
        const val PLAN_ID = "66666666-6666-4666-8666-666666666666"
    }
}
