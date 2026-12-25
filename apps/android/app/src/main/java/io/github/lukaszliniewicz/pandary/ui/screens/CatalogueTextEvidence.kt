package io.github.lukaszliniewicz.pandary.ui.screens

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import io.github.lukaszliniewicz.pandary.domain.CatalogueEntry
import io.github.lukaszliniewicz.pandary.domain.CatalogueObservationNoteEvidence
import io.github.lukaszliniewicz.pandary.domain.CatalogueTranscriptEvidence
import io.github.lukaszliniewicz.pandary.domain.CatalogueTranscriptKind
import io.github.lukaszliniewicz.pandary.text.t
import io.github.lukaszliniewicz.pandary.ui.components.PandaryCard
import io.github.lukaszliniewicz.pandary.ui.components.StatusPill
import io.github.lukaszliniewicz.pandary.ui.components.StatusTone
import io.github.lukaszliniewicz.pandary.ui.theme.PandaryDesign

internal data class CapturedNoteEvidence(
    val text: String,
    val isOnPhone: Boolean,
    val isCanonicalObservation: Boolean,
    val observationId: String? = null,
) {
    val provenanceLabel: String
        get() = when {
            isOnPhone -> t("On this phone")
            else -> t("Cached canonical observation")
        }
}

/**
 * Text is not identity. A local note has no durable observation link, while every
 * projected canonical note keeps its own original observation identity—even where
 * several observations captured identical text.
 */
internal fun capturedNoteEvidence(entry: CatalogueEntry): List<CapturedNoteEvidence> {
    val local = entry.localNote?.takeUnless(String::isBlank)
    val canonical = entry.canonicalObservationEvidence
        .takeIf { notes -> notes.isNotEmpty() }
        ?: entry.canonicalObservationNotes.map { text ->
            CatalogueObservationNoteEvidence(observationId = null, text = text)
        }
    val visibleCanonical = canonical
        .asSequence()
        .filterNot { note -> note.text.isBlank() }
        .toList()
    return buildList {
        local?.let { note ->
            add(
                CapturedNoteEvidence(
                    text = note,
                    isOnPhone = true,
                    isCanonicalObservation = false,
                    observationId = null,
                ),
            )
        }
        visibleCanonical
            .asSequence()
            .forEach { note ->
                add(
                    CapturedNoteEvidence(
                        text = note.text,
                        isOnPhone = false,
                        isCanonicalObservation = true,
                        observationId = note.observationId,
                    ),
                )
            }
    }
}

internal data class EvidenceTextGroup(
    val observationId: String?,
    val rawNotes: List<CapturedNoteEvidence>,
    val transcripts: List<CatalogueTranscriptEvidence>,
)

/**
 * Observation links are optional because old/malformed cached rows must remain
 * viewable.  Group only exact UUID links; unlinked content is clearly marked rather
 * than attached to a guessed observation.
 */
internal fun groupedTextEvidence(entry: CatalogueEntry): List<EvidenceTextGroup> {
    val notes = capturedNoteEvidence(entry)
    val groups = linkedMapOf<String?, MutableEvidenceTextGroup>()
    fun groupFor(observationId: String?): MutableEvidenceTextGroup =
        groups.getOrPut(observationId) {
            MutableEvidenceTextGroup()
        }
    notes.forEach { note -> groupFor(note.observationId).rawNotes += note }
    entry.transcriptHistory.forEach { transcript ->
        groupFor(transcript.observationId).transcripts +=
            transcript
    }
    return groups.map { (observationId, group) ->
        EvidenceTextGroup(
            observationId = observationId,
            rawNotes = group.rawNotes.toList(),
            transcripts = group.transcripts.toList(),
        )
    }
}

private class MutableEvidenceTextGroup {
    val rawNotes = mutableListOf<CapturedNoteEvidence>()
    val transcripts = mutableListOf<CatalogueTranscriptEvidence>()
}

internal fun transcriptEvidenceLabel(transcript: CatalogueTranscriptEvidence): String =
    buildString {
        append(
            when (transcript.transcriptKind) {
                CatalogueTranscriptKind.Generated ->
                    if (transcript.reviewState.isUnacceptedSuggestionState()) {
                        t("Suggestion · generated transcript")
                    } else {
                        t("Generated transcript")
                    }

                CatalogueTranscriptKind.UserCorrection -> t("User correction")

                CatalogueTranscriptKind.Other -> t("Other transcript")
            },
        )
        append(" · ")
        append(transcriptEvidenceStatus(transcript))
    }

internal fun transcriptEvidenceStatus(transcript: CatalogueTranscriptEvidence): String = when (
    transcript.reviewState?.lowercase()
) {
    "proposed", "needs_review", "pending_review", "unaccepted", "draft" -> t("Unconfirmed")
    "rejected" -> t("Rejected")
    "superseded" -> t("Superseded")
    else -> if (transcript.isCurrent) t("Current") else t("Historical")
}

private fun String?.isUnacceptedSuggestionState(): Boolean = when (this?.trim()?.lowercase()) {
    "proposed", "needs_review", "pending_review", "unaccepted", "draft" -> true
    else -> false
}

private fun transcriptSourceKindLabel(sourceKind: String): String = when (
    sourceKind.trim().lowercase()
) {
    "asr" -> t("Speech recognition")
    "model" -> t("Model")
    "user" -> t("User")
    else -> sourceKind
}

internal fun transcriptEvidenceProvenance(transcript: CatalogueTranscriptEvidence): String =
    buildString {
        append(transcriptSourceKindLabel(transcript.sourceKind))
        transcript.confidence?.let { confidence ->
            append(" · ")
            append(
                t(
                    "{percent, number}% confidence",
                    "percent" to (confidence * 100).toInt(),
                ),
            )
        }
        transcript.stageRunId?.let { stageRunId ->
            append(" · ")
            append(t("run {id}", "id" to stageRunId.take(8)))
        }
        transcript.supersedesId?.let { supersedesId ->
            append(" · ")
            append(t("supersedes {id}", "id" to supersedesId.take(8)))
        }
        append(" · ")
        append(detailPreviewText(transcript.createdAt, DETAIL_VALUE_MAX_CHARS))
    }

@Composable
internal fun EvidenceTextCard(entry: CatalogueEntry, groups: List<EvidenceTextGroup>) {
    val visibleGroups = groups.take(DETAIL_MAX_EVIDENCE_GROUPS)
    val visibleNotes = visibleGroups.flatMap { group ->
        group.rawNotes.take(DETAIL_MAX_CAPTURED_NOTES)
    }
    val visibleCanonicalNoteCount = visibleNotes.count(CapturedNoteEvidence::isCanonicalObservation)
    val hiddenCanonicalNoteCount = (
        entry.canonicalObservationNoteCount - visibleCanonicalNoteCount
        ).coerceAtLeast(0)
    val visibleTranscriptCount = visibleGroups.sumOf { group ->
        group.transcripts.take(DETAIL_MAX_TRANSCRIPTS_PER_GROUP).size
    }
    val hiddenTranscriptCount =
        (entry.transcriptHistoryCount - visibleTranscriptCount).coerceAtLeast(
            0,
        )
    val omittedNotes = if (hiddenCanonicalNoteCount > 0) {
        t(
            "{count, plural, one {# more note not shown here.} other {# more notes not shown here.}}",
            "count" to hiddenCanonicalNoteCount,
        )
    } else {
        null
    }
    val omittedTranscripts = if (hiddenTranscriptCount > 0) {
        t(
            "{count, plural, one {# more transcript not shown here.} other {# more transcripts not shown here.}}",
            "count" to hiddenTranscriptCount,
        )
    } else {
        null
    }
    val omitted = listOfNotNull(omittedNotes, omittedTranscripts).joinToString(" ")
    PandaryCard(modifier = Modifier.fillMaxWidth()) {
        Column(
            modifier = Modifier.padding(16.dp),
            verticalArrangement = Arrangement.spacedBy(11.dp),
        ) {
            if (omitted.isNotEmpty()) {
                Text(
                    omitted,
                    style = MaterialTheme.typography.bodySmall,
                    color = PandaryDesign.colors.muted,
                )
            }
            visibleGroups.forEach { group ->
                Column(verticalArrangement = Arrangement.spacedBy(9.dp)) {
                    Text(
                        text = if (groups.size > 1) {
                            t("Capture {number}", "number" to groups.indexOf(group) + 1)
                        } else {
                            t("Captured notes")
                        },
                        style = MaterialTheme.typography.labelMedium,
                        color = PandaryDesign.colors.muted,
                    )
                    group.rawNotes.take(DETAIL_MAX_CAPTURED_NOTES).forEach { note ->
                        Column(verticalArrangement = Arrangement.spacedBy(5.dp)) {
                            StatusPill(
                                "${t("Note")} · ${note.provenanceLabel}",
                                StatusTone.Neutral,
                            )
                            Text(
                                text = detailPreviewText(note.text, DETAIL_CAPTURED_NOTE_MAX_CHARS),
                                style = MaterialTheme.typography.bodyLarge,
                                maxLines = 8,
                                overflow = TextOverflow.Ellipsis,
                            )
                        }
                    }
                    group.transcripts.take(DETAIL_MAX_TRANSCRIPTS_PER_GROUP).forEach { transcript ->
                        Column(verticalArrangement = Arrangement.spacedBy(5.dp)) {
                            StatusPill(transcriptEvidenceLabel(transcript), StatusTone.Neutral)
                            Text(
                                text = detailPreviewText(
                                    transcript.value,
                                    DETAIL_CAPTURED_NOTE_MAX_CHARS,
                                ),
                                style = MaterialTheme.typography.bodyLarge,
                                maxLines = 8,
                                overflow = TextOverflow.Ellipsis,
                            )
                            Text(
                                transcriptEvidenceProvenance(transcript),
                                style = MaterialTheme.typography.bodySmall,
                                color = PandaryDesign.colors.muted,
                            )
                        }
                    }
                }
            }
        }
    }
}
