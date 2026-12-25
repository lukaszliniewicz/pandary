package io.github.lukaszliniewicz.pandary.ui

import android.content.Context
import android.graphics.Bitmap
import android.graphics.Color
import androidx.compose.foundation.layout.widthIn
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.asAndroidBitmap
import androidx.compose.ui.semantics.SemanticsProperties
import androidx.compose.ui.test.SemanticsMatcher
import androidx.compose.ui.test.assert
import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.assertIsNotEnabled
import androidx.compose.ui.test.captureToImage
import androidx.compose.ui.test.hasTestTag
import androidx.compose.ui.test.junit4.v2.createComposeRule
import androidx.compose.ui.test.onAllNodesWithTag
import androidx.compose.ui.test.onNodeWithTag
import androidx.compose.ui.test.performClick
import androidx.compose.ui.test.performScrollTo
import androidx.compose.ui.test.performScrollToNode
import androidx.compose.ui.test.performTouchInput
import androidx.compose.ui.unit.dp
import androidx.test.core.app.ApplicationProvider
import io.github.lukaszliniewicz.pandary.domain.ManualSplitMode
import io.github.lukaszliniewicz.pandary.domain.SplitCropGeometry
import io.github.lukaszliniewicz.pandary.domain.SplitDraft
import io.github.lukaszliniewicz.pandary.domain.SplitDraftEvidenceImage
import io.github.lukaszliniewicz.pandary.domain.SplitDraftPart
import io.github.lukaszliniewicz.pandary.domain.SplitDraftSource
import io.github.lukaszliniewicz.pandary.sync.NORMALIZED_ORIENTATION_V1
import io.github.lukaszliniewicz.pandary.sync.NodeSplitCrop
import io.github.lukaszliniewicz.pandary.sync.NodeSplitCropRect
import io.github.lukaszliniewicz.pandary.ui.screens.SplitEditorScreen
import io.github.lukaszliniewicz.pandary.ui.theme.PandaryTheme
import java.io.File
import java.math.BigDecimal
import java.security.MessageDigest
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test

class SplitEditorTest {
    @get:Rule
    val compose = createComposeRule()

    @Test
    fun editorAddsRemovesAndChangesModesWithoutChangingExistingPartIds() {
        val initial = draft(quantity = 5)
        var current = initial
        compose.setContent {
            var editable by remember { mutableStateOf(initial) }
            current = editable
            PandaryTheme {
                SplitEditorScreen(
                    draft = editable,
                    onDraftChange = { editable = it },
                    onCancel = {},
                    onSave = {},
                    allocatePartId = { id(3) },
                    saving = false,
                )
            }
        }

        scrollEditorTo("split-editor-add-part")
        compose.onNodeWithTag("split-editor-add-part").performClick()
        compose.runOnIdle {
            assertEquals(3, current.parts.size)
            assertEquals(
                initial.parts.map(SplitDraftPart::id),
                current.parts.take(2).map(SplitDraftPart::id),
            )
        }
        scrollEditorTo("split-editor-remove-${id(3)}")
        compose.onNodeWithTag("split-editor-remove-${id(3)}").performClick()
        scrollEditorTo("split-editor-mode-CreateDistinctItems")
        compose.onNodeWithTag("split-editor-mode-CreateDistinctItems").performClick()
        compose.runOnIdle {
            assertEquals(ManualSplitMode.CreateDistinctItems, current.mode)
            assertEquals(listOf("", ""), current.parts.map(SplitDraftPart::quantityText))
        }
    }

    @Test
    fun remoteOnlyEvidenceCanBeSelectedWithoutPretendingItWasDownloaded() {
        val initial = draft(quantity = null)
        var current = initial
        compose.setContent {
            var editable by remember { mutableStateOf(initial) }
            current = editable
            PandaryTheme {
                SplitEditorScreen(
                    draft = editable,
                    onDraftChange = { editable = it },
                    onCancel = {},
                    onSave = {},
                    allocatePartId = { id(3) },
                    saving = false,
                )
            }
        }

        scrollEditorTo("split-editor-representative-${id(1)}-0")
        compose.onNodeWithTag("split-editor-representative-${id(1)}-0").assertIsDisplayed()
            .performClick()
        compose.runOnIdle {
            assertEquals(id(50), current.parts.first().representativeMediaId)
        }
    }

    @Test
    fun localOnlyCropCanReviewApplyAndRepresentativeSelectionClearsItInNarrowLayout() {
        val context = ApplicationProvider.getApplicationContext<Context>()
        val photo = File(
            context.filesDir,
            "captures/photos/editor-${System.nanoTime()}.jpg",
        ).apply {
            parentFile?.mkdirs()
            val bitmap = brightPatternBitmap()
            try {
                outputStream().use { output ->
                    bitmap.compress(Bitmap.CompressFormat.JPEG, 90, output)
                }
            } finally {
                bitmap.recycle()
            }
        }
        try {
            val mediaId = id(50)
            val initial = draft(quantity = null).copy(
                source = draft(quantity = null).source.copy(
                    evidenceImages = listOf(
                        SplitDraftEvidenceImage(
                            mediaId = mediaId,
                            label = "image/jpeg · evidence 1",
                            localPath = photo.absolutePath,
                            localUploadId = id(60),
                            localSha256 = sha256(photo.readBytes()),
                            localByteSize = photo.length(),
                        ),
                    ),
                ),
            ).copy(
                parts = draft(quantity = null).parts.mapIndexed { index, part ->
                    if (index == 0) part.copy(suggestedCrop = crop(mediaId)) else part
                },
            )
            var current = initial
            compose.setContent {
                var editable by remember { mutableStateOf(initial) }
                current = editable
                PandaryTheme {
                    SplitEditorScreen(
                        draft = editable,
                        onDraftChange = { editable = it },
                        onCancel = {},
                        onSave = {},
                        allocatePartId = { id(3) },
                        saving = false,
                        modifier = androidx.compose.ui.Modifier.widthIn(max = 270.dp),
                    )
                }
            }

            scrollEditorTo("split-editor-crop-suggestion-${id(1)}")
            compose.onNodeWithTag("split-editor-crop-suggestion-${id(1)}").assertIsDisplayed()
            scrollEditorTo("split-editor-crop-${id(1)}-0")
            compose.onNodeWithTag("split-editor-crop-${id(1)}-0").assertIsDisplayed().performClick()
            compose.waitUntil(5_000) {
                compose.onAllNodesWithTag("split-crop-apply").fetchSemanticsNodes().isNotEmpty()
            }
            compose.onNodeWithTag("split-crop-canvas").performTouchInput {
                val painted = SplitCropGeometry.paintedBounds(
                    containerWidth = width.toFloat(),
                    containerHeight = height.toFloat(),
                    imageWidth = 20f,
                    imageHeight = 30f,
                )
                val y = painted.top + painted.height / 2f
                down(Offset(painted.left - 8f, y))
                moveTo(Offset(painted.left + painted.width * 0.2f, y))
                up()
            }
            val rendered = compose.onNodeWithTag(
                "split-crop-canvas",
            ).captureToImage().asAndroidBitmap()
            try {
                val centerPixel = rendered.getPixel(rendered.width / 2, rendered.height / 2)
                assertTrue(
                    "The fitted crop source should make the crop surface visibly non-black; " +
                        "pixel=$centerPixel",
                    Color.red(centerPixel) + Color.green(centerPixel) + Color.blue(centerPixel) >
                        120,
                )
            } finally {
                rendered.recycle()
            }
            compose.onNodeWithTag(
                "split-crop-apply",
            ).performScrollTo().assertIsDisplayed().performClick()
            compose.runOnIdle {
                // The drag only adjusts the crop draft; Apply commits it to the part.
                assertEquals("0.8", current.parts.first().crop?.rect?.width?.toPlainString())
                assertEquals(mediaId, current.parts.first().crop?.sourceMediaId)
                assertEquals(null, current.parts.first().representativeMediaId)
            }
            scrollEditorTo("split-editor-representative-${id(1)}-cropped")
            compose.onNodeWithTag("split-editor-representative-${id(1)}-cropped")
                .assertIsDisplayed()
                .assert(SemanticsMatcher.expectValue(SemanticsProperties.Selected, true))
            scrollEditorTo("split-editor-representative-${id(1)}-automatic")
            compose.onNodeWithTag("split-editor-representative-${id(1)}-automatic")
                .assert(SemanticsMatcher.expectValue(SemanticsProperties.Selected, false))
            scrollEditorTo("split-editor-representative-${id(1)}-0")
            compose.onNodeWithTag("split-editor-representative-${id(1)}-0").performClick()
            compose.runOnIdle { assertEquals(null, current.parts.first().crop) }
        } finally {
            photo.delete()
        }
    }

    @Test
    fun remoteOriginalShowsAnHonestUnavailableCropAction() {
        compose.setContent {
            PandaryTheme {
                SplitEditorScreen(
                    draft = draft(quantity = null),
                    onDraftChange = {},
                    onCancel = {},
                    onSave = {},
                    allocatePartId = { id(3) },
                    saving = false,
                )
            }
        }
        scrollEditorTo("split-editor-crop-${id(1)}-0")
        compose.onNodeWithTag("split-editor-crop-${id(1)}-0").assertIsNotEnabled()
    }

    private fun scrollEditorTo(tag: String) {
        compose.onNodeWithTag("split-editor").performScrollToNode(hasTestTag(tag))
    }

    private fun draft(quantity: Int?): SplitDraft = SplitDraft(
        source = SplitDraftSource(
            workspaceId = "workspace-a",
            nodeId = id(10),
            expectedVersion = 7,
            kindKey = "item",
            kindLabel = "Item",
            title = "Cable ties",
            canonicalQuantity = quantity,
            evidenceImages = listOf(
                SplitDraftEvidenceImage(
                    mediaId = id(50),
                    label = "image/jpeg · Stored on server, not downloaded",
                    localPath = null,
                ),
            ),
        ),
        mode = if (quantity ==
            null
        ) {
            ManualSplitMode.CreateDistinctItems
        } else {
            ManualSplitMode.DivideQuantity
        },
        parts = listOf(
            SplitDraftPart(
                id(1),
                "Cable ties · 1",
                quantityText = if (quantity ==
                    null
                ) {
                    ""
                } else {
                    "2"
                },
            ),
            SplitDraftPart(
                id(2),
                "Cable ties · 2",
                quantityText = if (quantity ==
                    null
                ) {
                    ""
                } else {
                    "${quantity - 2}"
                },
            ),
        ),
    )

    private fun crop(mediaId: String) = NodeSplitCrop(
        sourceMediaId = mediaId,
        coordinateSpace = NORMALIZED_ORIENTATION_V1,
        rect = NodeSplitCropRect(BigDecimal.ZERO, BigDecimal.ZERO, BigDecimal.ONE, BigDecimal.ONE),
    )

    private fun sha256(bytes: ByteArray): String = MessageDigest.getInstance("SHA-256")
        .digest(bytes)
        .joinToString("") { byte -> "%02x".format(byte) }

    private fun brightPatternBitmap(width: Int = 20, height: Int = 30): Bitmap {
        val colors = intArrayOf(
            Color.rgb(240, 64, 48),
            Color.rgb(32, 220, 96),
            Color.rgb(48, 112, 240),
            Color.rgb(248, 208, 48),
        )
        val pixels = IntArray(width * height) { index ->
            val x = index % width
            val y = index / width
            colors[((x / 5) + (y / 5)) % colors.size]
        }
        return Bitmap.createBitmap(pixels, width, height, Bitmap.Config.ARGB_8888)
    }

    private fun id(value: Int): String =
        "00000000-0000-0000-0000-${value.toString().padStart(12, '0')}"
}
