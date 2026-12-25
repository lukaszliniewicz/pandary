package io.github.lukaszliniewicz.pandary.ui.screens

import android.content.res.Configuration
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawingPadding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.HelpOutline
import androidx.compose.material.icons.rounded.Add
import androidx.compose.material.icons.rounded.ArrowDropDown
import androidx.compose.material.icons.rounded.Check
import androidx.compose.material.icons.rounded.Close
import androidx.compose.material.icons.rounded.LocationOn
import androidx.compose.material.icons.rounded.MoreVert
import androidx.compose.material.icons.rounded.PhotoCamera
import androidx.compose.material.icons.rounded.QrCodeScanner
import androidx.compose.material.icons.rounded.ScreenLockRotation
import androidx.compose.material.icons.rounded.ScreenRotation
import androidx.compose.material.icons.rounded.Settings
import androidx.compose.material.icons.rounded.Stop
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.FilterChip
import androidx.compose.material3.FilterChipDefaults
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.platform.LocalConfiguration
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogProperties
import io.github.lukaszliniewicz.pandary.domain.CaptureMode
import io.github.lukaszliniewicz.pandary.domain.CaptureProcessingTiming
import io.github.lukaszliniewicz.pandary.domain.CaptureRecord
import io.github.lukaszliniewicz.pandary.domain.LocationNode
import io.github.lukaszliniewicz.pandary.media.CameraOutputRatio
import io.github.lukaszliniewicz.pandary.media.CameraTorchState
import io.github.lukaszliniewicz.pandary.media.centeredPreviewContainerBounds
import io.github.lukaszliniewicz.pandary.text.t

@Composable
internal fun FullScreenCaptureSession(
    mode: CaptureMode,
    currentLocation: LocationNode?,
    processingTiming: CaptureProcessingTiming,
    quantity: Int?,
    queueCount: Int,
    hasCameraPermission: Boolean,
    isTakingPhoto: Boolean,
    recordingSeconds: Int,
    isRecording: Boolean,
    isAddingNote: Boolean = false,
    isReviewingVoice: Boolean = false,
    voiceReviewSaving: Boolean = false,
    voiceReviewNeedsRetry: Boolean = false,
    isRetryingVoiceOnly: Boolean = false,
    voiceOnlySetupFailed: Boolean = false,
    acknowledgedDraft: CaptureRecord? = null,
    notice: String?,
    torchState: CameraTorchState,
    outputRatio: CameraOutputRatio = CameraOutputRatio(width = 3, height = 4),
    isSaving: Boolean = false,
    quickVoiceEnabled: Boolean = false,
    quickVoiceRecording: Boolean = false,
    cameraContent: @Composable () -> Unit,
    onClose: () -> Unit,
    onCancelRecordingAndClose: (() -> Unit)? = null,
    onOpenSettings: () -> Unit,
    onOpenPlaces: () -> Unit = {},
    onOpenQueue: () -> Unit,
    cameraPermissionBlocked: Boolean = false,
    onRequestCameraPermission: () -> Unit,
    onToggleFlash: () -> Unit,
    onToggleQuickVoice: (Boolean) -> Unit = {},
    onReviewEvidence: () -> Unit = {},
    onAsk: (Boolean) -> Unit = {},
    onPrimaryAction: () -> Unit,
    onAddPhoto: () -> Unit = {},
    onStartVoice: () -> Unit = {},
    onVoiceAction: () -> Unit = onStartVoice,
    onAddNote: () -> Unit = {},
    onSaveAndNext: () -> Unit = {},
    onUsePhotosOnly: () -> Unit = {},
    onSaveWithVoice: () -> Unit = {},
    onRetryVoicePersistence: () -> Unit = {},
    onDiscard: () -> Unit = {},
    settingsContent: (@Composable () -> Unit)? = null,
    supplementTitle: String? = null,
    cameraPreviewEnabled: Boolean = true,
    saveLabel: String = t("Save & next"),
    onScanLabel: (() -> Unit)? = null,
    labelScan: CameraLabelScan? = null,
    rotationLocked: Boolean = false,
    onToggleRotationLock: (() -> Unit)? = null,
    guidance: String? = null,
) {
    val isLandscape = LocalConfiguration.current.orientation == Configuration.ORIENTATION_LANDSCAPE
    val hasAcknowledgedEvidence = acknowledgedDraft?.hasAcknowledgedEvidence() == true
    val canOperateEvidence = !isSaving && !isTakingPhoto && !isRecording && !isAddingNote &&
        !isReviewingVoice && !voiceReviewSaving &&
        !voiceReviewNeedsRetry && !voiceOnlySetupFailed &&
        !isRetryingVoiceOnly
    val canDiscardDraft =
        acknowledgedDraft != null && !isSaving && !isTakingPhoto && !isRecording && !isAddingNote &&
            !isReviewingVoice && !voiceReviewSaving && !voiceOnlySetupFailed
    val voiceControlState = when {
        isRecording -> VoiceControlState.Stop
        voiceReviewNeedsRetry -> VoiceControlState.RetrySaving
        isRetryingVoiceOnly -> VoiceControlState.RetrySaving
        else -> VoiceControlState.Add
    }
    val voiceControlEnabled = when (voiceControlState) {
        VoiceControlState.Stop,
        VoiceControlState.RetrySaving,
        ->
            !isSaving && !isTakingPhoto && !isAddingNote && !isReviewingVoice &&
                !voiceReviewSaving && !voiceOnlySetupFailed

        VoiceControlState.Add -> canOperateEvidence
    }
    var showRecordingCloseConfirmation by rememberSaveable { mutableStateOf(false) }
    val closeAction = {
        if (isRecording) {
            showRecordingCloseConfirmation = true
        } else {
            onClose()
        }
    }
    val showLiveCamera =
        cameraPreviewEnabled && mode.usesLiveCamera() && hasCameraPermission && !isRecording &&
            !isAddingNote && !isReviewingVoice
    val awaitingCameraPermission =
        cameraPreviewEnabled && mode.usesLiveCamera() && !hasCameraPermission &&
            !isRecording && !isAddingNote && !isReviewingVoice
    val scanning = labelScan != null && showLiveCamera
    val visibleNotice = notice?.takeUnless {
        (showLiveCamera || hasAcknowledgedEvidence) && it.isRoutineCameraSuccessNotice()
    }
    val sessionGuidance = when {
        isSaving -> t("Saving locally…")

        isRecording -> t(
            "Listening… {duration}",
            "duration" to recordingSeconds.formatDuration(),
        )

        isAddingNote -> t("Add a note, then continue.")

        voiceReviewSaving -> t("Saving the voice note locally…")

        voiceReviewNeedsRetry -> t("Your photo is safe. Retry saving the voice note.")

        voiceOnlySetupFailed ->
            t("The microphone could not start. Discard the empty voice draft before trying again.")

        isReviewingVoice ->
            t("Your photo and voice are saved locally. Choose how to finish this item.")

        acknowledgedDraft != null && hasAcknowledgedEvidence -> ""

        acknowledgedDraft != null -> t("Getting ready…")

        quickVoiceEnabled -> t("Photo → voice → save. Stop recording to finish.")

        guidance != null -> guidance

        else -> mode.cameraFirstInstruction
    }
    var showLandscapeHelp by rememberSaveable { mutableStateOf(false) }
    val landscapeHelpEnabled = showLiveCamera && canOperateEvidence
    Dialog(
        onDismissRequest = closeAction,
        properties = DialogProperties(
            usePlatformDefaultWidth = false,
            decorFitsSystemWindows = false,
        ),
    ) {
        Box(Modifier.fillMaxSize().testTag("capture-session")) {
            Surface(
                modifier = Modifier.fillMaxSize(),
                color = androidx.compose.ui.graphics.Color.Black,
                contentColor = androidx.compose.ui.graphics.Color.White,
            ) {
                Box(Modifier.fillMaxSize()) {
                    val topControls: @Composable (Boolean) -> Unit = { inRail ->
                        CameraTopControls(
                            onClose = closeAction,
                            onOpenSettings = onOpenSettings,
                            onOpenHelp = { if (landscapeHelpEnabled) showLandscapeHelp = true },
                            processingTiming = processingTiming,
                            quantity = quantity,
                            showPreviewControls = showLiveCamera,
                            showHelp = showLiveCamera,
                            inRail = inRail,
                            quickVoiceEnabled = quickVoiceEnabled,
                            onToggleQuickVoice = onToggleQuickVoice,
                            torchState = torchState,
                            interactionEnabled = canOperateEvidence,
                            onToggleFlash = onToggleFlash,
                            supplementTitle = supplementTitle,
                            scanning = scanning,
                            onScanLabel = if (scanning) labelScan?.onStop else onScanLabel,
                            rotationLocked = rotationLocked,
                            onToggleRotationLock = onToggleRotationLock,
                        )
                    }
                    val sessionInfo: @Composable () -> Unit = if (scanning) {
                        {
                            val scan = checkNotNull(labelScan)
                            LabelScanStatusCard(
                                status = scan.status,
                                onOpenRecord = scan.onOpenRecord,
                                onScanAgain = scan.onScanAgain,
                            )
                        }
                    } else {
                        {
                            CameraSessionInfo(
                                placeName = currentLocation?.name,
                                onOpenPlaces = onOpenPlaces.takeIf {
                                    supplementTitle == null && canOperateEvidence
                                },
                                showPlace = supplementTitle == null,
                                notice = visibleNotice,
                                queueCount = queueCount,
                                guidance = sessionGuidance,
                                showGuidance = !(isLandscape && showLiveCamera),
                                queueLabel = if (isLandscape &&
                                    showLiveCamera
                                ) {
                                    t(
                                        "{count, plural, one {# queued} other {# queued}}",
                                        "count" to queueCount,
                                    )
                                } else {
                                    null
                                },
                                onOpenQueue = onOpenQueue,
                                acknowledgedDraft = acknowledgedDraft,
                                evidenceEnabled = canOperateEvidence,
                                onReviewEvidence = onReviewEvidence,
                                onAsk = onAsk,
                            )
                        }
                    }
                    val evidenceActionControls: @Composable (
                        Boolean?,
                    ) -> Unit = { portraitLeading ->
                        if (portraitLeading == null) {
                            LandscapeEvidenceActions(
                                actionsEnabled = canOperateEvidence,
                                voiceControlState = voiceControlState,
                                voiceControlEnabled = voiceControlEnabled,
                                saveEnabled = hasAcknowledgedEvidence,
                                discardEnabled = canDiscardDraft,
                                onVoiceAction = onVoiceAction,
                                onAddNote = onAddNote,
                                onSaveAndNext = onSaveAndNext,
                                onDiscard = onDiscard,
                                saveLabel = saveLabel,
                            )
                        } else {
                            PortraitEvidenceActionColumn(
                                leading = portraitLeading,
                                actionsEnabled = canOperateEvidence,
                                voiceControlState = voiceControlState,
                                voiceControlEnabled = voiceControlEnabled,
                                saveEnabled = hasAcknowledgedEvidence,
                                discardEnabled = canDiscardDraft,
                                onVoiceAction = onVoiceAction,
                                onAddNote = onAddNote,
                                onSaveAndNext = onSaveAndNext,
                                onDiscard = onDiscard,
                                saveLabel = saveLabel,
                            )
                        }
                    }
                    if (showLiveCamera) {
                        val draftBottomActions: (@Composable () -> Unit)? =
                            if (scanning) {
                                { LabelScanStopButton(onStop = checkNotNull(labelScan).onStop) }
                            } else if (voiceOnlySetupFailed) {
                                {
                                    DraftAmendmentActions(
                                        reviewingVoice = false,
                                        voiceReviewSaving = voiceReviewSaving,
                                        voiceReviewNeedsRetry = voiceReviewNeedsRetry,
                                        onlyDiscard = true,
                                        onAddPhoto = onAddPhoto,
                                        onAddNote = onAddNote,
                                        onUsePhotosOnly = onUsePhotosOnly,
                                        onSaveWithVoice = onSaveWithVoice,
                                        onRetryVoicePersistence = onRetryVoicePersistence,
                                        onDiscard = onDiscard,
                                    )
                                }
                            } else {
                                null
                            }
                        if (isLandscape) {
                            LandscapeLiveCameraLayout(
                                cameraContent = cameraContent,
                                topControls = topControls,
                                sessionInfo = sessionInfo,
                                outputRatio = outputRatio,
                                bottomContent = draftBottomActions,
                                actionContent = if (voiceOnlySetupFailed) {
                                    null
                                } else {
                                    { _ ->
                                        evidenceActionControls(null)
                                    }
                                },
                                primaryAction = {
                                    CameraPrimaryAction(
                                        enabled = canOperateEvidence && !isRetryingVoiceOnly,
                                        onClick = onPrimaryAction,
                                    )
                                },
                            )
                        } else {
                            PortraitLiveCameraLayout(
                                cameraContent = cameraContent,
                                topControls = topControls,
                                sessionInfo = sessionInfo,
                                outputRatio = outputRatio,
                                bottomContent = draftBottomActions,
                                leadingActions = if (voiceOnlySetupFailed) {
                                    null
                                } else {
                                    { evidenceActionControls(true) }
                                },
                                trailingActions = if (voiceOnlySetupFailed) {
                                    null
                                } else {
                                    { evidenceActionControls(false) }
                                },
                                primaryAction = {
                                    CameraPrimaryAction(
                                        enabled = canOperateEvidence && !isRetryingVoiceOnly,
                                        onClick = onPrimaryAction,
                                    )
                                },
                            )
                        }
                    } else {
                        when {
                            isAddingNote || isReviewingVoice -> CapturedPhotoBackdrop()

                            awaitingCameraPermission -> Box(
                                modifier = Modifier
                                    .fillMaxSize()
                                    .background(
                                        Brush.verticalGradient(
                                            listOf(
                                                androidx.compose.ui.graphics.Color(0xFF17141E),
                                                androidx.compose.ui.graphics.Color.Black,
                                            ),
                                        ),
                                    ),
                                contentAlignment = Alignment.Center,
                            ) {
                                Column(
                                    horizontalAlignment = Alignment.CenterHorizontally,
                                    verticalArrangement = Arrangement.spacedBy(12.dp),
                                    modifier = Modifier.padding(28.dp),
                                ) {
                                    Icon(
                                        Icons.Rounded.PhotoCamera,
                                        contentDescription = null,
                                        modifier = Modifier.size(54.dp),
                                    )
                                    if (cameraPermissionBlocked) {
                                        Text(
                                            t(
                                                "Camera access is turned off for Pandary. Turn it on under Permissions in the app's settings.",
                                            ),
                                            color = androidx.compose.ui.graphics.Color.White,
                                            textAlign = TextAlign.Center,
                                        )
                                    }
                                    Button(onClick = onRequestCameraPermission) {
                                        Text(
                                            if (cameraPermissionBlocked) {
                                                t("Open settings")
                                            } else {
                                                t("Allow camera")
                                            },
                                        )
                                    }
                                }
                            }

                            else -> VoiceCaptureBackdrop(
                                isRecording = isRecording,
                                seconds = recordingSeconds,
                                mode = mode,
                                showIdleText = supplementTitle == null,
                            )
                        }

                        topControls(false)
                        Column(
                            modifier = Modifier
                                .align(Alignment.BottomCenter)
                                .fillMaxWidth()
                                .navigationBarsPadding()
                                .padding(horizontal = 18.dp, vertical = 16.dp),
                            horizontalAlignment = Alignment.CenterHorizontally,
                            verticalArrangement = Arrangement.spacedBy(12.dp),
                        ) {
                            if (isRecording) {
                                VoiceRecordingActionSurface(
                                    onStopRecording = onVoiceAction,
                                    saveOnStop = quickVoiceRecording,
                                )
                            } else if (!isAddingNote && !isReviewingVoice &&
                                !voiceOnlySetupFailed
                            ) {
                                if (supplementTitle != null && !cameraPreviewEnabled) {
                                    SupplementEvidenceActions(
                                        enabled = canOperateEvidence,
                                        saveEnabled = hasAcknowledgedEvidence,
                                        discardEnabled = canDiscardDraft,
                                        voiceControlState = voiceControlState,
                                        voiceEnabled = voiceControlEnabled,
                                        saveLabel = saveLabel,
                                        onVoice = onVoiceAction,
                                        onPhoto = onAddPhoto,
                                        onNote = onAddNote,
                                        onSave = onSaveAndNext,
                                        onDiscard = onDiscard,
                                    )
                                } else if (isLandscape) {
                                    Box(
                                        modifier = Modifier
                                            .fillMaxWidth()
                                            .height(LandscapeBottomChromeHeight)
                                            .testTag("camera-landscape-action-rail"),
                                        contentAlignment = Alignment.Center,
                                    ) {
                                        evidenceActionControls(null)
                                        Box(
                                            modifier = Modifier.fillMaxSize(),
                                            contentAlignment = Alignment.Center,
                                        ) {
                                            if (cameraPreviewEnabled) {
                                                CameraPrimaryAction(
                                                    enabled =
                                                        hasCameraPermission && canOperateEvidence &&
                                                            !isRetryingVoiceOnly,
                                                    onClick = onPrimaryAction,
                                                )
                                            } else {
                                                TextButton(
                                                    onClick = onAddPhoto,
                                                    enabled = canOperateEvidence,
                                                ) {
                                                    Icon(
                                                        Icons.Rounded.PhotoCamera,
                                                        contentDescription = null,
                                                    )
                                                    Text(t("+ Photo"))
                                                }
                                            }
                                        }
                                    }
                                } else {
                                    Surface(
                                        modifier = Modifier
                                            .fillMaxWidth()
                                            .testTag("camera-portrait-action-chrome"),
                                        color = androidx.compose.ui.graphics.Color.Black,
                                        contentColor = androidx.compose.ui.graphics.Color.White,
                                    ) {
                                        Row(
                                            modifier = Modifier
                                                .fillMaxWidth()
                                                .padding(horizontal = 10.dp, vertical = 12.dp),
                                            verticalAlignment = Alignment.CenterVertically,
                                            horizontalArrangement = Arrangement.spacedBy(8.dp),
                                        ) {
                                            Box(
                                                modifier = Modifier.weight(1f),
                                                contentAlignment = Alignment.CenterStart,
                                            ) {
                                                evidenceActionControls(true)
                                            }
                                            if (cameraPreviewEnabled) {
                                                CameraPrimaryAction(
                                                    enabled =
                                                        hasCameraPermission && canOperateEvidence &&
                                                            !isRetryingVoiceOnly,
                                                    onClick = onPrimaryAction,
                                                )
                                            } else {
                                                TextButton(
                                                    onClick = onAddPhoto,
                                                    enabled = canOperateEvidence,
                                                ) {
                                                    Icon(
                                                        Icons.Rounded.PhotoCamera,
                                                        contentDescription = null,
                                                    )
                                                    Text(t("+ Photo"))
                                                }
                                            }
                                            Box(
                                                modifier = Modifier.weight(1f),
                                                contentAlignment = Alignment.CenterEnd,
                                            ) {
                                                evidenceActionControls(false)
                                            }
                                        }
                                    }
                                }
                            }
                            if (!awaitingCameraPermission || hasAcknowledgedEvidence ||
                                isSaving
                            ) {
                                sessionInfo()
                            }
                            if (acknowledgedDraft != null &&
                                (isReviewingVoice || voiceOnlySetupFailed)
                            ) {
                                DraftAmendmentActions(
                                    reviewingVoice = isReviewingVoice,
                                    voiceReviewSaving = voiceReviewSaving,
                                    voiceReviewNeedsRetry = voiceReviewNeedsRetry,
                                    onlyDiscard = voiceOnlySetupFailed,
                                    onAddPhoto = onAddPhoto,
                                    onAddNote = onAddNote,
                                    onUsePhotosOnly = onUsePhotosOnly,
                                    onSaveWithVoice = onSaveWithVoice,
                                    onRetryVoicePersistence = onRetryVoicePersistence,
                                    onDiscard = onDiscard,
                                )
                            }
                        }
                    }

                    if (isTakingPhoto) {
                        Surface(
                            modifier = Modifier.fillMaxSize(),
                            color = androidx.compose.ui.graphics.Color.White.copy(alpha = 0.2f),
                        ) {}
                    }
                }
            }
            if (showLandscapeHelp) {
                LandscapeCameraHelpDialog(
                    contextualGuidance = visibleNotice ?: sessionGuidance,
                    onDismiss = { showLandscapeHelp = false },
                )
            }
            settingsContent?.invoke()
        }
    }
    if (showRecordingCloseConfirmation) {
        RecordingCloseConfirmationDialog(
            onKeepRecording = { showRecordingCloseConfirmation = false },
            onCancelRecordingAndClose = {
                showRecordingCloseConfirmation = false
                (onCancelRecordingAndClose ?: onClose)()
            },
        )
    }
}

@Composable
private fun CameraTopControls(
    onClose: () -> Unit,
    onOpenSettings: () -> Unit,
    onOpenHelp: () -> Unit,
    processingTiming: CaptureProcessingTiming,
    quantity: Int?,
    showPreviewControls: Boolean,
    showHelp: Boolean,
    inRail: Boolean,
    quickVoiceEnabled: Boolean,
    onToggleQuickVoice: (Boolean) -> Unit,
    torchState: CameraTorchState,
    interactionEnabled: Boolean,
    onToggleFlash: () -> Unit,
    modifier: Modifier = Modifier,
    supplementTitle: String? = null,
    scanning: Boolean = false,
    onScanLabel: (() -> Unit)? = null,
    rotationLocked: Boolean = false,
    onToggleRotationLock: (() -> Unit)? = null,
) {
    val settingsDetail = listOf(
        processingTiming.label,
        if (quantity == null) {
            t("Count: auto")
        } else {
            t("Count: {quantity, number}", "quantity" to quantity)
        },
    ).joinToString(" · ")
    val controls: @Composable () -> Unit = {
        CameraOverlayIconButton(
            onClick = onClose,
            contentDescription = t("Close capture session"),
        ) { Icon(Icons.Rounded.Close, contentDescription = null) }
        // Every control keeps its slot while scanning, so nothing jumps under the thumb.
        if (showPreviewControls) {
            QuickPhotoVoiceToggle(
                checked = quickVoiceEnabled,
                enabled = interactionEnabled && !scanning,
                onCheckedChange = onToggleQuickVoice,
            )
        }
        if (showPreviewControls) {
            CameraFlashToggle(
                torchState = torchState,
                interactionEnabled = interactionEnabled,
                onToggle = onToggleFlash,
            )
        }
        if (showPreviewControls && onScanLabel != null) {
            CameraOverlayIconButton(
                onClick = onScanLabel,
                contentDescription = if (scanning) t("Stop scanning labels") else t("Scan a label"),
                enabled = interactionEnabled,
                selected = scanning,
            ) { Icon(Icons.Rounded.QrCodeScanner, contentDescription = null) }
        }
        CameraMoreMenu(
            enabled = interactionEnabled,
            settingsDetail = settingsDetail,
            onOpenSettings = onOpenSettings,
            showHelp = showHelp,
            onOpenHelp = onOpenHelp,
            rotationLocked = rotationLocked,
            onToggleRotationLock = onToggleRotationLock,
        )
    }
    if (inRail) {
        supplementTitle?.let { title ->
            Text(
                t("Adding to {title}", "title" to title),
                modifier = Modifier.padding(horizontal = 12.dp, vertical = 8.dp)
                    .testTag("supplement-session-title"),
                maxLines = 3,
                overflow = androidx.compose.ui.text.style.TextOverflow.Ellipsis,
                style = MaterialTheme.typography.titleMedium,
            )
        }
        FlowRow(
            modifier = modifier
                .fillMaxWidth()
                .padding(horizontal = 8.dp, vertical = 4.dp)
                .testTag("camera-top-controls"),
            horizontalArrangement = Arrangement.spacedBy(8.dp),
            verticalArrangement = Arrangement.spacedBy(4.dp),
        ) {
            controls()
        }
    } else {
        Column(
            modifier = modifier
                .fillMaxWidth()
                .statusBarsPadding()
                .padding(horizontal = 12.dp, vertical = 8.dp)
                .testTag("camera-top-controls"),
            verticalArrangement = Arrangement.spacedBy(6.dp),
        ) {
            supplementTitle?.let { title ->
                Text(
                    t("Adding to {title}", "title" to title),
                    modifier = Modifier.testTag("supplement-session-title"),
                    maxLines = 2,
                    overflow = androidx.compose.ui.text.style.TextOverflow.Ellipsis,
                    style = MaterialTheme.typography.titleMedium,
                )
            }
            Row(
                horizontalArrangement = Arrangement.spacedBy(8.dp),
                verticalAlignment = Alignment.CenterVertically,
            ) { controls() }
        }
    }
}

@Composable
private fun CameraMoreMenu(
    enabled: Boolean,
    settingsDetail: String,
    onOpenSettings: () -> Unit,
    showHelp: Boolean,
    onOpenHelp: () -> Unit,
    rotationLocked: Boolean,
    onToggleRotationLock: (() -> Unit)?,
) {
    var expanded by remember { mutableStateOf(false) }
    Box {
        CameraOverlayIconButton(
            onClick = { expanded = true },
            contentDescription = t("More camera options"),
            enabled = enabled,
        ) { Icon(Icons.Rounded.MoreVert, contentDescription = null) }
        DropdownMenu(expanded = expanded && enabled, onDismissRequest = { expanded = false }) {
            DropdownMenuItem(
                text = {
                    Column {
                        Text(t("Capture settings"))
                        Text(
                            settingsDetail,
                            style = MaterialTheme.typography.bodySmall,
                            color = MaterialTheme.colorScheme.onSurfaceVariant,
                        )
                    }
                },
                leadingIcon = { Icon(Icons.Rounded.Settings, contentDescription = null) },
                onClick = {
                    expanded = false
                    onOpenSettings()
                },
                modifier = Modifier.testTag("camera-menu-settings"),
            )
            if (onToggleRotationLock != null) {
                DropdownMenuItem(
                    text = {
                        Text(if (rotationLocked) t("Unlock rotation") else t("Lock rotation"))
                    },
                    leadingIcon = {
                        Icon(
                            if (rotationLocked) {
                                Icons.Rounded.ScreenRotation
                            } else {
                                Icons.Rounded.ScreenLockRotation
                            },
                            contentDescription = null,
                        )
                    },
                    onClick = {
                        expanded = false
                        onToggleRotationLock()
                    },
                    modifier = Modifier.testTag("camera-menu-rotation"),
                )
            }
            if (showHelp) {
                DropdownMenuItem(
                    text = { Text(t("Camera help")) },
                    leadingIcon = {
                        Icon(Icons.AutoMirrored.Rounded.HelpOutline, contentDescription = null)
                    },
                    onClick = {
                        expanded = false
                        onOpenHelp()
                    },
                    modifier = Modifier.testTag("camera-menu-help"),
                )
            }
        }
    }
}

@Composable
private fun CameraSessionInfo(
    placeName: String?,
    onOpenPlaces: (() -> Unit)?,
    showPlace: Boolean,
    notice: String?,
    queueCount: Int,
    guidance: String,
    modifier: Modifier = Modifier,
    showGuidance: Boolean = true,
    queueLabel: String? = null,
    acknowledgedDraft: CaptureRecord? = null,
    evidenceEnabled: Boolean = true,
    onReviewEvidence: () -> Unit = {},
    onAsk: (Boolean) -> Unit = {},
    onOpenQueue: () -> Unit,
) {
    Column(
        modifier = modifier
            .testTag("camera-session-info")
            .fillMaxWidth(),
        horizontalAlignment = Alignment.CenterHorizontally,
        verticalArrangement = Arrangement.spacedBy(8.dp),
    ) {
        if (showPlace) CameraPlaceChip(placeName = placeName, onClick = onOpenPlaces)
        notice?.let {
            Surface(
                modifier = Modifier.testTag("camera-session-notice"),
                shape = MaterialTheme.shapes.large,
                color = androidx.compose.ui.graphics.Color.Black.copy(alpha = 0.7f),
                contentColor = androidx.compose.ui.graphics.Color.White,
            ) {
                Text(it, modifier = Modifier.padding(horizontal = 14.dp, vertical = 9.dp))
            }
        }
        acknowledgedDraft?.let { draft ->
            CaptureDraftEvidenceSummary(draft, evidenceEnabled, onReviewEvidence, onCamera = true)
            if (draft.hasWords()) RequestChip(draft, evidenceEnabled, onAsk)
        }
        if (queueCount > 0) {
            TextButton(
                onClick = onOpenQueue,
                modifier = Modifier.testTag("camera-queue-guidance-info"),
            ) {
                Text(
                    queueLabel ?: t(
                        "{count, plural, one {# queued} other {# queued}}",
                        "count" to queueCount,
                    ),
                    color = androidx.compose.ui.graphics.Color.White,
                    textAlign = androidx.compose.ui.text.style.TextAlign.Center,
                )
            }
        }
        if (showGuidance && guidance.isNotBlank()) {
            Text(
                guidance,
                modifier = Modifier
                    .testTag(
                        if (queueCount >
                            0
                        ) {
                            "camera-instruction"
                        } else {
                            "camera-queue-guidance-info"
                        },
                    )
                    .padding(horizontal = 8.dp),
                style = MaterialTheme.typography.bodyMedium,
                color = androidx.compose.ui.graphics.Color.White,
                textAlign = androidx.compose.ui.text.style.TextAlign.Center,
            )
        }
    }
}

/** What was just said can be something to do, and not a description. */
@Composable
private fun RequestChip(draft: CaptureRecord, enabled: Boolean, onAsk: (Boolean) -> Unit) {
    val asking = draft.processingTiming == CaptureProcessingTiming.Request
    FilterChip(
        selected = asking,
        onClick = { onAsk(!asking) },
        label = { Text(CaptureProcessingTiming.Request.label) },
        enabled = enabled,
        leadingIcon = if (asking) {
            { Icon(Icons.Rounded.Check, contentDescription = null, Modifier.size(18.dp)) }
        } else {
            null
        },
        colors = FilterChipDefaults.filterChipColors(
            containerColor = androidx.compose.ui.graphics.Color.Black.copy(alpha = 0.7f),
            labelColor = androidx.compose.ui.graphics.Color.White,
        ),
        modifier = Modifier.testTag("capture-request"),
    )
}

/**
 * Where the next photo will be saved, always visible: saving into the wrong box is the
 * costliest mistake at a shelf. Tapping it opens the place sheet without leaving the camera.
 */
@Composable
private fun CameraPlaceChip(placeName: String?, onClick: (() -> Unit)?) {
    val label = placeName ?: t("Choose a place")
    Surface(
        modifier = Modifier
            .testTag("camera-place-chip")
            .clip(MaterialTheme.shapes.extraLarge)
            .then(
                if (onClick != null) {
                    Modifier.clickable(
                        role = androidx.compose.ui.semantics.Role.Button,
                        onClick = onClick,
                    )
                } else {
                    Modifier
                },
            )
            .semantics(mergeDescendants = true) {
                contentDescription = if (placeName != null) {
                    t("Saving to {placeName}. Change place.", "placeName" to placeName.trimEnd('.'))
                } else {
                    t("No place chosen. Choose a place.")
                }
            },
        shape = MaterialTheme.shapes.extraLarge,
        color = androidx.compose.ui.graphics.Color.Black.copy(alpha = 0.7f),
        contentColor = androidx.compose.ui.graphics.Color.White,
    ) {
        Row(
            modifier = Modifier.padding(start = 12.dp, end = 8.dp, top = 8.dp, bottom = 8.dp),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(6.dp),
        ) {
            Icon(
                Icons.Rounded.LocationOn,
                contentDescription = null,
                modifier = Modifier.size(18.dp),
            )
            Text(
                label,
                style = MaterialTheme.typography.titleSmall,
                maxLines = 1,
                overflow = androidx.compose.ui.text.style.TextOverflow.Ellipsis,
                modifier = Modifier.widthIn(max = 260.dp),
            )
            if (onClick != null) {
                Icon(
                    Icons.Rounded.ArrowDropDown,
                    contentDescription = null,
                    modifier = Modifier.size(20.dp),
                )
            }
        }
    }
}

@Composable
private fun LandscapeCameraHelpDialog(contextualGuidance: String, onDismiss: () -> Unit) {
    AlertDialog(
        modifier = Modifier.testTag("camera-landscape-help"),
        onDismissRequest = onDismiss,
        title = { Text(t("Camera help")) },
        text = {
            Column(
                modifier = Modifier.verticalScroll(rememberScrollState()),
                verticalArrangement = Arrangement.spacedBy(8.dp),
            ) {
                if (contextualGuidance.isNotBlank()) Text(contextualGuidance)
                Text(
                    t(
                        "Take as many photos of one item as you like, then tap Next to save it and start the next one. Use the mic or a note for what the camera can't see.",
                    ),
                )
                Text(
                    t(
                        "Photo + voice takes a picture and starts recording at once: describe the item, then stop recording to save it.",
                    ),
                )
                Text(
                    t(
                        "The place at the top is where new items are saved. Tap it to change it, or scan a box label.",
                    ),
                )
                Text(t("Pinch to zoom. More holds capture settings and the rotation lock."))
            }
        },
        confirmButton = { TextButton(onClick = onDismiss) { Text(t("OK")) } },
    )
}

@Composable
private fun PortraitLiveCameraLayout(
    cameraContent: @Composable () -> Unit,
    topControls: @Composable (Boolean) -> Unit,
    sessionInfo: @Composable () -> Unit,
    outputRatio: CameraOutputRatio,
    bottomContent: (@Composable () -> Unit)?,
    leadingActions: (@Composable () -> Unit)? = null,
    trailingActions: (@Composable () -> Unit)? = null,
    primaryAction: @Composable () -> Unit,
) {
    BoxWithConstraints(
        modifier = Modifier
            .fillMaxSize()
            .testTag("camera-layout-portrait"),
    ) {
        val maxInfoHeight = maxHeight * 0.34f
        Column(Modifier.fillMaxSize()) {
            topControls(false)
            Box(
                modifier = Modifier
                    .fillMaxWidth()
                    .heightIn(max = maxInfoHeight)
                    .verticalScroll(rememberScrollState())
                    .padding(horizontal = 18.dp, vertical = 6.dp),
            ) {
                sessionInfo()
            }
            CameraPreviewFrame(
                outputRatio = outputRatio,
                cameraContent = cameraContent,
                modifier = Modifier
                    .weight(1f)
                    .fillMaxWidth(),
            )
            Surface(
                modifier = Modifier
                    .fillMaxWidth()
                    .navigationBarsPadding()
                    .testTag("camera-portrait-action-chrome"),
                color = androidx.compose.ui.graphics.Color.Black,
                contentColor = androidx.compose.ui.graphics.Color.White,
            ) {
                Box(
                    modifier = Modifier
                        .fillMaxWidth()
                        .padding(horizontal = 10.dp, vertical = 12.dp),
                    contentAlignment = Alignment.Center,
                ) {
                    Box(
                        modifier = Modifier
                            .fillMaxWidth()
                            .testTag("capture-evidence-actions-portrait"),
                        contentAlignment = Alignment.Center,
                    ) {
                        if (bottomContent != null) {
                            bottomContent()
                        } else {
                            Row(
                                modifier = Modifier.fillMaxWidth(),
                                verticalAlignment = Alignment.CenterVertically,
                                horizontalArrangement = Arrangement.spacedBy(8.dp),
                            ) {
                                Box(
                                    modifier = Modifier.weight(1f),
                                    contentAlignment = Alignment.CenterStart,
                                ) {
                                    leadingActions?.invoke()
                                }
                                primaryAction()
                                Box(
                                    modifier = Modifier.weight(1f),
                                    contentAlignment = Alignment.CenterEnd,
                                ) {
                                    trailingActions?.invoke()
                                }
                            }
                        }
                    }
                }
            }
        }
    }
}

@Composable
internal fun LandscapeLiveCameraLayout(
    cameraContent: @Composable () -> Unit,
    topControls: @Composable (Boolean) -> Unit,
    sessionInfo: @Composable () -> Unit,
    outputRatio: CameraOutputRatio,
    bottomContent: (@Composable () -> Unit)?,
    actionContent: (@Composable (Boolean) -> Unit)? = null,
    primaryAction: (@Composable () -> Unit)? = null,
) {
    BoxWithConstraints(
        modifier = Modifier
            .fillMaxSize()
            .safeDrawingPadding()
            .testTag("camera-layout-landscape"),
    ) {
        val density = LocalDensity.current
        val sideBarWidth = landscapeInfoRailWidth(
            maxWidth = maxWidth,
            maxHeight = maxHeight,
            outputRatio = outputRatio,
            density = density,
        )
        val maxInfoHeight = maxHeight * 0.34f
        if (sideBarWidth >= LandscapeMinimumInfoRailWidth) {
            Row(Modifier.fillMaxSize()) {
                Column(
                    modifier = Modifier
                        .width(sideBarWidth)
                        .fillMaxHeight()
                        .testTag("camera-landscape-rail")
                        .padding(horizontal = 8.dp, vertical = 4.dp),
                    horizontalAlignment = Alignment.CenterHorizontally,
                    verticalArrangement = Arrangement.spacedBy(4.dp),
                ) {
                    topControls(true)
                    Box(
                        modifier = Modifier
                            .weight(1f)
                            .fillMaxWidth()
                            .verticalScroll(rememberScrollState())
                            .testTag("camera-landscape-info-remainder"),
                    ) {
                        sessionInfo()
                    }
                }
                Column(
                    modifier = Modifier
                        .weight(1f)
                        .fillMaxHeight(),
                ) {
                    if (bottomContent == null) {
                        CameraPreviewFrame(
                            outputRatio = outputRatio,
                            cameraContent = cameraContent,
                            modifier = Modifier
                                .fillMaxSize(),
                        )
                    } else {
                        CameraPreviewFrame(
                            outputRatio = outputRatio,
                            cameraContent = cameraContent,
                            modifier = Modifier
                                .weight(1f)
                                .fillMaxWidth(),
                        )
                        Box(
                            modifier = Modifier
                                .fillMaxWidth()
                                .height(LandscapeSideShutterChromeHeight)
                                .testTag("camera-landscape-bottom-chrome"),
                            contentAlignment = Alignment.Center,
                        ) {
                            bottomContent()
                        }
                    }
                }
                Box(
                    modifier = Modifier
                        .width(LandscapeActionRailWidth)
                        .fillMaxHeight()
                        .testTag("camera-landscape-action-rail"),
                ) {
                    if (bottomContent == null) {
                        actionContent?.invoke(true)
                        Box(
                            modifier = Modifier
                                .fillMaxSize()
                                .padding(bottom = 8.dp)
                                .testTag("camera-landscape-shutter-slot"),
                            contentAlignment = Alignment.BottomCenter,
                        ) {
                            primaryAction?.invoke()
                        }
                    }
                }
            }
        } else {
            Column(Modifier.fillMaxSize()) {
                topControls(true)
                Box(
                    modifier = Modifier
                        .fillMaxWidth()
                        .heightIn(max = maxInfoHeight)
                        .verticalScroll(rememberScrollState())
                        .padding(horizontal = 18.dp, vertical = 6.dp),
                    contentAlignment = Alignment.TopCenter,
                ) {
                    sessionInfo()
                }
                CameraPreviewFrame(
                    outputRatio = outputRatio,
                    cameraContent = cameraContent,
                    modifier = Modifier
                        .weight(1f)
                        .fillMaxWidth(),
                )
                Box(
                    modifier = Modifier
                        .fillMaxWidth()
                        .height(LandscapeBottomChromeHeight)
                        .testTag("camera-landscape-action-rail"),
                ) {
                    if (bottomContent != null) {
                        Box(
                            modifier = Modifier
                                .fillMaxSize()
                                .padding(horizontal = 18.dp, vertical = 12.dp),
                            contentAlignment = Alignment.Center,
                        ) {
                            bottomContent()
                        }
                    } else {
                        actionContent?.invoke(false)
                        Box(
                            modifier = Modifier.fillMaxSize(),
                            contentAlignment = Alignment.Center,
                        ) {
                            primaryAction?.invoke()
                        }
                    }
                }
            }
        }
    }
}

@Composable
internal fun CameraPreviewFrame(
    outputRatio: CameraOutputRatio,
    cameraContent: @Composable () -> Unit,
    modifier: Modifier = Modifier,
) {
    BoxWithConstraints(
        modifier = modifier.testTag("camera-preview-stage"),
        contentAlignment = Alignment.Center,
    ) {
        val density = LocalDensity.current
        val widthPx = with(density) { maxWidth.roundToPx() }.coerceAtLeast(1)
        val heightPx = with(density) { maxHeight.roundToPx() }.coerceAtLeast(1)
        val previewBounds = outputRatio.centeredPreviewContainerBounds(widthPx, heightPx)
        val previewWidth = with(density) { previewBounds.width.toDp() }
        val previewHeight = with(density) { previewBounds.height.toDp() }
        Box(
            modifier = Modifier
                .width(previewWidth)
                .height(previewHeight)
                .testTag("camera-preview-bounds"),
        ) {
            cameraContent()
        }
    }
}

@Composable
private fun CapturedPhotoBackdrop() {
    Box(
        modifier = Modifier
            .fillMaxSize()
            .background(
                Brush.verticalGradient(
                    listOf(
                        androidx.compose.ui.graphics.Color(0xFF31253F),
                        androidx.compose.ui.graphics.Color(0xFF17131D),
                        androidx.compose.ui.graphics.Color.Black,
                    ),
                ),
            ),
        contentAlignment = Alignment.Center,
    ) {
        Column(
            horizontalAlignment = Alignment.CenterHorizontally,
            verticalArrangement = Arrangement.spacedBy(12.dp),
            modifier = Modifier.padding(28.dp),
        ) {
            Icon(Icons.Rounded.Check, contentDescription = null, modifier = Modifier.size(58.dp))
            Text(t("Photo captured"), style = MaterialTheme.typography.headlineMedium)
            Text(t("The live camera is paused while you add context."))
        }
    }
}
