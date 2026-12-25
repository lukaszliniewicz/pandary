package io.github.lukaszliniewicz.pandary.media

import android.view.Surface

/**
 * Compatibility metadata for historical saved-photo shape requests.
 *
 * New capture sessions are non-bindably fixed to [FourThree]. [Square] and [Wide] remain only so
 * old persisted values and source-compatible callers can be decoded; they must never be exposed
 * as selectable camera contracts or passed through as newly bound CameraX output ratios.
 */
enum class CameraAspectRatio(
    val savedOutputRatio: CameraOutputRatio,
    internal val preferredCaptureSource: CameraCaptureSourceRatio,
) {
    FourThree(
        savedOutputRatio = CameraOutputRatio(width = 4, height = 3),
        preferredCaptureSource = CameraCaptureSourceRatio.FourThree,
    ),
    Square(
        savedOutputRatio = CameraOutputRatio(width = 1, height = 1),
        preferredCaptureSource = CameraCaptureSourceRatio.FourThree,
    ),
    Wide(
        savedOutputRatio = CameraOutputRatio(width = 16, height = 9),
        preferredCaptureSource = CameraCaptureSourceRatio.Wide,
    ),
}

/**
 * The current capture contract is deliberately fixed to 4:3 (3:4 in portrait).
 *
 * Keep accepting the legacy enum values at compatibility boundaries, but never let a new
 * capture session bind a square or wide output. The old values remain useful when reading
 * historical diagnostics and source-compatible callers migrate to the fixed contract.
 */
internal fun enforcedCaptureAspectRatio(
    @Suppress("UNUSED_PARAMETER") requested: CameraAspectRatio,
): CameraAspectRatio = CameraAspectRatio.FourThree

/** The only source-stream preferences CameraX can reliably negotiate for this app. */
internal enum class CameraCaptureSourceRatio {
    FourThree,
    Wide,
}

/** A camera-facing choice kept separate from CameraX constants for a stable UI-facing API. */
enum class CameraLensFacing {
    Back,
    Front,
}

/**
 * A positive output ratio and the centred crop it requires of a decoded source image.
 *
 * The shared CameraX `ViewPort` performs the actual crop. This geometry is deliberately kept
 * platform-free so the persisted-photo contract can be unit tested.
 */
data class CameraOutputRatio(val width: Int, val height: Int) {
    init {
        require(width > 0) { "Ratio width must be positive" }
        require(height > 0) { "Ratio height must be positive" }
    }

    internal fun centeredCropBounds(sourceWidth: Int, sourceHeight: Int): CameraCropBounds {
        require(sourceWidth > 0) { "Source width must be positive" }
        require(sourceHeight > 0) { "Source height must be positive" }

        val sourceIsWider = sourceWidth.toLong() * height > sourceHeight.toLong() * width
        return if (sourceIsWider) {
            val croppedWidth = (sourceHeight.toLong() * width / height).toInt()
            val left = (sourceWidth - croppedWidth) / 2
            CameraCropBounds(left, 0, left + croppedWidth, sourceHeight)
        } else {
            val croppedHeight = (sourceWidth.toLong() * height / width).toInt()
            val top = (sourceHeight - croppedHeight) / 2
            CameraCropBounds(0, top, sourceWidth, top + croppedHeight)
        }
    }
}

data class CameraCropBounds(val left: Int, val top: Int, val right: Int, val bottom: Int) {
    val width: Int
        get() = right - left

    val height: Int
        get() = bottom - top
}

/** A physical screen orientation, independent of which orientation is natural for a device. */
internal enum class CameraDisplayOrientation {
    Portrait,
    Landscape,
    ;

    fun opposite(): CameraDisplayOrientation = when (this) {
        Portrait -> Landscape
        Landscape -> Portrait
    }
}

/**
 * Derives a device's natural orientation from its current window orientation and display rotation.
 *
 * `ROTATION_0` is portrait on phones but landscape on many tablets and foldables, so it must not
 * be treated as a portrait synonym. The window tells us the current physical orientation and the
 * display rotation tells us whether it is rotated away from the device's natural orientation.
 */
internal fun naturalDisplayOrientation(
    windowOrientation: CameraDisplayOrientation,
    displayRotation: Int,
): CameraDisplayOrientation = when (displayRotation) {
    Surface.ROTATION_0,
    Surface.ROTATION_180,
    -> windowOrientation

    Surface.ROTATION_90,
    Surface.ROTATION_270,
    -> windowOrientation.opposite()

    else -> throw IllegalArgumentException("Display rotation must be a Surface rotation")
}

/**
 * Resolves the one oriented ratio passed to both CameraX's `ViewPort` and the live preview.
 *
 * CameraX rotates the caller's `ViewPort` ratio at 90°/270°. Passing the ratio in its intended
 * output orientation prevents a second implicit orientation crop. For example, a portrait 4:3
 * capture receives 3:4; a portrait wide capture receives 9:16.
 */
internal fun CameraAspectRatio.orientedOutputRatio(
    naturalOrientation: CameraDisplayOrientation,
    targetRotation: Int,
): CameraOutputRatio {
    val outputOrientation = when (targetRotation) {
        Surface.ROTATION_0,
        Surface.ROTATION_180,
        -> naturalOrientation

        Surface.ROTATION_90,
        Surface.ROTATION_270,
        -> naturalOrientation.opposite()

        else -> throw IllegalArgumentException("Target rotation must be a Surface rotation")
    }
    return if (savedOutputRatio.width == savedOutputRatio.height ||
        outputOrientation == CameraDisplayOrientation.Landscape
    ) {
        savedOutputRatio
    } else {
        CameraOutputRatio(
            width = savedOutputRatio.height,
            height = savedOutputRatio.width,
        )
    }
}

/**
 * The centred bounds for the live preview surface.
 *
 * The surface itself, rather than a full-screen overlay, has this exact shape. CameraX remains
 * responsible for the saved-output crop through its `ViewPort` and `ImageCapture` contracts.
 */
data class CameraPreviewContainerBounds(
    val left: Float,
    val top: Float,
    val right: Float,
    val bottom: Float,
) {
    init {
        require(left >= 0f && top >= 0f) { "Guide origin must be within the preview" }
        require(right > left && bottom > top) { "Guide bounds must have positive size" }
    }

    val width: Float
        get() = right - left

    val height: Float
        get() = bottom - top
}

/**
 * Fits this saved-output ratio inside the exact available viewport, centred on both axes.
 *
 * The caller passes the exact oriented ratio already bound into CameraX's `ViewPort` (for example
 * 3:4 for a portrait 4:3 capture). The caller supplies the rendered viewport size after its own
 * insets have been applied, so this pure geometry works for both orientations without making
 * sensor-FOV claims.
 */
fun CameraOutputRatio.centeredPreviewContainerBounds(
    previewWidth: Int,
    previewHeight: Int,
): CameraPreviewContainerBounds {
    require(previewWidth > 0) { "Preview width must be positive" }
    require(previewHeight > 0) { "Preview height must be positive" }

    val previewRatio = previewWidth.toFloat() / previewHeight.toFloat()
    val outputRatio = width.toFloat() / height.toFloat()
    val containerWidth: Float
    val containerHeight: Float
    if (previewRatio > outputRatio) {
        containerHeight = previewHeight.toFloat()
        containerWidth = containerHeight * outputRatio
    } else {
        containerWidth = previewWidth.toFloat()
        containerHeight = containerWidth / outputRatio
    }
    val left = (previewWidth - containerWidth) / 2f
    val top = (previewHeight - containerHeight) / 2f
    return CameraPreviewContainerBounds(
        left = left,
        top = top,
        right = left + containerWidth,
        bottom = top + containerHeight,
    )
}
