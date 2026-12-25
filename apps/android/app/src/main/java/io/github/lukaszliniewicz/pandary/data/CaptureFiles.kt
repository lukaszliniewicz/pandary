package io.github.lukaszliniewicz.pandary.data

import android.content.Context
import java.io.File

class CaptureFiles(context: Context) {
    private val photoDirectory = File(context.filesDir, "captures/photos").apply { mkdirs() }
    private val audioDirectory = File(context.filesDir, "captures/audio").apply { mkdirs() }

    fun photoFile(captureId: String, position: Int = 0): File = File(
        photoDirectory,
        if (position == 0) "$captureId.jpg" else "$captureId-${position + 1}.jpg",
    )

    fun audioFile(captureId: String): File = File(audioDirectory, "$captureId.m4a")

    fun audioReadyMarker(captureId: String): File = File(audioDirectory, "$captureId.m4a.ready")

    /**
     * A stopped replacement recording is held in a distinct attempt file until the draft points
     * at it durably. Its marker contains only the app-owned filename, never an arbitrary path.
     */
    fun voiceAttemptMarker(captureId: String): File =
        voiceAttemptMarkerFile(audioDirectory, captureId)

    /** Protects a stopped-but-not-yet-persisted recording and its completion marker. */
    fun draftAudioRecoveryPaths(captureIds: Collection<String>): Set<String> = captureIds
        .flatMapTo(mutableSetOf()) { id ->
            val legacyMarker = audioReadyMarker(id)
            val legacy = if (legacyMarker.isFile) {
                listOf(audioFile(id).absolutePath, legacyMarker.absolutePath)
            } else {
                emptyList()
            }
            legacy + recoverableVoiceAttemptPaths(audioDirectory, id)
        }

    fun deleteOrphans(referencedPaths: Set<String>): Int = deleteOrphanedCaptureFiles(
        directories = listOf(photoDirectory, audioDirectory),
        referencedPaths = referencedPaths,
    )

    /**
     * Removes only direct app-owned capture files after their draft rows have committed
     * deletion.  Callers receive these paths from [PandaryRepository.discardCaptureDraft];
     * a crash before this best-effort cleanup is recovered by [deleteOrphans] at startup.
     */
    fun deleteDiscardedDraftFiles(paths: Collection<String>): Int = deleteDirectCaptureFiles(
        directories = listOf(photoDirectory, audioDirectory),
        paths = paths,
    )

    fun deleteDraftAudioRecovery(captureId: String): Int = deleteDiscardedDraftFiles(
        listOf(
            audioFile(captureId).absolutePath,
            audioReadyMarker(captureId).absolutePath,
            voiceAttemptMarker(captureId).absolutePath,
        ) + recoverableVoiceAttemptPaths(audioDirectory, captureId)
            .filterNot { it == voiceAttemptMarker(captureId).absolutePath },
    )
}

internal fun voiceAttemptMarkerFile(audioDirectory: File, captureId: String): File =
    File(audioDirectory, "$captureId.voice-attempt.ready")

internal fun isVoiceAttemptFileFor(
    captureId: String,
    candidate: File,
    audioDirectory: File,
): Boolean = runCatching {
    val directAudioDirectory = audioDirectory.canonicalFile
    val directCandidate = candidate.canonicalFile
    directCandidate.parentFile == directAudioDirectory &&
        directCandidate.name.startsWith("$captureId-voice-") &&
        directCandidate.name.endsWith(".m4a")
}.getOrDefault(false)

/**
 * Returns only a marker-paired, direct app-private attempt for the matching capture identity.
 * A malformed marker is deliberately ignored rather than treated as a path authority.
 */
internal fun recoverableVoiceAttemptFile(audioDirectory: File, captureId: String): File? {
    val marker = voiceAttemptMarkerFile(audioDirectory, captureId)
    val filename = runCatching { marker.readText().trim() }.getOrNull()
        ?.takeIf { it.isNotBlank() && it.lines().size == 1 }
        ?: return null
    val candidate = File(audioDirectory, filename)
    return candidate.takeIf {
        it.isFile && it.length() > 0L && isVoiceAttemptFileFor(captureId, it, audioDirectory)
    }
}

internal fun recoverableVoiceAttemptPaths(audioDirectory: File, captureId: String): Set<String> {
    val marker = voiceAttemptMarkerFile(audioDirectory, captureId)
    val candidate = recoverableVoiceAttemptFile(audioDirectory, captureId) ?: return emptySet()
    return setOf(candidate.absolutePath, marker.absolutePath)
}

internal fun deleteDirectCaptureFiles(directories: List<File>, paths: Collection<String>): Int {
    val allowedDirectories = directories.mapTo(mutableSetOf()) { it.canonicalFile }
    return paths
        .asSequence()
        .map(::File)
        .map { it.canonicalFile }
        .filter { candidate ->
            val parentDirectory = candidate.parentFile?.canonicalFile
            candidate.isFile && parentDirectory != null && parentDirectory in allowedDirectories
        }
        .distinct()
        .count { candidate -> candidate.delete() }
}

internal fun deleteOrphanedCaptureFiles(
    directories: List<File>,
    referencedPaths: Set<String>,
): Int {
    val referenced = referencedPaths.mapTo(mutableSetOf()) { File(it).canonicalPath }
    var deleted = 0
    directories.forEach { directory ->
        val canonicalDirectory = directory.canonicalFile
        directory.listFiles().orEmpty().forEach { candidate ->
            if (!candidate.isFile ||
                candidate.canonicalFile.parentFile != canonicalDirectory
            ) {
                return@forEach
            }
            if (candidate.canonicalPath in referenced) return@forEach
            if (candidate.delete()) deleted += 1
        }
    }
    return deleted
}
