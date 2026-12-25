package io.github.lukaszliniewicz.pandary.domain

import io.github.lukaszliniewicz.pandary.sync.NodeSplitCropRect
import io.github.lukaszliniewicz.pandary.sync.canonicalSplitCropDecimal
import java.math.BigDecimal
import java.math.RoundingMode

/**
 * Pure, normalized crop geometry shared by the touch surface and strict draft
 * validation.  Keeping it independent of Bitmap/Compose makes the orientation and
 * pointer rules deterministic in JVM tests.
 */
internal object SplitCropGeometry {
    val zero: BigDecimal = BigDecimal.ZERO
    val one: BigDecimal = BigDecimal.ONE
    val minimumSize: BigDecimal = BigDecimal("0.02")

    fun fullImage(): NodeSplitCropRect = rect(zero, zero, one, one, minimum = minimumSize)

    fun rect(
        x: BigDecimal,
        y: BigDecimal,
        width: BigDecimal,
        height: BigDecimal,
        minimum: BigDecimal = minimumSize,
    ): NodeSplitCropRect {
        val normalized = listOf(x, y, width, height).map(::canonicalCoordinate)
        val normalizedMinimum = canonicalCoordinate(minimum)
        require(normalizedMinimum >= zero && normalizedMinimum <= one) {
            "Crop minimum is invalid."
        }
        require(normalized[0] >= zero && normalized[1] >= zero) {
            "Crop origin is outside the image."
        }
        require(normalized[2] >= normalizedMinimum && normalized[3] >= normalizedMinimum) {
            "Crop must be at least ${(
                normalizedMinimum * BigDecimal(
                    100,
                )
                ).stripTrailingZeros().toPlainString()}% of the image."
        }
        require(normalized[0] + normalized[2] <= one && normalized[1] + normalized[3] <= one) {
            "Crop must stay inside the image."
        }
        return NodeSplitCropRect(
            x = normalized[0],
            y = normalized[1],
            width = normalized[2],
            height = normalized[3],
        )
    }

    /** Server/model geometry has no Android interaction minimum, but stays bounded. */
    fun persistedRect(
        x: BigDecimal,
        y: BigDecimal,
        width: BigDecimal,
        height: BigDecimal,
    ): NodeSplitCropRect = rect(x, y, width, height, minimum = BigDecimal("0.00000001"))

    fun contains(rect: NodeSplitCropRect): Boolean = runCatching {
        rect.requireExactCanonical(minimumSize)
    }.isSuccess

    fun containsPersisted(rect: NodeSplitCropRect): Boolean = runCatching {
        rect.requireExactCanonical(BigDecimal("0.00000001"))
    }.isSuccess

    fun clampPointer(value: Float): BigDecimal = canonicalCoordinate(
        BigDecimal.valueOf(value.toDouble().coerceIn(0.0, 1.0)),
    )

    /** Converts a lossy Compose Slider value without allowing Float drift past an exact endpoint. */
    fun sliderValue(value: Float, minimum: BigDecimal, maximum: BigDecimal): BigDecimal {
        require(minimum <= maximum && minimum >= zero && maximum <= one) {
            "Crop slider range is invalid."
        }
        return canonicalCoordinate(BigDecimal.valueOf(value.toDouble()).coerceIn(minimum, maximum))
    }

    fun move(rect: NodeSplitCropRect, deltaX: BigDecimal, deltaY: BigDecimal): NodeSplitCropRect {
        val width = rect.width
        val height = rect.height
        val x = (rect.x + deltaX).coerceIn(zero, one - width)
        val y = (rect.y + deltaY).coerceIn(zero, one - height)
        return rect(x, y, width, height)
    }

    fun resize(
        rect: NodeSplitCropRect,
        handle: SplitCropHandle,
        point: CropPoint,
    ): NodeSplitCropRect {
        if (handle == SplitCropHandle.Move) {
            return move(
                rect,
                point.x - rect.x,
                point.y - rect.y,
            )
        }
        var left = rect.x
        var top = rect.y
        var right = rect.x + rect.width
        var bottom = rect.y + rect.height
        when (handle) {
            SplitCropHandle.Left, SplitCropHandle.TopLeft, SplitCropHandle.BottomLeft -> {
                left = point.x.coerceIn(zero, right - minimumSize)
            }

            else -> Unit
        }
        when (handle) {
            SplitCropHandle.Right, SplitCropHandle.TopRight, SplitCropHandle.BottomRight -> {
                right = point.x.coerceIn(left + minimumSize, one)
            }

            else -> Unit
        }
        when (handle) {
            SplitCropHandle.Top, SplitCropHandle.TopLeft, SplitCropHandle.TopRight -> {
                top = point.y.coerceIn(zero, bottom - minimumSize)
            }

            else -> Unit
        }
        when (handle) {
            SplitCropHandle.Bottom, SplitCropHandle.BottomLeft, SplitCropHandle.BottomRight -> {
                bottom = point.y.coerceIn(top + minimumSize, one)
            }

            else -> Unit
        }
        return rect(left, top, right - left, bottom - top)
    }

    fun paintedBounds(
        containerWidth: Float,
        containerHeight: Float,
        imageWidth: Float,
        imageHeight: Float,
    ): CropPaintedBounds {
        require(
            containerWidth > 0f && containerHeight > 0f && imageWidth > 0f && imageHeight > 0f,
        ) {
            "Crop image dimensions are invalid."
        }
        val scale = minOf(containerWidth / imageWidth, containerHeight / imageHeight)
        val width = imageWidth * scale
        val height = imageHeight * scale
        return CropPaintedBounds(
            left = (containerWidth - width) / 2f,
            top = (containerHeight - height) / 2f,
            width = width,
            height = height,
        )
    }

    fun mapPointer(x: Float, y: Float, bounds: CropPaintedBounds): CropPoint = CropPoint(
        x = clampPointer((x - bounds.left) / bounds.width),
        y = clampPointer((y - bounds.top) / bounds.height),
    )

    fun hitHandle(
        rect: NodeSplitCropRect,
        point: CropPoint,
        radius: BigDecimal = BigDecimal("0.035"),
    ): SplitCropHandle = hitHandle(rect, point, CropHitRadius.uniform(radius))

    /**
     * Derives a normalized hit radius from the actual painted image pixels. The
     * normalized crop remains the persistence contract, while a physical minimum
     * keeps handles usable on dense displays and across image aspect ratios.
     */
    fun hitRadius(bounds: CropPaintedBounds, minimumTouchPixels: Float): CropHitRadius {
        require(minimumTouchPixels > 0f) { "Crop touch radius must be positive." }
        return CropHitRadius(
            x = normalizedTouchRadius(minimumTouchPixels, bounds.width),
            y = normalizedTouchRadius(minimumTouchPixels, bounds.height),
        )
    }

    private fun normalizedTouchRadius(minimumTouchPixels: Float, paintedPixels: Float): BigDecimal {
        val pixels = BigDecimal.valueOf(minimumTouchPixels.toDouble())
        val dimension = BigDecimal.valueOf(paintedPixels.toDouble())
        return pixels.divide(dimension, 8, RoundingMode.HALF_UP).min(BigDecimal("0.5"))
    }

    fun hitHandle(
        rect: NodeSplitCropRect,
        point: CropPoint,
        radius: CropHitRadius,
    ): SplitCropHandle {
        fun near(x: BigDecimal, y: BigDecimal): Boolean =
            (point.x - x).abs() <= radius.x && (point.y - y).abs() <= radius.y
        val left = rect.x
        val right = rect.x + rect.width
        val top = rect.y
        val bottom = rect.y + rect.height
        return when {
            near(left, top) -> SplitCropHandle.TopLeft
            near(right, top) -> SplitCropHandle.TopRight
            near(left, bottom) -> SplitCropHandle.BottomLeft
            near(right, bottom) -> SplitCropHandle.BottomRight
            (point.x - left).abs() <= radius.x && point.y in top..bottom -> SplitCropHandle.Left
            (point.x - right).abs() <= radius.x && point.y in top..bottom -> SplitCropHandle.Right
            (point.y - top).abs() <= radius.y && point.x in left..right -> SplitCropHandle.Top
            (point.y - bottom).abs() <= radius.y && point.x in left..right -> SplitCropHandle.Bottom
            point.x in left..right && point.y in top..bottom -> SplitCropHandle.Move
            else -> SplitCropHandle.None
        }
    }

    private fun canonicalCoordinate(value: BigDecimal): BigDecimal {
        require(value >= zero && value <= one) { "Crop coordinates must be between zero and one." }
        val rounded = value.setScale(8, RoundingMode.HALF_UP).stripTrailingZeros()
        val plain = if (rounded.signum() == 0) BigDecimal.ZERO else rounded
        plain.canonicalSplitCropDecimal()
        return plain
    }

    private fun NodeSplitCropRect.requireExactCanonical(minimum: BigDecimal) {
        listOf(x, y, width, height, minimum).forEach { value -> value.canonicalSplitCropDecimal() }
        val normalized = rect(x, y, width, height, minimum)
        require(
            normalized.x == x && normalized.y == y && normalized.width == width &&
                normalized.height == height,
        ) {
            "Crop coordinates must use canonical decimals."
        }
    }
}

internal data class CropPoint(val x: BigDecimal, val y: BigDecimal)

internal data class CropPaintedBounds(
    val left: Float,
    val top: Float,
    val width: Float,
    val height: Float,
) {
    fun contains(x: Float, y: Float, paddingX: Float = 0f, paddingY: Float = paddingX): Boolean =
        x in (left - paddingX)..(left + width + paddingX) &&
            y in (top - paddingY)..(top + height + paddingY)
}

internal data class CropHitRadius(val x: BigDecimal, val y: BigDecimal) {
    init {
        require(x >= BigDecimal.ZERO && y >= BigDecimal.ZERO) {
            "Crop touch radius must be non-negative."
        }
    }

    companion object {
        fun uniform(value: BigDecimal): CropHitRadius = CropHitRadius(value, value)
    }
}

internal enum class SplitCropHandle {
    None,
    Move,
    Left,
    Right,
    Top,
    Bottom,
    TopLeft,
    TopRight,
    BottomLeft,
    BottomRight,
}

/** Pointer IDs guard the crop against a second finger hijacking a drag. */
internal data class SplitCropInteraction(
    val pointerId: Long? = null,
    val handle: SplitCropHandle = SplitCropHandle.None,
    val initialRect: NodeSplitCropRect? = null,
    val initialPoint: CropPoint? = null,
) {
    fun begin(
        pointerId: Long,
        rect: NodeSplitCropRect,
        point: CropPoint,
        hitRadius: CropHitRadius = CropHitRadius.uniform(BigDecimal("0.035")),
    ): SplitCropInteraction {
        val handle = SplitCropGeometry.hitHandle(rect, point, hitRadius)
        return if (handle ==
            SplitCropHandle.None
        ) {
            this
        } else {
            SplitCropInteraction(pointerId, handle, rect, point)
        }
    }

    fun update(pointerId: Long, point: CropPoint): NodeSplitCropRect? {
        if (this.pointerId != pointerId) return null
        val original = initialRect ?: return null
        val start = initialPoint ?: return null
        return if (handle == SplitCropHandle.Move) {
            SplitCropGeometry.move(original, point.x - start.x, point.y - start.y)
        } else {
            SplitCropGeometry.resize(original, handle, point)
        }
    }

    fun end(pointerId: Long): SplitCropInteraction = if (this.pointerId == pointerId) {
        SplitCropInteraction()
    } else {
        this
    }
}
