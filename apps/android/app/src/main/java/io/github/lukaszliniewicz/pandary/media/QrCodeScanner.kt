package io.github.lukaszliniewicz.pandary.media

import android.content.Context
import androidx.camera.core.ImageAnalysis
import androidx.camera.view.CameraController
import androidx.camera.view.LifecycleCameraController
import androidx.camera.view.PreviewView
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.viewinterop.AndroidView
import androidx.lifecycle.LifecycleOwner
import androidx.lifecycle.compose.LocalLifecycleOwner
import java.util.concurrent.ExecutorService
import java.util.concurrent.Executors
import java.util.concurrent.atomic.AtomicBoolean

private class QrCodeScannerSession(
    context: Context,
    barcodes: Boolean,
    onCode: () -> ((String) -> Unit)?,
) {
    private val closed = AtomicBoolean(false)
    private val analyzerExecutor: ExecutorService = Executors.newSingleThreadExecutor()
    val controller = LifecycleCameraController(context).apply {
        // Preview is always provided by CameraController; opt into analysis only.
        setEnabledUseCases(CameraController.IMAGE_ANALYSIS)
        setImageAnalysisBackpressureStrategy(ImageAnalysis.STRATEGY_KEEP_ONLY_LATEST)
        setImageAnalysisAnalyzer(
            analyzerExecutor,
            QrCodeAnalyzer(
                context.mainExecutorCompat(),
                closed,
                barcodes = barcodes,
                onText = onCode,
            ),
        )
    }

    fun bindToLifecycle(lifecycleOwner: LifecycleOwner): Result<Unit> = runCatching {
        controller.bindToLifecycle(lifecycleOwner)
    }

    fun close() {
        if (!closed.compareAndSet(false, true)) return
        controller.clearImageAnalysisAnalyzer()
        controller.unbind()
        analyzerExecutor.shutdownNow()
    }
}

/**
 * A rear-camera preview that fills [modifier] and reports each decoded QR text, and with
 * [barcodes] each EAN-13 number, on the main thread, the same text at most once per 1.5 seconds. It has no chrome and releases the camera and its
 * analysis thread when it leaves composition. [onUnavailable] fires if the camera cannot bind.
 */
@Composable
fun QrCodeScanner(
    onCode: (String) -> Unit,
    modifier: Modifier = Modifier,
    onUnavailable: () -> Unit = {},
    barcodes: Boolean = false,
) {
    val context = LocalContext.current
    val lifecycleOwner = LocalLifecycleOwner.current
    val latestOnCode by rememberUpdatedState(onCode)
    val latestOnUnavailable by rememberUpdatedState(onUnavailable)
    val scanner = remember(context, lifecycleOwner, barcodes) {
        QrCodeScannerSession(context, barcodes) { latestOnCode }
    }

    DisposableEffect(scanner, lifecycleOwner) {
        scanner.bindToLifecycle(lifecycleOwner).onFailure { latestOnUnavailable() }
        onDispose { scanner.close() }
    }
    Box(modifier = modifier) {
        AndroidView(
            factory = { viewContext ->
                PreviewView(viewContext).apply {
                    controller = scanner.controller
                    implementationMode = PreviewView.ImplementationMode.COMPATIBLE
                    scaleType = PreviewView.ScaleType.FILL_CENTER
                }
            },
            modifier = Modifier.fillMaxSize(),
        )
    }
}
