package io.github.lukaszliniewicz.pandary.ui.screens

import androidx.compose.foundation.Image
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Add
import androidx.compose.material.icons.rounded.Delete
import androidx.compose.material.icons.rounded.PhotoCamera
import androidx.compose.material3.Button
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.RadioButton
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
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
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.unit.dp
import io.github.lukaszliniewicz.pandary.domain.MAX_MOBILE_SPLIT_DESCRIPTION_LENGTH
import io.github.lukaszliniewicz.pandary.domain.MAX_SPLIT_NAME_LENGTH
import io.github.lukaszliniewicz.pandary.domain.MAX_SPLIT_NOTE_LENGTH
import io.github.lukaszliniewicz.pandary.domain.ManualSplitMode
import io.github.lukaszliniewicz.pandary.domain.SplitDraft
import io.github.lukaszliniewicz.pandary.domain.SplitDraftEvidenceImage
import io.github.lukaszliniewicz.pandary.domain.SplitDraftPart
import io.github.lukaszliniewicz.pandary.domain.localCropSourceOrNull
import io.github.lukaszliniewicz.pandary.domain.validationMessage
import io.github.lukaszliniewicz.pandary.media.ThumbnailDecodeRequest
import io.github.lukaszliniewicz.pandary.media.isReadableAppPrivateImageFile
import io.github.lukaszliniewicz.pandary.media.loadCachedLocalThumbnail
import io.github.lukaszliniewicz.pandary.media.tilePixels
import io.github.lukaszliniewicz.pandary.text.kindName
import io.github.lukaszliniewicz.pandary.text.t
import io.github.lukaszliniewicz.pandary.ui.components.IconTile
import io.github.lukaszliniewicz.pandary.ui.components.PageHeading
import io.github.lukaszliniewicz.pandary.ui.components.PandaryCard
import io.github.lukaszliniewicz.pandary.ui.components.SectionHeading
import io.github.lukaszliniewicz.pandary.ui.theme.PandaryDesign

/** Full-screen editor for one cached manual or server-proposed canonical split. */
@Composable
fun SplitEditorScreen(
    draft: SplitDraft,
    onDraftChange: (SplitDraft) -> Unit,
    onCancel: () -> Unit,
    onSave: (SplitDraft) -> Unit,
    allocatePartId: () -> String,
    saving: Boolean,
    modifier: Modifier = Modifier,
) {
    val appFilesDir = LocalContext.current.filesDir
    var cropTarget by remember(draft.editorId) { mutableStateOf<SplitCropTarget?>(null) }
    val validationMessage = draft.validationMessage()
    LazyColumn(
        modifier = modifier.fillMaxSize().testTag("split-editor"),
        contentPadding = PaddingValues(start = 20.dp, top = 18.dp, end = 20.dp, bottom = 30.dp),
        verticalArrangement = Arrangement.spacedBy(14.dp),
    ) {
        item {
            PageHeading(
                eyebrow = if (draft.isProposal) t("Review proposal") else t("Manual split"),
                title = t("Split into items"),
                description = if (draft.isProposal) {
                    t(
                        "Review all proposed item groups before queueing. Original evidence stays shared; the server confirms the proposal before it creates lineage.",
                    )
                } else {
                    t(
                        "Results keep the fixed type “{kind}”. Original evidence stays shared and the source remains in lineage history.",
                        "kind" to kindName(draft.source.kindLabel),
                    )
                },
            )
        }
        if (!draft.isProposal) {
            item {
                PandaryCard(modifier = Modifier.fillMaxWidth()) {
                    Column(
                        modifier = Modifier.padding(16.dp),
                        verticalArrangement = Arrangement.spacedBy(10.dp),
                    ) {
                        SectionHeading(
                            title = t("How should this split work?"),
                            description =
                                t(
                                    "Queue saves the request first. A changed server record becomes a conflict; this general split cannot safely overwrite it.",
                                ),
                        )
                        SplitModeRow(
                            mode = ManualSplitMode.DivideQuantity,
                            selected = draft.mode == ManualSplitMode.DivideQuantity,
                            enabled = draft.canUseMode(ManualSplitMode.DivideQuantity) && !saving,
                            title = t("Divide quantity"),
                            detail = draft.source.canonicalQuantity?.let { quantity ->
                                t(
                                    "Every result needs a quantity; together they must equal {quantity}. Accepted source facts are shared.",
                                    "quantity" to quantity,
                                )
                            } ?: t("This record has no accepted quantity to divide."),
                            onClick = {
                                onDraftChange(draft.changeMode(ManualSplitMode.DivideQuantity))
                            },
                        )
                        SplitModeRow(
                            mode = ManualSplitMode.CreateDistinctItems,
                            selected = draft.mode == ManualSplitMode.CreateDistinctItems,
                            enabled = !saving,
                            title = t("Create distinct items"),
                            detail = t(
                                "Quantity is optional. Source facts are not copied to the new records.",
                            ),
                            onClick = {
                                onDraftChange(draft.changeMode(ManualSplitMode.CreateDistinctItems))
                            },
                        )
                    }
                }
            }
        }
        if (draft.isProposal && draft.parts.any(SplitDraftPart::hasWebOnlyCrop)) {
            item {
                Text(
                    t(
                        "One or more model crops are malformed or cannot be safely reviewed here. Open Review on the web to retain or adjust them.",
                    ),
                    color = MaterialTheme.colorScheme.tertiary,
                    style = MaterialTheme.typography.bodyMedium,
                    modifier = Modifier.testTag("split-editor-web-crop-notice"),
                )
            }
        }
        item {
            Text(
                t(
                    "{count, plural, one {# result} other {# results}}",
                    "count" to draft.parts.size,
                ),
                style = MaterialTheme.typography.titleMedium,
                modifier = Modifier.semantics {
                    contentDescription = t(
                        "{count, plural, one {# split result} other {# split results}}",
                        "count" to draft.parts.size,
                    )
                },
            )
        }
        items(items = draft.parts, key = SplitDraftPart::id) { part ->
            SplitPartCard(
                part = part,
                index = draft.parts.indexOf(part),
                draft = draft,
                enabled = !saving,
                canRemove = !draft.isProposal && draft.parts.size > 2,
                onChange = { changed ->
                    onDraftChange(
                        draft.copy(
                            parts = draft.parts.map { current ->
                                if (current.id == changed.id) changed else current
                            },
                        ),
                    )
                },
                onCrop = { image -> cropTarget = SplitCropTarget(part.id, image) },
                onRemove = {
                    onDraftChange(draft.removePart(part.id))
                },
            )
        }
        if (!draft.isProposal) {
            item {
                TextButton(
                    onClick = { onDraftChange(draft.addPart(allocatePartId())) },
                    enabled = draft.canAddPart() && !saving,
                    modifier = Modifier.fillMaxWidth().testTag("split-editor-add-part"),
                ) {
                    Icon(Icons.Rounded.Add, contentDescription = null)
                    Text(t("Add another result"), modifier = Modifier.padding(start = 8.dp))
                }
            }
        }
        item {
            OutlinedTextField(
                value = draft.note,
                onValueChange = { value ->
                    onDraftChange(draft.copy(note = value.take(MAX_SPLIT_NOTE_LENGTH + 1)))
                },
                modifier = Modifier.fillMaxWidth().testTag("split-editor-note"),
                enabled = !saving,
                label = { Text(t("Note for lineage (optional)")) },
                supportingText = {
                    Text(
                        t(
                            "Optional · up to {maximum} characters",
                            "maximum" to MAX_SPLIT_NOTE_LENGTH,
                        ),
                    )
                },
                minLines = 2,
            )
        }
        validationMessage?.let { message ->
            item {
                Text(
                    message,
                    color = MaterialTheme.colorScheme.error,
                    style = MaterialTheme.typography.bodyMedium,
                    modifier = Modifier.testTag("split-editor-validation"),
                )
            }
        }
        item {
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.spacedBy(10.dp),
            ) {
                TextButton(
                    onClick = onCancel,
                    enabled = !saving,
                    modifier = Modifier.weight(1f).testTag("split-editor-cancel"),
                ) { Text(t("Cancel")) }
                Button(
                    onClick = { onSave(draft) },
                    enabled = validationMessage == null && !saving,
                    modifier = Modifier.weight(1f).testTag("split-editor-save"),
                ) { Text(if (saving) t("Saving…") else t("Save to Queue")) }
            }
        }
    }
    cropTarget?.let { target ->
        val part = draft.parts.firstOrNull { it.id == target.partId }
        val source = target.image.localCropSourceOrNull()
        if (
            part == null || source == null ||
            !isReadableAppPrivateImageFile(source.path, appFilesDir) ||
            target.image.mediaId !in part.cropEligibleEvidenceIds(draft)
        ) {
            cropTarget = null
        } else {
            SplitCropEditorDialog(
                source = source,
                suggestedCrop = part.suggestedCrop?.takeIf { crop ->
                    crop.sourceMediaId ==
                        target.image.mediaId
                },
                onApply = { crop ->
                    onDraftChange(
                        draft.copy(
                            parts = draft.parts.map { current ->
                                if (current.id ==
                                    part.id
                                ) {
                                    current.copy(crop = crop, representativeMediaId = null)
                                } else {
                                    current
                                }
                            },
                        ),
                    )
                    cropTarget = null
                },
                onCancel = { cropTarget = null },
            )
        }
    }
}

private data class SplitCropTarget(val partId: String, val image: SplitDraftEvidenceImage)

private fun SplitDraftPart.cropEligibleEvidenceIds(draft: SplitDraft): Set<String> =
    if (draft.isProposal) {
        allowedEvidenceMediaIds.toSet()
    } else {
        draft.source.evidenceImages.mapTo(mutableSetOf(), SplitDraftEvidenceImage::mediaId)
    }

@Composable
private fun SplitModeRow(
    mode: ManualSplitMode,
    selected: Boolean,
    enabled: Boolean,
    title: String,
    detail: String,
    onClick: () -> Unit,
) {
    Row(
        modifier = Modifier
            .fillMaxWidth()
            .clip(RoundedCornerShape(12.dp))
            .clickable(enabled = enabled && !selected, onClick = onClick)
            .padding(8.dp)
            .testTag("split-editor-mode-${mode.name}"),
        horizontalArrangement = Arrangement.spacedBy(10.dp),
        verticalAlignment = Alignment.Top,
    ) {
        RadioButton(selected = selected, onClick = if (enabled && !selected) onClick else null)
        Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(2.dp)) {
            Text(title, style = MaterialTheme.typography.titleSmall)
            Text(
                detail,
                style = MaterialTheme.typography.bodySmall,
                color = PandaryDesign.colors.muted,
            )
        }
    }
}

@Composable
private fun SplitPartCard(
    part: SplitDraftPart,
    index: Int,
    draft: SplitDraft,
    enabled: Boolean,
    canRemove: Boolean,
    onChange: (SplitDraftPart) -> Unit,
    onCrop: (SplitDraftEvidenceImage) -> Unit,
    onRemove: () -> Unit,
) {
    val appFilesDir = LocalContext.current.filesDir
    PandaryCard(modifier = Modifier.fillMaxWidth().testTag("split-editor-part-${part.id}")) {
        Column(
            modifier = Modifier.padding(16.dp),
            verticalArrangement = Arrangement.spacedBy(10.dp),
        ) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text(
                    t("Result {number}", "number" to index + 1),
                    style = MaterialTheme.typography.titleMedium,
                    modifier = Modifier.weight(1f),
                )
                if (canRemove) {
                    TextButton(
                        onClick = onRemove,
                        enabled = enabled,
                        modifier = Modifier.testTag("split-editor-remove-${part.id}"),
                    ) {
                        Icon(Icons.Rounded.Delete, contentDescription = null)
                        Text(t("Remove"))
                    }
                }
            }
            OutlinedTextField(
                value = part.name,
                onValueChange = { value ->
                    onChange(part.copy(name = value.take(MAX_SPLIT_NAME_LENGTH + 1)))
                },
                modifier = Modifier.fillMaxWidth().testTag("split-editor-name-${part.id}"),
                enabled = enabled,
                label = { Text(t("Name")) },
                singleLine = true,
            )
            OutlinedTextField(
                value = part.description,
                onValueChange = { value ->
                    onChange(
                        part.copy(
                            description = value.take(MAX_MOBILE_SPLIT_DESCRIPTION_LENGTH + 1),
                        ),
                    )
                },
                modifier = Modifier.fillMaxWidth().testTag("split-editor-description-${part.id}"),
                enabled = enabled,
                label = { Text(t("Description (optional)")) },
                minLines = 2,
            )
            part.kindLabel?.let { label ->
                Text(
                    t("Type: {kind}", "kind" to kindName(label)),
                    style = MaterialTheme.typography.bodySmall,
                    color = PandaryDesign.colors.muted,
                )
            }
            OutlinedTextField(
                value = part.quantityText,
                onValueChange = { value ->
                    onChange(part.copy(quantityText = value.filter(Char::isDigit).take(8)))
                },
                modifier = Modifier.fillMaxWidth().testTag("split-editor-quantity-${part.id}"),
                enabled = enabled,
                label = {
                    Text(
                        if (draft.mode == ManualSplitMode.DivideQuantity) {
                            t("Quantity")
                        } else {
                            t("Quantity (optional)")
                        },
                    )
                },
                keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Number),
                singleLine = true,
            )
            Text(t("Representative photo"), style = MaterialTheme.typography.titleSmall)
            Text(
                t(
                    "Choose an exact cached original or leave selection automatic. Thumbnails never download server-only images.",
                ),
                style = MaterialTheme.typography.bodySmall,
                color = PandaryDesign.colors.muted,
            )
            SplitRepresentativeOption(
                selected = part.representativeMediaId == null && part.crop == null,
                title = t("Automatic"),
                detail = if (draft.isProposal) {
                    t("Let Pandary choose from this proposed item's assigned evidence.")
                } else {
                    t("Let Pandary choose from the shared original evidence.")
                },
                image = null,
                enabled = enabled,
                onClick = { onChange(part.copy(representativeMediaId = null, crop = null)) },
                testTag = "split-editor-representative-${part.id}-automatic",
            )
            draft.source.evidenceImages
                .filter { image ->
                    !draft.isProposal ||
                        image.mediaId in part.allowedEvidenceMediaIds
                }
                .forEach { image ->
                    val imageIndex = draft.source.evidenceImages.indexOf(image)
                    SplitRepresentativeOption(
                        selected = part.representativeMediaId == image.mediaId,
                        title = t("Original photo {number}", "number" to imageIndex + 1),
                        detail = image.label,
                        image = image,
                        enabled = enabled,
                        onClick = {
                            onChange(part.copy(representativeMediaId = image.mediaId, crop = null))
                        },
                        testTag = "split-editor-representative-${part.id}-$imageIndex",
                    )
                }
            part.crop?.let { crop ->
                val sourceIndex = draft.source.evidenceImages.indexOfFirst { image ->
                    image.mediaId == crop.sourceMediaId
                }
                val sourceImage = draft.source.evidenceImages.getOrNull(sourceIndex)
                SplitRepresentativeOption(
                    selected = part.representativeMediaId == null,
                    title = if (sourceIndex >= 0) {
                        t("Cropped original photo {number}", "number" to sourceIndex + 1)
                    } else {
                        t("Cropped original photo")
                    },
                    detail = t(
                        "Saved with this split · the server will prepare its derived representative after queueing.",
                    ),
                    image = sourceImage,
                    enabled = enabled,
                    onClick = { onChange(part.copy(representativeMediaId = null)) },
                    testTag = "split-editor-representative-${part.id}-cropped",
                )
            }
            Text(t("Crop original photo"), style = MaterialTheme.typography.titleSmall)
            part.crop?.let { crop ->
                Text(
                    t(
                        "Crop applied from original photo {number}. Choosing Automatic or an original photo clears it.",
                        "number" to draft.source.evidenceImages.indexOfFirst {
                            it.mediaId == crop.sourceMediaId
                        } + 1,
                    ),
                    style = MaterialTheme.typography.bodySmall,
                    color = PandaryDesign.colors.muted,
                    modifier = Modifier.testTag("split-editor-crop-applied-${part.id}"),
                )
            }
            part.suggestedCrop?.let { suggested ->
                Text(
                    if (suggested.sourceMediaId in part.cropEligibleEvidenceIds(draft) &&
                        draft.source.evidenceImages.firstOrNull {
                            it.mediaId ==
                                suggested.sourceMediaId
                        }
                            ?.localCropSourceOrNull()
                            ?.let { source ->
                                isReadableAppPrivateImageFile(source.path, appFilesDir)
                            } ==
                        true
                    ) {
                        t(
                            "The model suggested a crop. Open it and press Apply crop to include it; saving now omits it.",
                        )
                    } else {
                        t(
                            "The model suggested a crop, but its original is not safely stored on this phone. Review it on the web.",
                        )
                    },
                    style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.tertiary,
                    modifier = Modifier.testTag("split-editor-crop-suggestion-${part.id}"),
                )
            }
            draft.source.evidenceImages
                .filter { image -> image.mediaId in part.cropEligibleEvidenceIds(draft) }
                .forEach { image ->
                    val index = draft.source.evidenceImages.indexOf(image)
                    val localSource = image.localCropSourceOrNull()
                        ?.takeIf { source ->
                            isReadableAppPrivateImageFile(source.path, appFilesDir)
                        }
                    TextButton(
                        onClick = { onCrop(image) },
                        enabled = enabled && localSource != null,
                        modifier = Modifier
                            .fillMaxWidth()
                            .testTag("split-editor-crop-${part.id}-$index"),
                    ) {
                        Text(
                            if (localSource == null) {
                                t(
                                    "Original photo {number} · cropping unavailable on this phone",
                                    "number" to index + 1,
                                )
                            } else {
                                t("Crop original photo {number}", "number" to index + 1)
                            },
                        )
                    }
                }
        }
    }
}

@Composable
private fun SplitRepresentativeOption(
    selected: Boolean,
    title: String,
    detail: String,
    image: SplitDraftEvidenceImage?,
    enabled: Boolean,
    onClick: () -> Unit,
    testTag: String,
) {
    val context = LocalContext.current
    val density = LocalDensity.current.density
    val request = remember(density) {
        ThumbnailDecodeRequest(
            maxLongSidePx = 640,
            minShortSidePx = tilePixels(54f, density),
        )
    }
    val localBitmap by produceState<ImageBitmap?>(
        initialValue = null,
        key1 = image?.localPath,
        key2 = context.filesDir,
        key3 = request,
    ) {
        value = image?.localPath?.let { path ->
            loadCachedLocalThumbnail(path, context.filesDir, request)?.asImageBitmap()
        }
    }
    Row(
        modifier = Modifier
            .fillMaxWidth()
            .clip(RoundedCornerShape(12.dp))
            .clickable(enabled = enabled && !selected, onClick = onClick)
            .padding(8.dp)
            .semantics {
                this[androidx.compose.ui.semantics.SemanticsProperties.Selected] = selected
            }
            .testTag(testTag),
        horizontalArrangement = Arrangement.spacedBy(10.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        if (localBitmap != null) {
            Image(
                bitmap = requireNotNull(localBitmap),
                contentDescription = null,
                modifier = Modifier.size(54.dp).clip(RoundedCornerShape(9.dp)),
                contentScale = ContentScale.Crop,
            )
        } else {
            IconTile(
                icon = Icons.Rounded.PhotoCamera,
                contentDescription = null,
                modifier = Modifier.size(42.dp),
            )
        }
        Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(2.dp)) {
            Text(title, style = MaterialTheme.typography.titleSmall)
            Text(
                if (image?.localPath ==
                    null
                ) {
                    "$detail · ${t("Stored on server, not downloaded")}"
                } else {
                    detail
                },
                style = MaterialTheme.typography.bodySmall,
                color = PandaryDesign.colors.muted,
            )
        }
        RadioButton(selected = selected, onClick = if (enabled && !selected) onClick else null)
    }
}
