package io.github.lukaszliniewicz.pandary.ui.screens

import android.Manifest
import android.app.Activity
import android.content.Context
import android.content.ContextWrapper
import android.content.Intent
import android.content.SharedPreferences
import android.content.pm.ActivityInfo
import android.content.pm.PackageManager
import android.net.Uri
import android.os.SystemClock
import android.provider.Settings
import android.util.Log
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Add
import androidx.compose.material.icons.rounded.ChevronRight
import androidx.compose.material.icons.rounded.FlashOff
import androidx.compose.material.icons.rounded.FlashOn
import androidx.compose.material.icons.rounded.LocationOn
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.Density
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import androidx.core.app.ActivityCompat
import androidx.core.content.ContextCompat
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.LifecycleEventObserver
import androidx.lifecycle.compose.LifecycleResumeEffect
import androidx.lifecycle.compose.LocalLifecycleOwner
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import io.github.lukaszliniewicz.pandary.domain.CaptureDraft
import io.github.lukaszliniewicz.pandary.domain.CaptureMode
import io.github.lukaszliniewicz.pandary.domain.CaptureProcessingTiming
import io.github.lukaszliniewicz.pandary.domain.CaptureRecord
import io.github.lukaszliniewicz.pandary.domain.CatalogueEntry
import io.github.lukaszliniewicz.pandary.domain.LabelScanResult
import io.github.lukaszliniewicz.pandary.domain.LocationNode
import io.github.lukaszliniewicz.pandary.domain.NewLocationRequest
import io.github.lukaszliniewicz.pandary.domain.NodeKindDefinition
import io.github.lukaszliniewicz.pandary.media.AudioNoteRecorder
import io.github.lukaszliniewicz.pandary.media.CameraOutputRatio
import io.github.lukaszliniewicz.pandary.media.CameraTorchState
import io.github.lukaszliniewicz.pandary.media.PandaryCameraPreview
import io.github.lukaszliniewicz.pandary.media.centeredPreviewContainerBounds
import io.github.lukaszliniewicz.pandary.media.rememberCameraCaptureState
import io.github.lukaszliniewicz.pandary.text.Translations
import io.github.lukaszliniewicz.pandary.text.t
import io.github.lukaszliniewicz.pandary.ui.CaptureTarget
import io.github.lukaszliniewicz.pandary.ui.VoiceCaptureAttempt
import io.github.lukaszliniewicz.pandary.ui.components.PandaryCard
import io.github.lukaszliniewicz.pandary.ui.components.StatusPill
import io.github.lukaszliniewicz.pandary.ui.components.StatusTone
import io.github.lukaszliniewicz.pandary.ui.theme.PandaryDesign
import java.io.File
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

internal val LandscapeMinimumInfoRailWidth = 192.dp
internal val LandscapeMinimumPreviewWidth = 240.dp
internal val LandscapeActionRailWidth = 120.dp
internal val LandscapeSideShutterChromeHeight = 112.dp
internal val LandscapeBottomChromeHeight = 112.dp

private const val VOICE_DIAGNOSTICS_TAG = "PandaryVoice"

private fun contentFreeVoiceError(error: Throwable, vararg files: File): String {
    var message = error.message.orEmpty().replace('\n', ' ')
    files.forEach { file ->
        message = message
            .replace(file.absolutePath, "<voice-file>")
            .replace(
                runCatching {
                    file.canonicalPath
                }.getOrDefault(file.absolutePath),
                "<voice-file>",
            )
    }
    return "${error::class.java.simpleName}:${message.take(160)}"
}

private fun logVoiceDiagnostic(
    stage: String,
    startedAt: Long,
    attempt: VoiceCaptureAttempt,
    fileByteLength: Long,
    cleanup: Boolean,
    error: Throwable? = null,
) {
    val screenRecordingElapsedMs = if (startedAt > 0L) {
        (SystemClock.elapsedRealtime() - startedAt).coerceAtLeast(0L)
    } else {
        0L
    }
    val exception = error?.let {
        contentFreeVoiceError(it, attempt.audioFile, attempt.markerFile)
    } ?: "none"
    Log.w(
        VOICE_DIAGNOSTICS_TAG,
        "voice stage=$stage screenRecordingElapsedMs=$screenRecordingElapsedMs " +
            "fileBytesBeforeCleanup=$fileByteLength " +
            "cleanup=$cleanup exception=$exception",
    )
}

/** Cleans a failed voice-only attempt before asking persistence to remove its empty draft. */
internal fun cleanupVoiceOnlyStopFailure(
    target: CaptureTarget,
    attempt: VoiceCaptureAttempt,
    draft: CaptureRecord,
    discardEmptyDraft: (CaptureRecord) -> Unit,
) {
    target.discardVoiceAttempt(attempt)
    if (draft.id == target.id && draft.isEmptyVoiceDraft()) {
        discardEmptyDraft(draft)
    }
}

/** Distinguishes a recovered interrupted draft from the empty draft backing a live recorder. */
internal fun CaptureRecord.requiresEmptyVoiceDraftRecovery(liveVoiceCaptureId: String?): Boolean =
    isEmptyVoiceDraft() && id != liveVoiceCaptureId

internal fun landscapeInfoRailWidth(
    maxWidth: Dp,
    maxHeight: Dp,
    outputRatio: CameraOutputRatio,
    density: Density,
): Dp {
    val widthPx = with(density) { maxWidth.roundToPx() }.coerceAtLeast(1)
    val heightPx = with(density) { maxHeight.roundToPx() }.coerceAtLeast(1)
    val previewBounds = outputRatio.centeredPreviewContainerBounds(widthPx, heightPx)
    val naturalSideBarWidth = with(density) { previewBounds.left.toDp() }
    val maximumRailWidth = (
        maxWidth - LandscapeMinimumPreviewWidth - LandscapeActionRailWidth
        ).coerceAtLeast(0.dp)
    return maxOf(naturalSideBarWidth, LandscapeMinimumInfoRailWidth)
        .coerceAtMost(maximumRailWidth)
}

private val RoutineCameraSuccessNotices get() = setOf(
    t("Photo saved locally. Add more evidence or save and continue."),
    t("Photo added locally. Keep documenting or save and continue."),
    t("Photo saved locally. Draft kept for later."),
    t("Voice saved locally. Add more evidence or save and continue."),
    t("Voice note saved locally."),
    t("Voice note saved locally. Add more evidence or save and continue."),
    t("Note saved locally."),
    t("Note saved locally. Add more evidence or save and continue."),
    t("Saved locally. Ready for another capture."),
    t("Photo and voice saved locally. Ready for another capture."),
    t("Saved as photos only."),
    t("Processing timing saved for this draft."),
    t("Quantity saved for this draft."),
    t("Evidence removed from this draft."),
)

internal fun String.isRoutineCameraSuccessNotice(): Boolean = this in RoutineCameraSuccessNotices

private const val CAMERA_PREFERENCES = "pandary_camera"
private const val ROTATION_LOCKED_KEY = "rotation_locked"
private const val IDENTIFY_TIMING_KEY = "identify_timing"

/** What the person chose for all new items. A request is never that. */
private fun usualProcessingTiming(preferences: SharedPreferences): CaptureProcessingTiming? =
    preferences.getString(IDENTIFY_TIMING_KEY, null)
        ?.let { saved -> CaptureProcessingTiming.entries.firstOrNull { it.name == saved } }

private tailrec fun Context.findActivity(): Activity? = when (this) {
    is Activity -> this
    is ContextWrapper -> baseContext.findActivity()
    else -> null
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun CaptureScreen(
    locations: List<LocationNode>,
    currentLocation: LocationNode?,
    lastCapture: CaptureRecord?,
    activeDraft: CaptureRecord?,
    queueCount: Int,
    allocateCaptureTarget: () -> CaptureTarget,
    captureTargetFor: (String) -> CaptureTarget,
    onSelectLocation: (String) -> Unit,
    onCreateLocation: (NewLocationRequest, (LocationNode) -> Unit, (String) -> Unit) -> Unit,
    onPersistDraft: (CaptureDraft, (Result<CaptureRecord>) -> Unit) -> Unit,
    onFinalizeDraft: (String, (Result<CaptureRecord>) -> Unit) -> Unit,
    onDiscardDraft: (String, (Result<Unit>) -> Unit) -> Unit,
    onOpenQueue: () -> Unit,
    onMessage: (String) -> Unit,
    modifier: Modifier = Modifier,
    creatingLocation: Boolean = false,
    nodeKinds: List<NodeKindDefinition> = emptyList(),
    supplement: SupplementCaptureContext? = null,
    onSupplementSaved: (CaptureRecord, Boolean) -> Unit = { _, _ -> },
    onSupplementClosed: () -> Unit = {},
    onResolveLabel: ((String, (LabelScanResult) -> Unit) -> Unit)? = null,
    onOpenRecord: ((String) -> Unit)? = null,
    lastCaptureEntry: CatalogueEntry? = null,
    currentPlaceEntry: CatalogueEntry? = null,
    currentPlaceItems: List<CatalogueEntry> = emptyList(),
    onPhotographPlace: (() -> Unit)? = null,
    /** True while leaving this screen would lose something that is not stored yet. */
    onUnsavedInput: (Boolean) -> Unit = {},
) {
    val context = LocalContext.current
    val lifecycleOwner = LocalLifecycleOwner.current
    val cameraState = rememberCameraCaptureState()
    val cameraTorchState by cameraState.torchState.collectAsStateWithLifecycle()
    val cameraDiagnostics by cameraState.diagnostics.collectAsStateWithLifecycle()
    val coroutineScope = rememberCoroutineScope()
    val audioRecorder = remember(context) { AudioNoteRecorder(context.applicationContext) }
    val session = rememberCaptureScreenState(activeDraft)
    var cameraPreviewEnabled by remember(supplement?.nodeId) {
        androidx.compose.runtime.mutableStateOf(
            supplement == null || supplement.initialMode == CaptureMode.Snap,
        )
    }
    var mode by session.mode
    var processingTiming by session.processingTiming
    var showCameraSession by session.showCameraSession
    var showSessionSettings by session.showSessionSettings
    var showDiscardConfirmation by session.showDiscardConfirmation
    var showDraftCloseActions by session.showDraftCloseActions
    var sessionNotice by session.sessionNotice
    var showLocationSheet by session.showLocationSheet
    var showNewLocationSheet by session.showNewLocationSheet
    var showLocationPage by rememberSaveable { mutableStateOf(false) }
    var resumeCameraAfterLocationSheet by session.resumeCameraAfterLocationSheet
    var permissionRevision by session.permissionRevision
    var captureRequest by session.captureRequest
    var requestedCaptureAction by session.requestedCaptureAction
    var retryAfterPermission by session.retryAfterPermission
    var capturePhase by session.capturePhase
    var isTakingPhoto by session.isTakingPhoto
    var closeAfterPhoto by session.closeAfterPhoto
    var acknowledgedDraft by session.acknowledgedDraft
    var observedActiveDraftId by session.observedActiveDraftId
    var noteDraft by session.noteDraft
    var recordingDraft by session.recordingDraft
    var recordingVoiceOnly by session.recordingVoiceOnly
    var recordingVoiceAttempt by session.recordingVoiceAttempt
    var stoppedVoiceOnly by session.stoppedVoiceOnly
    var voiceOnlySetupFailure by session.voiceOnlySetupFailure
    var voiceReview by session.voiceReview
    var voiceReviewPausedForPhoto by session.voiceReviewPausedForPhoto
    var persistingDraftId by session.persistingDraftId
    var finalizingDraftId by session.finalizingDraftId
    var discardingDraftId by session.discardingDraftId
    var recordingStartedAt by session.recordingStartedAt
    var recordingSeconds by session.recordingSeconds
    var quantity by session.quantity
    var quickVoiceEnabled by session.quickVoiceEnabled
    var quickVoiceDraftId by session.quickVoiceDraftId
    var showEvidenceReview by session.showEvidenceReview
    val cameraPreferences = remember(context) {
        context.applicationContext.getSharedPreferences(
            CAMERA_PREFERENCES,
            Context.MODE_PRIVATE,
        )
    }
    // Identify now / later is a set-and-forget default: restore it once per screen, then keep
    // it in step with whatever the person last chose in Capture settings.
    LaunchedEffect(cameraPreferences) {
        // A request chosen before the phone was turned is still meant for the next item.
        if (acknowledgedDraft == null && processingTiming != CaptureProcessingTiming.Request) {
            processingTiming = usualProcessingTiming(cameraPreferences) ?: processingTiming
        }
    }

    fun usualTiming(): CaptureProcessingTiming =
        usualProcessingTiming(cameraPreferences) ?: CaptureProcessingTiming.Now

    /** A request is for one item and ends with it, whether that was saved or discarded. */
    fun leaveDraft() {
        acknowledgedDraft = null
        if (processingTiming == CaptureProcessingTiming.Request) processingTiming = usualTiming()
    }
    var rotationLocked by remember(cameraPreferences) {
        mutableStateOf(cameraPreferences.getBoolean(ROTATION_LOCKED_KEY, false))
    }
    // Rotating recreates the activity and with it the camera; the light the user chose survives.
    var torchWanted by rememberSaveable { mutableStateOf(false) }
    var labelScanActive by rememberSaveable { mutableStateOf(false) }
    var labelScanStatus by remember { mutableStateOf<LabelScanStatus>(LabelScanStatus.Waiting) }
    var lastProblemLabel by remember { mutableStateOf<String?>(null) }
    val isRecording = recordingDraft != null || recordingVoiceOnly != null
    val displayedProcessingTiming = acknowledgedDraft?.processingTiming ?: processingTiming
    val displayedQuantity = acknowledgedDraft?.quantity ?: quantity
    val isVoiceReviewSaving = voiceReview?.persisted == false && persistingDraftId != null
    val voiceReviewNeedsRetry = voiceReview?.persisted == false && persistingDraftId == null
    // A failed voice persistence returns to the unified controls, where Voice becomes the
    // explicit retry action. A save in flight still keeps its protected review state visible.
    val isVoiceReviewVisible =
        voiceReview != null && !voiceReviewPausedForPhoto && !voiceReviewNeedsRetry
    val isBusy = isTakingPhoto || isRecording || persistingDraftId != null ||
        finalizingDraftId != null || discardingDraftId != null
    val hasUnsavedInput = isBusy || noteDraft != null || stoppedVoiceOnly != null ||
        voiceReview?.persisted == false
    val reportUnsavedInput by rememberUpdatedState(onUnsavedInput)
    DisposableEffect(hasUnsavedInput) {
        reportUnsavedInput(hasUnsavedInput)
        onDispose { reportUnsavedInput(false) }
    }

    fun draftLocationId(): String? = currentLocation?.id
        ?: locations.firstOrNull { supplement != null && it.parentId == null }?.id

    fun setCapturePhase(phase: CaptureSessionPhase) {
        capturePhase = phase
    }

    LaunchedEffect(activeDraft?.id) {
        if (activeDraft != null) {
            observedActiveDraftId = activeDraft.id
            acknowledgedDraft = activeDraft
            mode = activeDraft.mode
            voiceReview = null
            stoppedVoiceOnly = null
            voiceOnlySetupFailure = null
            voiceReviewPausedForPhoto = false
            val target = captureTargetFor(activeDraft.id)
            val stagedAttempt = target.recoverableVoiceAttempt()
            val recoveryAudio =
                stagedAttempt?.audioFile ?: target.audioFile.takeIf { target.hasRecoverableAudio() }
            val replacesPersistedAudio = stagedAttempt != null &&
                activeDraft.audioPath != stagedAttempt.audioFile.absolutePath
            when (
                activeDraft.recoverableVoiceRetry(
                    hasRecoverableAudio = recoveryAudio != null,
                    replacesPersistedAudio = replacesPersistedAudio,
                )
            ) {
                RecoverableVoiceRetry.PhotoVoice -> {
                    val attempt = stagedAttempt ?: VoiceCaptureAttempt(
                        captureId = activeDraft.id,
                        audioFile = checkNotNull(recoveryAudio),
                        markerFile = target.audioReadyMarker,
                    )
                    voiceReview = VoiceReview(
                        draft = activeDraft,
                        attempt = attempt,
                        persisted = false,
                    )
                    sessionNotice = t("Recovered a voice recording. Retry saving voice to keep it.")
                }

                RecoverableVoiceRetry.VoiceOnly -> {
                    val attempt = stagedAttempt ?: VoiceCaptureAttempt(
                        captureId = activeDraft.id,
                        audioFile = checkNotNull(recoveryAudio),
                        markerFile = target.audioReadyMarker,
                    )
                    stoppedVoiceOnly = StoppedVoiceOnlyCapture(
                        pending = PendingVoiceCapture(
                            target = target,
                            locationId = activeDraft.locationId,
                            processingTiming = activeDraft.processingTiming,
                            quantity = activeDraft.quantity,
                        ),
                        draft = activeDraft,
                        attempt = attempt,
                    )
                    sessionNotice = t("Recovered a voice recording. Retry saving voice to keep it.")
                }

                null -> if (
                    activeDraft.requiresEmptyVoiceDraftRecovery(
                        liveVoiceCaptureId = recordingVoiceOnly?.draft?.id,
                    )
                ) {
                    voiceOnlySetupFailure = activeDraft
                    sessionNotice =
                        t(
                            "Voice recording was interrupted. Discard this empty draft and try again.",
                        )
                }
            }
            if (stagedAttempt != null &&
                activeDraft.audioPath == stagedAttempt.audioFile.absolutePath
            ) {
                // The draft already points at this attempt; a crash only left its transient
                // marker behind, so clear it without treating durable audio as a retry.
                target.clearVoiceAttemptMarker(stagedAttempt)
            }
        } else if (observedActiveDraftId != null) {
            observedActiveDraftId = null
            leaveDraft()
            // The next item starts as ordinary photo capture. Existing legacy drafts above keep
            // their persisted mode only for compatibility and recovery.
            mode = CaptureMode.Snap
            noteDraft = null
            stoppedVoiceOnly = null
            voiceOnlySetupFailure = null
            voiceReview = null
            voiceReviewPausedForPhoto = false
        }
    }

    LaunchedEffect(Unit) {
        val restoredPhase = capturePhase
        restoredPhase.interruptionNotice()?.let { notice ->
            setCapturePhase(CaptureSessionPhase.Idle)
            sessionNotice = notice
        }
    }

    val hasCameraPermission = remember(permissionRevision) {
        ContextCompat.checkSelfPermission(context, Manifest.permission.CAMERA) ==
            PackageManager.PERMISSION_GRANTED
    }
    val hasAudioPermission = remember(permissionRevision) {
        ContextCompat.checkSelfPermission(context, Manifest.permission.RECORD_AUDIO) ==
            PackageManager.PERMISSION_GRANTED
    }

    var cameraPermissionBlocked by rememberSaveable { mutableStateOf(false) }
    // The permission may have been granted in Settings while Pandary was in the background.
    LifecycleResumeEffect(Unit) {
        permissionRevision += 1
        onPauseOrDispose {}
    }

    val permissionsLauncher = rememberLauncherForActivityResult(
        ActivityResultContracts.RequestMultiplePermissions(),
    ) { results ->
        permissionRevision += 1
        // Android stops showing the question after repeated refusals. The rationale flag is
        // also false before the first question, so it only means "blocked" after a refusal.
        cameraPermissionBlocked = results[Manifest.permission.CAMERA] == false &&
            context.findActivity()?.let { activity ->
                !ActivityCompat.shouldShowRequestPermissionRationale(
                    activity,
                    Manifest.permission.CAMERA,
                )
            } == true
        val granted = results.values.all { it }
        if (granted && retryAfterPermission) {
            retryAfterPermission = false
            captureRequest += 1
        } else if (!granted) {
            retryAfterPermission = false
            requestedCaptureAction = null
            voiceReviewPausedForPhoto = false
            sessionNotice = t("Permission was not granted. You can try again when you are ready.")
            onMessage(t("Camera or microphone permission was not granted."))
        }
    }

    fun requestCaptureAction(action: RequestedCaptureAction) {
        if (isBusy) return
        if (acknowledgedDraft == null && currentLocation == null && supplement == null) {
            onMessage(t("Choose a place before capturing."))
            if (showCameraSession) {
                showCameraSession = false
                resumeCameraAfterLocationSheet = true
            }
            showLocationSheet = true
            return
        }
        requestedCaptureAction = action
        val missing = buildList {
            if (action == RequestedCaptureAction.AddPhoto && !hasCameraPermission) {
                add(Manifest.permission.CAMERA)
            }
            if ((
                    action == RequestedCaptureAction.StartVoice ||
                        (action == RequestedCaptureAction.AddPhoto && quickVoiceEnabled)
                    ) &&
                !hasAudioPermission
            ) {
                add(Manifest.permission.RECORD_AUDIO)
            }
        }
        if (missing.isNotEmpty()) {
            retryAfterPermission = true
            permissionsLauncher.launch(missing.toTypedArray())
        } else {
            captureRequest += 1
        }
    }

    fun toggleFlash() {
        coroutineScope.launch {
            cameraState.toggleTorch()
                .onSuccess { enabled -> torchWanted = enabled }
                .onFailure { error ->
                    onMessage(error.message ?: t("The camera flash could not be changed."))
                }
        }
    }

    LaunchedEffect(cameraState, showCameraSession) {
        if (showCameraSession && torchWanted) cameraState.setTorchEnabled(true)
    }

    LaunchedEffect(showCameraSession) {
        if (!showCameraSession) {
            labelScanActive = false
            // Visiting the place picker is a pause, not the end of the session.
            if (!resumeCameraAfterLocationSheet) torchWanted = false
        }
    }

    if (showCameraSession) {
        DisposableEffect(cameraState, rotationLocked) {
            val activity = context.findActivity()
            if (rotationLocked) {
                activity?.requestedOrientation = ActivityInfo.SCREEN_ORIENTATION_LOCKED
            }
            cameraState.setRotationLocked(rotationLocked)
            onDispose {
                // The manifest leaves orientation free and nothing else in the app sets it.
                // Restoring a remembered value could restore a lock that survived process
                // death, so the camera always hands back an unlocked screen.
                if (rotationLocked) {
                    activity?.requestedOrientation = ActivityInfo.SCREEN_ORIENTATION_UNSPECIFIED
                }
                cameraState.setRotationLocked(false)
            }
        }
    }

    fun handleScannedLabel(code: String) {
        val resolve = onResolveLabel ?: return
        val status = labelScanStatus
        if (!status.acceptsNewCode()) return
        if (status is LabelScanStatus.Problem && code == lastProblemLabel) return
        labelScanStatus = LabelScanStatus.Checking
        resolve(code) { result ->
            if (!labelScanActive) return@resolve
            if (result is LabelScanResult.Destination) {
                onSelectLocation(result.location.id)
                labelScanActive = false
                lastProblemLabel = null
                sessionNotice = if (acknowledgedDraft != null) {
                    t(
                        "New items go to {breadcrumb}. This one keeps its place.",
                        "breadcrumb" to result.location.breadcrumb,
                    )
                } else {
                    t("Saving to {breadcrumb}.", "breadcrumb" to result.location.breadcrumb)
                }
            } else {
                val next = result.toScanStatus() ?: LabelScanStatus.Waiting
                lastProblemLabel = code.takeIf { next is LabelScanStatus.Problem }
                labelScanStatus = next
            }
        }
    }

    val scanningInCamera = labelScanActive && showCameraSession && onResolveLabel != null
    DisposableEffect(cameraState, scanningInCamera) {
        if (scanningInCamera) {
            labelScanStatus = LabelScanStatus.Waiting
            lastProblemLabel = null
            cameraState.setCodeScanner { code -> handleScannedLabel(code) }
        }
        onDispose { if (scanningInCamera) cameraState.setCodeScanner(null) }
    }

    fun persistDraft(
        draft: CaptureDraft,
        successNotice: String = t("Saved locally."),
        failureNotice: String =
            t("Couldn’t save locally. Your acknowledged evidence is still safe; try again."),
        afterPersisted: (CaptureRecord) -> Unit = {},
        onFailure: () -> Unit = {},
    ) {
        if (persistingDraftId == draft.id) return
        persistingDraftId = draft.id
        val boundDraft = if (supplement != null) {
            draft.copy(
                targetNodeId = supplement.nodeId,
                targetNodeTitle = supplement.title,
                targetAuthorityKey = supplement.authorityKey,
            )
        } else {
            draft
        }
        onPersistDraft(boundDraft) { result ->
            persistingDraftId = null
            result.fold(
                onSuccess = { persisted ->
                    acknowledgedDraft = persisted
                    sessionNotice = successNotice
                    afterPersisted(persisted)
                },
                onFailure = { error ->
                    sessionNotice = failureNotice
                    onMessage(error.message ?: t("Couldn’t save this draft locally."))
                    onFailure()
                },
            )
        }
    }

    fun draftFor(
        record: CaptureRecord,
        modeOverride: CaptureMode = record.mode,
        textNote: String? = record.textNote,
        audioPath: String? = record.audioPath,
        photoPaths: List<String> = record.photoPaths,
        processingTiming: CaptureProcessingTiming = record.processingTiming,
        quantity: Int? = record.quantity,
    ): CaptureDraft = captureDraftForSave(
        captureId = record.id,
        locationId = record.locationId,
        mode = modeOverride,
        processingTiming = processingTiming,
        textNote = textNote,
        photoPaths = photoPaths,
        audioPath = audioPath,
        quantity = quantity,
    ).copy(
        targetNodeId = record.targetNodeId,
        targetNodeTitle = record.targetNodeTitle,
        targetAuthorityKey = record.targetAuthorityKey,
    )

    fun finalizeDraft(
        draft: CaptureRecord,
        advanceSupplement: Boolean = true,
        onFailure: () -> Unit = {},
        afterFinalized: () -> Unit = {},
    ) {
        if (finalizingDraftId == draft.id) return
        if (draft.asksWithoutWords()) {
            sessionNotice = t("Say or write what you want done, or change how it is identified.")
            onFailure()
            return
        }
        finalizingDraftId = draft.id
        onFinalizeDraft(draft.id) { result ->
            finalizingDraftId = null
            result.fold(
                onSuccess = { saved ->
                    if (acknowledgedDraft?.id == draft.id) leaveDraft()
                    quickVoiceDraftId = null
                    showEvidenceReview = false
                    afterFinalized()
                    if (supplement != null) {
                        showCameraSession = false
                        onSupplementSaved(saved, advanceSupplement)
                    }
                },
                onFailure = { error ->
                    sessionNotice =
                        t("Couldn’t finish this draft. It remains saved locally—try again.")
                    onMessage(error.message ?: t("Couldn’t finish this saved draft."))
                    onFailure()
                },
            )
        }
    }

    fun finishWithPhotosOnly(
        draft: CaptureRecord,
        afterFinalized: () -> Unit = {},
        onFailure: () -> Unit = {},
    ) {
        persistDraft(
            draftFor(
                record = draft,
                modeOverride = CaptureMode.Snap,
                textNote = null,
                audioPath = null,
                // Without its words it asks for nothing.
                processingTiming = draft.processingTiming
                    .takeIf { it != CaptureProcessingTiming.Request } ?: usualTiming(),
            ),
            successNotice = t("Saved as photos only."),
            afterPersisted = { persisted ->
                val target = captureTargetFor(draft.id)
                val audioPath = draft.audioPath
                val hadAudio = audioPath?.let(::File)?.exists() == true
                val deleted = audioPath?.let(target::deleteOwnedAudioFile) ?: true
                target.clearAudioReadyMarker()
                draft.audioPath?.let { persistedAudio ->
                    target.recoverableVoiceAttempt()
                        ?.takeIf { it.audioFile.absolutePath == persistedAudio }
                        ?.let(target::clearVoiceAttemptMarker)
                }
                if (hadAudio && !deleted) {
                    onMessage(
                        t("Photos were saved, but the discarded voice file could not be removed."),
                    )
                }
                voiceReview = null
                voiceReviewPausedForPhoto = false
                finalizeDraft(persisted, onFailure = onFailure, afterFinalized = afterFinalized)
            },
            onFailure = onFailure,
        )
    }

    fun finalizeAcknowledgedEvidence(
        draft: CaptureRecord,
        advanceSupplement: Boolean = true,
        onFailure: () -> Unit = {},
        afterFinalized: () -> Unit = {},
    ) {
        if (!draft.hasAcknowledgedEvidence()) {
            sessionNotice = t("Add a photo, voice note, or written note before saving this item.")
            return
        }
        val compatibleDraft = draft.withModeForAcknowledgedEvidence()
        if (compatibleDraft.mode == draft.mode) {
            finalizeDraft(
                draft,
                advanceSupplement = advanceSupplement,
                onFailure = onFailure,
                afterFinalized = afterFinalized,
            )
        } else {
            persistDraft(
                draftFor(record = compatibleDraft),
                successNotice = t("Evidence saved locally. Finishing this item…"),
                afterPersisted = { persisted ->
                    finalizeDraft(
                        persisted,
                        advanceSupplement = advanceSupplement,
                        onFailure = onFailure,
                        afterFinalized = afterFinalized,
                    )
                },
                onFailure = onFailure,
            )
        }
    }

    fun startRecordingForDraft(draft: CaptureRecord) {
        val target = captureTargetFor(draft.id)
        val attempt = target.newVoiceAttempt()
        audioRecorder.start(attempt.audioFile)
            .onSuccess {
                recordingDraft = draft
                recordingVoiceAttempt = attempt
                recordingStartedAt = SystemClock.elapsedRealtime()
                recordingSeconds = 0
                setCapturePhase(CaptureSessionPhase.Recording)
            }
            .onFailure { error ->
                quickVoiceDraftId = null
                target.discardVoiceAttempt(attempt)
                setCapturePhase(CaptureSessionPhase.Idle)
                sessionNotice =
                    t("The microphone could not start; acknowledged photos remain safe.")
                onMessage(error.message ?: t("The microphone could not start."))
            }
    }

    fun discardEmptyVoiceDraft(draft: CaptureRecord, successNotice: String) {
        if (discardingDraftId == draft.id) return
        voiceOnlySetupFailure = draft
        discardingDraftId = draft.id
        onDiscardDraft(draft.id) { result ->
            discardingDraftId = null
            result.fold(
                onSuccess = {
                    if (acknowledgedDraft?.id == draft.id) leaveDraft()
                    voiceOnlySetupFailure = null
                    stoppedVoiceOnly = null
                    sessionNotice = successNotice
                },
                onFailure = { error ->
                    sessionNotice =
                        t("Couldn’t remove the empty voice draft. Discard it before trying again.")
                    onMessage(error.message ?: t("Couldn’t remove the empty voice draft."))
                },
            )
        }
    }

    fun startVoiceOnlyRecording(pending: PendingVoiceCapture, draft: CaptureRecord) {
        val attempt = pending.target.newVoiceAttempt()
        audioRecorder.start(attempt.audioFile)
            .onSuccess {
                voiceOnlySetupFailure = null
                recordingVoiceOnly = RecordingVoiceOnlyCapture(pending = pending, draft = draft)
                recordingVoiceAttempt = attempt
                recordingStartedAt = SystemClock.elapsedRealtime()
                recordingSeconds = 0
                setCapturePhase(CaptureSessionPhase.Recording)
            }
            .onFailure { error ->
                pending.target.discardVoiceAttempt(attempt)
                setCapturePhase(CaptureSessionPhase.Idle)
                onMessage(error.message ?: t("The microphone could not start."))
                discardEmptyVoiceDraft(
                    draft = draft,
                    successNotice = t("The microphone could not start. Empty voice draft removed."),
                )
            }
    }

    fun persistStoppedVoice(review: VoiceReview) {
        persistDraft(
            draftFor(
                record = review.draft.withPersistedVoice(review.attempt.audioFile.absolutePath),
            ),
            successNotice = t("Voice saved locally. Add more evidence or save and continue."),
            afterPersisted = { persisted ->
                review.attempt.let { attempt ->
                    captureTargetFor(review.draft.id).clearVoiceAttemptMarker(attempt)
                    review.draft.audioPath
                        ?.takeIf { it != attempt.audioFile.absolutePath }
                        ?.let(captureTargetFor(review.draft.id)::deleteOwnedAudioFile)
                }
                // Once audio has reached the durable draft, return to the same camera session.
                // The persistent evidence controls remain available instead of forcing a review fork.
                voiceReview = null
                voiceReviewPausedForPhoto = false
                if (quickVoiceDraftId == persisted.id && showCameraSession) {
                    quickVoiceDraftId = null
                    finalizeAcknowledgedEvidence(persisted, afterFinalized = {
                        cameraState.resetZoomForNewCaptureSession()
                        sessionNotice =
                            t("Photo and voice saved locally. Ready for another capture.")
                    })
                }
            },
            onFailure = {
                voiceReview = review.copy(persisted = false)
                voiceReviewPausedForPhoto = false
                sessionNotice =
                    t(
                        "Couldn’t save the voice note yet. Retry saving voice; your photos remain safe.",
                    )
            },
        )
    }

    fun persistStoppedVoiceOnly(stopped: StoppedVoiceOnlyCapture) {
        val replacement = VoiceReplacementPersistence(
            existingDraft = stopped.draft,
            replacementAudioPath = stopped.attempt.audioFile.absolutePath,
        )
        persistDraft(
            draftFor(replacement.draftAfterPersistence),
            successNotice = t("Voice note saved locally."),
            afterPersisted = {
                val target = stopped.pending.target
                // `persistDraft` updates acknowledgedDraft before this callback. The old owned
                // recording therefore remains intact across a failed retry or process death,
                // and is removed only after the replacement pointer is durable.
                target.clearVoiceAttemptMarker(stopped.attempt)
                replacement.previousAudioPath
                    ?.let(target::deleteOwnedAudioFile)
                stoppedVoiceOnly = null
                sessionNotice =
                    t("Voice note saved locally. Add more evidence or save and continue.")
            },
            onFailure = {
                stoppedVoiceOnly = stopped
                sessionNotice = t("Couldn’t save the voice note yet. Tap retry saving voice.")
            },
        )
    }

    fun amendActiveDraftTiming(selected: CaptureProcessingTiming) {
        val draft = acknowledgedDraft
        if (draft == null) {
            // Only a choice made between items becomes the default for new ones, and a request
            // is always for one.
            if (selected != CaptureProcessingTiming.Request) {
                cameraPreferences.edit().putString(IDENTIFY_TIMING_KEY, selected.name).apply()
            }
            processingTiming = selected
            return
        }
        persistDraft(
            draftFor(record = draft.withAmendedSessionSettings(processingTiming = selected)),
            successNotice = if (selected == CaptureProcessingTiming.Request) {
                t("An assistant prepares it. You decide in Review.")
            } else {
                t("Saved for this item.")
            },
            afterPersisted = { processingTiming = selected },
        )
    }

    fun amendActiveDraftQuantity(selected: Int?) {
        val draft = acknowledgedDraft
        if (draft == null) {
            quantity = selected
            return
        }
        persistDraft(
            draftFor(record = draft.withAmendedSessionSettings(quantity = selected)),
            successNotice = t("Quantity saved for this draft."),
            afterPersisted = { quantity = selected },
        )
    }

    fun removeDraftEvidence(removal: DraftEvidenceRemoval) {
        if (isBusy || voiceReview != null || stoppedVoiceOnly != null) return
        val draft = acknowledgedDraft ?: return
        val amended = draft.withoutEvidence(removal)
        if (amended == draft) return
        persistDraft(
            draftFor(amended),
            successNotice = t("Evidence removed from this draft."),
            afterPersisted = {
                // Commit the new pointers before deleting any owned file. A failed
                // write must leave the acknowledged draft and its files intact.
                coroutineScope.launch {
                    val deleted = withContext(Dispatchers.IO) {
                        val target = captureTargetFor(draft.id)
                        when (removal) {
                            is DraftEvidenceRemoval.Photo -> target.deleteOwnedPhotoFile(
                                removal.path,
                            )

                            DraftEvidenceRemoval.Voice -> draft.audioPath?.let(
                                target::deleteOwnedAudioFile,
                            )
                                ?: true

                            DraftEvidenceRemoval.Note -> true
                        }
                    }
                    if (!deleted) {
                        onMessage(
                            t(
                                "Evidence was removed from the draft, but its unused file could not be deleted.",
                            ),
                        )
                    }
                }
            },
        )
    }

    LaunchedEffect(supplement?.nodeId) {
        val context = supplement ?: return@LaunchedEffect
        mode = context.initialMode
        showCameraSession = true
        if (context.autoStart && activeDraft == null) {
            when (context.initialMode) {
                CaptureMode.Speak -> requestCaptureAction(RequestedCaptureAction.StartVoice)
                CaptureMode.Write -> requestCaptureAction(RequestedCaptureAction.AddNote)
                else -> Unit
            }
        }
    }

    LaunchedEffect(captureRequest) {
        if (captureRequest == 0) return@LaunchedEffect
        val action = requestedCaptureAction ?: RequestedCaptureAction.AddPhoto
        requestedCaptureAction = null
        val selectedMode = mode
        val currentDraft = acknowledgedDraft
        when (action) {
            RequestedCaptureAction.StartVoice -> {
                if (currentDraft != null) {
                    startRecordingForDraft(currentDraft)
                    return@LaunchedEffect
                }
                val locationId = draftLocationId() ?: return@LaunchedEffect
                val target = allocateCaptureTarget()
                val pending = PendingVoiceCapture(
                    target = target,
                    locationId = locationId,
                    processingTiming = processingTiming,
                    quantity = quantity,
                )
                persistDraft(
                    voiceOnlyDraftBeforeRecording(
                        captureId = target.id,
                        locationId = locationId,
                        processingTiming = processingTiming,
                        quantity = quantity,
                    ),
                    successNotice = t("Preparing voice capture locally…"),
                    failureNotice = t("Couldn’t prepare a voice draft locally. Try again."),
                    afterPersisted = { persisted -> startVoiceOnlyRecording(pending, persisted) },
                )
                return@LaunchedEffect
            }

            RequestedCaptureAction.AddNote -> {
                if (currentDraft != null) {
                    noteDraft = currentDraft
                    setCapturePhase(CaptureSessionPhase.AddingNote)
                    return@LaunchedEffect
                }
                val locationId = draftLocationId() ?: return@LaunchedEffect
                val target = allocateCaptureTarget()
                persistDraft(
                    captureDraftForSave(
                        captureId = target.id,
                        locationId = locationId,
                        mode = CaptureMode.Write,
                        processingTiming = processingTiming,
                        quantity = quantity,
                    ),
                    successNotice = t("Draft ready. Add the note when you are ready."),
                    failureNotice = t("Couldn’t prepare a note draft locally. Try again."),
                    afterPersisted = { persisted ->
                        noteDraft = persisted
                        setCapturePhase(CaptureSessionPhase.AddingNote)
                    },
                )
                return@LaunchedEffect
            }

            RequestedCaptureAction.AddPhoto -> Unit
        }

        val draft = currentDraft
        if (draft != null && draft.photoPaths.size >= 32) {
            onMessage(t("A capture can contain up to 32 photographs."))
            return@LaunchedEffect
        }
        val reviewBeforePhoto = voiceReview
        val target = if (draft != null) captureTargetFor(draft.id) else allocateCaptureTarget()
        val photoFile = target.newPhotoFile()
        quickVoiceDraftId = target.id.takeIf { quickVoiceEnabled }
        setCapturePhase(CaptureSessionPhase.TakingPhoto)
        isTakingPhoto = true
        val photoResult = cameraState.takePhoto(photoFile)
        isTakingPhoto = false
        if (photoResult.isFailure) {
            quickVoiceDraftId = null
            setCapturePhase(CaptureSessionPhase.Idle)
            if (closeAfterPhoto) {
                closeAfterPhoto = false
                showCameraSession = false
                if (supplement != null) onSupplementClosed()
            }
            onMessage(
                photoResult.exceptionOrNull()?.message ?: t(
                    "The camera could not save this photo.",
                ),
            )
            return@LaunchedEffect
        }
        val photoDraft = if (draft != null) {
            draftFor(record = draft.withAppendedPhoto(photoFile.absolutePath))
        } else {
            val locationId = draftLocationId() ?: run {
                photoFile.delete()
                return@LaunchedEffect
            }
            captureDraftForSave(
                captureId = target.id,
                locationId = locationId,
                // Voice and note modes are presets; a shutter press always creates photo evidence.
                mode = when (selectedMode) {
                    CaptureMode.SnapAndSpeak, CaptureMode.SnapAndWrite -> selectedMode
                    CaptureMode.Snap, CaptureMode.Speak, CaptureMode.Write -> CaptureMode.Snap
                },
                processingTiming = processingTiming,
                photoPaths = listOf(photoFile.absolutePath),
                quantity = quantity,
            )
        }
        persistDraft(
            photoDraft,
            successNotice = when {
                supplement?.placePhoto == true && draft == null ->
                    t("Cover photo saved. Add one of the inside if you like, then save.")

                supplement?.placePhoto == true -> t("Photo added. Save when you are done.")

                draft == null -> t("Photo saved locally. Add more evidence or save and continue.")

                else -> t("Photo added locally. Keep documenting or save and continue.")
            },
            failureNotice = t("Couldn’t save this photo locally. Try again."),
            afterPersisted = { persisted ->
                reviewBeforePhoto?.let { review -> voiceReview = review.copy(draft = persisted) }
                voiceReviewPausedForPhoto = false
                setCapturePhase(CaptureSessionPhase.Idle)
                if (closeAfterPhoto) {
                    closeAfterPhoto = false
                    showCameraSession = false
                    sessionNotice = t("Photo saved locally. Draft kept for later.")
                    if (supplement != null) onSupplementClosed()
                } else if (quickVoiceDraftId == persisted.id && showCameraSession &&
                    lifecycleOwner.lifecycle.currentState.isAtLeast(Lifecycle.State.STARTED)
                ) {
                    startRecordingForDraft(persisted)
                } else if (draft == null) {
                    when (selectedMode) {
                        CaptureMode.SnapAndWrite -> {
                            noteDraft = persisted
                            setCapturePhase(CaptureSessionPhase.AddingNote)
                        }

                        CaptureMode.SnapAndSpeak -> startRecordingForDraft(persisted)

                        CaptureMode.Snap, CaptureMode.Speak, CaptureMode.Write -> Unit
                    }
                }
            },
            onFailure = {
                quickVoiceDraftId = null
                photoFile.delete()
                voiceReviewPausedForPhoto = false
                closeAfterPhoto = false
            },
        )
    }

    LaunchedEffect(isRecording) {
        while (isRecording) {
            recordingSeconds =
                ((SystemClock.elapsedRealtime() - recordingStartedAt) / 1_000).toInt()
            delay(500)
        }
    }

    val currentIsRecording by rememberUpdatedState(isRecording)
    val currentRecordingVoiceOnly by rememberUpdatedState(recordingVoiceOnly)
    val currentRecordingVoiceAttempt by rememberUpdatedState(recordingVoiceAttempt)
    val currentAcknowledgedDraft by rememberUpdatedState(acknowledgedDraft)
    val currentVoiceReview by rememberUpdatedState(voiceReview)
    val currentStoppedVoiceOnly by rememberUpdatedState(stoppedVoiceOnly)
    val currentVoiceOnlySetupFailure by rememberUpdatedState(voiceOnlySetupFailure)
    val currentPersistingDraftId by rememberUpdatedState(persistingDraftId)
    val currentCaptureTargetFor by rememberUpdatedState(captureTargetFor)
    DisposableEffect(lifecycleOwner, audioRecorder) {
        val observer = LifecycleEventObserver { _, event ->
            if (event != Lifecycle.Event.ON_STOP) return@LifecycleEventObserver
            quickVoiceDraftId = null
            val interruptedVoiceOnlyDraft = currentRecordingVoiceOnly
                ?.draft
                ?.takeIf(CaptureRecord::isEmptyVoiceDraft)
            if (currentIsRecording) {
                audioRecorder.cancel()
                currentRecordingVoiceAttempt?.let { attempt ->
                    currentCaptureTargetFor(attempt.captureId).discardVoiceAttempt(attempt)
                }
                recordingDraft = null
                recordingVoiceOnly = null
                recordingVoiceAttempt = null
                setCapturePhase(CaptureSessionPhase.Idle)
                sessionNotice = t("Recording interrupted; acknowledged photos remain safe.")
            }
            if (noteDraft != null) {
                noteDraft = null
                setCapturePhase(CaptureSessionPhase.Idle)
                sessionNotice = t("The note was interrupted; acknowledged photos remain safe.")
            }
            if (interruptedVoiceOnlyDraft != null) {
                voiceOnlySetupFailure = interruptedVoiceOnlyDraft
                sessionNotice =
                    t("Voice recording was interrupted. Discard this empty draft and try again.")
            } else if (currentVoiceReview?.persisted == false || currentStoppedVoiceOnly != null ||
                currentVoiceOnlySetupFailure != null || currentPersistingDraftId != null
            ) {
                sessionNotice =
                    t("Voice note save interrupted; retry saving voice when you return.")
            } else if (currentAcknowledgedDraft != null) {
                sessionNotice = t("Draft kept locally. Resume it when you return.")
            }
        }
        lifecycleOwner.lifecycle.addObserver(observer)
        onDispose { lifecycleOwner.lifecycle.removeObserver(observer) }
    }

    DisposableEffect(audioRecorder) {
        onDispose {
            quickVoiceDraftId = null
            audioRecorder.cancel()
            currentRecordingVoiceAttempt?.let { attempt ->
                currentCaptureTargetFor(attempt.captureId).discardVoiceAttempt(attempt)
            }
        }
    }

    fun stopRecording() {
        val draft = recordingDraft
        val voiceOnly = recordingVoiceOnly
        val attempt = recordingVoiceAttempt
        if ((draft == null && voiceOnly == null) || attempt == null) return
        audioRecorder.stop()
            .onSuccess {
                setCapturePhase(CaptureSessionPhase.Idle)
                val target =
                    draft?.let { captureTargetFor(it.id) } ?: voiceOnly?.pending?.target
                        ?: return@onSuccess
                target.markVoiceAttemptReady(attempt)
                    .onSuccess {
                        if (draft != null) {
                            val review = VoiceReview(
                                draft = draft,
                                attempt = attempt,
                                persisted = false,
                            )
                            voiceReview = review
                            persistStoppedVoice(review)
                        } else if (voiceOnly != null) {
                            persistStoppedVoiceOnly(
                                StoppedVoiceOnlyCapture(
                                    pending = voiceOnly.pending,
                                    draft = voiceOnly.draft,
                                    attempt = attempt,
                                ),
                            )
                        }
                    }
                    .onFailure { error ->
                        quickVoiceDraftId = null
                        val fileByteLength = attempt.audioFile.length()
                        target.discardVoiceAttempt(attempt)
                        logVoiceDiagnostic(
                            stage = "marker-failure",
                            startedAt = recordingStartedAt,
                            attempt = attempt,
                            fileByteLength = fileByteLength,
                            cleanup = true,
                            error = error,
                        )
                        if (draft != null) {
                            sessionNotice =
                                t(
                                    "The recording could not be protected for recovery; acknowledged photos remain safe.",
                                )
                        } else if (voiceOnly != null) {
                            voiceOnly.draft.takeIf {
                                it.id == voiceOnly.pending.target.id
                            }?.let { emptyDraft ->
                                discardEmptyVoiceDraft(
                                    draft = emptyDraft,
                                    successNotice = t(
                                        "The recording could not be protected. Empty voice draft removed.",
                                    ),
                                )
                            }
                        }
                        onMessage(
                            error.message ?: t("The recording could not be prepared for recovery."),
                        )
                    }
            }
            .onFailure { error ->
                quickVoiceDraftId = null
                val target = draft?.let { captureTargetFor(it.id) } ?: voiceOnly?.pending?.target
                if (voiceOnly != null) {
                    cleanupVoiceOnlyStopFailure(
                        target = voiceOnly.pending.target,
                        attempt = attempt,
                        draft = voiceOnly.draft,
                        discardEmptyDraft = { emptyDraft ->
                            discardEmptyVoiceDraft(
                                draft = emptyDraft,
                                successNotice = t(
                                    "The recording was not saved. Empty voice draft removed.",
                                ),
                            )
                        },
                    )
                } else {
                    target?.discardVoiceAttempt(attempt)
                }
                setCapturePhase(CaptureSessionPhase.Idle)
                if (draft != null) {
                    sessionNotice =
                        t("The recording was not saved; acknowledged photos remain safe.")
                }
                onMessage(error.message ?: t("The recording could not be saved."))
            }
        recordingDraft = null
        recordingVoiceOnly = null
        recordingVoiceAttempt = null
    }

    fun discardAcknowledgedDraft() {
        quickVoiceDraftId = null
        showEvidenceReview = false
        val draft = acknowledgedDraft ?: run {
            showDiscardConfirmation = false
            showCameraSession = false
            if (supplement != null) onSupplementClosed()
            return
        }
        if (discardingDraftId == draft.id) return
        audioRecorder.cancel()
        recordingVoiceAttempt?.let { attempt ->
            captureTargetFor(attempt.captureId).discardVoiceAttempt(attempt)
        }
        discardingDraftId = draft.id
        showDiscardConfirmation = false
        showDraftCloseActions = false
        onDiscardDraft(draft.id) { result ->
            discardingDraftId = null
            result.fold(
                onSuccess = {
                    if (acknowledgedDraft?.id == draft.id) leaveDraft()
                    noteDraft = null
                    recordingDraft = null
                    recordingVoiceOnly = null
                    recordingVoiceAttempt = null
                    stoppedVoiceOnly = null
                    voiceOnlySetupFailure = null
                    voiceReview = null
                    voiceReviewPausedForPhoto = false
                    setCapturePhase(CaptureSessionPhase.Idle)
                    showCameraSession = false
                    sessionNotice = t("Draft discarded.")
                    if (supplement != null) onSupplementClosed()
                },
                onFailure = { error ->
                    sessionNotice =
                        t("Couldn’t discard this draft. It remains saved locally—try again.")
                    onMessage(error.message ?: t("Couldn’t discard this saved draft."))
                },
            )
        }
    }

    fun cancelRecordingAndClose() {
        if (!isRecording) return
        quickVoiceDraftId = null
        audioRecorder.cancel()
        recordingVoiceAttempt?.let { attempt ->
            captureTargetFor(attempt.captureId).discardVoiceAttempt(attempt)
        }
        recordingDraft = null
        recordingVoiceOnly = null
        recordingVoiceAttempt = null
        setCapturePhase(CaptureSessionPhase.Idle)
        sessionNotice = t("Recording cancelled. Existing draft evidence is still safe.")
        if (acknowledgedDraft?.hasAcknowledgedEvidence() == true) {
            showDraftCloseActions = true
        } else {
            showCameraSession = false
            if (supplement != null) onSupplementClosed()
        }
    }

    fun requestCloseSession() {
        quickVoiceDraftId = null
        if (persistingDraftId != null || finalizingDraftId != null || discardingDraftId != null) {
            sessionNotice = t("Saving locally. Please wait a moment before leaving.")
            return
        }
        when {
            isTakingPhoto -> {
                closeAfterPhoto = true
                sessionNotice =
                    t("Saving this photo locally, then keeping the draft open for later…")
            }

            isRecording -> {
                cancelRecordingAndClose()
                return
            }

            noteDraft != null || voiceReview != null -> {
                noteDraft = null
                setCapturePhase(CaptureSessionPhase.Idle)
                if (acknowledgedDraft?.hasAcknowledgedEvidence() ==
                    true
                ) {
                    showDraftCloseActions = true
                } else {
                    showCameraSession = false
                }
            }

            acknowledgedDraft?.hasAcknowledgedEvidence() == true -> showDraftCloseActions = true

            else -> showCameraSession = false
        }
        if (!showCameraSession && supplement != null) onSupplementClosed()
    }

    if (supplement != null) {
        SupplementCaptureHome(
            context = supplement,
            enabled = !isBusy,
            processingTiming = displayedProcessingTiming,
            onVoice = {
                showCameraSession = true
                requestCaptureAction(RequestedCaptureAction.StartVoice)
            },
            onPhoto = {
                cameraPreviewEnabled = true
                showCameraSession = true
            },
            onNote = {
                showCameraSession = true
                requestCaptureAction(RequestedCaptureAction.AddNote)
            },
            onTiming = ::amendActiveDraftTiming,
            modifier = modifier,
        )
    } else if (showLocationPage) {
        LocationPickerPage(
            locations = locations,
            currentLocation = currentLocation,
            onBack = { showLocationPage = false },
            onSelect = { selected ->
                onSelectLocation(selected.id)
                showLocationPage = false
            },
            onNewLocation = { showNewLocationSheet = true },
            modifier = modifier,
        )
    } else {
        CaptureHomeContent(
            currentLocation = currentLocation,
            lastCapture = lastCapture,
            lastCaptureEntry = lastCaptureEntry,
            onOpenRecord = onOpenRecord,
            currentPlaceEntry = currentPlaceEntry,
            currentPlaceItems = currentPlaceItems,
            queueCount = queueCount,
            mode = mode,
            processingTiming = displayedProcessingTiming,
            processingEnabled = !isBusy && noteDraft == null && !isVoiceReviewVisible,
            onOpenQueue = onOpenQueue,
            onChooseLocation = { showLocationPage = true },
            onStart = {
                if (acknowledgedDraft == null) {
                    mode = CaptureMode.Snap
                    cameraState.resetZoomForNewCaptureSession()
                }
                sessionNotice = null
                showCameraSession = true
            },
            onIdentifyAsUsual = {
                amendActiveDraftTiming(
                    if (displayedProcessingTiming == CaptureProcessingTiming.Request) {
                        usualTiming()
                    } else {
                        CaptureProcessingTiming.Now
                    },
                )
            },
            activeDraft = acknowledgedDraft,
            onReviewEvidence = { if (!isBusy) showEvidenceReview = true },
            onScanLabel = {
                if (acknowledgedDraft == null) {
                    mode = CaptureMode.Snap
                    cameraState.resetZoomForNewCaptureSession()
                }
                sessionNotice = null
                labelScanActive = onResolveLabel != null
                showCameraSession = true
            },
            onPhotographPlace = onPhotographPlace,
            modifier = modifier,
        )
    }

    if (showCameraSession) {
        FullScreenCaptureSession(
            mode = mode,
            currentLocation = currentLocation,
            supplementTitle = supplement?.title,
            cameraPreviewEnabled = cameraPreviewEnabled,
            saveLabel = if (supplement != null && supplement.nextTitle == null) {
                t("Save & return")
            } else {
                t("Save & next")
            },
            processingTiming = displayedProcessingTiming,
            quantity = displayedQuantity,
            queueCount = queueCount,
            hasCameraPermission = hasCameraPermission,
            isTakingPhoto = isTakingPhoto,
            recordingSeconds = recordingSeconds,
            isRecording = isRecording,
            isSaving =
                persistingDraftId != null || finalizingDraftId != null || discardingDraftId != null,
            quickVoiceEnabled = quickVoiceEnabled,
            quickVoiceRecording = quickVoiceDraftId != null && isRecording,
            isAddingNote = noteDraft != null,
            isReviewingVoice = isVoiceReviewVisible,
            voiceReviewSaving = isVoiceReviewSaving,
            voiceReviewNeedsRetry = voiceReviewNeedsRetry,
            isRetryingVoiceOnly = stoppedVoiceOnly != null,
            voiceOnlySetupFailed = voiceOnlySetupFailure != null,
            acknowledgedDraft = acknowledgedDraft,
            notice = sessionNotice,
            torchState = cameraTorchState,
            outputRatio = cameraDiagnostics.outputRatio,
            cameraContent = {
                Box(Modifier.fillMaxSize()) {
                    PandaryCameraPreview(
                        state = cameraState,
                        modifier = Modifier.fillMaxSize(),
                    )
                    if (labelScanActive) LabelScanReticle()
                }
            },
            onScanLabel = if (onResolveLabel != null && supplement == null) {
                { labelScanActive = true }
            } else {
                null
            },
            labelScan = if (labelScanActive && onResolveLabel != null) {
                CameraLabelScan(
                    status = labelScanStatus,
                    onOpenRecord = onOpenRecord?.takeIf { acknowledgedDraft == null }
                        ?.let { open ->
                            { nodeId: String ->
                                labelScanActive = false
                                showCameraSession = false
                                open(nodeId)
                            }
                        },
                    onScanAgain = {
                        lastProblemLabel = null
                        labelScanStatus = LabelScanStatus.Waiting
                    },
                    onStop = { labelScanActive = false },
                )
            } else {
                null
            },
            rotationLocked = rotationLocked,
            onToggleRotationLock = {
                rotationLocked = !rotationLocked
                cameraPreferences.edit().putBoolean(ROTATION_LOCKED_KEY, rotationLocked).apply()
            },
            guidance = if (supplement?.placePhoto == true) {
                t(
                    "Start with the outside: that photo becomes the cover. Then the inside, if you like.",
                )
            } else {
                null
            },
            onClose = ::requestCloseSession,
            onCancelRecordingAndClose = ::cancelRecordingAndClose,
            onOpenSettings = {
                if (!isBusy && noteDraft == null && !isVoiceReviewVisible &&
                    !voiceReviewNeedsRetry && stoppedVoiceOnly == null
                ) {
                    showSessionSettings = true
                }
            },
            onOpenPlaces = {
                if (!isBusy && noteDraft == null && !isVoiceReviewVisible &&
                    !voiceReviewNeedsRetry && stoppedVoiceOnly == null
                ) {
                    showSessionSettings = false
                    showCameraSession = false
                    resumeCameraAfterLocationSheet = true
                    showLocationSheet = true
                }
            },
            onOpenQueue = {
                // Queue navigation is safe with a durable draft: it stays recoverable when the
                // user returns, and only an explicit Save action can enqueue it.
                showCameraSession = false
                onOpenQueue()
            },
            cameraPermissionBlocked = cameraPermissionBlocked,
            onRequestCameraPermission = {
                if (cameraPermissionBlocked) {
                    context.startActivity(
                        Intent(
                            Settings.ACTION_APPLICATION_DETAILS_SETTINGS,
                            Uri.fromParts("package", context.packageName, null),
                        ),
                    )
                } else {
                    permissionsLauncher.launch(arrayOf(Manifest.permission.CAMERA))
                }
            },
            onToggleFlash = ::toggleFlash,
            onToggleQuickVoice = { enabled -> if (!isBusy) quickVoiceEnabled = enabled },
            onReviewEvidence = { if (!isBusy) showEvidenceReview = true },
            onAsk = { asking ->
                amendActiveDraftTiming(
                    if (asking) CaptureProcessingTiming.Request else usualTiming(),
                )
            },
            onPrimaryAction = {
                // The shutter always adds a photo to the active draft; it never starts a
                // sibling item, stops a recording, retries voice persistence, or finalizes.
                requestCaptureAction(RequestedCaptureAction.AddPhoto)
            },
            onVoiceAction = {
                when {
                    voiceReviewNeedsRetry -> {
                        voiceReview?.takeIf { !it.persisted }?.let(::persistStoppedVoice)
                    }

                    stoppedVoiceOnly != null -> {
                        persistStoppedVoiceOnly(checkNotNull(stoppedVoiceOnly))
                    }

                    isRecording -> stopRecording()

                    else -> requestCaptureAction(RequestedCaptureAction.StartVoice)
                }
            },
            onAddPhoto = {
                if (!isBusy && voiceReview?.persisted != false) {
                    voiceReviewPausedForPhoto = voiceReview != null
                    if (!cameraPreviewEnabled) {
                        cameraPreviewEnabled = true
                    } else {
                        requestCaptureAction(RequestedCaptureAction.AddPhoto)
                    }
                }
            },
            onStartVoice = {
                if (!isBusy && voiceReview?.persisted != false) {
                    requestCaptureAction(RequestedCaptureAction.StartVoice)
                }
            },
            onAddNote = {
                if (!isBusy && voiceReview?.persisted != false) {
                    requestCaptureAction(RequestedCaptureAction.AddNote)
                }
            },
            onSaveAndNext = {
                if (!isBusy && voiceReview?.persisted != false) {
                    quickVoiceDraftId = null
                    acknowledgedDraft?.let { draft ->
                        finalizeAcknowledgedEvidence(draft) {
                            cameraState.resetZoomForNewCaptureSession()
                            sessionNotice = t("Saved locally. Ready for another capture.")
                        }
                    }
                }
            },
            onUsePhotosOnly = {
                if (!isBusy && voiceReview?.persisted != false) {
                    acknowledgedDraft?.let(::finishWithPhotosOnly)
                }
            },
            onSaveWithVoice = {
                voiceReview?.let { review ->
                    if (review.persisted) {
                        finalizeDraft(review.draft) {
                            cameraState.resetZoomForNewCaptureSession()
                            voiceReview = null
                            sessionNotice =
                                t("Photo and voice saved locally. Ready for another capture.")
                        }
                    } else {
                        persistStoppedVoice(review)
                    }
                }
            },
            onRetryVoicePersistence = {
                voiceReview?.takeIf { !it.persisted }?.let(::persistStoppedVoice)
            },
            onDiscard = {
                if (!isBusy) showDiscardConfirmation = true
            },
            settingsContent = if (showSessionSettings) {
                {
                    if (supplement != null) {
                        SupplementSettingsSheet(
                            context = supplement,
                            processingTiming = displayedProcessingTiming,
                            enabled = !isBusy,
                            onTiming = ::amendActiveDraftTiming,
                            onDismiss = { showSessionSettings = false },
                        )
                    } else {
                        CaptureSessionSettingsSheet(
                            currentLocation = currentLocation,
                            quantity = displayedQuantity,
                            processingTiming = displayedProcessingTiming,
                            editingActiveDraft = acknowledgedDraft != null,
                            enabled = !isBusy && noteDraft == null && !isVoiceReviewVisible &&
                                !voiceReviewNeedsRetry && stoppedVoiceOnly == null,
                            onDismiss = { showSessionSettings = false },
                            onChooseLocation = {
                                val openLocationPicker = {
                                    showSessionSettings = false
                                    showCameraSession = false
                                    resumeCameraAfterLocationSheet = true
                                    showLocationSheet = true
                                }
                                // Changing the current location affects future captures only; the
                                // existing durable draft keeps its original location and is retained.
                                openLocationPicker()
                            },
                            onCreateLocation = {
                                val openNewLocation = {
                                    showSessionSettings = false
                                    showCameraSession = false
                                    resumeCameraAfterLocationSheet = true
                                    showNewLocationSheet = true
                                }
                                openNewLocation()
                            },
                            onQuantityChange = ::amendActiveDraftQuantity,
                            onTimingChange = ::amendActiveDraftTiming,
                        )
                    }
                }
            } else {
                null
            },
        )
    }

    if (showEvidenceReview) {
        acknowledgedDraft?.let { draft ->
            CaptureDraftEvidenceDialog(
                draft = draft,
                enabled = !isBusy && voiceReview == null && stoppedVoiceOnly == null,
                onRemove = ::removeDraftEvidence,
                onDismiss = { showEvidenceReview = false },
            )
        }
    }

    if (showLocationSheet) {
        LocationPickerSheet(
            locations = locations,
            currentLocation = currentLocation,
            onDismiss = {
                showLocationSheet = false
                if (resumeCameraAfterLocationSheet) showCameraSession = true
                resumeCameraAfterLocationSheet = false
            },
            onSelect = { selected ->
                onSelectLocation(selected.id)
                showLocationSheet = false
                if (resumeCameraAfterLocationSheet) showCameraSession = true
                resumeCameraAfterLocationSheet = false
            },
            onNewLocation = {
                showLocationSheet = false
                showNewLocationSheet = true
            },
        )
    }

    if (showNewLocationSheet) {
        NewLocationSheet(
            // A cached canonical container is a valid capture destination, but creating
            // a local place inside it is not wired yet: keep the sheet's honest
            // "At the top level" behaviour instead of failing at creation time.
            parent = currentLocation?.takeUnless(LocationNode::isSyncedContainer),
            onDismiss = {
                showNewLocationSheet = false
                if (resumeCameraAfterLocationSheet) showCameraSession = true
                resumeCameraAfterLocationSheet = false
            },
            creatingLocation = creatingLocation,
            nodeKinds = nodeKinds,
            onCreate = { request, onCreated, onError ->
                onCreateLocation(
                    request,
                    {
                        showLocationPage = false
                        onCreated()
                    },
                    onError,
                )
            },
        )
    }

    if (showDiscardConfirmation) {
        AlertDialog(
            onDismissRequest = { showDiscardConfirmation = false },
            title = { Text(t("Discard this saved draft?")) },
            text = {
                Text(t("Its acknowledged photos and notes will be removed from this phone."))
            },
            confirmButton = {
                Button(
                    onClick = ::discardAcknowledgedDraft,
                    colors = ButtonDefaults.buttonColors(
                        containerColor = MaterialTheme.colorScheme.error,
                    ),
                ) { Text(t("Discard")) }
            },
            dismissButton = {
                TextButton(onClick = {
                    showDiscardConfirmation = false
                }) { Text(t("Keep working")) }
            },
        )
    }

    if (showDraftCloseActions) {
        val draft = acknowledgedDraft
        if (draft == null) {
            showDraftCloseActions = false
        } else {
            CaptureDraftCloseDialog(
                saveEnabled = draft.hasAcknowledgedEvidence() && voiceReview?.persisted != false &&
                    stoppedVoiceOnly == null,
                onSaveAndClose = {
                    finalizeAcknowledgedEvidence(draft, advanceSupplement = false) {
                        showDraftCloseActions = false
                        showCameraSession = false
                        sessionNotice = t("Saved locally.")
                    }
                },
                onKeepDraftAndClose = {
                    showDraftCloseActions = false
                    showCameraSession = false
                    sessionNotice = t("Draft kept locally. Resume it when you are ready.")
                    if (supplement != null) onSupplementClosed()
                },
                onDiscard = {
                    showDraftCloseActions = false
                    showDiscardConfirmation = true
                },
            )
        }
    }

    noteDraft?.let { draft ->
        DraftNoteDialog(
            initialNote = draft.textNote.orEmpty(),
            targetTitle = supplement?.title,
            enabled = !isBusy,
            onSaveWithNote = { note ->
                val amended = draft.copy(textNote = note).withModeForAcknowledgedEvidence()
                persistDraft(
                    draftFor(record = amended),
                    successNotice = t("Note saved locally."),
                    afterPersisted = {
                        noteDraft = null
                        setCapturePhase(CaptureSessionPhase.Idle)
                        sessionNotice =
                            t("Note saved locally. Add more evidence or save and continue.")
                    },
                )
            },
            onKeepWorking = {
                noteDraft = null
                setCapturePhase(CaptureSessionPhase.Idle)
                sessionNotice = t("Keep documenting, or save the acknowledged evidence when ready.")
            },
            onAddPhoto = {
                noteDraft = null
                setCapturePhase(CaptureSessionPhase.Idle)
                if (!cameraPreviewEnabled) {
                    cameraPreviewEnabled = true
                    showCameraSession = true
                } else {
                    requestCaptureAction(RequestedCaptureAction.AddPhoto)
                }
            },
            onDiscard = {
                noteDraft = null
                setCapturePhase(CaptureSessionPhase.Idle)
                showDiscardConfirmation = true
            },
        )
    }
}

@Composable
internal fun YouAreHereCard(currentLocation: LocationNode?, onClick: () -> Unit) {
    PandaryCard(modifier = Modifier.fillMaxWidth(), onClick = onClick) {
        Row(
            modifier = Modifier.padding(13.dp),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(11.dp),
        ) {
            Surface(
                shape = MaterialTheme.shapes.medium,
                color = MaterialTheme.colorScheme.primaryContainer,
                contentColor = MaterialTheme.colorScheme.onPrimaryContainer,
            ) {
                Icon(
                    Icons.Rounded.LocationOn,
                    contentDescription = null,
                    modifier = Modifier.padding(10.dp).size(21.dp),
                )
            }
            Column(Modifier.weight(1f)) {
                Text(
                    t("Save to"),
                    style = MaterialTheme.typography.labelMedium,
                    color = PandaryDesign.colors.muted,
                )
                Text(
                    currentLocation?.breadcrumb ?: t("Choose a place"),
                    style = MaterialTheme.typography.titleMedium,
                    maxLines = 2,
                    overflow = TextOverflow.Ellipsis,
                )
            }
            Icon(
                Icons.Rounded.ChevronRight,
                contentDescription = t("Change location"),
                tint = PandaryDesign.colors.faint,
            )
        }
    }
}

@Composable
internal fun CameraFlashToggle(
    torchState: CameraTorchState,
    interactionEnabled: Boolean,
    onToggle: () -> Unit,
    modifier: Modifier = Modifier,
) {
    if (!torchState.available) return
    Surface(
        modifier = modifier,
        shape = CircleShape,
        color = if (torchState.enabled) {
            MaterialTheme.colorScheme.primary
        } else {
            MaterialTheme.colorScheme.surface.copy(alpha = 0.9f)
        },
        contentColor = if (torchState.enabled) {
            MaterialTheme.colorScheme.onPrimary
        } else {
            MaterialTheme.colorScheme.onSurface
        },
    ) {
        IconButton(
            modifier = Modifier.size(48.dp).testTag("camera-flash-toggle"),
            enabled = interactionEnabled && !torchState.busy,
            onClick = onToggle,
        ) {
            Icon(
                if (torchState.enabled) Icons.Rounded.FlashOn else Icons.Rounded.FlashOff,
                contentDescription = if (torchState.enabled) {
                    t("Turn camera light off")
                } else {
                    t("Turn camera light on")
                },
            )
        }
    }
}

/**
 * The most recent capture as the catalogue now knows it: its photo, the name processing gave
 * it (or that it has none yet), where it went and its state. Tapping it opens the record.
 */
@Composable
internal fun LastCaptureCard(
    capture: CaptureRecord,
    entry: CatalogueEntry?,
    onOpen: (() -> Unit)?,
) {
    // The catalogue's view wins once it exists, since it knows whether the name is a placeholder.
    val title = entry?.displayTitle()
        ?: captureTitle(capture.title)
    val detail = buildList {
        add(entry?.locationBreadcrumb?.takeIf(String::isNotBlank) ?: capture.locationBreadcrumb)
        entry?.let { add(it.state.label) }
    }.joinToString(" · ")
    PandaryCard(
        modifier = Modifier.fillMaxWidth().testTag("last-capture"),
        onClick = onOpen,
    ) {
        Row(
            modifier = Modifier.padding(12.dp),
            horizontalArrangement = Arrangement.spacedBy(12.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            if (entry != null) {
                CatalogueThumbnail(entry)
            } else {
                Surface(
                    shape = MaterialTheme.shapes.medium,
                    color = PandaryDesign.colors.raised,
                    contentColor = MaterialTheme.colorScheme.primary,
                ) {
                    Icon(
                        capture.mode.icon,
                        contentDescription = null,
                        modifier = Modifier.padding(16.dp).size(26.dp),
                    )
                }
            }
            Column(Modifier.weight(1f)) {
                Text(
                    title,
                    style = MaterialTheme.typography.titleMedium,
                    maxLines = 2,
                    overflow = TextOverflow.Ellipsis,
                )
                Text(
                    detail,
                    style = MaterialTheme.typography.bodyMedium,
                    color = PandaryDesign.colors.muted,
                    maxLines = 2,
                    overflow = TextOverflow.Ellipsis,
                )
            }
        }
    }
}

internal fun Int.formatDuration(): String =
    "%02d:%02d".format(Translations.locale, this / 60, this % 60)
