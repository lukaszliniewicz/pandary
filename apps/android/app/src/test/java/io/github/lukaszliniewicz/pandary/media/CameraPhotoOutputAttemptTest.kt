package io.github.lukaszliniewicz.pandary.media

import java.io.File
import java.nio.file.Files
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotEquals
import org.junit.Assert.assertTrue
import org.junit.Test

class CameraPhotoOutputAttemptTest {
    @Test
    fun cancelledAttemptCleanupCannotDeleteANewerPromotedTarget() {
        val outputDirectory = Files.createTempDirectory("pandary-camera-output").toFile()
        try {
            val target = File(outputDirectory, "capture.jpg").apply { writeText("previous") }
            val cancelledAttempt = CameraPhotoOutputAttempt.create(target)
                .also { it.temporary.writeText("cancelled") }
            val acknowledgedAttempt = CameraPhotoOutputAttempt.create(target)
                .also { it.temporary.writeText("acknowledged") }

            assertEquals(target, acknowledgedAttempt.promote()!!.getOrThrow())
            cancelledAttempt.discard()

            assertEquals("acknowledged", target.readText())
            assertFalse(cancelledAttempt.temporary.exists())
            assertFalse(acknowledgedAttempt.temporary.exists())
        } finally {
            outputDirectory.deleteRecursively()
        }
    }

    @Test
    fun discardedAttemptOnlyRemovesItsTemporaryFile() {
        val outputDirectory = Files.createTempDirectory("pandary-camera-output").toFile()
        try {
            val target = File(outputDirectory, "capture.jpg").apply { writeText("saved") }
            val attempt = CameraPhotoOutputAttempt.create(target)
                .also { it.temporary.writeText("incomplete") }

            assertEquals(target.parentFile, attempt.temporary.parentFile)
            assertNotEquals(target, attempt.temporary)
            attempt.discard()

            assertEquals("saved", target.readText())
            assertTrue(target.exists())
            assertFalse(attempt.temporary.exists())
        } finally {
            outputDirectory.deleteRecursively()
        }
    }
}
