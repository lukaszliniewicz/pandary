package io.github.lukaszliniewicz.pandary.sync

import java.io.File
import java.math.BigDecimal
import java.time.OffsetDateTime
import java.util.UUID
import kotlinx.serialization.EncodeDefault
import kotlinx.serialization.ExperimentalSerializationApi
import kotlinx.serialization.KSerializer
import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.SerializationException
import kotlinx.serialization.descriptors.PrimitiveKind
import kotlinx.serialization.descriptors.PrimitiveSerialDescriptor
import kotlinx.serialization.descriptors.SerialDescriptor
import kotlinx.serialization.encoding.Decoder
import kotlinx.serialization.encoding.Encoder
import kotlinx.serialization.json.JsonDecoder
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonEncoder
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.intOrNull

const val CATALOGUE_SYNC_CONTRACT_VERSION = "pandary.sync.v1"
const val LOCAL_OPERATION_SCHEMA_VERSION = 1

private val ABSENT_REMOTE_DOCUMENT = JsonPrimitive("__pandary_document_field_absent__")

/** Small online-only schema-admin surface; it remains separately fakeable in tests. */
interface AttributeDefinitionAdminApi {
    /** Active workspace definitions only; callers replace their cache atomically after success. */
    suspend fun attributeDefinitions(): List<RemoteAttributeDefinition> =
        throw UnsupportedOperationException(
            "This catalogue API does not expose attribute definitions",
        )

    /**
     * Administrator-only lifecycle view.  It includes retired revisions so a
     * phone can make a successor or deliberately restore a historical revision.
     */
    suspend fun managedAttributeDefinitions(): List<RemoteAttributeDefinition> =
        throw UnsupportedOperationException(
            "This catalogue API does not expose managed attribute definitions",
        )

    /** Active workspace archetypes, used when attaching a property definition. */
    suspend fun nodeKinds(): List<RemoteManagedNodeKind> =
        throw UnsupportedOperationException("This catalogue API does not expose node kinds")

    /** Administrator lifecycle view, including archived archetypes referenced by history. */
    suspend fun managedNodeKinds(): List<RemoteManagedNodeKind> =
        throw UnsupportedOperationException("This catalogue API does not expose managed node kinds")
    suspend fun createAttributeDefinition(
        request: AttributeDefinitionCreateRequest,
    ): RemoteAttributeDefinition = throw UnsupportedOperationException(
        "This catalogue API does not support property definition creation",
    )
    suspend fun createAttributeDefinitionRevision(
        definitionId: String,
        request: AttributeDefinitionRevisionRequest,
    ): RemoteAttributeDefinition = throw UnsupportedOperationException(
        "This catalogue API does not support property definition revisions",
    )
    suspend fun retireAttributeDefinition(
        definitionId: String,
        request: AttributeDefinitionLifecycleRequest,
    ): RemoteAttributeDefinition = throw UnsupportedOperationException(
        "This catalogue API does not support property retirement",
    )
    suspend fun restoreAttributeDefinition(
        definitionId: String,
        request: AttributeDefinitionLifecycleRequest,
    ): RemoteAttributeDefinition = throw UnsupportedOperationException(
        "This catalogue API does not support property restoration",
    )
}

interface CatalogueSyncApi : AttributeDefinitionAdminApi {
    suspend fun me(): MobileSessionView
    suspend fun changes(afterCursor: String?, limit: Int = 100): RemoteChangePage
    suspend fun collections(includeArchived: Boolean = true): List<RemoteCollection> =
        throw UnsupportedOperationException("This catalogue API does not expose collections")
    suspend fun node(nodeId: String): RemoteNodeDetail
    suspend fun replaceNodeCollections(
        nodeId: String,
        request: NodeCollectionsReplaceRequest,
        idempotencyKey: String,
    ): NodeCollectionsResponse =
        throw UnsupportedOperationException("This catalogue API does not support collections")
    suspend fun appendNodeObservation(
        nodeId: String,
        request: NodeObservationAppendRequest,
    ): RemoteNodeDetail = throw UnsupportedOperationException(
        "Update the server before syncing added evidence.",
    )
    suspend fun createNode(request: NodeCreateRequest, idempotencyKey: String): RemoteNodeDetail
    suspend fun updateNode(nodeId: String, request: NodeUpdateRequest): RemoteNodeDetail
    suspend fun setNodeAttribute(
        nodeId: String,
        attributeKey: String,
        request: NodeAttributeValueRequest,
    ): RemoteNodeDetail =
        throw UnsupportedOperationException("This catalogue API does not support typed properties")
    suspend fun clearNodeAttribute(
        nodeId: String,
        attributeKey: String,
        request: NodeAttributeClearRequest,
    ): RemoteNodeDetail =
        throw UnsupportedOperationException("This catalogue API does not support typed properties")

    /** Sending the same operation again changes nothing. */
    suspend fun runCommands(request: CatalogueCommandRequest): Unit =
        throw UnsupportedOperationException("This catalogue API does not support commands")
    suspend fun moveNode(nodeId: String, request: NodeMoveRequest): RemoteNodeDetail
    suspend fun splitNode(
        nodeId: String,
        request: NodeSplitRequest,
        idempotencyKey: String,
    ): RemoteNodeLineageResult = throw UnsupportedOperationException(
        "This catalogue API does not support quantity splitting",
    )
    suspend fun setRepresentativeMedia(
        nodeId: String,
        request: NodeRepresentativeMediaRequest,
        idempotencyKey: String,
    ): RemoteNodeDetail =
        throw UnsupportedOperationException("This catalogue API does not support cover selection")
    suspend fun decideReviewProposals(
        request: ReviewDecisionBatchRequest,
    ): ReviewDecisionBatchResult =
        throw UnsupportedOperationException("This catalogue API does not support review decisions")
    suspend fun archiveNode(
        nodeId: String,
        expectedVersion: Int,
        operationId: String,
        reason: String?,
    ): RemoteNodeDetail
    suspend fun restoreNode(
        nodeId: String,
        expectedVersion: Int,
        operationId: String,
    ): RemoteNodeDetail
    suspend fun processNode(nodeId: String, request: NodeProcessRequest): RemoteNodeProcess =
        throw UnsupportedOperationException("This catalogue API does not support node processing")
    suspend fun processingRun(runId: String): RemoteProcessingRun =
        throw UnsupportedOperationException(
            "This catalogue API does not support processing-run refresh",
        )

    /** Bodyless. The durable outbox UUID is sent only as Idempotency-Key. */
    suspend fun retryProcessingRun(runId: String, idempotencyKey: String): RemoteProcessingRun =
        throw UnsupportedOperationException(
            "This catalogue API does not support idempotent processing retry",
        )
    suspend fun requestNodeReclassification(
        nodeId: String,
        request: NodeReclassificationRequest,
    ): RemoteNodeReclassification = throw UnsupportedOperationException(
        "This catalogue API does not support correction requests",
    )
    suspend fun nodeReclassification(reclassificationId: String): RemoteNodeReclassification =
        throw UnsupportedOperationException(
            "This catalogue API does not support correction refresh",
        )
    suspend fun nodeReclassifications(
        nodeId: String,
        limit: Int = 10,
    ): RemoteNodeReclassificationList =
        throw UnsupportedOperationException("This catalogue API does not support correction lookup")
    suspend fun createIngestionBatch(
        request: IngestionBatchRequest,
        idempotencyKey: String,
    ): RemoteIngestionBatch
    suspend fun createUploadSession(request: UploadSessionRequest): RemoteUploadSession
    suspend fun uploadMedia(uploadUrl: String, file: File): RemoteUploadSession

    /** Explicit, user-triggered cross-workspace capture recovery. */
    suspend fun createCaptureRecovery(
        request: CaptureRecoveryCreateRequest,
    ): RemoteCaptureRecoveryView =
        throw UnsupportedOperationException("This catalogue API does not support capture recovery")

    /** Completes one previously accepted capture-recovery receipt. */
    suspend fun completeCaptureRecovery(receiptId: String): RemoteCaptureRecoveryView =
        throw UnsupportedOperationException("This catalogue API does not support capture recovery")
    suspend fun createLabel(request: LabelCreateRequest): List<RemoteLabel>
}

@Serializable
data class RemoteChangePage(
    @SerialName("contract_version") val contractVersion: String,
    val changes: List<RemoteChange>,
    @SerialName("next_cursor") val nextCursor: String?,
    @SerialName("has_more") val hasMore: Boolean,
) {
    fun requireSupportedContract(): RemoteChangePage = apply {
        require(contractVersion == CATALOGUE_SYNC_CONTRACT_VERSION) {
            "This Pandary server uses unsupported sync contract $contractVersion"
        }
    }
}

@Serializable
data class RemoteChange(
    val id: String,
    @SerialName("entity_type") val entityType: String,
    @SerialName("entity_id") val entityId: String,
    val operation: String,
    @SerialName("entity_version") val entityVersion: Int?,
    @SerialName("changed_fields") val changedFields: JsonObject,
    @SerialName("operation_id") val operationId: String?,
    @SerialName("created_at") val createdAt: String,
    /**
     * Kept raw so a present-but-malformed deletion receipt cannot silently become
     * indistinguishable from an older server's omitted field.
     */
    val tombstone: JsonElement? = null,
)

/** Strictly decoded deletion-cycle metadata from one sync event. */
internal data class RemoteNodeTombstone(
    val tombstoneId: String,
    val nodeId: String,
    val state: String,
    val deletedAt: Long,
    val deletionVersion: Int,
    val purgeAfter: Long,
    val restoredAt: Long?,
    val restorationVersion: Int?,
)

/**
 * A missing field is an intentionally supported legacy event. A present field is
 * security/lifecycle data and is therefore decoded without lossy defaults.
 */
internal fun RemoteChange.decodeAuthoritativeTombstone(): RemoteNodeTombstone? {
    val lifecycleOperation = operation in setOf("deleted", "restored")
    val raw = tombstone
    if (!lifecycleOperation) {
        require(raw == null) { "Only node deletion-cycle events may contain tombstone metadata" }
        return null
    }
    if (raw == null) return null
    require(entityType == "node") { "Only node events may contain tombstone metadata" }
    val value = raw as? JsonObject
        ?: throw IllegalArgumentException("Tombstone metadata must be an object")
    val expectedKeys = setOf(
        "tombstone_id",
        "node_id",
        "state",
        "deleted_at",
        "deletion_version",
        "purge_after",
        "restored_at",
        "restoration_version",
    )
    require(value.keys == expectedKeys) { "Tombstone metadata has an unsupported shape" }
    val tombstoneId = value.requiredCanonicalUuid("tombstone_id")
    val nodeId = value.requiredCanonicalUuid("node_id")
    val eventNodeId = canonicalSyncUuid(entityId, "entity_id")
    require(nodeId == eventNodeId) { "Tombstone node_id does not match the sync event" }
    val state = value.requiredString("state")
    val deletedAt = value.requiredOffsetTimestamp("deleted_at")
    val deletionVersion = value.requiredPositiveInt("deletion_version")
    val purgeAfter = value.requiredOffsetTimestamp("purge_after")
    val restoredAt = value.optionalOffsetTimestamp("restored_at")
    val restorationVersion = value.optionalPositiveInt("restoration_version")
    val eventVersion = entityVersion?.takeIf { it > 0 }
        ?: throw IllegalArgumentException("Deletion-cycle event has no positive entity_version")
    require(purgeAfter > deletedAt) { "Tombstone purge_after must follow deleted_at" }
    when (operation) {
        "deleted" -> {
            require(state == "active") { "Deleted event must carry an active tombstone" }
            require(deletionVersion == eventVersion) {
                "Deleted event version does not match tombstone deletion_version"
            }
            require(restoredAt == null && restorationVersion == null) {
                "Active tombstone cannot carry restoration data"
            }
        }

        "restored" -> {
            require(state == "restored") { "Restored event must carry a restored tombstone" }
            require(restoredAt != null && restorationVersion != null) {
                "Restored tombstone must carry restoration data"
            }
            require(restorationVersion == eventVersion) {
                "Restored event version does not match tombstone restoration_version"
            }
            require(restorationVersion > deletionVersion) {
                "Restoration version must follow deletion version"
            }
            require(restoredAt >= deletedAt && restoredAt <= purgeAfter) {
                "Restoration timestamp is outside the deletion grace period"
            }
        }
    }
    return RemoteNodeTombstone(
        tombstoneId = tombstoneId,
        nodeId = nodeId,
        state = state,
        deletedAt = deletedAt,
        deletionVersion = deletionVersion,
        purgeAfter = purgeAfter,
        restoredAt = restoredAt,
        restorationVersion = restorationVersion,
    )
}

private fun JsonObject.requiredString(key: String): String = (this[key] as? JsonPrimitive)
    ?.takeIf(JsonPrimitive::isString)
    ?.content
    ?.takeIf(String::isNotBlank)
    ?: throw IllegalArgumentException("Tombstone $key must be a nonblank string")

private fun JsonObject.requiredCanonicalUuid(key: String): String =
    canonicalSyncUuid(requiredString(key), key)

private fun canonicalSyncUuid(value: String, field: String): String = runCatching {
    UUID.fromString(value).toString().takeIf { it == value }
}.getOrNull() ?: throw IllegalArgumentException("Tombstone $field must be a canonical UUID")

private fun JsonObject.requiredOffsetTimestamp(key: String): Long =
    offsetTimestamp(requiredString(key), key)

private fun JsonObject.optionalOffsetTimestamp(key: String): Long? = when (val raw = this[key]) {
    JsonNull -> null

    else -> offsetTimestamp(
        (raw as? JsonPrimitive)?.takeIf(JsonPrimitive::isString)?.content
            ?: throw IllegalArgumentException(
                "Tombstone $key must be an ISO-8601 timestamp or null",
            ),
        key,
    )
}

private fun offsetTimestamp(value: String, field: String): Long = runCatching {
    OffsetDateTime.parse(value).toInstant().toEpochMilli()
}.getOrNull() ?: throw IllegalArgumentException("Tombstone $field must include a timezone offset")

private fun JsonObject.requiredPositiveInt(key: String): Int = (this[key] as? JsonPrimitive)
    ?.takeUnless(JsonPrimitive::isString)
    ?.intOrNull
    ?.takeIf { it > 0 }
    ?: throw IllegalArgumentException("Tombstone $key must be a positive integer")

private fun JsonObject.optionalPositiveInt(key: String): Int? = when (val raw = this[key]) {
    JsonNull -> null

    else -> (raw as? JsonPrimitive)
        ?.takeUnless(JsonPrimitive::isString)
        ?.intOrNull
        ?.takeIf { it > 0 }
        ?: throw IllegalArgumentException("Tombstone $key must be a positive integer or null")
}

@Serializable
data class RemoteNodeKind(
    val key: String,
    @SerialName("display_name") val displayName: String,
    @SerialName("usually_portable") val usuallyPortable: Boolean = false,
    @SerialName("is_structural") val isStructural: Boolean? = null,
    /** Null only for an older server; the local container predicate derives the rest. */
    @SerialName("suggests_children") val suggestsChildren: Boolean? = null,
)

@Serializable
data class RemoteAttributeDefinition(
    val id: String,
    val key: String,
    val revision: Int,
    @SerialName("display_name") val displayName: String,
    @SerialName("value_type") val valueType: String,
    @SerialName("value_schema") val valueSchema: JsonObject,
    val facetable: Boolean,
    val searchable: Boolean,
    @SerialName("display_priority") val displayPriority: Int,
    @SerialName("search_weight") val searchWeight: Double,
    @SerialName("applicable_kind_keys") val applicableKindKeys: List<String>,
    @SerialName("is_system") val isSystem: Boolean,
    @SerialName("retired_at") val retiredAt: String?,
    @SerialName("mutation_pin_supported") val mutationPinSupported: Boolean = false,
)

/** The active `/nodes/kinds` response needed by property-definition forms. */
@Serializable
data class RemoteManagedNodeKind(
    val id: String,
    val key: String,
    @SerialName("display_name") val displayName: String,
    val icon: String? = null,
    @SerialName("suggests_children") val suggestsChildren: Boolean = false,
    @SerialName("label_by_default") val labelByDefault: Boolean = false,
    @SerialName("usually_portable") val usuallyPortable: Boolean = false,
    @SerialName("is_structural") val isStructural: Boolean = false,
    @SerialName("is_system") val isSystem: Boolean = false,
    val version: Int,
    @SerialName("archived_at") val archivedAt: String? = null,
)

/** Exact admin create shape for `POST /metadata/attribute-definitions`. */
@Serializable
data class AttributeDefinitionCreateRequest(
    @SerialName("stable_key") val stableKey: String,
    @SerialName("display_name") val displayName: String,
    @SerialName("value_type") val valueType: String,
    @SerialName("value_schema") val valueSchema: JsonObject,
    val facetable: Boolean = false,
    val searchable: Boolean = true,
    @SerialName("display_priority") val displayPriority: Int = 0,
    @SerialName("search_weight") val searchWeight: Double = 1.0,
    @SerialName("applicable_kind_keys") val applicableKindKeys: List<String>,
)

/**
 * `stable_key` and `value_type` are intentionally absent: server revisions keep
 * them immutable and only accept the selected editable generation fields.
 */
@Serializable
data class AttributeDefinitionRevisionRequest(
    @SerialName("expected_revision") val expectedRevision: Int,
    @SerialName("display_name") val displayName: String? = null,
    @SerialName("value_schema") val valueSchema: JsonObject? = null,
    val facetable: Boolean? = null,
    val searchable: Boolean? = null,
    @SerialName("display_priority") val displayPriority: Int? = null,
    @SerialName("search_weight") val searchWeight: Double? = null,
    @SerialName("applicable_kind_keys") val applicableKindKeys: List<String>? = null,
)

@Serializable
data class AttributeDefinitionLifecycleRequest(
    @SerialName("expected_revision") val expectedRevision: Int,
)

@OptIn(ExperimentalSerializationApi::class)
@Serializable
data class RemoteNodeDetail(
    val id: String,
    @SerialName("parent_id") val parentId: String?,
    val kind: RemoteNodeKind,
    @SerialName("provisional_name") val provisionalName: String?,
    val description: String?,
    @SerialName("record_state") val recordState: String,
    val version: Int,
    /** True when this record holds other records regardless of its kind. */
    @SerialName("holds_items") val holdsItems: Boolean = false,
    /**
     * Null when the serving catalogue predates ADR 0020. Callers must derive the
     * container capability through `isContainerRecord()` rather than read this directly.
     */
    @SerialName("is_container") val isContainer: Boolean? = null,
    /** Fitted in the record it is inside, rather than kept in it. */
    @SerialName("is_part") val isPart: Boolean = false,
    /** Where a part goes when it is taken out. */
    @SerialName("kept_before_id") val keptBeforeId: String? = null,
    @SerialName("left_as") val leftAs: String? = null,
    /** Server-assigned human-facing code; null when the record has no current code. */
    val code: String? = null,
    /** Replaced or cleared codes newest first; they still resolve to this record. */
    @SerialName("former_codes") val formerCodes: List<String> = emptyList(),
    @SerialName("collection_membership_version") val collectionMembershipVersion: Int = 0,
    val collections: List<RemoteNodeCollection> = emptyList(),
    val properties: JsonObject,
    val breadcrumb: List<JsonObject> = emptyList(),
    @SerialName("direct_child_count") val directChildCount: Int = 0,
    val observations: List<JsonObject> = emptyList(),
    @SerialName("photo_order") val photoOrder: JsonElement? = null,
    val attributes: List<JsonObject> = emptyList(),
    val taxons: List<JsonObject> = emptyList(),
    val tags: List<JsonObject> = emptyList(),
    @SerialName("field_values") val fieldValues: List<JsonObject> = emptyList(),
    /**
     * Bounded server history for generated transcripts and user corrections.  Keep it
     * generic so Android never narrows or rewrites the cached authoritative JSON.
     */
    @SerialName("transcript_history") val transcriptHistory: List<JsonObject> = emptyList(),
    @SerialName("transcript_history_count") val transcriptHistoryCount: Int = 0,
    @SerialName("transcript_history_truncated") val transcriptHistoryTruncated: Boolean = false,
    val labels: List<JsonObject> = emptyList(),
    val book: JsonObject? = null,
    @SerialName("lineage_events") val lineageEvents: List<JsonObject> = emptyList(),
    @SerialName("representative_media_id") val representativeMediaId: String? = null,
    @SerialName("representative_media_source") val representativeMediaSource: String? = null,
    /**
     * Kept raw so a newer or malformed crop-delivery payload cannot prevent Android
     * from caching the rest of the authoritative node detail. The catalogue projection
     * only exposes a status after it validates the complete known contract.
     */
    @SerialName("crop_derivative_status") val cropDerivativeStatus: JsonElement? = null,
    /**
     * Server-owned processing readiness.  Its absence is meaningful for an older
     * cached detail: Android must refresh before offering a new Process action.
     */
    @SerialName("processing_summary") val processingSummary: RemoteProcessingSummary? = null,
    @SerialName("created_at") val createdAt: String,
    @SerialName("updated_at") val updatedAt: String,
    @SerialName("archived_at") val archivedAt: String?,
    /** Kept raw so malformed document payloads cannot poison the rest of node detail. */
    @SerialName("document")
    @EncodeDefault(EncodeDefault.Mode.NEVER)
    internal val documentPayload: JsonElement = ABSENT_REMOTE_DOCUMENT,
) {
    /** Null when the server explicitly returned JSON null or used the legacy response shape. */
    val document: JsonElement?
        get() = documentPayload.takeUnless { it === ABSENT_REMOTE_DOCUMENT || it is JsonNull }

    /** Distinguishes an explicit server null from an omitted legacy field. */
    internal val documentFieldWasProvided: Boolean
        get() = documentPayload !== ABSENT_REMOTE_DOCUMENT
}

@Serializable
data class RemoteCollection(
    val id: String,
    @SerialName("display_name") val displayName: String,
    @SerialName("normalized_name") val normalizedName: String = displayName.trim().lowercase(),
    val revision: Int,
    @SerialName("archived_at") val archivedAt: String? = null,
    @SerialName("created_at") val createdAt: String? = null,
    @SerialName("updated_at") val updatedAt: String? = null,
    @SerialName("member_count") val memberCount: Int = 0,
)

@Serializable
data class RemoteNodeCollection(
    val id: String,
    @SerialName("display_name") val displayName: String,
    @SerialName("normalized_name") val normalizedName: String = displayName.trim().lowercase(),
    val revision: Int,
    @SerialName("archived_at") val archivedAt: String? = null,
)

/** One accept or reject of a model proposal, as `POST /review/decisions` takes it. */
@Serializable
data class ReviewDecisionRequest(
    @SerialName("proposal_id") val proposalId: String,
    @SerialName("subject_type") val subjectType: String,
    val decision: String,
)

@Serializable
data class ReviewDecisionBatchRequest(
    @SerialName("operation_id") val operationId: String,
    val actions: List<ReviewDecisionRequest>,
)

@Serializable
data class ReviewDecisionBatchResult(
    @SerialName("operation_id") val operationId: String,
    val decided: Int,
    @SerialName("affected_node_ids") val affectedNodeIds: List<String> = emptyList(),
)

@Serializable
data class NodeCollectionsReplaceRequest(
    @SerialName("operation_id") val operationId: String,
    @SerialName("expected_membership_version") val expectedMembershipVersion: Int,
    @SerialName("collection_ids") val collectionIds: List<String>,
)

@Serializable
data class NodeCollectionsResponse(
    @SerialName("node_id") val nodeId: String,
    @SerialName("collection_membership_version") val collectionMembershipVersion: Int,
    val collections: List<RemoteNodeCollection> = emptyList(),
)

@Serializable
data class RemoteProcessingSummary(
    @SerialName("active_run") val activeRun: RemoteProcessingSummaryRun? = null,
    @SerialName("latest_run") val latestRun: RemoteProcessingSummaryRun? = null,
    /**
     * A newer server can know about active work whose full representation this
     * client cannot safely hydrate.  This is a processing blocker, not a claim
     * that there is no active run.
     */
    @SerialName("has_unrepresented_active_run") val hasUnrepresentedActiveRun: Boolean = false,
)

/** A bounded summary embedded in node detail; full diagnostics still come from GET run. */
@Serializable
data class RemoteProcessingSummaryRun(
    val id: String,
    @SerialName("observation_id") val observationId: String? = null,
    val state: String,
    /** `ingestion`, `node_process`, or `rerun`; future values remain display-only. */
    val source: String? = null,
    /** `automatic` or `manual`; future values remain display-only. */
    val origin: String? = null,
    @SerialName("requested_at") val requestedAt: String? = null,
    @SerialName("started_at") val startedAt: String? = null,
    @SerialName("completed_at") val completedAt: String? = null,
    @SerialName("updated_at") val updatedAt: String? = null,
    @SerialName("retry_allowed") val retryAllowed: Boolean = false,
)

@Serializable
data class NodeCreateRequest(
    val id: String,
    @SerialName("operation_id") val operationId: String,
    @SerialName("parent_id") val parentId: String?,
    @SerialName("kind_key") val kindKey: String,
    @SerialName("provisional_name") val provisionalName: String?,
    val description: String? = null,
    val properties: JsonObject,
)

@OptIn(ExperimentalSerializationApi::class)
@Serializable
data class NodeUpdateRequest(
    @SerialName("operation_id") val operationId: String,
    @SerialName("expected_version") val expectedVersion: Int,
    @SerialName("kind_key") val kindKey: String? = null,
    @SerialName("provisional_name") val provisionalName: String? = null,
    /**
     * `null` omits description entirely; JsonNull explicitly clears it; a primitive
     * replaces it. This retains the server's PATCH field-presence semantics for an
     * offline title-only edit.
     */
    @EncodeDefault(EncodeDefault.Mode.NEVER)
    val description: JsonElement? = null,
    /**
     * `null` omits properties. Canonical name/description edits must never send
     * properties, because server PATCH replacement semantics would be destructive.
     */
    @EncodeDefault(EncodeDefault.Mode.NEVER)
    val properties: JsonElement? = null,
)

@Serializable
data class NodeCollectionsOperationPayload(
    @SerialName("node_id") val nodeId: String,
    @SerialName("expected_membership_version") val expectedMembershipVersion: Int,
    @SerialName("collection_ids") val collectionIds: List<String>,
)

@Serializable
data class NodeAttributeValueRequest(
    @SerialName("expected_version") val expectedVersion: Int,
    @SerialName("expected_definition_id") val expectedDefinitionId: String,
    @SerialName("expected_definition_revision") val expectedDefinitionRevision: Int,
    val value: JsonElement,
    val unit: String? = null,
)

@Serializable
data class NodeAttributeClearRequest(
    @SerialName("expected_version") val expectedVersion: Int,
    @SerialName("expected_definition_id") val expectedDefinitionId: String,
    @SerialName("expected_definition_revision") val expectedDefinitionRevision: Int,
)

/** Commands the server runs together or not at all, once per [operationId]. */
@Serializable
data class CatalogueCommandRequest(
    @SerialName("operation_id") val operationId: String,
    val commands: List<CatalogueCommand>,
)

/** One command. A field its [op] does not know must stay out, so the empty ones are not sent. */
@OptIn(ExperimentalSerializationApi::class)
@Serializable
data class CatalogueCommand(
    val op: String,
    val node: String,
    @EncodeDefault(EncodeDefault.Mode.NEVER)
    @SerialName("expected_version")
    val expectedVersion: Int? = null,
    /** A date of a loan left out is cleared. */
    @EncodeDefault(EncodeDefault.Mode.NEVER)
    @SerialName("lent_to")
    val lentTo: String? = null,
    @EncodeDefault(EncodeDefault.Mode.NEVER)
    @SerialName("lent_on")
    val lentOn: String? = null,
    @EncodeDefault(EncodeDefault.Mode.NEVER)
    @SerialName("due_back")
    val dueBack: String? = null,
    @EncodeDefault(EncodeDefault.Mode.NEVER)
    val by: Int? = null,
    /** How many to take from a lot, and what they go into. */
    @EncodeDefault(EncodeDefault.Mode.NEVER)
    val count: Int? = null,
    @EncodeDefault(EncodeDefault.Mode.NEVER)
    val to: String? = null,
    @EncodeDefault(EncodeDefault.Mode.NEVER)
    @SerialName("as_part")
    val asPart: Boolean? = null,
    @EncodeDefault(EncodeDefault.Mode.NEVER)
    val key: String? = null,
    @EncodeDefault(EncodeDefault.Mode.NEVER)
    val value: Int? = null,
)

@OptIn(ExperimentalSerializationApi::class)
@Serializable
data class NodeMoveRequest(
    @SerialName("operation_id") val operationId: String,
    @SerialName("expected_version") val expectedVersion: Int,
    @SerialName("new_parent_id") val newParentId: String?,
    /** Not sent for an ordinary move, which a server without parts still takes. */
    @EncodeDefault(EncodeDefault.Mode.NEVER)
    @SerialName("as_part")
    val asPart: Boolean = false,
    val reason: String? = null,
    @SerialName("occurred_at") val occurredAt: String? = null,
)

/** One exact, orientation-normalized crop rectangle sent with a split result. */
@Serializable
data class NodeSplitCropRect(
    @Serializable(with = CanonicalSplitCropDecimalSerializer::class)
    val x: BigDecimal,
    @Serializable(with = CanonicalSplitCropDecimalSerializer::class)
    val y: BigDecimal,
    @Serializable(with = CanonicalSplitCropDecimalSerializer::class)
    val width: BigDecimal,
    @Serializable(with = CanonicalSplitCropDecimalSerializer::class)
    val height: BigDecimal,
)

/**
 * A crop picks a derived representative; it is deliberately distinct from choosing
 * an existing representative media asset on the result itself.
 */
@Serializable
data class NodeSplitCrop(
    @SerialName("source_media_id") val sourceMediaId: String,
    val rect: NodeSplitCropRect,
    @SerialName("coordinate_space") val coordinateSpace: String = NORMALIZED_ORIENTATION_V1,
)

@OptIn(ExperimentalSerializationApi::class)
@Serializable
data class NodeSplitPartRequest(
    val id: String,
    @EncodeDefault(EncodeDefault.Mode.NEVER)
    @SerialName("proposal_position") val proposalPosition: Int? = null,
    @EncodeDefault(EncodeDefault.Mode.NEVER)
    @SerialName("kind_key") val kindKey: String? = null,
    @EncodeDefault(EncodeDefault.Mode.NEVER)
    @SerialName("provisional_name") val provisionalName: String? = null,
    @EncodeDefault(EncodeDefault.Mode.NEVER)
    val description: String? = null,
    @EncodeDefault(EncodeDefault.Mode.NEVER)
    val quantity: Int? = null,
    @EncodeDefault(EncodeDefault.Mode.NEVER)
    @SerialName("representative_media_id") val representativeMediaId: String? = null,
    @EncodeDefault(EncodeDefault.Mode.NEVER)
    val crop: NodeSplitCrop? = null,
)

@OptIn(ExperimentalSerializationApi::class)
@Serializable
data class NodeSplitRequest(
    @SerialName("operation_id") val operationId: String,
    @SerialName("expected_version") val expectedVersion: Int,
    @EncodeDefault(EncodeDefault.Mode.NEVER)
    @SerialName("proposal_id") val proposalId: String? = null,
    @SerialName("inherit_source_facts") val inheritSourceFacts: Boolean = true,
    val parts: List<NodeSplitPartRequest>,
    val note: String? = null,
)

internal const val NORMALIZED_ORIENTATION_V1 = "normalized_orientation_v1"

/**
 * JSON has no decimal primitive, so Kotlin serialization otherwise loses either
 * precision (Double) or the required numeric token (String). This serializer keeps
 * the exact decimal token and refuses noncanonical spellings before transport.
 */
object CanonicalSplitCropDecimalSerializer : KSerializer<BigDecimal> {
    override val descriptor: SerialDescriptor = PrimitiveSerialDescriptor(
        "CanonicalSplitCropDecimal",
        PrimitiveKind.STRING,
    )

    override fun serialize(encoder: Encoder, value: BigDecimal) {
        val canonical = value.canonicalSplitCropDecimal()
        val jsonEncoder = encoder as? JsonEncoder
            ?: throw SerializationException("Split crop decimals require JSON transport")
        jsonEncoder.encodeJsonElement(JsonPrimitive(BigDecimal(canonical)))
    }

    override fun deserialize(decoder: Decoder): BigDecimal {
        val jsonDecoder = decoder as? JsonDecoder
            ?: throw SerializationException("Split crop decimals require JSON transport")
        val primitive = jsonDecoder.decodeJsonElement() as? JsonPrimitive
            ?: throw SerializationException("Split crop coordinates must be JSON numbers")
        if (primitive.isString) {
            throw SerializationException("Split crop coordinates must be JSON numbers")
        }
        val value = primitive.content.toBigDecimalOrNull()
            ?: throw SerializationException("Split crop coordinates must be finite decimals")
        val canonical = try {
            value.canonicalSplitCropDecimal()
        } catch (error: IllegalArgumentException) {
            throw SerializationException(error.message ?: "Split crop decimal is invalid", error)
        }
        if (primitive.content != canonical) {
            throw SerializationException(
                "Split crop coordinates must use canonical decimal spelling",
            )
        }
        return value
    }
}

internal fun BigDecimal.canonicalSplitCropDecimal(): String {
    require(scale() <= 8) { "Split crop coordinates support at most eight decimal places" }
    val canonical = stripTrailingZeros().toPlainString()
    require(toPlainString() == canonical) { "Split crop coordinates must be canonical decimals" }
    return canonical
}

@Serializable
data class RemoteNodeLineageResult(
    @SerialName("event_id") val eventId: String,
    @SerialName("operation_id") val operationId: String,
    @SerialName("event_type") val eventType: String,
    @SerialName("source_node_ids") val sourceNodeIds: List<String>,
    @SerialName("result_node_ids") val resultNodeIds: List<String>,
    @SerialName("target_node_id") val targetNodeId: String? = null,
)

@Serializable
data class NodeRepresentativeMediaRequest(
    @SerialName("operation_id") val operationId: String,
    @SerialName("expected_version") val expectedVersion: Int,
    @SerialName("media_asset_id") val mediaAssetId: String?,
)

@OptIn(ExperimentalSerializationApi::class)
@Serializable
data class IngestionEntryRequest(
    val id: String,
    @SerialName("client_entry_id") val clientEntryId: String,
    @SerialName("node_id") val nodeId: String,
    @SerialName("observation_id") val observationId: String,
    val kind: String,
    @SerialName("node_kind_key") val nodeKindKey: String = "item",
    @SerialName("destination_node_id") val destinationNodeId: String?,
    @SerialName("provisional_name") val provisionalName: String?,
    val note: String?,
    @SerialName("captured_at") val capturedAt: String?,
    @SerialName("media_asset_ids") val mediaAssetIds: List<String> = emptyList(),
    @SerialName("expected_upload_count") val expectedUploadCount: Int,
    val quantity: Int?,
    @EncodeDefault(EncodeDefault.Mode.NEVER)
    @SerialName("is_request") val isRequest: Boolean = false,
)

@OptIn(ExperimentalSerializationApi::class)
@Serializable
data class IngestionBatchRequest(
    val id: String,
    @SerialName("client_operation_id") val clientOperationId: String,
    @SerialName("destination_node_id") val destinationNodeId: String?,
    @EncodeDefault(EncodeDefault.Mode.NEVER)
    @SerialName("processing_intent") val processingIntent: String? = null,
    @EncodeDefault(EncodeDefault.Mode.NEVER)
    @SerialName("processing_profile_revision_id") val processingProfileRevisionId: String? = null,
    val mode: String,
    val title: String?,
    val entries: List<IngestionEntryRequest>,
)

@Serializable
data class RemoteIngestionEntry(
    val id: String,
    @SerialName("client_entry_id") val clientEntryId: String,
    @SerialName("node_id") val nodeId: String,
    @SerialName("observation_id") val observationId: String,
    val status: String,
    @SerialName("provisional_name") val provisionalName: String?,
)

@Serializable
data class RemoteIngestionBatch(
    val id: String,
    @SerialName("client_operation_id") val clientOperationId: String,
    val status: String,
    val mode: String,
    @SerialName("destination_node_id") val destinationNodeId: String?,
    @SerialName("processing_profile_revision_id") val processingProfileRevisionId: String?,
    val entries: List<RemoteIngestionEntry>,
)

@OptIn(ExperimentalSerializationApi::class)
@Serializable
data class UploadSessionRequest(
    @SerialName("client_upload_id") val clientUploadId: String,
    @EncodeDefault(EncodeDefault.Mode.NEVER)
    @SerialName("ingestion_entry_id") val ingestionEntryId: String? = null,
    @SerialName("expected_sha256") val expectedSha256: String,
    @SerialName("expected_size") val expectedSize: Long,
    @SerialName("mime_type") val mimeType: String,
)

@Serializable
data class RemoteMediaAsset(
    val id: String,
    val sha256: String,
    @SerialName("mime_type") val mimeType: String,
    @SerialName("byte_size") val byteSize: Long,
    val status: String,
)

@Serializable
data class RemoteUploadSession(
    val id: String,
    @SerialName("client_upload_id") val clientUploadId: String,
    @SerialName("ingestion_entry_id") val ingestionEntryId: String?,
    @SerialName("expected_sha256") val expectedSha256: String,
    @SerialName("expected_size") val expectedSize: Long,
    @SerialName("committed_size") val committedSize: Long,
    @SerialName("mime_type") val mimeType: String,
    val status: String,
    @SerialName("expires_at") val expiresAt: String,
    val media: RemoteMediaAsset?,
    @SerialName("upload_url") val uploadUrl: String?,
    val deduplicated: Boolean = false,
)

/**
 * The recovery request deliberately contains provenance identities and content
 * metadata only.  A local source path is never representable by this contract.
 */
@Serializable
data class CaptureRecoveryCreateRequest(
    @SerialName("source_workspace_id") val sourceWorkspaceId: String,
    @SerialName("source_capture_id") val sourceCaptureId: String,
    @SerialName("manifest_digest") val manifestDigest: String,
    @SerialName("target_batch_id") val targetBatchId: String,
    @SerialName("target_client_operation_id") val targetClientOperationId: String,
    @SerialName("target_entry_id") val targetEntryId: String,
    @SerialName("target_client_entry_id") val targetClientEntryId: String,
    @SerialName("target_node_id") val targetNodeId: String,
    @SerialName("target_observation_id") val targetObservationId: String,
    @SerialName("destination_node_id") val destinationNodeId: String,
    val kind: String,
    @SerialName("node_kind_key") val nodeKindKey: String = "item",
    @SerialName("provisional_name") val provisionalName: String?,
    val note: String?,
    @SerialName("captured_at") val capturedAt: String?,
    val quantity: Int?,
    val media: List<CaptureRecoveryMediaRequest> = emptyList(),
)

@Serializable
data class CaptureRecoveryMediaRequest(
    @SerialName("client_upload_id") val clientUploadId: String,
    @SerialName("expected_sha256") val expectedSha256: String,
    @SerialName("expected_size") val expectedSize: Long,
    @SerialName("mime_type") val mimeType: String,
)

@Serializable
data class RemoteCaptureRecoveryMedia(
    @SerialName("client_upload_id") val clientUploadId: String,
    @SerialName("expected_sha256") val expectedSha256: String,
    @SerialName("expected_size") val expectedSize: Long,
    @SerialName("mime_type") val mimeType: String,
)

@Serializable
data class RemoteCaptureRecoveryView(
    val id: String,
    @SerialName("source_workspace_id") val sourceWorkspaceId: String,
    @SerialName("source_capture_id") val sourceCaptureId: String,
    @SerialName("manifest_digest") val manifestDigest: String,
    @SerialName("target_batch_id") val targetBatchId: String,
    @SerialName("target_client_operation_id") val targetClientOperationId: String,
    @SerialName("target_entry_id") val targetEntryId: String,
    @SerialName("target_client_entry_id") val targetClientEntryId: String,
    @SerialName("target_node_id") val targetNodeId: String,
    @SerialName("target_observation_id") val targetObservationId: String,
    @SerialName("destination_node_id") val destinationNodeId: String,
    @SerialName("expected_media_count") val expectedMediaCount: Int,
    val media: List<RemoteCaptureRecoveryMedia>,
    @SerialName("attached_media_count") val attachedMediaCount: Int,
    val state: String,
    @SerialName("accepted_at") val acceptedAt: String,
    @SerialName("completed_at") val completedAt: String?,
)

@Serializable
data class LabelCreateRequest(
    val id: String,
    val token: String,
    @SerialName("node_id") val nodeId: String,
    val count: Int = 1,
    @SerialName("template_revision") val templateRevision: String,
    @SerialName("replace_active") val replaceActive: Boolean = false,
    @SerialName("print_mode") val printMode: String = "skip",
)

@Serializable
data class RemoteLabel(
    val id: String,
    @SerialName("node_id") val nodeId: String?,
    val token: String,
    @SerialName("human_code") val humanCode: String,
    val payload: String,
    @SerialName("template_revision") val templateRevision: String,
    val status: String,
    @SerialName("created_at") val createdAt: String,
    @SerialName("revoked_at") val revokedAt: String?,
)

@Serializable
data class LocationOperationPayload(
    @SerialName("parent_id") val parentId: String?,
    val name: String,
    val kind: String,
    @SerialName("marker_strategy") val markerStrategy: String,
    @SerialName("short_code") val shortCode: String,
    @SerialName("created_at") val createdAt: Long,
    @SerialName("canonical_kind_key") val canonicalKindKey: String? = null,
)

@OptIn(ExperimentalSerializationApi::class)
@Serializable
data class CaptureOperationPayload(
    @SerialName("batch_id") val batchId: String,
    @SerialName("entry_id") val entryId: String,
    @SerialName("client_entry_id") val clientEntryId: String,
    @SerialName("observation_id") val observationId: String,
    @EncodeDefault(EncodeDefault.Mode.NEVER)
    @SerialName("processing_intent") val processingIntent: String? = null,
    @EncodeDefault(EncodeDefault.Mode.NEVER)
    @SerialName("is_request") val isRequest: Boolean = false,
)

@OptIn(ExperimentalSerializationApi::class)
@Serializable
data class NodeObservationAppendRequest(
    @SerialName("observation_id") val observationId: String,
    @SerialName("client_operation_id") val clientOperationId: String,
    @SerialName("raw_user_text") val rawUserText: String? = null,
    @SerialName("media_asset_ids") val mediaAssetIds: List<String> = emptyList(),
    @SerialName("captured_at") val capturedAt: String? = null,
    @EncodeDefault(EncodeDefault.Mode.NEVER)
    @SerialName("is_request") val isRequest: Boolean = false,
)

/** Frozen raw evidence; the accepted media identities are frozen before the first POST. */
@OptIn(ExperimentalSerializationApi::class)
@Serializable
data class AppendObservationOperationPayload(
    @SerialName("capture_id") val captureId: String,
    @SerialName("node_id") val nodeId: String,
    @SerialName("authority_key") val authorityKey: String,
    @SerialName("observation_id") val observationId: String,
    @SerialName("raw_user_text") val rawUserText: String?,
    @SerialName("media_upload_ids") val mediaUploadIds: List<String>,
    @SerialName("captured_at") val capturedAt: String,
    @SerialName("processing_intent") val processingIntent: String,
    @EncodeDefault(EncodeDefault.Mode.NEVER)
    @SerialName("is_request") val isRequest: Boolean = false,
    val request: NodeObservationAppendRequest? = null,
)

@Serializable
data class NodeEditOperationPayload(
    @SerialName("expected_version") val expectedVersion: Int,
    @SerialName("provisional_name") val provisionalName: String? = null,
    val description: String? = null,
    @SerialName("description_edited") val descriptionEdited: Boolean = false,
    val properties: JsonObject? = null,
)

@Serializable
data class NodeAttributeOperationPayload(
    @SerialName("expected_version") val expectedVersion: Int,
    @SerialName("stable_key") val stableKey: String,
    @SerialName("definition_id") val definitionId: String,
    @SerialName("definition_revision") val definitionRevision: Int,
    /** Absent only for the explicit clear operation. */
    val value: JsonElement? = null,
    /** Absent for a plain number, and in changes queued before units could be chosen. */
    val unit: String? = null,
)

@Serializable
data class NodeLoanOperationPayload(
    @SerialName("expected_version") val expectedVersion: Int,
    /** Absent when the thing came back. */
    @SerialName("lent_to") val lentTo: String? = null,
    @SerialName("lent_on") val lentOn: String? = null,
    @SerialName("due_back") val dueBack: String? = null,
)

/** Numbers as a person entered them; null clears one. */
@Serializable
data class NodeStockOperationPayload(
    @SerialName("expected_version") val expectedVersion: Int,
    val numbers: Map<String, Int?>,
)

/** Units added, or used when negative. */
@Serializable
data class NodeQuantityOperationPayload(val by: Int)

@Serializable
data class NodeMoveOperationPayload(
    @SerialName("expected_version") val expectedVersion: Int,
    @SerialName("new_parent_id") val newParentId: String?,
    @SerialName("as_part") val asPart: Boolean = false,
    val reason: String? = null,
)

/**
 * Durable split data keeps the original quantity-only names as `name`, while the
 * additive fields mirror the general server request. `name` is intentionally not
 * renamed: persisted version-1 rows must remain readable and retry sparsely.
 */
@OptIn(ExperimentalSerializationApi::class)
@Serializable
data class NodeSplitOperationPart(
    val id: String,
    @EncodeDefault(EncodeDefault.Mode.NEVER)
    val name: String? = null,
    @EncodeDefault(EncodeDefault.Mode.NEVER)
    val quantity: Int? = null,
    @EncodeDefault(EncodeDefault.Mode.NEVER)
    @SerialName("proposal_position") val proposalPosition: Int? = null,
    @EncodeDefault(EncodeDefault.Mode.NEVER)
    @SerialName("kind_key") val kindKey: String? = null,
    @EncodeDefault(EncodeDefault.Mode.NEVER)
    @SerialName("provisional_name") val provisionalName: String? = null,
    @EncodeDefault(EncodeDefault.Mode.NEVER)
    val description: String? = null,
    @EncodeDefault(EncodeDefault.Mode.NEVER)
    @SerialName("representative_media_id") val representativeMediaId: String? = null,
    @EncodeDefault(EncodeDefault.Mode.NEVER)
    val crop: NodeSplitCrop? = null,
)

@OptIn(ExperimentalSerializationApi::class)
@Serializable
data class NodeSplitOperationPayload(
    @SerialName("expected_version") val expectedVersion: Int,
    /** Present only for the existing canonical-quantity split producer. */
    @EncodeDefault(EncodeDefault.Mode.NEVER)
    @SerialName("source_quantity") val sourceQuantity: Int? = null,
    @EncodeDefault(EncodeDefault.Mode.NEVER)
    @SerialName("proposal_id") val proposalId: String? = null,
    @EncodeDefault(EncodeDefault.Mode.NEVER)
    @SerialName("inherit_source_facts") val inheritSourceFacts: Boolean? = null,
    val parts: List<NodeSplitOperationPart>,
    val note: String? = null,
)

@Serializable
data class NodeRepresentativeMediaOperationPayload(
    @SerialName("expected_version") val expectedVersion: Int,
    @SerialName("media_asset_id") val mediaAssetId: String?,
)

/**
 * Archive and restore endpoints carry only concurrency state.  The durable outbox
 * row ID is deliberately reused as the endpoint operation id and Idempotency-Key.
 */
@Serializable
data class NodeLifecycleOperationPayload(
    @SerialName("expected_version") val expectedVersion: Int,
    /** What became of an archived thing. */
    val reason: String? = null,
)

/** A run-scoped instruction; it is not a mutation of the canonical observation note. */
@OptIn(ExperimentalSerializationApi::class)
@Serializable
data class NodeProcessRequest(
    @SerialName("idempotency_key") val idempotencyKey: String,
    @SerialName("observation_id") val observationId: String,
    @EncodeDefault(EncodeDefault.Mode.NEVER)
    @SerialName("context_note") val contextNote: String? = null,
)

@Serializable
data class RemoteNodeProcess(
    @SerialName("run_id") val runId: String,
    val state: String,
    @SerialName("profile_revision_id") val profileRevisionId: String,
    @SerialName("observation_id") val observationId: String,
    val reused: Boolean,
)

@Serializable
data class RemoteProcessingRun(
    val id: String,
    @SerialName("profile_revision_id") val profileRevisionId: String,
    @SerialName("observation_id") val observationId: String?,
    val state: String,
    @SerialName("failure_code") val failureCode: String? = null,
    @SerialName("failure_detail") val failureDetail: String? = null,
    @SerialName("created_at") val createdAt: String,
    @SerialName("started_at") val startedAt: String? = null,
    @SerialName("completed_at") val completedAt: String? = null,
    @SerialName("updated_at") val updatedAt: String,
    /** Older servers omit this field. Default false is intentionally fail-closed. */
    @SerialName("retry_idempotency_supported") val retryIdempotencySupported: Boolean = false,
)

@OptIn(ExperimentalSerializationApi::class)
@Serializable
data class ProcessNodeOperationPayload(
    @SerialName("node_id") val nodeId: String,
    @SerialName("observation_id") val observationId: String,
    @EncodeDefault(EncodeDefault.Mode.NEVER)
    @SerialName("context_note") val contextNote: String? = null,
    @SerialName("authority_key") val authorityKey: String? = null,
)

@Serializable
data class RetryProcessingRunOperationPayload(@SerialName("run_id") val runId: String)

@OptIn(ExperimentalSerializationApi::class)
@Serializable
data class NodeReclassificationRequest(
    @SerialName("idempotency_key") val idempotencyKey: String,
    @SerialName("observation_id") val observationId: String,
    @EncodeDefault(EncodeDefault.Mode.NEVER)
    @SerialName("correction_note") val correctionNote: String? = null,
    @EncodeDefault(EncodeDefault.Mode.NEVER)
    @SerialName("profile_revision_id") val profileRevisionId: String? = null,
)

@Serializable
data class RemoteNodeReclassification(
    val id: String,
    @SerialName("node_id") val nodeId: String,
    @SerialName("source_observation_id") val sourceObservationId: String,
    @SerialName("processing_run_id") val processingRunId: String,
    val state: String,
    @SerialName("correction_note") val correctionNote: String? = null,
    @SerialName("failure_code") val failureCode: String? = null,
    @SerialName("failure_detail") val failureDetail: String? = null,
    val version: Int,
    @SerialName("created_at") val createdAt: String,
    @SerialName("updated_at") val updatedAt: String,
    val reused: Boolean = false,
)

@Serializable
data class RemoteNodeReclassificationList(val reclassifications: List<RemoteNodeReclassification>)

@OptIn(ExperimentalSerializationApi::class)
@Serializable
data class RequestNodeReclassificationOperationPayload(
    @SerialName("node_id") val nodeId: String,
    @SerialName("observation_id") val observationId: String,
    @EncodeDefault(EncodeDefault.Mode.NEVER)
    @SerialName("correction_note") val correctionNote: String? = null,
)

@Serializable
data class ConflictResolutionOperationPayload(
    @SerialName("conflicted_operation_id") val conflictedOperationId: String,
    val resolution: String,
)
