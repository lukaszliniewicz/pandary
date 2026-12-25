package io.github.lukaszliniewicz.pandary.data

import io.github.lukaszliniewicz.pandary.data.local.MediaUploadEntity
import io.github.lukaszliniewicz.pandary.domain.CapturePhotoPreviewSource

/** Projects only metadata tied to this exact capture, workspace, photo kind, and path. */
internal fun projectCapturePhotoPreviewSources(
    captureId: String,
    workspaceId: String?,
    photoPaths: List<String>,
    mediaUploads: List<MediaUploadEntity>,
): List<CapturePhotoPreviewSource> {
    val matchingUploads = mediaUploads
        .asSequence()
        .filter {
            it.captureId == captureId &&
                it.workspaceId == workspaceId &&
                it.mediaKind == "photo"
        }
        .associateBy(MediaUploadEntity::path)

    return photoPaths.map { path ->
        val upload = matchingUploads[path]
        CapturePhotoPreviewSource(
            path = path,
            sha256 = upload?.sha256,
            byteSize = upload?.byteSize,
        )
    }
}
