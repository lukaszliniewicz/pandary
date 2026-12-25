package io.github.lukaszliniewicz.pandary.ui.screens

import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.material3.Button
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.RadioButton
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.role
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.dp
import io.github.lukaszliniewicz.pandary.domain.CaptureRecoveryCandidate
import io.github.lukaszliniewicz.pandary.domain.CaptureRecoveryEligibility
import io.github.lukaszliniewicz.pandary.domain.CaptureRecoveryPlanState
import io.github.lukaszliniewicz.pandary.domain.LocationNode
import io.github.lukaszliniewicz.pandary.text.kindName
import io.github.lukaszliniewicz.pandary.text.t
import io.github.lukaszliniewicz.pandary.ui.CaptureRecoveryUiPhase
import io.github.lukaszliniewicz.pandary.ui.CaptureRecoveryUiState
import io.github.lukaszliniewicz.pandary.ui.theme.PandaryDesign

/**
 * The recovery surface deliberately keeps all details in the state projection
 * supplied by the caller. It owns no saveable or process-persistent UI state.
 */
@Composable
fun RecoveryScreen(
    state: CaptureRecoveryUiState,
    locations: List<LocationNode>,
    onUnlock: () -> Unit,
    onSelectCandidate: (String) -> Unit,
    onSelectLocation: (String) -> Unit,
    onCreatePlan: () -> Unit,
    onResumePlan: () -> Unit,
    onContinuePlan: (String) -> Unit,
    modifier: Modifier = Modifier,
) {
    if (!state.unlocked) {
        LockedRecoveryScreen(onUnlock = onUnlock, modifier = modifier)
        return
    }

    LazyColumn(
        modifier = modifier
            .fillMaxSize()
            .testTag("recovery-unlocked"),
        contentPadding = PaddingValues(start = 20.dp, top = 18.dp, end = 20.dp, bottom = 30.dp),
        verticalArrangement = Arrangement.spacedBy(14.dp),
    ) {
        item {
            Column(verticalArrangement = Arrangement.spacedBy(5.dp)) {
                Text(t("Recover local copies"), style = MaterialTheme.typography.headlineSmall)
                Text(
                    t(
                        "Choose a finalized capture and an existing location in this workspace. Recovery is an explicit copy; it does not move or rewrite the source.",
                    ),
                    style = MaterialTheme.typography.bodyMedium,
                    color = PandaryDesign.colors.muted,
                )
            }
        }

        state.detail?.let { detail ->
            item {
                Surface(
                    modifier = Modifier
                        .fillMaxWidth()
                        .testTag("recovery-detail"),
                    shape = MaterialTheme.shapes.large,
                    color = if (state.phase == CaptureRecoveryUiPhase.Error) {
                        MaterialTheme.colorScheme.errorContainer
                    } else {
                        MaterialTheme.colorScheme.secondaryContainer
                    },
                ) {
                    Text(
                        detail,
                        modifier = Modifier.padding(15.dp),
                        style = MaterialTheme.typography.bodyMedium,
                    )
                }
            }
        }

        if (state.phase == CaptureRecoveryUiPhase.Loading) {
            item {
                RecoveryProgress(
                    t("Checking retained captures…"),
                    modifier = Modifier.testTag("recovery-loading"),
                )
            }
        }

        val plan = state.plan
        if (plan != null) {
            item {
                BoundPlanCard(
                    planState = plan.state,
                    location = locations.firstOrNull { it.id == plan.targetLocationId },
                    wasExisting = plan.wasExisting,
                    enabled = state.phase == CaptureRecoveryUiPhase.PlanReady ||
                        state.phase == CaptureRecoveryUiPhase.ExistingPlanBound,
                    blocked = state.phase == CaptureRecoveryUiPhase.Error,
                    copying = state.phase == CaptureRecoveryUiPhase.Draining,
                    onResume = onResumePlan,
                    onContinue = { onContinuePlan(plan.id) },
                    modifier = Modifier.testTag("recovery-bound-plan"),
                )
            }
        } else if (state.phase != CaptureRecoveryUiPhase.Loading) {
            item {
                Text(t("Retained captures"), style = MaterialTheme.typography.titleLarge)
            }
            if (state.candidates.isEmpty()) {
                item {
                    EmptyRecoveryCard()
                }
            } else {
                items(
                    state.candidates,
                    key = CaptureRecoveryCandidate::sourceCaptureId,
                ) { candidate ->
                    RecoveryCandidateCard(
                        candidate = candidate,
                        selected = candidate.sourceCaptureId == state.selectedSourceCaptureId,
                        onSelect = { onSelectCandidate(candidate.sourceCaptureId) },
                    )
                }
            }

            if (state.selectedSourceCaptureId != null) {
                item {
                    HorizontalDivider()
                }
                item {
                    Text(
                        t("Save into an existing location"),
                        style = MaterialTheme.typography.titleLarge,
                    )
                }
                item {
                    RecoveryLocationPicker(
                        locations = locations,
                        selectedLocationId = state.selectedTargetLocationId,
                        onSelect = onSelectLocation,
                    )
                }
                item {
                    if (state.phase == CaptureRecoveryUiPhase.Planning) {
                        RecoveryProgress(
                            t("Creating the recovery plan…"),
                            modifier = Modifier.testTag("recovery-planning"),
                        )
                    } else {
                        Button(
                            onClick = onCreatePlan,
                            enabled = state.selectedTargetLocationId != null &&
                                state.phase == CaptureRecoveryUiPhase.Ready,
                            modifier = Modifier
                                .fillMaxWidth()
                                .testTag("recovery-create-plan"),
                        ) {
                            Text(t("Create recovery plan"))
                        }
                    }
                }
            }
        }

        if (state.phase == CaptureRecoveryUiPhase.Completed) {
            item {
                Text(
                    t(
                        "{lastUploadedMediaCount, plural, one {# evidence file} other {# evidence files}} copied.",
                        "lastUploadedMediaCount" to state.lastUploadedMediaCount,
                    ),
                    style = MaterialTheme.typography.bodyMedium,
                )
            }
        }
    }
}

@Composable
private fun LockedRecoveryScreen(onUnlock: () -> Unit, modifier: Modifier) {
    Box(
        modifier = modifier
            .fillMaxSize()
            .padding(20.dp)
            .testTag("recovery-locked"),
        contentAlignment = Alignment.Center,
    ) {
        Card(
            modifier = Modifier.fillMaxWidth(),
            colors = CardDefaults.cardColors(
                containerColor = MaterialTheme.colorScheme.surfaceVariant,
            ),
        ) {
            Column(
                modifier = Modifier.padding(20.dp),
                verticalArrangement = Arrangement.spacedBy(12.dp),
            ) {
                Text(
                    t("Recovery details are locked"),
                    style = MaterialTheme.typography.headlineSmall,
                )
                Text(
                    t(
                        "Authenticate with this device before viewing retained captures or choosing where to copy them.",
                    ),
                    style = MaterialTheme.typography.bodyMedium,
                    color = PandaryDesign.colors.muted,
                )
                Button(
                    onClick = onUnlock,
                    modifier = Modifier
                        .fillMaxWidth()
                        .testTag("recovery-unlock"),
                ) {
                    Text(t("Unlock recovery details"))
                }
            }
        }
    }
}

@Composable
private fun RecoveryProgress(label: String, modifier: Modifier = Modifier) {
    Row(
        modifier = modifier
            .fillMaxWidth()
            .semantics { liveRegion = LiveRegionMode.Polite },
        horizontalArrangement = Arrangement.spacedBy(12.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        CircularProgressIndicator()
        Text(label, style = MaterialTheme.typography.bodyMedium)
    }
}

@Composable
private fun RecoveryCandidateCard(
    candidate: CaptureRecoveryCandidate,
    selected: Boolean,
    onSelect: () -> Unit,
) {
    val eligible = candidate.eligibility == CaptureRecoveryEligibility.Candidate
    Card(
        modifier = Modifier
            .fillMaxWidth()
            .clickable(enabled = eligible, onClick = onSelect)
            .testTag("recovery-candidate")
            .semantics { role = Role.RadioButton },
        colors = CardDefaults.cardColors(
            containerColor = if (selected) {
                MaterialTheme.colorScheme.primaryContainer
            } else {
                MaterialTheme.colorScheme.surface
            },
        ),
    ) {
        Row(
            modifier = Modifier.padding(14.dp),
            horizontalArrangement = Arrangement.spacedBy(12.dp),
            verticalAlignment = Alignment.Top,
        ) {
            RadioButton(selected = selected, onClick = if (eligible) onSelect else null)
            Column(
                modifier = Modifier.weight(1f),
                verticalArrangement = Arrangement.spacedBy(4.dp),
            ) {
                Text(captureTitle(candidate.title), style = MaterialTheme.typography.titleMedium)
                Text(
                    "${candidate.mode.label} · ${
                        t(
                            "{mediaCount, plural, one {# evidence file} other {# evidence files}}",
                            "mediaCount" to candidate.mediaCount,
                        )
                    }",
                    style = MaterialTheme.typography.bodyMedium,
                    color = PandaryDesign.colors.muted,
                )
                Text(
                    if (eligible) {
                        t(
                            "Available for recovery",
                        )
                    } else {
                        t("Not available for safe recovery")
                    },
                    style = MaterialTheme.typography.labelMedium,
                    color = if (eligible) {
                        MaterialTheme.colorScheme.primary
                    } else {
                        MaterialTheme.colorScheme.error
                    },
                )
            }
        }
    }
}

@Composable
private fun RecoveryLocationPicker(
    locations: List<LocationNode>,
    selectedLocationId: String?,
    onSelect: (String) -> Unit,
) {
    if (locations.isEmpty()) {
        Text(
            t("No existing locations are available in this workspace yet."),
            style = MaterialTheme.typography.bodyMedium,
            color = PandaryDesign.colors.muted,
        )
        return
    }
    Column(
        modifier = Modifier
            .fillMaxWidth()
            .testTag("recovery-location-picker"),
        verticalArrangement = Arrangement.spacedBy(8.dp),
    ) {
        locations.forEach { location ->
            val selected = location.id == selectedLocationId
            Row(
                modifier = Modifier
                    .fillMaxWidth()
                    .clickable { onSelect(location.id) }
                    .testTag("recovery-location")
                    .padding(vertical = 5.dp)
                    .semantics { role = Role.RadioButton },
                horizontalArrangement = Arrangement.spacedBy(10.dp),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                RadioButton(selected = selected, onClick = { onSelect(location.id) })
                Column(modifier = Modifier.weight(1f)) {
                    Text(location.name, style = MaterialTheme.typography.titleMedium)
                    Text(
                        location.breadcrumb.ifBlank { kindName(location.kindLabel) },
                        style = MaterialTheme.typography.bodySmall,
                        color = PandaryDesign.colors.muted,
                    )
                }
            }
        }
    }
}

@Composable
private fun BoundPlanCard(
    planState: CaptureRecoveryPlanState,
    location: LocationNode?,
    wasExisting: Boolean,
    enabled: Boolean,
    blocked: Boolean,
    copying: Boolean,
    onResume: () -> Unit,
    onContinue: () -> Unit,
    modifier: Modifier = Modifier,
) {
    Card(
        modifier = modifier.fillMaxWidth(),
        colors = CardDefaults.cardColors(
            containerColor = MaterialTheme.colorScheme.primaryContainer,
        ),
    ) {
        Column(
            modifier = Modifier.padding(16.dp),
            verticalArrangement = Arrangement.spacedBy(9.dp),
        ) {
            Text(
                if (wasExisting) t("Existing recovery is bound") else t("Recovery plan ready"),
                style = MaterialTheme.typography.titleLarge,
            )
            Text(
                if (location != null) {
                    t(
                        "This copy will be saved into the existing location: {location}.",
                        "location" to location.name,
                    )
                } else {
                    t("This copy will be saved into the selected workspace location.")
                },
                style = MaterialTheme.typography.bodyMedium,
            )
            Text(
                if (wasExisting) {
                    t(
                        "The location cannot be changed for this saved recovery. Resume it explicitly to continue.",
                    )
                } else {
                    t(
                        "The source remains unchanged. Continue explicitly when you want to send this copy.",
                    )
                },
                style = MaterialTheme.typography.bodySmall,
                color = PandaryDesign.colors.muted,
            )
            when {
                planState == CaptureRecoveryPlanState.Completed -> {
                    Text(t("Recovery completed."), style = MaterialTheme.typography.labelLarge)
                }

                copying -> {
                    RecoveryProgress(
                        t("Copying the photos and recordings…"),
                        modifier = Modifier.testTag("recovery-copying"),
                    )
                }

                blocked || planState == CaptureRecoveryPlanState.Failed ||
                    planState == CaptureRecoveryPlanState.Conflict -> {
                    Text(
                        t(
                            "This immutable recovery cannot continue. Review the retained capture again.",
                        ),
                        style = MaterialTheme.typography.labelLarge,
                        color = MaterialTheme.colorScheme.error,
                    )
                }

                wasExisting -> {
                    Button(
                        onClick = onResume,
                        enabled = enabled,
                        modifier = Modifier
                            .fillMaxWidth()
                            .testTag("recovery-resume-bound"),
                    ) {
                        Text(t("Resume bound recovery"))
                    }
                }

                else -> {
                    OutlinedButton(
                        onClick = onContinue,
                        enabled = enabled,
                        modifier = Modifier
                            .fillMaxWidth()
                            .testTag("recovery-continue"),
                    ) {
                        Text(t("Continue"))
                    }
                }
            }
        }
    }
}

@Composable
private fun EmptyRecoveryCard() {
    Card(modifier = Modifier.fillMaxWidth()) {
        Column(
            modifier = Modifier.padding(16.dp),
            verticalArrangement = Arrangement.spacedBy(5.dp),
        ) {
            Text(t("Nothing is ready to recover"), style = MaterialTheme.typography.titleMedium)
            Text(
                t("Only finalized captures with intact local evidence can be copied safely."),
                style = MaterialTheme.typography.bodyMedium,
                color = PandaryDesign.colors.muted,
            )
        }
    }
}
