package io.github.lukaszliniewicz.pandary.ui

import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.hasTestTag
import androidx.compose.ui.test.junit4.v2.createComposeRule
import androidx.compose.ui.test.onNodeWithTag
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import androidx.compose.ui.test.performScrollToNode
import io.github.lukaszliniewicz.pandary.domain.CaptureMode
import io.github.lukaszliniewicz.pandary.domain.CaptureRecoveryCandidate
import io.github.lukaszliniewicz.pandary.domain.CaptureRecoveryEligibility
import io.github.lukaszliniewicz.pandary.domain.CaptureRecoveryPlan
import io.github.lukaszliniewicz.pandary.domain.CaptureRecoveryPlanState
import io.github.lukaszliniewicz.pandary.domain.LocationKind
import io.github.lukaszliniewicz.pandary.domain.LocationNode
import io.github.lukaszliniewicz.pandary.domain.MarkerStrategy
import io.github.lukaszliniewicz.pandary.ui.screens.RecoveryScreen
import io.github.lukaszliniewicz.pandary.ui.theme.PandaryTheme
import org.junit.Assert.assertEquals
import org.junit.Rule
import org.junit.Test

class RecoveryScreenTest {
    @get:Rule
    val compose = createComposeRule()

    @Test
    fun lockedScreenDoesNotRevealCandidateDetails() {
        val candidate = candidate()
        compose.setContent {
            PandaryTheme {
                RecoveryScreen(
                    state = CaptureRecoveryUiState(
                        phase = CaptureRecoveryUiPhase.Ready,
                        candidates = listOf(candidate),
                        unlocked = false,
                    ),
                    locations = listOf(location()),
                    onUnlock = {},
                    onSelectCandidate = {},
                    onSelectLocation = {},
                    onCreatePlan = {},
                    onResumePlan = {},
                    onContinuePlan = {},
                )
            }
        }

        compose.onNodeWithTag("recovery-locked").assertIsDisplayed()
        compose.onNodeWithText("retained source title").assertDoesNotExist()
        compose.onNodeWithText("source-capture-secret").assertDoesNotExist()
        compose.onNodeWithText("/private/capture/photo.jpg").assertDoesNotExist()
    }

    @Test
    fun unlockedScreenSelectsCandidateAndExistingLocationWithoutGlobalCaptureCallback() {
        val candidate = candidate()
        val selected = mutableListOf<String>()
        val selectedLocation = mutableListOf<String>()
        compose.setContent {
            PandaryTheme {
                RecoveryScreen(
                    state = CaptureRecoveryUiState(
                        phase = CaptureRecoveryUiPhase.Ready,
                        unlocked = true,
                        activeWorkspaceId = "workspace-target",
                        candidates = listOf(candidate),
                        selectedSourceCaptureId = candidate.sourceCaptureId,
                    ),
                    locations = listOf(location()),
                    onUnlock = {},
                    onSelectCandidate = selected::add,
                    onSelectLocation = selectedLocation::add,
                    onCreatePlan = {},
                    onResumePlan = {},
                    onContinuePlan = {},
                )
            }
        }

        compose.onNodeWithText("retained source title").assertIsDisplayed()
        compose.onNodeWithTag("recovery-candidate").performClick()
        compose.onNodeWithText("Save into an existing location").assertIsDisplayed()
        compose.onNodeWithTag("recovery-location").performClick()
        compose.runOnIdle {
            assertEquals(listOf("source-capture-secret"), selected)
            assertEquals(listOf("location-target"), selectedLocation)
        }
        compose.onNodeWithText("New location").assertDoesNotExist()
    }

    @Test
    fun existingPlanMakesItsExistingLocationBindingUnmistakable() {
        val plan = plan(wasExisting = true)
        compose.setContent {
            PandaryTheme {
                RecoveryScreen(
                    state = CaptureRecoveryUiState(
                        phase = CaptureRecoveryUiPhase.ExistingPlanBound,
                        unlocked = true,
                        activeWorkspaceId = "workspace-target",
                        plan = plan,
                    ),
                    locations = listOf(location()),
                    onUnlock = {},
                    onSelectCandidate = {},
                    onSelectLocation = {},
                    onCreatePlan = {},
                    onResumePlan = {},
                    onContinuePlan = {},
                )
            }
        }

        compose.onNodeWithText("Existing recovery is bound").assertIsDisplayed()
        compose.onNodeWithText("This copy will be saved into the existing location: Living room.")
            .assertIsDisplayed()
        compose.onNodeWithText("Resume bound recovery").assertIsDisplayed()
        compose.onNodeWithTag("recovery-location-picker").assertDoesNotExist()
        compose.onNodeWithText("New location").assertDoesNotExist()
    }

    @Test
    fun terminalPlanOffersNoContinueOrResumeAction() {
        compose.setContent {
            PandaryTheme {
                RecoveryScreen(
                    state = CaptureRecoveryUiState(
                        phase = CaptureRecoveryUiPhase.Error,
                        unlocked = true,
                        activeWorkspaceId = "workspace-target",
                        plan = plan(
                            wasExisting = true,
                            state = CaptureRecoveryPlanState.Conflict,
                        ),
                    ),
                    locations = listOf(location()),
                    onUnlock = {},
                    onSelectCandidate = {},
                    onSelectLocation = {},
                    onCreatePlan = {},
                    onResumePlan = {},
                    onContinuePlan = {},
                )
            }
        }

        compose.onNodeWithText("This immutable recovery cannot continue", substring = true)
            .assertIsDisplayed()
        compose.onNodeWithText("Resume bound recovery").assertDoesNotExist()
        compose.onNodeWithText("Continue").assertDoesNotExist()
    }

    @Test
    fun planningAndCopyingShowThatWorkIsRunning() {
        val planning = CaptureRecoveryUiState(
            phase = CaptureRecoveryUiPhase.Planning,
            unlocked = true,
            activeWorkspaceId = "workspace-target",
            candidates = listOf(candidate()),
            selectedSourceCaptureId = "source-capture-secret",
            selectedTargetLocationId = "location-target",
        )
        var state by mutableStateOf(planning)
        compose.setContent {
            PandaryTheme {
                RecoveryScreen(
                    state = state,
                    locations = listOf(location()),
                    onUnlock = {},
                    onSelectCandidate = {},
                    onSelectLocation = {},
                    onCreatePlan = {},
                    onResumePlan = {},
                    onContinuePlan = {},
                )
            }
        }

        compose.onNodeWithTag(
            "recovery-unlocked",
        ).performScrollToNode(hasTestTag("recovery-planning"))
        compose.onNodeWithTag("recovery-planning").assertIsDisplayed()
        compose.onNodeWithTag("recovery-create-plan").assertDoesNotExist()

        compose.runOnIdle {
            state = planning.copy(
                phase = CaptureRecoveryUiPhase.Draining,
                plan = plan(wasExisting = false),
            )
        }
        compose.onNodeWithTag("recovery-copying").assertIsDisplayed()
        compose.onNodeWithTag("recovery-continue").assertDoesNotExist()
    }

    private fun candidate() = CaptureRecoveryCandidate(
        sourceWorkspaceId = "workspace-source-secret",
        sourceCaptureId = "source-capture-secret",
        sourceLocationId = "source-location-secret",
        title = "retained source title",
        mode = CaptureMode.Snap,
        createdAt = 1L,
        mediaCount = 1,
        eligibility = CaptureRecoveryEligibility.Candidate,
    )

    private fun location() = LocationNode(
        id = "location-target",
        parentId = null,
        name = "Living room",
        kind = LocationKind.Room,
        markerStrategy = MarkerStrategy.MarkLater,
        shortCode = "LR",
        createdAt = 1L,
        breadcrumb = "House / Living room",
        depth = 1,
        directCaptureCount = 0,
    )

    private fun plan(
        wasExisting: Boolean,
        state: CaptureRecoveryPlanState = CaptureRecoveryPlanState.Planned,
    ) = CaptureRecoveryPlan(
        id = "plan-1",
        targetWorkspaceId = "workspace-target",
        targetLocationId = "location-target",
        sourceWorkspaceId = "workspace-source-secret",
        sourceCaptureId = "source-capture-secret",
        sourceLocationId = "source-location-secret",
        sourceMode = CaptureMode.Snap,
        sourceTitle = "retained source title",
        sourceTextNote = null,
        sourceQuantity = null,
        sourceCreatedAt = 1L,
        sourceManifestSha256 = "a".repeat(64),
        targetBatchId = "batch-1",
        targetClientOperationId = "operation-1",
        targetEntryId = "entry-1",
        targetClientEntryId = "client-entry-1",
        targetNodeId = "node-1",
        targetObservationId = "observation-1",
        processingIntent = "none",
        state = state,
        media = emptyList(),
        createdAt = 1L,
        updatedAt = 1L,
        wasExisting = wasExisting,
    )
}
