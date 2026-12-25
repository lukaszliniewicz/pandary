package io.github.lukaszliniewicz.pandary.data

import io.github.lukaszliniewicz.pandary.data.local.LocationEntity
import io.github.lukaszliniewicz.pandary.domain.CaptureDestination
import io.github.lukaszliniewicz.pandary.domain.SyncedCatalogueNode
import io.github.lukaszliniewicz.pandary.domain.toCaptureDestinationLocation

/**
 * Chooses the destination for a capture draft from what this phone already holds.
 *
 * A local place row always wins when one exists, so its stored name, workspace and
 * CreateLocation dependency stay exactly as before. Otherwise an active, fully cached
 * canonical container is accepted on its own node identity; it is never mirrored into
 * the locations table.
 */
internal fun resolveCaptureDestination(
    location: LocationEntity?,
    node: SyncedCatalogueNode?,
    workspaceId: String?,
): CaptureDestination? {
    if (location != null) {
        return CaptureDestination(
            id = location.id,
            workspaceId = location.workspaceId,
            breadcrumb = location.name,
            isSyncedContainer = false,
        )
    }
    if (workspaceId == null) return null
    val place = node?.toCaptureDestinationLocation() ?: return null
    return CaptureDestination(
        id = place.id,
        workspaceId = workspaceId,
        breadcrumb = place.breadcrumb,
        isSyncedContainer = true,
    )
}

/** What starting a drain or re-activating a workspace should do with the current place. */
internal sealed interface CurrentLocationDecision {
    /** The stored id still resolves to a usable capture destination; leave it alone. */
    data object Keep : CurrentLocationDecision

    /** Fall back to a legacy or first local place. */
    data class Replace(val id: String) : CurrentLocationDecision

    /** Nothing usable remains. */
    data object Clear : CurrentLocationDecision
}

internal fun currentLocationDecision(
    currentResolves: Boolean,
    legacyId: String?,
    fallbackId: String?,
): CurrentLocationDecision = when {
    currentResolves -> CurrentLocationDecision.Keep
    legacyId != null -> CurrentLocationDecision.Replace(legacyId)
    fallbackId != null -> CurrentLocationDecision.Replace(fallbackId)
    else -> CurrentLocationDecision.Clear
}
