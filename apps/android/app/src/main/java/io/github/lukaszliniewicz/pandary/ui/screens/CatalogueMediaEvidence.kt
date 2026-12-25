package io.github.lukaszliniewicz.pandary.ui.screens

import android.media.MediaPlayer
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.aspectRatio
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.pager.HorizontalPager
import androidx.compose.foundation.pager.rememberPagerState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.GraphicEq
import androidx.compose.material.icons.rounded.MoreVert
import androidx.compose.material.icons.rounded.Pause
import androidx.compose.material.icons.rounded.PhotoCamera
import androidx.compose.material.icons.rounded.PlayArrow
import androidx.compose.material3.Button
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.unit.dp
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.LifecycleEventObserver
import androidx.lifecycle.compose.LocalLifecycleOwner
import io.github.lukaszliniewicz.pandary.domain.CapturePhotoPreviewSource
import io.github.lukaszliniewicz.pandary.domain.CatalogueEntry
import io.github.lukaszliniewicz.pandary.domain.CatalogueEntrySource
import io.github.lukaszliniewicz.pandary.domain.CatalogueEvidenceAudio
import io.github.lukaszliniewicz.pandary.media.ServerPhotoSize
import io.github.lukaszliniewicz.pandary.media.ThumbnailDecodeRequest
import io.github.lukaszliniewicz.pandary.media.rememberServerPhoto
import io.github.lukaszliniewicz.pandary.text.t
import io.github.lukaszliniewicz.pandary.ui.components.IconTile
import io.github.lukaszliniewicz.pandary.ui.components.PandaryCard
import io.github.lukaszliniewicz.pandary.ui.components.StatusPill
import io.github.lukaszliniewicz.pandary.ui.components.StatusTone
import io.github.lukaszliniewicz.pandary.ui.theme.PandaryDesign
import java.io.File

/** One photo this phone can show, with the server image it stands for when known. */
internal data class GalleryPhoto(
    val source: CapturePhotoPreviewSource,
    /** Null for a pending local original that has no server identity yet. */
    val mediaId: String?,
)

/** Same sources as [photoPreviewSources], each paired with its server image identity. */
internal fun CatalogueEntry.galleryPhotos(): List<GalleryPhoto> =
    if (source == CatalogueEntrySource.Local) {
        localCapturePhotoSources.map { GalleryPhoto(it, null) }
    } else {
        val canonicalPaths = evidenceImages.mapNotNull { it.localPath }.toSet()
        val canonical = evidenceImages.mapNotNull { image ->
            image.verifiedLocalOriginalOrNull()?.let { manifest ->
                GalleryPhoto(
                    CapturePhotoPreviewSource(manifest.path, manifest.sha256, manifest.byteSize),
                    image.mediaId,
                )
            }
        }
        canonical + localCapturePhotoSources
            .filterNot { it.path in canonicalPaths }
            .map { GalleryPhoto(it, null) }
    }

internal fun galleryCounterLabel(pageIndex: Int, count: Int): String = "${pageIndex + 1}/$count"

internal fun GalleryPhoto.isCoverOf(entry: CatalogueEntry): Boolean =
    mediaId != null && mediaId == entry.representativeMediaId

/** The photo to open on: the one that is the cover, otherwise the first. */
internal fun List<GalleryPhoto>.initialGalleryPage(entry: CatalogueEntry): Int =
    indexOfFirst { it.isCoverOf(entry) }.takeIf { it >= 0 }
        ?: indexOfFirst { it.source.path == entry.localPhotoPath }.takeIf { it >= 0 }
        ?: 0

/** What to say in place of a gallery when the phone has no photo to show. */
internal fun noPhotoMessage(entry: CatalogueEntry): String = when {
    entry.localPhotoPath != null || entry.evidenceImages.any { it.localPath != null } ->
        t("The saved photo can't be opened on this phone.")

    entry.representativeMediaId != null -> t("This photo is on Pandary, not on this phone.")

    else -> t("No photo yet.")
}

/**
 * Swipeable photos with a counter. Each photo has its own menu, so the right cover is
 * one swipe and one tap away. When this phone has none of them, the cover comes from the
 * server while it can be reached.
 */
@Composable
internal fun RecordPhotoGallery(
    entry: CatalogueEntry,
    photos: List<GalleryPhoto>,
    appFilesDir: File,
    onUseAsCover: ((mediaId: String) -> Unit)?,
    onMoveToNewItem: (() -> Unit)?,
) {
    var lightboxIndex by rememberSaveable(entry.id) { mutableStateOf<Int?>(null) }
    if (photos.isEmpty()) {
        rememberServerPhoto(entry.representativeMediaId, ServerPhotoSize.Page)?.let { photo ->
            Image(
                bitmap = photo,
                contentDescription = t("Photo of {title}", "title" to entry.cardTitle()),
                modifier = Modifier
                    .fillMaxWidth()
                    .aspectRatio(4f / 3f)
                    .clip(RoundedCornerShape(16.dp))
                    .background(MaterialTheme.colorScheme.surfaceVariant)
                    .testTag("catalogue-gallery-server"),
                contentScale = ContentScale.Fit,
            )
            return
        }
        Surface(
            modifier = Modifier.fillMaxWidth().testTag("catalogue-gallery-empty"),
            shape = RoundedCornerShape(16.dp),
            color = MaterialTheme.colorScheme.surfaceVariant,
        ) {
            Row(
                modifier = Modifier.padding(16.dp),
                horizontalArrangement = Arrangement.spacedBy(10.dp),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Icon(
                    Icons.Rounded.PhotoCamera,
                    contentDescription = null,
                    tint = PandaryDesign.colors.muted,
                )
                Text(
                    noPhotoMessage(entry),
                    style = MaterialTheme.typography.bodyMedium,
                    color = PandaryDesign.colors.muted,
                )
            }
        }
        return
    }
    val pagerState = rememberPagerState(
        initialPage = photos.initialGalleryPage(entry),
        pageCount = { photos.size },
    )
    Box(
        modifier = Modifier
            .fillMaxWidth()
            .clip(RoundedCornerShape(16.dp))
            .background(MaterialTheme.colorScheme.surfaceVariant),
    ) {
        HorizontalPager(
            state = pagerState,
            modifier = Modifier.fillMaxWidth().aspectRatio(4f / 3f).testTag("catalogue-gallery"),
            key = { index -> photos[index].source.path },
        ) { page ->
            val photo = photos[page]
            val preview = rememberCataloguePhotoPreview(
                photo.source,
                appFilesDir,
                ThumbnailDecodeRequest(maxLongSidePx = 1_600),
            )
            Box(
                modifier = Modifier
                    .fillMaxSize()
                    .clickable { lightboxIndex = page }
                    .testTag("catalogue-local-evidence-open-$page"),
                contentAlignment = Alignment.Center,
            ) {
                val bitmap = preview?.bitmap
                when {
                    preview == null -> CircularProgressIndicator(
                        Modifier.size(24.dp),
                        strokeWidth = 2.dp,
                    )

                    bitmap == null -> Text(
                        t("This photo can't be opened."),
                        style = MaterialTheme.typography.bodyMedium,
                        color = PandaryDesign.colors.muted,
                    )

                    else -> Image(
                        bitmap = bitmap,
                        contentDescription = t(
                            "Photo {number} of {count}: {title}",
                            "number" to page + 1,
                            "count" to photos.size,
                            "title" to detailPreviewText(entry.title, DETAIL_TITLE_MAX_CHARS),
                        ),
                        modifier = Modifier.fillMaxSize(),
                        contentScale = ContentScale.Fit,
                    )
                }
            }
        }
        val current = photos[pagerState.currentPage.coerceIn(0, photos.lastIndex)]
        val isCover = current.isCoverOf(entry)
        if (isCover) {
            Box(Modifier.align(Alignment.TopStart).padding(10.dp)) {
                StatusPill(t("Cover"), StatusTone.Accent)
            }
        }
        val canUseAsCover = onUseAsCover != null && current.mediaId != null && !isCover
        if (canUseAsCover || onMoveToNewItem != null) {
            PhotoMenu(
                modifier = Modifier.align(Alignment.TopEnd).padding(6.dp),
                onUseAsCover = if (canUseAsCover) {
                    { onUseAsCover(requireNotNull(current.mediaId)) }
                } else {
                    null
                },
                onMoveToNewItem = onMoveToNewItem,
            )
        }
        if (photos.size > 1) {
            Box(Modifier.align(Alignment.BottomEnd).padding(10.dp)) {
                StatusPill(
                    galleryCounterLabel(pagerState.currentPage, photos.size),
                    StatusTone.Neutral,
                    modifier = Modifier.testTag("catalogue-gallery-counter"),
                )
            }
        }
    }
    lightboxIndex?.takeIf { photos.isNotEmpty() }?.let { requestedIndex ->
        LocalEvidenceLightbox(
            sources = photos.map(GalleryPhoto::source),
            initialIndex = requestedIndex.coerceIn(0, photos.lastIndex),
            appFilesDir = appFilesDir,
            onDismiss = { lightboxIndex = null },
        )
    }
}

@Composable
private fun PhotoMenu(
    modifier: Modifier,
    onUseAsCover: (() -> Unit)?,
    onMoveToNewItem: (() -> Unit)?,
) {
    var open by remember { mutableStateOf(false) }
    Box(modifier) {
        Surface(
            shape = CircleShape,
            color = MaterialTheme.colorScheme.surface.copy(alpha = 0.85f),
        ) {
            IconButton(
                onClick = { open = true },
                modifier = Modifier.size(40.dp).testTag("catalogue-photo-menu"),
            ) { Icon(Icons.Rounded.MoreVert, contentDescription = t("Photo options")) }
        }
        DropdownMenu(expanded = open, onDismissRequest = { open = false }) {
            onUseAsCover?.let { action ->
                DropdownMenuItem(
                    text = { Text(t("Use as cover")) },
                    modifier = Modifier.testTag("catalogue-photo-use-as-cover"),
                    onClick = {
                        open = false
                        action()
                    },
                )
            }
            onMoveToNewItem?.let { action ->
                DropdownMenuItem(
                    text = { Text(t("Move to a new item")) },
                    modifier = Modifier.testTag("catalogue-photo-move-to-new-item"),
                    onClick = {
                        open = false
                        action()
                    },
                )
            }
        }
    }
}

internal fun CatalogueEntry.hasVoiceNotes(): Boolean =
    audioPath != null || evidenceAudio.isNotEmpty() || evidenceAudioCount > 0

/** Voice notes recorded for this record; the original plays from this phone only. */
@Composable
internal fun RecordAudioSection(
    entry: CatalogueEntry,
    localAudioAvailable: Boolean,
    appFilesDir: File,
) {
    val canonicalAudio = entry.evidenceAudio
        .asSequence()
        .filterNot { audio ->
            audio.localPath != null && audio.localPath == entry.audioPath
        }
        .take(DETAIL_MAX_AUDIO_EVIDENCE)
        .toList()
    Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
        Text(t("Voice notes"), style = MaterialTheme.typography.titleMedium)
        PandaryCard(modifier = Modifier.fillMaxWidth()) {
            Column(
                modifier = Modifier.padding(16.dp),
                verticalArrangement = Arrangement.spacedBy(11.dp),
            ) {
                if (entry.audioPath != null) {
                    if (localAudioAvailable) {
                        OriginalAudioControl(requireNotNull(entry.audioPath))
                    } else {
                        DetailRow(
                            icon = Icons.Rounded.GraphicEq,
                            label = t("Voice note"),
                            value = t("The recording can't be played on this phone."),
                        )
                    }
                }
                canonicalAudio.forEachIndexed { index, audio ->
                    CanonicalAudioEvidenceRow(
                        audio = audio,
                        index = index,
                        appFilesDir = appFilesDir,
                    )
                }
                val hiddenAudio = (
                    entry.evidenceAudioCount - canonicalAudio.size -
                        if (entry.audioPath != null &&
                            entry.evidenceAudio.any { it.localPath == entry.audioPath }
                        ) {
                            1
                        } else {
                            0
                        }
                    )
                    .coerceAtLeast(0)
                if (hiddenAudio > 0) {
                    Text(
                        t(
                            "{count, plural, one {# more recording is on Pandary.} other {# more recordings are on Pandary.}}",
                            "count" to hiddenAudio,
                        ),
                        style = MaterialTheme.typography.bodySmall,
                        color = PandaryDesign.colors.muted,
                    )
                }
            }
        }
    }
}

@Composable
private fun CanonicalAudioEvidenceRow(
    audio: CatalogueEvidenceAudio,
    index: Int,
    appFilesDir: File,
) {
    val localPath = audio.localPath
    when {
        localPath != null && isReadableAppPrivateAudioFile(localPath, appFilesDir) -> {
            OriginalAudioControl(localPath)
        }

        localPath != null -> DetailRow(
            icon = Icons.Rounded.GraphicEq,
            label = t("Voice note {number}", "number" to index + 1),
            value = t("This recording can't be played on this phone."),
        )

        else -> DetailRow(
            icon = Icons.Rounded.GraphicEq,
            label = t("Voice note {number}", "number" to index + 1),
            value = t("This recording is on Pandary, not on this phone."),
        )
    }
}

internal enum class OriginalAudioPlaybackState {
    Ready,
    Preparing,
    Playing,
    Paused,
    Completed,
    Failed,
}

internal enum class OriginalAudioPlayAction {
    PrepareAndPlay,
    StartPreparedPlayer,
    Ignore,
}

internal enum class OriginalAudioBackgroundAction {
    PausePlayer,
    ResetPreparingPlayer,
    Ignore,
}

/**
 * The first Play owns MediaPlayer setup. A paused or naturally completed player
 * is already prepared, so replay/resume must call start() rather than configuring
 * the data source a second time.
 */
internal fun originalAudioPlayAction(state: OriginalAudioPlaybackState): OriginalAudioPlayAction =
    when (state) {
        OriginalAudioPlaybackState.Ready -> OriginalAudioPlayAction.PrepareAndPlay

        OriginalAudioPlaybackState.Paused,
        OriginalAudioPlaybackState.Completed,
        -> OriginalAudioPlayAction.StartPreparedPlayer

        OriginalAudioPlaybackState.Preparing,
        OriginalAudioPlaybackState.Playing,
        OriginalAudioPlaybackState.Failed,
        -> OriginalAudioPlayAction.Ignore
    }

internal fun originalAudioBackgroundAction(
    state: OriginalAudioPlaybackState,
): OriginalAudioBackgroundAction = when (state) {
    OriginalAudioPlaybackState.Playing -> OriginalAudioBackgroundAction.PausePlayer

    OriginalAudioPlaybackState.Preparing -> OriginalAudioBackgroundAction.ResetPreparingPlayer

    OriginalAudioPlaybackState.Ready,
    OriginalAudioPlaybackState.Paused,
    OriginalAudioPlaybackState.Completed,
    OriginalAudioPlaybackState.Failed,
    -> OriginalAudioBackgroundAction.Ignore
}

internal fun originalAudioStateAfterBackground(
    state: OriginalAudioPlaybackState,
): OriginalAudioPlaybackState = when (originalAudioBackgroundAction(state)) {
    OriginalAudioBackgroundAction.PausePlayer -> OriginalAudioPlaybackState.Paused
    OriginalAudioBackgroundAction.ResetPreparingPlayer -> OriginalAudioPlaybackState.Ready
    OriginalAudioBackgroundAction.Ignore -> state
}

internal fun shouldStartPreparedOriginalAudio(
    isForeground: Boolean,
    state: OriginalAudioPlaybackState,
): Boolean = isForeground && state == OriginalAudioPlaybackState.Preparing

/**
 * Uses only the original file already stored in the app-private capture directory.
 * The player is scoped to its path: path replacement, composition disposal, and every
 * error release the native resource.  No media URL is followed and no cache is built.
 */
@Composable
private fun OriginalAudioControl(audioPath: String) {
    val lifecycleOwner = LocalLifecycleOwner.current
    var playbackState by remember(audioPath) { mutableStateOf(OriginalAudioPlaybackState.Ready) }
    var released by remember(audioPath) { mutableStateOf(false) }
    var isForeground by remember(audioPath, lifecycleOwner) {
        mutableStateOf(lifecycleOwner.lifecycle.currentState.isAtLeast(Lifecycle.State.STARTED))
    }
    val player = remember(audioPath) { MediaPlayer() }

    fun releasePlayer() {
        if (released) return
        released = true
        runCatching { player.release() }
    }

    fun failPlayback() {
        playbackState = OriginalAudioPlaybackState.Failed
        releasePlayer()
    }

    fun stopForBackground() {
        isForeground = false
        when (originalAudioBackgroundAction(playbackState)) {
            OriginalAudioBackgroundAction.PausePlayer -> runCatching {
                player.pause()
                playbackState = originalAudioStateAfterBackground(playbackState)
            }.onFailure { failPlayback() }

            OriginalAudioBackgroundAction.ResetPreparingPlayer -> runCatching {
                // Reset cancels preparation so a stale callback cannot start after STOP.
                player.reset()
                playbackState = originalAudioStateAfterBackground(playbackState)
            }.onFailure { failPlayback() }

            OriginalAudioBackgroundAction.Ignore -> Unit
        }
    }

    DisposableEffect(player, lifecycleOwner) {
        val lifecycleObserver = LifecycleEventObserver { _, event ->
            when (event) {
                Lifecycle.Event.ON_START -> isForeground = true
                Lifecycle.Event.ON_STOP -> stopForBackground()
                else -> Unit
            }
        }
        lifecycleOwner.lifecycle.addObserver(lifecycleObserver)
        onDispose {
            lifecycleOwner.lifecycle.removeObserver(lifecycleObserver)
            releasePlayer()
        }
    }

    if (playbackState == OriginalAudioPlaybackState.Failed) {
        DetailRow(
            icon = Icons.Rounded.GraphicEq,
            label = t("Voice note"),
            value = t("This recording can't be played on this phone."),
        )
        return
    }

    fun playOrResume() {
        if (released || !isForeground) return
        runCatching {
            when (originalAudioPlayAction(playbackState)) {
                OriginalAudioPlayAction.PrepareAndPlay -> {
                    player.setOnPreparedListener { prepared ->
                        if (released ||
                            !shouldStartPreparedOriginalAudio(isForeground, playbackState)
                        ) {
                            return@setOnPreparedListener
                        }
                        runCatching { prepared.start() }
                            .onSuccess { playbackState = OriginalAudioPlaybackState.Playing }
                            .onFailure { failPlayback() }
                    }
                    player.setOnCompletionListener {
                        if (released) return@setOnCompletionListener
                        playbackState = OriginalAudioPlaybackState.Completed
                    }
                    player.setOnErrorListener { _, _, _ ->
                        failPlayback()
                        true
                    }
                    player.setDataSource(audioPath)
                    playbackState = OriginalAudioPlaybackState.Preparing
                    player.prepareAsync()
                }

                OriginalAudioPlayAction.StartPreparedPlayer -> {
                    player.start()
                    playbackState = OriginalAudioPlaybackState.Playing
                }

                OriginalAudioPlayAction.Ignore -> Unit
            }
        }.onFailure { failPlayback() }
    }

    fun pause() {
        if (released) return
        runCatching {
            player.pause()
            playbackState = OriginalAudioPlaybackState.Paused
        }.onFailure { failPlayback() }
    }

    Row(
        modifier = Modifier.fillMaxWidth(),
        horizontalArrangement = Arrangement.spacedBy(10.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        IconTile(
            icon = Icons.Rounded.GraphicEq,
            contentDescription = null,
            modifier = Modifier.size(38.dp),
        )
        Column(
            modifier = Modifier.weight(1f),
            verticalArrangement = Arrangement.spacedBy(2.dp),
        ) {
            Text(
                text = t("Voice note"),
                style = MaterialTheme.typography.labelMedium,
                color = PandaryDesign.colors.muted,
            )
            Text(
                text = t("Recorded on this phone."),
                style = MaterialTheme.typography.bodyMedium,
                color = PandaryDesign.colors.muted,
            )
        }
        Button(
            onClick = {
                if (playbackState == OriginalAudioPlaybackState.Playing) pause() else playOrResume()
            },
            enabled = playbackState != OriginalAudioPlaybackState.Preparing,
            modifier = Modifier.testTag("catalogue-original-audio-action"),
        ) {
            Icon(
                imageVector = if (playbackState == OriginalAudioPlaybackState.Playing) {
                    Icons.Rounded.Pause
                } else {
                    Icons.Rounded.PlayArrow
                },
                contentDescription = null,
            )
            Text(
                text = when (playbackState) {
                    OriginalAudioPlaybackState.Playing -> t("Pause")
                    OriginalAudioPlaybackState.Preparing -> t("Preparing")
                    else -> t("Play")
                },
                modifier = Modifier.padding(start = 6.dp),
            )
        }
    }
}
