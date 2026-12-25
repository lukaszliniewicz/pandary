package io.github.lukaszliniewicz.pandary.media

import java.io.File
import kotlin.math.ceil

/** The pixel pipeline that produced a cached bitmap; different decoders must never share. */
enum class ThumbnailDecodeKind {
    ExifOriented,
    Raw,
}

/**
 * One decoded-image request: tile sharpness, the long-side cap and the decoder.
 * Full-screen previews use [minShortSidePx] = 0 to keep the old cap-only behaviour.
 */
data class ThumbnailDecodeRequest(
    val maxLongSidePx: Int,
    val minShortSidePx: Int = 0,
    val decodeKind: ThumbnailDecodeKind = ThumbnailDecodeKind.ExifOriented,
) {
    init {
        require(maxLongSidePx > 0) { "A decode needs a positive long-side cap" }
        require(minShortSidePx >= 0) { "A decode needs a non-negative short-side target" }
    }
}

/** Converts a tile's dp size to the physical pixels it must stay sharp at. */
internal fun tilePixels(dp: Float, density: Float): Int =
    ceil(dp * density).toInt().coerceAtLeast(1)

/** Identity of one decoded thumbnail: canonical file identity plus the decode request. */
internal data class ThumbnailCacheKey(
    val path: String,
    val byteSize: Long,
    val lastModified: Long,
    val minShortSidePx: Int,
    val maxLongSidePx: Int,
    val decodeKind: ThumbnailDecodeKind,
)

/** Small, thread-safe LRU bounded by both entry count and total weight. */
internal class BoundedLruCache<K, V>(
    private val maxEntries: Int,
    private val maxWeight: Int = Int.MAX_VALUE,
    private val weightOf: (V) -> Int = { 1 },
) {
    init {
        require(maxEntries > 0) { "A cache needs at least one slot" }
        require(maxWeight > 0) { "A cache needs a positive weight budget" }
    }

    private val entries = LinkedHashMap<K, V>(16, 0.75f, true)
    private var totalWeight = 0

    @Synchronized
    fun get(key: K): V? = entries[key]

    @Synchronized
    fun put(key: K, value: V) {
        entries.remove(key)?.let { previous -> totalWeight -= weight(previous) }
        val valueWeight = weight(value)
        if (valueWeight > maxWeight) return
        entries[key] = value
        totalWeight += valueWeight
        val iterator = entries.entries.iterator()
        while (iterator.hasNext() && (entries.size > maxEntries || totalWeight > maxWeight)) {
            val eldest = iterator.next()
            totalWeight -= weight(eldest.value)
            iterator.remove()
        }
    }

    @Synchronized
    fun clear() {
        entries.clear()
        totalWeight = 0
    }

    @Synchronized
    fun size(): Int = entries.size

    private fun weight(value: V): Int = weightOf(value).coerceAtLeast(1)
}

/**
 * Picks a power-of-two sample that keeps the short side at or above the
 * requested tile pixels and the long side under the cap. When a very wide
 * image cannot satisfy both, the cap wins so decoded dimensions stay bounded.
 */
internal fun sampleSizeFor(width: Int, height: Int, request: ThumbnailDecodeRequest): Int {
    if (width <= 0 || height <= 0) return 1
    var sample = 1
    while (width / sample > request.maxLongSidePx ||
        height / sample > request.maxLongSidePx
    ) {
        sample *= 2
    }
    if (request.minShortSidePx > 0) {
        val short = minOf(width, height)
        var sharpSample = 1
        var candidate = 2
        while (short / candidate >= request.minShortSidePx) {
            sharpSample = candidate
            candidate *= 2
        }
        if (sharpSample > sample) sample = sharpSample
    }
    return sample
}

/** Builds the stat-based cache key from the canonical path so aliases share one entry. */
internal fun thumbnailCacheKey(file: File, request: ThumbnailDecodeRequest): ThumbnailCacheKey? {
    val canonical = runCatching { file.canonicalFile }.getOrNull() ?: return null
    if (!canonical.isFile) return null
    val byteSize = canonical.length()
    if (byteSize <= 0L) return null
    return ThumbnailCacheKey(
        path = canonical.path,
        byteSize = byteSize,
        lastModified = canonical.lastModified(),
        minShortSidePx = request.minShortSidePx,
        maxLongSidePx = request.maxLongSidePx,
        decodeKind = request.decodeKind,
    )
}

private const val MAX_VERIFIED_PHOTOS = 128

private data class VerifiedPhoto(val path: String, val sha256: String)

private val verifiedCapturePhotos = BoundedLruCache<ThumbnailCacheKey, VerifiedPhoto>(
    maxEntries = MAX_VERIFIED_PHOTOS,
    maxWeight = MAX_VERIFIED_PHOTOS,
    weightOf = { 1 },
)

/**
 * Verifies a direct capture photo once per (canonical path, size, modification
 * time, decode request) identity. Re-entering composition with the same file
 * reuses the result; a changed size or modification time misses and is re-hashed,
 * so changed content is rejected again. The cached digest must still match this
 * source's expected digest, so a different manifest cannot reuse the result.
 */
internal fun verifyCapturePhotoFileCached(
    path: String,
    sha256: String,
    byteSize: Long,
    appFilesDir: File,
    request: ThumbnailDecodeRequest,
    verify: (String, String, Long, File) -> File? = ::verifyCapturePhotoFile,
): File? {
    if (!SHA_256_PATTERN.matches(sha256) || byteSize <= 0L) return null
    val candidate = directFinalCapturePhoto(path, appFilesDir) ?: return null
    val key = thumbnailCacheKey(candidate, request) ?: return null
    if (key.byteSize != byteSize) return null
    verifiedCapturePhotos.get(key)?.let { verified ->
        if (verified.sha256 == sha256) return File(verified.path)
    }
    val verified = verify(path, sha256, byteSize, appFilesDir) ?: return null
    val verifiedKey = thumbnailCacheKey(verified, request)
    // Only cache a result when the file identity is unchanged after verification.
    if (verifiedKey == key) {
        verifiedCapturePhotos.put(key, VerifiedPhoto(verified.path, sha256))
    }
    return verified
}

internal fun clearVerifiedCapturePhotoCache() {
    verifiedCapturePhotos.clear()
}
