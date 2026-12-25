package io.github.lukaszliniewicz.pandary.ui

import android.graphics.Bitmap
import io.github.lukaszliniewicz.pandary.printing.LabelPreviewKey
import io.github.lukaszliniewicz.pandary.printing.PrinterProfileRecord

sealed interface LabelPreviewState {
    val key: LabelPreviewKey?

    data object Idle : LabelPreviewState {
        override val key: LabelPreviewKey? = null
    }

    data class Preparing(override val key: LabelPreviewKey) : LabelPreviewState

    data class Ready(override val key: LabelPreviewKey, val bitmap: Bitmap) : LabelPreviewState

    data class Failed(override val key: LabelPreviewKey) : LabelPreviewState
}

internal fun PrinterProfileRecord.labelPreviewKey(): LabelPreviewKey =
    LabelPreviewKey(id, templateKey, templateRevision)

internal fun LabelPreviewState.forProfile(profile: PrinterProfileRecord?): LabelPreviewState? {
    val expected = profile?.labelPreviewKey() ?: return null
    return takeIf { it.key == expected }
}
