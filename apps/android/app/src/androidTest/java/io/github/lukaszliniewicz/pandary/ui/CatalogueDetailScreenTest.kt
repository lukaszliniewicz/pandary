package io.github.lukaszliniewicz.pandary.ui

import android.graphics.Bitmap
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.test.assertCountEquals
import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.assertIsNotEnabled
import androidx.compose.ui.test.hasTestTag
import androidx.compose.ui.test.hasText
import androidx.compose.ui.test.junit4.v2.createComposeRule
import androidx.compose.ui.test.onAllNodesWithText
import androidx.compose.ui.test.onNodeWithTag
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.onRoot
import androidx.compose.ui.test.performClick
import androidx.compose.ui.test.performScrollTo
import androidx.compose.ui.test.performScrollToNode
import androidx.compose.ui.test.performTextInput
import androidx.compose.ui.test.performTextReplacement
import androidx.compose.ui.test.performTouchInput
import androidx.compose.ui.test.swipeLeft
import androidx.test.platform.app.InstrumentationRegistry
import io.github.lukaszliniewicz.pandary.domain.AttributeChange
import io.github.lukaszliniewicz.pandary.domain.AttributeDefinition
import io.github.lukaszliniewicz.pandary.domain.CaptureMode
import io.github.lukaszliniewicz.pandary.domain.CatalogueAttributeValue
import io.github.lukaszliniewicz.pandary.domain.CatalogueCropDerivativeState
import io.github.lukaszliniewicz.pandary.domain.CatalogueCropDerivativeStatus
import io.github.lukaszliniewicz.pandary.domain.CatalogueEntry
import io.github.lukaszliniewicz.pandary.domain.CatalogueEntrySource
import io.github.lukaszliniewicz.pandary.domain.CatalogueEvidenceAudio
import io.github.lukaszliniewicz.pandary.domain.CatalogueEvidenceImage
import io.github.lukaszliniewicz.pandary.domain.CatalogueFact
import io.github.lukaszliniewicz.pandary.domain.CatalogueLineageEvent
import io.github.lukaszliniewicz.pandary.domain.CatalogueLineageMember
import io.github.lukaszliniewicz.pandary.domain.CatalogueProcessingSummary
import io.github.lukaszliniewicz.pandary.domain.CatalogueProcessingSummaryRun
import io.github.lukaszliniewicz.pandary.domain.CatalogueTranscriptEvidence
import io.github.lukaszliniewicz.pandary.domain.CatalogueTranscriptKind
import io.github.lukaszliniewicz.pandary.domain.Loan
import io.github.lukaszliniewicz.pandary.domain.OutboxOperation
import io.github.lukaszliniewicz.pandary.domain.ProcessingRunRecord
import io.github.lukaszliniewicz.pandary.domain.RecordState
import io.github.lukaszliniewicz.pandary.domain.SyncState
import io.github.lukaszliniewicz.pandary.ui.screens.CatalogueDetailScreen
import io.github.lukaszliniewicz.pandary.ui.screens.DETAIL_MAX_CAPTURED_NOTES
import io.github.lukaszliniewicz.pandary.ui.theme.PandaryTheme
import java.io.File
import java.io.FileOutputStream
import java.security.MessageDigest
import java.time.LocalDate
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Rule
import org.junit.Test

class CatalogueDetailScreenTest {
    @Before
    fun keepDisposableWindowAwake() {
        keepAuditActivityAwake()
    }

    @get:Rule
    val compose = createComposeRule()
    private val detailContent = mutableStateOf<(@Composable () -> Unit)?>(null)
    private var detailContentInitialized = false

    @Test
    fun readyRecordCanProcessAddedEvidenceAfterItsOriginalRunCompleted() {
        val originalId = "0198ca25-1111-7000-8000-000000000005"
        val additionId = "0198ca25-1111-7000-8000-000000000006"
        val latest = CatalogueProcessingSummaryRun(
            id = "0198ca25-1111-7000-8000-000000000007",
            observationId = originalId,
            state = "succeeded",
            source = "ingestion",
            origin = "automatic",
            requestedAt = null,
            startedAt = null,
            completedAt = null,
            updatedAt = null,
            retryAllowed = false,
        )
        val record = mutableStateOf(
            entry(
                state = RecordState.Ready,
                processingObservationIds = listOf(additionId),
                processingSummary = CatalogueProcessingSummary(null, latest),
            ),
        )
        var selected: String? = null
        setDetailContent {
            PandaryTheme {
                CatalogueDetailScreen(
                    entry = record.value,
                    cachedOnDevice = true,
                    onProcessCanonical = { source, _ -> selected = source },
                )
            }
        }
        openStatus()
        compose.onNodeWithTag("catalogue-process-action").performClick()
        compose.onNodeWithText("Identify the new photos and notes").assertIsDisplayed()
        compose.onNodeWithTag("catalogue-process-source-$originalId").assertDoesNotExist()
        compose.onNodeWithTag("catalogue-process-source-$additionId").assertIsDisplayed()
        compose.onNodeWithTag("catalogue-process-confirm").performClick()
        assertEquals(additionId, selected)
        compose.runOnIdle { record.value = record.value.copy(state = RecordState.NeedsReview) }
        compose.onNodeWithText("Unconfirmed").assertIsDisplayed()
        openStatus()
        compose.onNodeWithTag("catalogue-process-action").assertIsDisplayed()
        closeStatus()
        // The completed source is not offered as fresh work, and active work stays guarded.
        compose.runOnIdle {
            record.value = record.value.copy(
                processingSummary = CatalogueProcessingSummary(
                    null,
                    latest.copy(observationId = additionId),
                ),
            )
        }
        openStatus()
        compose.onNodeWithTag("catalogue-process-action").assertDoesNotExist()
        closeStatus()
        compose.runOnIdle {
            record.value = record.value.copy(
                processingSummary = CatalogueProcessingSummary(
                    latest.copy(state = "running"),
                    latest,
                ),
            )
        }
        openStatus()
        compose.onNodeWithTag("catalogue-process-action").assertDoesNotExist()
        closeStatus()
    }

    @Test
    fun additionsHaveDirectActionsOnAnActiveCachedRecord() {
        val record =
            mutableStateOf(entry().copy(isCachedCanonical = true, hasValidCachedDetail = true))
        val modes = mutableListOf<CaptureMode>()
        setDetailContent {
            PandaryTheme {
                CatalogueDetailScreen(
                    entry = record.value,
                    cachedOnDevice = true,
                    onSupplement = { modes += it },
                )
            }
        }
        compose.onNodeWithTag("catalogue-detail-add-voice").performScrollTo().performClick()
        compose.onNodeWithTag("catalogue-detail-add-photo").performScrollTo().performClick()
        compose.onNodeWithTag("catalogue-detail-add-note").performScrollTo().performClick()
        assertEquals(listOf(CaptureMode.Speak, CaptureMode.Snap, CaptureMode.Write), modes)
        saveVisualEvidence("supplement-detail-actions", compose.onRoot())
        compose.runOnIdle { record.value = record.value.copy(isArchived = true) }
        compose.onNodeWithTag("catalogue-detail-add-voice").assertDoesNotExist()
        compose.onNodeWithTag("catalogue-detail-add-photo").assertDoesNotExist()
        compose.onNodeWithTag("catalogue-detail-add-note").assertDoesNotExist()
    }

    @Test
    fun localPreviewShowsCanonicalDetailsAndOfflineState() {
        setDetailContent {
            PandaryTheme {
                CatalogueDetailScreen(entry = entry(), cachedOnDevice = true)
            }
        }

        compose.onNodeWithTag("catalogue-detail-name").assertIsDisplayed()
        compose.onNodeWithText("Field lantern").assertIsDisplayed()
        compose.onNodeWithText("ITEM").assertDoesNotExist()
        compose.onNodeWithText("A compact lantern for outages.").assertIsDisplayed()
        compose.onNodeWithText("Stored on this phone. Core details stay available offline.")
            .assertDoesNotExist()
        compose.onNodeWithText("Home › Garage").assertIsDisplayed()
        compose.onNodeWithText("Count 3").assertIsDisplayed()
        saveVisualEvidence("detail-overview", compose.onRoot())
        compose.onNodeWithTag("catalogue-detail-list")
            .performScrollToNode(hasTestTag("catalogue-details-toggle"))
        compose.onNodeWithTag("catalogue-details-toggle").performClick()
        scrollToText("Material")
        compose.onNodeWithText("Material").assertIsDisplayed()
        scrollToText("Steel")
        compose.onNodeWithText("Steel").assertIsDisplayed()
        scrollToText("LB-42")
        compose.onNodeWithText("LB-42").assertIsDisplayed()
        scrollToText("camping")
        compose.onNodeWithText("camping").assertIsDisplayed()
        saveVisualEvidence("detail-properties", compose.onRoot())
    }

    @Test
    fun remoteOnlyPreviewDoesNotPretendItsPhotoIsCached() {
        setDetailContent {
            PandaryTheme {
                CatalogueDetailScreen(
                    entry = entry(
                        localPhotoPath = null,
                        representativeMediaId = "media-1",
                    ),
                    cachedOnDevice = false,
                )
            }
        }

        compose.onNodeWithText(
            "This result is from the server and isn't kept on this phone yet.",
        ).assertIsDisplayed()
        compose.onNodeWithText("This photo is on Pandary, not on this phone.")
            .assertIsDisplayed()
    }

    @Test
    fun cachedCropStatusIsAccessibleAndRefreshesOnlyWhenExplicitlyTapped() {
        var refreshCount = 0
        setDetailContent {
            PandaryTheme {
                CatalogueDetailScreen(
                    entry = entry().copy(
                        cropDerivativeStatus = CatalogueCropDerivativeStatus(
                            CatalogueCropDerivativeState.Pending,
                        ),
                    ),
                    cachedOnDevice = true,
                    onRefreshCropDerivative = { refreshCount += 1 },
                )
            }
        }

        openStatus()
        compose.onNodeWithText("Crop preparation pending").assertIsDisplayed()
        compose.onNodeWithText(
            "The original image remains available while the crop is prepared.",
        ).assertIsDisplayed()
        compose.onNodeWithTag("catalogue-refresh-crop-derivative-action").performClick()

        org.junit.Assert.assertEquals(1, refreshCount)
    }

    @Test
    fun pendingNodeMutationKeepsCropStatusVisibleWithoutARefreshAction() {
        setDetailContent {
            PandaryTheme {
                CatalogueDetailScreen(
                    entry = entry().copy(
                        cropDerivativeStatus = CatalogueCropDerivativeStatus(
                            CatalogueCropDerivativeState.Pending,
                        ),
                    ),
                    cachedOnDevice = true,
                    pendingNodeMutation = SyncState.Pending,
                )
            }
        }

        openStatus()
        compose.onNodeWithText("Crop preparation pending").assertIsDisplayed()
        compose.onNodeWithTag("catalogue-refresh-crop-derivative-action").assertDoesNotExist()
    }

    @Test
    fun missingAudioFileIsNotPresentedAsAvailableOriginalAudio() {
        setDetailContent {
            PandaryTheme {
                CatalogueDetailScreen(
                    entry = entry(audioPath = "/pandary-test/missing-voice-note.m4a"),
                    cachedOnDevice = true,
                )
            }
        }

        compose.onNodeWithText("The recording can't be played on this phone.")
            .assertIsDisplayed()
    }

    @Test
    fun canonicalRemoteAudioIsKnownButNeverPresentedAsDownloaded() {
        setDetailContent {
            PandaryTheme {
                CatalogueDetailScreen(
                    entry = entry(
                        evidenceAudio = listOf(
                            CatalogueEvidenceAudio(
                                mediaId = "00000000-0000-0000-0000-000000000201",
                                observationId = "00000000-0000-0000-0000-000000000101",
                                mimeType = "audio/mp4",
                                role = "original",
                                position = 0,
                                localPath = null,
                            ),
                        ),
                    ),
                    cachedOnDevice = true,
                )
            }
        }

        compose.onNodeWithText("This recording is on Pandary, not on this phone.")
            .assertIsDisplayed()
    }

    @Test
    fun readableAppPrivateAudioShowsAPlayControlWithoutCallingItATranscript() {
        val context = InstrumentationRegistry.getInstrumentation().targetContext
        val audioFile = File(context.filesDir, "captures/audio/detail-original-audio-test.m4a")
        audioFile.parentFile?.mkdirs()
        audioFile.writeBytes(byteArrayOf(1))
        try {
            setDetailContent {
                PandaryTheme {
                    CatalogueDetailScreen(
                        entry = entry(audioPath = audioFile.absolutePath),
                        cachedOnDevice = true,
                    )
                }
            }

            compose.onNodeWithText("Voice note").assertIsDisplayed()
            compose.onNodeWithText("Recorded on this phone.").assertIsDisplayed()
            compose.onNodeWithText("Play").assertIsDisplayed()
        } finally {
            audioFile.delete()
        }
    }

    @Test
    fun cachedCanonicalImagePickerReportsLocalAndServerOnlyEvidenceHonestly() {
        var selected: String? = "not-called"
        val first = "00000000-0000-0000-0000-000000000201"
        val second = "00000000-0000-0000-0000-000000000202"
        setDetailContent {
            PandaryTheme {
                CatalogueDetailScreen(
                    entry = entry(
                        representativeMediaId = first,
                        representativeMediaSource = "manual",
                        evidenceImages = listOf(
                            CatalogueEvidenceImage(
                                mediaId = first,
                                observationId = "00000000-0000-0000-0000-000000000101",
                                mimeType = "image/jpeg",
                                role = "original",
                                position = 0,
                                localPath = "/missing/local-original.jpg",
                            ),
                            CatalogueEvidenceImage(
                                mediaId = second,
                                observationId = "00000000-0000-0000-0000-000000000101",
                                mimeType = "image/png",
                                role = "original",
                                position = 1,
                                localPath = null,
                            ),
                        ),
                        evidenceImageCount = 2,
                    ),
                    cachedOnDevice = true,
                    onSetRepresentativeMedia = { selected = it },
                )
            }
        }

        openRecordActions()
        compose.onNodeWithTag("catalogue-cover-action").performClick()
        compose.onNodeWithText("Choose the cover photo").assertIsDisplayed()
        compose.onNodeWithText("Photo 2").assertIsDisplayed()
        compose.onNodeWithText("On Pandary, not on this phone").assertIsDisplayed()
        compose.onNodeWithTag("catalogue-cover-option-1").performClick()

        org.junit.Assert.assertEquals(second, selected)
    }

    @Test
    fun capturedNotesSeparateCanonicalObservationEvidenceFromGeneratedDescription() {
        setDetailContent {
            PandaryTheme {
                CatalogueDetailScreen(
                    entry = entry(
                        localNote = "Exact local note",
                        canonicalObservationNotes = listOf(
                            "Exact local note",
                            "Canonical observation note",
                            "Canonical observation note",
                        ),
                    ),
                    cachedOnDevice = true,
                )
            }
        }

        scrollToText("Notes and transcripts")
        compose.onNodeWithText("Notes and transcripts").assertIsDisplayed()
        compose.onNodeWithText("Note · On this phone")
            .assertIsDisplayed()
        compose.onAllNodesWithText(
            "Note · Cached canonical observation",
        ).assertCountEquals(3)
        compose.onAllNodesWithText("Exact local note").assertCountEquals(2)
        compose.onAllNodesWithText("Canonical observation note").assertCountEquals(2)
        compose.onAllNodesWithText("Canonical observation note")[0]
            .performScrollTo().assertIsDisplayed()
    }

    @Test
    fun capturedNotesShowABoundedPreviewAndKeepTheRemainingCountHonest() {
        val notes = (1..DETAIL_MAX_CAPTURED_NOTES)
            .map { index -> "Canonical note $index" }
        setDetailContent {
            PandaryTheme {
                CatalogueDetailScreen(
                    entry = entry(
                        canonicalObservationNotes = notes,
                        canonicalObservationNoteCount = DETAIL_MAX_CAPTURED_NOTES + 1,
                        canonicalObservationNotesArePartial = true,
                    ),
                    cachedOnDevice = true,
                )
            }
        }

        // The local note uses one of the eight visible slots in this unlinked group.
        scrollToText("2 more notes not shown here.", substring = true)
        compose.onNodeWithText("2 more notes not shown here.", substring = true)
            .assertIsDisplayed()
        scrollToText("Canonical note ${DETAIL_MAX_CAPTURED_NOTES - 1}")
        compose.onNodeWithText("Canonical note ${DETAIL_MAX_CAPTURED_NOTES - 1}")
            .assertIsDisplayed()
        compose.onNodeWithText("Canonical note $DETAIL_MAX_CAPTURED_NOTES").assertDoesNotExist()
    }

    @Test
    fun cachedLineageShowsSplitProvenanceAndHonestBoundedCounts() {
        val event = CatalogueLineageEvent(
            id = "event-1",
            eventType = "split",
            occurredAt = "2026-08-12T10:01:00Z",
            note = "Quantity split from Android",
            members = listOf(
                CatalogueLineageMember(
                    nodeId = "result-node-1",
                    role = "result",
                    title = "Cable ties · drawer",
                    quantity = 2,
                ),
            ),
            memberCount = 3,
        )
        setDetailContent {
            PandaryTheme {
                CatalogueDetailScreen(
                    entry = entry().copy(
                        lineageEvents = listOf(event),
                        lineageEventCount = 2,
                    ),
                    cachedOnDevice = true,
                )
            }
        }

        compose.onNodeWithTag("catalogue-detail-list")
            .performScrollToNode(hasTestTag("catalogue-history-toggle"))
        compose.onNodeWithTag("catalogue-history-toggle").performClick()
        compose.onNodeWithTag("catalogue-detail-list")
            .performScrollToNode(hasTestTag("catalogue-lineage-history"))
        compose.onNodeWithTag("catalogue-lineage-history").assertIsDisplayed()
        compose.onNodeWithText("Quantity split from Android").assertIsDisplayed()
        compose.onNodeWithText("Result · Cable ties · drawer · ×2").assertIsDisplayed()
        compose.onNodeWithText("+2 more lineage members in the cached record").assertIsDisplayed()
        compose.onNodeWithText("1 older lineage event remains in the complete cached record.")
            .assertIsDisplayed()
    }

    @Test
    fun transcriptEvidenceKeepsGeneratedAndUserCorrectionProvenanceDistinct() {
        val observationId = "00000000-0000-0000-0000-000000000101"
        setDetailContent {
            PandaryTheme {
                CatalogueDetailScreen(
                    entry = entry(
                        transcriptHistory = listOf(
                            CatalogueTranscriptEvidence(
                                id = "00000000-0000-0000-0000-000000000201",
                                observationId = observationId,
                                value = "Generated transcript text",
                                sourceKind = "model",
                                confidence = 0.9,
                                reviewState = "accepted",
                                stageRunId = null,
                                supersedesId = null,
                                isCurrent = true,
                                createdAt = "2026-08-13T10:00:00Z",
                                transcriptKind = CatalogueTranscriptKind.Generated,
                            ),
                            CatalogueTranscriptEvidence(
                                id = "00000000-0000-0000-0000-000000000202",
                                observationId = observationId,
                                value = "User-corrected transcript text",
                                sourceKind = "user",
                                confidence = null,
                                reviewState = "rejected",
                                stageRunId = null,
                                supersedesId = "00000000-0000-0000-0000-000000000201",
                                isCurrent = false,
                                createdAt = "2026-08-13T10:01:00Z",
                                transcriptKind = CatalogueTranscriptKind.UserCorrection,
                            ),
                        ),
                        transcriptHistoryCount = 3,
                        transcriptHistoryTruncated = true,
                        transcriptHistoryIsPartial = true,
                    ),
                    cachedOnDevice = true,
                )
            }
        }

        scrollToText("Generated transcript · Current")
        compose.onNodeWithText("Generated transcript · Current").assertIsDisplayed()
        scrollToText("User correction · Rejected")
        compose.onNodeWithText("User correction · Rejected").assertIsDisplayed()
        scrollToText("1 more transcript not shown here.", substring = true)
        compose.onNodeWithText("1 more transcript not shown here.", substring = true)
            .assertIsDisplayed()
    }

    @Test
    fun cachedCanonicalRecordHasImeSafeEditDialogAndSavesAnExplicitDescriptionChange() {
        var saved: Triple<String, String?, Boolean>? = null
        setDetailContent {
            PandaryTheme {
                CatalogueDetailScreen(
                    entry = entry(),
                    cachedOnDevice = true,
                    onEditCanonical = { name, description, descriptionEdited ->
                        saved = Triple(name, description, descriptionEdited)
                    },
                )
            }
        }

        compose.onNodeWithTag("catalogue-detail-list")
            .performScrollToNode(hasTestTag("catalogue-edit-action"))
        compose.onNodeWithTag("catalogue-edit-action").performClick()
        compose.onNodeWithText("Edit details").assertIsDisplayed()
        compose.onNodeWithText(
            "Saved on this phone first, then sent to Pandary. " +
                "If another edit wins first, Queue will ask what to keep.",
        )
            .assertIsDisplayed()
        compose.onNodeWithText("Description (optional)").assertIsDisplayed()
        compose.onNodeWithText("Save").assertIsNotEnabled()
        compose.onNodeWithTag("catalogue-edit-description")
            .performTextReplacement("A corrected field note.")
        compose.onNodeWithText("Save").performClick()

        org.junit.Assert.assertEquals(
            Triple("Field lantern", "A corrected field note.", true),
            saved,
        )
    }

    @Test
    fun cachedCanonicalItemMovesOnlyAfterChoosingAnotherCachedStructuralDestination() {
        val shelf = entry()
            .copy(
                id = "shelf-1",
                title = "Workshop shelf",
                kindKey = "shelf",
                kindLabel = "Shelf",
                isStructural = true,
                isContainer = true,
                parentId = "workshop",
            )
        var movedTo: String? = "not-called"
        setDetailContent {
            PandaryTheme {
                CatalogueDetailScreen(
                    entry = entry(parentId = "garage"),
                    cachedOnDevice = true,
                    moveDestinationEntries = listOf(shelf),
                    onMoveCanonical = { destination -> movedTo = destination },
                )
            }
        }

        compose.onNodeWithTag("catalogue-detail-list")
            .performScrollToNode(hasTestTag("catalogue-move-action"))
        compose.onNodeWithTag("catalogue-move-action").performClick()
        compose.onNodeWithTag("catalogue-move-dialog").assertIsDisplayed()
        compose.onNodeWithText("Save move").assertIsNotEnabled()
        compose.onNodeWithTag("catalogue-move-destination-shelf-1").performClick()
        compose.onNodeWithTag("catalogue-move-confirm").performClick()

        org.junit.Assert.assertEquals("shelf-1", movedTo)
    }

    @Test
    fun cachedCanonicalRecordOpensTheManualSplitEditor() {
        var opened = 0
        setDetailContent {
            PandaryTheme {
                CatalogueDetailScreen(
                    entry = entry(),
                    cachedOnDevice = true,
                    onOpenSplitEditor = { opened += 1 },
                )
            }
        }

        openRecordActions()
        compose.onNodeWithTag("catalogue-split-action").performClick()
        org.junit.Assert.assertEquals(1, opened)
    }

    @Test
    fun recordWithoutAcceptedQuantityStillOffersDistinctManualSplit() {
        var opened = 0
        setDetailContent {
            PandaryTheme {
                CatalogueDetailScreen(
                    entry = entry().copy(quantityIsCanonical = false),
                    cachedOnDevice = true,
                    onOpenSplitEditor = { opened += 1 },
                )
            }
        }

        openRecordActions()
        compose.onNodeWithTag("catalogue-split-action").performClick()
        org.junit.Assert.assertEquals(1, opened)
    }

    @Test
    fun remoteLocalAndPendingRecordsDoNotOfferUnsafeEditAction() {
        setDetailContent {
            PandaryTheme {
                CatalogueDetailScreen(
                    entry = entry(),
                    cachedOnDevice = false,
                    onEditCanonical = { _, _, _ -> error("must not edit") },
                )
            }
        }
        compose.onNodeWithTag("catalogue-edit-action").assertDoesNotExist()

        setDetailContent {
            PandaryTheme {
                CatalogueDetailScreen(
                    entry = entry(),
                    cachedOnDevice = true,
                    pendingNodeMutation = SyncState.Conflict,
                    onEditCanonical = { _, _, _ -> error("must not edit") },
                )
            }
        }
        compose.onNodeWithTag("catalogue-edit-action").assertDoesNotExist()
        compose.onNodeWithText(
            "Your change clashes with one on the server. Open Queue to choose what to keep.",
        )
            .assertIsDisplayed()

        setDetailContent {
            PandaryTheme {
                CatalogueDetailScreen(
                    entry = entry(source = CatalogueEntrySource.Local),
                    cachedOnDevice = true,
                    onEditCanonical = { _, _, _ -> error("must not edit") },
                )
            }
        }
        compose.onNodeWithTag("catalogue-edit-action").assertDoesNotExist()
        compose.onNodeWithText("Not sent to Pandary yet, so it can't be edited here.")
            .assertIsDisplayed()
    }

    @Test
    fun longDescriptionKeepsItsEditorDisabledSoTitleOnlyEditCannotTruncateIt() {
        setDetailContent {
            PandaryTheme {
                CatalogueDetailScreen(
                    entry = entry(description = "d".repeat(10_001)),
                    cachedOnDevice = true,
                    onEditCanonical = { _, _, _ -> error("no save in this test") },
                )
            }
        }

        compose.onNodeWithTag("catalogue-detail-list")
            .performScrollToNode(hasTestTag("catalogue-edit-action"))
        compose.onNodeWithTag("catalogue-edit-action").performClick()
        compose.onNodeWithText(
            "This record has a long description. Editing its description on a phone would " +
                "risk truncation, so title edits preserve it exactly. Use the web app to " +
                "revise the full description.",
        )
            .assertIsDisplayed()
        compose.onNodeWithText("Description (optional)").assertDoesNotExist()
    }

    @Test
    fun cachedCanonicalRecordConfirmsArchiveAndOffersRestoreAfterAcknowledgement() {
        var requestedArchived: Boolean? = null
        setDetailContent {
            PandaryTheme {
                CatalogueDetailScreen(
                    entry = entry(),
                    cachedOnDevice = true,
                    onSetCanonicalArchived = { archived, _ -> requestedArchived = archived },
                )
            }
        }

        openRecordActions()
        compose.onNodeWithText("Archive item").performClick()
        compose.onNodeWithTag("catalogue-archive-confirmation").assertIsDisplayed()
        compose.onNodeWithTag("catalogue-archive-confirm").performClick()
        org.junit.Assert.assertEquals(true, requestedArchived)

        setDetailContent {
            PandaryTheme {
                CatalogueDetailScreen(
                    entry = entry().copy(state = RecordState.Archived, isArchived = true),
                    cachedOnDevice = true,
                    onSetCanonicalArchived = { archived, _ -> requestedArchived = archived },
                )
            }
        }
        openRecordActions()
        compose.onNodeWithText("Restore item").performClick()
        org.junit.Assert.assertEquals(false, requestedArchived)
    }

    @Test
    fun cachedCapturedRecordChoosesAnExactSourceAndKeepsContextRunScoped() {
        val firstSource = "0198ca25-1111-7000-8000-000000000005"
        val secondSource = "0198ca25-1111-7000-8000-000000000006"
        var requested: Pair<String, String?>? = null
        setDetailContent {
            PandaryTheme {
                CatalogueDetailScreen(
                    entry = entry(
                        state = RecordState.Captured,
                        processingObservationIds = listOf(firstSource, secondSource),
                    ),
                    cachedOnDevice = true,
                    onProcessCanonical = { source, context -> requested = source to context },
                )
            }
        }

        openStatus()
        compose.onNodeWithTag("catalogue-process-action").performClick()
        compose.onNodeWithText("Identify this item").assertIsDisplayed()
        compose.onNodeWithTag("catalogue-process-source-$secondSource").performClick()
        compose.onNodeWithTag("catalogue-process-context")
            .performTextReplacement("Run-specific hint")
        compose.onNodeWithTag("catalogue-process-confirm").performClick()

        org.junit.Assert.assertEquals(secondSource to "Run-specific hint", requested)
    }

    @Test
    fun legacyCachedDetailMustRefreshBeforeOfferingProcess() {
        var refreshed = false
        setDetailContent {
            PandaryTheme {
                CatalogueDetailScreen(
                    entry = entry(
                        state = RecordState.Captured,
                        processingObservationIds = listOf("0198ca25-1111-7000-8000-000000000005"),
                        processingSummary = null,
                    ),
                    cachedOnDevice = true,
                    onProcessCanonical = { _, _ ->
                        error("unknown server readiness must fail closed")
                    },
                    onRefreshCanonicalDetail = { refreshed = true },
                )
            }
        }
        openStatus()
        compose.onNodeWithTag("catalogue-process-action").assertDoesNotExist()
        compose.onNodeWithTag("catalogue-refresh-processing-detail-action").performClick()
        org.junit.Assert.assertTrue(refreshed)
    }

    @Test
    fun authoritativeActiveRunSuppressesProcess() {
        setDetailContent {
            PandaryTheme {
                CatalogueDetailScreen(
                    entry = entry(
                        state = RecordState.Captured,
                        processingSummary = CatalogueProcessingSummary(
                            activeRun = CatalogueProcessingSummaryRun(
                                id = "0198ca25-1111-7000-8000-000000000099",
                                observationId = null,
                                state = "running",
                                source = "ingestion",
                                origin = "automatic",
                                requestedAt = null,
                                startedAt = null,
                                completedAt = null,
                                updatedAt = null,
                                retryAllowed = false,
                            ),
                            latestRun = null,
                        ),
                    ),
                    cachedOnDevice = true,
                    onProcessCanonical = { _, _ ->
                        error("active server run must suppress Process")
                    },
                )
            }
        }
        openStatus()
        compose.onNodeWithTag("catalogue-process-action").assertDoesNotExist()
        compose.onNodeWithText("Running").assertIsDisplayed()
    }

    @Test
    fun onlyExplicitNoOpTerminalStateCanOfferFreshProcess() {
        val source = "0198ca25-1111-7000-8000-000000000005"
        fun summary(state: String) = CatalogueProcessingSummary(
            activeRun = null,
            latestRun = CatalogueProcessingSummaryRun(
                id = "0198ca25-1111-7000-8000-000000000099",
                observationId = source,
                state = state,
                source = "node_process",
                origin = "manual",
                requestedAt = null,
                startedAt = null,
                completedAt = null,
                updatedAt = null,
                retryAllowed = false,
            ),
        )
        setDetailContent {
            PandaryTheme {
                CatalogueDetailScreen(
                    entry = entry(
                        state = RecordState.Captured,
                        processingObservationIds = listOf(source),
                        processingSummary = summary("cancelled"),
                    ),
                    cachedOnDevice = true,
                    onProcessCanonical = { _, _ -> },
                )
            }
        }
        openStatus()
        compose.onNodeWithTag("catalogue-process-action").assertIsDisplayed()

        setDetailContent {
            PandaryTheme {
                CatalogueDetailScreen(
                    entry = entry(
                        state = RecordState.Captured,
                        processingObservationIds = listOf(source),
                        processingSummary = summary("succeeded"),
                    ),
                    cachedOnDevice = true,
                    onProcessCanonical = { _, _ ->
                        error("completed run must not offer another process")
                    },
                )
            }
        }
        openStatus()
        compose.onNodeWithTag("catalogue-process-action").assertDoesNotExist()
    }

    @Test
    fun unrepresentedServerProcessingBlocksAnotherPhoneProcessRequest() {
        val source = "0198ca25-1111-7000-8000-000000000005"
        val retryRunId = "0198ca25-1111-7000-8000-000000000099"
        setDetailContent {
            PandaryTheme {
                CatalogueDetailScreen(
                    entry = entry(
                        state = RecordState.Captured,
                        processingObservationIds = listOf(source),
                        processingSummary = CatalogueProcessingSummary(
                            activeRun = null,
                            latestRun = CatalogueProcessingSummaryRun(
                                id = retryRunId,
                                observationId = source,
                                state = "failed_permanent",
                                source = "node_process",
                                origin = "manual",
                                requestedAt = null,
                                startedAt = null,
                                completedAt = null,
                                updatedAt = null,
                                retryAllowed = true,
                            ),
                            hasUnrepresentedActiveRun = true,
                        ),
                    ),
                    cachedOnDevice = true,
                    processingRun = ProcessingRunRecord(
                        id = retryRunId,
                        nodeId = "entry-1",
                        observationId = source,
                        profileRevisionId = "0198ca25-1111-7000-8000-000000000090",
                        state = "failed_permanent",
                        failureCode = "provider_failure",
                        failureDetail = null,
                        retryIdempotencySupported = true,
                        sourceOperationId = null,
                        requestedAt = 0L,
                        startedAt = null,
                        completedAt = 1L,
                        updatedAt = 1L,
                    ),
                    onProcessCanonical = { _, _ -> error("server blocker must suppress Process") },
                    onRetryProcessing = { error("server blocker must suppress Retry") },
                )
            }
        }

        openStatus()
        compose.onNodeWithTag("catalogue-process-action").assertDoesNotExist()
        compose.onNodeWithTag("catalogue-retry-processing-action").assertDoesNotExist()
        compose.onNodeWithText("Pandary is identifying this item").assertIsDisplayed()
    }

    @Test
    fun nonPrimaryLocalOriginalHasItsOwnLightboxOpener() {
        val appFiles = InstrumentationRegistry.getInstrumentation().targetContext.filesDir
        val photoDir = File(appFiles, "captures/photos").apply { mkdirs() }
        val first = File(photoDir, "detail-lightbox-first.jpg")
        val second = File(photoDir, "detail-lightbox-second.jpg")
        fun writePhoto(file: File, color: Int) {
            Bitmap.createBitmap(8, 8, Bitmap.Config.ARGB_8888).also { bitmap ->
                bitmap.eraseColor(color)
                FileOutputStream(file).use { output ->
                    check(bitmap.compress(Bitmap.CompressFormat.JPEG, 90, output))
                }
                bitmap.recycle()
            }
        }
        writePhoto(first, 0xffff0000.toInt())
        writePhoto(second, 0xff00ff00.toInt())
        fun evidence(
            mediaId: String,
            observationId: String,
            uploadId: String,
            file: File,
            position: Int,
        ) = CatalogueEvidenceImage(
            mediaId = mediaId,
            observationId = observationId,
            mimeType = "image/jpeg",
            role = "original",
            position = position,
            localPath = file.path,
            localUploadId = uploadId,
            localSha256 = sha256(file),
            localByteSize = file.length(),
        )
        try {
            setDetailContent {
                PandaryTheme {
                    CatalogueDetailScreen(
                        entry = entry(
                            localPhotoPath = null,
                            evidenceImages = listOf(
                                evidence(
                                    "0198ca25-1111-7000-8000-000000000101",
                                    "0198ca25-1111-7000-8000-000000000201",
                                    "0198ca25-1111-7000-8000-000000000301",
                                    first,
                                    0,
                                ),
                                evidence(
                                    "0198ca25-1111-7000-8000-000000000102",
                                    "0198ca25-1111-7000-8000-000000000202",
                                    "0198ca25-1111-7000-8000-000000000302",
                                    second,
                                    1,
                                ),
                            ),
                        ),
                        cachedOnDevice = true,
                    )
                }
            }
            compose.onNodeWithTag("catalogue-gallery").performTouchInput { swipeLeft() }
            compose.onNodeWithTag("catalogue-gallery-counter").assertIsDisplayed()
            compose.onNodeWithText("2/2").assertIsDisplayed()
            compose.onNodeWithTag("catalogue-local-evidence-open-1").performClick()
            compose.onNodeWithTag("catalogue-evidence-lightbox").assertIsDisplayed()
            compose.onNodeWithText("2 / 2").assertIsDisplayed()
            compose.onNodeWithTag("catalogue-evidence-lightbox-close").performClick()
        } finally {
            first.delete()
            second.delete()
        }
    }

    private fun sha256(file: File): String = MessageDigest.getInstance("SHA-256")
        .digest(file.readBytes())
        .joinToString("") { byte -> "%02x".format(byte) }

    @Test
    fun processIsHiddenForUnsentOrRecordsWithoutEligibleSources() {
        setDetailContent {
            PandaryTheme {
                CatalogueDetailScreen(
                    entry = entry(state = RecordState.Ready),
                    cachedOnDevice = true,
                    onProcessCanonical = { _, _ -> error("must not process") },
                )
            }
        }
        openStatus()
        compose.onNodeWithTag("catalogue-process-action").assertDoesNotExist()

        setDetailContent {
            PandaryTheme {
                CatalogueDetailScreen(
                    entry = entry(
                        state = RecordState.Captured,
                        source = CatalogueEntrySource.Local,
                        processingObservationIds = listOf("id"),
                    ),
                    cachedOnDevice = true,
                    onProcessCanonical = { _, _ -> error("must not process") },
                )
            }
        }
        compose.onNodeWithTag("catalogue-status-badge").assertDoesNotExist()
        compose.onNodeWithTag("catalogue-process-action").assertDoesNotExist()
    }

    @Test
    fun readyRecordQueuesAReviewGatedCorrectionFromAnExactPhoto() {
        val observationId = "0198ca25-1111-7000-8000-000000000007"
        var requested: Pair<String, String?>? = null
        setDetailContent {
            PandaryTheme {
                CatalogueDetailScreen(
                    entry = entry(
                        evidenceImages = listOf(
                            CatalogueEvidenceImage(
                                mediaId = "0198ca25-1111-7000-8000-000000000008",
                                observationId = observationId,
                                mimeType = "image/jpeg",
                                role = "original",
                                position = 0,
                                localPath = null,
                            ),
                        ),
                    ),
                    cachedOnDevice = true,
                    onRequestReclassification = { source, note -> requested = source to note },
                )
            }
        }

        openRecordActions()
        compose.onNodeWithTag("catalogue-reclassify-action").performClick()
        compose.onNodeWithTag("catalogue-reclassify-dialog").assertIsDisplayed()
        compose.onNodeWithTag("catalogue-reclassify-note")
            .performTextReplacement("This is a Bluetooth printer")
        compose.onNodeWithTag("catalogue-reclassify-confirm").performClick()

        org.junit.Assert.assertEquals(observationId to "This is a Bluetooth printer", requested)
    }

    @Test
    fun onlyThoseWhoMayShareAreOfferedALink() {
        var opened = 0
        var allowed by mutableStateOf(false)
        setDetailContent {
            PandaryTheme {
                CatalogueDetailScreen(
                    entry = entry(),
                    cachedOnDevice = true,
                    onShare = { opened += 1 }.takeIf { allowed },
                    onQueueLabel = {},
                )
            }
        }
        openRecordActions()
        compose.onNodeWithTag("catalogue-share-action").assertDoesNotExist()
        compose.runOnIdle { allowed = true }
        compose.onNodeWithTag("catalogue-share-action").performClick()
        compose.runOnIdle { org.junit.Assert.assertEquals(1, opened) }
    }

    @Test
    fun cachedCanonicalRecordCanQueueItsLogicalLabel() {
        var queued = false
        setDetailContent {
            PandaryTheme {
                CatalogueDetailScreen(
                    entry = entry(),
                    cachedOnDevice = true,
                    onQueueLabel = { queued = true },
                )
            }
        }

        openRecordActions()
        compose.onNodeWithTag("catalogue-label-action").performClick()

        org.junit.Assert.assertTrue(queued)
    }

    @Test
    fun cachedCanonicalPropertiesUseTypedControlsAndKeepUnsupportedValuesReadOnly() {
        var saved: Pair<String, JsonElement>? = null
        val definitions = listOf(
            attributeDefinition(key = "colour", name = "Colour", type = "text"),
            attributeDefinition(key = "rechargeable", name = "Rechargeable", type = "boolean"),
            attributeDefinition(key = "dimensions", name = "Dimensions", type = "measurement"),
        )
        val cachedEntry = entry().copy(
            hasValidCachedDetail = true,
            attributeValues = listOf(
                CatalogueAttributeValue("colour", "Colour", JsonPrimitive("blue")),
                CatalogueAttributeValue("dimensions", "Dimensions", JsonPrimitive("12 cm")),
            ),
        )
        setDetailContent {
            PandaryTheme {
                CatalogueDetailScreen(
                    entry = cachedEntry,
                    cachedOnDevice = true,
                    attributeDefinitions = definitions,
                    onSetCanonicalAttribute = { key, value, _ -> saved = key to value },
                    onClearCanonicalAttribute = { error("must not clear in this test") },
                )
            }
        }

        compose.onNodeWithTag("catalogue-detail-list")
            .performScrollToNode(hasTestTag("catalogue-properties-card"))
        compose.onNodeWithTag("catalogue-properties-card").assertIsDisplayed()
        compose.onNodeWithTag("catalogue-property-read-only-dimensions").assertIsDisplayed()
        compose.onNodeWithTag("catalogue-property-edit-colour").performClick()
        compose.onNodeWithTag("catalogue-property-dialog").assertIsDisplayed()
        compose.onNodeWithTag("catalogue-property-value").performTextReplacement("red")
        compose.onNodeWithTag("catalogue-property-save").performClick()
        org.junit.Assert.assertEquals("colour" to JsonPrimitive("red"), saved)

        setDetailContent {
            PandaryTheme {
                CatalogueDetailScreen(
                    entry = cachedEntry,
                    cachedOnDevice = true,
                    pendingNodeMutation = SyncState.Pending,
                    attributeDefinitions = definitions,
                    onSetCanonicalAttribute = { _, _, _ -> error("must not edit while queued") },
                    onClearCanonicalAttribute = { error("must not clear while queued") },
                )
            }
        }
        compose.onNodeWithTag("catalogue-detail-list")
            .performScrollToNode(hasTestTag("catalogue-properties-card"))
        compose.onNodeWithTag("catalogue-property-edit-colour")
            .performScrollTo().assertIsNotEnabled()

        setDetailContent {
            PandaryTheme {
                CatalogueDetailScreen(
                    entry = cachedEntry,
                    cachedOnDevice = false,
                    attributeDefinitions = definitions,
                    onSetCanonicalAttribute = { _, _, _ -> error("remote-only must not edit") },
                    onClearCanonicalAttribute = { error("remote-only must not clear") },
                )
            }
        }
        compose.onNodeWithTag("catalogue-properties-card").assertDoesNotExist()
    }

    @Test
    fun aServiceWaitingToSyncAlreadyMovesTheNextOne() {
        val definitions = listOf(
            attributeDefinition(key = "service_interval", name = "Service every", type = "number"),
            attributeDefinition(key = "last_serviced", name = "Last serviced", type = "date"),
        )
        val boiler = entry().copy(
            hasValidCachedDetail = true,
            attributeValues = listOf(
                CatalogueAttributeValue(
                    "service_interval",
                    "Service every",
                    JsonPrimitive(1),
                    "years",
                ),
                CatalogueAttributeValue(
                    "last_serviced",
                    "Last serviced",
                    JsonPrimitive("2025-12-01"),
                ),
            ),
        )
        setDetailContent {
            PandaryTheme {
                CatalogueDetailScreen(
                    entry = boiler,
                    cachedOnDevice = true,
                    pendingNodeMutation = SyncState.Pending,
                    pendingAttributeChanges =
                        listOf(AttributeChange("last_serviced", JsonPrimitive("2026-12-23"))),
                    attributeDefinitions = definitions,
                    onSetCanonicalAttribute = { _, _, _ -> error("must not edit while queued") },
                    onClearCanonicalAttribute = { error("must not clear while queued") },
                )
            }
        }

        compose.onNodeWithTag("catalogue-detail-list")
            .performScrollToNode(hasTestTag("catalogue-properties-card"))
        compose.onNodeWithText("2027", substring = true).performScrollTo().assertIsDisplayed()
        compose.onNodeWithText("2026-12-23").assertExists()
        compose.onNodeWithText("2025-12-01").assertDoesNotExist()
        compose.onNodeWithTag("catalogue-serviced-today").assertIsNotEnabled()
    }

    @Test
    fun lendsARecordAndTakesItBackAfterAsking() {
        val definitions = listOf(
            attributeDefinition(key = "lent_to", name = "Lent to", type = "text"),
            attributeDefinition(key = "lent_on", name = "Lent on", type = "date"),
            attributeDefinition(key = "due_back", name = "Due back", type = "date"),
        )
        val changes = mutableListOf<Loan?>()
        val shown = mutableStateOf(entry().copy(hasValidCachedDetail = true))
        setDetailContent {
            PandaryTheme {
                CatalogueDetailScreen(
                    entry = shown.value,
                    cachedOnDevice = true,
                    attributeDefinitions = definitions,
                    onSetCanonicalAttribute = { _, _, _ -> },
                    onClearCanonicalAttribute = {},
                    onSetLoan = { changes += it },
                    borrowers = listOf("Anna", "Tom"),
                )
            }
        }
        val list = compose.onNodeWithTag("catalogue-detail-list")

        list.performScrollToNode(hasTestTag("catalogue-record-actions"))
        compose.onNodeWithTag("catalogue-record-actions").performClick()
        compose.onNodeWithTag("catalogue-lend-action").performClick()
        compose.onNodeWithTag("lend-save").assertIsNotEnabled()
        compose.onNodeWithTag("lend-to").performTextInput("An")
        compose.onNodeWithText("Tom").assertDoesNotExist()
        compose.onNodeWithText("Anna").performClick()
        compose.onNodeWithTag("lend-save").performClick()
        compose.runOnIdle {
            assertEquals(listOf<Loan?>(Loan("Anna", LocalDate.now())), changes)
            changes.clear()
            shown.value = shown.value.copy(
                attributeValues = listOf(
                    CatalogueAttributeValue("lent_to", "Lent to", JsonPrimitive("Anna")),
                    CatalogueAttributeValue("due_back", "Due back", JsonPrimitive("2020-01-01")),
                ),
            )
        }

        list.performScrollToNode(hasTestTag("catalogue-loan"))
        compose.onNodeWithText("Lent to Anna").assertIsDisplayed()
        compose.onNodeWithTag("catalogue-returned").performClick()
        compose.runOnIdle { assertTrue(changes.isEmpty()) }
        compose.onNodeWithTag("return-confirm").performClick()
        compose.runOnIdle { assertEquals(listOf<Loan?>(null), changes) }
    }

    @Test
    fun keepsARecordInStockAndCountsWhileACountWaits() {
        val definitions = listOf("quantity", "minimum_quantity", "to_buy").map { key ->
            attributeDefinition(key = key, name = key, type = "number")
        }
        val saved = mutableListOf<Map<String, Int?>>()
        val counts = mutableStateOf(emptyList<Int>())
        val pending = mutableStateOf<OutboxOperation?>(null)
        val shown = mutableStateOf(entry().copy(hasValidCachedDetail = true))
        setDetailContent {
            PandaryTheme {
                CatalogueDetailScreen(
                    entry = shown.value,
                    cachedOnDevice = true,
                    attributeDefinitions = definitions,
                    onSetCanonicalAttribute = { _, _, _ -> },
                    onClearCanonicalAttribute = {},
                    pendingNodeMutation = pending.value?.let { SyncState.Pending },
                    pendingNodeOperation = pending.value,
                    pendingCounts = counts.value,
                    onSetStock = { _, numbers -> saved += numbers },
                    onCount = { counts.value += it },
                )
            }
        }
        val list = compose.onNodeWithTag("catalogue-detail-list")

        list.performScrollToNode(hasTestTag("catalogue-record-actions"))
        compose.onNodeWithTag("catalogue-record-actions").performClick()
        compose.onNodeWithTag("catalogue-stock-action").performClick()
        compose.onNodeWithTag("stock-minimum").performTextInput("4")
        saveVisualEvidence("stock-dialog", compose.onNodeWithTag("stock-dialog"))
        compose.onNodeWithTag("stock-save").performClick()
        compose.runOnIdle {
            assertEquals(listOf(mapOf("quantity" to 1, "minimum_quantity" to 4)), saved)
            shown.value = shown.value.copy(
                attributeValues = listOf(
                    CatalogueAttributeValue("quantity", "Quantity", JsonPrimitive(2)),
                    CatalogueAttributeValue("minimum_quantity", "At least", JsonPrimitive(4)),
                ),
            )
        }

        list.performScrollToNode(hasTestTag("catalogue-stock"))
        compose.onNodeWithText("2 left").assertIsDisplayed()
        compose.onNodeWithText("Keep at least 4 · Buy 2").assertIsDisplayed()
        saveVisualEvidence("record-stock", compose.onNodeWithTag("catalogue-stock"))
        compose.onNodeWithTag("catalogue-used-one").performClick()
        compose.runOnIdle { pending.value = OutboxOperation.ChangeNodeQuantity }
        compose.onNodeWithText("1 left").assertIsDisplayed()
        compose.onNodeWithTag("catalogue-stock-change").assertDoesNotExist()
        compose.onNodeWithTag("catalogue-used-one").performClick()
        compose.onNodeWithText("None left").assertIsDisplayed()
        compose.onNodeWithTag("catalogue-used-one").assertIsNotEnabled()
        compose.onNodeWithTag("catalogue-stock-add").performClick()
        compose.onNodeWithTag("add-stock-save").performClick()
        compose.runOnIdle { assertEquals(listOf(-1, -1, 4), counts.value) }
    }

    private fun setDetailContent(content: @Composable () -> Unit) {
        if (detailContentInitialized) {
            compose.runOnIdle { detailContent.value = content }
        } else {
            detailContent.value = content
            compose.setContent {
                PandaryTheme {
                    Surface(
                        modifier = Modifier.fillMaxSize(),
                        color = MaterialTheme.colorScheme.background,
                    ) {
                        detailContent.value?.invoke()
                    }
                }
            }
            detailContentInitialized = true
        }
    }

    private fun scrollToText(text: String, substring: Boolean = false) {
        compose.onNodeWithTag("catalogue-detail-list")
            .performScrollToNode(hasText(text, substring = substring))
        compose.onNodeWithText(text, substring = substring).performScrollTo()
    }

    private fun openStatus() {
        compose.onNodeWithTag("catalogue-detail-list")
            .performScrollToNode(hasTestTag("catalogue-status-badge"))
        compose.onNodeWithTag("catalogue-status-badge").performClick()
    }

    private fun closeStatus() {
        compose.onNodeWithText("Close").performClick()
    }

    private fun openRecordActions() {
        compose.onNodeWithTag("catalogue-detail-list")
            .performScrollToNode(hasTestTag("catalogue-record-actions"))
        compose.onNodeWithTag("catalogue-record-actions").performClick()
    }

    private fun attributeDefinition(key: String, name: String, type: String) = AttributeDefinition(
        id = "definition-$key",
        stableKey = key,
        revision = 1,
        displayName = name,
        valueType = type,
        valueSchema = buildJsonObject {},
        facetable = false,
        searchable = true,
        displayPriority = 0,
        searchWeight = 1.0,
        applicableKindKeys = listOf("item"),
        isSystem = false,
        retiredAt = null,
        mutationPinSupported = true,
    )

    private fun entry(
        localPhotoPath: String? = null,
        representativeMediaId: String? = null,
        audioPath: String? = null,
        source: CatalogueEntrySource = CatalogueEntrySource.Canonical,
        description: String? = "A compact lantern for outages.",
        localNote: String? = "Check the battery.",
        canonicalObservationNotes: List<String> = emptyList(),
        canonicalObservationNoteCount: Int = canonicalObservationNotes.size,
        canonicalObservationNotesArePartial: Boolean = false,
        state: RecordState = RecordState.Ready,
        processingObservationIds: List<String> = emptyList(),
        parentId: String? = null,
        evidenceImages: List<CatalogueEvidenceImage> = emptyList(),
        evidenceImageCount: Int = evidenceImages.size,
        evidenceAudio: List<CatalogueEvidenceAudio> = emptyList(),
        evidenceAudioCount: Int = evidenceAudio.size,
        transcriptHistory: List<CatalogueTranscriptEvidence> = emptyList(),
        transcriptHistoryCount: Int = transcriptHistory.size,
        transcriptHistoryTruncated: Boolean = false,
        transcriptHistoryIsPartial: Boolean = false,
        representativeMediaSource: String? = null,
        processingSummary: CatalogueProcessingSummary? = CatalogueProcessingSummary(null, null),
    ) = CatalogueEntry(
        id = "entry-1",
        source = source,
        title = "Field lantern",
        kindKey = "item",
        kindLabel = "Item",
        state = state,
        locationBreadcrumb = "Home › Garage",
        description = description,
        localNote = localNote,
        quantity = 3,
        quantityIsCanonical = true,
        localPhotoPath = localPhotoPath,
        representativeMediaId = representativeMediaId,
        representativeMediaUrl = null,
        audioPath = audioPath,
        labels = listOf("LB-42"),
        tags = listOf("camping"),
        facts = listOf(CatalogueFact("material", "Material", "Steel")),
        searchTerms = emptyList(),
        sortTimestamp = 0,
        version = 1,
        canonicalObservationNotes = canonicalObservationNotes,
        canonicalObservationNoteCount = canonicalObservationNoteCount,
        canonicalObservationNotesArePartial = canonicalObservationNotesArePartial,
        processingObservationIds = processingObservationIds,
        isCachedCanonical = true,
        hasValidCachedDetail = true,
        parentId = parentId,
        evidenceImages = evidenceImages,
        evidenceImageCount = evidenceImageCount,
        evidenceAudio = evidenceAudio,
        evidenceAudioCount = evidenceAudioCount,
        transcriptHistory = transcriptHistory,
        transcriptHistoryCount = transcriptHistoryCount,
        transcriptHistoryTruncated = transcriptHistoryTruncated,
        transcriptHistoryIsPartial = transcriptHistoryIsPartial,
        representativeMediaSource = representativeMediaSource,
        processingSummary = processingSummary,
    )
}
