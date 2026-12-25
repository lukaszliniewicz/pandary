package io.github.lukaszliniewicz.pandary.ui.screens

import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.focusable
import androidx.compose.foundation.gestures.awaitEachGesture
import androidx.compose.foundation.gestures.awaitFirstDown
import androidx.compose.foundation.gestures.calculateCentroid
import androidx.compose.foundation.gestures.calculatePan
import androidx.compose.foundation.gestures.calculateZoom
import androidx.compose.foundation.gestures.detectTapGestures
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.NavigateBefore
import androidx.compose.material.icons.automirrored.rounded.NavigateNext
import androidx.compose.material.icons.rounded.Close
import androidx.compose.material.icons.rounded.RestartAlt
import androidx.compose.material.icons.rounded.ZoomIn
import androidx.compose.material.icons.rounded.ZoomOut
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clipToBounds
import androidx.compose.ui.focus.FocusRequester
import androidx.compose.ui.focus.focusRequester
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.isSpecified
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.input.key.Key
import androidx.compose.ui.input.key.KeyEventType
import androidx.compose.ui.input.key.key
import androidx.compose.ui.input.key.onPreviewKeyEvent
import androidx.compose.ui.input.key.type
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.input.pointer.positionChanged
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.layout.onSizeChanged
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.semantics.stateDescription
import androidx.compose.ui.unit.IntSize
import androidx.compose.ui.unit.dp
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogProperties
import io.github.lukaszliniewicz.pandary.domain.CapturePhotoPreviewSource
import io.github.lukaszliniewicz.pandary.media.ThumbnailDecodeRequest
import io.github.lukaszliniewicz.pandary.text.t
import java.io.File
import kotlin.math.abs
import kotlin.math.min

@Composable
internal fun LocalEvidenceLightbox(
    sources: List<CapturePhotoPreviewSource>,
    initialIndex: Int,
    appFilesDir: File,
    onDismiss: () -> Unit,
) {
    if (sources.isEmpty()) return
    var selectedPath by rememberSaveable {
        mutableStateOf(sources[initialIndex.coerceIn(0, sources.lastIndex)].path)
    }
    val index = sources.indexOfFirst { it.path == selectedPath }.coerceAtLeast(0)
    val source = sources[index]
    var transform by remember(source.path) { mutableStateOf(EvidenceGalleryTransform()) }
    var viewport by remember { mutableStateOf(IntSize.Zero) }
    val currentImage = rememberCataloguePhotoPreview(
        source,
        appFilesDir,
        ThumbnailDecodeRequest(maxLongSidePx = 2_048),
    )
    val bitmap = currentImage?.bitmap
    val imageSize = bitmap?.let { IntSize(it.width, it.height) } ?: IntSize.Zero
    val density = LocalDensity.current
    val swipeThreshold = min(viewport.width * 0.2f, with(density) { 64.dp.toPx() })
    val focusRequester = remember { FocusRequester() }

    fun navigate(delta: Int) {
        val next = (index + delta).coerceIn(0, sources.lastIndex)
        selectedPath = sources[next].path
    }
    fun zoomTo(scale: Float, point: Offset = Offset(viewport.width / 2f, viewport.height / 2f)) {
        val nextScale = scale.coerceIn(1f, 4f)
        val factor = nextScale / transform.scale
        val center = Offset(viewport.width / 2f, viewport.height / 2f)
        transform = boundedEvidenceGalleryTransform(
            EvidenceGalleryTransform(
                nextScale,
                transform.offset * factor + (point - center) * (1f - factor),
            ),
            imageSize,
            viewport,
        )
    }
    LaunchedEffect(viewport, imageSize) {
        transform = boundedEvidenceGalleryTransform(transform, imageSize, viewport)
    }
    LaunchedEffect(sources, selectedPath) {
        if (sources.none { it.path == selectedPath }) selectedPath = source.path
    }

    Dialog(
        onDismissRequest = onDismiss,
        properties = DialogProperties(
            usePlatformDefaultWidth = false,
            decorFitsSystemWindows = false,
        ),
    ) {
        Box(
            Modifier.fillMaxSize().background(Color.Black).clipToBounds()
                .testTag("catalogue-evidence-lightbox")
                .onSizeChanged { viewport = it }
                .focusRequester(focusRequester)
                .onPreviewKeyEvent { event ->
                    if (event.type != KeyEventType.KeyUp) {
                        false
                    } else {
                        when (event.key) {
                            Key.DirectionLeft -> {
                                navigate(-1)
                                true
                            }

                            Key.DirectionRight -> {
                                navigate(1)
                                true
                            }

                            Key.Escape -> {
                                onDismiss()
                                true
                            }

                            else -> false
                        }
                    }
                }.focusable(),
        ) {
            bitmap?.let { image ->
                Image(
                    bitmap = image,
                    contentDescription = t(
                        "Full-screen local original {number} of {count}",
                        "number" to index + 1,
                        "count" to sources.size,
                    ),
                    contentScale = ContentScale.Fit,
                    modifier = Modifier.fillMaxSize()
                        .testTag("catalogue-evidence-lightbox-image")
                        .semantics {
                            stateDescription =
                                t("Zoom {percent}%", "percent" to (transform.scale * 100).toInt())
                        }
                        .pointerInput(source.path, viewport, imageSize) {
                            detectTapGestures(onDoubleTap = { point ->
                                zoomTo(if (transform.scale > 1f) 1f else 2.5f, point)
                            })
                        }
                        .pointerInput(source.path, viewport, imageSize, sources.size) {
                            awaitEachGesture {
                                awaitFirstDown(requireUnconsumed = false)
                                var swipe = Offset.Zero
                                var transformed = false
                                do {
                                    val event = awaitPointerEvent()
                                    val pan = event.calculatePan()
                                    val zoom = event.calculateZoom()
                                    val multiplePointers = event.changes.count { it.pressed } > 1
                                    if (multiplePointers || transform.scale > 1f) {
                                        transformed = true
                                        val nextScale = (transform.scale * zoom).coerceIn(1f, 4f)
                                        val factor = nextScale / transform.scale
                                        val centroid = event.calculateCentroid(useCurrent = false)
                                        val center = Offset(
                                            viewport.width / 2f,
                                            viewport.height / 2f,
                                        )
                                        val anchor = if (centroid.isSpecified) centroid else center
                                        transform = boundedEvidenceGalleryTransform(
                                            EvidenceGalleryTransform(
                                                nextScale,
                                                transform.offset * factor +
                                                    (anchor - center) * (1f - factor) +
                                                    pan,
                                            ),
                                            imageSize,
                                            viewport,
                                        )
                                        event.changes.filter {
                                            it.positionChanged()
                                        }.forEach { it.consume() }
                                    } else if (!transformed) {
                                        swipe += pan
                                        if (abs(swipe.x) > viewConfiguration.touchSlop &&
                                            abs(swipe.x) > abs(swipe.y)
                                        ) {
                                            event.changes.filter {
                                                it.positionChanged()
                                            }.forEach { it.consume() }
                                        }
                                    }
                                } while (event.changes.any { it.pressed })
                                if (!transformed && abs(swipe.x) >= swipeThreshold &&
                                    abs(swipe.x) > abs(swipe.y) * 1.2f
                                ) {
                                    navigate(if (swipe.x < 0f) 1 else -1)
                                }
                            }
                        }
                        .graphicsLayer {
                            scaleX = transform.scale
                            scaleY = transform.scale
                            translationX = transform.offset.x
                            translationY = transform.offset.y
                        },
                )
            } ?: if (currentImage == null) {
                CircularProgressIndicator(
                    modifier = Modifier.align(Alignment.Center),
                    color = Color.White,
                )
            } else {
                Text(
                    t("This local original is unavailable."),
                    color = Color.White,
                    modifier = Modifier.align(Alignment.Center),
                )
            }
            IconButton(
                onClick = onDismiss,
                modifier = Modifier.align(Alignment.TopEnd).statusBarsPadding().padding(12.dp)
                    .background(Color.Black.copy(alpha = 0.55f), CircleShape)
                    .testTag("catalogue-evidence-lightbox-close"),
            ) {
                Icon(
                    Icons.Rounded.Close,
                    contentDescription = t("Close image preview"),
                    tint = Color.White,
                )
            }
            if (sources.size > 1) {
                IconButton(
                    enabled = index > 0,
                    onClick = { navigate(-1) },
                    modifier = Modifier.align(Alignment.CenterStart).padding(8.dp)
                        .background(Color.Black.copy(alpha = 0.55f), CircleShape)
                        .testTag("catalogue-evidence-lightbox-previous"),
                ) {
                    Icon(
                        Icons.AutoMirrored.Rounded.NavigateBefore,
                        contentDescription = t("Previous photo"),
                        tint = Color.White.copy(
                            alpha = if (index >
                                0
                            ) {
                                1f
                            } else {
                                0.3f
                            },
                        ),
                    )
                }
                IconButton(
                    enabled = index < sources.lastIndex,
                    onClick = { navigate(1) },
                    modifier = Modifier.align(Alignment.CenterEnd).padding(8.dp)
                        .background(Color.Black.copy(alpha = 0.55f), CircleShape)
                        .testTag("catalogue-evidence-lightbox-next"),
                ) {
                    Icon(
                        Icons.AutoMirrored.Rounded.NavigateNext,
                        contentDescription = t("Next photo"),
                        tint = Color.White.copy(
                            alpha = if (index <
                                sources.lastIndex
                            ) {
                                1f
                            } else {
                                0.3f
                            },
                        ),
                    )
                }
            }
            Row(
                modifier = Modifier.align(
                    Alignment.BottomCenter,
                ).navigationBarsPadding().padding(12.dp)
                    .background(Color.Black.copy(alpha = 0.55f), CircleShape),
                horizontalArrangement = Arrangement.spacedBy(4.dp),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                IconButton(
                    onClick = { zoomTo(transform.scale / 1.4f) },
                    enabled =
                        transform.scale > 1f,
                ) {
                    Icon(
                        Icons.Rounded.ZoomOut,
                        contentDescription = t("Zoom out"),
                        tint = Color.White,
                    )
                }
                Text(
                    t(
                        "{number} / {total}",
                        "number" to index + 1,
                        "total" to sources.size,
                    ),
                    color = Color.White,
                )
                IconButton(onClick = {
                    zoomTo(1f)
                }, modifier = Modifier.testTag("catalogue-evidence-lightbox-reset")) {
                    Icon(
                        Icons.Rounded.RestartAlt,
                        contentDescription = t("Fit photo"),
                        tint = Color.White,
                    )
                }
                IconButton(
                    onClick = { zoomTo(transform.scale * 1.4f) },
                    enabled =
                        transform.scale < 4f,
                ) {
                    Icon(
                        Icons.Rounded.ZoomIn,
                        contentDescription = t("Zoom in"),
                        tint = Color.White,
                    )
                }
            }
        }
        LaunchedEffect(Unit) { focusRequester.requestFocus() }
    }
}
