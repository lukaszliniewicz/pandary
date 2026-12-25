package io.github.lukaszliniewicz.pandary.data

import io.github.lukaszliniewicz.pandary.data.local.CollectionEntity
import io.github.lukaszliniewicz.pandary.data.local.MediaUploadEntity
import io.github.lukaszliniewicz.pandary.data.local.NodeCollectionIntentEntity
import io.github.lukaszliniewicz.pandary.data.local.NodeCollectionMembershipEntity
import io.github.lukaszliniewicz.pandary.data.local.SyncedNodeEntity
import io.github.lukaszliniewicz.pandary.domain.CatalogueCategoryAssignment
import io.github.lukaszliniewicz.pandary.domain.CatalogueCollection
import io.github.lukaszliniewicz.pandary.domain.CatalogueCropDerivativeState
import io.github.lukaszliniewicz.pandary.domain.CatalogueCropDerivativeStatus
import io.github.lukaszliniewicz.pandary.domain.CatalogueEvidenceAudio
import io.github.lukaszliniewicz.pandary.domain.CatalogueEvidenceImage
import io.github.lukaszliniewicz.pandary.domain.CatalogueFact
import io.github.lukaszliniewicz.pandary.domain.CatalogueLineageEvent
import io.github.lukaszliniewicz.pandary.domain.CatalogueLineageMember
import io.github.lukaszliniewicz.pandary.domain.CatalogueObservationNoteEvidence
import io.github.lukaszliniewicz.pandary.domain.CatalogueProcessingSummary
import io.github.lukaszliniewicz.pandary.domain.CatalogueProcessingSummaryRun
import io.github.lukaszliniewicz.pandary.domain.CatalogueSuggestion
import io.github.lukaszliniewicz.pandary.domain.CatalogueTranscriptEvidence
import io.github.lukaszliniewicz.pandary.domain.CatalogueTranscriptKind
import io.github.lukaszliniewicz.pandary.domain.LeftAs
import io.github.lukaszliniewicz.pandary.domain.SyncState
import io.github.lukaszliniewicz.pandary.domain.SyncedCatalogueNode
import io.github.lukaszliniewicz.pandary.domain.displayKey
import io.github.lukaszliniewicz.pandary.domain.moneyDisplayValue
import io.github.lukaszliniewicz.pandary.printing.PrinterJson
import io.github.lukaszliniewicz.pandary.sync.RemoteNodeDetail
import io.github.lukaszliniewicz.pandary.sync.RemoteNodeKind
import io.github.lukaszliniewicz.pandary.text.Translations
import io.github.lukaszliniewicz.pandary.text.kindName
import io.github.lukaszliniewicz.pandary.text.t
import java.time.OffsetDateTime
import java.util.Locale
import java.util.UUID
import kotlinx.serialization.decodeFromString
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.booleanOrNull
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.doubleOrNull
import kotlinx.serialization.json.intOrNull

/**
 * The cached detail JSON remains authoritative and untouched.  Catalogue projections
 * retain only this bounded note subset for detail previews and offline search, so a
 * pathological remote detail cannot expand every in-memory Find entry.
 */
internal const val MAX_CACHED_CANONICAL_OBSERVATION_NOTES = 32
internal const val MAX_CACHED_CANONICAL_OBSERVATION_NOTE_CHARS = 4_096
internal const val MAX_CACHED_LINEAGE_EVENTS = 12
internal const val MAX_CACHED_LINEAGE_MEMBERS = 12
internal const val MAX_CACHED_LINEAGE_NOTE_CHARS = 1_000
internal const val MAX_CACHED_LINEAGE_TITLE_CHARS = 320

/** The server's own name limit; a longer suggestion is clipped for display only. */
internal const val MAX_SUGGESTED_TITLE_CHARS = 320

/**
 * A split can only be reviewed when every photo it uses is held here. One capture has
 * up to 32 photos and the server takes up to 50 per split part.
 */
internal const val MAX_CACHED_EVIDENCE_IMAGES = 50
internal const val MAX_EVIDENCE_IMAGE_ORDER_ENTRIES = 4_096
internal const val MAX_CACHED_EVIDENCE_AUDIO = 24
internal const val MAX_CACHED_TRANSCRIPT_HISTORY = 20
internal const val MAX_CACHED_TRANSCRIPT_VALUE_CHARS = 4_096
internal const val MAX_CACHED_TRANSCRIPT_METADATA_CHARS = 96
internal const val MAX_CACHED_CATEGORY_ASSIGNMENTS = 48
internal const val MAX_CACHED_FORMER_CODES = 12

internal fun projectSyncedCatalogueNodes(
    entities: List<SyncedNodeEntity>,
    mediaUploads: List<MediaUploadEntity>,
    collectionMemberships: List<NodeCollectionMembershipEntity> = emptyList(),
    collectionIntents: List<NodeCollectionIntentEntity> = emptyList(),
    collectionCache: List<CollectionEntity> = emptyList(),
    documentCache: DocumentProjectionCache? = null,
    cacheScope: String? = null,
): List<SyncedCatalogueNode> {
    val entitiesByIdentity = entities.associateBy { entity ->
        SyncedNodeIdentity(entity.workspaceId, entity.id)
    }
    val detailsByIdentity = entities.associate { entity ->
        SyncedNodeIdentity(entity.workspaceId, entity.id) to runCatching {
            PrinterJson.format.decodeFromString<RemoteNodeDetail>(entity.detailJson)
        }.getOrNull()
    }
    val localMedia = localEvidenceUploads(mediaUploads)
    val resolvedCacheScope = cacheScope ?: entities.firstOrNull()?.workspaceId ?: ""
    documentCache?.enterScope(resolvedCacheScope)
    val localMediaByWorkspace = localMedia.entries
        .groupBy(
            keySelector = { entry -> entry.key.workspaceId },
            valueTransform = { entry -> entry.key.mediaId to entry.value },
        )
        .mapValues { (_, entries) -> entries.toMap() }
    val membershipsByNode = collectionMemberships.groupBy(NodeCollectionMembershipEntity::nodeId)
    val intentsByNode = collectionIntents.associateBy(NodeCollectionIntentEntity::nodeId)
    val collectionsById = collectionCache.associateBy(CollectionEntity::id)

    return entities.map { entity ->
        val detail = detailsByIdentity[SyncedNodeIdentity(entity.workspaceId, entity.id)]
        val hasValidCachedDetail = detail?.let { cached ->
            cached.id == entity.id && cached.version == entity.version &&
                cached.kind.key == entity.kindKey
        } == true
        val documentProjection = if (hasValidCachedDetail) {
            detail?.let { cached ->
                cached.document?.let { rawDocument ->
                    val project = {
                        projectDocumentWithSearch(
                            rawDocument,
                            entity.id,
                            canonicalDocumentSourcePairs(cached.observations),
                        )
                    }
                    if (documentCache != null) {
                        documentCache.project(
                            scope = resolvedCacheScope,
                            workspaceId = entity.workspaceId,
                            nodeId = entity.id,
                            version = entity.version,
                            kindKey = entity.kindKey,
                            detailJson = entity.detailJson,
                            compute = project,
                        )
                    } else {
                        project()
                    }
                }
            }
        } else {
            null
        }
        val document = documentProjection?.document
        val documentSearch = documentProjection?.search
            ?: DocumentSearchProjection(emptyList(), false)
        val canonicalNoteProjection = detail?.canonicalObservationNoteProjection()
            ?: CanonicalObservationNoteProjection.Empty
        val localMediaForWorkspace = localMediaByWorkspace[entity.workspaceId].orEmpty()
        val evidenceImageProjection =
            detail?.canonicalEvidenceImageProjection(localMediaForWorkspace)
                ?: CanonicalEvidenceImageProjection.Empty
        val evidenceAudioProjection =
            detail?.canonicalEvidenceAudioProjection(localMediaForWorkspace)
                ?: CanonicalEvidenceAudioProjection.Empty
        val transcriptHistoryProjection = detail?.boundedTranscriptHistoryProjection()
            ?: TranscriptHistoryProjection.Empty
        val categories = detail?.categoryAssignmentsProjection().orEmpty()
        // Membership rows are the sole accepted-membership authority. Cached node
        // detail can be older than a successful membership PUT. The current
        // collection cache supplies live archive/name state without destroying
        // retained historical membership rows.
        val collections = membershipsByNode[entity.id].orEmpty().map { membership ->
            val current = collectionsById[membership.collectionId]
            CatalogueCollection(
                id = membership.collectionId,
                displayName = current?.displayName ?: membership.collectionName,
                revision = current?.version ?: 1,
                // A present current row is authoritative, including an explicit
                // unarchive. Fall back to the membership receipt only when the
                // collection itself is no longer in the cache.
                archivedAt = when {
                    current != null -> current.archivedAt?.toString()
                    else -> membership.collectionArchivedAt?.toString()
                },
            )
        }
        val facts = detail?.let(::catalogueFacts).orEmpty()
        val quantity = facts.firstOrNull { it.key == "quantity" }
            ?.value
            ?.toDoubleOrNull()
            ?.takeIf { it % 1.0 == 0.0 }
            ?.toInt()
            ?: detail?.properties?.get("declared_quantity").primitiveInt()
        val breadcrumb = detail
            ?.breadcrumb
            ?.dropLastWhile { part -> part.stringValue("id") == entity.id }
            ?.mapNotNull { part ->
                // The server sends accepted names only. A container whose name is still
                // a suggestion keeps its place in the path rather than vanishing from it.
                val name = part.stringValue("name")?.takeIf(String::isNotBlank)
                    ?: part.stringValue("id")?.let { partId ->
                        cachedBreadcrumbName(
                            SyncedNodeIdentity(entity.workspaceId, partId),
                            entitiesByIdentity,
                            detailsByIdentity,
                        )
                    }
                    ?: part.stringValue("kind_key")
                        ?.let { kindKey -> untitledPathPart(displayKey(kindKey, "Record")) }
                    ?: return@mapNotNull null
                part.stringValue("code")?.let { code -> "$name #$code" } ?: name
            }
            ?.takeIf(List<String>::isNotEmpty)
            ?: resolveParentBreadcrumb(
                entity.workspaceId,
                entity.parentId,
                entitiesByIdentity,
                detailsByIdentity,
            )
        val representativeMediaUrl = detail?.representativeMediaId?.let { mediaId ->
            detail.observations
                .asSequence()
                .flatMap { observation -> observation.arrayValue("media").asSequence() }
                .mapNotNull { it as? JsonObject }
                .firstOrNull { media -> media.stringValue("id") == mediaId }
                ?.stringValue("url")
        }
        SyncedCatalogueNode(
            id = entity.id,
            parentId = entity.parentId,
            kindKey = entity.kindKey,
            kindLabel = detail?.kind?.displayName?.takeIf(String::isNotBlank)
                ?: displayKey(entity.kindKey, t("Record")),
            title = detail?.cachedCatalogueTitle(entity.title) ?: entity.title,
            suggestedTitle = detail?.suggestedCatalogueTitle(),
            description = detail?.description?.takeIf(String::isNotBlank),
            recordState = entity.recordState,
            version = entity.version,
            locationBreadcrumb = breadcrumb.joinToString(" › "),
            quantity = quantity,
            quantityIsCanonical = facts.any { fact -> fact.key == "quantity" },
            representativeMediaId = entity.representativeMediaId,
            representativeMediaUrl = representativeMediaUrl,
            localRepresentativePath = entity.representativeMediaId
                ?.let(localMediaForWorkspace::get)
                ?.path,
            labels = detail?.labels
                ?.asSequence()
                ?.filter { label -> label.stringValue("status") in setOf(null, "active") }
                ?.mapNotNull { label -> label.stringValue("human_code") }
                ?.distinct()
                ?.toList()
                .orEmpty(),
            tags = detail?.tags
                ?.asSequence()
                ?.filter(JsonObject::isAcceptedCanonicalValue)
                ?.mapNotNull { tag -> tag.stringValue("name") }
                ?.distinct()
                ?.toList()
                .orEmpty(),
            facts = facts,
            suggestions = detail?.catalogueSuggestions().orEmpty(),
            attributeValues = detail?.currentAttributeValues().orEmpty(),
            searchTerms = detail?.searchTerms(
                canonicalNoteProjection.notes,
                documentSearch.terms,
            ).orEmpty(),
            updatedAt = entity.updatedAt,
            archivedAt = entity.archivedAt,
            deletedAt = entity.deletedAt,
            isStructural =
                detail?.kind?.isStructural ?: entity.kindKey in LEGACY_STRUCTURAL_KIND_KEYS,
            isContainer = detail?.isContainerRecord() == true,
            isPart = detail?.isPart == true,
            keptBeforeId = detail?.keptBeforeId,
            leftAs = LeftAs.of(detail?.leftAs),
            code = detail?.code?.trim()?.takeIf(String::isNotEmpty),
            formerCodes = detail?.formerCodes
                ?.asSequence()
                ?.mapNotNull { code -> code.trim().takeIf(String::isNotEmpty) }
                ?.distinct()
                ?.take(MAX_CACHED_FORMER_CODES)
                ?.toList()
                .orEmpty(),
            hasValidCachedDetail = hasValidCachedDetail,
            canonicalObservationNotes = canonicalNoteProjection.notes,
            canonicalObservationEvidence = canonicalNoteProjection.evidence,
            canonicalObservationNoteCount = canonicalNoteProjection.totalCount,
            canonicalObservationNotesArePartial = canonicalNoteProjection.isPartial,
            processingObservationIds = detail?.processableObservationIds().orEmpty(),
            lineageEvents = detail?.boundedLineageEvents().orEmpty(),
            lineageEventCount = detail?.lineageEvents?.size ?: 0,
            evidenceImages = evidenceImageProjection.images,
            evidenceImageCount = evidenceImageProjection.totalCount,
            evidenceAudio = evidenceAudioProjection.audio,
            evidenceAudioCount = evidenceAudioProjection.totalCount,
            transcriptHistory = transcriptHistoryProjection.entries,
            transcriptHistoryCount = transcriptHistoryProjection.totalCount,
            transcriptHistoryTruncated = transcriptHistoryProjection.serverTruncated,
            transcriptHistoryIsPartial = transcriptHistoryProjection.isPartial,
            representativeMediaSource = detail?.representativeMediaSource
                ?.takeIf { source -> source in setOf("manual", "automatic", "unknown") },
            cropDerivativeStatus = detail?.cropDerivativeStatusProjection(),
            processingSummary = detail?.processingSummaryProjection(),
            categories = categories,
            document = document,
            collections = collections,
            pendingCollectionIds = intentsByNode[entity.id]
                ?.let { intent -> parseCollectionIds(intent.desiredCollectionIdsJson) }
                .orEmpty(),
            pendingCollectionState = intentsByNode[entity.id]?.state,
            collectionMembershipVersion = entity.collectionMembershipVersion,
        )
    }
}

/**
 * A malformed summary must not be interpreted as clear-to-process.  Preserve the
 * raw detail for future clients, but expose null so the UI requests an exact refresh.
 */
private fun RemoteNodeDetail.processingSummaryProjection(): CatalogueProcessingSummary? {
    val summary = processingSummary ?: return null
    fun project(
        run: io.github.lukaszliniewicz.pandary.sync.RemoteProcessingSummaryRun?,
    ): CatalogueProcessingSummaryRun? {
        run ?: return null
        val id = run.id.takeIf(::isCanonicalUuid) ?: return null
        val state = run.state.trim().lowercase().takeIf(String::isNotEmpty) ?: return null
        val observationId = run.observationId?.takeIf(::isCanonicalUuid)
        return CatalogueProcessingSummaryRun(
            id = id,
            observationId = observationId,
            state = state,
            source = run.source?.trim()?.lowercase()?.takeIf(String::isNotEmpty),
            origin = run.origin?.trim()?.lowercase()?.takeIf(String::isNotEmpty),
            requestedAt = run.requestedAt,
            startedAt = run.startedAt,
            completedAt = run.completedAt,
            updatedAt = run.updatedAt,
            retryAllowed = run.retryAllowed,
        )
    }
    val active = project(summary.activeRun)
    val latest = project(summary.latestRun)
    // If the server claimed a non-null run but its shape is invalid, fail closed.
    if ((summary.activeRun != null && active == null) ||
        (summary.latestRun != null && latest == null)
    ) {
        return null
    }
    if (active != null && !active.isActive) return null
    return CatalogueProcessingSummary(
        activeRun = active,
        latestRun = latest,
        hasUnrepresentedActiveRun = summary.hasUnrepresentedActiveRun,
    )
}

/**
 * The status is server-owned operational metadata. A partial or future shape must not
 * become a misleading delivery claim, but its raw JSON remains in `detailJson` for a
 * later compatible client or explicit detail refresh.
 */
private fun RemoteNodeDetail.cropDerivativeStatusProjection(): CatalogueCropDerivativeStatus? {
    val raw = cropDerivativeStatus as? JsonObject ?: return null
    val state = raw.requiredStringValue("state") ?: return null
    if (
        !raw.hasRequiredNullableCanonicalUuid("lineage_event_id") ||
        !raw.hasRequiredNullableCanonicalUuid("source_media_id") ||
        !raw.hasRequiredNullableCanonicalUuid("derivative_media_id") ||
        !raw.hasRequiredNullableCanonicalUuid("outbox_event_id") ||
        !raw.hasRequiredNullableOutboxState("outbox_state") ||
        !raw.hasRequiredNonNegativeInt("attempts") ||
        !raw.hasRequiredNonNegativeInt("retry_generation") ||
        !raw.hasRequiredNullableOffsetTimestamp("next_attempt_at") ||
        !raw.hasRequiredNullableString("failure_code", maxChars = 120)
    ) {
        return null
    }

    val activeRepresentative = raw.requiredBoolean("active_representative") ?: return null
    if (raw.requiredBoolean("retryable") == null) return null
    val derivativeMediaId = raw.requiredNullableCanonicalUuid("derivative_media_id")

    // `retryable` remains delivery evidence only. Android never turns it into an
    // automatic retry or an action that claims one will happen.
    return when (state) {
        "pending" -> if (derivativeMediaId == null && !activeRepresentative) {
            CatalogueCropDerivativeStatus(CatalogueCropDerivativeState.Pending)
        } else {
            null
        }

        "ready" -> derivativeMediaId?.let {
            CatalogueCropDerivativeStatus(
                state = CatalogueCropDerivativeState.Ready,
                activeRepresentative = activeRepresentative,
            )
        }

        "fallback" -> if (derivativeMediaId == null && !activeRepresentative) {
            CatalogueCropDerivativeStatus(CatalogueCropDerivativeState.Fallback)
        } else {
            null
        }

        "superseded" -> if (derivativeMediaId == null && !activeRepresentative) {
            CatalogueCropDerivativeStatus(CatalogueCropDerivativeState.Superseded)
        } else {
            null
        }

        else -> null
    }
}

private fun JsonObject.requiredStringValue(key: String): String? = (get(key) as? JsonPrimitive)
    ?.takeIf(JsonPrimitive::isString)
    ?.content

private fun JsonObject.hasRequiredNullableCanonicalUuid(key: String): Boolean =
    when (val value = get(key)) {
        JsonNull -> true
        is JsonPrimitive -> value.isString && isCanonicalUuid(value.content)
        else -> false
    }

private fun JsonObject.requiredNullableCanonicalUuid(key: String): String? =
    when (val value = get(key)) {
        JsonNull -> null

        is JsonPrimitive -> value.takeIf(
            JsonPrimitive::isString,
        )?.content?.takeIf(::isCanonicalUuid)

        else -> null
    }

private fun JsonObject.hasRequiredNullableOutboxState(key: String): Boolean =
    when (val value = get(key)) {
        JsonNull -> true
        is JsonPrimitive -> value.isString && value.content in CROP_DERIVATIVE_OUTBOX_STATES
        else -> false
    }

private fun JsonObject.hasRequiredNonNegativeInt(key: String): Boolean =
    (get(key) as? JsonPrimitive)
        ?.takeUnless(JsonPrimitive::isString)
        ?.intOrNull
        ?.let { value -> value >= 0 } == true

private fun JsonObject.hasRequiredNullableOffsetTimestamp(key: String): Boolean =
    when (val value = get(key)) {
        JsonNull -> true

        is JsonPrimitive ->
            value.isString &&
                runCatching { OffsetDateTime.parse(value.content) }.isSuccess

        else -> false
    }

private fun JsonObject.hasRequiredNullableString(key: String, maxChars: Int): Boolean =
    when (val value = get(key)) {
        JsonNull -> true
        is JsonPrimitive -> value.isString && value.content.length <= maxChars
        else -> false
    }

private fun JsonObject.requiredBoolean(key: String): Boolean? = (get(key) as? JsonPrimitive)
    ?.takeUnless(JsonPrimitive::isString)
    ?.booleanOrNull

private val CROP_DERIVATIVE_OUTBOX_STATES = setOf(
    "pending",
    "publishing",
    "published",
    "completed",
    "retry_wait",
    "dead_letter",
)

private fun RemoteNodeDetail.canonicalEvidenceAudioProjection(
    localMedia: Map<String, LocalEvidenceUpload>,
): CanonicalEvidenceAudioProjection {
    val audio = ArrayList<CatalogueEvidenceAudio>(MAX_CACHED_EVIDENCE_AUDIO)
    val seenMediaIds = mutableSetOf<String>()
    var totalCount = 0
    observations.forEach { observation ->
        val observationId = observation.stringValue("id")
            ?.takeIf(::isCanonicalUuid)
            ?: return@forEach
        observation.arrayValue("media").forEach mediaLoop@{ element ->
            val media = element as? JsonObject ?: return@mediaLoop
            val mediaId = media.stringValue("id")
                ?.takeIf(::isCanonicalUuid)
                ?: return@mediaLoop
            val mimeType = media.stringValue("mime_type")
                ?.takeIf { value -> value.startsWith("audio/") }
                ?: return@mediaLoop
            if (!seenMediaIds.add(mediaId)) return@mediaLoop
            totalCount += 1
            if (audio.size < MAX_CACHED_EVIDENCE_AUDIO) {
                audio += CatalogueEvidenceAudio(
                    mediaId = mediaId,
                    observationId = observationId,
                    mimeType = mimeType,
                    role = media.stringValue("role")?.take(64).orEmpty(),
                    position = media["position"].primitiveInt() ?: 0,
                    localPath = localMedia[mediaId]
                        ?.takeIf { local ->
                            local.mediaKind == "audio" &&
                                local.mimeType.startsWith("audio/")
                        }
                        ?.path,
                )
            }
        }
    }
    return CanonicalEvidenceAudioProjection(audio, totalCount)
}

private fun RemoteNodeDetail.canonicalEvidenceImageProjection(
    localMedia: Map<String, LocalEvidenceUpload>,
): CanonicalEvidenceImageProjection {
    val defaultImages = ArrayList<CatalogueEvidenceImage>(MAX_CACHED_EVIDENCE_IMAGES)
    val preferredRanks = photoOrderRanks()
    val preferredImages = mutableListOf<Pair<Int, CatalogueEvidenceImage>>()
    val seenMediaIds = mutableSetOf<String>()
    var totalCount = 0
    observations.forEach { observation ->
        val observationId = observation.stringValue("id")
            ?.takeIf(::isCanonicalUuid)
            ?: return@forEach
        observation.arrayValue("media").forEach mediaLoop@{ element ->
            val media = element as? JsonObject ?: return@mediaLoop
            val mediaId = media.stringValue("id")
                ?.takeIf(::isCanonicalUuid)
                ?: return@mediaLoop
            val mimeType = media.stringValue("mime_type")
                ?.takeIf { value -> value.startsWith("image/") }
                ?: return@mediaLoop
            if (!seenMediaIds.add(mediaId)) return@mediaLoop
            totalCount += 1
            val fillsDefaultCache = defaultImages.size < MAX_CACHED_EVIDENCE_IMAGES
            val preferredRank = preferredRanks[mediaId]
            val entersPreferredCache = preferredRank != null &&
                (
                    preferredImages.size < MAX_CACHED_EVIDENCE_IMAGES ||
                        preferredRank < preferredImages.last().first
                    )
            if (fillsDefaultCache || entersPreferredCache) {
                val local = localMedia[mediaId]
                    ?.takeIf { candidate ->
                        candidate.mediaKind == "photo" && candidate.mimeType.startsWith("image/")
                    }
                val image = CatalogueEvidenceImage(
                    mediaId = mediaId,
                    observationId = observationId,
                    mimeType = mimeType,
                    role = media.stringValue("role")?.take(64).orEmpty(),
                    position = media["position"].primitiveInt() ?: 0,
                    localPath = local?.path,
                    localUploadId = local?.uploadId,
                    localSha256 = local?.sha256,
                    localByteSize = local?.byteSize,
                )
                if (fillsDefaultCache) defaultImages += image
                if (entersPreferredCache) {
                    preferredImages.add(requireNotNull(preferredRank) to image)
                    preferredImages.sortBy { rankedImage -> rankedImage.first }
                    if (preferredImages.size > MAX_CACHED_EVIDENCE_IMAGES) {
                        preferredImages.removeAt(preferredImages.lastIndex)
                    }
                }
            }
        }
    }

    val images = ArrayList<CatalogueEvidenceImage>(MAX_CACHED_EVIDENCE_IMAGES)
    val selectedMediaIds = mutableSetOf<String>()
    preferredImages.forEach { (_, image) ->
        if (selectedMediaIds.add(image.mediaId)) images += image
    }
    defaultImages.forEach { image ->
        if (images.size < MAX_CACHED_EVIDENCE_IMAGES && selectedMediaIds.add(image.mediaId)) {
            images += image
        }
    }
    return CanonicalEvidenceImageProjection(images, totalCount)
}

private fun RemoteNodeDetail.photoOrderRanks(): Map<String, Int> {
    val order = photoOrder as? JsonArray ?: return emptyMap()
    val ranks = mutableMapOf<String, Int>()
    order.asSequence().take(MAX_EVIDENCE_IMAGE_ORDER_ENTRIES).forEachIndexed { index, element ->
        val mediaId = (element as? JsonPrimitive)
            ?.takeIf(JsonPrimitive::isString)
            ?.content
            ?.takeIf(::isCanonicalUuid)
            ?: return@forEachIndexed
        if (mediaId !in ranks) ranks[mediaId] = index
    }
    return ranks
}

/**
 * A server media ID is usable as a local original only when one exact upload in the
 * same workspace is fully acknowledged.  Duplicate rows deliberately fail closed:
 * they cannot identify which on-disk file the durable crop must revalidate.
 */
private fun localEvidenceUploads(
    mediaUploads: List<MediaUploadEntity>,
): Map<LocalEvidenceUploadKey, LocalEvidenceUpload> = mediaUploads.asSequence()
    .filter { media ->
        media.workspaceId != null && media.state == SyncState.Synced.name &&
            !media.serverMediaId.isNullOrBlank()
    }
    .map { media ->
        LocalEvidenceUploadKey(
            requireNotNull(media.workspaceId),
            requireNotNull(media.serverMediaId),
        ) to
            LocalEvidenceUpload(
                uploadId = media.id,
                path = media.path,
                mediaKind = media.mediaKind,
                mimeType = media.mimeType,
                sha256 = media.sha256,
                byteSize = media.byteSize,
            )
    }
    .groupBy({ pair -> pair.first }, { pair -> pair.second })
    .mapNotNull { (key, candidates) ->
        candidates.singleOrNull()?.let { local -> key to local }
    }
    .toMap()

private data class LocalEvidenceUploadKey(val workspaceId: String, val mediaId: String)

private data class LocalEvidenceUpload(
    val uploadId: String,
    val path: String,
    val mediaKind: String,
    val mimeType: String,
    val sha256: String?,
    val byteSize: Long?,
)

private fun isCanonicalUuid(value: String): Boolean = runCatching {
    UUID.fromString(value).toString() == value
}.getOrDefault(false)

private data class CanonicalEvidenceImageProjection(
    val images: List<CatalogueEvidenceImage>,
    val totalCount: Int,
) {
    companion object {
        val Empty = CanonicalEvidenceImageProjection(emptyList(), 0)
    }
}

private data class CanonicalEvidenceAudioProjection(
    val audio: List<CatalogueEvidenceAudio>,
    val totalCount: Int,
) {
    companion object {
        val Empty = CanonicalEvidenceAudioProjection(emptyList(), 0)
    }
}

/**
 * RemoteNodeDetail intentionally keeps this contract generic.  Only entries with a
 * canonical identity and bounded display payload become a mobile projection; unknown
 * or oversized values remain untouched in the authoritative cached detail JSON.
 */
private fun RemoteNodeDetail.boundedTranscriptHistoryProjection(): TranscriptHistoryProjection {
    val entries = ArrayList<CatalogueTranscriptEvidence>(MAX_CACHED_TRANSCRIPT_HISTORY)
    val seenIds = mutableSetOf<String>()
    var validEntryCount = 0
    var omittedUnsafeEntry = false
    transcriptHistory.forEach { rawEntry ->
        val entry = rawEntry.toTranscriptEvidenceOrNull()
        if (entry == null || !seenIds.add(entry.id)) {
            omittedUnsafeEntry = true
            return@forEach
        }
        validEntryCount += 1
        if (entries.size >= MAX_CACHED_TRANSCRIPT_HISTORY) return@forEach
        entries += entry
    }
    val serverCount = transcriptHistoryCount.takeIf { count -> count >= 0 } ?: 0
    val totalCount = maxOf(serverCount, validEntryCount)
    val isPartial = transcriptHistoryTruncated || omittedUnsafeEntry || totalCount > entries.size
    return TranscriptHistoryProjection(
        entries = entries,
        totalCount = totalCount,
        serverTruncated = transcriptHistoryTruncated,
        isPartial = isPartial,
    )
}

private fun JsonObject.toTranscriptEvidenceOrNull(): CatalogueTranscriptEvidence? {
    val id = stringValue("id")?.takeIf(::isCanonicalUuid) ?: return null
    if (!hasValidNullableCanonicalUuid("observation_id") ||
        !hasValidNullableCanonicalUuid("stage_run_id") ||
        !hasValidNullableCanonicalUuid("supersedes_id")
    ) {
        return null
    }
    val value = rawBoundedString("value", MAX_CACHED_TRANSCRIPT_VALUE_CHARS) ?: return null
    val sourceKind = stringValue("source_kind")
        ?.takeIf { value -> value.length <= MAX_CACHED_TRANSCRIPT_METADATA_CHARS }
        ?: return null
    val createdAt = stringValue("created_at")
        ?.takeIf { value -> value.length <= MAX_CACHED_TRANSCRIPT_METADATA_CHARS }
        ?: return null
    val isCurrent = (get("is_current") as? JsonPrimitive)?.booleanOrNull ?: return null
    val transcriptKind = when (stringValue("transcript_kind")) {
        "generated" -> CatalogueTranscriptKind.Generated
        "user_correction" -> CatalogueTranscriptKind.UserCorrection
        "other" -> CatalogueTranscriptKind.Other
        else -> return null
    }
    return CatalogueTranscriptEvidence(
        id = id,
        observationId = nullableCanonicalUuid("observation_id"),
        value = value,
        sourceKind = sourceKind,
        confidence = (get("confidence") as? JsonPrimitive)?.doubleOrNull
            ?.takeIf { value -> value.isFinite() && value in 0.0..1.0 },
        reviewState = stringValue("review_state")
            ?.takeIf { value -> value.length <= MAX_CACHED_TRANSCRIPT_METADATA_CHARS },
        stageRunId = nullableCanonicalUuid("stage_run_id"),
        supersedesId = nullableCanonicalUuid("supersedes_id"),
        isCurrent = isCurrent,
        createdAt = createdAt,
        transcriptKind = transcriptKind,
    )
}

private fun JsonObject.rawBoundedString(key: String, maxChars: Int): String? =
    (get(key) as? JsonPrimitive)
        ?.contentOrNull
        ?.takeIf { value -> value.isNotBlank() && value.length <= maxChars }

private fun JsonObject.hasValidNullableCanonicalUuid(key: String): Boolean =
    when (val element = get(key)) {
        null, JsonNull -> true
        is JsonPrimitive -> element.contentOrNull?.trim()?.let(::isCanonicalUuid) == true
        else -> false
    }

private fun JsonObject.nullableCanonicalUuid(key: String): String? = (get(key) as? JsonPrimitive)
    ?.contentOrNull
    ?.trim()
    ?.takeIf(::isCanonicalUuid)

private data class TranscriptHistoryProjection(
    val entries: List<CatalogueTranscriptEvidence>,
    val totalCount: Int,
    val serverTruncated: Boolean,
    val isPartial: Boolean,
) {
    companion object {
        val Empty =
            TranscriptHistoryProjection(emptyList(), 0, serverTruncated = false, isPartial = false)
    }
}

private fun RemoteNodeDetail.boundedLineageEvents(): List<CatalogueLineageEvent> = lineageEvents
    .asSequence()
    .take(MAX_CACHED_LINEAGE_EVENTS)
    .mapNotNull { event ->
        val id = event.stringValue("id") ?: return@mapNotNull null
        val eventType = event.stringValue("event_type")
            ?.takeIf { type -> type in setOf("split", "merge", "crop") }
            ?: return@mapNotNull null
        val occurredAt = event.stringValue("occurred_at") ?: return@mapNotNull null
        val detail = event["detail"] as? JsonObject
        val allMembers = (event["members"] as? JsonArray).orEmpty()
        val members = allMembers.asSequence()
            .mapNotNull { it as? JsonObject }
            .take(MAX_CACHED_LINEAGE_MEMBERS)
            .mapNotNull { member ->
                val nodeId = member.stringValue("node_id") ?: return@mapNotNull null
                val role = member.stringValue("role") ?: return@mapNotNull null
                val snapshot = member["snapshot"] as? JsonObject
                CatalogueLineageMember(
                    nodeId = nodeId,
                    role = role,
                    title = snapshot?.stringValue("title")
                        ?.let { value -> value.take(MAX_CACHED_LINEAGE_TITLE_CHARS) },
                    quantity = snapshot?.get("quantity").primitiveInt(),
                )
            }
            .toList()
        CatalogueLineageEvent(
            id = id,
            eventType = eventType,
            occurredAt = occurredAt,
            note = detail?.stringValue("note")
                ?.let { value -> value.take(MAX_CACHED_LINEAGE_NOTE_CHARS) },
            members = members,
            memberCount = allMembers.size,
        )
    }
    .toList()

/**
 * Process sends an exact cached observation UUID. Captured records retain the
 * legacy fallback; ready records require the server's literal eligibility flag.
 * Malformed or blank IDs are omitted rather than guessed.
 */
internal fun RemoteNodeDetail.processableObservationIds(): List<String> {
    if (archivedAt != null) return emptyList()
    val state = recordState.trim().lowercase()
    val captured = state == "captured"
    if (!captured && state !in setOf("ready", "needs_review")) return emptyList()
    // Places and containers included: the server's flag alone decides, so an older
    // server that still refuses them leaves their evidence unoffered.
    return observations
        .asSequence()
        .filter { observation ->
            if (captured) {
                true
            } else {
                val flag = observation["processing_eligible"] as? JsonPrimitive
                flag != null && !flag.isString && flag.booleanOrNull == true
            }
        }
        .mapNotNull { observation -> observation.stringValue("id") }
        .mapNotNull { rawId -> runCatching { UUID.fromString(rawId).toString() }.getOrNull() }
        .distinct()
        .toList()
}

/**
 * The single Android container predicate from ADR 0020. A server that predates the
 * capability omits `is_container`, so it is derived from the explicit record flag and
 * the kind flags; the legacy kind-key list is consulted only when both kind flags are
 * absent, i.e. for an old server response.
 */
internal fun RemoteNodeDetail.isContainerRecord(): Boolean = isContainer
    ?: (holdsItems || kind.impliesContainer())

private fun RemoteNodeKind.impliesContainer(): Boolean = if (
    suggestsChildren != null || isStructural != null
) {
    suggestsChildren == true || isStructural == true
} else {
    key.trim().lowercase() in LEGACY_STRUCTURAL_KIND_KEYS
}

/** The same visible name is used by catalogue rows and frozen evidence destinations. */
internal fun RemoteNodeDetail.cachedCatalogueTitle(storedTitle: String?): String? =
    storedTitle?.trim()?.takeIf(String::isNotEmpty)
        ?: provisionalName?.trim()?.takeIf(String::isNotEmpty)
        ?: book?.takeIf(JsonObject::isAcceptedCanonicalValue)?.stringValue("title")
            ?.trim()?.takeIf(String::isNotEmpty)

/**
 * The current title proposal that still awaits review, as the server's own display rule
 * picks it: the newest nonblank text `title` value that is neither accepted nor rejected
 * or superseded. Callers use it only when [cachedCatalogueTitle] finds no accepted name.
 */
internal fun RemoteNodeDetail.suggestedCatalogueTitle(): String? = fieldValues
    .asSequence()
    .filter { value -> value.stringValue("field_key") == "title" && value.isVisibleSuggestion() }
    .mapNotNull { value ->
        val text = (value["value"] as? JsonPrimitive)
            ?.takeIf(JsonPrimitive::isString)
            ?.content
            ?.trim()
            ?.takeIf(String::isNotEmpty)
            ?: return@mapNotNull null
        value.stringValue("id").orEmpty() to text
    }
    // The detail lists field values by key, not by age. Their ids are UUIDv7, so the
    // greatest id is the newest proposal.
    .maxByOrNull { (id, _) -> id }
    ?.second
    ?.take(MAX_SUGGESTED_TITLE_CHARS)

private data class SyncedNodeIdentity(val workspaceId: String, val nodeId: String)

/** A cached record's accepted name, then its suggested one. */
private fun cachedBreadcrumbName(
    identity: SyncedNodeIdentity,
    entitiesByIdentity: Map<SyncedNodeIdentity, SyncedNodeEntity>,
    detailsByIdentity: Map<SyncedNodeIdentity, RemoteNodeDetail?>,
): String? {
    val entity = entitiesByIdentity[identity] ?: return null
    val detail = detailsByIdentity[identity]
    return entity.title?.takeIf(String::isNotBlank)
        ?: detail?.provisionalName?.takeIf(String::isNotBlank)
        ?: detail?.suggestedCatalogueTitle()
}

/** The Find rows' stand-in, so a nameless level never reads as a real name. */
private fun untitledPathPart(kindLabel: String): String =
    t("Untitled {kind}", "kind" to kindName(kindLabel).lowercase(Translations.locale))

private fun resolveParentBreadcrumb(
    workspaceId: String,
    parentId: String?,
    entitiesByIdentity: Map<SyncedNodeIdentity, SyncedNodeEntity>,
    detailsByIdentity: Map<SyncedNodeIdentity, RemoteNodeDetail?>,
): List<String> {
    val reversed = mutableListOf<String>()
    val visited = mutableSetOf<String>()
    var cursorId = parentId
    while (cursorId != null && visited.add(cursorId)) {
        val identity = SyncedNodeIdentity(workspaceId, cursorId)
        val entity = entitiesByIdentity[identity] ?: break
        val detail = detailsByIdentity[identity]
        val title = cachedBreadcrumbName(identity, entitiesByIdentity, detailsByIdentity)
            ?: untitledPathPart(
                detail?.kind?.displayName?.takeIf(String::isNotBlank)
                    ?: displayKey(entity.kindKey, t("Location")),
            )
        val code = detail?.code?.trim()?.takeIf(String::isNotEmpty)
        reversed += if (code != null) "$title #$code" else title
        cursorId = entity.parentId
    }
    return reversed.asReversed()
}

private fun catalogueFacts(detail: RemoteNodeDetail): List<CatalogueFact> {
    val regularFacts = (detail.attributes + detail.fieldValues)
        .asSequence()
        .filter { value -> value.isAcceptedCanonicalValue() }
        .mapNotNull { value ->
            val key =
                value.stringValue("key") ?: value.stringValue("field_key") ?: return@mapNotNull null
            val renderedValue = value["value"].displayValue() ?: return@mapNotNull null
            CatalogueFact(
                key = key,
                label = value.stringValue("display_name") ?: displayKey(key, t("Fact")),
                value = renderedValue,
            )
        }
    val bookFacts = detail.book
        ?.takeIf(JsonObject::isAcceptedCanonicalValue)
        ?.let { book ->
            listOfNotNull(
                book.stringValue("title")?.let { CatalogueFact("book_title", t("Book title"), it) },
                book.stringValue("subtitle")?.let {
                    CatalogueFact("book_subtitle", t("Subtitle"), it)
                },
                book.stringValue("work_title")?.let { CatalogueFact("work_title", t("Work"), it) },
            )
        }
        .orEmpty()
        .asSequence()
    return (regularFacts + bookFacts)
        .distinctBy { fact -> fact.key to fact.value }
        .toList()
}

/** Model/generated values stay explicitly separate until a user/server accepts them. */
private fun RemoteNodeDetail.catalogueSuggestions(): List<CatalogueSuggestion> = sequence {
    yieldAll(
        (attributes + fieldValues)
            .asSequence()
            .filter(JsonObject::isVisibleSuggestion)
            .mapNotNull { value ->
                val key =
                    value.stringValue("key") ?: value.stringValue("field_key")
                        ?: return@mapNotNull null
                val rendered = value["value"].displayValue() ?: return@mapNotNull null
                value.toCatalogueSuggestion(
                    key = key,
                    label = value.stringValue("display_name") ?: displayKey(key, t("Suggestion")),
                    rendered = rendered,
                    subjectType = if (value.containsKey("field_key")) "field" else "attribute",
                )
            },
    )
    yieldAll(
        taxons.asSequence()
            .filter(JsonObject::isVisibleSuggestion)
            .mapNotNull { value ->
                value.categoryPathLabel()?.let { rendered ->
                    value.toCatalogueSuggestion("taxonomy", t("Category"), rendered, "taxon")
                }
            },
    )
    yieldAll(
        tags.asSequence()
            .filter(JsonObject::isVisibleSuggestion)
            .mapNotNull { value ->
                value.stringValue("name")?.let { rendered ->
                    // The review API keys tag proposals by `proposal_id`, not by the tag's own
                    // `id`. An older server omits it, so the tag stays visible but undecidable.
                    value.toCatalogueSuggestion(
                        key = "tag",
                        label = t("Tag"),
                        rendered = rendered,
                        subjectType = "tag",
                        proposalKey = "proposal_id",
                    )
                }
            },
    )
    book?.takeIf(JsonObject::isVisibleSuggestion)?.let { book ->
        // One edition binding is one proposal. Only the first row carries its identity,
        // so the title, subtitle and work show together but are decided once.
        var decisionCarried = false
        for ((key, label) in listOf(
            "title" to t("Book title"),
            "subtitle" to t("Subtitle"),
            "work_title" to t("Work"),
        )) {
            book.stringValue(key)?.let { rendered ->
                val suggestion = book.toCatalogueSuggestion(
                    key = "book_$key",
                    label = label,
                    rendered = rendered,
                    subjectType = "book_binding",
                    proposalKey = "binding_id",
                )
                yield(if (decisionCarried) suggestion.copy(proposalId = null) else suggestion)
                decisionCarried = true
            }
        }
    }
}
    .distinctBy { suggestion ->
        listOf(suggestion.key, suggestion.value, suggestion.source, suggestion.reviewState)
    }
    .take(48)
    .toList()

/** Projects server taxon assignments without turning proposals into facts. */
private fun RemoteNodeDetail.categoryAssignmentsProjection(): List<CatalogueCategoryAssignment> =
    taxons.mapNotNull { value ->
        val displayName = value.stringValue("display_name")?.trim()?.takeIf(String::isNotEmpty)
            ?: return@mapNotNull null
        val fullPath = value.arrayValue("full_path")
            .mapNotNull { part -> (part as? JsonPrimitive)?.contentOrNull?.trim() }
            .filter(String::isNotEmpty)
            .ifEmpty { listOf(displayName) }
        val reviewState = value.stringValue("review_state")?.trim()?.lowercase()
        val governanceState = value.stringValue("governance_state")?.trim()
        val origin = value.stringValue("origin")?.trim()
        val archivedAt = value.stringValue("archived_at")?.trim()?.takeIf(String::isNotEmpty)
        val accepted = reviewState in setOf("accepted", "edited")
        val isCanonical = accepted && archivedAt == null &&
            governanceState.equals("governed", ignoreCase = true)
        val isHistorical = accepted && !isCanonical
        CatalogueCategoryAssignment(
            categoryId = value.stringValue("taxon_id") ?: value.stringValue("category_id")
                ?: value.stringValue("id"),
            stableKey = value.stringValue("stable_key"),
            displayName = displayName,
            fullPath = fullPath,
            archivedAt = archivedAt,
            governanceState = governanceState,
            origin = origin,
            sourceKind = value.stringValue("source_kind"),
            confidence = (value["confidence"] as? JsonPrimitive)?.doubleOrNull,
            reviewState = reviewState,
            isCanonical = isCanonical,
            isHistorical = isHistorical,
        )
    }.take(MAX_CACHED_CATEGORY_ASSIGNMENTS)

private fun parseCollectionIds(value: String): Set<String> = runCatching {
    PrinterJson.format.decodeFromString<List<String>>(value)
        .mapNotNull { id -> runCatching { UUID.fromString(id).toString() }.getOrNull() }
        .toSet()
}.getOrDefault(emptySet())

private fun JsonObject.categoryPathLabel(): String? {
    val path = arrayValue("full_path")
        .mapNotNull { part -> (part as? JsonPrimitive)?.contentOrNull?.trim() }
        .filter(String::isNotEmpty)
    return (path.ifEmpty { listOfNotNull(stringValue("display_name")) })
        .joinToString(" › ")
        .takeIf(String::isNotEmpty)
}

private fun JsonObject.toCatalogueSuggestion(
    key: String,
    label: String,
    rendered: String,
    subjectType: String? = null,
    proposalKey: String = "id",
) = CatalogueSuggestion(
    key = key,
    label = label,
    value = rendered,
    source = stringValue("source") ?: stringValue("source_kind"),
    confidence = (get("confidence") as? JsonPrimitive)?.doubleOrNull,
    reviewState = stringValue("review_state"),
    proposalId = stringValue(proposalKey)?.let { id ->
        runCatching { UUID.fromString(id).toString() }.getOrNull()
    },
    subjectType = subjectType,
)

private fun JsonObject.isVisibleSuggestion(): Boolean =
    !isAcceptedCanonicalValue() && stringValue("review_state") !in setOf("rejected", "superseded")

internal fun JsonObject.isAcceptedCanonicalValue(): Boolean = when (
    stringValue("review_state")?.trim()?.lowercase()
) {
    // Server contract: only these values are canonical. Missing/future states must
    // never quietly become Properties merely because this Android version is old.
    "accepted", "edited" -> true

    else -> false
}

private fun RemoteNodeDetail.searchTerms(
    canonicalObservationNotes: List<String>,
    documentTerms: List<String>,
): List<String> = buildList {
    labels.mapNotNullTo(this) { label -> label.stringValue("token") }
    categoryAssignmentsProjection()
        .asSequence()
        .filter(CatalogueCategoryAssignment::isCanonical)
        .flatMap { category -> category.fullPath.asSequence() }
        .filter(String::isNotBlank)
        .forEach(::add)
    observations.forEach { observation ->
        observation.stringValue("barcode_value")?.let(::add)
    }
    addAll(canonicalObservationNotes)
    addAll(documentTerms)
    book?.takeIf(JsonObject::isAcceptedCanonicalValue)
        ?.values
        ?.mapNotNullTo(this) { value -> value.displayValue() }
}.distinct()

/**
 * Counts every nonblank raw note without materializing all of them. Notes within both
 * caps are exact source strings; an oversized retained note is stored as a prefix and
 * later notes are omitted. `detailJson` itself remains full for future authoritative
 * refreshes, while Find/search operates only on this bounded derived representation.
 */
private fun RemoteNodeDetail.canonicalObservationNoteProjection():
    CanonicalObservationNoteProjection {
    val notes = ArrayList<String>(MAX_CACHED_CANONICAL_OBSERVATION_NOTES)
    val evidence =
        ArrayList<CatalogueObservationNoteEvidence>(MAX_CACHED_CANONICAL_OBSERVATION_NOTES)
    var totalCount = 0
    var isPartial = false
    observations.forEach { observation ->
        val rawNote = (observation["raw_user_text"] as? JsonPrimitive)?.contentOrNull
        if (rawNote.isNullOrBlank()) return@forEach
        totalCount += 1
        if (notes.size >= MAX_CACHED_CANONICAL_OBSERVATION_NOTES) {
            isPartial = true
            return@forEach
        }
        if (rawNote.length > MAX_CACHED_CANONICAL_OBSERVATION_NOTE_CHARS) {
            val bounded = rawNote.take(MAX_CACHED_CANONICAL_OBSERVATION_NOTE_CHARS)
            notes += bounded
            evidence += CatalogueObservationNoteEvidence(
                observationId = observation.stringValue("id")?.takeIf(::isCanonicalUuid),
                text = bounded,
            )
            isPartial = true
        } else {
            notes += rawNote
            evidence += CatalogueObservationNoteEvidence(
                observationId = observation.stringValue("id")?.takeIf(::isCanonicalUuid),
                text = rawNote,
            )
        }
    }
    return CanonicalObservationNoteProjection(notes, evidence, totalCount, isPartial)
}

private data class CanonicalObservationNoteProjection(
    val notes: List<String>,
    val evidence: List<CatalogueObservationNoteEvidence>,
    val totalCount: Int,
    val isPartial: Boolean,
) {
    companion object {
        val Empty = CanonicalObservationNoteProjection(
            notes = emptyList(),
            evidence = emptyList(),
            totalCount = 0,
            isPartial = false,
        )
    }
}

private fun JsonObject.stringValue(key: String): String? = (get(key) as? JsonPrimitive)
    ?.contentOrNull
    ?.trim()
    ?.takeIf(String::isNotEmpty)

private fun JsonObject.arrayValue(key: String): JsonArray =
    get(key) as? JsonArray ?: JsonArray(emptyList())

private fun JsonElement?.primitiveInt(): Int? = (this as? JsonPrimitive)?.intOrNull

private fun JsonElement?.displayValue(): String? = when (this) {
    null, JsonNull -> null

    is JsonPrimitive -> contentOrNull?.trim()?.takeIf(String::isNotEmpty)

    is JsonArray -> mapNotNull { element -> element.displayValue() }
        .joinToString(", ")
        .takeIf(String::isNotEmpty)

    is JsonObject -> moneyDisplayValue(this) ?: (get("name") ?: get("value"))?.displayValue()
        ?: toString().take(180)
}

private val LEGACY_STRUCTURAL_KIND_KEYS = setOf(
    "place",
    "house",
    "room",
    "garage",
    "cottage",
    "shed",
    "space",
    "storage",
    "box",
    "shelf",
    "cabinet",
    "drawer",
)
