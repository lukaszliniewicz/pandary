package io.github.lukaszliniewicz.pandary.ui.screens

import androidx.activity.compose.BackHandler
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.gestures.awaitEachGesture
import androidx.compose.foundation.gestures.awaitFirstDown
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Button
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Slider
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clipToBounds
import androidx.compose.ui.focus.onFocusChanged
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Rect
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.layout.onSizeChanged
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.unit.IntSize
import androidx.compose.ui.unit.dp
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogProperties
import io.github.lukaszliniewicz.pandary.domain.SplitCropGeometry
import io.github.lukaszliniewicz.pandary.domain.SplitCropInteraction
import io.github.lukaszliniewicz.pandary.media.SplitCropBitmapLoad
import io.github.lukaszliniewicz.pandary.media.SplitCropLocalSource
import io.github.lukaszliniewicz.pandary.media.loadVerifiedOrientedSplitCropBitmap
import io.github.lukaszliniewicz.pandary.sync.NORMALIZED_ORIENTATION_V1
import io.github.lukaszliniewicz.pandary.sync.NodeSplitCrop
import io.github.lukaszliniewicz.pandary.sync.NodeSplitCropRect
import io.github.lukaszliniewicz.pandary.text.t
import java.math.BigDecimal

/** A full-screen, local-only crop editor. No server image is ever fetched here. */
@Composable
internal fun SplitCropEditorDialog(
    source: SplitCropLocalSource,
    suggestedCrop: NodeSplitCrop?,
    onApply: (NodeSplitCrop) -> Unit,
    onCancel: () -> Unit,
) {
    val context = LocalContext.current
    var load by remember(source) { mutableStateOf<SplitCropLoadState>(SplitCropLoadState.Loading) }
    LaunchedEffect(source) {
        load = when (val result = loadVerifiedOrientedSplitCropBitmap(source, context.filesDir)) {
            is SplitCropBitmapLoad.Ready -> SplitCropLoadState.Ready(result)
            SplitCropBitmapLoad.Unavailable -> SplitCropLoadState.Unavailable
        }
    }
    Dialog(
        onDismissRequest = onCancel,
        properties = DialogProperties(usePlatformDefaultWidth = false),
    ) {
        BackHandler(onBack = onCancel)
        Surface(modifier = Modifier.fillMaxSize()) {
            when (val state = load) {
                SplitCropLoadState.Loading -> CropLoading(onCancel)

                SplitCropLoadState.Unavailable -> CropUnavailable(onCancel)

                is SplitCropLoadState.Ready -> {
                    DisposableEffect(state.value.bitmap) {
                        onDispose { state.value.bitmap.recycle() }
                    }
                    val modelSuggested = suggestedCrop?.takeIf { crop ->
                        crop.sourceMediaId == source.mediaId &&
                            crop.coordinateSpace == NORMALIZED_ORIENTATION_V1 &&
                            SplitCropGeometry.containsPersisted(crop.rect)
                    }
                    val editableSuggestion = modelSuggested?.takeIf { crop ->
                        SplitCropGeometry.contains(crop.rect)
                    }
                    SplitCropWorkspace(
                        source = source,
                        bitmap = state.value.bitmap.asImageBitmap(),
                        initialRect = editableSuggestion?.rect ?: SplitCropGeometry.fullImage(),
                        modelSuggested = modelSuggested != null,
                        suggestionNeedsAdjustment =
                            modelSuggested != null && editableSuggestion == null,
                        onApply = { rect ->
                            onApply(
                                NodeSplitCrop(
                                    sourceMediaId = source.mediaId,
                                    rect = rect,
                                    coordinateSpace = NORMALIZED_ORIENTATION_V1,
                                ),
                            )
                        },
                        onCancel = onCancel,
                    )
                }
            }
        }
    }
}

private sealed interface SplitCropLoadState {
    data object Loading : SplitCropLoadState
    data object Unavailable : SplitCropLoadState
    data class Ready(val value: SplitCropBitmapLoad.Ready) : SplitCropLoadState
}

@Composable
private fun CropLoading(onCancel: () -> Unit) {
    Column(
        modifier = Modifier.fillMaxSize().padding(24.dp),
        verticalArrangement = Arrangement.Center,
        horizontalAlignment = Alignment.CenterHorizontally,
    ) {
        CircularProgressIndicator(modifier = Modifier.size(42.dp))
        Text(t("Checking the saved original…"), modifier = Modifier.padding(top = 16.dp))
        TextButton(onClick = onCancel, modifier = Modifier.testTag("split-crop-cancel-loading")) {
            Text(t("Cancel"))
        }
    }
}

@Composable
private fun CropUnavailable(onCancel: () -> Unit) {
    Column(
        modifier = Modifier.fillMaxSize().padding(24.dp),
        verticalArrangement = Arrangement.Center,
        horizontalAlignment = Alignment.CenterHorizontally,
    ) {
        Text(
            t("This original is not available for a safe crop on this phone."),
            style = MaterialTheme.typography.titleMedium,
        )
        Text(
            t(
                "It may be remote-only, changed, incomplete, or no longer a direct saved photo. No copy was downloaded.",
            ),
            modifier = Modifier.padding(top = 10.dp),
            style = MaterialTheme.typography.bodyMedium,
        )
        Button(
            onClick = onCancel,
            modifier = Modifier.padding(top = 16.dp).testTag("split-crop-close-unavailable"),
        ) {
            Text(t("Back to split"))
        }
    }
}

@Composable
private fun SplitCropWorkspace(
    source: SplitCropLocalSource,
    bitmap: androidx.compose.ui.graphics.ImageBitmap,
    initialRect: NodeSplitCropRect,
    modelSuggested: Boolean,
    suggestionNeedsAdjustment: Boolean,
    onApply: (NodeSplitCropRect) -> Unit,
    onCancel: () -> Unit,
) {
    var rect by remember(source, initialRect) { mutableStateOf(initialRect) }
    Column(
        modifier = Modifier
            .fillMaxSize()
            .verticalScroll(rememberScrollState())
            .padding(20.dp),
        verticalArrangement = Arrangement.spacedBy(14.dp),
    ) {
        Text(t("Crop original photo"), style = MaterialTheme.typography.headlineSmall)
        Text(
            if (suggestionNeedsAdjustment) {
                t(
                    "The model crop is smaller than Android’s 2% editing minimum, so this starts at the full image. Choose and apply an editable crop to save one.",
                )
            } else if (modelSuggested) {
                t("The model suggested this crop. It will only be saved if you press Apply crop.")
            } else {
                t(
                    "This creates a derived cover from the verified original; it does not edit the photo.",
                )
            },
            style = MaterialTheme.typography.bodyMedium,
        )
        CropCanvas(
            bitmap = bitmap,
            rect = rect,
            onRectChange = { rect = it },
            modifier = Modifier.fillMaxWidth().heightIn(
                min = 240.dp,
                max = 560.dp,
            ).testTag("split-crop-canvas"),
        )
        CropPercentageControls(rect = rect, onRectChange = { rect = it })
        Row(
            horizontalArrangement = Arrangement.spacedBy(10.dp),
            modifier = Modifier.fillMaxWidth(),
        ) {
            TextButton(
                onClick = { rect = SplitCropGeometry.fullImage() },
                modifier = Modifier.weight(1f).testTag("split-crop-reset"),
            ) { Text(t("Full image")) }
            TextButton(
                onClick = onCancel,
                modifier = Modifier.weight(1f).testTag("split-crop-cancel"),
            ) {
                Text(t("Cancel"))
            }
            Button(
                onClick = { onApply(rect) },
                modifier = Modifier.weight(1f).testTag("split-crop-apply"),
            ) { Text(t("Apply crop")) }
        }
    }
}

@Composable
internal fun CropCanvas(
    bitmap: androidx.compose.ui.graphics.ImageBitmap,
    rect: NodeSplitCropRect,
    onRectChange: (NodeSplitCropRect) -> Unit,
    modifier: Modifier = Modifier,
) {
    var size by remember { mutableStateOf(IntSize.Zero) }
    var interaction by remember { mutableStateOf(SplitCropInteraction()) }
    val latestRect by rememberUpdatedState(rect)
    val density = LocalDensity.current
    val minimumTouchPixels = with(density) { 32.dp.toPx() }
    val visibleHandleRadius = with(density) { 12.dp.toPx() }
    val bounds = remember(size, bitmap.width, bitmap.height) {
        if (size.width <= 0 || size.height <= 0) {
            null
        } else {
            SplitCropGeometry.paintedBounds(
                containerWidth = size.width.toFloat(),
                containerHeight = size.height.toFloat(),
                imageWidth = bitmap.width.toFloat(),
                imageHeight = bitmap.height.toFloat(),
            )
        }
    }
    val hitRadius = remember(bounds, minimumTouchPixels) {
        bounds?.let { SplitCropGeometry.hitRadius(it, minimumTouchPixels) }
    }
    Box(
        modifier = modifier
            .background(Color.Black)
            .clipToBounds(),
    ) {
        Image(
            bitmap = bitmap,
            contentDescription = null,
            modifier = Modifier.matchParentSize(),
            contentScale = ContentScale.Fit,
            alignment = Alignment.Center,
        )
        Canvas(
            modifier = Modifier
                .matchParentSize()
                .onSizeChanged { measured -> size = measured }
                .pointerInput(bounds, hitRadius) {
                    val painted = bounds ?: return@pointerInput
                    val radius = hitRadius ?: return@pointerInput
                    val paddingX = radius.x.toFloat() * painted.width
                    val paddingY = radius.y.toFloat() * painted.height
                    awaitEachGesture {
                        val down = awaitFirstDown(requireUnconsumed = false)
                        if (!painted.contains(
                                down.position.x,
                                down.position.y,
                                paddingX,
                                paddingY,
                            )
                        ) {
                            return@awaitEachGesture
                        }
                        val started = interaction.begin(
                            down.id.value,
                            latestRect,
                            SplitCropGeometry.mapPointer(down.position.x, down.position.y, painted),
                            radius,
                        )
                        // Nothing was grabbed, so the drag belongs to the page's scrolling.
                        if (started.pointerId != down.id.value) return@awaitEachGesture
                        interaction = started
                        var active = true
                        while (active) {
                            val event = awaitPointerEvent()
                            val change = event.changes.firstOrNull { pointer ->
                                pointer.id ==
                                    down.id
                            }
                            if (change == null) continue
                            if (change.pressed) {
                                interaction.update(
                                    down.id.value,
                                    SplitCropGeometry.mapPointer(
                                        change.position.x,
                                        change.position.y,
                                        painted,
                                    ),
                                )?.let(onRectChange)
                                change.consume()
                            } else {
                                interaction = interaction.end(down.id.value)
                                active = false
                            }
                        }
                    }
                },
            onDraw = {
                val painted = bounds ?: return@Canvas
                val crop = Rect(
                    left = painted.left + rect.x.toFloat() * painted.width,
                    top = painted.top + rect.y.toFloat() * painted.height,
                    right = painted.left + (rect.x + rect.width).toFloat() * painted.width,
                    bottom = painted.top + (rect.y + rect.height).toFloat() * painted.height,
                )
                drawRect(
                    Color.Black.copy(alpha = 0.55f),
                    topLeft = Offset(painted.left, painted.top),
                    size = androidx.compose.ui.geometry.Size(painted.width, crop.top - painted.top),
                )
                drawRect(
                    Color.Black.copy(alpha = 0.55f),
                    topLeft = Offset(painted.left, crop.bottom),
                    size = androidx.compose.ui.geometry.Size(
                        painted.width,
                        painted.top + painted.height - crop.bottom,
                    ),
                )
                drawRect(
                    Color.Black.copy(alpha = 0.55f),
                    topLeft = Offset(painted.left, crop.top),
                    size = androidx.compose.ui.geometry.Size(crop.left - painted.left, crop.height),
                )
                drawRect(
                    Color.Black.copy(alpha = 0.55f),
                    topLeft = Offset(crop.right, crop.top),
                    size = androidx.compose.ui.geometry.Size(
                        painted.left + painted.width - crop.right,
                        crop.height,
                    ),
                )
                drawRect(
                    Color.White,
                    topLeft = crop.topLeft,
                    size = crop.size,
                    style = androidx.compose.ui.graphics.drawscope.Stroke(3f),
                )
                listOf(
                    crop.topLeft,
                    crop.topRight,
                    crop.bottomLeft,
                    crop.bottomRight,
                ).forEach { point ->
                    drawCircle(Color.White, radius = visibleHandleRadius, center = point)
                }
            },
        )
    }
}

@Composable
private fun CropPercentageControls(
    rect: NodeSplitCropRect,
    onRectChange: (NodeSplitCropRect) -> Unit,
) {
    Text(t("Precise crop"), style = MaterialTheme.typography.titleMedium)
    CropAxisControl(
        t("Left"),
        "x",
        rect.x,
        SplitCropGeometry.zero,
        SplitCropGeometry.one - rect.width,
    ) { value ->
        onRectChange(SplitCropGeometry.rect(value, rect.y, rect.width, rect.height))
    }
    CropAxisControl(
        t("Top"),
        "y",
        rect.y,
        SplitCropGeometry.zero,
        SplitCropGeometry.one - rect.height,
    ) { value ->
        onRectChange(SplitCropGeometry.rect(rect.x, value, rect.width, rect.height))
    }
    CropAxisControl(
        t("Width"),
        "width",
        rect.width,
        SplitCropGeometry.minimumSize,
        SplitCropGeometry.one - rect.x,
    ) { value ->
        onRectChange(SplitCropGeometry.rect(rect.x, rect.y, value, rect.height))
    }
    CropAxisControl(
        t("Height"),
        "height",
        rect.height,
        SplitCropGeometry.minimumSize,
        SplitCropGeometry.one - rect.y,
    ) { value ->
        onRectChange(SplitCropGeometry.rect(rect.x, rect.y, rect.width, value))
    }
}

private data class CropPercentDraft(val text: String, val appliesTo: BigDecimal)

@Composable
internal fun CropAxisControl(
    label: String,
    key: String,
    value: BigDecimal,
    min: BigDecimal,
    max: BigDecimal,
    onChange: (BigDecimal) -> Unit,
) {
    val percent = (value * BigDecimal(100)).stripTrailingZeros().toPlainString()
    val sliderEnabled = min < max
    // Typing keeps its own text, so "12." or an empty field survives until it is a
    // usable number. The text gives way as soon as the crop changes by other means.
    var draft by remember { mutableStateOf<CropPercentDraft?>(null) }
    val typed = draft?.takeIf { it.appliesTo.compareTo(value) == 0 }
    fun fractionOrNull(input: String): BigDecimal? = input.replace(',', '.').toBigDecimalOrNull()
        ?.divide(BigDecimal(100))
        ?.takeIf { it in min..max }
    Column(modifier = Modifier.fillMaxWidth()) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Text(label, modifier = Modifier.weight(1f), style = MaterialTheme.typography.bodyMedium)
            OutlinedTextField(
                value = typed?.text ?: percent,
                onValueChange = { input ->
                    val fraction = fractionOrNull(input)
                    draft = CropPercentDraft(input, fraction ?: value)
                    fraction?.let(onChange)
                },
                modifier = Modifier
                    .widthIn(max = 128.dp)
                    .onFocusChanged { if (!it.isFocused) draft = null }
                    .testTag("split-crop-percent-$key"),
                isError = typed != null && fractionOrNull(typed.text) == null,
                label = { Text(t("Percent")) },
                suffix = { Text("%") },
                keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Decimal),
                singleLine = true,
            )
        }
        Slider(
            value = if (sliderEnabled) value.toFloat() else 0f,
            onValueChange = { changed ->
                onChange(SplitCropGeometry.sliderValue(changed, min, max))
            },
            valueRange = if (sliderEnabled) min.toFloat()..max.toFloat() else 0f..1f,
            enabled = sliderEnabled,
            modifier = Modifier.fillMaxWidth().testTag("split-crop-slider-$key"),
        )
    }
}
