package io.github.lukaszliniewicz.pandary.media

/**
 * Converts an acknowledged local-media row into the strict retained-original
 * manifest required before canonical photo decode. Older rows without integrity data
 * intentionally return null: a path alone is not retained evidence identity.
 */
fun retainedPhotoManifestOrNull(
    localUploadId: String?,
    mediaId: String,
    path: String?,
    sha256: String?,
    byteSize: Long?,
): SplitCropLocalSource? = runCatching {
    SplitCropLocalSource(
        localUploadId = requireNotNull(localUploadId),
        mediaId = mediaId,
        path = requireNotNull(path),
        sha256 = requireNotNull(sha256),
        byteSize = requireNotNull(byteSize),
    ).takeIf(SplitCropLocalSource::isSyntacticallyValid)
}.getOrNull()
