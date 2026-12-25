package io.github.lukaszliniewicz.pandary.media

import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.graphics.Matrix
import androidx.exifinterface.media.ExifInterface
import java.io.File
import java.io.FileInputStream
import java.io.IOException
import java.math.BigDecimal
import java.nio.file.Files
import java.security.MessageDigest
import java.util.UUID
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext

internal val SHA_256_PATTERN = Regex("^[0-9a-f]{64}$")

/** Immutable identity carried from a locally synced exact media upload into a draft. */
data class SplitCropLocalSource(
    val localUploadId: String,
    val mediaId: String,
    val path: String,
    val sha256: String,
    val byteSize: Long,
)

/** A freshly observed local source manifest. It deliberately omits every presentation field. */
data class SplitCropFileManifest(
    val localUploadId: String,
    val mediaId: String,
    val path: String,
    val sha256: String,
    val byteSize: Long,
)

internal fun SplitCropLocalSource.isSyntacticallyValid(): Boolean =
    isCanonicalUuid(localUploadId) && isCanonicalUuid(mediaId) &&
        path.isNotBlank() && SHA_256_PATTERN.matches(sha256) && byteSize > 0L

/**
 * Verifies a direct final capture photo without modifying it.  The real-path/direct-parent
 * tests reject symlinks and directory escapes before the stat/hash/stat check.  A malicious
 * writer able to replace an app-private file after this call remains an unavoidable filesystem
 * TOCTOU residual; the queued request is additionally bound to this exact Room upload manifest.
 */
suspend fun verifySplitCropLocalSource(
    source: SplitCropLocalSource,
    appFilesDir: File,
): SplitCropFileManifest? = withContext(Dispatchers.IO) {
    if (!source.isSyntacticallyValid()) return@withContext null
    verifyCapturePhotoFile(
        path = source.path,
        sha256 = source.sha256,
        byteSize = source.byteSize,
        appFilesDir = appFilesDir,
    ) ?: return@withContext null
    SplitCropFileManifest(
        localUploadId = source.localUploadId,
        mediaId = source.mediaId,
        // Preserve the exact Room/source spelling after verifying the canonical
        // target. Android commonly aliases /data/user/0 to /data/data; comparing
        // those safe aliases textually would reject every valid on-device crop.
        path = source.path,
        sha256 = source.sha256,
        byteSize = source.byteSize,
    )
}

/** Verifies an exact known digest and size for a direct final capture photo. */
internal fun verifyCapturePhotoFile(
    path: String,
    sha256: String,
    byteSize: Long,
    appFilesDir: File,
): File? {
    if (!SHA_256_PATTERN.matches(sha256) || byteSize <= 0L) return null
    val candidate = directFinalCapturePhoto(path, appFilesDir) ?: return null
    val beforeLength = candidate.length()
    val beforeModified = candidate.lastModified()
    if (beforeLength <= 0L || beforeLength != byteSize) return null
    val digest = MessageDigest.getInstance("SHA-256")
    try {
        FileInputStream(candidate).use { input ->
            val buffer = ByteArray(DEFAULT_BUFFER_SIZE)
            while (true) {
                val read = input.read(buffer)
                if (read < 0) break
                digest.update(buffer, 0, read)
            }
        }
    } catch (_: IOException) {
        return null
    } catch (_: SecurityException) {
        return null
    }
    val afterLength = candidate.length()
    val afterModified = candidate.lastModified()
    val actualDigest = digest.digest().joinToString("") { byte -> "%02x".format(byte) }
    if (afterLength != beforeLength || afterModified != beforeModified ||
        actualDigest != sha256
    ) {
        return null
    }
    return candidate
}

/** Decodes a verified local original and applies AndroidX's flip-then-clockwise-rotation contract. */
suspend fun loadVerifiedOrientedSplitCropBitmap(
    source: SplitCropLocalSource,
    appFilesDir: File,
    longestSide: Int = 2_048,
): SplitCropBitmapLoad = withContext(Dispatchers.IO) {
    val manifest =
        verifySplitCropLocalSource(source, appFilesDir)
            ?: return@withContext SplitCropBitmapLoad.Unavailable
    val bitmap = decodeOrientedCapturePhoto(manifest.path, longestSide)
        ?: return@withContext SplitCropBitmapLoad.Unavailable
    SplitCropBitmapLoad.Ready(manifest, bitmap)
}

/** Decodes a local capture photo, applying EXIF flip then clockwise rotation. */
internal fun decodeOrientedCapturePhoto(path: String, longestSide: Int): Bitmap? =
    decodeOrientedCapturePhoto(path, ThumbnailDecodeRequest(maxLongSidePx = longestSide))

/** Decodes a local capture photo for one explicit tile/preview request. */
internal fun decodeOrientedCapturePhoto(path: String, request: ThumbnailDecodeRequest): Bitmap? {
    val bounds = BitmapFactory.Options().apply { inJustDecodeBounds = true }
    BitmapFactory.decodeFile(path, bounds)
    if (bounds.outWidth <= 0 ||
        bounds.outHeight <= 0
    ) {
        return null
    }
    val sample = sampleSizeFor(bounds.outWidth, bounds.outHeight, request)
    val bitmap = runCatching {
        BitmapFactory.decodeFile(path, BitmapFactory.Options().apply { inSampleSize = sample })
    }.getOrNull() ?: return null
    val exif = runCatching { ExifInterface(path) }.getOrNull() ?: run {
        bitmap.recycle()
        return null
    }
    val transformed = runCatching {
        orientBitmap(bitmap, ExifOrientationTransform.from(exif.isFlipped, exif.rotationDegrees))
    }.getOrNull()
    if (transformed == null) {
        bitmap.recycle()
        return null
    }
    if (transformed !== bitmap) bitmap.recycle()
    return transformed
}

sealed interface SplitCropBitmapLoad {
    data class Ready(val manifest: SplitCropFileManifest, val bitmap: Bitmap) : SplitCropBitmapLoad
    data object Unavailable : SplitCropBitmapLoad
}

/** The eight ExifInterface flip/rotation combinations, kept pure for exhaustive JVM tests. */
data class ExifOrientationTransform(val flippedHorizontally: Boolean, val clockwiseDegrees: Int) {
    companion object {
        fun from(isFlipped: Boolean, rotationDegrees: Int): ExifOrientationTransform {
            require(rotationDegrees in setOf(0, 90, 180, 270)) { "Unsupported EXIF rotation." }
            return ExifOrientationTransform(isFlipped, rotationDegrees)
        }
    }

    val swapsDimensions: Boolean
        get() = clockwiseDegrees == 90 || clockwiseDegrees == 270
}

internal fun orientBitmap(bitmap: Bitmap, transform: ExifOrientationTransform): Bitmap {
    var current = bitmap
    try {
        if (transform.flippedHorizontally) {
            current = Bitmap.createBitmap(
                current,
                0,
                0,
                current.width,
                current.height,
                Matrix().apply { setScale(-1f, 1f) },
                true,
            )
        }
        if (transform.clockwiseDegrees != 0) {
            val rotationInput = current
            current = Bitmap.createBitmap(
                rotationInput,
                0,
                0,
                rotationInput.width,
                rotationInput.height,
                Matrix().apply { setRotate(transform.clockwiseDegrees.toFloat()) },
                true,
            )
            if (rotationInput !== bitmap && rotationInput !== current) rotationInput.recycle()
        }
        return current
    } catch (error: Throwable) {
        if (current !== bitmap && !current.isRecycled) current.recycle()
        throw error
    }
}

internal fun directFinalCapturePhoto(path: String, appFilesDir: File): File? = runCatching {
    val requested = File(path)
    if (!requested.isAbsolute) return null
    val rawCaptureRoot = File(appFilesDir, "captures")
    val rawRoot = File(appFilesDir, "captures/photos")
    val requestedAbsolute = requested.absoluteFile
    if (requestedAbsolute.parentFile != rawRoot.absoluteFile) return null
    if (
        Files.isSymbolicLink(
            appFilesDir.toPath(),
        ) || Files.isSymbolicLink(rawCaptureRoot.toPath()) ||
        Files.isSymbolicLink(rawRoot.toPath()) ||
        Files.isSymbolicLink(requestedAbsolute.toPath())
    ) {
        return null
    }
    val filesRoot = appFilesDir.canonicalFile
    val captureRoot = rawCaptureRoot.canonicalFile
    val root = rawRoot.canonicalFile
    val candidate = requestedAbsolute.canonicalFile
    if (
        captureRoot.parentFile != filesRoot || root.parentFile != captureRoot ||
        candidate.parentFile != root ||
        !captureRoot.isDirectory || !root.isDirectory || !candidate.isFile ||
        !candidate.canRead()
    ) {
        return null
    }
    candidate
}.getOrNull()

private fun isCanonicalUuid(value: String): Boolean = runCatching {
    UUID.fromString(value).toString() == value
}.getOrDefault(false)
