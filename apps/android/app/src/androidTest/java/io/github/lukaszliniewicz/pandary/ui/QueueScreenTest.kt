package io.github.lukaszliniewicz.pandary.ui

import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.junit4.v2.createComposeRule
import androidx.compose.ui.test.onNodeWithTag
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import io.github.lukaszliniewicz.pandary.domain.OutboxOperation
import io.github.lukaszliniewicz.pandary.domain.OutboxRecord
import io.github.lukaszliniewicz.pandary.domain.SyncState
import io.github.lukaszliniewicz.pandary.ui.screens.QueueScreen
import io.github.lukaszliniewicz.pandary.ui.theme.PandaryTheme
import org.junit.Assert.assertEquals
import org.junit.Rule
import org.junit.Test

class QueueScreenTest {
    @get:Rule
    val compose = createComposeRule()

    @Test
    fun authenticatedQueueShowsOnlyTheOpaqueInactiveWorkspaceNotice() {
        var recoveryOpens = 0
        compose.setContent {
            PandaryTheme {
                QueueScreen(
                    entries = emptyList(),
                    recentActivity = emptyList(),
                    onRetry = {},
                    onResolveConflict = { _, _ -> },
                    onOpenRecovery = { recoveryOpens += 1 },
                    authenticated = true,
                    inactiveWorkspaceRetainedCount = 2,
                )
            }
        }

        compose.onNodeWithText(
            "2 items are safely kept from another workspace. They won’t sync to this " +
                "workspace. Switch back to the original workspace to continue.",
        ).assertIsDisplayed()
        compose.onNodeWithText("inactive secret title").assertDoesNotExist()
        compose.onNodeWithText("workspace-secret-id").assertDoesNotExist()
        compose.onNodeWithText("/private/capture/path.jpg").assertDoesNotExist()
        compose.onNodeWithText("private inactive error").assertDoesNotExist()
        compose.onNodeWithText("Recover local copies").performClick()
        compose.runOnIdle { assertEquals(1, recoveryOpens) }
    }

    @Test
    fun signedOutQueueSuppressesTheInactiveWorkspaceNotice() {
        compose.setContent {
            PandaryTheme {
                QueueScreen(
                    entries = emptyList(),
                    recentActivity = emptyList(),
                    onRetry = {},
                    onResolveConflict = { _, _ -> },
                    authenticated = false,
                    inactiveWorkspaceRetainedCount = 4,
                )
            }
        }

        compose.onNodeWithText("another workspace", substring = true).assertDoesNotExist()
        compose.onNodeWithText(
            "won’t sync to this workspace",
            substring = true,
        ).assertDoesNotExist()
        compose.onNodeWithText("Recover local copies").assertDoesNotExist()
    }

    @Test
    fun signedOutQueueRendersOnlyTheUnscopedRowsPassedToIt() {
        val unscopedEntry = entry(
            id = "offline-entry",
            title = "Unscoped offline capture",
            detail = "Waiting locally",
        )

        compose.setContent {
            PandaryTheme {
                QueueScreen(
                    // PandaryApp filters stale workspace rows before crossing this boundary.
                    entries = listOf(unscopedEntry),
                    recentActivity = emptyList(),
                    onRetry = {},
                    onResolveConflict = { _, _ -> },
                    authenticated = false,
                )
            }
        }

        compose.onNodeWithText("Unscoped offline capture").assertIsDisplayed()
        compose.onNodeWithText("Waiting locally").assertIsDisplayed()
        compose.onNodeWithText("Stale inactive workspace capture").assertDoesNotExist()
        compose.onNodeWithText("stale-workspace-id").assertDoesNotExist()
    }

    @Test
    fun collectionConflictCountsOnlyUnresolvedWorkAndExplainsTheDecision() {
        compose.setContent {
            PandaryTheme {
                QueueScreen(
                    entries = listOf(
                        entry(
                            id = "conflict",
                            title = "Catalogue record",
                            detail = "Collection choices saved on this phone",
                            operation = OutboxOperation.ReplaceNodeCollections,
                            state = SyncState.Conflict,
                            lastError = "version_conflict",
                        ),
                        entry(
                            id = "history",
                            title = "Previous collection edit",
                            detail = "Already accepted",
                            operation = OutboxOperation.ReplaceNodeCollections,
                            state = SyncState.Synced,
                        ),
                    ),
                    recentActivity = emptyList(),
                    onRetry = {},
                    onResolveConflict = { _, _ -> },
                )
            }
        }

        compose.onNodeWithText("1 action remaining").assertIsDisplayed()
        compose.onNodeWithText("version_conflict").assertDoesNotExist()
        compose.onNodeWithText(
            "Collection memberships changed",
            substring = true,
        ).assertIsDisplayed()
        compose.onNodeWithText("Use server").assertIsDisplayed()
        compose.onNodeWithText("Keep mine").assertIsDisplayed()
    }

    @Test
    fun historyRowsUsePlainWordsAndGroupByDay() {
        compose.setContent {
            PandaryTheme {
                QueueScreen(
                    entries = listOf(
                        entry(
                            id = "upload",
                            title = "Evidence",
                            detail = "Immutable media upload",
                            operation = OutboxOperation.UploadMedia,
                            state = SyncState.Synced,
                        ).copy(createdAt = System.currentTimeMillis()),
                    ),
                    recentActivity = emptyList(),
                    onRetry = {},
                    onResolveConflict = { _, _ -> },
                )
            }
        }

        compose.onNodeWithTag("queue-history-toggle").performClick()
        compose.onNodeWithText("Today").assertIsDisplayed()
        compose.onNodeWithText("Photos").assertIsDisplayed()
        compose.onNodeWithText("Photo uploaded", substring = true).assertIsDisplayed()
        compose.onNodeWithText("Upload evidence").assertDoesNotExist()
        compose.onNodeWithText("Immutable media upload").assertDoesNotExist()
    }

    private fun entry(
        id: String,
        title: String,
        detail: String,
        operation: OutboxOperation = OutboxOperation.CreateObservation,
        state: SyncState = SyncState.Pending,
        lastError: String? = null,
    ) = OutboxRecord(
        id = id,
        aggregateId = id,
        operation = operation,
        title = title,
        detail = detail,
        createdAt = 1L,
        state = state,
        attemptCount = 0,
        errorCode = lastError,
        lastError = lastError,
        availableAt = 1L,
    )
}
