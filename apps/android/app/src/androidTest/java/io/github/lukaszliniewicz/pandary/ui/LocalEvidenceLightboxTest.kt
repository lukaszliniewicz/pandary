package io.github.lukaszliniewicz.pandary.ui

import android.graphics.Bitmap
import androidx.compose.runtime.mutableStateOf
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.toPixelMap
import androidx.compose.ui.input.key.Key
import androidx.compose.ui.semantics.SemanticsProperties
import androidx.compose.ui.test.SemanticsMatcher
import androidx.compose.ui.test.assert
import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.assertIsNotEnabled
import androidx.compose.ui.test.captureToImage
import androidx.compose.ui.test.doubleClick
import androidx.compose.ui.test.junit4.v2.createComposeRule
import androidx.compose.ui.test.onAllNodesWithTag
import androidx.compose.ui.test.onNodeWithTag
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import androidx.compose.ui.test.performKeyInput
import androidx.compose.ui.test.performTouchInput
import androidx.compose.ui.test.pressKey
import androidx.compose.ui.test.swipe
import androidx.compose.ui.test.swipeLeft
import androidx.test.platform.app.InstrumentationRegistry
import io.github.lukaszliniewicz.pandary.domain.CapturePhotoPreviewSource
import io.github.lukaszliniewicz.pandary.ui.screens.LocalEvidenceLightbox
import io.github.lukaszliniewicz.pandary.ui.theme.PandaryTheme
import java.io.File
import java.security.MessageDigest
import java.util.UUID
import kotlin.math.abs
import org.junit.After
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Rule
import org.junit.Test

class LocalEvidenceLightboxTest {
    @get:Rule val compose = createComposeRule()
    private val files = mutableListOf<File>()
    private lateinit var sources: List<CapturePhotoPreviewSource>
    private val appFiles get() = InstrumentationRegistry.getInstrumentation().targetContext.filesDir

    @Before
    fun prepareOwnedPhotos() {
        val directory = File(appFiles, "captures/photos").apply { mkdirs() }
        sources = (1..2).map { number ->
            val file = File(directory, "q35-gallery-${UUID.randomUUID()}.jpg")
            files += file
            val bitmap = Bitmap.createBitmap(256, 512, Bitmap.Config.ARGB_8888)
            for (y in 0 until bitmap.height) {
                val red = y * 255 / (bitmap.height - 1)
                for (x in 0 until bitmap.width) {
                    bitmap.setPixel(
                        x,
                        y,
                        (
                            0xff000000.toInt() or
                                (red shl 16) or
                                (number * 50)
                            ),
                    )
                }
            }
            file.outputStream().use { check(bitmap.compress(Bitmap.CompressFormat.JPEG, 95, it)) }
            bitmap.recycle()
            CapturePhotoPreviewSource(
                file.path,
                MessageDigest.getInstance("SHA-256").digest(file.readBytes()).joinToString("") {
                    "%02x".format(it)
                },
                file.length(),
            )
        }
    }

    @After
    fun removeOwnedPhotos() {
        files.forEach(File::delete)
    }

    @Test
    fun fittedSwipeAndArrowKeysNavigateWithoutWrapping() {
        showGallery()
        image().performTouchInput { swipeLeft() }
        compose.onNodeWithText("2 / 2").assertIsDisplayed()
        compose.onNodeWithTag("catalogue-evidence-lightbox-next").assertIsNotEnabled()
        compose.onNodeWithTag("catalogue-evidence-lightbox").performKeyInput {
            pressKey(Key.DirectionLeft)
        }
        compose.onNodeWithText("1 / 2").assertIsDisplayed()
        compose.onNodeWithTag("catalogue-evidence-lightbox-previous").assertIsNotEnabled()
    }

    @Test
    fun doubleTapEnablesPanAndFitRestoresTheImage() {
        showGallery()
        image().performTouchInput { doubleClick(center) }
        image().assert(
            SemanticsMatcher.expectValue(SemanticsProperties.StateDescription, "Zoom 250%"),
        )
        val before = centerRed()
        image().performTouchInput { swipe(center, center + Offset(0f, 300f)) }
        assertTrue(
            "The enlarged photo should move with the drag",
            abs(centerRed() - before) > 0.02f,
        )
        saveVisualEvidence(
            "gallery-zoomed-pan",
            compose.onNodeWithTag("catalogue-evidence-lightbox"),
        )
        compose.onNodeWithText("1 / 2").assertIsDisplayed()
        compose.onNodeWithTag("catalogue-evidence-lightbox-reset").performClick()
        image().assert(
            SemanticsMatcher.expectValue(SemanticsProperties.StateDescription, "Zoom 100%"),
        )
        saveVisualEvidence("gallery-fitted", compose.onNodeWithTag("catalogue-evidence-lightbox"))
    }

    @Test
    fun reorderingSourcesKeepsTheCurrentPhotoByIdentity() {
        val order = mutableStateOf(sources)
        compose.setContent { PandaryTheme { LocalEvidenceLightbox(order.value, 1, appFiles, {}) } }
        waitForImage()
        compose.onNodeWithText("2 / 2").assertIsDisplayed()
        compose.runOnIdle { order.value = sources.reversed() }
        compose.onNodeWithText("1 / 2").assertIsDisplayed()
    }

    private fun showGallery() {
        compose.setContent { PandaryTheme { LocalEvidenceLightbox(sources, 0, appFiles, {}) } }
        waitForImage()
    }

    private fun waitForImage() {
        compose.waitUntil(5_000) {
            compose.onAllNodesWithTag(
                "catalogue-evidence-lightbox-image",
            ).fetchSemanticsNodes().size ==
                1
        }
    }

    private fun image() = compose.onNodeWithTag("catalogue-evidence-lightbox-image")

    private fun centerRed(): Float {
        val pixels = image().captureToImage().toPixelMap()
        return pixels[pixels.width / 2, pixels.height / 2].red
    }
}
