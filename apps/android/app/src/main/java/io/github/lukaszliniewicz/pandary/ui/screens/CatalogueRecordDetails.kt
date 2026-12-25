package io.github.lukaszliniewicz.pandary.ui.screens

import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.KeyboardArrowRight
import androidx.compose.material.icons.rounded.Check
import androidx.compose.material.icons.rounded.Close
import androidx.compose.material.icons.rounded.KeyboardArrowDown
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import io.github.lukaszliniewicz.pandary.domain.CatalogueEntry
import io.github.lukaszliniewicz.pandary.domain.CatalogueSuggestion
import io.github.lukaszliniewicz.pandary.sync.ReviewDecisionRequest
import io.github.lukaszliniewicz.pandary.text.propertyName
import io.github.lukaszliniewicz.pandary.text.t
import io.github.lukaszliniewicz.pandary.ui.components.PandaryCard
import io.github.lukaszliniewicz.pandary.ui.theme.PandaryDesign

/** Confidence below this is worth telling the person about; above it, it is just noise. */
internal const val SUGGESTION_CONFIDENCE_SHOWN_BELOW = 0.8

/** The values people look for first, in the order they appear on the record page. */
private val DETAIL_SLOTS get() = listOf(
    "brand" to t("Brand"),
    "model" to t("Model"),
    "object_type" to t("Type"),
    "taxonomy" to t("Category"),
    "colour" to t("Colour"),
    "description" to t("Description"),
)

/** Model output that duplicates the name, or exists only to feed search. */
private val HIDDEN_DETAIL_KEYS = setOf("title", "search_description")

internal const val TEXT_ON_ITEM_KEY = "ocr_text"

private val SLOT_KEYS get() = DETAIL_SLOTS.map { it.first }.toSet()

internal fun normalisedDetailKey(key: String): String = when (val lower = key.trim().lowercase()) {
    "color" -> "colour"
    "category", "categories" -> "taxonomy"
    else -> lower
}

/** True for keys the Details section owns, so other cards do not repeat them. */
internal fun isRecordDetailKey(key: String): Boolean = normalisedDetailKey(key).let {
    it in SLOT_KEYS || it in HIDDEN_DETAIL_KEYS || it == TEXT_ON_ITEM_KEY
}

internal data class RecordDetailRow(
    val label: String,
    val value: String,
    /** Non-null for an unconfirmed AI value. */
    val suggestion: CatalogueSuggestion? = null,
) {
    val isConfirmed: Boolean get() = suggestion == null
}

internal data class RecordDetails(
    val rows: List<RecordDetailRow>,
    /** Text read off the item, collapsed by default. */
    val textOnItem: RecordDetailRow?,
    /** Every proposal the phone may decide, including ones the page does not show. */
    val decidable: List<CatalogueSuggestion>,
    /** Slots that already show a confirmed value, so Properties need not repeat them. */
    val confirmedKeys: Set<String> = emptySet(),
)

internal fun CatalogueSuggestion.canBeDecidedOnThisPhone(): Boolean = proposalId != null &&
    subjectType != null && reviewState?.trim()?.lowercase() == "proposed"

internal fun suggestionConfidenceLabel(confidence: Double?): String? =
    confidence?.takeIf { it < SUGGESTION_CONFIDENCE_SHOWN_BELOW }
        ?.let { sure ->
            t(
                "{percent, number}% sure",
                "percent" to Math.round(sure * 100),
            )
        }

internal fun recordDetails(entry: CatalogueEntry): RecordDetails {
    val suggestions = entry.suggestions
    val rows = mutableListOf<RecordDetailRow>()
    val confirmedKeys = mutableSetOf<String>()
    for ((slot, label) in DETAIL_SLOTS) {
        val confirmed = when (slot) {
            "taxonomy" -> entry.categories.filter { it.isCanonical }
                .joinToString("; ") { categoryPathLabel(it) }
                .ifBlank { null }

            "description" -> entry.description?.trim()?.takeIf(String::isNotEmpty)
                ?: entry.facts.firstOrNull { normalisedDetailKey(it.key) == slot }?.value

            else -> entry.facts.firstOrNull { normalisedDetailKey(it.key) == slot }?.value
        }?.trim()?.takeIf(String::isNotEmpty)
        if (confirmed != null) {
            rows += RecordDetailRow(label, confirmed)
            confirmedKeys += slot
        }
        suggestions.filter { normalisedDetailKey(it.key) == slot }
            .filter { it.value.trim() != confirmed }
            .forEach { rows += RecordDetailRow(label, it.value.trim(), it) }
    }
    suggestions
        .filterNot { isRecordDetailKey(it.key) }
        .forEach { rows += RecordDetailRow(propertyName(it.label), it.value.trim(), it) }
    val textSuggestion = suggestions.firstOrNull { normalisedDetailKey(it.key) == TEXT_ON_ITEM_KEY }
    val confirmedText = entry.facts.firstOrNull { normalisedDetailKey(it.key) == TEXT_ON_ITEM_KEY }
    val textOnItem = when {
        confirmedText != null -> RecordDetailRow(t("Text on the item"), confirmedText.value)

        textSuggestion != null ->
            RecordDetailRow(t("Text on the item"), textSuggestion.value, textSuggestion)

        else -> null
    }
    return RecordDetails(
        rows = rows,
        textOnItem = textOnItem,
        decidable = suggestions.filter(CatalogueSuggestion::canBeDecidedOnThisPhone)
            .distinctBy { it.proposalId },
        confirmedKeys = confirmedKeys,
    )
}

internal fun suggestionDecisions(
    suggestions: List<CatalogueSuggestion>,
    decision: String,
): List<ReviewDecisionRequest> = suggestions
    .filter(CatalogueSuggestion::canBeDecidedOnThisPhone)
    .distinctBy { it.proposalId }
    .map {
        ReviewDecisionRequest(
            requireNotNull(it.proposalId),
            requireNotNull(it.subjectType),
            decision,
        )
    }

/** The small "AI" mark on a value nobody has confirmed yet. */
@Composable
internal fun AiTag(modifier: Modifier = Modifier) {
    Surface(
        modifier = modifier,
        shape = RoundedCornerShape(6.dp),
        color = MaterialTheme.colorScheme.primaryContainer,
        contentColor = MaterialTheme.colorScheme.onPrimaryContainer,
    ) {
        Text(
            "AI",
            style = MaterialTheme.typography.labelSmall,
            modifier = Modifier.padding(horizontal = 6.dp, vertical = 1.dp),
        )
    }
}

@Composable
internal fun RecordDetailsSection(
    details: RecordDetails,
    canDecide: Boolean,
    deciding: Boolean,
    onDecide: (List<ReviewDecisionRequest>) -> Unit,
) {
    if (details.rows.isEmpty() && details.textOnItem == null) return
    val acceptable = details.decidable
    Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Text(
                t("Details"),
                style = MaterialTheme.typography.titleMedium,
                modifier = Modifier.weight(1f),
            )
            if (canDecide && acceptable.isNotEmpty()) {
                TextButton(
                    onClick = { onDecide(suggestionDecisions(acceptable, "accept")) },
                    enabled = !deciding,
                    modifier = Modifier.testTag("catalogue-accept-all"),
                ) { Text(t("Accept all")) }
            }
        }
        PandaryCard(modifier = Modifier.fillMaxWidth().testTag("catalogue-details")) {
            Column(
                modifier = Modifier.padding(16.dp),
                verticalArrangement = Arrangement.spacedBy(14.dp),
            ) {
                details.rows.forEach { row ->
                    DetailValue(row, canDecide, deciding, onDecide)
                }
                details.textOnItem?.let { row ->
                    TextOnItem(row, canDecide, deciding, onDecide)
                }
            }
        }
    }
}

@Composable
private fun DetailValue(
    row: RecordDetailRow,
    canDecide: Boolean,
    deciding: Boolean,
    onDecide: (List<ReviewDecisionRequest>) -> Unit,
) {
    var expanded by rememberSaveable(row.label, row.value) { mutableStateOf(false) }
    val long = row.value.length > 140
    Column(verticalArrangement = Arrangement.spacedBy(2.dp)) {
        DetailValueHeader(row.label, row.suggestion, canDecide, deciding, onDecide)
        Text(
            text = detailPreviewText(row.value, DETAIL_DESCRIPTION_MAX_CHARS),
            style = MaterialTheme.typography.bodyLarge,
            maxLines = if (expanded || !long) Int.MAX_VALUE else 3,
            overflow = TextOverflow.Ellipsis,
            modifier = if (long) Modifier.clickable { expanded = !expanded } else Modifier,
        )
    }
}

@Composable
private fun DetailValueHeader(
    label: String,
    suggestion: CatalogueSuggestion?,
    canDecide: Boolean,
    deciding: Boolean,
    onDecide: (List<ReviewDecisionRequest>) -> Unit,
    showLabel: Boolean = true,
) {
    Row(
        modifier = Modifier.fillMaxWidth(),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(6.dp),
    ) {
        if (showLabel) {
            Text(
                label,
                style = MaterialTheme.typography.labelMedium,
                color = PandaryDesign.colors.muted,
            )
        }
        if (suggestion != null) AiTag()
        suggestionConfidenceLabel(suggestion?.confidence)?.let { sure ->
            Text(
                sure,
                style = MaterialTheme.typography.labelSmall,
                color = PandaryDesign.colors.muted,
            )
        }
        Spacer(Modifier.weight(1f))
        if (suggestion != null && canDecide && suggestion.canBeDecidedOnThisPhone()) {
            val single = listOf(suggestion)
            IconButton(
                onClick = { onDecide(suggestionDecisions(single, "reject")) },
                enabled = !deciding,
                modifier = Modifier.size(36.dp).testTag("catalogue-reject-${suggestion.key}"),
            ) {
                Icon(
                    Icons.Rounded.Close,
                    contentDescription = t(
                        "Reject the suggestion for {property}",
                        "property" to label,
                    ),
                    modifier = Modifier.size(20.dp),
                )
            }
            IconButton(
                onClick = { onDecide(suggestionDecisions(single, "accept")) },
                enabled = !deciding,
                modifier = Modifier.size(36.dp).testTag("catalogue-accept-${suggestion.key}"),
            ) {
                Icon(
                    Icons.Rounded.Check,
                    contentDescription = t(
                        "Accept the suggestion for {property}",
                        "property" to label,
                    ),
                    tint = MaterialTheme.colorScheme.primary,
                    modifier = Modifier.size(20.dp),
                )
            }
        }
    }
}

@Composable
private fun TextOnItem(
    row: RecordDetailRow,
    canDecide: Boolean,
    deciding: Boolean,
    onDecide: (List<ReviewDecisionRequest>) -> Unit,
) {
    var expanded by rememberSaveable { mutableStateOf(false) }
    Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
        Row(
            modifier = Modifier
                .fillMaxWidth()
                .clickable { expanded = !expanded }
                .testTag("catalogue-text-on-item"),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(6.dp),
        ) {
            Text(
                row.label,
                style = MaterialTheme.typography.labelMedium,
                color = PandaryDesign.colors.muted,
            )
            Icon(
                if (expanded) {
                    Icons.Rounded.KeyboardArrowDown
                } else {
                    Icons.AutoMirrored.Rounded.KeyboardArrowRight
                },
                contentDescription = if (expanded) t("Hide text") else t("Show text"),
                modifier = Modifier.size(18.dp),
                tint = PandaryDesign.colors.muted,
            )
        }
        if (expanded) {
            DetailValueHeader(
                label = row.label,
                suggestion = row.suggestion,
                canDecide = canDecide,
                deciding = deciding,
                onDecide = onDecide,
                showLabel = false,
            )
            Text(
                text = detailPreviewText(row.value, DETAIL_CAPTURED_NOTE_MAX_CHARS),
                style = MaterialTheme.typography.bodyMedium,
            )
        }
    }
}
