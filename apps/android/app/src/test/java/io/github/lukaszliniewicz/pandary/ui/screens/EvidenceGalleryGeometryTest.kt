package io.github.lukaszliniewicz.pandary.ui.screens

import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.unit.IntSize
import org.junit.Assert.assertEquals
import org.junit.Test

class EvidenceGalleryGeometryTest {
    @Test
    fun fittedPortraitImageCannotPanThroughItsLetterbox() {
        val result = boundedEvidenceGalleryTransform(
            EvidenceGalleryTransform(1f, Offset(200f, -200f)),
            IntSize(100, 200),
            IntSize(600, 400),
        )
        assertEquals(EvidenceGalleryTransform(), result)
    }

    @Test
    fun portraitZoomBoundsUseTheImageInsteadOfTheViewport() {
        val result = boundedEvidenceGalleryTransform(
            EvidenceGalleryTransform(2f, Offset(500f, -900f)),
            IntSize(100, 200),
            IntSize(600, 400),
        )
        assertEquals(EvidenceGalleryTransform(2f, Offset(0f, -200f)), result)
    }

    @Test
    fun wideZoomAndRotationRecomputeBothBounds() {
        val image = IntSize(400, 100)
        val transform = EvidenceGalleryTransform(3f, Offset(900f, 900f))
        assertEquals(
            EvidenceGalleryTransform(3f, Offset(400f, 0f)),
            boundedEvidenceGalleryTransform(transform, image, IntSize(400, 600)),
        )
        assertEquals(
            EvidenceGalleryTransform(3f, Offset(600f, 25f)),
            boundedEvidenceGalleryTransform(transform, image, IntSize(600, 400)),
        )
    }

    @Test
    fun unloadedImageAndScaleLimitsCannotLeaveAnOffscreenOffset() {
        assertEquals(
            EvidenceGalleryTransform(4f),
            boundedEvidenceGalleryTransform(
                EvidenceGalleryTransform(8f, Offset(200f, 300f)),
                IntSize.Zero,
                IntSize(400, 600),
            ),
        )
        assertEquals(
            EvidenceGalleryTransform(),
            boundedEvidenceGalleryTransform(
                EvidenceGalleryTransform(0.2f, Offset(200f, 300f)),
                IntSize(400, 600),
                IntSize(400, 600),
            ),
        )
    }
}
