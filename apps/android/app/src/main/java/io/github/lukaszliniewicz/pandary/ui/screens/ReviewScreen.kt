package io.github.lukaszliniewicz.pandary.ui.screens

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Refresh
import androidx.compose.material.icons.rounded.Splitscreen
import androidx.compose.material3.Button
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.dp
import io.github.lukaszliniewicz.pandary.domain.CatalogueEntry
import io.github.lukaszliniewicz.pandary.domain.ReviewDecompositionProposal
import io.github.lukaszliniewicz.pandary.sync.ReviewUiState
import io.github.lukaszliniewicz.pandary.text.kindName
import io.github.lukaszliniewicz.pandary.text.t
import io.github.lukaszliniewicz.pandary.ui.components.IconTile
import io.github.lukaszliniewicz.pandary.ui.components.PandaryCard
import io.github.lukaszliniewicz.pandary.ui.components.StatusPill
import io.github.lukaszliniewicz.pandary.ui.components.StatusTone
import io.github.lukaszliniewicz.pandary.ui.theme.PandaryDesign

/**
 * Narrow Android Review surface: requests can be answered, and server decomposition
 * proposals can start the shared split editor. Other proposal families and reject decisions stay on the
 * fuller web workbench instead of looking accidentally supported here.
 */
@Composable
fun ReviewScreen(
    state: ReviewUiState,
    cachedEntries: List<CatalogueEntry>,
    pendingNodeMutationIds: Set<String>,
    onRefresh: () -> Unit,
    onReviewSplit: (ReviewDecompositionProposal) -> Unit,
    modifier: Modifier = Modifier,
    requests: RequestsState? = null,
) {
    val cachedById = cachedEntries.associateBy(CatalogueEntry::id)
    val groups = state.proposals.groupBy(ReviewDecompositionProposal::nodeId)
        .toSortedMap()
        .values
        .map { proposals -> proposals.sortedBy(ReviewDecompositionProposal::createdAt) }
    LazyColumn(
        modifier = modifier.fillMaxSize().testTag("review-screen"),
        contentPadding = PaddingValues(start = 20.dp, top = 18.dp, end = 20.dp, bottom = 30.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        item {
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.SpaceBetween,
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Text(
                    when {
                        state.loading && !state.loaded -> t("Loading Review…")

                        state.loaded -> {
                            val records = if (state.complete) {
                                t(
                                    "{count, plural, one {# record} other {# records}}",
                                    "count" to state.affectedRecordCount,
                                )
                            } else {
                                t(
                                    "{count, plural, one {#+ record} other {#+ records}}",
                                    "count" to state.affectedRecordCount,
                                )
                            }
                            val suggestions = t(
                                "{count, plural, one {# split suggestion} other {# split suggestions}}",
                                "count" to state.proposals.size,
                            )
                            "$records · $suggestions"
                        }

                        else -> t("Review is not loaded")
                    },
                    style = MaterialTheme.typography.titleMedium,
                    modifier = Modifier.semantics { liveRegion = LiveRegionMode.Polite },
                )
                TextButton(
                    onClick = onRefresh,
                    enabled = !state.loading,
                    modifier = Modifier.testTag("review-refresh"),
                ) {
                    Icon(Icons.Rounded.Refresh, contentDescription = null)
                    Text(t("Refresh"), modifier = Modifier.padding(start = 6.dp))
                }
            }
        }
        state.error?.let { error ->
            item {
                Text(
                    error,
                    color = MaterialTheme.colorScheme.error,
                    style = MaterialTheme.typography.bodyMedium,
                    modifier = Modifier
                        .testTag("review-error")
                        .semantics { liveRegion = LiveRegionMode.Assertive },
                )
            }
        }
        requests?.let { requestItems(it) }
        if (state.loaded && groups.isEmpty() && requests?.ready.isNullOrEmpty()) {
            item {
                PandaryCard(modifier = Modifier.fillMaxWidth()) {
                    Column(
                        modifier = Modifier.padding(20.dp),
                        verticalArrangement = Arrangement.spacedBy(6.dp),
                    ) {
                        Text(
                            t("No multi-item suggestions waiting"),
                            style = MaterialTheme.typography.titleMedium,
                        )
                        Text(
                            t("New model suggestions will appear after a refresh."),
                            style = MaterialTheme.typography.bodyMedium,
                            color = PandaryDesign.colors.muted,
                        )
                    }
                }
            }
        }
        items(groups, key = { proposals -> proposals.first().id }) { proposals ->
            ReviewSourceGroup(
                proposals = proposals,
                source = cachedById[proposals.first().nodeId],
                activeKindKeys = state.nodeKinds.mapTo(mutableSetOf()) { it.key },
                pendingNode = proposals.first().nodeId in pendingNodeMutationIds,
                queuedProposalIds = state.queuedProposalIds,
                onReviewSplit = onReviewSplit,
            )
        }
    }
}

@Composable
private fun ReviewSourceGroup(
    proposals: List<ReviewDecompositionProposal>,
    source: CatalogueEntry?,
    activeKindKeys: Set<String>,
    pendingNode: Boolean,
    queuedProposalIds: Set<String>,
    onReviewSplit: (ReviewDecompositionProposal) -> Unit,
) {
    val sourceReady = source?.let { entry ->
        entry.isCachedCanonical && entry.hasValidCachedDetail && !entry.isArchived &&
            !entry.isDeleted &&
            !entry.isStructural && entry.version != null && entry.kindKey in activeKindKeys
    } == true
    val cachedImageIds = source?.evidenceImages?.mapTo(mutableSetOf()) { it.mediaId }.orEmpty()
    PandaryCard(
        modifier = Modifier.fillMaxWidth().testTag("review-source-${proposals.first().nodeId}"),
    ) {
        Column(
            modifier = Modifier.padding(16.dp),
            verticalArrangement = Arrangement.spacedBy(12.dp),
        ) {
            Row(
                horizontalArrangement = Arrangement.spacedBy(11.dp),
                verticalAlignment = Alignment.Top,
            ) {
                IconTile(Icons.Rounded.Splitscreen, contentDescription = null)
                Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(3.dp)) {
                    Text(proposals.first().nodeTitle, style = MaterialTheme.typography.titleMedium)
                    Text(
                        source?.let { kindName(it.kindLabel) }
                            ?: reviewKindKeyLabel(proposals.first().nodeKindKey),
                        style = MaterialTheme.typography.bodySmall,
                        color = PandaryDesign.colors.muted,
                    )
                }
                StatusPill(
                    text = when {
                        pendingNode || proposals.any {
                            it.id in queuedProposalIds
                        } -> t("Saved to Queue")

                        sourceReady -> t("Ready")

                        else -> t("Sync needed")
                    },
                    tone = when {
                        pendingNode || proposals.any {
                            it.id in queuedProposalIds
                        } -> StatusTone.Accent

                        sourceReady -> StatusTone.Positive

                        else -> StatusTone.Warning
                    },
                )
            }
            proposals.forEach { proposal ->
                ReviewProposalCard(
                    proposal = proposal,
                    sourceReady = sourceReady && source.kindKey == proposal.nodeKindKey,
                    assignedEvidenceReady = proposal.items.all { item ->
                        item.mediaAssetIds.all { mediaId -> mediaId in cachedImageIds }
                    },
                    pending = pendingNode || proposal.id in queuedProposalIds,
                    onReviewSplit = onReviewSplit,
                )
            }
        }
    }
}

@Composable
private fun ReviewProposalCard(
    proposal: ReviewDecompositionProposal,
    sourceReady: Boolean,
    assignedEvidenceReady: Boolean,
    pending: Boolean,
    onReviewSplit: (ReviewDecompositionProposal) -> Unit,
) {
    Column(verticalArrangement = Arrangement.spacedBy(7.dp)) {
        Text(
            t(
                "{count, plural, one {# proposed item} other {# proposed items}}",
                "count" to proposal.items.size,
            ),
            style = MaterialTheme.typography.titleSmall,
        )
        Text(
            listOfNotNull(
                reviewSourceLabel(proposal.sourceKind),
                proposal.confidence?.let { confidence ->
                    t(
                        "{percent, number}% confidence",
                        "percent" to (confidence * 100).toInt(),
                    )
                },
                proposal.evidenceMediaIds.takeIf { it.isNotEmpty() }?.let { ids ->
                    t(
                        "{count, plural, one {# evidence asset} other {# evidence assets}}",
                        "count" to ids.size,
                    )
                },
            ).joinToString(" · "),
            style = MaterialTheme.typography.bodySmall,
            color = PandaryDesign.colors.muted,
        )
        proposal.evidenceNote?.let { note ->
            Text(
                note,
                style = MaterialTheme.typography.bodySmall,
                color = PandaryDesign.colors.muted,
                maxLines = 2,
            )
        }
        when {
            pending -> Text(
                t(
                    "Saved to Queue. This suggestion remains until Pandary acknowledges the split and Review refreshes.",
                ),
                style = MaterialTheme.typography.bodySmall,
                color = PandaryDesign.colors.muted,
            )

            !sourceReady -> Text(
                t(
                    "Sync or open this record in Catalogue first. Android needs a complete current cached source before it can review a split.",
                ),
                style = MaterialTheme.typography.bodySmall,
                color = MaterialTheme.colorScheme.error,
            )

            !assignedEvidenceReady -> Text(
                t(
                    "Android cannot safely show every image assigned to this suggestion. Review this split on the web.",
                ),
                style = MaterialTheme.typography.bodySmall,
                color = MaterialTheme.colorScheme.error,
            )

            else -> Button(
                onClick = { onReviewSplit(proposal) },
                modifier = Modifier.fillMaxWidth().testTag("review-split-${proposal.id}"),
            ) { Text(t("Review split")) }
        }
    }
}

private fun reviewSourceLabel(sourceKind: String): String = when (sourceKind.trim().lowercase()) {
    "model" -> t("model")
    "user" -> t("user")
    else -> sourceKind.replace('_', ' ')
}

private fun reviewKindKeyLabel(key: String): String = when (key.lowercase()) {
    "item" -> kindName("Item")
    "book" -> kindName("Book")
    "document" -> kindName("Document")
    "place" -> kindName("Place")
    "room" -> kindName("Room")
    "shelf" -> kindName("Shelf")
    "cabinet" -> kindName("Cabinet")
    "drawer" -> kindName("Drawer")
    "box" -> kindName("Box")
    else -> key
}
