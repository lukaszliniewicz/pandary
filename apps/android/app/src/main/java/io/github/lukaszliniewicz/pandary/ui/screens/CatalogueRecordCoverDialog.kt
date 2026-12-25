package io.github.lukaszliniewicz.pandary.ui.screens

import androidx.compose.foundation.Image
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.itemsIndexed
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.PhotoCamera
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.RadioButton
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.produceState
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.ImageBitmap
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.unit.dp
import io.github.lukaszliniewicz.pandary.domain.CapturePhotoPreviewSource
import io.github.lukaszliniewicz.pandary.domain.CatalogueEntry
import io.github.lukaszliniewicz.pandary.domain.CatalogueEvidenceImage
import io.github.lukaszliniewicz.pandary.domain.usesAutomaticOriginalCover
import io.github.lukaszliniewicz.pandary.media.ThumbnailDecodeRequest
import io.github.lukaszliniewicz.pandary.media.loadCapturePhotoPreviewBitmap
import io.github.lukaszliniewicz.pandary.media.tilePixels
import io.github.lukaszliniewicz.pandary.text.t
import io.github.lukaszliniewicz.pandary.ui.components.IconTile
import io.github.lukaszliniewicz.pandary.ui.theme.PandaryDesign

@Composable
internal fun RepresentativeMediaDialog(
    entry: CatalogueEntry,
    onDismiss: () -> Unit,
    onSelect: (String?) -> Unit,
) {
    val selectedImageId = entry.representativeMediaId.takeIf {
        !entry.usesAutomaticOriginalCover()
    }
    AlertDialog(
        onDismissRequest = onDismiss,
        modifier = Modifier.testTag("catalogue-cover-dialog"),
        title = { Text(t("Choose the cover photo")) },
        text = {
            LazyColumn(
                modifier = Modifier.fillMaxWidth(),
                verticalArrangement = Arrangement.spacedBy(8.dp),
            ) {
                item(key = "automatic") {
                    RepresentativeMediaOption(
                        selected = entry.usesAutomaticOriginalCover(),
                        title = t("Automatic"),
                        detail = t("Use the newest photo."),
                        image = null,
                        onClick = { onSelect(null) },
                        testTag = "catalogue-cover-automatic",
                    )
                }
                itemsIndexed(
                    entry.evidenceImages,
                    key = { _, image -> "media:${image.mediaId}" },
                ) { index, image ->
                    RepresentativeMediaOption(
                        selected = selectedImageId == image.mediaId,
                        title = t("Photo {number}", "number" to index + 1),
                        detail = if (image.localPath == null) {
                            t("On Pandary, not on this phone")
                        } else {
                            t("On this phone")
                        },
                        image = image,
                        onClick = { onSelect(image.mediaId) },
                        testTag = "catalogue-cover-option-$index",
                    )
                }
                if (entry.evidenceImageCount > entry.evidenceImages.size) {
                    item(key = "more") {
                        Text(
                            t(
                                "{count, plural, one {# more photo is on Pandary but not listed here.} other {# more photos are on Pandary but not listed here.}}",
                                "count" to entry.evidenceImageCount - entry.evidenceImages.size,
                            ),
                            style = MaterialTheme.typography.bodySmall,
                            color = PandaryDesign.colors.muted,
                        )
                    }
                }
            }
        },
        confirmButton = {},
        dismissButton = { TextButton(onClick = onDismiss) { Text(t("Cancel")) } },
    )
}

/** A photo of the record in small, once it is read; nothing when it is not on this phone. */
@Composable
internal fun rememberEvidenceThumbnail(
    image: CatalogueEvidenceImage?,
    sizeDp: Float,
): ImageBitmap? {
    val context = LocalContext.current
    val density = LocalDensity.current.density
    val request = remember(density, sizeDp) {
        ThumbnailDecodeRequest(
            maxLongSidePx = 1_600,
            minShortSidePx = tilePixels(sizeDp, density),
        )
    }
    val source = remember(image) { image?.verifiedLocalOriginalOrNull() }
    val previewSource = remember(source) {
        source?.let { CapturePhotoPreviewSource(it.path, it.sha256, it.byteSize) }
    }
    val localBitmap by produceState<ImageBitmap?>(
        initialValue = null,
        key1 = previewSource,
        key2 = context.filesDir,
        key3 = request,
    ) {
        value = previewSource?.let {
            loadCapturePhotoPreviewBitmap(it, context.filesDir, request)?.asImageBitmap()
        }
    }
    return localBitmap
}

@Composable
private fun RepresentativeMediaOption(
    selected: Boolean,
    title: String,
    detail: String,
    image: CatalogueEvidenceImage?,
    onClick: () -> Unit,
    testTag: String,
) {
    val localBitmap = rememberEvidenceThumbnail(image, 58f)
    Row(
        modifier = Modifier
            .fillMaxWidth()
            .clip(RoundedCornerShape(12.dp))
            .clickable(enabled = !selected, onClick = onClick)
            .padding(9.dp)
            .testTag(testTag),
        horizontalArrangement = Arrangement.spacedBy(10.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        if (localBitmap != null) {
            Image(
                bitmap = localBitmap,
                contentDescription = null,
                modifier = Modifier.size(58.dp).clip(RoundedCornerShape(10.dp)),
                contentScale = ContentScale.Crop,
            )
        } else {
            Box(modifier = Modifier.size(58.dp), contentAlignment = Alignment.Center) {
                IconTile(icon = Icons.Rounded.PhotoCamera, contentDescription = null)
            }
        }
        Column(Modifier.weight(1f)) {
            Text(title, style = MaterialTheme.typography.titleSmall)
            Text(
                detail,
                style = MaterialTheme.typography.bodySmall,
                color = PandaryDesign.colors.muted,
            )
        }
        RadioButton(selected = selected, onClick = null)
    }
}
