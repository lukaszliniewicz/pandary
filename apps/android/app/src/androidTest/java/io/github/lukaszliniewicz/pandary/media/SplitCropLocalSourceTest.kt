package io.github.lukaszliniewicz.pandary.media

import android.content.Context
import android.graphics.Bitmap
import android.graphics.Color
import androidx.exifinterface.media.ExifInterface
import androidx.test.core.app.ApplicationProvider
import androidx.test.ext.junit.runners.AndroidJUnit4
import java.io.File
import java.security.MessageDigest
import kotlinx.coroutines.runBlocking
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import org.junit.runner.RunWith

@RunWith(AndroidJUnit4::class)
class SplitCropLocalSourceTest {
    @Test
    fun verifierAcceptsOnlyDirectFinalCapturePhotos() = runBlocking {
        val context = ApplicationProvider.getApplicationContext<Context>()
        val appFiles = File(context.cacheDir, "split-crop-paths-${System.nanoTime()}").apply {
            mkdirs()
        }
        val direct = File(appFiles, "captures/photos/direct.jpg")
        val nested = File(appFiles, "captures/photos/nested/nested.jpg")
        val outside = File(appFiles, "outside.jpg")
        val bytes = byteArrayOf(11, 22, 33, 44)
        listOf(direct, nested, outside).forEach { file ->
            file.parentFile?.mkdirs()
            file.writeBytes(bytes)
        }
        fun source(path: String) = SplitCropLocalSource(
            localUploadId = id(80),
            mediaId = id(81),
            path = path,
            sha256 = sha256(bytes),
            byteSize = bytes.size.toLong(),
        )
        try {
            assertNotNull(verifySplitCropLocalSource(source(direct.absolutePath), appFiles))
            assertNull(verifySplitCropLocalSource(source(nested.absolutePath), appFiles))
            assertNull(verifySplitCropLocalSource(source(outside.absolutePath), appFiles))
            assertNull(
                verifySplitCropLocalSource(source("captures/photos/${direct.name}"), appFiles),
            )
        } finally {
            appFiles.deleteRecursively()
        }
    }

    @Test
    fun flipThenClockwiseRotationMapsAllEightOrientationsExactly() {
        val a = Color.rgb(255, 0, 0)
        val b = Color.rgb(0, 255, 0)
        val c = Color.rgb(0, 0, 255)
        val d = Color.rgb(255, 255, 0)
        val e = Color.rgb(255, 0, 255)
        val f = Color.rgb(0, 255, 255)
        val cases = listOf(
            ExifOrientationTransform(false, 0) to
                arrayOf(intArrayOf(a, b), intArrayOf(c, d), intArrayOf(e, f)),
            ExifOrientationTransform(true, 0) to
                arrayOf(intArrayOf(b, a), intArrayOf(d, c), intArrayOf(f, e)),
            ExifOrientationTransform(
                false,
                90,
            ) to arrayOf(intArrayOf(e, c, a), intArrayOf(f, d, b)),
            ExifOrientationTransform(true, 90) to arrayOf(intArrayOf(f, d, b), intArrayOf(e, c, a)),
            ExifOrientationTransform(false, 180) to
                arrayOf(intArrayOf(f, e), intArrayOf(d, c), intArrayOf(b, a)),
            ExifOrientationTransform(true, 180) to
                arrayOf(intArrayOf(e, f), intArrayOf(c, d), intArrayOf(a, b)),
            ExifOrientationTransform(false, 270) to
                arrayOf(intArrayOf(b, d, f), intArrayOf(a, c, e)),
            ExifOrientationTransform(
                true,
                270,
            ) to arrayOf(intArrayOf(a, c, e), intArrayOf(b, d, f)),
        )

        cases.forEach { (transform, expected) ->
            val original = Bitmap.createBitmap(
                intArrayOf(a, b, c, d, e, f),
                2,
                3,
                Bitmap.Config.ARGB_8888,
            )
            val actual = orientBitmap(original, transform)
            try {
                assertEquals(expected.first().size, actual.width)
                assertEquals(expected.size, actual.height)
                expected.forEachIndexed { y, row ->
                    row.forEachIndexed { x, color -> assertEquals(color, actual.getPixel(x, y)) }
                }
            } finally {
                if (actual !== original) actual.recycle()
                if (!original.isRecycled) original.recycle()
            }
        }
    }

    @Test
    fun loaderAppliesEveryExifOrientationWithTheExpectedDimensionSwap() = runBlocking {
        val context = ApplicationProvider.getApplicationContext<Context>()
        val appFiles = File(context.cacheDir, "split-crop-exif-${System.nanoTime()}").apply {
            mkdirs()
        }
        val orientations = listOf(
            ExifInterface.ORIENTATION_NORMAL to false,
            ExifInterface.ORIENTATION_FLIP_HORIZONTAL to false,
            ExifInterface.ORIENTATION_ROTATE_180 to false,
            ExifInterface.ORIENTATION_FLIP_VERTICAL to false,
            ExifInterface.ORIENTATION_TRANSPOSE to true,
            ExifInterface.ORIENTATION_ROTATE_90 to true,
            ExifInterface.ORIENTATION_TRANSVERSE to true,
            ExifInterface.ORIENTATION_ROTATE_270 to true,
        )
        try {
            orientations.forEachIndexed { index, (orientation, swapsDimensions) ->
                val file = File(appFiles, "captures/photos/exif-$index.jpg").apply {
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
                ExifInterface(file).apply {
                    setAttribute(ExifInterface.TAG_ORIENTATION, orientation.toString())
                    saveAttributes()
                }
                val result = loadVerifiedOrientedSplitCropBitmap(
                    source = SplitCropLocalSource(
                        localUploadId = id(index + 1),
                        mediaId = id(index + 20),
                        path = file.absolutePath,
                        sha256 = sha256(file.readBytes()),
                        byteSize = file.length(),
                    ),
                    appFilesDir = appFiles,
                )
                assertTrue(result is SplitCropBitmapLoad.Ready)
                val bitmap = (result as SplitCropBitmapLoad.Ready).bitmap
                assertEquals(if (swapsDimensions) 30 else 20, bitmap.width)
                assertEquals(if (swapsDimensions) 20 else 30, bitmap.height)
                val centerPixel = bitmap.getPixel(bitmap.width / 2, bitmap.height / 2)
                assertTrue(
                    "Decoded center pixel should retain visible source color; pixel=$centerPixel",
                    visibleColor(centerPixel),
                )
                val visiblePixels = (0 until bitmap.height).sumOf { y ->
                    (0 until bitmap.width).count { x -> visibleColor(bitmap.getPixel(x, y)) }
                }
                assertTrue(
                    "Decoded fixture should not be all black; visiblePixels=$visiblePixels",
                    visiblePixels >= bitmap.width * bitmap.height * 3 / 4,
                )
                bitmap.recycle()
            }
        } finally {
            appFiles.deleteRecursively()
        }
    }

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

    private fun visibleColor(pixel: Int): Boolean =
        Color.red(pixel) + Color.green(pixel) + Color.blue(pixel) > 120

    private fun id(value: Int): String =
        "00000000-0000-0000-0000-${value.toString().padStart(12, '0')}"
}
