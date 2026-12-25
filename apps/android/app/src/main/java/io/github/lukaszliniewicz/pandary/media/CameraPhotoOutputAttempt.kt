package io.github.lukaszliniewicz.pandary.media

import io.github.lukaszliniewicz.pandary.text.t
import java.io.File
import java.nio.file.Files
import java.nio.file.StandardCopyOption.ATOMIC_MOVE
import java.nio.file.StandardCopyOption.REPLACE_EXISTING
import java.util.concurrent.atomic.AtomicBoolean

/**
 * Owns the temporary file for exactly one CameraX capture request.
 *
 * The requested [target] is never handed to CameraX and is only replaced by [promote]. A late
 * callback that has already been cancelled can therefore remove only [temporary], never a newer
 * capture that happens to use the same target name.
 */
internal class CameraPhotoOutputAttempt private constructor(
    val target: File,
    val temporary: File,
) {
    private val terminalActionClaimed = AtomicBoolean(false)

    /**
     * Atomically replaces [target] with this attempt's completed temporary file.
     *
     * Returns null when cancellation or another callback already claimed this attempt. A failed
     * promotion leaves the existing target untouched and removes the temporary file.
     */
    fun promote(): Result<File>? {
        if (!terminalActionClaimed.compareAndSet(false, true)) return null

        return runCatching {
            Files.move(temporary.toPath(), target.toPath(), ATOMIC_MOVE, REPLACE_EXISTING)
            target
        }.onFailure {
            temporary.delete()
        }
    }

    /** Removes only this attempt's temporary file, never [target]. */
    fun discard() {
        if (terminalActionClaimed.compareAndSet(false, true)) {
            temporary.delete()
        }
    }

    companion object {
        fun create(target: File): CameraPhotoOutputAttempt {
            val parent = requireNotNull(target.parentFile) {
                t("Photo output must have an app-owned parent directory")
            }
            check(parent.mkdirs() || parent.isDirectory) {
                t(
                    "Could not create photo output directory: {directory}",
                    "directory" to parent,
                )
            }

            val temporary = File.createTempFile(
                ".pandary-camera-",
                ".pending",
                parent,
            )
            return CameraPhotoOutputAttempt(target = target, temporary = temporary)
        }
    }
}
