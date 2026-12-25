package io.github.lukaszliniewicz.pandary.media

import android.content.Context
import android.content.res.Configuration
import android.hardware.camera2.CameraCharacteristics
import android.util.Log
import android.util.Rational
import android.util.Size
import android.view.OrientationEventListener
import android.view.Surface
import androidx.annotation.MainThread
import androidx.annotation.OptIn
import androidx.camera.camera2.interop.Camera2CameraInfo
import androidx.camera.camera2.interop.ExperimentalCamera2Interop
import androidx.camera.core.AspectRatio
import androidx.camera.core.Camera
import androidx.camera.core.CameraSelector
import androidx.camera.core.ImageAnalysis
import androidx.camera.core.ImageCapture
import androidx.camera.core.ImageCaptureException
import androidx.camera.core.Preview
import androidx.camera.core.ResolutionInfo
import androidx.camera.core.TorchState
import androidx.camera.core.UseCaseGroup
import androidx.camera.core.ViewPort
import androidx.camera.core.ZoomState
import androidx.camera.core.resolutionselector.AspectRatioStrategy
import androidx.camera.core.resolutionselector.ResolutionSelector
import androidx.camera.core.resolutionselector.ResolutionStrategy
import androidx.camera.lifecycle.ProcessCameraProvider
import androidx.camera.view.PreviewView
import androidx.compose.foundation.gestures.detectTransformGestures
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.aspectRatio
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.Button
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.platform.LocalConfiguration
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import androidx.compose.ui.viewinterop.AndroidView
import androidx.core.content.ContextCompat
import androidx.lifecycle.LifecycleOwner
import androidx.lifecycle.Observer
import androidx.lifecycle.compose.LocalLifecycleOwner
import com.google.common.util.concurrent.ListenableFuture
import io.github.lukaszliniewicz.pandary.text.t
import java.io.File
import java.util.concurrent.CancellationException
import java.util.concurrent.ExecutionException
import java.util.concurrent.ExecutorService
import java.util.concurrent.Executors
import java.util.concurrent.atomic.AtomicBoolean
import kotlin.coroutines.resume
import kotlinx.coroutines.CancellationException as CoroutineCancellationException
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.suspendCancellableCoroutine
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock

private const val CAMERA_LOG_TAG = "PandaryCamera"
private const val NOMINAL_ZOOM_RATIO = 1f
private const val QR_ANALYSIS_WIDTH = 1280
private const val QR_ANALYSIS_HEIGHT = 960

/** Content-free diagnostics captured from CameraX after each successful bind. */
data class CameraCaptureDiagnostics(
    val selectedAspectRatio: CameraAspectRatio = CameraAspectRatio.FourThree,
    val lensFacing: CameraLensFacing = CameraLensFacing.Back,
    val targetRotation: Int = Surface.ROTATION_0,
    /** The exact oriented ratio supplied to the bound ViewPort and PreviewView container. */
    val outputRatio: CameraOutputRatio = CameraOutputRatio(width = 3, height = 4),
    val preview: CameraUseCaseDiagnostics? = null,
    val imageCapture: CameraUseCaseDiagnostics? = null,
    val zoom: CameraZoomDiagnostics = CameraZoomDiagnostics(),
)

/** The negotiated buffer and crop geometry for one CameraX use case; never media content or a path. */
data class CameraUseCaseDiagnostics(
    val width: Int,
    val height: Int,
    val cropLeft: Int,
    val cropTop: Int,
    val cropRight: Int,
    val cropBottom: Int,
    val rotationDegrees: Int,
)

/** Current supported zoom bounds and ratio, suitable for both accessibility feedback and logging. */
data class CameraZoomDiagnostics(
    val available: Boolean = false,
    val minRatio: Float = NOMINAL_ZOOM_RATIO,
    val maxRatio: Float = NOMINAL_ZOOM_RATIO,
    val currentRatio: Float = NOMINAL_ZOOM_RATIO,
    val isApplying: Boolean = false,
    val statusMessage: String? = null,
)

/**
 * The user intent associated with the most recent CameraControl zoom request.
 *
 * CameraX completes zoom futures asynchronously. A generation makes a completion from a
 * temporarily disposed preview, ratio rebind, or superseded pinch harmless: only the latest
 * request may reconcile the visible state.
 */
internal data class CameraZoomRequestState(
    val generation: Long = 0L,
    val requestedRatio: Float = NOMINAL_ZOOM_RATIO,
    val isApplying: Boolean = false,
    val statusMessage: String? = null,
) {
    fun queue(requestedRatio: Float): CameraZoomRequestState = copy(
        generation = generation + 1L,
        requestedRatio = requestedRatio,
        isApplying = false,
        statusMessage = null,
    )

    fun begin(requestedRatio: Float): CameraZoomRequestState = copy(
        generation = generation + 1L,
        requestedRatio = requestedRatio,
        isApplying = true,
        statusMessage = null,
    )

    /** Makes any pending completion stale without discarding the user's requested zoom. */
    fun invalidate(): CameraZoomRequestState = copy(
        generation = generation + 1L,
        isApplying = false,
    )

    /** Reconciles an already-satisfied request without asking CameraX to perform a no-op. */
    fun settle(requestedRatio: Float): CameraZoomRequestState = copy(
        generation = generation + 1L,
        requestedRatio = requestedRatio,
        isApplying = false,
        statusMessage = null,
    )

    fun resolve(
        requestGeneration: Long,
        succeeded: Boolean,
        reconciledRatio: Float,
    ): CameraZoomRequestState = if (generation != requestGeneration) {
        this
    } else {
        copy(
            requestedRatio = if (succeeded) requestedRatio else reconciledRatio,
            isApplying = false,
            statusMessage = if (succeeded) null else ZOOM_FAILURE_STATUS,
        )
    }
}

private val ZOOM_FAILURE_STATUS: String
    get() = t("Camera zoom could not be changed.")

/** Clamps an explicit zoom request to CameraX's negotiated bounds. */
internal fun clampedCameraZoomRatio(
    requestedRatio: Float,
    minRatio: Float,
    maxRatio: Float,
): Float {
    require(minRatio.isFinite() && minRatio > 0f) { "Minimum zoom ratio must be positive" }
    require(maxRatio.isFinite() && maxRatio >= minRatio) {
        "Maximum zoom ratio must be at least minimum"
    }
    val requested = requestedRatio.takeIf { it.isFinite() && it > 0f } ?: NOMINAL_ZOOM_RATIO
    return requested.coerceIn(minRatio, maxRatio)
}

/** The nominal 1x setting, clamped for devices whose supported range does not include it. */
internal fun nominalCameraZoomRatio(minRatio: Float, maxRatio: Float): Float =
    clampedCameraZoomRatio(NOMINAL_ZOOM_RATIO, minRatio, maxRatio)

/** A Compose update with the same display rotation must not overwrite listener-driven rotation. */
internal fun shouldSeedCameraTargetRotation(
    previousDisplayRotation: Int?,
    observedDisplayRotation: Int,
): Boolean = previousDisplayRotation == null || previousDisplayRotation != observedDisplayRotation

/**
 * Seeds CameraX from the display rotation that exists before PreviewView is attached.
 *
 * This is deliberately separate from the orientation listener: a capture session can be composed
 * while the window is already in landscape, before the first sensor callback arrives.
 */
internal fun initialCameraTargetRotation(displayRotation: Int): Int = displayRotation

data class CameraTorchState(
    val available: Boolean = false,
    val enabled: Boolean = false,
    val busy: Boolean = false,
)

class CameraCaptureState internal constructor(private val context: Context) {
    private val mainExecutor = ContextCompat.getMainExecutor(context)
    private val mutableCameraFailed = MutableStateFlow(false)

    /** True while the camera could not be started, so the screen can say so and offer a retry. */
    val cameraFailed = mutableCameraFailed.asStateFlow()
    private val mutableTorchState = MutableStateFlow(CameraTorchState())
    val torchState = mutableTorchState.asStateFlow()
    private val mutableAspectRatio = MutableStateFlow(CameraAspectRatio.FourThree)
    val aspectRatio = mutableAspectRatio.asStateFlow()
    private val mutableLensFacing = MutableStateFlow(CameraLensFacing.Back)
    val lensFacing = mutableLensFacing.asStateFlow()
    private val mutableDiagnostics = MutableStateFlow(CameraCaptureDiagnostics())
    val diagnostics = mutableDiagnostics.asStateFlow()
    private val torchMutex = Mutex()
    private val torchObserver = Observer<Int> { value ->
        mutableTorchState.update { current ->
            current.copy(
                available = activeCamera?.cameraInfo?.hasFlashUnit() == true,
                enabled = value == TorchState.ON,
            )
        }
    }
    private val zoomObserver = Observer<ZoomState> { value ->
        mutableDiagnostics.update {
            it.copy(zoom = value.toDiagnostics().withRequestState(zoomRequestState))
        }
    }
    private var boundLifecycleOwner: LifecycleOwner? = null
    private var cameraProvider: ProcessCameraProvider? = null
    private var activeCamera: Camera? = null
    private var preview: Preview? = null
    private var imageCapture: ImageCapture? = null
    private var imageAnalysis: ImageAnalysis? = null
    private var previewView: PreviewView? = null

    @Volatile
    private var codeScanner: ((String) -> Unit)? = null
    private var analysisExecutor: ExecutorService? = null
    private var analyzerClosed = AtomicBoolean(false)
    private var rotationLocked = false
    private var lastSensorRotation: Int? = null
    private var targetRotation: Int = initialCameraTargetRotation(context.display.rotation)
    private var displayRotation: Int = context.display.rotation
    private var windowOrientation: CameraDisplayOrientation =
        context.resources.configuration.orientation
            .toCameraDisplayOrientation() ?: CameraDisplayOrientation.Portrait
    private var lastPreviewDisplayRotation: Int? = null
    private var requestedTorchEnabled = false
    private var zoomRequestState = CameraZoomRequestState()
    private var captureInProgress = false
    private var rebindAfterCapture = false
    private val orientationListener = object : OrientationEventListener(
        context.applicationContext,
    ) {
        override fun onOrientationChanged(orientation: Int) {
            if (orientation == ORIENTATION_UNKNOWN) return
            val rotation = orientation.toSurfaceRotation()
            lastSensorRotation = rotation
            if (!rotationLocked) setTargetRotation(rotation)
        }
    }

    init {
        requestCameraProvider()
    }

    private fun requestCameraProvider() {
        val future = ProcessCameraProvider.getInstance(context.applicationContext)
        future.addListener(
            {
                runCatching { future.get() }
                    .onSuccess { provider ->
                        cameraProvider = provider
                        rebindCamera()
                    }
                    .onFailure {
                        mutableCameraFailed.value = true
                        resetCameraState()
                    }
            },
            mainExecutor,
        )
    }

    suspend fun takePhoto(file: File): Result<File> = suspendCancellableCoroutine { continuation ->
        val capture = imageCapture
        if (capture == null) {
            val message = if (codeScanner != null && activeCamera != null) {
                t("Photos are paused while a label is being scanned.")
            } else {
                t("The camera is still starting. Please try again.")
            }
            continuation.resume(Result.failure(IllegalStateException(message)))
            return@suspendCancellableCoroutine
        }

        val outputAttempt = runCatching { CameraPhotoOutputAttempt.create(file) }
            .getOrElse { error ->
                continuation.resume(Result.failure(error))
                return@suspendCancellableCoroutine
            }
        continuation.invokeOnCancellation {
            outputAttempt.discard()
        }
        if (!continuation.isActive) {
            outputAttempt.discard()
            return@suspendCancellableCoroutine
        }
        val options = ImageCapture.OutputFileOptions.Builder(outputAttempt.temporary).build()
        captureInProgress = true
        try {
            capture.takePicture(
                options,
                mainExecutor,
                object : ImageCapture.OnImageSavedCallback {
                    override fun onImageSaved(outputFileResults: ImageCapture.OutputFileResults) {
                        finishPhotoCapture()
                        if (!continuation.isActive) {
                            outputAttempt.discard()
                            return
                        }

                        val promotion = outputAttempt.promote() ?: return
                        if (continuation.isActive) {
                            continuation.resume(promotion)
                        }
                    }

                    override fun onError(exception: ImageCaptureException) {
                        finishPhotoCapture()
                        outputAttempt.discard()
                        if (continuation.isActive) continuation.resume(Result.failure(exception))
                    }
                },
            )
        } catch (error: Throwable) {
            finishPhotoCapture()
            outputAttempt.discard()
            if (continuation.isActive) continuation.resume(Result.failure(error))
        }
    }

    suspend fun toggleTorch(): Result<Boolean> = setTorchEnabled(!mutableTorchState.value.enabled)

    suspend fun setTorchEnabled(enabled: Boolean): Result<Boolean> = torchMutex.withLock {
        val camera = activeCamera
        if (camera == null) {
            // Not bound yet (a fresh state after the screen was recreated): remember the request
            // and let the next bind apply it. The hardware torch is still turned off whenever the
            // preview leaves composition.
            requestedTorchEnabled = enabled
            mutableTorchState.update { it.copy(enabled = enabled) }
            return@withLock Result.success(enabled)
        }
        if (!camera.cameraInfo.hasFlashUnit()) {
            return@withLock Result.failure(
                IllegalStateException(t("This camera does not have a flash unit")),
            )
        }
        if (requestedTorchEnabled == enabled && mutableTorchState.value.enabled == enabled) {
            return@withLock Result.success(enabled)
        }

        mutableTorchState.update { it.copy(busy = true) }
        try {
            requestedTorchEnabled = enabled
            camera.cameraControl.enableTorch(enabled).await()
            mutableTorchState.update { it.copy(enabled = enabled) }
            Result.success(enabled)
        } catch (error: CoroutineCancellationException) {
            throw error
        } catch (error: Throwable) {
            Result.failure(error)
        } finally {
            mutableTorchState.update { it.copy(busy = false) }
        }
    }

    /**
     * Starts or stops decoding QR codes from the live preview. A non-null [onCode] binds an
     * analysis use case next to the preview and receives each distinct text on the main thread at
     * most once every 1.5 seconds; null removes the analysis and restores the plain capture
     * binding. Replacing one callback with another does not rebind the camera.
     *
     * Photographs stay available while scanning on cameras whose hardware level guarantees three
     * simultaneous streams; on LIMITED and LEGACY devices ImageCapture is unbound until scanning
     * stops, and [takePhoto] then fails with an explanatory message.
     */
    @MainThread
    fun setCodeScanner(onCode: ((String) -> Unit)?) {
        val wasScanning = codeScanner != null
        codeScanner = onCode
        if (wasScanning == (onCode != null)) return
        if (onCode == null) shutDownAnalysisExecutor()
        rebindCamera().onFailure {
            if (onCode != null) {
                // The camera could not host the analysis; fall back to plain capture.
                codeScanner = null
                shutDownAnalysisExecutor()
            }
            rebindCamera()
        }
    }

    /**
     * Freezes the CameraX target rotation at the current display rotation and ignores the
     * orientation sensor until unlocked, at which point the camera follows the sensor again.
     */
    @MainThread
    fun setRotationLocked(locked: Boolean) {
        if (rotationLocked == locked) return
        rotationLocked = locked
        if (locked) {
            setTargetRotation(currentDisplayRotation())
        } else {
            lastSensorRotation?.let(::setTargetRotation)
        }
    }

    /**
     * Selects the output contract and safely rebinds Preview plus ImageCapture when active.
     *
     * The camera contract is now fixed at 4:3. The parameter remains for source compatibility
     * with older callers, but square and wide requests are normalized before any bind occurs.
     */
    @Deprecated("Camera capture is fixed to 4:3; the requested ratio is ignored.")
    @MainThread
    fun setAspectRatio(aspectRatio: CameraAspectRatio) {
        val enforcedAspectRatio = enforcedCaptureAspectRatio(aspectRatio)
        if (mutableAspectRatio.value == enforcedAspectRatio) return
        mutableAspectRatio.value = enforcedAspectRatio
        rebindCamera().onFailure {
            rebindCamera()
        }
    }

    /** Retains lens switching now that this state owns the direct CameraX use cases. */
    @MainThread
    fun setLensFacing(lensFacing: CameraLensFacing) {
        if (mutableLensFacing.value == lensFacing) return
        val previous = mutableLensFacing.value
        val previousZoomRatio = zoomRequestState.requestedRatio
        mutableLensFacing.value = lensFacing
        // A physical lens can have a different zoom range and field of view. Do not carry a
        // telephoto request across that boundary; the new lens starts at its nominal 1x instead.
        queueZoomRatio(NOMINAL_ZOOM_RATIO)
        rebindCamera().onFailure {
            mutableLensFacing.value = previous
            queueZoomRatio(previousZoomRatio)
            rebindCamera()
        }
    }

    /** Applies a pinch-scaled request without ever letting preview layout invent a zoom level. */
    @MainThread
    fun zoomBy(scaleFactor: Float) {
        if (!scaleFactor.isFinite() || scaleFactor <= 0f) return
        setZoomRatio(mutableDiagnostics.value.zoom.currentRatio * scaleFactor)
    }

    /** Applies an explicit, clamped zoom request from pinch or an accessible camera control. */
    @MainThread
    fun setZoomRatio(requestedRatio: Float) {
        val requested = requestedRatio.takeIf { it.isFinite() && it > 0f } ?: NOMINAL_ZOOM_RATIO
        val camera = activeCamera
        if (camera == null) {
            queueZoomRatio(clampQueuedZoomRatio(requested))
        } else {
            applyRequestedZoom(camera, requested)
        }
    }

    /** Restores the nominal 1x zoom, within the active lens's supported range. */
    @MainThread
    fun resetZoomToNominal() {
        setZoomRatio(NOMINAL_ZOOM_RATIO)
    }

    /** Starts a deliberately new capture session at nominal zoom; rebinds do not call this. */
    @MainThread
    fun resetZoomForNewCaptureSession() {
        resetZoomToNominal()
    }

    @MainThread
    internal fun bindToLifecycle(lifecycleOwner: LifecycleOwner): Result<Unit> = runCatching {
        if (boundLifecycleOwner != null) removeTorchObserver()
        boundLifecycleOwner = lifecycleOwner
        orientationListener.enable()
        if (cameraProvider == null && mutableCameraFailed.value) {
            mutableCameraFailed.value = false
            requestCameraProvider()
        }
        rebindCamera().getOrThrow()
    }.onFailure {
        removeTorchObserver()
        detachUseCases()
        boundLifecycleOwner = null
        orientationListener.disable()
        shutDownAnalysisExecutor()
        resetCameraState()
    }

    @MainThread
    internal fun unbindFromLifecycle() {
        removeTorchObserver()
        boundLifecycleOwner = null
        orientationListener.disable()
        requestedTorchEnabled = false
        captureInProgress = false
        rebindAfterCapture = false
        runCatching { activeCamera?.cameraControl?.enableTorch(false) }
        detachUseCases()
        shutDownAnalysisExecutor()
        resetCameraState()
    }

    @MainThread
    internal fun attachPreviewView(view: PreviewView, configurationOrientation: Int) {
        val observedDisplayRotation = view.display?.rotation ?: displayRotation
        val observedWindowOrientation =
            configurationOrientation.toCameraDisplayOrientation() ?: windowOrientation
        val shouldSeedTargetRotation = shouldSeedCameraTargetRotation(
            previousDisplayRotation = lastPreviewDisplayRotation,
            observedDisplayRotation = observedDisplayRotation,
        )
        val windowOrientationChanged = windowOrientation != observedWindowOrientation
        previewView = view
        displayRotation = observedDisplayRotation
        windowOrientation = observedWindowOrientation
        lastPreviewDisplayRotation = observedDisplayRotation
        // Compose can run AndroidView.update repeatedly. Only the first attachment, or a genuine
        // display rotation change, may seed CameraX's target rotation; otherwise a locked-display
        // orientation listener decision would be overwritten by the unchanged display value.
        when {
            shouldSeedTargetRotation -> setTargetRotation(observedDisplayRotation)
            windowOrientationChanged -> rebindCamera()
        }
        preview?.setSurfaceProvider(view.surfaceProvider)
    }

    @MainThread
    internal fun detachPreviewView(view: PreviewView) {
        if (previewView === view) previewView = null
    }

    @MainThread
    private fun rebindCamera(): Result<Unit> {
        if (captureInProgress) {
            rebindAfterCapture = true
            return Result.success(Unit)
        }
        val lifecycleOwner = boundLifecycleOwner ?: return Result.success(Unit)
        val provider = cameraProvider ?: return Result.success(Unit)
        return runCatching {
            detachUseCases(provider)
            // Normalize at the final binding boundary as well as in the compatibility setter.
            // This keeps every new CameraX session at 4:3 even if state restoration or a future
            // caller introduces an old ratio value before rebind.
            val selectedAspectRatio = enforcedCaptureAspectRatio(mutableAspectRatio.value)
            mutableAspectRatio.value = selectedAspectRatio
            val outputRatio = selectedAspectRatio.orientedOutputRatio(
                naturalOrientation = naturalDisplayOrientation(windowOrientation, displayRotation),
                targetRotation = targetRotation,
            )
            val newPreview = Preview.Builder()
                .setResolutionSelector(selectedAspectRatio.previewResolutionSelector())
                .setTargetRotation(targetRotation)
                .build()
            val newImageCapture = ImageCapture.Builder()
                .setCaptureMode(ImageCapture.CAPTURE_MODE_MINIMIZE_LATENCY)
                // On the RMX2002 the previous rate-oriented shared selector negotiated
                // 2880x2160 although the main camera advertises a 4000x3000 4:3 still. Keep the
                // low-latency shutter mode, but ask CameraX for the highest compatible still
                // stream and let its normal fallback handle constrained devices.
                .setResolutionSelector(selectedAspectRatio.imageCaptureResolutionSelector())
                .setTargetRotation(targetRotation)
                .build()
            val cameraSelector = mutableLensFacing.value.toCameraSelector()
            val newAnalysis = if (codeScanner != null) buildCodeAnalysis() else null

            // The shared ViewPort below is the sole crop contract for Preview, ImageCapture and
            // analysis. It receives the ratio in the intended output orientation; a separate
            // ImageCapture crop configuration would apply a second crop after this shared one.
            fun group(withCapture: Boolean): UseCaseGroup = UseCaseGroup.Builder()
                .addUseCase(newPreview)
                .apply {
                    if (withCapture) addUseCase(newImageCapture)
                    newAnalysis?.let(::addUseCase)
                }
                .setViewPort(
                    ViewPort.Builder(
                        outputRatio.toAndroidRational(),
                        targetRotation,
                    ).setScaleType(ViewPort.FILL_CENTER).build(),
                ).build()
            // Preview + still capture + analysis is only guaranteed on FULL and LEVEL_3 hardware.
            // Elsewhere stills wait until scanning stops, rather than being silently downscaled.
            var captureBound = newAnalysis == null ||
                supportsCaptureWithAnalysis(provider, cameraSelector)
            val camera = try {
                provider.bindToLifecycle(lifecycleOwner, cameraSelector, group(captureBound))
            } catch (error: IllegalArgumentException) {
                if (newAnalysis == null || !captureBound) throw error
                captureBound = false
                provider.bindToLifecycle(lifecycleOwner, cameraSelector, group(false))
            }
            preview = newPreview
            imageCapture = newImageCapture.takeIf { captureBound }
            imageAnalysis = newAnalysis
            activeCamera = camera
            previewView?.let { view -> newPreview.setSurfaceProvider(view.surfaceProvider) }
            camera.cameraInfo.torchState.observe(lifecycleOwner, torchObserver)
            camera.cameraInfo.zoomState.observe(lifecycleOwner, zoomObserver)
            applyRequestedZoom(camera)
            mutableTorchState.update {
                CameraTorchState(
                    available = camera.cameraInfo.hasFlashUnit(),
                    enabled = camera.cameraInfo.torchState.value == TorchState.ON ||
                        (requestedTorchEnabled && camera.cameraInfo.hasFlashUnit()),
                    busy = false,
                )
            }
            if (requestedTorchEnabled) {
                if (camera.cameraInfo.hasFlashUnit()) {
                    camera.cameraControl.enableTorch(true)
                } else {
                    requestedTorchEnabled = false
                }
            }
            publishDiagnostics(
                preview = newPreview,
                capture = newImageCapture.takeIf { captureBound },
                camera = camera,
                outputRatio = outputRatio,
            )
            mutableCameraFailed.value = false
        }.onFailure {
            mutableCameraFailed.value = true
            resetCameraState()
        }
    }

    @MainThread
    private fun setTargetRotation(rotation: Int) {
        if (targetRotation == rotation) return
        targetRotation = rotation
        rebindCamera()
    }

    @MainThread
    private fun detachUseCases(provider: ProcessCameraProvider? = cameraProvider) {
        // A completion from the old camera must not overwrite the request restored by the next
        // binding. This intentionally preserves the requested ratio for Voice/Note detaches.
        zoomRequestState = zoomRequestState.invalidate()
        removeTorchObserver()
        removeZoomObserver()
        imageAnalysis?.clearAnalyzer()
        val useCases = listOfNotNull(preview, imageCapture, imageAnalysis).toTypedArray()
        if (provider != null && useCases.isNotEmpty()) provider.unbind(*useCases)
        activeCamera = null
        preview = null
        imageCapture = null
        imageAnalysis = null
    }

    private fun buildCodeAnalysis(): ImageAnalysis {
        val executor = analysisExecutor ?: Executors.newSingleThreadExecutor().also {
            analysisExecutor = it
            analyzerClosed = AtomicBoolean(false)
        }
        return ImageAnalysis.Builder()
            .setBackpressureStrategy(ImageAnalysis.STRATEGY_KEEP_ONLY_LATEST)
            .setResolutionSelector(
                ResolutionSelector.Builder()
                    .setAspectRatioStrategy(AspectRatioStrategy.RATIO_4_3_FALLBACK_AUTO_STRATEGY)
                    .setResolutionStrategy(
                        ResolutionStrategy(
                            Size(QR_ANALYSIS_WIDTH, QR_ANALYSIS_HEIGHT),
                            ResolutionStrategy.FALLBACK_RULE_CLOSEST_HIGHER_THEN_LOWER,
                        ),
                    ).build(),
            )
            .setTargetRotation(targetRotation)
            .build()
            .also { analysis ->
                analysis.setAnalyzer(
                    executor,
                    QrCodeAnalyzer(mainExecutor, analyzerClosed) { codeScanner },
                )
            }
    }

    @MainThread
    private fun shutDownAnalysisExecutor() {
        analyzerClosed.set(true)
        analysisExecutor?.shutdownNow()
        analysisExecutor = null
    }

    @OptIn(ExperimentalCamera2Interop::class)
    private fun supportsCaptureWithAnalysis(
        provider: ProcessCameraProvider,
        selector: CameraSelector,
    ): Boolean = runCatching {
        val info = provider.getCameraInfo(selector)
        val level = Camera2CameraInfo.from(info)
            .getCameraCharacteristic(CameraCharacteristics.INFO_SUPPORTED_HARDWARE_LEVEL)
        level == CameraCharacteristics.INFO_SUPPORTED_HARDWARE_LEVEL_FULL ||
            level == CameraCharacteristics.INFO_SUPPORTED_HARDWARE_LEVEL_3
    }.getOrDefault(false)

    private fun currentDisplayRotation(): Int =
        previewView?.display?.rotation ?: context.display.rotation

    private fun removeTorchObserver() {
        activeCamera?.cameraInfo?.torchState?.removeObserver(torchObserver)
    }

    private fun removeZoomObserver() {
        activeCamera?.cameraInfo?.zoomState?.removeObserver(zoomObserver)
    }

    private fun resetCameraState() {
        mutableTorchState.value = CameraTorchState()
        mutableDiagnostics.value = CameraCaptureDiagnostics(
            selectedAspectRatio = enforcedCaptureAspectRatio(mutableAspectRatio.value),
            lensFacing = mutableLensFacing.value,
            targetRotation = targetRotation,
            outputRatio = currentOrientedOutputRatio(),
            zoom = CameraZoomDiagnostics().withRequestState(zoomRequestState),
        )
    }

    @MainThread
    private fun finishPhotoCapture() {
        if (!captureInProgress) return
        captureInProgress = false
        if (rebindAfterCapture) {
            rebindAfterCapture = false
            rebindCamera()
        }
    }

    @MainThread
    private fun applyRequestedZoom(
        camera: Camera,
        requestedRatio: Float = zoomRequestState.requestedRatio,
    ) {
        val zoomState = camera.cameraInfo.zoomState.value
        if (zoomState == null) {
            queueZoomRatio(clampQueuedZoomRatio(requestedRatio))
            return
        }
        val ratio = clampedCameraZoomRatio(
            requestedRatio = requestedRatio,
            minRatio = zoomState.minZoomRatio,
            maxRatio = zoomState.maxZoomRatio,
        )
        if (kotlin.math.abs(zoomState.zoomRatio - ratio) <= 0.001f) {
            zoomRequestState = zoomRequestState.settle(ratio)
            publishZoomDiagnostics(zoomState.toDiagnostics())
            return
        }
        zoomRequestState = zoomRequestState.begin(ratio)
        val requestGeneration = zoomRequestState.generation
        publishZoomDiagnostics(zoomState.toDiagnostics())
        try {
            val request = camera.cameraControl.setZoomRatio(ratio)
            request.addListener(
                {
                    val error = runCatching { request.get() }.exceptionOrNull()
                    completeZoomRequest(
                        camera = camera,
                        requestGeneration = requestGeneration,
                        error = error,
                    )
                },
                mainExecutor,
            )
        } catch (error: Throwable) {
            completeZoomRequest(
                camera = camera,
                requestGeneration = requestGeneration,
                error = error,
            )
        }
    }

    @MainThread
    private fun completeZoomRequest(camera: Camera, requestGeneration: Long, error: Throwable?) {
        if (camera !== activeCamera || zoomRequestState.generation != requestGeneration) return
        val observedZoom = camera.cameraInfo.zoomState.value?.toDiagnostics()
            ?: mutableDiagnostics.value.zoom
        val reconciledRatio = if (observedZoom.available) {
            clampedCameraZoomRatio(
                requestedRatio = observedZoom.currentRatio,
                minRatio = observedZoom.minRatio,
                maxRatio = observedZoom.maxRatio,
            )
        } else {
            zoomRequestState.requestedRatio
        }
        zoomRequestState = zoomRequestState.resolve(
            requestGeneration = requestGeneration,
            succeeded = error == null,
            reconciledRatio = reconciledRatio,
        )
        publishZoomDiagnostics(observedZoom)
        if (error != null) {
            Log.w(
                CAMERA_LOG_TAG,
                "zoom request failed; reconciled with CameraX zoom state",
                error,
            )
        }
    }

    @MainThread
    private fun queueZoomRatio(requestedRatio: Float) {
        zoomRequestState = zoomRequestState.queue(requestedRatio)
        publishZoomDiagnostics(mutableDiagnostics.value.zoom)
    }

    private fun clampQueuedZoomRatio(requestedRatio: Float): Float {
        val zoom = mutableDiagnostics.value.zoom
        return if (zoom.available) {
            clampedCameraZoomRatio(requestedRatio, zoom.minRatio, zoom.maxRatio)
        } else {
            requestedRatio.takeIf { it.isFinite() && it > 0f } ?: NOMINAL_ZOOM_RATIO
        }
    }

    private fun publishZoomDiagnostics(zoom: CameraZoomDiagnostics) {
        mutableDiagnostics.update {
            it.copy(zoom = zoom.withRequestState(zoomRequestState))
        }
    }

    @MainThread
    private fun currentOrientedOutputRatio(): CameraOutputRatio =
        enforcedCaptureAspectRatio(mutableAspectRatio.value).orientedOutputRatio(
            naturalOrientation = naturalDisplayOrientation(windowOrientation, displayRotation),
            targetRotation = targetRotation,
        )

    @MainThread
    private fun publishDiagnostics(
        preview: Preview,
        capture: ImageCapture?,
        camera: Camera,
        outputRatio: CameraOutputRatio,
    ) {
        val currentZoom = (
            camera.cameraInfo.zoomState.value?.toDiagnostics()
                ?: mutableDiagnostics.value.zoom
            ).withRequestState(zoomRequestState)
        val snapshot = CameraCaptureDiagnostics(
            selectedAspectRatio = enforcedCaptureAspectRatio(mutableAspectRatio.value),
            lensFacing = mutableLensFacing.value,
            targetRotation = targetRotation,
            outputRatio = outputRatio,
            preview = preview.resolutionInfo.toDiagnostics(),
            imageCapture = capture?.resolutionInfo?.toDiagnostics(),
            zoom = currentZoom,
        )
        mutableDiagnostics.value = snapshot
        Log.d(
            CAMERA_LOG_TAG,
            "bound ratio=${snapshot.selectedAspectRatio} lens=${snapshot.lensFacing} " +
                "targetRotation=${snapshot.targetRotation} outputRatio=${snapshot.outputRatio} " +
                "preview=${snapshot.preview} " +
                "imageCapture=${snapshot.imageCapture} zoom=${snapshot.zoom}",
        )
    }

    private suspend fun ListenableFuture<Void>.await(): Unit =
        suspendCancellableCoroutine { continuation ->
            continuation.invokeOnCancellation { cancel(true) }
            addListener(
                {
                    if (!continuation.isActive) return@addListener
                    try {
                        get()
                        continuation.resume(Unit)
                    } catch (error: ExecutionException) {
                        continuation.resumeWith(Result.failure(error.cause ?: error))
                    } catch (error: CancellationException) {
                        continuation.cancel(error)
                    } catch (error: Throwable) {
                        continuation.resumeWith(Result.failure(error))
                    }
                },
                ContextCompat.getMainExecutor(context),
            )
        }
}

private fun CameraAspectRatio.previewResolutionSelector(): ResolutionSelector =
    ResolutionSelector.Builder()
        .setAspectRatioStrategy(
            when (preferredCaptureSource) {
                CameraCaptureSourceRatio.FourThree -> {
                    AspectRatioStrategy.RATIO_4_3_FALLBACK_AUTO_STRATEGY
                }

                CameraCaptureSourceRatio.Wide ->
                    AspectRatioStrategy.RATIO_16_9_FALLBACK_AUTO_STRATEGY
            },
        ).build()

/**
 * Stills prefer the highest stream compatible with the selected saved ratio. CameraX retains its
 * aspect-ratio fallback and resolves any device-specific concurrent-use-case constraints.
 */
internal fun CameraAspectRatio.imageCaptureResolutionSelector(): ResolutionSelector =
    ResolutionSelector.Builder()
        .setAspectRatioStrategy(
            when (preferredCaptureSource) {
                CameraCaptureSourceRatio.FourThree -> {
                    AspectRatioStrategy.RATIO_4_3_FALLBACK_AUTO_STRATEGY
                }

                CameraCaptureSourceRatio.Wide ->
                    AspectRatioStrategy.RATIO_16_9_FALLBACK_AUTO_STRATEGY
            },
        )
        .setAllowedResolutionMode(ResolutionSelector.PREFER_HIGHER_RESOLUTION_OVER_CAPTURE_RATE)
        .build()

private fun CameraOutputRatio.toAndroidRational(): Rational = Rational(width, height)

private fun CameraLensFacing.toCameraSelector(): CameraSelector = when (this) {
    CameraLensFacing.Back -> CameraSelector.DEFAULT_BACK_CAMERA
    CameraLensFacing.Front -> CameraSelector.DEFAULT_FRONT_CAMERA
}

private fun Int.toSurfaceRotation(): Int = when {
    this in 45..134 -> Surface.ROTATION_270
    this in 135..224 -> Surface.ROTATION_180
    this in 225..314 -> Surface.ROTATION_90
    else -> Surface.ROTATION_0
}

private fun Int.toCameraDisplayOrientation(): CameraDisplayOrientation? = when (this) {
    Configuration.ORIENTATION_PORTRAIT -> CameraDisplayOrientation.Portrait
    Configuration.ORIENTATION_LANDSCAPE -> CameraDisplayOrientation.Landscape
    else -> null
}

private fun ResolutionInfo?.toDiagnostics(): CameraUseCaseDiagnostics? = this?.let { info ->
    CameraUseCaseDiagnostics(
        width = info.resolution.width,
        height = info.resolution.height,
        cropLeft = info.cropRect.left,
        cropTop = info.cropRect.top,
        cropRight = info.cropRect.right,
        cropBottom = info.cropRect.bottom,
        rotationDegrees = info.rotationDegrees,
    )
}

private fun ZoomState.toDiagnostics(): CameraZoomDiagnostics = CameraZoomDiagnostics(
    available = true,
    minRatio = minZoomRatio,
    maxRatio = maxZoomRatio,
    currentRatio = zoomRatio,
)

private fun CameraZoomDiagnostics.withRequestState(
    request: CameraZoomRequestState,
): CameraZoomDiagnostics = copy(
    isApplying = request.isApplying,
    statusMessage = request.statusMessage,
)

@Composable
fun rememberCameraCaptureState(): CameraCaptureState {
    val context = LocalContext.current
    return remember(context) { CameraCaptureState(context) }
}

@Composable
fun PandaryCameraPreview(state: CameraCaptureState, modifier: Modifier = Modifier) {
    val lifecycleOwner = LocalLifecycleOwner.current
    val configuration = LocalConfiguration.current
    val diagnostics by state.diagnostics.collectAsState()
    val cameraFailed by state.cameraFailed.collectAsState()
    var bindAttempt by remember(state) { mutableIntStateOf(0) }
    DisposableEffect(state, lifecycleOwner, bindAttempt) {
        state.bindToLifecycle(lifecycleOwner)
        onDispose { state.unbindFromLifecycle() }
    }
    BoxWithConstraints(
        modifier = modifier,
        contentAlignment = Alignment.Center,
    ) {
        val previewModifier = if (constraints.maxWidth > 0 && constraints.maxHeight > 0) {
            val previewBounds = diagnostics.outputRatio.centeredPreviewContainerBounds(
                previewWidth = constraints.maxWidth,
                previewHeight = constraints.maxHeight,
            )
            val displayRatio = previewBounds.width / previewBounds.height
            if (previewBounds.width < constraints.maxWidth) {
                Modifier.fillMaxHeight().aspectRatio(displayRatio)
            } else {
                Modifier.fillMaxWidth().aspectRatio(displayRatio)
            }
        } else {
            Modifier.fillMaxSize()
        }
        Box(
            modifier = previewModifier
                .testTag("camera-live-preview")
                .pointerInput(
                    state,
                    diagnostics.outputRatio,
                ) {
                    detectTransformGestures { _, _, zoomChange, _ -> state.zoomBy(zoomChange) }
                },
        ) {
            AndroidView(
                factory = { context ->
                    PreviewView(context).apply {
                        implementationMode = PreviewView.ImplementationMode.COMPATIBLE
                        // The surface itself matches CameraX's ViewPort. FILL_CENTER is now
                        // WYSIWYG, rather than a second crop across the whole phone.
                        scaleType = PreviewView.ScaleType.FILL_CENTER
                        state.attachPreviewView(this, configuration.orientation)
                    }
                },
                update = { view -> state.attachPreviewView(view, configuration.orientation) },
                onRelease = state::detachPreviewView,
                modifier = Modifier.fillMaxSize(),
            )
        }
        if (cameraFailed) CameraFailedMessage(onRetry = { bindAttempt += 1 })
    }
}

@Composable
internal fun CameraFailedMessage(onRetry: () -> Unit, modifier: Modifier = Modifier) {
    Column(
        modifier = modifier.padding(28.dp).testTag("camera-failed"),
        horizontalAlignment = Alignment.CenterHorizontally,
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        Text(
            t("The camera could not start. Another app may be using it."),
            color = Color.White,
            textAlign = TextAlign.Center,
            style = MaterialTheme.typography.bodyLarge,
        )
        Button(onClick = onRetry) { Text(t("Try again")) }
    }
}
