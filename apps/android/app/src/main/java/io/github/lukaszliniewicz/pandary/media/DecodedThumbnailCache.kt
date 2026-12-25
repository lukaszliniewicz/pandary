package io.github.lukaszliniewicz.pandary.media

import android.graphics.Bitmap
import java.io.File
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext

/** Shared bounded decoded-thumbnail cache for list, cover picker and split editor tiles. */
internal object DecodedThumbnailCache {
    private const val MAX_ENTRIES = 64
    private const val MAX_WEIGHT_BYTES = 8 * 1024 * 1024

    private val cache = BoundedLruCache<ThumbnailCacheKey, Bitmap>(
        maxEntries = MAX_ENTRIES,
        maxWeight = MAX_WEIGHT_BYTES,
        weightOf = { bitmap -> bitmap.width * bitmap.height * 4 },
    )

    fun get(key: ThumbnailCacheKey): Bitmap? = if (key.minShortSidePx > 0) cache.get(key) else null

    fun put(key: ThumbnailCacheKey, bitmap: Bitmap) {
        if (key.minShortSidePx > 0) cache.put(key, bitmap)
    }

    fun clear() = cache.clear()

    fun size(): Int = cache.size()
}

/**
 * Loads a split-editor tile on the IO dispatcher, including the app-private
 * path check, and decodes it through the same EXIF-oriented pipeline as list
 * and cover rows. The shared cache is keyed by the canonical path and request.
 */
internal suspend fun loadCachedLocalThumbnail(
    path: String,
    appFilesDir: File,
    request: ThumbnailDecodeRequest,
): Bitmap? = withContext(Dispatchers.IO) {
    if (!isReadableAppPrivateImageFile(path, appFilesDir)) return@withContext null
    val key = thumbnailCacheKey(File(path), request) ?: return@withContext null
    DecodedThumbnailCache.get(key)?.let { return@withContext it }
    val bitmap = decodeOrientedCapturePhoto(key.path, request)
        ?: return@withContext null
    DecodedThumbnailCache.put(key, bitmap)
    bitmap
}

/** Only direct capture originals are eligible for local thumbnails. */
internal fun isReadableAppPrivateImageFile(path: String?, appFilesDir: File): Boolean {
    val requested = path?.takeUnless(String::isBlank) ?: return false
    return runCatching {
        val photoRoot = File(appFilesDir, "captures/photos").canonicalFile
        val candidate = File(requested).canonicalFile
        candidate.parentFile == photoRoot && candidate.isFile && candidate.canRead() &&
            candidate.length() > 0L
    }.getOrDefault(false)
}
