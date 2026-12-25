package io.github.lukaszliniewicz.pandary.domain

import io.github.lukaszliniewicz.pandary.text.kindName
import io.github.lukaszliniewicz.pandary.text.t
import io.github.lukaszliniewicz.pandary.text.tc

enum class LocationKind(val isStorage: Boolean) {
    House(false),
    Room(false),
    Garage(false),
    Cottage(false),
    Shed(false),
    OtherSpace(false),
    Box(true),
    Shelf(true),
    Cabinet(true),
    Drawer(true),
    OtherStorage(true),
    ;

    val label: String
        get() = when (this) {
            House -> t("House")
            Room -> kindName("Room")
            Garage -> t("Garage")
            Cottage -> t("Cottage")
            Shed -> t("Shed")
            OtherSpace -> t("Other space")
            Box -> kindName("Box")
            Shelf -> kindName("Shelf")
            Cabinet -> kindName("Cabinet")
            Drawer -> kindName("Drawer")
            OtherStorage -> t("Other storage")
        }
}

enum class MarkerStrategy {
    PrintLabel,
    WriteCode,
    PhotoAndDescription,
    MarkLater,
    ;

    val label: String
        get() = when (this) {
            PrintLabel -> t("Print a label")
            WriteCode -> t("Write the short code")
            PhotoAndDescription -> t("Use a reference photo")
            MarkLater -> t("Mark it later")
        }
}

enum class CaptureMode(val needsPhoto: Boolean, val needsAudio: Boolean, val needsText: Boolean) {
    Snap(true, false, false),
    SnapAndSpeak(true, true, false),
    SnapAndWrite(true, false, true),
    Speak(false, true, false),
    Write(false, false, true),
    ;

    val label: String
        get() = when (this) {
            Snap -> t("Snap")
            SnapAndSpeak -> t("Snap + speak")
            SnapAndWrite -> t("Snap + write")
            Speak -> t("Speak only")
            Write -> t("Write only")
        }
}

enum class CaptureProcessingTiming(val processingIntent: String) {
    Now("default"),
    Later("none"),

    /** The words ask for something. For one item only, and never the default for the next. */
    Request("none"),
    ;

    val label: String
        get() = when (this) {
            Now -> t("Identify now")
            Later -> t("Identify later")
            Request -> t("This is a request")
        }

    val detail: String
        get() = when (this) {
            Now -> t("Pandary's AI names each item once its photos reach the server.")

            Later -> t("Items wait until you start identification from their page.")

            Request -> t(
                "Say or write what you want done. An assistant prepares it, and nothing changes until you have read its plan in Review.",
            )
        }
}

/** Whether a local capture has merely been saved or has become durable sync work. */
enum class CapturePersistenceState {
    Draft,
    Finalized,
}

enum class SyncState {
    Pending,
    Syncing,
    Retrying,
    Synced,
    Failed,
    Conflict,
    Superseded,
}

enum class OutboxOperation {
    CreateLocation,
    CreateObservation,
    AppendObservation,
    UploadMedia,
    EditNode,
    SetNodeAttribute,
    ClearNodeAttribute,
    SetNodeLoan,
    SetNodeStock,
    ChangeNodeQuantity,
    MoveNode,
    ReplaceNodeCollections,
    SplitNode,
    SetRepresentativeMedia,
    ArchiveNode,
    RestoreNode,
    ProcessNode,
    RetryProcessingRun,
    RequestReclassification,
    BindLabel,
    ResolveConflict,

    // Legacy version-4 rows are decoded and replayed rather than discarded.
    UpsertLocation,
    UpsertCapture,
    PrintLabel,
    ;

    val label: String
        get() = when (this) {
            CreateLocation -> t("Create location")
            CreateObservation -> t("Create observation")
            AppendObservation -> t("Add evidence")
            UploadMedia -> t("Upload evidence")
            EditNode -> t("Save edit")
            SetNodeAttribute -> t("Save property")
            ClearNodeAttribute -> t("Clear property")
            SetNodeLoan -> t("Save loan")
            SetNodeStock -> tc("item", "Save stock")
            ChangeNodeQuantity -> t("Save count")
            MoveNode -> t("Move item")
            ReplaceNodeCollections -> t("Update collections")
            SplitNode -> t("Split quantity")
            SetRepresentativeMedia -> t("Choose cover photo")
            ArchiveNode -> t("Archive record")
            RestoreNode -> t("Restore record")
            ProcessNode -> t("Process evidence")
            RetryProcessingRun -> t("Retry processing")
            RequestReclassification -> t("Prepare correction")
            BindLabel -> t("Bind label")
            ResolveConflict -> t("Resolve conflict")
            UpsertLocation -> t("Save location")
            UpsertCapture -> t("Process capture")
            PrintLabel -> t("Print label")
        }
}

data class LocationNode(
    val id: String,
    val parentId: String?,
    val name: String,
    val kind: LocationKind,
    val markerStrategy: MarkerStrategy,
    val shortCode: String,
    val createdAt: Long,
    val breadcrumb: String,
    val depth: Int,
    val directCaptureCount: Int,
    val canonicalKindKey: String = canonicalLocationKindKey(kind.name),
    val kindLabel: String = kind.label,
    val isStorage: Boolean = kind.isStorage,
    val kindIcon: String? = null,
    /** True for an active cached canonical container offered as a capture destination. */
    val isSyncedContainer: Boolean = false,
    /** Cached parent path of a canonical container; null for a local place row. */
    val parentBreadcrumb: String? = null,
)

/**
 * Converts the persisted legacy enum names to the exact keys historically sent by
 * Android, while retaining any valid server-defined canonical key.
 */
fun canonicalLocationKindKey(raw: String): String = when (raw) {
    LocationKind.Room.name -> "room"
    LocationKind.Shelf.name -> "shelf"
    LocationKind.Cabinet.name -> "cabinet"
    LocationKind.Drawer.name -> "drawer"
    LocationKind.Box.name, LocationKind.OtherStorage.name -> "box"
    else -> raw.takeIf(::isValidNodeKindKey) ?: "place"
}

data class CaptureRecord(
    val id: String,
    val locationId: String,
    val locationBreadcrumb: String,
    val mode: CaptureMode,
    val title: String,
    val textNote: String?,
    val photoPaths: List<String>,
    val audioPath: String?,
    val quantity: Int?,
    val createdAt: Long,
    val syncState: SyncState,
    /** A draft is intentionally absent from normal catalogue and last-capture views. */
    val persistenceState: CapturePersistenceState = CapturePersistenceState.Finalized,
    /** Kept with the draft so finalization can create the exact original sync intent. */
    val processingTiming: CaptureProcessingTiming = CaptureProcessingTiming.Now,
    /** Local photo paths and any exact upload metadata available for safe previews. */
    val photoPreviewSources: List<CapturePhotoPreviewSource> = emptyList(),
    val targetNodeId: String? = null,
    val targetNodeTitle: String? = null,
    val targetAuthorityKey: String? = null,
) {
    val photoPath: String?
        get() = photoPaths.firstOrNull()
}

data class OutboxRecord(
    val id: String,
    val aggregateId: String,
    val operation: OutboxOperation,
    val title: String,
    val detail: String,
    val createdAt: Long,
    val state: SyncState,
    val attemptCount: Int,
    val errorCode: String?,
    val lastError: String?,
    val availableAt: Long,
    /** True when this step waits for an earlier queued step that needs attention first. */
    val waitingForFailedStep: Boolean = false,
    /** Local photo backing this step, when the snapshot can resolve one. */
    val photoPath: String? = null,
    /** The property changes this step still has to deliver; none once it failed or conflicted. */
    val attributeChanges: List<AttributeChange> = emptyList(),
    /** Units added, or used when negative, that this step still has to deliver. */
    val quantityChange: Int? = null,
)

/**
 * A queued step whose dependency failed or awaits a conflict decision cannot become
 * eligible. It stays queued so retrying the failed step continues the whole chain.
 */
internal fun outboxWaitsForFailedStep(
    state: String,
    dependencyId: String?,
    dependencyState: String?,
): Boolean = dependencyId != null &&
    state in setOf(SyncState.Pending.name, SyncState.Retrying.name) &&
    dependencyState in setOf(SyncState.Failed.name, SyncState.Conflict.name)

data class SyncActivityRecord(
    val id: String,
    val entityId: String,
    val operation: String,
    val createdAt: Long,
)

data class PandarySnapshot(
    val workspaceId: String? = null,
    val locations: List<LocationNode>,
    val captures: List<CaptureRecord>,
    val syncedNodes: List<SyncedCatalogueNode> = emptyList(),
    /** Server-governed collections cached for the active authority/workspace. */
    val collections: List<CatalogueCollection> = emptyList(),
    /** Active definitions from this workspace only; cache replacement is atomic per workspace. */
    val attributeDefinitions: List<AttributeDefinition> = emptyList(),
    /** Server-run state cached only for the active workspace.  This is deliberately
     * separate from the local outbox: accepted delivery is not processing success. */
    val processingRuns: List<ProcessingRunRecord> = emptyList(),
    /** Correction generation is separate from both outbox delivery and ordinary processing. */
    val reclassifications: List<NodeReclassificationRecord> = emptyList(),
    val outbox: List<OutboxRecord>,
    /** Unscoped local work is retained separately so signed-out Queue can show it without
     * republishing rows from the last authenticated workspace. */
    val unscopedOutbox: List<OutboxRecord> = emptyList(),
    /** Opaque count of non-terminal work retained for workspaces other than the active one. */
    val inactiveWorkspaceRetainedCount: Int = 0,
    val recentSyncActivity: List<SyncActivityRecord> = emptyList(),
    val currentLocationId: String?,
    /**
     * Places offered when filing a capture: the local place rows plus active cached
     * canonical containers.
     */
    val captureDestinations: List<LocationNode> = locations,
    /** The same places as a tree, which is how the Places screen shows them. */
    val places: List<LocationNode> = locations,
    /** The sole draft in the currently visible workspace/local scope, if one exists. */
    val activeCaptureDraft: CaptureRecord? = null,
    /** Active server node-kind metadata, scoped to [authorityKey] and [workspaceId]. */
    val nodeKinds: List<NodeKindDefinition> = emptyList(),
    /** Normalized active server authority, or null for the unsigned/local scope. */
    val authorityKey: String? = null,
) {
    val currentLocation: LocationNode?
        get() = if (currentLocationId == null) {
            null
        } else {
            locations.firstOrNull { it.id == currentLocationId } ?: locations.firstOrNull()
        }

    /** The current place on the capture surface. It may be a cached canonical container. */
    val currentCaptureDestination: LocationNode?
        get() = captureDestinations.firstOrNull { it.id == currentLocationId }
            ?: currentLocation

    val pendingCount: Int
        get() = outbox.count { it.state !in setOf(SyncState.Synced, SyncState.Superseded) }

    val unscopedPendingCount: Int
        get() = unscopedOutbox.count { it.state !in setOf(SyncState.Synced, SyncState.Superseded) }
}

data class ProcessingRunRecord(
    val id: String,
    val nodeId: String,
    val observationId: String,
    val profileRevisionId: String,
    val state: String,
    val failureCode: String?,
    val failureDetail: String?,
    val retryIdempotencySupported: Boolean,
    val sourceOperationId: String?,
    val requestedAt: Long,
    val startedAt: Long?,
    val completedAt: Long?,
    val updatedAt: Long,
) {
    val isActive: Boolean
        get() = state in ACTIVE_PROCESSING_RUN_STATES

    val isRetryEligible: Boolean
        get() = state in RETRY_ELIGIBLE_PROCESSING_RUN_STATES
}

data class NodeReclassificationRecord(
    val id: String,
    val nodeId: String,
    val sourceObservationId: String,
    val processingRunId: String,
    val state: String,
    val correctionNote: String?,
    val failureCode: String?,
    val failureDetail: String?,
    val version: Int,
    val sourceOperationId: String?,
    val createdAt: Long,
    val updatedAt: Long,
) {
    val isActive: Boolean
        get() = state == "generating"

    val needsWebReview: Boolean
        get() = state == "proposed"
}

val ACTIVE_PROCESSING_RUN_STATES = setOf("pending", "runnable", "running", "retry_wait")
val RETRY_ELIGIBLE_PROCESSING_RUN_STATES = setOf(
    "failed_permanent",
    "partially_succeeded",
    "retry_wait",
)

data class NewLocationRequest(
    val parentId: String?,
    val name: String,
    val kind: LocationKind,
    val markerStrategy: MarkerStrategy,
    val canonicalKindKey: String? = null,
)

data class CaptureDraft(
    val id: String,
    val locationId: String,
    val mode: CaptureMode,
    val textNote: String? = null,
    val photoPaths: List<String> = emptyList(),
    val audioPath: String? = null,
    val quantity: Int? = null,
    val processingTiming: CaptureProcessingTiming = CaptureProcessingTiming.Now,
    val targetNodeId: String? = null,
    val targetNodeTitle: String? = null,
    val targetAuthorityKey: String? = null,
)

class DuplicateLocationNameException(val attemptedName: String) :
    IllegalArgumentException(
        t("A location named ‘{name}’ already exists here.", "name" to attemptedName),
    )

class MissingParentLocationException :
    IllegalArgumentException(t("The parent location no longer exists."))
