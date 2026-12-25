package io.github.lukaszliniewicz.pandary.data

import io.github.lukaszliniewicz.pandary.data.local.CaptureEntity
import io.github.lukaszliniewicz.pandary.domain.CaptureMode
import io.github.lukaszliniewicz.pandary.domain.CaptureRecoveryPreflightFailureCode
import java.io.File
import java.nio.file.Files
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

class CaptureRecoveryPreflightTest {
    @Test
    fun acceptsAnAppPrivateRegularFileWithMatchingMetadata() {
        withRoot { root ->
            val file = File(root, "captures/photo.jpg").apply {
                parentFile!!.mkdirs()
                writeBytes(TEST_BYTES)
            }
            val result = preflightCaptureRecoveryMedia(
                listOf(source(file, file.readBytes())),
                root,
            )
            val ready = result as CaptureRecoveryPreflightResult.Ready
            assertEquals(file.canonicalPath, ready.media.single().path)
            assertEquals(TEST_BYTES.size.toLong(), ready.media.single().storedByteSize)
        }
    }

    @Test
    fun normalizesAcceptedMimeTypeForTheServerManifest() {
        withRoot { root ->
            val file = File(root, "captures/photo.jpg").apply {
                parentFile!!.mkdirs()
                writeBytes(TEST_BYTES)
            }
            val result = preflightCaptureRecoveryMedia(
                listOf(source(file, TEST_BYTES).copy(mimeType = " IMAGE/JPEG ")),
                root,
            ) as CaptureRecoveryPreflightResult.Ready
            assertEquals("image/jpeg", result.media.single().mimeType)
        }
    }

    @Test
    fun normalizesLegacyWaveMimeTypeToTheServerContract() {
        withRoot { root ->
            val file = File(root, "captures/audio.wav").apply {
                parentFile!!.mkdirs()
                writeBytes(TEST_BYTES)
            }
            val result = preflightCaptureRecoveryMedia(
                listOf(
                    source(file, TEST_BYTES).copy(
                        mediaKind = "audio",
                        mimeType = "audio/x-wav",
                    ),
                ),
                root,
            ) as CaptureRecoveryPreflightResult.Ready
            assertEquals("audio/wav", result.media.single().mimeType)
        }
    }

    @Test
    fun rejectsMissingFile() {
        withRoot { root ->
            val result = preflightCaptureRecoveryMedia(
                listOf(source(File(root, "missing.jpg"), TEST_BYTES)),
                root,
            )
            assertCode(CaptureRecoveryPreflightFailureCode.MissingMediaFile, result)
        }
    }

    @Test
    fun rejectsSymlinkEvenWhenItResolvesInsideThePrivateRoot() {
        withRoot { root ->
            val original = File(root, "original.jpg").apply { writeBytes(TEST_BYTES) }
            val link = File(root, "link.jpg")
            Files.createSymbolicLink(link.toPath(), original.toPath())
            val result = preflightCaptureRecoveryMedia(
                listOf(source(link, TEST_BYTES)),
                root,
            )
            assertCode(CaptureRecoveryPreflightFailureCode.SymlinkMediaPath, result)
        }
    }

    @Test
    fun rejectsPathEscape() {
        withRoot { root ->
            val outside = Files.createTempFile("pandary-recovery-outside", ".jpg").toFile()
            outside.writeBytes(TEST_BYTES)
            try {
                val result = preflightCaptureRecoveryMedia(
                    listOf(source(File(root, "../${outside.name}"), TEST_BYTES)),
                    root,
                )
                assertCode(CaptureRecoveryPreflightFailureCode.UnsafeMediaPath, result)
            } finally {
                outside.delete()
            }
        }
    }

    @Test
    fun rejectsSizeMismatchBeforeHashing() {
        withRoot { root ->
            val file = File(root, "photo.jpg").apply { writeBytes(TEST_BYTES) }
            var hashRead = false
            val result = preflightCaptureRecoveryMedia(
                listOf(source(file, TEST_BYTES, size = TEST_BYTES.size + 1L)),
                root,
                hashReader = {
                    hashRead = true
                    sha256File(it)
                },
            )
            assertCode(CaptureRecoveryPreflightFailureCode.MediaSizeMismatch, result)
            assertTrue(!hashRead)
        }
    }

    @Test
    fun rejectsDigestMismatch() {
        withRoot { root ->
            val file = File(root, "photo.jpg").apply { writeBytes(TEST_BYTES) }
            val result = preflightCaptureRecoveryMedia(
                listOf(source(file, TEST_BYTES).copy(storedSha256 = "0".repeat(64))),
                root,
            )
            assertCode(CaptureRecoveryPreflightFailureCode.MediaDigestMismatch, result)
        }
    }

    @Test
    fun rejectsMissingOrMalformedStoredMetadata() {
        withRoot { root ->
            val file = File(root, "photo.jpg").apply { writeBytes(TEST_BYTES) }
            val result = preflightCaptureRecoveryMedia(
                listOf(source(file, null, size = null)),
                root,
            )
            assertCode(CaptureRecoveryPreflightFailureCode.MissingStoredMediaMetadata, result)
        }
    }

    @Test
    fun rejectsUnsupportedMimeType() {
        withRoot { root ->
            val file = File(root, "photo.jpg").apply { writeBytes(TEST_BYTES) }
            val result = preflightCaptureRecoveryMedia(
                listOf(source(file, TEST_BYTES).copy(mimeType = "application/octet-stream")),
                root,
            )
            assertCode(CaptureRecoveryPreflightFailureCode.UnsupportedMediaMimeType, result)
        }
    }

    @Test
    fun rejectsDuplicateVerifiedMediaContentIdentityEvenWithDifferentPathsAndIds() {
        withRoot { root ->
            val first = File(root, "photo-1.jpg").apply { writeBytes(TEST_BYTES) }
            val second = File(root, "photo-2.jpg").apply { writeBytes(TEST_BYTES) }
            val result = preflightCaptureRecoveryMedia(
                listOf(
                    source(first, TEST_BYTES).copy(sourceMediaId = "media-1", position = 0),
                    source(second, TEST_BYTES).copy(
                        sourceMediaId = "media-2",
                        position = 1,
                        mimeType = "image/png",
                    ),
                ),
                root,
            )
            assertCode(CaptureRecoveryPreflightFailureCode.DuplicateMediaContentIdentity, result)
        }
    }

    @Test
    fun canonicalManifestDigestIgnoresEquivalentLocalPathRepresentations() {
        val capture = CaptureEntity(
            id = "capture",
            workspaceId = "source",
            locationId = "location",
            mode = CaptureMode.Snap.name,
            title = "A photo",
            textNote = null,
            photoPath = "/private/a.jpg",
            audioPath = null,
            quantity = null,
            createdAt = 1L,
            updatedAt = 1L,
            syncState = "Pending",
        )
        val first = CaptureRecoverySourceMedia(
            sourceMediaId = "media",
            workspaceId = "source",
            mediaKind = "photo",
            position = 0,
            path = "/private/a.jpg",
            mimeType = "image/jpeg",
            storedSha256 = "a".repeat(64),
            storedByteSize = 10L,
        )
        val moved = first.copy(path = "/private/recovered/a.jpg")
        assertEquals(
            recoveryManifestSha256(capture, "location", listOf(first)),
            recoveryManifestSha256(capture, "location", listOf(moved)),
        )
    }

    @Test
    fun changedFileAfterFirstPreflightIsRejectedBeforeUpload() {
        withRoot { root ->
            val firstBytes = TEST_BYTES
            val secondBytes = byteArrayOf(4, 4, 4, 4, 4, 4)
            val first = File(root, "first.jpg").apply { writeBytes(firstBytes) }
            val second = File(root, "second.jpg").apply { writeBytes(secondBytes) }
            val media = listOf(
                source(first, firstBytes).copy(sourceMediaId = "media-1"),
                source(second, secondBytes).copy(sourceMediaId = "media-2"),
            )
            // Preflight when the upload begins.
            assertTrue(
                preflightCaptureRecoveryMedia(media, root) is
                    CaptureRecoveryPreflightResult.Ready,
            )
            // Same-size replacement keeps the stat length; only the digest catches it.
            first.writeBytes(byteArrayOf(9, 8, 7, 5, 3, 2))
            val rejected = verifyRecoveryMediaBeforeUpload(media, "media-1", root)
            assertEquals(
                CaptureRecoveryPreflightFailureCode.MediaDigestMismatch,
                (rejected as CaptureRecoveryPreflightResult.Rejected).code,
            )
            assertTrue(
                verifyRecoveryMediaBeforeUpload(media, "media-2", root) is
                    CaptureRecoveryPreflightResult.Ready,
            )
            second.writeBytes(secondBytes + byteArrayOf(13))
            val sizeRejected = verifyRecoveryMediaBeforeUpload(media, "media-2", root)
            assertEquals(
                CaptureRecoveryPreflightFailureCode.MediaSizeMismatch,
                (sizeRejected as CaptureRecoveryPreflightResult.Rejected).code,
            )
        }
    }

    @Test
    fun unchangedManifestHashesEachFileOnceDuringItsOwnUpload() {
        withRoot { root ->
            val files = (1..3).map { index ->
                File(root, "photo-$index.jpg").apply {
                    writeBytes(TEST_BYTES + byteArrayOf(index.toByte()))
                }
            }
            val media = files.mapIndexed { index, file ->
                source(file, file.readBytes()).copy(sourceMediaId = "media-$index")
            }
            val hashes = mutableMapOf<String, Int>()
            val hashReader: (File) -> String = { file ->
                hashes.merge(file.name, 1, Int::plus)
                sha256(file.readBytes())
            }
            assertTrue(
                preflightCaptureRecoveryMedia(media, root, hashReader) is
                    CaptureRecoveryPreflightResult.Ready,
            )
            assertEquals(files.associate { it.name to 1 }, hashes)
            media.forEachIndexed { index, selected ->
                val before = hashes.toMap()
                assertTrue(
                    verifyRecoveryMediaBeforeUpload(
                        media,
                        selected.sourceMediaId,
                        root,
                        hashReader,
                    ) is CaptureRecoveryPreflightResult.Ready,
                )
                // Each upload re-verifies only its own file instead of the whole manifest.
                assertEquals(
                    before.mapValues { (name, count) ->
                        if (name == files[index].name) count + 1 else count
                    },
                    hashes,
                )
            }
            assertEquals(files.size * 2, hashes.values.sum())
        }
    }

    @Test
    fun rejectsAnUnavailablePrivateRoot() {
        val result = preflightCaptureRecoveryMedia(
            listOf(
                CaptureRecoverySourceMedia(
                    sourceMediaId = "media",
                    workspaceId = "workspace",
                    mediaKind = "photo",
                    position = 0,
                    path = "/data/user/0/io.github.lukaszliniewicz.pandary/files/photo.jpg",
                    mimeType = "image/jpeg",
                    storedSha256 = "0".repeat(64),
                    storedByteSize = TEST_BYTES.size.toLong(),
                ),
            ),
            null,
        )
        assertCode(CaptureRecoveryPreflightFailureCode.AppPrivateRootUnavailable, result)
    }

    private fun source(file: File, bytes: ByteArray?, size: Long? = bytes?.size?.toLong()) =
        CaptureRecoverySourceMedia(
            sourceMediaId = "media-${file.name}",
            workspaceId = "workspace",
            mediaKind = "photo",
            position = 0,
            path = file.path,
            mimeType = "image/jpeg",
            storedSha256 = bytes?.let { sha256(it) },
            storedByteSize = size,
        )

    private fun assertCode(
        expected: CaptureRecoveryPreflightFailureCode,
        result: CaptureRecoveryPreflightResult,
    ) {
        val rejected = result as CaptureRecoveryPreflightResult.Rejected
        assertEquals(expected, rejected.code)
    }

    private fun withRoot(block: (File) -> Unit) {
        val root = Files.createTempDirectory("pandary-recovery-root").toFile()
        try {
            block(root)
        } finally {
            root.deleteRecursively()
        }
    }

    private fun sha256(bytes: ByteArray): String =
        java.security.MessageDigest.getInstance("SHA-256").digest(bytes).joinToString("") {
            "%02x".format(it)
        }

    private companion object {
        val TEST_BYTES = byteArrayOf(1, 2, 3, 5, 8, 13)
    }
}
