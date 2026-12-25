package io.github.lukaszliniewicz.pandary.ui.screens

import androidx.compose.runtime.Composable
import androidx.compose.runtime.MutableIntState
import androidx.compose.runtime.MutableLongState
import androidx.compose.runtime.MutableState
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableLongStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import io.github.lukaszliniewicz.pandary.domain.CaptureMode
import io.github.lukaszliniewicz.pandary.domain.CaptureProcessingTiming
import io.github.lukaszliniewicz.pandary.domain.CaptureRecord
import io.github.lukaszliniewicz.pandary.ui.CaptureTarget
import io.github.lukaszliniewicz.pandary.ui.VoiceCaptureAttempt

internal sealed interface DraftEvidenceRemoval {
    data class Photo(val path: String) : DraftEvidenceRemoval
    data object Voice : DraftEvidenceRemoval
    data object Note : DraftEvidenceRemoval
}

internal data class PendingVoiceCapture(
    val target: CaptureTarget,
    val locationId: String,
    val processingTiming: CaptureProcessingTiming,
    val quantity: Int?,
)

/** Keeps the durable draft context while a voice-only recording is in progress. */
internal data class RecordingVoiceOnlyCapture(
    val pending: PendingVoiceCapture,
    val draft: CaptureRecord,
)

internal data class VoiceReview(
    val draft: CaptureRecord,
    val attempt: VoiceCaptureAttempt,
    val persisted: Boolean,
)

internal data class StoppedVoiceOnlyCapture(
    val pending: PendingVoiceCapture,
    /**
     * The durable draft before this attempt. Its prior audio pointer must survive a retry and
     * process-death recovery until the new pointer has been acknowledged by persistence.
     */
    val draft: CaptureRecord,
    val attempt: VoiceCaptureAttempt,
)

internal enum class RequestedCaptureAction {
    AddPhoto,
    StartVoice,
    AddNote,
}

internal enum class VoiceControlState {
    Add,
    Stop,
    RetrySaving,
}

/**
 * Owns this screen's controls and live attempts. Only controls survive restoration;
 * acknowledgements, pending commands and recorder objects are recreated from durable drafts.
 */
internal class CaptureScreenState(
    val mode: MutableState<CaptureMode>,
    val processingTiming: MutableState<CaptureProcessingTiming>,
    val showCameraSession: MutableState<Boolean>,
    val showSessionSettings: MutableState<Boolean>,
    val showDiscardConfirmation: MutableState<Boolean>,
    val showDraftCloseActions: MutableState<Boolean>,
    val sessionNotice: MutableState<String?>,
    val showLocationSheet: MutableState<Boolean>,
    val showNewLocationSheet: MutableState<Boolean>,
    val resumeCameraAfterLocationSheet: MutableState<Boolean>,
    val permissionRevision: MutableIntState,
    val captureRequest: MutableIntState,
    val requestedCaptureAction: MutableState<RequestedCaptureAction?>,
    val retryAfterPermission: MutableState<Boolean>,
    val capturePhase: MutableState<CaptureSessionPhase>,
    val isTakingPhoto: MutableState<Boolean>,
    val closeAfterPhoto: MutableState<Boolean>,
    val acknowledgedDraft: MutableState<CaptureRecord?>,
    val observedActiveDraftId: MutableState<String?>,
    val noteDraft: MutableState<CaptureRecord?>,
    val recordingDraft: MutableState<CaptureRecord?>,
    val recordingVoiceOnly: MutableState<RecordingVoiceOnlyCapture?>,
    val recordingVoiceAttempt: MutableState<VoiceCaptureAttempt?>,
    val stoppedVoiceOnly: MutableState<StoppedVoiceOnlyCapture?>,
    val voiceOnlySetupFailure: MutableState<CaptureRecord?>,
    val voiceReview: MutableState<VoiceReview?>,
    val voiceReviewPausedForPhoto: MutableState<Boolean>,
    val persistingDraftId: MutableState<String?>,
    val finalizingDraftId: MutableState<String?>,
    val discardingDraftId: MutableState<String?>,
    val recordingStartedAt: MutableLongState,
    val recordingSeconds: MutableIntState,
    val quantity: MutableState<Int?>,
    val quickVoiceEnabled: MutableState<Boolean>,
    val quickVoiceDraftId: MutableState<String?>,
    val showEvidenceReview: MutableState<Boolean>,
)

@Composable
internal fun rememberCaptureScreenState(activeDraft: CaptureRecord?): CaptureScreenState {
    val mode = rememberSaveable { mutableStateOf(CaptureMode.Snap) }
    val processingTiming =
        rememberSaveable { mutableStateOf<CaptureProcessingTiming>(CaptureProcessingTiming.Now) }
    val showCameraSession = rememberSaveable { mutableStateOf(false) }
    val showSessionSettings = rememberSaveable { mutableStateOf(false) }
    val showDiscardConfirmation = rememberSaveable { mutableStateOf(false) }
    val showDraftCloseActions = rememberSaveable { mutableStateOf(false) }
    val sessionNotice = rememberSaveable { mutableStateOf<String?>(null) }
    val showLocationSheet = rememberSaveable { mutableStateOf(false) }
    val showNewLocationSheet = rememberSaveable { mutableStateOf(false) }
    val resumeCameraAfterLocationSheet = rememberSaveable { mutableStateOf(false) }
    val permissionRevision = remember { mutableIntStateOf(0) }
    val captureRequest = remember { mutableIntStateOf(0) }
    val requestedCaptureAction = rememberSaveable { mutableStateOf<RequestedCaptureAction?>(null) }
    val retryAfterPermission = rememberSaveable { mutableStateOf(false) }
    val capturePhase =
        rememberSaveable { mutableStateOf<CaptureSessionPhase>(CaptureSessionPhase.Idle) }
    val isTakingPhoto = remember { mutableStateOf(false) }
    val closeAfterPhoto = rememberSaveable { mutableStateOf(false) }
    val acknowledgedDraft = remember { mutableStateOf(activeDraft) }
    val observedActiveDraftId = remember { mutableStateOf(activeDraft?.id) }
    val noteDraft = remember { mutableStateOf<CaptureRecord?>(null) }
    val recordingDraft = remember { mutableStateOf<CaptureRecord?>(null) }
    val recordingVoiceOnly = remember { mutableStateOf<RecordingVoiceOnlyCapture?>(null) }
    val recordingVoiceAttempt = remember { mutableStateOf<VoiceCaptureAttempt?>(null) }
    val stoppedVoiceOnly = remember { mutableStateOf<StoppedVoiceOnlyCapture?>(null) }
    val voiceOnlySetupFailure = remember { mutableStateOf<CaptureRecord?>(null) }
    val voiceReview = remember { mutableStateOf<VoiceReview?>(null) }
    val voiceReviewPausedForPhoto = remember { mutableStateOf(false) }
    val persistingDraftId = remember { mutableStateOf<String?>(null) }
    val finalizingDraftId = remember { mutableStateOf<String?>(null) }
    val discardingDraftId = remember { mutableStateOf<String?>(null) }
    val recordingStartedAt = remember { mutableLongStateOf(0L) }
    val recordingSeconds = remember { mutableIntStateOf(0) }
    val quantity = rememberSaveable { mutableStateOf<Int?>(null) }
    val quickVoiceEnabled = rememberSaveable { mutableStateOf(false) }
    val quickVoiceDraftId = remember { mutableStateOf<String?>(null) }
    val showEvidenceReview = rememberSaveable { mutableStateOf(false) }
    return remember {
        CaptureScreenState(
            mode = mode,
            processingTiming = processingTiming,
            showCameraSession = showCameraSession,
            showSessionSettings = showSessionSettings,
            showDiscardConfirmation = showDiscardConfirmation,
            showDraftCloseActions = showDraftCloseActions,
            sessionNotice = sessionNotice,
            showLocationSheet = showLocationSheet,
            showNewLocationSheet = showNewLocationSheet,
            resumeCameraAfterLocationSheet = resumeCameraAfterLocationSheet,
            permissionRevision = permissionRevision,
            captureRequest = captureRequest,
            requestedCaptureAction = requestedCaptureAction,
            retryAfterPermission = retryAfterPermission,
            capturePhase = capturePhase,
            isTakingPhoto = isTakingPhoto,
            closeAfterPhoto = closeAfterPhoto,
            acknowledgedDraft = acknowledgedDraft,
            observedActiveDraftId = observedActiveDraftId,
            noteDraft = noteDraft,
            recordingDraft = recordingDraft,
            recordingVoiceOnly = recordingVoiceOnly,
            recordingVoiceAttempt = recordingVoiceAttempt,
            stoppedVoiceOnly = stoppedVoiceOnly,
            voiceOnlySetupFailure = voiceOnlySetupFailure,
            voiceReview = voiceReview,
            voiceReviewPausedForPhoto = voiceReviewPausedForPhoto,
            persistingDraftId = persistingDraftId,
            finalizingDraftId = finalizingDraftId,
            discardingDraftId = discardingDraftId,
            recordingStartedAt = recordingStartedAt,
            recordingSeconds = recordingSeconds,
            quantity = quantity,
            quickVoiceEnabled = quickVoiceEnabled,
            quickVoiceDraftId = quickVoiceDraftId,
            showEvidenceReview = showEvidenceReview,
        )
    }
}
