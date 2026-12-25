package io.github.lukaszliniewicz.pandary.sync

import io.github.lukaszliniewicz.pandary.data.collectionAuthorityKey

/**
 * Small, side-effect-free ownership rules shared by the durable collection
 * drainer and its deterministic JVM tests. The database remains the source of
 * truth; this seam only decides whether a row may be touched by this session.
 */
internal enum class CollectionDeliveryGate {
    Deliver,
    HoldForOtherAuthority,
    DiscardInvalidRow,
}

internal fun collectionDeliveryGate(
    operationId: String,
    operationWorkspaceId: String,
    operationNodeId: String,
    intentOutboxId: String?,
    intentAuthorityKey: String?,
    intentWorkspaceId: String?,
    intentNodeId: String?,
    capturedAuthorityKey: String,
    currentAuthorityKey: String?,
    capturedSessionGeneration: Long,
    currentSessionGeneration: Long,
): CollectionDeliveryGate {
    if (intentOutboxId == null) return CollectionDeliveryGate.DiscardInvalidRow
    if (intentWorkspaceId != operationWorkspaceId || intentNodeId != operationNodeId) {
        return CollectionDeliveryGate.DiscardInvalidRow
    }
    if (intentOutboxId != operationId || intentAuthorityKey != capturedAuthorityKey) {
        return CollectionDeliveryGate.HoldForOtherAuthority
    }
    if (
        currentAuthorityKey != capturedAuthorityKey ||
        currentSessionGeneration != capturedSessionGeneration
    ) {
        return CollectionDeliveryGate.HoldForOtherAuthority
    }
    return CollectionDeliveryGate.Deliver
}

internal enum class CollectionResponseDisposition {
    PublishCompletedOperation,
    PreserveNewerIntent,
    PreserveDurableState,
}

internal fun collectionResponseDisposition(
    completedOperationId: String,
    currentIntentOutboxId: String?,
    capturedAuthorityKey: String,
    currentAuthorityKey: String?,
    capturedSessionGeneration: Long,
    currentSessionGeneration: Long,
): CollectionResponseDisposition {
    if (
        currentAuthorityKey != capturedAuthorityKey ||
        currentSessionGeneration != capturedSessionGeneration
    ) {
        return CollectionResponseDisposition.PreserveDurableState
    }
    return when (currentIntentOutboxId) {
        completedOperationId -> CollectionResponseDisposition.PublishCompletedOperation
        null -> CollectionResponseDisposition.PreserveDurableState
        else -> CollectionResponseDisposition.PreserveNewerIntent
    }
}

/** Exact-match guard used by the tombstone cleanup contract. */
internal fun shouldClearSupersededCollectionIntent(
    intentOutboxId: String?,
    supersededOutboxId: String,
    supersededOutboxState: String,
): Boolean = intentOutboxId == supersededOutboxId && supersededOutboxState == "Superseded"

/** The non-secret authority tuple that makes a cached collection namespace valid. */
internal fun collectionAuthorityBoundaryChanged(
    captured: StoredServerSession,
    refreshed: StoredServerSession,
): Boolean = captured.workspaceId != refreshed.workspaceId ||
    captured.collectionAuthorityKey() != refreshed.collectionAuthorityKey()

internal enum class CollectionRefreshAction {
    RetryCapturedAuthority,
    AbortAndRestartWithRefreshedAuthority,
}

internal fun collectionRefreshAction(
    captured: StoredServerSession,
    refreshed: StoredServerSession,
): CollectionRefreshAction = if (collectionAuthorityBoundaryChanged(captured, refreshed)) {
    CollectionRefreshAction.AbortAndRestartWithRefreshedAuthority
} else {
    CollectionRefreshAction.RetryCapturedAuthority
}
