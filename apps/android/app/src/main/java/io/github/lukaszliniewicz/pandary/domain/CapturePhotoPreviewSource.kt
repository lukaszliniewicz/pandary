package io.github.lukaszliniewicz.pandary.domain

/** Local finalized-capture photo input; integrity metadata may be absent or incomplete. */
data class CapturePhotoPreviewSource(
    val path: String,
    val sha256: String? = null,
    val byteSize: Long? = null,
)
