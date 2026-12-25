package io.github.lukaszliniewicz.pandary.ui.screens

import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.produceState
import androidx.compose.runtime.remember
import androidx.compose.ui.graphics.ImageBitmap
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.unit.Dp
import io.github.lukaszliniewicz.pandary.domain.CapturePhotoPreviewSource
import io.github.lukaszliniewicz.pandary.domain.CatalogueEntry
import io.github.lukaszliniewicz.pandary.domain.CatalogueEntrySource
import io.github.lukaszliniewicz.pandary.media.ServerPhotoSize
import io.github.lukaszliniewicz.pandary.media.ThumbnailDecodeRequest
import io.github.lukaszliniewicz.pandary.media.loadCapturePhotoPreviewBitmap
import io.github.lukaszliniewicz.pandary.media.rememberServerPhoto
import io.github.lukaszliniewicz.pandary.media.tilePixels
import java.io.File

/** Local capture originals are separate from server-acknowledged canonical evidence. */
internal fun CatalogueEntry.photoPreviewSources(): List<CapturePhotoPreviewSource> =
    if (source == CatalogueEntrySource.Local) {
        localCapturePhotoSources
    } else {
        val canonicalPaths = evidenceImages.mapNotNull { it.localPath }.toSet()
        val canonicalSources = evidenceImages.mapNotNull { image ->
            image.verifiedLocalOriginalOrNull()?.let { manifest ->
                CapturePhotoPreviewSource(manifest.path, manifest.sha256, manifest.byteSize)
            }
        }
        // Pending originals can outlive the metadata upload. Never use one to bypass
        // a canonical manifest for the same path, even when that manifest is invalid.
        canonicalSources + localCapturePhotoSources.filterNot { it.path in canonicalPaths }
    }

internal data class CataloguePhotoPreview(
    val source: CapturePhotoPreviewSource,
    val bitmap: ImageBitmap?,
)

/** A pending load is distinct from an unavailable file; a previous source never leaks through. */
@Composable
internal fun rememberCataloguePhotoPreview(
    source: CapturePhotoPreviewSource?,
    appFilesDir: File,
    request: ThumbnailDecodeRequest,
): CataloguePhotoPreview? {
    val loaded by produceState<CataloguePhotoPreview?>(
        initialValue = null,
        key1 = source,
        key2 = appFilesDir,
        key3 = request,
    ) {
        value = null
        value = source?.let {
            CataloguePhotoPreview(
                it,
                loadCapturePhotoPreviewBitmap(it, appFilesDir, request)?.asImageBitmap(),
            )
        }
    }
    return loaded?.takeIf { it.source == source }
}

/**
 * The cover photo of [entry]: from this phone, preferring its representative image, or from
 * the server when the phone has none.
 */
@Composable
internal fun rememberEntryThumbnail(entry: CatalogueEntry, tileSize: Dp): ImageBitmap? {
    val context = LocalContext.current
    val density = LocalDensity.current.density
    val request = remember(density, tileSize) {
        ThumbnailDecodeRequest(
            maxLongSidePx = 640,
            minShortSidePx = tilePixels(tileSize.value, density),
        )
    }
    val source = remember(
        entry.evidenceImages,
        entry.localCapturePhotoSources,
        entry.localPhotoPath,
        entry.source,
    ) {
        val sources = entry.photoPreviewSources()
        sources.firstOrNull { it.path == entry.localPhotoPath } ?: sources.firstOrNull()
    }
    val local = rememberCataloguePhotoPreview(source, context.filesDir, request)
    val remote = rememberServerPhoto(
        entry.representativeMediaId.takeIf {
            source == null || (local != null && local.bitmap == null)
        },
        ServerPhotoSize.Tile,
    )
    return local?.bitmap ?: remote
}
