package io.github.lukaszliniewicz.pandary.media

import android.content.Context
import android.graphics.Bitmap
import android.graphics.Color
import androidx.exifinterface.media.ExifInterface
import androidx.test.core.app.ApplicationProvider
import androidx.test.ext.junit.runners.AndroidJUnit4
import io.github.lukaszliniewicz.pandary.domain.CapturePhotoPreviewSource
import java.io.File
import java.nio.file.Files
import java.security.MessageDigest
import kotlinx.coroutines.runBlocking
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import org.junit.runner.RunWith

@RunWith(AndroidJUnit4::class)
class CapturePhotoPreviewTest {
    @Test
    fun absentMetadataLoadsAnOrientedLocalJpeg() = runBlocking<Unit> {
        val context = ApplicationProvider.getApplicationContext<Context>()
        val appFiles = scratch(context, "capture-preview-orientation")
        val photo = File(appFiles, "captures/photos/oriented.jpg")
        try {
            writeJpeg(photo)
            ExifInterface(photo).apply {
                setAttribute(
                    ExifInterface.TAG_ORIENTATION,
                    ExifInterface.ORIENTATION_ROTATE_90.toString(),
                )
                saveAttributes()
            }

            val bitmap = loadCapturePhotoPreviewBitmap(
                source = CapturePhotoPreviewSource(photo.absolutePath),
                appFilesDir = appFiles,
            )

            assertNotNull(bitmap)
            assertEquals(30, bitmap?.width)
            assertEquals(20, bitmap?.height)
            bitmap?.recycle()
        } finally {
            appFiles.deleteRecursively()
        }
    }

    @Test
    fun knownManifestLoadsExactBytesAndRejectsAlteredBytes() = runBlocking<Unit> {
        val context = ApplicationProvider.getApplicationContext<Context>()
        val appFiles = scratch(context, "capture-preview-integrity")
        val photo = File(appFiles, "captures/photos/known.jpg")
        try {
            writeJpeg(photo)
            // JPEG decoders ignore this trailer; changing it proves byte verification,
            // rather than an invalid image header, is responsible for rejection.
            photo.appendBytes(byteArrayOf(1, 2, 3, 4))
            val originalBytes = photo.readBytes()
            val expected = CapturePhotoPreviewSource(
                path = photo.absolutePath,
                sha256 = sha256(originalBytes),
                byteSize = originalBytes.size.toLong(),
            )
            val matchingBitmap = loadCapturePhotoPreviewBitmap(expected, appFiles)
            assertNotNull(matchingBitmap)
            matchingBitmap?.recycle()

            val alteredBytes = originalBytes.copyOf().apply {
                this[lastIndex] = (this[lastIndex].toInt() xor 1).toByte()
            }
            photo.writeBytes(alteredBytes)
            // Android 11 keeps this time in whole seconds, too coarse for two writes in a row.
            photo.setLastModified(photo.lastModified() + 5_000L)

            assertEquals(originalBytes.size, alteredBytes.size)
            val stillReadable = loadCapturePhotoPreviewBitmap(
                CapturePhotoPreviewSource(photo.absolutePath),
                appFiles,
            )
            assertNotNull(stillReadable)
            stillReadable?.recycle()
            assertNull(loadCapturePhotoPreviewBitmap(expected, appFiles))
        } finally {
            appFiles.deleteRecursively()
        }
    }

    @Test
    fun partialOrMalformedIntegrityMetadataIsRejected() = runBlocking<Unit> {
        val context = ApplicationProvider.getApplicationContext<Context>()
        val appFiles = scratch(context, "capture-preview-invalid-manifest")
        val photo = File(appFiles, "captures/photos/manifest.jpg")
        try {
            writeJpeg(photo)
            val bytes = photo.readBytes()
            val validDigest = sha256(bytes)
            val invalidSources = listOf(
                CapturePhotoPreviewSource(photo.absolutePath, sha256 = validDigest),
                CapturePhotoPreviewSource(photo.absolutePath, byteSize = bytes.size.toLong()),
                CapturePhotoPreviewSource(
                    photo.absolutePath,
                    sha256 = "A".repeat(64),
                    byteSize = bytes.size.toLong(),
                ),
                CapturePhotoPreviewSource(
                    photo.absolutePath,
                    sha256 = "not-a-digest",
                    byteSize = 1L,
                ),
                CapturePhotoPreviewSource(photo.absolutePath, sha256 = validDigest, byteSize = 0L),
                CapturePhotoPreviewSource(photo.absolutePath, sha256 = validDigest, byteSize = -1L),
                CapturePhotoPreviewSource(
                    photo.absolutePath,
                    sha256 = validDigest,
                    byteSize = bytes.size.toLong() + 1L,
                ),
            )

            invalidSources.forEach { source ->
                assertNull(loadCapturePhotoPreviewBitmap(source, appFiles))
            }
        } finally {
            appFiles.deleteRecursively()
        }
    }

    @Test
    fun missingEmptyOutsideNestedAndSymlinkPathsAreRejected() = runBlocking<Unit> {
        val context = ApplicationProvider.getApplicationContext<Context>()
        val appFiles = scratch(context, "capture-preview-paths")
        val valid = File(appFiles, "captures/photos/valid.jpg")
        val empty = File(appFiles, "captures/photos/empty.jpg")
        val nested = File(appFiles, "captures/photos/nested/photo.jpg")
        val outside = File(appFiles, "outside.jpg")
        val missing = File(appFiles, "captures/photos/missing.jpg")
        val symlink = File(appFiles, "captures/photos/symlink.jpg")
        try {
            writeJpeg(valid)
            empty.parentFile?.mkdirs()
            assertTrue(empty.createNewFile())
            writeJpeg(nested)
            writeJpeg(outside)
            Files.createSymbolicLink(symlink.toPath(), valid.toPath())

            val rejectedFiles = listOf(missing, empty, nested, outside, symlink)
            rejectedFiles.forEach { file ->
                assertNull(
                    loadCapturePhotoPreviewBitmap(
                        CapturePhotoPreviewSource(file.absolutePath),
                        appFiles,
                    ),
                )
            }
            assertTrue(Files.isSymbolicLink(symlink.toPath()))
        } finally {
            appFiles.deleteRecursively()
        }
    }

    private fun scratch(context: Context, label: String): File =
        File(context.cacheDir, "$label-${System.nanoTime()}").apply {
            check(mkdirs())
        }

    private fun writeJpeg(file: File, width: Int = 20, height: Int = 30) {
        file.parentFile?.mkdirs()
        val bitmap = Bitmap.createBitmap(width, height, Bitmap.Config.ARGB_8888)
        try {
            bitmap.eraseColor(Color.rgb(64, 128, 192))
            file.outputStream().use { output ->
                assertTrue(bitmap.compress(Bitmap.CompressFormat.JPEG, 90, output))
            }
        } finally {
            bitmap.recycle()
        }
    }

    private fun sha256(bytes: ByteArray): String = MessageDigest.getInstance("SHA-256")
        .digest(bytes)
        .joinToString("") { byte -> "%02x".format(byte) }
}
