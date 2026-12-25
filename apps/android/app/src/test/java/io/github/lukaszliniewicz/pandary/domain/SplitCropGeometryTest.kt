package io.github.lukaszliniewicz.pandary.domain

import io.github.lukaszliniewicz.pandary.media.ExifOrientationTransform
import java.math.BigDecimal
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class SplitCropGeometryTest {
    @Test
    fun exifFlipAndRotationCoversEveryExifInterfaceCombinationAndDimensionSwap() {
        val transforms = listOf(
            false to 0,
            true to 0,
            false to 90,
            true to 90,
            false to 180,
            true to 180,
            false to 270,
            true to 270,
        ).map { (flipped, degrees) -> ExifOrientationTransform.from(flipped, degrees) }

        assertEquals(8, transforms.distinct().size)
        assertEquals(
            listOf(false, false, true, true, false, false, true, true),
            transforms.map {
                it.swapsDimensions
            },
        )
        assertTrue(runCatching { ExifOrientationTransform.from(false, 45) }.isFailure)
    }

    @Test
    fun containedPaintedBoundsExcludeLetterboxForTallAndWideImages() {
        val tall = SplitCropGeometry.paintedBounds(400f, 300f, 100f, 300f)
        assertEquals(150f, tall.left)
        assertEquals(0f, tall.top)
        assertEquals(100f, tall.width)
        assertEquals(300f, tall.height)
        val wide = SplitCropGeometry.paintedBounds(400f, 300f, 400f, 100f)
        assertEquals(0f, wide.left)
        assertEquals(100f, wide.top)
        assertEquals(400f, wide.width)
        assertEquals(100f, wide.height)
        assertTrue(wide.contains(200f, 150f))
        assertFalse(wide.contains(200f, 99f))

        assertEquals(BigDecimal.ZERO, SplitCropGeometry.mapPointer(-99f, 999f, wide).x)
        assertEquals(BigDecimal.ONE, SplitCropGeometry.mapPointer(-99f, 999f, wide).y)
    }

    @Test
    fun canonicalRectRoundsToEightDecimalsAndKeepsNoExponentOrTrailingZeroDrift() {
        val rect = SplitCropGeometry.rect(
            BigDecimal("0.1000000004"),
            BigDecimal("0"),
            BigDecimal("0.5000000004"),
            BigDecimal("1"),
        )

        assertEquals("0.1", rect.x.toPlainString())
        assertEquals("0.5", rect.width.toPlainString())
        assertEquals("1", rect.height.toPlainString())
        assertTrue(SplitCropGeometry.contains(rect))
        assertFalse(SplitCropGeometry.contains(rect.copy(x = BigDecimal("0.10"))))
        assertFalse(
            SplitCropGeometry.containsPersisted(rect.copy(width = BigDecimal("0.000000001"))),
        )
        assertTrue(
            runCatching {
                SplitCropGeometry.rect(
                    BigDecimal.ZERO,
                    BigDecimal.ZERO,
                    BigDecimal("0.019"),
                    BigDecimal.ONE,
                )
            }.isFailure,
        )
    }

    @Test
    fun floatSliderEndpointClampsToTheExactDecimalBoundary() {
        val maximum = BigDecimal("0.98")
        val endpoint = SplitCropGeometry.sliderValue(0.98f, BigDecimal.ZERO, maximum)

        assertEquals(maximum, endpoint)
        assertTrue(
            SplitCropGeometry.contains(
                SplitCropGeometry.rect(
                    endpoint,
                    BigDecimal.ZERO,
                    BigDecimal("0.02"),
                    BigDecimal.ONE,
                ),
            ),
        )
    }

    @Test
    fun moveResizeAndPointerOwnershipStayBounded() {
        val initial = SplitCropGeometry.rect(
            BigDecimal("0.2"),
            BigDecimal("0.2"),
            BigDecimal("0.4"),
            BigDecimal("0.4"),
        )
        val moved = SplitCropGeometry.move(initial, BigDecimal("1"), BigDecimal("-1"))
        assertEquals("0.6", moved.x.toPlainString())
        assertEquals("0", moved.y.toPlainString())

        val interaction = SplitCropInteraction().begin(
            pointerId = 4L,
            rect = initial,
            point = CropPoint(BigDecimal("0.2"), BigDecimal("0.2")),
        )
        assertNull(interaction.update(5L, CropPoint(BigDecimal.ZERO, BigDecimal.ZERO)))
        val resized =
            requireNotNull(interaction.update(4L, CropPoint(BigDecimal.ZERO, BigDecimal.ZERO)))
        assertEquals("0", resized.x.toPlainString())
        assertEquals("0", resized.y.toPlainString())
        assertEquals("0.6", resized.width.toPlainString())
        assertEquals("0.6", resized.height.toPlainString())
        assertEquals(interaction, interaction.end(5L))
        assertEquals(null, interaction.end(4L).pointerId)
    }

    @Test
    fun fullImageEdgesAndCornersAcceptDirectTouchesNearPaintedBounds() {
        val bounds = SplitCropGeometry.paintedBounds(400f, 400f, 400f, 400f)
        val hitRadius = SplitCropGeometry.hitRadius(bounds, minimumTouchPixels = 32f)
        assertEquals(BigDecimal("0.08"), hitRadius.x.stripTrailingZeros())
        assertEquals(BigDecimal("0.08"), hitRadius.y.stripTrailingZeros())

        val full = SplitCropGeometry.fullImage()
        val cornerInteraction = SplitCropInteraction().begin(
            pointerId = 10L,
            rect = full,
            point = SplitCropGeometry.mapPointer(bounds.left - 8f, bounds.top - 8f, bounds),
            hitRadius = hitRadius,
        )
        assertEquals(SplitCropHandle.TopLeft, cornerInteraction.handle)
        val cornerCrop = requireNotNull(
            cornerInteraction.update(
                10L,
                SplitCropGeometry.mapPointer(80f, 80f, bounds),
            ),
        )
        assertEquals("0.8", cornerCrop.width.toPlainString())
        assertEquals("0.8", cornerCrop.height.toPlainString())

        val edgeInteraction = SplitCropInteraction().begin(
            pointerId = 11L,
            rect = full,
            point = SplitCropGeometry.mapPointer(
                bounds.left - 8f,
                bounds.top + bounds.height / 2f,
                bounds,
            ),
            hitRadius = hitRadius,
        )
        assertEquals(SplitCropHandle.Left, edgeInteraction.handle)
        val edgeCrop = requireNotNull(
            edgeInteraction.update(
                11L,
                SplitCropGeometry.mapPointer(80f, bounds.top + bounds.height / 2f, bounds),
            ),
        )
        assertEquals("0.8", edgeCrop.width.toPlainString())
    }
}
