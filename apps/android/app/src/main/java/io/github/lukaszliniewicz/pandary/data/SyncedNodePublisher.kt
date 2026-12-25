package io.github.lukaszliniewicz.pandary.data

import androidx.room.withTransaction
import io.github.lukaszliniewicz.pandary.data.local.LocationEntity
import io.github.lukaszliniewicz.pandary.data.local.NodeCollectionMembershipEntity
import io.github.lukaszliniewicz.pandary.data.local.PandaryDatabase
import io.github.lukaszliniewicz.pandary.data.local.SyncedNodeEntity
import io.github.lukaszliniewicz.pandary.domain.LocationKind
import io.github.lukaszliniewicz.pandary.domain.LocationNames
import io.github.lukaszliniewicz.pandary.domain.SyncState
import io.github.lukaszliniewicz.pandary.domain.isValidNodeKindKey
import io.github.lukaszliniewicz.pandary.printing.PrinterJson
import io.github.lukaszliniewicz.pandary.sync.RemoteNodeDetail
import java.time.Instant
import kotlinx.serialization.decodeFromString
import kotlinx.serialization.encodeToString
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.jsonPrimitive

/** Publishes a fetched node detail and its local mirrors as one Room transaction. */
internal class SyncedNodePublisher(
    private val database: PandaryDatabase,
    private val now: () -> Long = System::currentTimeMillis,
) {
    private val dao = database.pandaryDao()

    suspend fun publish(
        workspaceId: String,
        node: RemoteNodeDetail,
        collectionAuthorityKey: String? = null,
        allowAuthoritativeTombstoneClear: Boolean = false,
    ): RemoteNodeDetail {
        require(workspaceId.isNotBlank()) { "A workspace identity is required to publish a node" }
        require(node.id.isNotBlank()) { "A node identity is required to publish a node" }

        return database.withTransaction {
            val authorityKey = if (collectionAuthorityKey != null) {
                check(dao.getSetting(ACTIVE_AUTHORITY_KEY)?.value == collectionAuthorityKey) {
                    "The active Pandary session changed while a record was loading"
                }
                collectionAuthorityKey
            } else {
                dao.getSetting(ACTIVE_AUTHORITY_KEY)?.value
                    ?.trim()
                    ?.takeIf(String::isNotEmpty)
                    ?: workspaceId
            }

            val existing = dao.getSyncedNode(workspaceId, node.id)
            require(allowAuthoritativeTombstoneClear || existing?.hasTombstoneMarkers() != true) {
                "A live detail cannot clear an active tombstone without a matching restore receipt"
            }

            val retainExistingNode = existing != null && existing.version > node.version
            val retainExistingMemberships = existing != null &&
                existing.collectionMembershipVersion > node.collectionMembershipVersion
            val existingDetail = if (retainExistingNode || retainExistingMemberships) {
                decodeRetainedDetail(requireNotNull(existing))
            } else {
                null
            }
            if (retainExistingNode) {
                requireRetainedVersion(existingDetail, existing, retainNode = true)
            }
            if (retainExistingMemberships) {
                requireRetainedVersion(existingDetail, existing, retainNode = false)
            }

            val detailBase = if (retainExistingNode) requireNotNull(existingDetail) else node
            val acceptedCollections = if (retainExistingMemberships) {
                requireNotNull(existingDetail).collections
            } else {
                node.collections
            }
            val acceptedMembershipVersion = if (retainExistingMemberships) {
                requireNotNull(existing).collectionMembershipVersion
            } else {
                node.collectionMembershipVersion
            }
            val accepted = detailBase.copy(
                collections = acceptedCollections,
                collectionMembershipVersion = acceptedMembershipVersion,
            )
            val boundedDocument = accepted.document?.let { rawDocument ->
                boundedDocumentForCache(
                    rawDocument,
                    accepted.id,
                    canonicalDocumentSourcePairs(accepted.observations),
                )
            }
            val mayKeepPriorDocument = !accepted.documentFieldWasProvided ||
                (accepted.document != null && boundedDocument == null)
            val priorDocumentDetail = when {
                mayKeepPriorDocument && existingDetail?.version == accepted.version &&
                    existingDetail?.documentFieldWasProvided == true -> existingDetail

                mayKeepPriorDocument && existing != null && existing.version == accepted.version ->
                    runCatching { decodeRetainedDetail(existing) }
                        .getOrNull()
                        ?.takeIf { detail ->
                            detail.version == existing.version && detail.documentFieldWasProvided
                        }

                else -> null
            }
            val cachedDocumentPayload = when {
                !accepted.documentFieldWasProvided &&
                    priorDocumentDetail?.documentFieldWasProvided == true ->
                    priorDocumentDetail.documentPayload

                !accepted.documentFieldWasProvided -> accepted.documentPayload

                accepted.document == null -> JsonNull

                boundedDocument != null -> boundedDocument

                priorDocumentDetail?.documentFieldWasProvided == true ->
                    priorDocumentDetail.documentPayload

                else -> JsonNull
            }
            val cachedDetail = accepted.copy(documentPayload = cachedDocumentPayload)
            val archivedAt = accepted.archivedAt?.let(::instantMillis)
            val updatedAt = instantMillis(accepted.updatedAt)

            dao.upsertSyncedNode(
                SyncedNodeEntity(
                    id = accepted.id,
                    workspaceId = workspaceId,
                    parentId = accepted.parentId,
                    kindKey = accepted.kind.key,
                    title = accepted.provisionalName,
                    recordState = accepted.recordState,
                    version = accepted.version,
                    representativeMediaId = accepted.representativeMediaId,
                    detailJson = PrinterJson.format.encodeToString(cachedDetail),
                    archivedAt = archivedAt,
                    updatedAt = updatedAt,
                    collectionMembershipVersion = accepted.collectionMembershipVersion,
                ),
            )
            dao.replaceAcceptedNodeCollections(
                authorityKey = authorityKey,
                workspaceId = workspaceId,
                nodeId = accepted.id,
                membershipVersion = accepted.collectionMembershipVersion,
                memberships = accepted.collections.map { collection ->
                    NodeCollectionMembershipEntity(
                        authorityKey = authorityKey,
                        workspaceId = workspaceId,
                        nodeId = accepted.id,
                        collectionId = collection.id,
                        collectionName = collection.displayName,
                        collectionArchivedAt = collection.archivedAt?.let(::instantMillis),
                        acceptedAt = now(),
                    )
                },
            )

            dao.getLocationInWorkspace(workspaceId, accepted.id)?.let { local ->
                val propertyAndroidKind = accepted.properties["android_location_kind"]
                    ?.jsonPrimitive
                    ?.contentOrNull
                    ?.takeIf { candidate -> LocationKind.entries.any { it.name == candidate } }
                val localKindIsLegacy = LocationKind.entries.any { it.name == local.kind }
                val androidKind = if (localKindIsLegacy) {
                    propertyAndroidKind ?: local.kind
                } else {
                    accepted.kind.key.takeIf(::isValidNodeKindKey) ?: local.kind
                }
                val canonicalName =
                    accepted.provisionalName?.takeIf(String::isNotBlank) ?: local.name
                val parentScope = LocationNames.parentScope(accepted.parentId)
                dao.upsertLocation(
                    local.copy(
                        parentId = accepted.parentId,
                        parentScope = parentScope,
                        name = canonicalName,
                        normalizedName = mirroredNameKey(local, parentScope, canonicalName),
                        kind = androidKind,
                        updatedAt = updatedAt,
                        serverVersion = accepted.version,
                        archivedAt = archivedAt,
                        syncState = SyncState.Synced.name,
                    ),
                )
            }
            dao.getCaptureInWorkspace(workspaceId, accepted.id)?.let { local ->
                dao.upsertCapture(
                    local.copy(
                        title = accepted.provisionalName ?: local.title,
                        updatedAt = updatedAt,
                        serverVersion = accepted.version,
                        archivedAt = archivedAt,
                        syncState = SyncState.Synced.name,
                    ),
                )
            }

            accepted
        }
    }

    /**
     * Pandary allows two places with one name under the same parent; this phone's place
     * index does not. The row that already holds the name keeps it and this mirror gets
     * a key unique to its id, so the sync page still commits. The name shown is the
     * server's either way, and the plain key returns once the clash is gone.
     */
    private suspend fun mirroredNameKey(
        local: LocationEntity,
        parentScope: String,
        name: String,
    ): String {
        val normalized = LocationNames.normalizedName(name)
        val holder = dao.findSibling(local.workspaceId, parentScope, normalized)
        return if (holder == null ||
            holder.id == local.id
        ) {
            normalized
        } else {
            "$normalized#${local.id}"
        }
    }

    private fun decodeRetainedDetail(existing: SyncedNodeEntity): RemoteNodeDetail = try {
        PrinterJson.format.decodeFromString<RemoteNodeDetail>(existing.detailJson).also { detail ->
            require(detail.id == existing.id) { "Stored node detail belongs to a different record" }
        }
    } catch (error: Exception) {
        throw IllegalStateException("Stored node detail cannot be retained safely", error)
    }

    private fun requireRetainedVersion(
        detail: RemoteNodeDetail?,
        existing: SyncedNodeEntity?,
        retainNode: Boolean,
    ) {
        val storedDetail = requireNotNull(detail)
        val storedNode = requireNotNull(existing)
        val detailVersion = if (retainNode) {
            storedDetail.version
        } else {
            storedDetail.collectionMembershipVersion
        }
        val rowVersion = if (retainNode) {
            storedNode.version
        } else {
            storedNode.collectionMembershipVersion
        }
        check(detailVersion == rowVersion) {
            "Stored node row and detail versions disagree; refusing to guess the retained component"
        }
    }

    private fun SyncedNodeEntity.hasTombstoneMarkers(): Boolean =
        tombstoneId != null || tombstoneDeletionVersion != null || tombstonePurgeAfter != null ||
            deletedAt != null

    private fun instantMillis(value: String): Long = Instant.parse(value).toEpochMilli()
}
