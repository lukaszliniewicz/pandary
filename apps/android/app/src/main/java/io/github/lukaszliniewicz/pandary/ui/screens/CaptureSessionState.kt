package io.github.lukaszliniewicz.pandary.ui.screens

import io.github.lukaszliniewicz.pandary.domain.CaptureDraft
import io.github.lukaszliniewicz.pandary.domain.CaptureMode
import io.github.lukaszliniewicz.pandary.domain.CaptureProcessingTiming
import io.github.lukaszliniewicz.pandary.domain.CaptureRecord
import io.github.lukaszliniewicz.pandary.text.t

internal val CaptureMode.cameraFirstLabel: String
    get() = when (this) {
        CaptureMode.Snap -> t("Photo")
        CaptureMode.SnapAndSpeak -> t("Photo + voice")
        CaptureMode.SnapAndWrite -> t("Photo + note")
        CaptureMode.Speak -> t("Voice")
        CaptureMode.Write -> t("Note")
    }

internal val CaptureMode.cameraFirstInstruction: String
    get() = when (this) {
        // The default photo mode needs no standing instruction: it is in Camera help.
        CaptureMode.Snap -> ""

        CaptureMode.SnapAndSpeak -> t("Take a photo, then speak—or add voice whenever it helps.")

        CaptureMode.SnapAndWrite -> t("Take a photo, then add a short note whenever it helps.")

        CaptureMode.Speak -> t("Use Voice to record; photos and notes can join the same item.")

        CaptureMode.Write -> t("Use Note to write; photos and voice can join the same item.")
    }

internal fun CaptureMode.usesLiveCamera(): Boolean = when (this) {
    // Modes are initial presentation presets. The unified evidence session always keeps the
    // camera available, so a voice or note preset never blocks adding a photograph later.
    CaptureMode.Snap,
    CaptureMode.SnapAndSpeak,
    CaptureMode.SnapAndWrite,
    CaptureMode.Speak,
    CaptureMode.Write,
    -> true
}

/** A voice-only identity may exist before recording, but it is not valid evidence yet. */
internal fun CaptureRecord.isEmptyVoiceDraft(): Boolean = mode == CaptureMode.Speak &&
    audioPath.isNullOrBlank() &&
    photoPaths.isEmpty() &&
    textNote.isNullOrBlank()

/** Settings changes belong to the acknowledged draft instead of leaking into the next item. */
internal fun CaptureRecord.withAmendedSessionSettings(
    processingTiming: CaptureProcessingTiming = this.processingTiming,
    quantity: Int? = this.quantity,
): CaptureRecord = copy(
    processingTiming = processingTiming,
    quantity = quantity,
)

/** Keep the durable voice evidence attached while a voice review returns to camera. */
internal fun CaptureRecord.withPersistedVoice(audioPath: String): CaptureRecord = copy(
    audioPath = audioPath,
).withModeForAcknowledgedEvidence()

/**
 * The exact state transition for a staged voice replacement.  The caller persists
 * [draftAfterPersistence] first, then may delete [previousAudioPath] after that acknowledgement.
 */
internal data class VoiceReplacementPersistence(
    private val existingDraft: CaptureRecord,
    private val replacementAudioPath: String,
) {
    val draftAfterPersistence: CaptureRecord
        get() = existingDraft.withPersistedVoice(replacementAudioPath)

    val previousAudioPath: String?
        get() = existingDraft.audioPath?.takeIf { it != replacementAudioPath }
}

/** Appending a photo never changes the acknowledged evidence already on the draft. */
internal fun CaptureRecord.withAppendedPhoto(photoPath: String): CaptureRecord = copy(
    photoPaths = photoPaths + photoPath,
)

/** Whether somebody said or wrote something about it, which can also be a request. */
internal fun CaptureRecord.hasWords(): Boolean = audioPath != null || !textNote.isNullOrBlank()

internal fun CaptureRecord.asksWithoutWords(): Boolean =
    processingTiming == CaptureProcessingTiming.Request && !hasWords()

/** Durable evidence is finalizable whenever at least one acknowledged source is present. */
internal fun CaptureRecord.hasAcknowledgedEvidence(): Boolean =
    photoPaths.isNotEmpty() || !audioPath.isNullOrBlank() || !textNote.isNullOrBlank()

/**
 * Selects the compatible legacy mode for the evidence already attached to a single durable
 * draft.  Extra evidence is retained: the mode only encodes the minimum required source for
 * validation, not the full set of attachments.
 */
internal fun CaptureRecord.withModeForAcknowledgedEvidence(): CaptureRecord = copy(
    mode = when {
        photoPaths.isNotEmpty() && !audioPath.isNullOrBlank() -> CaptureMode.SnapAndSpeak
        photoPaths.isNotEmpty() && !textNote.isNullOrBlank() -> CaptureMode.SnapAndWrite
        photoPaths.isNotEmpty() -> CaptureMode.Snap
        !audioPath.isNullOrBlank() -> CaptureMode.Speak
        !textNote.isNullOrBlank() -> CaptureMode.Write
        else -> mode
    },
)

/** A marker lets a stopped recording be restored without treating it as already persisted. */
internal enum class RecoverableVoiceRetry {
    PhotoVoice,
    VoiceOnly,
}

internal fun CaptureRecord.recoverableVoiceRetry(
    hasRecoverableAudio: Boolean,
    replacesPersistedAudio: Boolean = false,
): RecoverableVoiceRetry? =
    if (!hasRecoverableAudio || (!audioPath.isNullOrBlank() && !replacesPersistedAudio)) {
        null
    } else {
        if (photoPaths.isNotEmpty() || !textNote.isNullOrBlank()) {
            RecoverableVoiceRetry.PhotoVoice
        } else {
            RecoverableVoiceRetry.VoiceOnly
        }
    }

/** Voice-only captures get a durable identity before the recorder can create evidence. */
internal fun voiceOnlyDraftBeforeRecording(
    captureId: String,
    locationId: String,
    processingTiming: CaptureProcessingTiming,
    quantity: Int?,
): CaptureDraft = CaptureDraft(
    id = captureId,
    locationId = locationId,
    mode = CaptureMode.Speak,
    processingTiming = processingTiming,
    quantity = quantity,
)
