package io.github.lukaszliniewicz.pandary.domain

import io.github.lukaszliniewicz.pandary.sync.NodeSplitCrop
import kotlinx.serialization.Serializable

/**
 * One strictly projected, current decomposition suggestion from the online Review
 * inbox. It is intentionally ephemeral: the canonical proposal remains server
 * owned, while Room continues to be the authority for cached catalogue detail and
 * durable split delivery.
 */
data class ReviewDecompositionProposal(
    val id: String,
    val nodeId: String,
    val nodeTitle: String,
    val nodeKindKey: String,
    val representativeMediaId: String?,
    val sourceKind: String,
    val confidence: Double?,
    val evidenceNote: String?,
    val evidenceMediaIds: List<String>,
    val createdAt: String,
    val items: List<ReviewDecompositionItem>,
)

/**
 * A server proposal has an implicit, immutable zero-based position. Android keeps
 * that position rather than inventing a separate result ordering, because split
 * acceptance must cover every proposed group exactly once.
 */
data class ReviewDecompositionItem(
    val proposalPosition: Int,
    val name: String,
    val description: String,
    val quantity: Int?,
    /** Null means the server will use the source kind. A supplied key is never coerced. */
    val kindKey: String?,
    /** Exact proposal-assigned image IDs, before intersection with the local cache. */
    val mediaAssetIds: List<String>,
    /** A crop was present but is malformed, unassigned, or otherwise web-only. */
    val containsCrop: Boolean,
    /** Valid model geometry remains advisory until the user explicitly applies it. */
    val suggestedCrop: NodeSplitCrop? = null,
)

/** A small active-kind snapshot captured with a split editor draft. */
@Serializable
data class SplitDraftKind(val key: String, val label: String)
