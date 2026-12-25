package io.github.lukaszliniewicz.pandary.ui.screens

import io.github.lukaszliniewicz.pandary.text.t

internal enum class CaptureSessionPhase {
    Idle,
    TakingPhoto,
    AddingNote,
    Recording,
}

internal fun CaptureSessionPhase.interruptionNotice(): String? = when (this) {
    CaptureSessionPhase.Idle -> null

    CaptureSessionPhase.TakingPhoto ->
        t("The interrupted photo was discarded. Tap the shutter to try again.")

    CaptureSessionPhase.AddingNote -> t(
        "The note was interrupted; acknowledged photos remain safe.",
    )

    CaptureSessionPhase.Recording ->
        t("The recording was interrupted; acknowledged photos remain safe.")
}
