package io.github.lukaszliniewicz.pandary.media

import java.io.File
import java.nio.file.Files
import java.security.MessageDigest
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class ThumbnailCacheTest {
    private val tileRequest = ThumbnailDecodeRequest(
        maxLongSidePx = 640,
        minShortSidePx = 160,
    )

    @Test
    fun thumbnailKeyIsStableForTheSameFileAndChangesWithSizeMtimeAndRequest() {
        withTempDir { root ->
            val file = File(root, "photo.jpg").apply { writeBytes(byteArrayOf(1, 2, 3)) }
            val first = thumbnailCacheKey(file, tileRequest)
            assertNotNull(first)
            assertEquals(first, thumbnailCacheKey(file, tileRequest))
            assertEquals(
                first,
                thumbnailCacheKey(File(root, "./photo.jpg"), tileRequest),
            )
            assertNotEquals(
                first,
                thumbnailCacheKey(file, tileRequest.copy(minShortSidePx = 200)),
            )

            val cache = BoundedLruCache<ThumbnailCacheKey, String>(maxEntries = 4)
            cache.put(requireNotNull(first), "decoded")
            assertEquals("decoded", cache.get(requireNotNull(thumbnailCacheKey(file, tileRequest))))

            file.setLastModified(file.lastModified() + 5_000L)
            val changedMtime = thumbnailCacheKey(file, tileRequest)
            assertNotEquals(first, changedMtime)
            assertNull(cache.get(requireNotNull(changedMtime)))

            file.writeBytes(byteArrayOf(1, 2, 3, 4))
            val changedSize = thumbnailCacheKey(file, tileRequest)
            assertNotEquals(changedMtime, changedSize)
            assertNull(cache.get(requireNotNull(changedSize)))
        }
    }

    @Test
    fun exifOrientedAndRawDecodeKindsNeverShareACacheEntry() {
        withTempDir { root ->
            val file = File(root, "photo.jpg").apply { writeBytes(byteArrayOf(1, 2, 3)) }
            val orientedRequest = tileRequest.copy(
                decodeKind = ThumbnailDecodeKind.ExifOriented,
            )
            val rawRequest = tileRequest.copy(decodeKind = ThumbnailDecodeKind.Raw)
            val orientedKey = requireNotNull(thumbnailCacheKey(file, orientedRequest))
            val rawKey = requireNotNull(thumbnailCacheKey(file, rawRequest))
            assertNotEquals(orientedKey, rawKey)

            val cache = BoundedLruCache<ThumbnailCacheKey, String>(maxEntries = 4)
            cache.put(orientedKey, "oriented")
            assertEquals("oriented", cache.get(orientedKey))
            assertNull(cache.get(rawKey))
        }
    }

    @Test
    fun samplingKeepsTheShortSideAtLeastTheTilePixelsAndRespectsTheCap() {
        val coverRequest = ThumbnailDecodeRequest(
            maxLongSidePx = 1_600,
            minShortSidePx = tilePixels(58f, 2.625f),
        )
        val splitRequest = ThumbnailDecodeRequest(
            maxLongSidePx = 640,
            minShortSidePx = tilePixels(54f, 2.625f),
        )
        val listRequest = ThumbnailDecodeRequest(
            maxLongSidePx = 640,
            minShortSidePx = tilePixels(58f, 3f),
        )
        listOf(coverRequest, splitRequest, listRequest).forEach { request ->
            val sample = sampleSizeFor(4032, 3024, request)
            val shortSide = 3024 / sample
            val longSide = 4032 / sample
            assertTrue(
                "sample $sample keeps short side $shortSide",
                shortSide >= request.minShortSidePx,
            )
            assertTrue(
                "sample $sample keeps long side $longSide",
                longSide <= request.maxLongSidePx,
            )
        }
        assertEquals(16, sampleSizeFor(4032, 3024, splitRequest))

        // A very wide image cannot satisfy both; the old long-side cap wins.
        val capped = sampleSizeFor(
            12_000,
            1_000,
            ThumbnailDecodeRequest(maxLongSidePx = 640, minShortSidePx = 160),
        )
        assertTrue(12_000 / capped <= 640)
    }

    @Test
    fun verificationCacheRehashesOnlyAfterFileStatChanges() {
        withTempRoot { root ->
            val bytes = byteArrayOf(1, 2, 3, 5, 8, 13)
            val file = File(root, "captures/photos/photo.jpg").apply {
                parentFile!!.mkdirs()
                writeBytes(bytes)
            }
            val digest = sha256(bytes)
            var verifications = 0
            val verify: (String, String, Long, File) -> File? = { path, sha, size, dir ->
                verifications += 1
                verifyCapturePhotoFile(path, sha, size, dir)
            }
            assertNotNull(
                verifyCapturePhotoFileCached(
                    file.path,
                    digest,
                    bytes.size.toLong(),
                    root,
                    tileRequest,
                    verify,
                ),
            )
            // Same key: no re-verification, so the row can re-enter composition without hashing.
            assertNotNull(
                verifyCapturePhotoFileCached(
                    file.path,
                    digest,
                    bytes.size.toLong(),
                    root,
                    tileRequest,
                    verify,
                ),
            )
            assertEquals(1, verifications)

            file.setLastModified(file.lastModified() + 5_000L)
            assertNotNull(
                verifyCapturePhotoFileCached(
                    file.path,
                    digest,
                    bytes.size.toLong(),
                    root,
                    tileRequest,
                    verify,
                ),
            )
            assertEquals(2, verifications)

            // A different expected digest must not reuse a cached verification result.
            assertNull(
                verifyCapturePhotoFileCached(
                    file.path,
                    "0".repeat(64),
                    bytes.size.toLong(),
                    root,
                    tileRequest,
                    verify,
                ),
            )
            assertEquals(3, verifications)
        }
    }

    @Test
    fun verificationResultIsNotCachedWhenTheFileChangesDuringVerification() {
        withTempRoot { root ->
            val bytes = byteArrayOf(1, 2, 3, 5, 8, 13)
            val file = File(root, "captures/photos/photo.jpg").apply {
                parentFile!!.mkdirs()
                writeBytes(bytes)
            }
            val digest = sha256(bytes)
            var verifications = 0
            val mutatingVerify: (String, String, Long, File) -> File? = { path, sha, size, dir ->
                verifications += 1
                val verified = verifyCapturePhotoFile(path, sha, size, dir)
                if (verifications == 1) {
                    // Change the stat after verification so the result must not be cached.
                    file.setLastModified(file.lastModified() + 5_000L)
                }
                verified
            }
            assertNotNull(
                verifyCapturePhotoFileCached(
                    file.path,
                    digest,
                    bytes.size.toLong(),
                    root,
                    tileRequest,
                    mutatingVerify,
                ),
            )
            assertNotNull(
                verifyCapturePhotoFileCached(
                    file.path,
                    digest,
                    bytes.size.toLong(),
                    root,
                    tileRequest,
                    mutatingVerify,
                ),
            )
            assertEquals(2, verifications)
        }
    }

    @Test
    fun boundedCacheEvictsLeastRecentlyUsedAndOverWeightEntries() {
        val byCount = BoundedLruCache<String, String>(maxEntries = 2)
        byCount.put("a", "A")
        byCount.put("b", "B")
        assertEquals("A", byCount.get("a"))
        byCount.put("c", "C")
        assertEquals(2, byCount.size())
        assertEquals("A", byCount.get("a"))
        assertEquals("C", byCount.get("c"))
        assertNull(byCount.get("b"))

        val byWeight = BoundedLruCache<String, String>(
            maxEntries = 10,
            maxWeight = 6,
            weightOf = String::length,
        )
        byWeight.put("a", "AAA")
        byWeight.put("b", "BBB")
        assertEquals(2, byWeight.size())
        byWeight.put("c", "CC")
        assertEquals(2, byWeight.size())
        assertNull(byWeight.get("a"))
        assertEquals("BBB", byWeight.get("b"))
        assertEquals("CC", byWeight.get("c"))
    }

    private fun withTempRoot(block: (File) -> Unit) {
        val root = Files.createTempDirectory("pandary-thumbnail-root").toFile()
        try {
            block(root)
        } finally {
            root.deleteRecursively()
        }
    }

    private fun withTempDir(block: (File) -> Unit) = withTempRoot(block)

    private fun sha256(bytes: ByteArray): String =
        MessageDigest.getInstance("SHA-256").digest(bytes).joinToString("") { "%02x".format(it) }
}
