package io.github.lukaszliniewicz.pandary.data

import io.github.lukaszliniewicz.pandary.domain.CaptureRecoveryPreflightFailureCode
import java.io.File
import java.nio.file.Files
import java.nio.file.LinkOption
import java.nio.file.Path
import java.nio.file.Paths
import java.security.MessageDigest

/** Internal source-media input; paths never leave the local recovery row. */
internal data class CaptureRecoverySourceMedia(
    val sourceMediaId: String,
    val workspaceId: String?,
    val mediaKind: String,
    val position: Int,
    val path: String,
    val mimeType: String,
    val storedSha256: String?,
    val storedByteSize: Long?,
)

internal sealed interface CaptureRecoveryPreflightResult {
    data class Ready(val media: List<CaptureRecoverySourceMedia>) : CaptureRecoveryPreflightResult

    data class Rejected(
        val code: CaptureRecoveryPreflightFailureCode,
        val mediaKind: String? = null,
        val position: Int? = null,
    ) : CaptureRecoveryPreflightResult
}

/**
 * Verifies every source original against the app-private root and stored
 * metadata. A null metadata field is never repaired here: it is an explicit
 * preflight failure for the caller to show or log.
 */
internal fun preflightCaptureRecoveryMedia(
    media: List<CaptureRecoverySourceMedia>,
    appPrivateRoot: File?,
    hashReader: (File) -> String = ::sha256File,
): CaptureRecoveryPreflightResult {
    if (media.isEmpty()) return CaptureRecoveryPreflightResult.Ready(emptyList())
    val lexicalRoot = appPrivateRoot?.absoluteFile
    val root = lexicalRoot?.let { runCatching { it.canonicalFile }.getOrNull() }
        ?: return CaptureRecoveryPreflightResult.Rejected(
            CaptureRecoveryPreflightFailureCode.AppPrivateRootUnavailable,
        )
    if (!root.isDirectory) {
        return CaptureRecoveryPreflightResult.Rejected(
            CaptureRecoveryPreflightFailureCode.AppPrivateRootUnavailable,
        )
    }
    val lexicalRootPath = lexicalRoot.toPath().normalize()
    val lexicalRootPrefix = lexicalRootPath.toString().trimEnd(File.separatorChar) + File.separator
    val canonicalRootPath = root.toPath()
    val canonicalRootPrefix =
        canonicalRootPath.toString().trimEnd(File.separatorChar) + File.separator

    media.forEach { source ->
        if (!isSupportedRecoveryMime(source.mediaKind, source.mimeType)) {
            return CaptureRecoveryPreflightResult.Rejected(
                CaptureRecoveryPreflightFailureCode.UnsupportedMediaMimeType,
                source.mediaKind,
                source.position,
            )
        }
        val sha = source.storedSha256?.trim()?.lowercase()
        val size = source.storedByteSize
        if (sha.isNullOrBlank() || !sha.matches(SHA256_PATTERN) || size == null || size < 0L) {
            return CaptureRecoveryPreflightResult.Rejected(
                CaptureRecoveryPreflightFailureCode.MissingStoredMediaMetadata,
                source.mediaKind,
                source.position,
            )
        }

        val lexicalCandidate = resolveAppPrivatePath(
            lexicalRootPath,
            lexicalRootPrefix,
            source.path,
        )
            ?: return CaptureRecoveryPreflightResult.Rejected(
                CaptureRecoveryPreflightFailureCode.UnsafeMediaPath,
                source.mediaKind,
                source.position,
            )
        if (containsSymbolicLink(lexicalRootPath, lexicalCandidate.toPath())) {
            return CaptureRecoveryPreflightResult.Rejected(
                CaptureRecoveryPreflightFailureCode.SymlinkMediaPath,
                source.mediaKind,
                source.position,
            )
        }
        val candidate = runCatching { lexicalCandidate.canonicalFile }.getOrNull()
            ?: return CaptureRecoveryPreflightResult.Rejected(
                CaptureRecoveryPreflightFailureCode.UnsafeMediaPath,
                source.mediaKind,
                source.position,
            )
        if (
            candidate.path != canonicalRootPath.toString() &&
            !candidate.path.startsWith(canonicalRootPrefix)
        ) {
            return CaptureRecoveryPreflightResult.Rejected(
                CaptureRecoveryPreflightFailureCode.UnsafeMediaPath,
                source.mediaKind,
                source.position,
            )
        }
        if (!Files.exists(candidate.toPath(), LinkOption.NOFOLLOW_LINKS)) {
            return CaptureRecoveryPreflightResult.Rejected(
                CaptureRecoveryPreflightFailureCode.MissingMediaFile,
                source.mediaKind,
                source.position,
            )
        }
        if (!Files.isRegularFile(candidate.toPath(), LinkOption.NOFOLLOW_LINKS)) {
            return CaptureRecoveryPreflightResult.Rejected(
                CaptureRecoveryPreflightFailureCode.NonRegularMediaFile,
                source.mediaKind,
                source.position,
            )
        }
        if (candidate.length() != size) {
            return CaptureRecoveryPreflightResult.Rejected(
                CaptureRecoveryPreflightFailureCode.MediaSizeMismatch,
                source.mediaKind,
                source.position,
            )
        }
        val actualSha = runCatching { hashReader(candidate).trim().lowercase() }.getOrNull()
        if (actualSha == null || actualSha != sha) {
            return CaptureRecoveryPreflightResult.Rejected(
                CaptureRecoveryPreflightFailureCode.MediaDigestMismatch,
                source.mediaKind,
                source.position,
            )
        }
    }
    val verifiedMedia = media.map { source ->
        val lexical = resolveAppPrivatePath(lexicalRootPath, lexicalRootPrefix, source.path)
            ?: return CaptureRecoveryPreflightResult.Rejected(
                CaptureRecoveryPreflightFailureCode.UnsafeMediaPath,
                source.mediaKind,
                source.position,
            )
        source.copy(
            // Keep the normalized app-root spelling. Android may expose the
            // same directory as /data/user/0 while canonicalFile reports
            // /data/data; persisting the latter would fail the next lexical
            // containment check even though canonical containment succeeded.
            path = lexical.absolutePath,
            mimeType = normalizedRecoveryMime(source.mimeType),
            storedSha256 = source.storedSha256!!.trim().lowercase(),
            storedByteSize = source.storedByteSize,
        )
    }
    val duplicate = verifiedMedia
        .groupBy { source -> source.storedSha256!!.trim().lowercase() }
        .values
        .firstOrNull { it.size > 1 }
        ?.last()
    if (duplicate != null) {
        return CaptureRecoveryPreflightResult.Rejected(
            CaptureRecoveryPreflightFailureCode.DuplicateMediaContentIdentity,
            duplicate.mediaKind,
            duplicate.position,
        )
    }
    return CaptureRecoveryPreflightResult.Ready(verifiedMedia)
}

/**
 * Re-verifies only the media an upload is about to send. The full manifest was
 * checked when the plan was created; re-hashing all of it before every upload
 * made an N-media recovery cost N+1 passes. Re-checking the one file here keeps
 * the time-of-check/time-of-use guarantee: bytes changed since the first
 * preflight are still rejected before they are sent.
 */
internal fun verifyRecoveryMediaBeforeUpload(
    media: List<CaptureRecoverySourceMedia>,
    mediaId: String,
    appPrivateRoot: File?,
    hashReader: (File) -> String = ::sha256File,
): CaptureRecoveryPreflightResult {
    val selected = media.filter { it.sourceMediaId == mediaId }
    if (selected.size != 1) {
        return CaptureRecoveryPreflightResult.Rejected(
            CaptureRecoveryPreflightFailureCode.UnexpectedMedia,
        )
    }
    return preflightCaptureRecoveryMedia(selected, appPrivateRoot, hashReader)
}

private val SUPPORTED_RECOVERY_MIME_TYPES = setOf(
    "image/jpeg",
    "image/png",
    "image/webp",
    "image/heic",
    "image/heif",
    "audio/mp4",
    "audio/mpeg",
    "audio/wav",
    "audio/x-wav",
    "audio/ogg",
    "audio/flac",
)

internal fun isSupportedRecoveryMime(mediaKind: String, mimeType: String): Boolean {
    val mime = normalizedRecoveryMime(mimeType)
    if (mime !in SUPPORTED_RECOVERY_MIME_TYPES) return false
    return when (mediaKind) {
        "photo" -> mime.startsWith("image/")
        "audio" -> mime.startsWith("audio/")
        else -> false
    }
}

private fun normalizedRecoveryMime(mimeType: String): String =
    when (val normalized = mimeType.trim().lowercase()) {
        "audio/x-wav" -> "audio/wav"
        else -> normalized
    }

private fun resolveAppPrivatePath(root: Path, rootPrefix: String, rawPath: String): File? {
    val path = rawPath.trim().takeIf(String::isNotEmpty) ?: return null
    val suppliedPath = runCatching { Paths.get(path) }.getOrNull() ?: return null
    val candidate = (
        if (suppliedPath.isAbsolute) {
            suppliedPath
        } else {
            root.resolve(
                suppliedPath,
            )
        }
        ).normalize()
    val lexicalPath = candidate.toString()
    if (lexicalPath != root.toString() && !lexicalPath.startsWith(rootPrefix)) return null
    return candidate.toFile()
}

private fun containsSymbolicLink(root: Path, candidate: Path): Boolean {
    val relative = runCatching { root.relativize(candidate) }.getOrNull() ?: return true
    var current = root
    relative.forEach { component ->
        current = current.resolve(component)
        if (Files.isSymbolicLink(current)) return true
    }
    return false
}

private val SHA256_PATTERN = Regex("[0-9a-f]{64}")

internal fun sha256File(file: File): String {
    val digest = MessageDigest.getInstance("SHA-256")
    file.inputStream().use { input ->
        val buffer = ByteArray(DEFAULT_BUFFER_SIZE)
        while (true) {
            val count = input.read(buffer)
            if (count < 0) break
            digest.update(buffer, 0, count)
        }
    }
    return digest.digest().joinToString("") { byte -> "%02x".format(byte) }
}
