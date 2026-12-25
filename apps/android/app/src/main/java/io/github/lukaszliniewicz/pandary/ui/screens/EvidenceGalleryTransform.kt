package io.github.lukaszliniewicz.pandary.ui.screens

import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.unit.IntSize
import kotlin.math.min

internal data class EvidenceGalleryTransform(
    val scale: Float = 1f,
    val offset: Offset = Offset.Zero,
)

/** Bounds use the fitted image, not the surrounding letterbox. */
internal fun boundedEvidenceGalleryTransform(
    transform: EvidenceGalleryTransform,
    image: IntSize,
    viewport: IntSize,
): EvidenceGalleryTransform {
    val scale = transform.scale.coerceIn(1f, 4f)
    if (image.width <= 0 || image.height <= 0 || viewport.width <= 0 || viewport.height <= 0) {
        return EvidenceGalleryTransform(scale)
    }
    val fitted = min(
        viewport.width.toFloat() / image.width,
        viewport.height.toFloat() / image.height,
    )
    val maxX = ((image.width * fitted * scale - viewport.width) / 2f).coerceAtLeast(0f)
    val maxY = ((image.height * fitted * scale - viewport.height) / 2f).coerceAtLeast(0f)
    return EvidenceGalleryTransform(
        scale,
        Offset(
            if (maxX == 0f) 0f else transform.offset.x.coerceIn(-maxX, maxX),
            if (maxY == 0f) 0f else transform.offset.y.coerceIn(-maxY, maxY),
        ),
    )
}
