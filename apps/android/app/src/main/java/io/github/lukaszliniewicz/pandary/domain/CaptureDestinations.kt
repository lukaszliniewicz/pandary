package io.github.lukaszliniewicz.pandary.domain

import io.github.lukaszliniewicz.pandary.text.t
import java.util.Locale

/**
 * One place a capture can be filed into: an existing local place row or an active cached
 * canonical container (say a Box or a promoted bag). The id is the node identity used as
 * the ingestion `destination_node_id`; a canonical container is never mirrored into the
 * local locations table.
 */
internal data class CaptureDestination(
    val id: String,
    val workspaceId: String?,
    /** The place name for a local row; the full cached path for a container. */
    val breadcrumb: String,
    val isSyncedContainer: Boolean,
)

/** The exact durable facts finalizing a capture needs from its chosen destination. */
internal data class CaptureFinalizationPlan(
    val destinationNodeId: String,
    val destinationBreadcrumb: String,
    /**
     * Only a local place that still owes its own CreateLocation needs a dependency. A
     * canonical container was already created by the server, so it never gains one.
     */
    val locationDependencyId: String?,
)

internal fun captureFinalizationPlan(
    destination: CaptureDestination,
    openLocationDependencyId: String?,
): CaptureFinalizationPlan = CaptureFinalizationPlan(
    destinationNodeId = destination.id,
    destinationBreadcrumb = destination.breadcrumb,
    locationDependencyId = if (destination.isSyncedContainer) {
        null
    } else {
        openLocationDependencyId
    },
)

/**
 * Adds active cached canonical containers to the local place list, deduplicated by node
 * id so a place that is both is never offered twice. Local rows keep their exact order
 * and content; containers follow, sorted by name.
 */
internal fun mergeCaptureDestinations(
    locations: List<LocationNode>,
    nodes: List<SyncedCatalogueNode>,
): List<LocationNode> {
    val represented = locations.mapTo(mutableSetOf(), LocationNode::id)
    val containers = nodes
        .asSequence()
        .filter { node -> node.id !in represented }
        .mapNotNull(SyncedCatalogueNode::toCaptureDestinationLocation)
        .distinctBy(LocationNode::id)
        .sortedWith(
            compareBy<LocationNode> { it.name.lowercase(Locale.ROOT) }.thenBy(LocationNode::id),
        )
        .toList()
    return locations + containers
}

/**
 * Null unless this record is an active, fully cached container with a name to show,
 * accepted or still suggested (a freshly promoted bag often has only a suggestion).
 */
internal fun SyncedCatalogueNode.toCaptureDestinationLocation(): LocationNode? {
    if (!isContainer || !isVisible || !hasValidCachedDetail) return null
    val name = displayTitle ?: return null
    val code = code?.trim()?.takeIf(String::isNotEmpty)
    val parentPath = locationBreadcrumb.trim()
    val self = if (code != null) "$name #$code" else name
    val fullPath = if (parentPath.isEmpty()) self else "$parentPath › $self"
    val canonicalKind = canonicalLocationKindKey(kindKey)
    val kind = LocationKind.entries.firstOrNull { candidate ->
        canonicalLocationKindKey(candidate.name) == canonicalKind
    } ?: LocationKind.OtherStorage
    return LocationNode(
        id = id,
        parentId = parentId,
        name = name,
        kind = kind,
        markerStrategy = MarkerStrategy.MarkLater,
        shortCode = code.orEmpty(),
        createdAt = updatedAt,
        breadcrumb = fullPath,
        depth = 0,
        directCaptureCount = 0,
        canonicalKindKey = canonicalKind,
        kindLabel = kindLabel,
        isStorage = kind.isStorage,
        isSyncedContainer = true,
        parentBreadcrumb = parentPath.takeIf(String::isNotEmpty),
    )
}

/** Why a chosen canonical destination can no longer receive the capture. */
internal enum class CaptureDestinationFailure(val code: String) {
    Deleted("capture_destination_deleted"),
    Archived("capture_destination_archived"),
    ;

    val message: String
        get() = when (this) {
            Deleted -> t(
                "The place for this capture was deleted on Pandary, so it cannot be filed there. Its files stay on this phone.",
            )

            Archived -> t(
                "The place for this capture is archived on Pandary. Restore it and try again; its files stay on this phone.",
            )
        }
}

internal fun captureDestinationFailure(
    destinationExists: Boolean,
    destinationDeleted: Boolean,
    destinationArchived: Boolean,
): CaptureDestinationFailure? = when {
    !destinationExists || destinationDeleted -> CaptureDestinationFailure.Deleted
    destinationArchived -> CaptureDestinationFailure.Archived
    else -> null
}
