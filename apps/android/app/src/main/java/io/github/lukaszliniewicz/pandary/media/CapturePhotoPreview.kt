package io.github.lukaszliniewicz.pandary.media

import android.graphics.Bitmap
import io.github.lukaszliniewicz.pandary.domain.CapturePhotoPreviewSource
import java.io.File
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext

/** Loads a safe local capture photo without changing its file or upload metadata. */
suspend fun loadCapturePhotoPreviewBitmap(
    source: CapturePhotoPreviewSource,
    appFilesDir: File,
    request: ThumbnailDecodeRequest = ThumbnailDecodeRequest(maxLongSidePx = 2_048),
): Bitmap? = withContext(Dispatchers.IO) {
    val sha256 = source.sha256
    val byteSize = source.byteSize
    if (sha256 == null && byteSize == null) {
        val candidate = directFinalCapturePhoto(source.path, appFilesDir)
            ?: return@withContext null
        val key = thumbnailCacheKey(candidate, request) ?: return@withContext null
        DecodedThumbnailCache.get(key)?.let { return@withContext it }
        val beforeLength = candidate.length()
        val beforeModified = candidate.lastModified()
        if (beforeLength <= 0L) return@withContext null

        val bitmap = decodeOrientedCapturePhoto(key.path, request)
        if (candidate.length() != beforeLength || candidate.lastModified() != beforeModified) {
            bitmap?.recycle()
            return@withContext null
        }
        bitmap?.let { DecodedThumbnailCache.put(key, it) }
        return@withContext bitmap
    }

    if (sha256 == null || byteSize == null ||
        !SHA_256_PATTERN.matches(sha256) || byteSize <= 0L
    ) {
        return@withContext null
    }
    val verifiedFile = verifyCapturePhotoFileCached(
        path = source.path,
        sha256 = sha256,
        byteSize = byteSize,
        appFilesDir = appFilesDir,
        request = request,
    ) ?: return@withContext null
    val key = thumbnailCacheKey(verifiedFile, request) ?: return@withContext null
    DecodedThumbnailCache.get(key)?.let { return@withContext it }
    val bitmap = decodeOrientedCapturePhoto(key.path, request)
        ?: return@withContext null
    DecodedThumbnailCache.put(key, bitmap)
    bitmap
}
