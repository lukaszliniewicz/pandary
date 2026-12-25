package io.github.lukaszliniewicz.pandary.data

import io.github.lukaszliniewicz.pandary.data.local.MediaUploadEntity
import io.github.lukaszliniewicz.pandary.domain.CapturePhotoPreviewSource
import org.junit.Assert.assertEquals
import org.junit.Test

class CapturePhotoPreviewProjectionTest {
    @Test
    fun preservesPhotoOrderWhenUploadsAreMissing() {
        val sources = projectCapturePhotoPreviewSources(
            captureId = "capture",
            workspaceId = "workspace",
            photoPaths = listOf("/photos/second.jpg", "/photos/first.jpg"),
            mediaUploads = emptyList(),
        )

        assertEquals(
            listOf(
                CapturePhotoPreviewSource("/photos/second.jpg"),
                CapturePhotoPreviewSource("/photos/first.jpg"),
            ),
            sources,
        )
    }

    @Test
    fun copiesMetadataOnlyFromExactCaptureWorkspaceKindAndPathMatches() {
        val sources = projectCapturePhotoPreviewSources(
            captureId = "capture",
            workspaceId = "workspace",
            photoPaths = listOf("/photos/second.jpg", "/photos/first.jpg"),
            mediaUploads = listOf(
                upload(
                    id = "wrong-capture",
                    captureId = "other-capture",
                    path = "/photos/first.jpg",
                    sha256 = "wrong-capture-digest",
                    byteSize = 1,
                ),
                upload(
                    id = "wrong-workspace",
                    workspaceId = "other-workspace",
                    path = "/photos/second.jpg",
                    sha256 = "wrong-workspace-digest",
                    byteSize = 2,
                ),
                upload(
                    id = "wrong-kind",
                    mediaKind = "audio",
                    path = "/photos/second.jpg",
                    sha256 = "wrong-kind-digest",
                    byteSize = 3,
                ),
                upload(
                    id = "wrong-path",
                    path = "/photos/unlisted.jpg",
                    sha256 = "wrong-path-digest",
                    byteSize = 4,
                ),
                upload(
                    id = "second-photo",
                    path = "/photos/second.jpg",
                    sha256 = "second-digest",
                    byteSize = 20,
                ),
                upload(
                    id = "first-photo",
                    path = "/photos/first.jpg",
                    sha256 = "first-digest",
                    byteSize = 10,
                ),
            ),
        )

        assertEquals(
            listOf(
                CapturePhotoPreviewSource("/photos/second.jpg", "second-digest", 20),
                CapturePhotoPreviewSource("/photos/first.jpg", "first-digest", 10),
            ),
            sources,
        )
    }

    @Test
    fun preservesPartialAndInvalidMetadataFromExactRows() {
        val sources = projectCapturePhotoPreviewSources(
            captureId = "capture",
            workspaceId = "workspace",
            photoPaths = listOf("/photos/partial.jpg", "/photos/invalid.jpg"),
            mediaUploads = listOf(
                upload(
                    id = "partial",
                    path = "/photos/partial.jpg",
                    sha256 = "a1b2",
                ),
                upload(
                    id = "invalid",
                    path = "/photos/invalid.jpg",
                    sha256 = "NOT-LOWERCASE-SHA256",
                    byteSize = -7,
                ),
            ),
        )

        assertEquals(
            listOf(
                CapturePhotoPreviewSource("/photos/partial.jpg", "a1b2", null),
                CapturePhotoPreviewSource("/photos/invalid.jpg", "NOT-LOWERCASE-SHA256", -7),
            ),
            sources,
        )
    }

    private fun upload(
        id: String,
        workspaceId: String? = "workspace",
        captureId: String = "capture",
        mediaKind: String = "photo",
        path: String,
        sha256: String? = null,
        byteSize: Long? = null,
    ) = MediaUploadEntity(
        id = id,
        workspaceId = workspaceId,
        captureId = captureId,
        mediaKind = mediaKind,
        position = 0,
        path = path,
        mimeType = if (mediaKind == "photo") "image/jpeg" else "audio/mp4",
        sha256 = sha256,
        byteSize = byteSize,
        createdAt = 1L,
        updatedAt = 1L,
    )
}
