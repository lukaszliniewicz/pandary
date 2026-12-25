package io.github.lukaszliniewicz.pandary.ui.screens

import android.graphics.BitmapFactory
import android.graphics.Matrix
import androidx.compose.foundation.Image
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.itemsIndexed
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Close
import androidx.compose.material.icons.rounded.EditNote
import androidx.compose.material.icons.rounded.Mic
import androidx.compose.material.icons.rounded.PhotoCamera
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.produceState
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.exifinterface.media.ExifInterface
import io.github.lukaszliniewicz.pandary.domain.CaptureMode
import io.github.lukaszliniewicz.pandary.domain.CaptureRecord
import io.github.lukaszliniewicz.pandary.text.t
import io.github.lukaszliniewicz.pandary.text.tc
import java.io.File
import java.io.IOException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext

internal fun CaptureRecord.withoutEvidence(removal: DraftEvidenceRemoval): CaptureRecord {
    val amended = when (removal) {
        is DraftEvidenceRemoval.Photo -> copy(
            photoPaths = photoPaths.filterNot {
                it == removal.path
            },
        )

        DraftEvidenceRemoval.Voice -> copy(audioPath = null)

        DraftEvidenceRemoval.Note -> copy(textNote = null)
    }
    return if (amended.hasAcknowledgedEvidence()) {
        amended.withModeForAcknowledgedEvidence()
    } else {
        amended.copy(mode = CaptureMode.Snap)
    }
}

internal val CaptureRecord.draftEvidenceSummary: String
    get() = buildList {
        if (photoPaths.isNotEmpty()) {
            add(
                t("{count, plural, one {# photo} other {# photos}}", "count" to photoPaths.size),
            )
        }
        if (!audioPath.isNullOrBlank()) add(t("Voice note"))
        if (!textNote.isNullOrBlank()) add(t("Text note"))
    }.joinToString(" · ")

@Composable
internal fun CaptureDraftEvidenceSummary(
    draft: CaptureRecord,
    enabled: Boolean,
    onReview: () -> Unit,
    onCamera: Boolean = false,
) {
    if (!draft.hasAcknowledgedEvidence()) return
    Surface(
        modifier = Modifier
            .fillMaxWidth()
            .testTag(if (onCamera) "capture-draft-evidence" else "capture-home-draft-evidence")
            .clickable(enabled = enabled, role = Role.Button, onClick = onReview),
        shape = MaterialTheme.shapes.large,
        color = if (onCamera) {
            Color.White.copy(
                alpha = 0.12f,
            )
        } else {
            MaterialTheme.colorScheme.surfaceVariant
        },
        contentColor = if (onCamera) Color.White else MaterialTheme.colorScheme.onSurfaceVariant,
    ) {
        Row(
            modifier = Modifier.padding(horizontal = 12.dp, vertical = 10.dp),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(10.dp),
        ) {
            Text(
                draft.draftEvidenceSummary,
                modifier = Modifier.weight(1f),
                style = MaterialTheme.typography.bodyMedium,
            )
            Text(tc("button", "Review"), style = MaterialTheme.typography.labelLarge)
        }
    }
}

@Composable
internal fun CaptureDraftEvidenceDialog(
    draft: CaptureRecord,
    enabled: Boolean,
    onRemove: (DraftEvidenceRemoval) -> Unit,
    onDismiss: () -> Unit,
) {
    AlertDialog(
        modifier = Modifier.testTag("capture-evidence-review"),
        onDismissRequest = onDismiss,
        title = { Text(t("This item’s evidence")) },
        text = {
            LazyColumn(
                modifier = Modifier.fillMaxWidth().heightIn(max = 360.dp),
                verticalArrangement = Arrangement.spacedBy(12.dp),
            ) {
                itemsIndexed(draft.photoPaths, key = { _, path -> path }) { index, path ->
                    DraftEvidenceRow(
                        label = t("Photo {number}", "number" to index + 1),
                        removeLabel = t("Remove Photo {number}", "number" to index + 1),
                        enabled = enabled,
                        onRemove = { onRemove(DraftEvidenceRemoval.Photo(path)) },
                        preview = { DraftPhotoThumbnail(path) },
                    )
                }
                if (!draft.audioPath.isNullOrBlank()) {
                    item(key = "voice") {
                        DraftEvidenceRow(
                            label = t("Voice note"),
                            removeLabel = t("Remove Voice note"),
                            enabled = enabled,
                            onRemove = { onRemove(DraftEvidenceRemoval.Voice) },
                        ) {
                            Icon(Icons.Rounded.Mic, contentDescription = null)
                        }
                    }
                }
                if (!draft.textNote.isNullOrBlank()) {
                    item(key = "note") {
                        DraftEvidenceRow(
                            label = t("Text note"),
                            removeLabel = t("Remove Text note"),
                            enabled = enabled,
                            onRemove = { onRemove(DraftEvidenceRemoval.Note) },
                        ) {
                            Icon(Icons.Rounded.EditNote, contentDescription = null)
                        }
                        Text(
                            checkNotNull(draft.textNote),
                            maxLines = 3,
                            overflow = TextOverflow.Ellipsis,
                        )
                    }
                }
                if (!draft.hasAcknowledgedEvidence()) {
                    item {
                        Text(
                            t(
                                "No evidence yet. Add a photo, voice note or text note before saving.",
                            ),
                        )
                    }
                }
            }
        },
        confirmButton = { TextButton(onClick = onDismiss) { Text(t("Done")) } },
    )
}

@Composable
private fun DraftEvidenceRow(
    label: String,
    removeLabel: String,
    enabled: Boolean,
    onRemove: () -> Unit,
    preview: @Composable () -> Unit,
) {
    Row(
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        preview()
        Text(label, modifier = Modifier.weight(1f))
        IconButton(onClick = onRemove, enabled = enabled) {
            Icon(Icons.Rounded.Close, contentDescription = removeLabel)
        }
    }
}

@Composable
private fun DraftPhotoThumbnail(path: String) {
    val filesDir = LocalContext.current.filesDir
    val bitmap by produceState<android.graphics.Bitmap?>(null, path) {
        value = withContext(Dispatchers.IO) {
            try {
                val file = File(path).canonicalFile
                if (file.parentFile != File(filesDir, "captures/photos").canonicalFile ||
                    !file.isFile || file.length() > 32L * 1024 * 1024
                ) {
                    return@withContext null
                }
                val bounds = BitmapFactory.Options().apply { inJustDecodeBounds = true }
                BitmapFactory.decodeFile(file.path, bounds)
                if (bounds.outWidth <= 0 || bounds.outHeight <= 0) return@withContext null
                val options = BitmapFactory.Options().apply { inSampleSize = 1 }
                while (maxOf(bounds.outWidth, bounds.outHeight) / options.inSampleSize > 192) {
                    options.inSampleSize *= 2
                }
                val decoded =
                    BitmapFactory.decodeFile(file.path, options) ?: return@withContext null
                val exif = ExifInterface(file)
                val transform = Matrix().apply {
                    if (exif.isFlipped) postScale(-1f, 1f)
                    postRotate(exif.rotationDegrees.toFloat())
                }
                android.graphics.Bitmap.createBitmap(
                    decoded,
                    0,
                    0,
                    decoded.width,
                    decoded.height,
                    transform,
                    true,
                )
            } catch (_: IOException) {
                // A missing/unreadable draft thumbnail must not block evidence removal.
                null
            } catch (_: SecurityException) {
                null
            }
        }
    }
    bitmap?.let {
        Image(
            it.asImageBitmap(),
            contentDescription = null,
            modifier = Modifier.size(48.dp),
            contentScale = ContentScale.Crop,
        )
    } ?: Icon(Icons.Rounded.PhotoCamera, contentDescription = null, modifier = Modifier.size(48.dp))
}
