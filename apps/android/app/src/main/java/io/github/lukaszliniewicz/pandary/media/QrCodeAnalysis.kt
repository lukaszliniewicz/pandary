package io.github.lukaszliniewicz.pandary.media

import android.util.Size
import androidx.camera.core.ImageAnalysis
import androidx.camera.core.ImageProxy
import androidx.core.content.ContextCompat
import java.util.concurrent.Executor
import java.util.concurrent.atomic.AtomicBoolean

/** Same text at most once per this long; a different text passes at once. */
internal const val QR_REDELIVERY_INTERVAL_MILLIS = 1_500L
private const val MAX_QR_TEXT_LENGTH = 8_192

/**
 * Remembers when each distinct text was last let through. Thread-safe, because analysis runs on
 * a background executor.
 */
internal class QrDeliveryThrottle(
    private val intervalMillis: Long = QR_REDELIVERY_INTERVAL_MILLIS,
    private val clock: () -> Long = { android.os.SystemClock.elapsedRealtime() },
) {
    private val lastDelivered = HashMap<String, Long>()

    @Synchronized
    fun shouldDeliver(text: String): Boolean {
        val now = clock()
        lastDelivered.entries.removeAll { (_, at) -> now - at >= intervalMillis || now < at }
        if (lastDelivered.containsKey(text)) return false
        lastDelivered[text] = now
        return true
    }

    @Synchronized
    fun reset() = lastDelivered.clear()
}

/**
 * Decodes QR codes, and book barcodes if asked to, from CameraX luminance frames and hands each throttled text to the main
 * thread. The luminance buffer is reused between frames; the analyzer is called from a single
 * background thread, and the callback is read afresh so it can be swapped without a rebind.
 */
internal class QrCodeAnalyzer(
    mainExecutor: Executor,
    private val closed: AtomicBoolean = AtomicBoolean(false),
    private val throttle: QrDeliveryThrottle = QrDeliveryThrottle(),
    barcodes: Boolean = false,
    private val onText: () -> ((String) -> Unit)?,
) : ImageAnalysis.Analyzer {
    private val main = mainExecutor
    private val decoder = CodeDecoder(barcodes)
    private var luminance = ByteArray(0)

    override fun analyze(image: ImageProxy) {
        try {
            if (closed.get() || onText() == null) return
            val text = decode(image) ?: return
            if (!throttle.shouldDeliver(text)) return
            main.execute {
                if (!closed.get()) onText()?.invoke(text)
            }
        } finally {
            image.close()
        }
    }

    private fun decode(image: ImageProxy): String? = try {
        val crop = image.copyLuminance() ?: return null
        decoder.decode(luminance, crop.width, crop.height)
            ?.takeIf { it.length <= MAX_QR_TEXT_LENGTH }
    } catch (_: Exception) {
        null
    }

    /** Copies only the visible crop of the Y plane into a buffer that is reused while the size holds. */
    private fun ImageProxy.copyLuminance(): Size? {
        val plane = planes.firstOrNull() ?: return null
        val crop = cropRect
        val left = crop.left.coerceIn(0, width)
        val top = crop.top.coerceIn(0, height)
        val cropWidth = (crop.right.coerceIn(0, width) - left)
        val cropHeight = (crop.bottom.coerceIn(0, height) - top)
        if (cropWidth <= 0 || cropHeight <= 0 || plane.pixelStride != 1) return null
        val needed = cropWidth * cropHeight
        if (luminance.size != needed) luminance = ByteArray(needed)
        val buffer = plane.buffer.duplicate()
        val rowStride = plane.rowStride
        val start = buffer.position()
        for (row in 0 until cropHeight) {
            val offset = start + (top + row) * rowStride + left
            if (offset + cropWidth > buffer.limit()) return null
            buffer.position(offset)
            buffer.get(luminance, row * cropWidth, cropWidth)
        }
        return Size(cropWidth, cropHeight)
    }
}

internal fun android.content.Context.mainExecutorCompat(): Executor =
    ContextCompat.getMainExecutor(this)
