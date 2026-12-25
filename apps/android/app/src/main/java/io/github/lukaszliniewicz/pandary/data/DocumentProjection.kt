package io.github.lukaszliniewicz.pandary.data

import io.github.lukaszliniewicz.pandary.domain.CatalogueDocument
import io.github.lukaszliniewicz.pandary.domain.CatalogueDocumentCompleteness
import io.github.lukaszliniewicz.pandary.domain.CatalogueDocumentMetadataValue
import io.github.lukaszliniewicz.pandary.domain.CatalogueDocumentPage
import io.github.lukaszliniewicz.pandary.domain.CatalogueDocumentPageStatus
import io.github.lukaszliniewicz.pandary.domain.CatalogueDocumentReviewState
import io.github.lukaszliniewicz.pandary.domain.CatalogueDocumentRevision
import io.github.lukaszliniewicz.pandary.domain.CatalogueDocumentSource
import io.github.lukaszliniewicz.pandary.domain.CatalogueDocumentSourceKind
import java.nio.charset.StandardCharsets
import java.time.OffsetDateTime
import java.util.UUID
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.booleanOrNull
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.intOrNull
import kotlinx.serialization.json.put

internal const val MAX_CACHED_DOCUMENT_REVISIONS = 20
internal const val MAX_CACHED_DOCUMENT_PAGES = 32
internal const val MAX_DOCUMENT_PAGE_HTML_CHARS = 200_000
internal const val MAX_DOCUMENT_BODY_BYTES = 4 * 1024 * 1024
internal const val MAX_DOCUMENT_REVISION_CACHE_BYTES = 4 * 1024 * 1024
internal const val MAX_DOCUMENT_SEARCH_CHARS = 64 * 1024

private const val MAX_DOCUMENT_INPUT_REVISIONS = 256
private const val MAX_DOCUMENT_INPUT_PAGES = 4_096
private const val MAX_DOCUMENT_METADATA_ENTRIES = 128
private const val MAX_DOCUMENT_METADATA_TOTAL_BYTES = 256 * 1024
private const val MAX_DOCUMENT_METADATA_VALUE_BYTES = 64 * 1024
private const val MAX_DOCUMENT_METADATA_VALUE_CHARS = 2_000
private const val MAX_DOCUMENT_RECIPE_BYTES = 32 * 1024
private const val MAX_DOCUMENT_RENDER_RECIPE_BYTES = 8 * 1024
private const val MAX_DOCUMENT_UNCERTAINTIES_PER_PAGE = 32
private const val MAX_DOCUMENT_UNCERTAINTY_CHARS = 1_000

internal data class ProjectedDocument(
    val document: CatalogueDocument,
    val search: DocumentSearchProjection,
)

/**
 * Bounded, authority-scoped memoisation of projected documents. The key contains every
 * input the projection reads, including the exact cached detail JSON, so a changed
 * detail or source manifest can never reuse a stale document. Changing the scope
 * drops all previously retained documents.
 */
internal class DocumentProjectionCache(
    private val maxEntries: Int = 2_048,
    private val maxRetainedChars: Long = 8_000_000L,
) {
    private data class Key(
        val workspaceId: String,
        val nodeId: String,
        val version: Int,
        val kindKey: String,
        val detailJson: String,
    )

    private data class Entry(val projected: ProjectedDocument?, val weight: Long)

    private val lock = Any()
    private val entries = LinkedHashMap<Key, Entry>(16, 0.75f, true)
    private var retainedChars = 0L
    private var currentScope: String? = null

    internal val size: Int
        get() = synchronized(lock) { entries.size }

    /** Drops retained documents when the authority/workspace scope changes. */
    fun enterScope(scope: String) {
        synchronized(lock) { enterScopeLocked(scope) }
    }

    private fun enterScopeLocked(scope: String) {
        if (currentScope != scope) {
            entries.clear()
            retainedChars = 0L
            currentScope = scope
        }
    }

    fun project(
        scope: String,
        workspaceId: String,
        nodeId: String,
        version: Int,
        kindKey: String,
        detailJson: String,
        compute: () -> ProjectedDocument?,
    ): ProjectedDocument? {
        val key = Key(workspaceId, nodeId, version, kindKey, detailJson)
        synchronized(lock) {
            enterScopeLocked(scope)
            entries[key]?.let { cached -> return cached.projected }
            val projected = compute()
            val weight = detailJson.length.toLong() * 2 +
                (projected?.search?.terms?.sumOf(String::length) ?: 0) + 512
            if (maxEntries > 0 && weight <= maxRetainedChars) {
                entries[key] = Entry(projected, weight)
                retainedChars += weight
                val iterator = entries.entries.iterator()
                while ((entries.size > maxEntries || retainedChars > maxRetainedChars) &&
                    iterator.hasNext()
                ) {
                    val oldest = iterator.next()
                    retainedChars -= oldest.value.weight
                    iterator.remove()
                }
            }
            return projected
        }
    }
}

internal fun projectDocumentWithSearch(
    raw: JsonElement?,
    expectedNodeId: String,
    sourcePairs: Set<Pair<String, String>>?,
): ProjectedDocument? = runCatching {
    parseDocument(raw, expectedNodeId, sourcePairs)
}.getOrNull()

/**
 * Projects the untrusted optional node document without making a bad document invalidate
 * the rest of RemoteNodeDetail. The returned body is bounded for offline rendering/search.
 */
internal fun projectDocument(raw: JsonElement?, expectedNodeId: String): CatalogueDocument? =
    projectDocument(raw, expectedNodeId, sourcePairs = null)

internal fun projectDocument(
    raw: JsonElement?,
    expectedNodeId: String,
    sourcePairs: Set<Pair<String, String>>?,
): CatalogueDocument? = projectDocumentWithSearch(raw, expectedNodeId, sourcePairs)?.document

/**
 * Produces the authoritative detail-cache form: only current and latest pending bodies
 * survive; history is bounded to summaries. Invalid documents are omitted independently
 * of the rest of the node detail.
 */
internal fun boundedDocumentForCache(raw: JsonElement?, expectedNodeId: String): JsonElement? =
    boundedDocumentForCache(raw, expectedNodeId, sourcePairs = null)

internal fun boundedDocumentForCache(
    raw: JsonElement?,
    expectedNodeId: String,
    sourcePairs: Set<Pair<String, String>>?,
): JsonElement? = projectDocument(raw, expectedNodeId, sourcePairs)?.toCacheJson()

/** Exact observation/media pairs that can be resolved by the existing node evidence API. */
internal fun canonicalDocumentSourcePairs(
    observations: List<JsonObject>,
): Set<Pair<String, String>> = buildSet {
    observations.forEach observationLoop@{ observation ->
        val observationId = observation.string("id")?.let { value ->
            runCatching { canonicalDocumentUuid(value, "source observation") }.getOrNull()
        } ?: return@observationLoop
        val media = observation["media"] as? JsonArray ?: return@observationLoop
        media.forEach mediaLoop@{ rawMedia ->
            val mediaId = (rawMedia as? JsonObject)?.string("id")?.let { value ->
                runCatching { canonicalDocumentUuid(value, "source media") }.getOrNull()
            } ?: return@mediaLoop
            add(observationId to mediaId)
        }
    }
}

internal data class DocumentSearchProjection(val terms: List<String>, val isPartial: Boolean)

/** Search text remains local and bounded; the server's full-text search stays authoritative. */
internal fun documentSearchProjection(document: CatalogueDocument?): DocumentSearchProjection {
    val revision = document?.current ?: return DocumentSearchProjection(emptyList(), false)
    val terms = ArrayList<String>()
    var remaining = MAX_DOCUMENT_SEARCH_CHARS
    var partial = revision.isPartial

    fun append(value: String, limit: Int = remaining) {
        if (value.isBlank()) return
        val count = minOf(remaining, limit)
        if (count <= 0) {
            partial = true
            return
        }
        val bounded = value.take(count)
        terms += bounded
        remaining -= bounded.length
        if (bounded.length < value.length) partial = true
    }

    // Reserve a short slice for each retained page so text from later pages remains
    // searchable even when the server's flattened plain_text starts with a long page.
    val pageTextLimit = if (revision.pages.isEmpty()) {
        0
    } else {
        minOf(512, MAX_DOCUMENT_SEARCH_CHARS / revision.pages.size)
    }
    revision.pages.forEach { page -> page.plainText?.let { append(it, pageTextLimit) } }

    val metadataBudget = minOf(16 * 1024, remaining)
    var metadataUsed = 0
    val metadataEntries = revision.metadata.entries.sortedBy { (key, _) ->
        if (key.contains("search", ignoreCase = true) ||
            key.contains("reference", ignoreCase = true)
        ) {
            0
        } else {
            1
        }
    }
    metadataEntries.forEach { (_, metadata) ->
        val before = remaining
        append(metadata.value, metadataBudget - metadataUsed)
        metadataUsed += before - remaining
    }
    append(revision.plainText)
    return DocumentSearchProjection(terms.distinct(), partial)
}

private fun parseDocument(
    raw: JsonElement?,
    expectedNodeId: String,
    sourcePairs: Set<Pair<String, String>>?,
): ProjectedDocument {
    val nodeId = canonicalDocumentUuid(expectedNodeId, "node")
    val root = raw as? JsonObject
        ?: throw IllegalArgumentException("Document must be an object")
    require("current" in root && "revisions" in root && "pending_revisions" in root) {
        "Document is missing a required collection"
    }
    val revisionsRaw = root["revisions"] as? JsonArray
        ?: throw IllegalArgumentException("Document revisions must be a list")
    val pendingRaw = root["pending_revisions"] as? JsonArray
        ?: throw IllegalArgumentException("Pending document revisions must be a list")
    val currentRaw = root["current"]?.takeUnless { it is JsonNull } as? JsonObject
    val currentHeader = currentRaw?.let { rawCurrent ->
        runCatching { revisionHeader(rawCurrent) }.getOrNull()
    }
    val inputCurrent = currentRaw?.let { rawCurrent ->
        runCatching { fitFullRevision(rawCurrent, nodeId, sourcePairs) }.getOrNull()
    }
    val revisionsToInspect = revisionsRaw.take(MAX_DOCUMENT_INPUT_REVISIONS)
    val pendingToInspect = pendingRaw.take(MAX_DOCUMENT_INPUT_REVISIONS)

    requireUniqueRawRevisionIds(revisionsToInspect, "Historical revisions")
    requireUniqueRawRevisionIds(pendingToInspect, "Pending revisions")

    val revisionHeaders = revisionsToInspect.mapNotNull { item ->
        runCatching {
            val revision = item as? JsonObject
                ?: throw IllegalArgumentException("A historical revision must be an object")
            revisionHeader(revision)
        }.getOrNull()
    }
    val pendingHeaders = pendingToInspect.mapNotNull { item ->
        runCatching {
            val revision = item as? JsonObject
                ?: throw IllegalArgumentException("A pending revision must be an object")
            revisionHeader(revision)
        }.getOrNull()
    }.sortedByDescending(DocumentRevisionHeader::sortTime)
    requireDistinctRevisionHeaders(revisionHeaders, "Historical revisions")
    requireDistinctRevisionHeaders(pendingHeaders, "Pending revisions")
    require(pendingHeaders.all { header -> header.nodeId == nodeId }) {
        "A pending document revision belongs to a different node"
    }
    requireConsistentRevisionDuplicates(
        listOfNotNull(currentHeader) + revisionHeaders + pendingHeaders,
    )

    val selectedProposedCurrent = inputCurrent?.takeIf { revision ->
        revision.isCurrent && revision.reviewState == CatalogueDocumentReviewState.Proposed
    }
    val deduplicatedHistoryHeaders = revisionHeaders.filterNot { header ->
        header.id == inputCurrent?.id || header.id == currentHeader?.id ||
            pendingHeaders.any { pending -> pending.id == header.id }
    }
    val historyParsed = deduplicatedHistoryHeaders.mapNotNull { header ->
        runCatching {
            normalizeRevision(
                header.raw,
                nodeId,
                bodyBudgetBytes = 0,
                forceSummary = true,
                sourcePairs = sourcePairs,
            )
        }.getOrNull()
    }.sortedByDescending { revision -> OffsetDateTime.parse(revision.createdAt) }
    val historyWasDropped = revisionsRaw.size > revisionsToInspect.size ||
        revisionHeaders.size != revisionsToInspect.size ||
        historyParsed.size != deduplicatedHistoryHeaders.size ||
        historyParsed.size > MAX_CACHED_DOCUMENT_REVISIONS
    // Pandary keeps the former current revision flagged current after the record's
    // sources change or it is archived, while it reports no current revision. Without a
    // current, that row is history; it must not take the whole document down with it.
    val history = historyParsed.take(MAX_CACHED_DOCUMENT_REVISIONS).map { revision ->
        if (revision.isCurrent) revision.copy(isCurrent = false) else revision
    }

    val pendingWasDropped = pendingRaw.size > pendingToInspect.size ||
        pendingHeaders.size != pendingToInspect.size ||
        pendingHeaders.size > MAX_CACHED_DOCUMENT_REVISIONS
    val retainedPendingHeaders = pendingHeaders.take(MAX_CACHED_DOCUMENT_REVISIONS)
    val bodyBearingPending = retainedPendingHeaders.firstOrNull { header ->
        header.raw.boolean("body_available") != false
    }
    val pending = retainedPendingHeaders.mapNotNull { header ->
        val rawRevision = header.raw
        runCatching {
            when {
                selectedProposedCurrent?.id == header.id -> selectedProposedCurrent

                bodyBearingPending?.id == header.id ->
                    fitFullRevision(rawRevision, nodeId, sourcePairs)

                else -> normalizeRevision(
                    rawRevision,
                    nodeId,
                    bodyBudgetBytes = 0,
                    forceSummary = true,
                    sourcePairs = sourcePairs,
                )
            }
        }.getOrNull()
    }
    require(pending.size == retainedPendingHeaders.size) {
        "A pending document revision is malformed"
    }
    require(pending.all { it.reviewState == CatalogueDocumentReviewState.Proposed }) {
        "Pending document revisions must be proposed"
    }
    require(pending.map(CatalogueDocumentRevision::id).distinct().size == pending.size) {
        "Pending document revision identity is repeated"
    }
    val retainedPendingIds = pendingHeaders.mapTo(mutableSetOf(), DocumentRevisionHeader::id)
    require(history.none { historical -> historical.id in retainedPendingIds }) {
        "A pending document revision cannot be historical"
    }
    require(inputCurrent == null || history.none { it.id == inputCurrent.id }) {
        "The current document revision cannot also be historical"
    }
    require(
        inputCurrent == null ||
            inputCurrent.reviewState == CatalogueDocumentReviewState.Proposed ||
            pending.none { it.id == inputCurrent.id },
    ) {
        "An accepted current document revision cannot also be pending"
    }

    val pendingById = pending.associateBy(CatalogueDocumentRevision::id)
    val current = when {
        inputCurrent != null &&
            inputCurrent.isCurrent &&
            inputCurrent.reviewState in setOf(
                CatalogueDocumentReviewState.Accepted,
                CatalogueDocumentReviewState.Edited,
            ) -> inputCurrent

        else -> {
            val proposedCurrent = pending.filter { revision ->
                revision.reviewState == CatalogueDocumentReviewState.Proposed &&
                    revision.isCurrent
            }
            when {
                proposedCurrent.size == 1 -> proposedCurrent.single()

                proposedCurrent.size > 1 -> null

                inputCurrent?.reviewState == CatalogueDocumentReviewState.Proposed &&
                    inputCurrent.isCurrent -> pendingById[inputCurrent.id] ?: inputCurrent

                else -> null
            }
        }
    }

    val cachePartial = current?.isPartial == true || root.boolean("cache_partial") == true
    val historyIsPartial = historyWasDropped || pendingWasDropped ||
        root.boolean("history_is_partial") == true
    val document = CatalogueDocument(
        current = current,
        revisions = history,
        pendingRevisions = pending,
        cachePartial = cachePartial,
        historyIsPartial = historyIsPartial,
        searchTextIsPartial = false,
    )
    val search = documentSearchProjection(document)
    return ProjectedDocument(
        document = document.copy(searchTextIsPartial = search.isPartial),
        search = search,
    )
}

private data class DocumentRevisionHeader(
    val id: String,
    val nodeId: String,
    val sourceDigest: String,
    val reviewState: CatalogueDocumentReviewState,
    val sortTime: OffsetDateTime,
    val raw: JsonObject,
)

private fun revisionHeader(raw: JsonObject): DocumentRevisionHeader {
    val revisionNodeId = canonicalDocumentUuid(raw.requiredString("node_id"), "revision node")
    val sourceDigest = raw.requiredString("source_digest")
    require(sourceDigest.isNotBlank() && sourceDigest.length <= 128) {
        "Document source digest is invalid"
    }
    raw.requiredBoolean("is_current")
    return DocumentRevisionHeader(
        id = canonicalDocumentUuid(raw.requiredString("id"), "revision"),
        nodeId = revisionNodeId,
        sourceDigest = sourceDigest,
        reviewState = documentReviewState(raw.requiredString("review_state")),
        sortTime = OffsetDateTime.parse(raw.requiredOffsetTimestamp("created_at")),
        raw = raw,
    )
}

private fun requireUniqueRawRevisionIds(raw: List<JsonElement>, label: String) {
    val ids = raw.mapNotNull { item ->
        val rawId = (item as? JsonObject)?.get("id")
            ?.let { element ->
                runCatching { element.requiredStringValue("revision id") }.getOrNull()
            }
            ?: return@mapNotNull null
        runCatching { canonicalDocumentUuid(rawId, "revision") }.getOrNull()
    }
    require(ids.distinct().size == ids.size) { "$label repeat a revision identity" }
}

private fun requireDistinctRevisionHeaders(
    revisions: List<DocumentRevisionHeader>,
    label: String,
) {
    require(revisions.map(DocumentRevisionHeader::id).distinct().size == revisions.size) {
        "$label repeat a revision identity"
    }
}

private fun requireConsistentRevisionDuplicates(revisions: List<DocumentRevisionHeader>) {
    revisions.groupBy(DocumentRevisionHeader::id).values.forEach { duplicates ->
        val first = duplicates.first()
        require(
            duplicates.all { duplicate ->
                duplicate.nodeId == first.nodeId &&
                    duplicate.sourceDigest == first.sourceDigest &&
                    duplicate.reviewState == first.reviewState
            },
        ) {
            "Duplicate document revision headers conflict"
        }
    }
}

private fun documentReviewState(value: String): CatalogueDocumentReviewState = when (value) {
    "proposed" -> CatalogueDocumentReviewState.Proposed
    "accepted" -> CatalogueDocumentReviewState.Accepted
    "edited" -> CatalogueDocumentReviewState.Edited
    "rejected" -> CatalogueDocumentReviewState.Rejected
    "superseded" -> CatalogueDocumentReviewState.Superseded
    else -> throw IllegalArgumentException("Document review state is unsupported")
}

private fun fitFullRevision(
    raw: JsonObject,
    nodeId: String,
    sourcePairs: Set<Pair<String, String>>?,
): CatalogueDocumentRevision {
    require(raw.boolean("body_available") != false) {
        "The selected document revision has no cached body"
    }
    var bodyBudget = MAX_DOCUMENT_BODY_BYTES
    repeat(9) {
        val normalized = normalizeRevision(
            raw,
            nodeId,
            bodyBudget,
            forceSummary = false,
            sourcePairs = sourcePairs,
        )
        if (normalized.toCacheJson(summary = false).serializedByteSize() <=
            MAX_DOCUMENT_REVISION_CACHE_BYTES
        ) {
            return normalized
        }
        bodyBudget /= 2
    }
    return normalizeRevision(
        raw,
        nodeId,
        bodyBudgetBytes = 0,
        forceSummary = true,
        sourcePairs = sourcePairs,
    )
}

private fun normalizeRevision(
    raw: JsonObject,
    expectedNodeId: String,
    bodyBudgetBytes: Int,
    forceSummary: Boolean,
    sourcePairs: Set<Pair<String, String>>?,
): CatalogueDocumentRevision {
    val id = canonicalDocumentUuid(raw.requiredString("id"), "revision")
    val nodeId = canonicalDocumentUuid(raw.requiredString("node_id"), "revision node")
    require(nodeId == expectedNodeId) { "Document revision belongs to a different node" }
    val supersedesId = raw.requiredNullableUuid("supersedes_id", "superseded revision")
    val stageRunId = raw.requiredNullableUuid("stage_run_id", "stage run")
    val sourceKind = when (raw.requiredString("source_kind")) {
        "model" -> CatalogueDocumentSourceKind.Model
        "user" -> CatalogueDocumentSourceKind.User
        else -> throw IllegalArgumentException("Document source kind is unsupported")
    }
    val reviewState = documentReviewState(raw.requiredString("review_state"))
    val isCurrent = raw.requiredBoolean("is_current")
    require(
        !isCurrent || reviewState in setOf(
            CatalogueDocumentReviewState.Proposed,
            CatalogueDocumentReviewState.Accepted,
            CatalogueDocumentReviewState.Edited,
        ),
    ) {
        "Rejected or superseded document revisions cannot be current"
    }
    val completeness = when (raw.requiredString("completeness")) {
        "complete" -> CatalogueDocumentCompleteness.Complete
        "partial" -> CatalogueDocumentCompleteness.Partial
        else -> throw IllegalArgumentException("Document completeness is unsupported")
    }
    val createdAt = raw.requiredOffsetTimestamp("created_at")
    val sourceDigest = raw.requiredString("source_digest").also { value ->
        require(value.isNotBlank() && value.length <= 128) { "Document source digest is invalid" }
    }
    val bodyAvailable = raw.boolean("body_available") != false
    val incomingPartial = raw.boolean("cache_partial") == true
    if (forceSummary || !bodyAvailable) {
        val summaryPageCount = raw.optionalInt("page_count")
            ?: (raw["pages"] as? JsonArray)?.size
            ?: 0
        require(summaryPageCount >= 0) { "Document page count is invalid" }
        return CatalogueDocumentRevision(
            id = id,
            nodeId = nodeId,
            supersedesId = supersedesId,
            stageRunId = stageRunId,
            sourceKind = sourceKind,
            reviewState = reviewState,
            isCurrent = isCurrent,
            completeness = completeness,
            createdAt = createdAt,
            sourceDigest = sourceDigest,
            recipe = null,
            sourceManifest = emptyList(),
            metadata = emptyMap(),
            pages = emptyList(),
            pageCount = summaryPageCount,
            plainText = "",
            isPartial =
                incomingPartial || summaryPageCount > 0 ||
                    raw["body_available"] == JsonPrimitive(false),
        )
    }

    val rawSources = raw["source_manifest"] as? JsonArray
        ?: throw IllegalArgumentException("Document source manifest must be a list")
    val rawPages = raw["pages"] as? JsonArray
        ?: throw IllegalArgumentException("Document pages must be a list")
    require(
        rawSources.size <= MAX_DOCUMENT_INPUT_PAGES && rawPages.size <= MAX_DOCUMENT_INPUT_PAGES,
    ) {
        "Document page manifest is too large to inspect safely"
    }
    val parsedSources = rawSources.map { rawSource ->
        parseSource(
            rawSource as? JsonObject
                ?: throw IllegalArgumentException("A document source is not an object"),
        )
    }
    if (sourcePairs != null) {
        require(
            parsedSources.all { source ->
                (source.observationId to source.mediaAssetId) in sourcePairs
            },
        ) {
            "A document source is outside this node's observation media"
        }
    }
    require(
        parsedSources.map(CatalogueDocumentSource::pageId).distinct().size == parsedSources.size,
    ) {
        "Document source page identity is repeated"
    }
    require(
        parsedSources.map(CatalogueDocumentSource::position).distinct().size == parsedSources.size,
    ) {
        "Document source position is repeated"
    }
    val sourceByPageId = parsedSources.associateBy(CatalogueDocumentSource::pageId)
    val parsedPages = rawPages.map { rawPage ->
        parsePage(
            rawPage as? JsonObject
                ?: throw IllegalArgumentException("A document page is not an object"),
        )
    }
    require(parsedPages.map(RawDocumentPage::pageId).distinct().size == parsedPages.size) {
        "Document page identity is repeated"
    }
    require(parsedPages.all { page -> page.pageId in sourceByPageId }) {
        "A document page is outside the source manifest"
    }
    val pageCount = raw.optionalInt("page_count")
        ?: maxOf(rawPages.size, rawSources.size)
    require(pageCount >= maxOf(rawPages.size, rawSources.size)) {
        "Document page count is smaller than its page data"
    }

    val orderedPages = parsedPages.sortedBy { page ->
        requireNotNull(sourceByPageId[page.pageId]).position
    }
    val selectedPagesRaw = if (orderedPages.size <= MAX_CACHED_DOCUMENT_PAGES) {
        orderedPages
    } else {
        (orderedPages.take(MAX_CACHED_DOCUMENT_PAGES - 1) + orderedPages.last())
            .sortedBy { page -> requireNotNull(sourceByPageId[page.pageId]).position }
    }
    val orderedPageIds = selectedPagesRaw.map(RawDocumentPage::pageId)
    val selectedPageIdSet = orderedPageIds.toSet()
    val sources = parsedSources
        .filter { source -> source.pageId in selectedPageIdSet }
        .sortedBy(CatalogueDocumentSource::position)
    var partial = incomingPartial || pageCount > rawPages.size ||
        rawSources.size > MAX_CACHED_DOCUMENT_PAGES ||
        rawPages.size > MAX_CACHED_DOCUMENT_PAGES ||
        parsedPages.any(RawDocumentPage::isPartial) ||
        rawSources.any { rawSource ->
            (rawSource as? JsonObject)?.get("render_recipe")?.serializedByteSize()
                ?.let { size -> size > MAX_DOCUMENT_RENDER_RECIPE_BYTES } == true
        }
    var metadataBytes = 0
    val metadataObject = raw["metadata"] as? JsonObject
        ?: throw IllegalArgumentException("Document metadata must be an object")
    val metadata = linkedMapOf<String, CatalogueDocumentMetadataValue>()
    metadataObject.entries.take(MAX_DOCUMENT_METADATA_ENTRIES).forEach { (key, rawValue) ->
        if (key.isBlank() || key.length > 160) {
            partial = true
            return@forEach
        }
        val valueObject = rawValue as? JsonObject
        val value = valueObject?.get("value")
        val sourcePageIdsRaw = valueObject?.get("source_page_ids") as? JsonArray
        if (valueObject == null || value == null || sourcePageIdsRaw == null) {
            partial = true
            return@forEach
        }
        if (sourcePageIdsRaw.size > MAX_DOCUMENT_INPUT_PAGES) {
            partial = true
            return@forEach
        }
        val metadataText = (value as? JsonPrimitive)
            ?.takeIf(JsonPrimitive::isString)
            ?.contentOrNull
        if (metadataText == null || metadataText.length > MAX_DOCUMENT_METADATA_VALUE_CHARS) {
            partial = true
            return@forEach
        }
        val valueSize = JsonPrimitive(metadataText).serializedByteSize()
        if (valueSize > MAX_DOCUMENT_METADATA_VALUE_BYTES ||
            metadataBytes + valueSize > MAX_DOCUMENT_METADATA_TOTAL_BYTES
        ) {
            partial = true
            return@forEach
        }
        val sourcePageIds = sourcePageIdsRaw.map { id ->
            val pageId = id.requiredStringValue("metadata source page")
            canonicalDocumentUuid(pageId, "metadata source page")
        }
        if (sourcePageIds.isEmpty()) {
            partial = true
            return@forEach
        }
        require(sourcePageIds.distinct().size == sourcePageIds.size) {
            "Metadata source page identity is repeated"
        }
        require(sourcePageIds.all { pageId -> pageId in sourceByPageId }) {
            "Metadata references a page outside the document manifest"
        }
        val keptSourceIds = sourcePageIds.filter(selectedPageIdSet::contains)
        if (keptSourceIds.size != sourcePageIds.size) partial = true
        if (keptSourceIds.isEmpty() && sourcePageIds.isNotEmpty()) {
            partial = true
            return@forEach
        }
        metadata[key] = CatalogueDocumentMetadataValue(metadataText, keptSourceIds)
        metadataBytes += valueSize
    }
    if (metadataObject.size > MAX_DOCUMENT_METADATA_ENTRIES) partial = true

    val recipe = raw["recipe"]?.takeUnless { it is JsonNull }?.let { recipeValue ->
        if (recipeValue.serializedByteSize() <= MAX_DOCUMENT_RECIPE_BYTES) {
            recipeValue
        } else {
            partial = true
            null
        }
    }
    val parsedText = raw.requiredString("plain_text")
    val bodyBudget = bodyBudgetBytes.coerceIn(0, MAX_DOCUMENT_BODY_BYTES)
    val plainTextReserve = if (selectedPagesRaw.isEmpty()) {
        bodyBudget
    } else {
        minOf(64 * 1024, bodyBudget / 8)
    }
    val perPageBudget = if (selectedPagesRaw.isEmpty()) {
        0
    } else {
        (bodyBudget - plainTextReserve) / selectedPagesRaw.size
    }
    var bodyBytesUsed = 0
    val pages = selectedPagesRaw.map { page ->
        val pageBudget = perPageBudget
        val pageTextBudget = pageBudget / 3
        val pageText = page.plainText?.takeUtf8Bytes(pageTextBudget)
        var pageBytes = pageText.utf8Size()
        val htmlBudget = minOf(
            MAX_DOCUMENT_PAGE_HTML_CHARS,
            (pageBudget - pageBytes).coerceAtLeast(0),
        )
        val html = page.html
            ?.take(MAX_DOCUMENT_PAGE_HTML_CHARS)
            ?.takeUtf8Bytes(htmlBudget)
        pageBytes += html.utf8Size()
        val markdown = page.markdown?.takeUtf8Bytes((pageBudget - pageBytes).coerceAtLeast(0))
        pageBytes += markdown.utf8Size()
        // Reclaim unused page budget for text so each retained page keeps readable words.
        val remainingPageText = page.plainText?.dropUtf8Bytes(pageText.utf8Size())
        val extraText = remainingPageText?.takeUtf8Bytes((pageBudget - pageBytes).coerceAtLeast(0))
        val combinedPageText = listOfNotNull(pageText, extraText).joinToString(separator = "")
        pageBytes += extraText.utf8Size()
        val pageWasTruncated = page.isPartial ||
            combinedPageText.utf8Size() < page.plainText.utf8Size() ||
            html.utf8Size() < (page.html?.take(MAX_DOCUMENT_PAGE_HTML_CHARS)?.utf8Size() ?: 0) ||
            markdown.utf8Size() < page.markdown.utf8Size()
        bodyBytesUsed += pageBytes
        CatalogueDocumentPage(
            pageId = page.pageId,
            status = page.status,
            html = html,
            markdown = markdown,
            plainText = combinedPageText.takeIf(String::isNotEmpty),
            uncertainties = page.uncertainties,
            isPartial = pageWasTruncated,
        ).also { if (pageWasTruncated) partial = true }
    }
    val plainText = parsedText.takeUtf8Bytes((plainTextReserve).coerceAtLeast(0))
    if (plainText.utf8Size() < parsedText.utf8Size()) partial = true
    if (bodyBytesUsed + plainText.utf8Size() > bodyBudget) {
        // Defensive invariant: the per-page quotas and flat-text reserve must fit the budget.
        throw IllegalArgumentException("Document body exceeded its cache budget")
    }
    if (sources.size != parsedSources.size) partial = true
    return CatalogueDocumentRevision(
        id = id,
        nodeId = nodeId,
        supersedesId = supersedesId,
        stageRunId = stageRunId,
        sourceKind = sourceKind,
        reviewState = reviewState,
        isCurrent = isCurrent,
        completeness = completeness,
        createdAt = createdAt,
        sourceDigest = sourceDigest,
        recipe = recipe,
        sourceManifest = sources,
        metadata = metadata,
        pages = pages,
        pageCount = pageCount,
        plainText = plainText,
        isPartial = partial,
    )
}

private data class RawDocumentPage(
    val pageId: String,
    val status: CatalogueDocumentPageStatus,
    val html: String?,
    val markdown: String?,
    val plainText: String?,
    val uncertainties: List<String>,
    val isPartial: Boolean,
)

private fun parsePage(raw: JsonObject): RawDocumentPage {
    val pageId = canonicalDocumentUuid(raw.requiredString("page_id"), "page")
    val status = when (raw.requiredString("status")) {
        "readable" -> CatalogueDocumentPageStatus.Readable
        "blank" -> CatalogueDocumentPageStatus.Blank
        "unreadable" -> CatalogueDocumentPageStatus.Unreadable
        else -> throw IllegalArgumentException("Document page status is unsupported")
    }
    val rawUncertainties = raw["uncertainties"] as? JsonArray
        ?: throw IllegalArgumentException("Page uncertainties must be a list")
    val uncertainties = rawUncertainties.take(MAX_DOCUMENT_UNCERTAINTIES_PER_PAGE).map { value ->
        value.requiredStringValue("page uncertainty").take(MAX_DOCUMENT_UNCERTAINTY_CHARS)
    }.filter(String::isNotBlank)
    return RawDocumentPage(
        pageId = pageId,
        status = status,
        html = raw.nullableString("html"),
        markdown = raw.nullableString("markdown"),
        plainText = raw.nullableString("plain_text"),
        uncertainties = uncertainties,
        isPartial = raw.boolean("page_partial") == true ||
            rawUncertainties.size > MAX_DOCUMENT_UNCERTAINTIES_PER_PAGE ||
            rawUncertainties.any { value ->
                value.requiredStringValue("page uncertainty").length >
                    MAX_DOCUMENT_UNCERTAINTY_CHARS
            },
    )
}

private fun parseSource(raw: JsonObject): CatalogueDocumentSource {
    val pageId = canonicalDocumentUuid(raw.requiredString("page_id"), "source page")
    val observationId = canonicalDocumentUuid(
        raw.requiredString("observation_id"),
        "source observation",
    )
    val mediaAssetId = canonicalDocumentUuid(
        raw.requiredString("media_asset_id"),
        "source media",
    )
    val originalSha256 = raw.requiredSha256("original_sha256")
    val position = raw.requiredInt("position").also { value ->
        require(value >= 0) { "Document source position is invalid" }
    }
    val pdfPageNumber = raw.optionalInt("pdf_page_number")?.also { value ->
        require(value > 0) { "PDF page number is invalid" }
    }
    val imageSha256 = raw.optionalString("image_sha256")?.let(::canonicalSha256)
    val renderRecipe = raw["render_recipe"]?.takeUnless { it is JsonNull }?.let { value ->
        if (value.serializedByteSize() <= MAX_DOCUMENT_RENDER_RECIPE_BYTES) value else null
    }
    return CatalogueDocumentSource(
        pageId = pageId,
        observationId = observationId,
        mediaAssetId = mediaAssetId,
        originalSha256 = originalSha256,
        position = position,
        pdfPageNumber = pdfPageNumber,
        imageSha256 = imageSha256,
        renderRecipe = renderRecipe,
    )
}

private fun CatalogueDocument.toCacheJson(): JsonObject = buildJsonObject {
    val currentPendingIndex = current
        ?.takeIf { revision -> revision.reviewState == CatalogueDocumentReviewState.Proposed }
        ?.let { revision -> pendingRevisions.indexOfFirst { it.id == revision.id } }
        ?.takeIf { index -> index >= 0 }
    val fullPendingIndex = currentPendingIndex ?: 0
    val currentIsPending = currentPendingIndex != null
    put(
        "current",
        if (currentIsPending) {
            JsonNull
        } else {
            current?.toCacheJson(summary = false)
                ?: JsonNull
        },
    )
    put("revisions", JsonArray(revisions.map { it.toCacheJson(summary = true) }))
    put(
        "pending_revisions",
        JsonArray(
            pendingRevisions.mapIndexed { index, revision ->
                revision.toCacheJson(
                    summary = index != fullPendingIndex,
                )
            },
        ),
    )
    put("cache_partial", current?.isPartial == true)
    put("history_is_partial", historyIsPartial)
}

private fun CatalogueDocumentRevision.toCacheJson(summary: Boolean): JsonObject = buildJsonObject {
    put("id", id)
    put("node_id", nodeId)
    put("supersedes_id", supersedesId?.let(::JsonPrimitive) ?: JsonNull)
    put("stage_run_id", stageRunId?.let(::JsonPrimitive) ?: JsonNull)
    put("source_kind", if (sourceKind == CatalogueDocumentSourceKind.Model) "model" else "user")
    put("review_state", reviewState.wireValue())
    put("is_current", isCurrent)
    put(
        "completeness",
        if (completeness ==
            CatalogueDocumentCompleteness.Complete
        ) {
            "complete"
        } else {
            "partial"
        },
    )
    put("created_at", createdAt)
    put("source_digest", sourceDigest)
    put("recipe", if (summary) JsonNull else recipe ?: JsonNull)
    put(
        "source_manifest",
        if (summary) {
            JsonArray(
                emptyList(),
            )
        } else {
            JsonArray(sourceManifest.map(CatalogueDocumentSource::toJson))
        },
    )
    put(
        "metadata",
        if (summary) {
            JsonObject(emptyMap())
        } else {
            JsonObject(
                metadata.mapValues { (_, value) ->
                    value.toJson()
                },
            )
        },
    )
    put(
        "pages",
        if (summary) {
            JsonArray(
                emptyList(),
            )
        } else {
            JsonArray(pages.map(CatalogueDocumentPage::toJson))
        },
    )
    put("page_count", pageCount)
    put("plain_text", if (summary) "" else plainText)
    put("body_available", !summary)
    put("cache_partial", isPartial || summary)
}

private fun CatalogueDocumentSource.toJson(): JsonObject = buildJsonObject {
    put("page_id", pageId)
    put("observation_id", observationId)
    put("media_asset_id", mediaAssetId)
    put("original_sha256", originalSha256)
    put("position", position)
    put("pdf_page_number", pdfPageNumber?.let(::JsonPrimitive) ?: JsonNull)
    put("image_sha256", imageSha256?.let(::JsonPrimitive) ?: JsonNull)
    put("render_recipe", renderRecipe ?: JsonNull)
}

private fun CatalogueDocumentMetadataValue.toJson(): JsonObject = buildJsonObject {
    put("value", value)
    put("source_page_ids", JsonArray(sourcePageIds.map(::JsonPrimitive)))
}

private fun CatalogueDocumentPage.toJson(): JsonObject = buildJsonObject {
    put("page_id", pageId)
    put("status", status.wireValue())
    put("html", html?.let(::JsonPrimitive) ?: JsonNull)
    put("markdown", markdown?.let(::JsonPrimitive) ?: JsonNull)
    put("plain_text", plainText?.let(::JsonPrimitive) ?: JsonNull)
    put("uncertainties", JsonArray(uncertainties.map(::JsonPrimitive)))
    put("page_partial", isPartial)
}

private fun CatalogueDocumentReviewState.wireValue(): String = when (this) {
    CatalogueDocumentReviewState.Proposed -> "proposed"
    CatalogueDocumentReviewState.Accepted -> "accepted"
    CatalogueDocumentReviewState.Edited -> "edited"
    CatalogueDocumentReviewState.Rejected -> "rejected"
    CatalogueDocumentReviewState.Superseded -> "superseded"
}

private fun CatalogueDocumentPageStatus.wireValue(): String = when (this) {
    CatalogueDocumentPageStatus.Readable -> "readable"
    CatalogueDocumentPageStatus.Blank -> "blank"
    CatalogueDocumentPageStatus.Unreadable -> "unreadable"
}

private fun JsonObject.requiredString(key: String): String = get(key).requiredStringValue(key)

private fun JsonObject.string(key: String): String? =
    (get(key) as? JsonPrimitive)?.takeIf(JsonPrimitive::isString)?.contentOrNull

private fun JsonElement?.requiredStringValue(label: String): String {
    val primitive = this as? JsonPrimitive
        ?: throw IllegalArgumentException("$label must be text")
    require(primitive.isString) { "$label must be text" }
    return primitive.contentOrNull
        ?: throw IllegalArgumentException("$label must be text")
}

private fun JsonObject.requiredNullableUuid(key: String, label: String): String? {
    val raw = get(key) ?: throw IllegalArgumentException("$key is required")
    if (raw is JsonNull) return null
    return canonicalDocumentUuid(raw.requiredStringValue(key), label)
}

private fun JsonObject.requiredBoolean(key: String): Boolean =
    (get(key) as? JsonPrimitive)?.booleanOrNull
        ?: throw IllegalArgumentException("$key must be a boolean")

private fun JsonObject.boolean(key: String): Boolean? = (get(key) as? JsonPrimitive)?.booleanOrNull

private fun JsonObject.requiredInt(key: String): Int = (get(key) as? JsonPrimitive)
    ?.takeUnless(JsonPrimitive::isString)
    ?.intOrNull
    ?: throw IllegalArgumentException("$key must be an integer")

private fun JsonObject.optionalInt(key: String): Int? = when (val raw = get(key)) {
    null, JsonNull -> null

    else -> (raw as? JsonPrimitive)
        ?.takeUnless(JsonPrimitive::isString)
        ?.intOrNull
        ?: throw IllegalArgumentException("$key must be an integer or null")
}

private fun JsonObject.requiredOffsetTimestamp(key: String): String {
    val value = requiredString(key)
    OffsetDateTime.parse(value)
    return value
}

private fun JsonObject.nullableString(key: String): String? = when (val raw = get(key)) {
    null, JsonNull -> null
    else -> raw.requiredStringValue(key)
}

private fun JsonObject.optionalString(key: String): String? = when (val raw = get(key)) {
    null, JsonNull -> null
    else -> raw.requiredStringValue(key)
}

private fun JsonObject.requiredSha256(key: String): String = canonicalSha256(requiredString(key))

private fun canonicalSha256(value: String): String {
    require(value.matches(Regex("[0-9a-fA-F]{64}"))) { "A SHA-256 digest is invalid" }
    return value.lowercase()
}

private fun canonicalDocumentUuid(value: String, label: String): String {
    val canonical = runCatching { UUID.fromString(value).toString() }.getOrNull()
    require(canonical == value) { "The $label identity is not a canonical UUID" }
    return value
}

private fun JsonElement.serializedByteSize(): Int =
    toString().toByteArray(StandardCharsets.UTF_8).size

private fun String?.utf8Size(): Int = this?.toByteArray(StandardCharsets.UTF_8)?.size ?: 0

/** Returns a prefix at a Unicode code-point boundary whose UTF-8 encoding fits the cap. */
private fun String.takeUtf8Bytes(maxBytes: Int): String {
    if (maxBytes <= 0 || isEmpty()) return ""
    if (utf8Size() <= maxBytes) return this
    var index = 0
    var bytes = 0
    while (index < length) {
        val codePoint = codePointAt(index)
        val chars = Character.charCount(codePoint)
        val width = when {
            codePoint <= 0x7f -> 1
            codePoint <= 0x7ff -> 2
            codePoint <= 0xffff -> 3
            else -> 4
        }
        if (bytes + width > maxBytes) break
        bytes += width
        index += chars
    }
    return substring(0, index)
}

private fun String.dropUtf8Bytes(byteCount: Int): String {
    if (byteCount <= 0) return this
    var index = 0
    var bytes = 0
    while (index < length && bytes < byteCount) {
        val codePoint = codePointAt(index)
        bytes += when {
            codePoint <= 0x7f -> 1
            codePoint <= 0x7ff -> 2
            codePoint <= 0xffff -> 3
            else -> 4
        }
        index += Character.charCount(codePoint)
    }
    return substring(index.coerceAtMost(length))
}
