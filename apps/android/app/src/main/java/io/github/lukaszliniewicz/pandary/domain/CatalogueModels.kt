package io.github.lukaszliniewicz.pandary.domain

import io.github.lukaszliniewicz.pandary.text.kindName
import io.github.lukaszliniewicz.pandary.text.propertyName
import java.text.Normalizer
import java.util.Locale
import kotlinx.serialization.json.JsonElement

data class CatalogueFact(val key: String, val label: String, val value: String)

/** Unaccepted server/model output; never a canonical property or record title. */
data class CatalogueSuggestion(
    val key: String,
    val label: String,
    val value: String,
    val source: String?,
    val confidence: Double?,
    val reviewState: String?,
    /** Server proposal identity; null when the value cannot be decided from the phone. */
    val proposalId: String? = null,
    /** The review API subject: field, attribute, taxon, tag or book_binding. */
    val subjectType: String? = null,
)

/**
 * A category assignment projected from server metadata.  Accepted/edited active
 * assignments are current categories; archived and legacy assignments remain
 * visible as history. Proposed values are kept separate from canonical facts.
 */
data class CatalogueCategoryAssignment(
    val categoryId: String?,
    val stableKey: String?,
    val displayName: String,
    val fullPath: List<String>,
    val archivedAt: String? = null,
    val governanceState: String? = null,
    val origin: String? = null,
    val sourceKind: String? = null,
    val confidence: Double? = null,
    val reviewState: String? = null,
    val isCanonical: Boolean = false,
    val isHistorical: Boolean = false,
) {
    val pathLabel: String
        get() = fullPath.ifEmpty { listOf(displayName) }.joinToString(" › ")

    val isProposed: Boolean
        get() = !isCanonical && !isHistorical
}

/** A server-owned flat collection; membership is independent of physical place. */
data class CatalogueCollection(
    val id: String,
    val displayName: String,
    val revision: Int,
    val archivedAt: String? = null,
    val memberCount: Int = 0,
)

/** A small, validated view of a server-owned accepted-crop delivery status. */
enum class CatalogueCropDerivativeState {
    Pending,
    Ready,
    Fallback,
    Superseded,
}

/**
 * The full server payload remains in cached detail JSON. This UI model deliberately
 * keeps only the state and the ready-only current-cover truth Android can present.
 */
data class CatalogueCropDerivativeStatus(
    val state: CatalogueCropDerivativeState,
    val activeRepresentative: Boolean = false,
)

/**
 * Exact, bounded processing state embedded in the cached canonical detail.  A null
 * summary means the phone has an older/incomplete cached response, not that no run
 * exists; callers must refresh before offering Process.
 */
data class CatalogueProcessingSummary(
    val activeRun: CatalogueProcessingSummaryRun?,
    val latestRun: CatalogueProcessingSummaryRun?,
    /** Server says active work exists but this client cannot render its exact run. */
    val hasUnrepresentedActiveRun: Boolean = false,
)

data class CatalogueProcessingSummaryRun(
    val id: String,
    val observationId: String?,
    val state: String,
    val source: String?,
    val origin: String?,
    val requestedAt: String?,
    val startedAt: String?,
    val completedAt: String?,
    val updatedAt: String?,
    val retryAllowed: Boolean,
) {
    val isActive: Boolean get() = state in ACTIVE_PROCESSING_RUN_STATES
}

data class CatalogueLineageMember(
    val nodeId: String,
    val role: String,
    val title: String?,
    val quantity: Int?,
)

data class CatalogueLineageEvent(
    val id: String,
    val eventType: String,
    val occurredAt: String,
    val note: String?,
    val members: List<CatalogueLineageMember>,
    val memberCount: Int,
)

data class CatalogueEvidenceImage(
    val mediaId: String,
    val observationId: String,
    val mimeType: String,
    val role: String,
    val position: Int,
    /** Present only for this workspace's matching, Synced direct capture upload. */
    val localPath: String? = null,
    /** Stable local upload identity used to re-check an eventual crop in Room. */
    val localUploadId: String? = null,
    /** Exact server-acknowledged lower-case SHA-256; absent on older/unsafe rows. */
    val localSha256: String? = null,
    /** Exact server-acknowledged byte count; absent on older/unsafe rows. */
    val localByteSize: Long? = null,
)

/** Exact canonical audio identity from cached detail; a null path is never downloaded. */
data class CatalogueEvidenceAudio(
    val mediaId: String,
    val observationId: String,
    val mimeType: String,
    val role: String,
    val position: Int,
    val localPath: String?,
)

/** Bounded raw note evidence, kept separately from generated transcript output. */
data class CatalogueObservationNoteEvidence(val observationId: String?, val text: String)

enum class CatalogueTranscriptKind {
    Generated,
    UserCorrection,
    Other,
}

/**
 * A bounded, cached transcript history entry.  It carries the server's provenance
 * rather than flattening generated text into a user-authored observation note.
 */
data class CatalogueTranscriptEvidence(
    val id: String,
    val observationId: String?,
    val value: String,
    val sourceKind: String,
    val confidence: Double?,
    val reviewState: String?,
    val stageRunId: String?,
    val supersedesId: String?,
    val isCurrent: Boolean,
    val createdAt: String,
    val transcriptKind: CatalogueTranscriptKind,
)

enum class CatalogueDocumentSourceKind {
    Model,
    User,
}

enum class CatalogueDocumentReviewState {
    Proposed,
    Accepted,
    Edited,
    Rejected,
    Superseded,
}

enum class CatalogueDocumentCompleteness {
    Complete,
    Partial,
}

enum class CatalogueDocumentPageStatus {
    Readable,
    Blank,
    Unreadable,
}

data class CatalogueDocumentSource(
    val pageId: String,
    val observationId: String,
    val mediaAssetId: String,
    val originalSha256: String,
    val position: Int,
    val pdfPageNumber: Int?,
    val imageSha256: String?,
    val renderRecipe: JsonElement?,
)

data class CatalogueDocumentMetadataValue(val value: String, val sourcePageIds: List<String>)

data class CatalogueDocumentPage(
    val pageId: String,
    val status: CatalogueDocumentPageStatus,
    /** Untrusted source HTML. The renderer must keep WebView execution disabled. */
    val html: String?,
    val markdown: String?,
    val plainText: String?,
    val uncertainties: List<String>,
    val isPartial: Boolean = false,
)

data class CatalogueDocumentRevision(
    val id: String,
    val nodeId: String,
    val supersedesId: String?,
    val stageRunId: String?,
    val sourceKind: CatalogueDocumentSourceKind,
    val reviewState: CatalogueDocumentReviewState,
    val isCurrent: Boolean,
    val completeness: CatalogueDocumentCompleteness,
    val createdAt: String,
    val sourceDigest: String,
    val recipe: JsonElement?,
    val sourceManifest: List<CatalogueDocumentSource>,
    val metadata: Map<String, CatalogueDocumentMetadataValue>,
    val pages: List<CatalogueDocumentPage>,
    /** Server page count can exceed the body subset retained for offline reading. */
    val pageCount: Int,
    val plainText: String,
    /** True when page/content limits or a history summary omit source body. */
    val isPartial: Boolean = false,
)

data class CatalogueDocument(
    /** Accepted/edited revision, or the sole current proposal when none is accepted. */
    val current: CatalogueDocumentRevision?,
    val revisions: List<CatalogueDocumentRevision>,
    val pendingRevisions: List<CatalogueDocumentRevision>,
    /** True when the selected revision's offline body was clipped. */
    val cachePartial: Boolean,
    /** True when bounded history omits one or more server revisions. */
    val historyIsPartial: Boolean,
    /** True when local Find indexed only a prefix of the selected document text. */
    val searchTextIsPartial: Boolean,
)

data class SyncedCatalogueNode(
    val id: String,
    val parentId: String?,
    val kindKey: String,
    val kindLabel: String,
    /** The accepted name; null while the record has none. */
    val title: String?,
    val description: String?,
    val recordState: String,
    val version: Int,
    val locationBreadcrumb: String,
    val quantity: Int?,
    /** True only when quantity came from the server's accepted canonical fact. */
    val quantityIsCanonical: Boolean = false,
    val representativeMediaId: String?,
    val representativeMediaUrl: String?,
    val localRepresentativePath: String?,
    val labels: List<String>,
    val tags: List<String>,
    val facts: List<CatalogueFact>,
    val suggestions: List<CatalogueSuggestion> = emptyList(),
    /** Current canonical values only; the complete source stays in cached RemoteNodeDetail JSON. */
    val attributeValues: List<CatalogueAttributeValue> = emptyList(),
    val searchTerms: List<String>,
    val updatedAt: Long,
    val archivedAt: Long?,
    val deletedAt: Long?,
    val isStructural: Boolean = false,
    /** ADR 0020 capability: this record can receive other records, whatever its kind. */
    val isContainer: Boolean = false,
    /** Fitted in the record it is inside, rather than kept in it. */
    val isPart: Boolean = false,
    /** Where a part goes when it is taken out. */
    val keptBeforeId: String? = null,
    /** What became of an archived record, if somebody said so. */
    val leftAs: LeftAs? = null,
    /** Server-assigned human-facing code; null when the record has no current code. */
    val code: String? = null,
    /** Replaced or cleared codes newest first; they still resolve to this record. */
    val formerCodes: List<String> = emptyList(),
    val hasValidCachedDetail: Boolean = false,
    /** Bounded preview text from cached canonical observations; never model output. */
    val canonicalObservationNotes: List<String> = emptyList(),
    /** Bounded raw notes with their canonical observation link where the ID is valid. */
    val canonicalObservationEvidence: List<CatalogueObservationNoteEvidence> = emptyList(),
    /** Number of nonblank canonical notes in the authoritative cached detail. */
    val canonicalObservationNoteCount: Int = canonicalObservationNotes.size,
    /** True when this lightweight projection omits notes or retains only a prefix. */
    val canonicalObservationNotesArePartial: Boolean = false,
    /** Exact cached canonical observation UUIDs; never inferred from malformed JSON. */
    val processingObservationIds: List<String> = emptyList(),
    /** Bounded presentation derived from the complete cached lineage JSON. */
    val lineageEvents: List<CatalogueLineageEvent> = emptyList(),
    val lineageEventCount: Int = lineageEvents.size,
    /** Exact available image identities from cached canonical observations. */
    val evidenceImages: List<CatalogueEvidenceImage> = emptyList(),
    val evidenceImageCount: Int = evidenceImages.size,
    /** Exact available audio identities from cached canonical observations. */
    val evidenceAudio: List<CatalogueEvidenceAudio> = emptyList(),
    val evidenceAudioCount: Int = evidenceAudio.size,
    /** Bounded generated/corrected transcript evidence from cached detail. */
    val transcriptHistory: List<CatalogueTranscriptEvidence> = emptyList(),
    /** Server-reported total, never reduced to the bounded mobile preview. */
    val transcriptHistoryCount: Int = transcriptHistory.size,
    /** Exact server response truth: the cached history response omitted older entries. */
    val transcriptHistoryTruncated: Boolean = false,
    /** This phone omitted malformed or over-cap entries from the rendered preview. */
    val transcriptHistoryIsPartial: Boolean = false,
    /** Manual or automatic according to the cached server detail. */
    val representativeMediaSource: String? = null,
    /** Present only when the complete cached server crop status validates strictly. */
    val cropDerivativeStatus: CatalogueCropDerivativeStatus? = null,
    /** Null means legacy/unknown cached readiness and is deliberately fail-closed. */
    val processingSummary: CatalogueProcessingSummary? = null,
    /** Server-owned category assignment/history projection. */
    val categories: List<CatalogueCategoryAssignment> = emptyList(),
    /** Bounded cached server document. Local capture drafts remain separate. */
    val document: CatalogueDocument? = null,
    /** Accepted server memberships, never optimistic local selections. */
    val collections: List<CatalogueCollection> = emptyList(),
    /** Desired offline set, shown separately until acknowledged by the server. */
    val pendingCollectionIds: Set<String> = emptySet(),
    /** Pending/Conflict is local delivery state, never an accepted server value. */
    val pendingCollectionState: String? = null,
    val collectionMembershipVersion: Int = 0,
    /**
     * The server's current unreviewed title proposal, used only while the record has no
     * accepted name. The web catalogue shows the same name.
     */
    val suggestedTitle: String? = null,
) {
    val isArchived: Boolean
        get() = !isDeleted &&
            (archivedAt != null || recordState.lowercase(Locale.ROOT) == "archived")

    val isDeleted: Boolean
        get() = deletedAt != null ||
            recordState.lowercase(Locale.ROOT) in setOf("deleted", "missing")

    val isVisible: Boolean
        get() = !isDeleted && !isArchived

    /** Where the visible name comes from: the accepted name first, then a suggestion. */
    val titleSource: CatalogueTitleSource
        get() = when {
            !title.isNullOrBlank() -> CatalogueTitleSource.Accepted
            !suggestedTitle.isNullOrBlank() -> CatalogueTitleSource.Suggested
            else -> CatalogueTitleSource.Placeholder
        }

    /** The name people see, or null when there is neither an accepted nor a suggested one. */
    val displayTitle: String?
        get() = title?.trim()?.takeIf(String::isNotEmpty)
            ?: suggestedTitle?.trim()?.takeIf(String::isNotEmpty)
}

/** Whether a record's visible name is accepted, still a suggestion, or a stand-in. */
enum class CatalogueTitleSource {
    Accepted,
    Suggested,

    /** "Untitled item": there is no name to show, so it must never prefill an edit. */
    Placeholder,
}

enum class CatalogueEntrySource {
    Canonical,
    Local,
}

enum class CatalogueScope {
    Everything,
    Items,
    Places,
    Photos,
    Notes,
    Unsent,
    Archived,
}

data class CatalogueEntry(
    val id: String,
    val source: CatalogueEntrySource,
    val title: String,
    val kindKey: String,
    val kindLabel: String,
    val state: RecordState,
    val locationBreadcrumb: String,
    val description: String?,
    val localNote: String?,
    val quantity: Int?,
    /** True only for an accepted cached canonical quantity that can be split safely. */
    val quantityIsCanonical: Boolean = false,
    val localPhotoPath: String?,
    val representativeMediaId: String?,
    val representativeMediaUrl: String?,
    val audioPath: String?,
    val labels: List<String>,
    val tags: List<String>,
    val facts: List<CatalogueFact>,
    val suggestions: List<CatalogueSuggestion> = emptyList(),
    val attributeValues: List<CatalogueAttributeValue> = emptyList(),
    val searchTerms: List<String>,
    val sortTimestamp: Long,
    /** Exact cached canonical version; absent for local and remote-only search rows. */
    val version: Int? = null,
    val score: Double? = null,
    val matchReasons: List<String> = emptyList(),
    val isStructural: Boolean = false,
    /** ADR 0020 capability: this record can receive other records, whatever its kind. */
    val isContainer: Boolean = false,
    /** Fitted in the record it is inside, rather than kept in it. */
    val isPart: Boolean = false,
    /** Where a part goes when it is taken out. */
    val keptBeforeId: String? = null,
    /** What became of an archived record, if somebody said so. */
    val leftAs: LeftAs? = null,
    /** Server-assigned human-facing code; null when the record has no current code. */
    val code: String? = null,
    /** Replaced or cleared codes newest first; they still resolve to this record. */
    val formerCodes: List<String> = emptyList(),
    val isArchived: Boolean = false,
    val isDeleted: Boolean = false,
    // A server-search row can be canonical without being cached locally.  Retaining
    // this provenance lets restored Find results distinguish that remote-only case
    // from a cached canonical node that has since become a deleted tombstone.
    val isCachedCanonical: Boolean = false,
    /** True only when cached RemoteNodeDetail decodes and matches the stored identity/version. */
    val hasValidCachedDetail: Boolean = false,
    /** Bounded note text retained from the cached canonical observation detail. */
    val canonicalObservationNotes: List<String> = emptyList(),
    /** Bounded raw notes with their canonical observation link where the ID is valid. */
    val canonicalObservationEvidence: List<CatalogueObservationNoteEvidence> = emptyList(),
    /** Number of nonblank canonical notes in the authoritative cached detail. */
    val canonicalObservationNoteCount: Int = canonicalObservationNotes.size,
    /** True when this lightweight projection omits notes or retains only a prefix. */
    val canonicalObservationNotesArePartial: Boolean = false,
    /** Exact cached canonical observation UUIDs available as Process sources. */
    val processingObservationIds: List<String> = emptyList(),
    /** Exact cached canonical parent; absent for a root record or remote-only search row. */
    val parentId: String? = null,
    /** Bounded cached split/merge history; remote-only search rows cannot invent it. */
    val lineageEvents: List<CatalogueLineageEvent> = emptyList(),
    val lineageEventCount: Int = lineageEvents.size,
    /** Bounded exact cached image evidence; remote-only search rows cannot invent it. */
    val evidenceImages: List<CatalogueEvidenceImage> = emptyList(),
    val evidenceImageCount: Int = evidenceImages.size,
    /** Bounded exact cached audio evidence; remote-only search rows cannot invent it. */
    val evidenceAudio: List<CatalogueEvidenceAudio> = emptyList(),
    val evidenceAudioCount: Int = evidenceAudio.size,
    /** Bounded cached transcript evidence; remote-only search rows cannot invent it. */
    val transcriptHistory: List<CatalogueTranscriptEvidence> = emptyList(),
    val transcriptHistoryCount: Int = transcriptHistory.size,
    val transcriptHistoryTruncated: Boolean = false,
    val transcriptHistoryIsPartial: Boolean = false,
    val representativeMediaSource: String? = null,
    /** Present only when the complete cached server crop status validates strictly. */
    val cropDerivativeStatus: CatalogueCropDerivativeStatus? = null,
    /** Null means legacy/unknown cached readiness and is deliberately fail-closed. */
    val processingSummary: CatalogueProcessingSummary? = null,
    /** Server-owned category assignment/history projection. */
    val categories: List<CatalogueCategoryAssignment> = emptyList(),
    /** Accepted server memberships, never optimistic local selections. */
    val collections: List<CatalogueCollection> = emptyList(),
    /** Desired offline set, shown separately until acknowledged by the server. */
    val pendingCollectionIds: Set<String> = emptySet(),
    val pendingCollectionState: String? = null,
    val collectionMembershipVersion: Int = 0,
    /** Local capture photo sources kept separate from server-owned evidence metadata. */
    val localCapturePhotoSources: List<CapturePhotoPreviewSource> = emptyList(),
    /** Present only for a cached canonical node; local and remote-only rows omit it. */
    val document: CatalogueDocument? = null,
    val titleSource: CatalogueTitleSource = CatalogueTitleSource.Accepted,
) {
    val hasPhoto: Boolean
        get() = localPhotoPath != null || representativeMediaId != null

    val isItem: Boolean
        get() = !isStructural
}

fun mergeCatalogueEntries(
    captures: List<CaptureRecord>,
    syncedNodes: List<SyncedCatalogueNode>,
    archivedOnly: Boolean = false,
): List<CatalogueEntry> {
    // Drafts deliberately retain their files for crash-safe cleanup/recovery, but are
    // not catalogue records and must not affect regular search or last-capture views.
    val capturesById = captures
        .asSequence()
        .filter {
            it.persistenceState == CapturePersistenceState.Finalized &&
                it.targetNodeId == null
        }
        .associateBy(CaptureRecord::id)
        .toMutableMap()
    val entries = syncedNodes
        .asSequence()
        .filter { node -> if (archivedOnly) node.isArchived else node.isVisible }
        .map { node ->
            val capture = capturesById.remove(node.id)
            CatalogueEntry(
                id = node.id,
                source = CatalogueEntrySource.Canonical,
                // Once the matching server detail has been hydrated, the phone may
                // retain local evidence but cannot supply canonical metadata. Without an
                // accepted name the row shows the server's own title suggestion, marked
                // as such, and otherwise a neutral fallback; never the old capture title,
                // which could masquerade as accepted.
                title = node.displayTitle
                    ?: "Untitled ${node.kindLabel.lowercase(Locale.ROOT)}",
                titleSource = node.titleSource,
                kindKey = node.kindKey,
                kindLabel = node.kindLabel,
                state = RecordState.ofServer(node.recordState),
                locationBreadcrumb = node.locationBreadcrumb,
                description = node.description?.trim()?.takeIf(String::isNotEmpty),
                localNote = capture?.textNote?.trim()?.takeIf(String::isNotEmpty),
                quantity = node.quantity,
                quantityIsCanonical = node.quantityIsCanonical,
                localPhotoPath = node.localRepresentativePath ?: capture?.photoPath,
                localCapturePhotoSources = capture?.photoPreviewSources.orEmpty(),
                representativeMediaId = node.representativeMediaId,
                representativeMediaUrl = node.representativeMediaUrl,
                audioPath = capture?.audioPath,
                labels = node.labels,
                tags = node.tags,
                facts = node.facts,
                suggestions = node.suggestions,
                attributeValues = node.attributeValues,
                searchTerms = node.searchTerms,
                sortTimestamp = maxOf(node.updatedAt, capture?.createdAt ?: 0L),
                version = node.version,
                isStructural = node.isStructural,
                isContainer = node.isContainer,
                isPart = node.isPart,
                keptBeforeId = node.keptBeforeId,
                leftAs = node.leftAs,
                code = node.code,
                formerCodes = node.formerCodes,
                isArchived = node.isArchived,
                isDeleted = node.isDeleted,
                isCachedCanonical = true,
                hasValidCachedDetail = node.hasValidCachedDetail,
                canonicalObservationNotes = node.canonicalObservationNotes,
                canonicalObservationEvidence = node.canonicalObservationEvidence,
                canonicalObservationNoteCount = node.canonicalObservationNoteCount,
                canonicalObservationNotesArePartial = node.canonicalObservationNotesArePartial,
                processingObservationIds = node.processingObservationIds,
                parentId = node.parentId,
                lineageEvents = node.lineageEvents,
                lineageEventCount = node.lineageEventCount,
                evidenceImages = node.evidenceImages,
                evidenceImageCount = node.evidenceImageCount,
                evidenceAudio = node.evidenceAudio,
                evidenceAudioCount = node.evidenceAudioCount,
                transcriptHistory = node.transcriptHistory,
                transcriptHistoryCount = node.transcriptHistoryCount,
                transcriptHistoryTruncated = node.transcriptHistoryTruncated,
                transcriptHistoryIsPartial = node.transcriptHistoryIsPartial,
                representativeMediaSource = node.representativeMediaSource,
                cropDerivativeStatus = node.cropDerivativeStatus,
                processingSummary = node.processingSummary,
                categories = node.categories,
                document = node.document,
                collections = node.collections,
                pendingCollectionIds = node.pendingCollectionIds,
                pendingCollectionState = node.pendingCollectionState,
                collectionMembershipVersion = node.collectionMembershipVersion,
            )
        }
        .toMutableList()

    val authoritativeNodeIds = syncedNodes.mapTo(mutableSetOf(), SyncedCatalogueNode::id)
    if (!archivedOnly) {
        capturesById.values
            .asSequence()
            .filterNot { it.id in authoritativeNodeIds }
            .mapTo(entries) { capture ->
                CatalogueEntry(
                    id = capture.id,
                    source = CatalogueEntrySource.Local,
                    // Until it syncs, an item is where it was captured.
                    parentId = capture.locationId,
                    title = capture.title.ifBlank { "Unclassified item" },
                    kindKey = "item",
                    kindLabel = "Item",
                    state = RecordState.of(capture.syncState),
                    locationBreadcrumb = capture.locationBreadcrumb,
                    description = null,
                    localNote = capture.textNote?.trim()?.takeIf(String::isNotEmpty),
                    quantity = capture.quantity,
                    localPhotoPath = capture.photoPath,
                    localCapturePhotoSources = capture.photoPreviewSources,
                    representativeMediaId = null,
                    representativeMediaUrl = null,
                    audioPath = capture.audioPath,
                    labels = emptyList(),
                    tags = emptyList(),
                    facts = emptyList(),
                    searchTerms = emptyList(),
                    sortTimestamp = capture.createdAt,
                )
            }
    }

    return entries.sortedWith(
        compareByDescending<CatalogueEntry> { it.sortTimestamp }
            .thenBy { it.title.lowercase(Locale.ROOT) }
            .thenBy(CatalogueEntry::id),
    )
}

/**
 * A record code is a short server-assigned reference. Matching is deliberately an
 * exact comparison after trimming and case folding, not a substring search: `box` must
 * not turn every breadcrumb that mentions a box into a code hit.
 */
internal fun CatalogueEntry.matchesRecordCode(query: String): Boolean {
    // The chip shows "#A12"; accepting that exact display form is the least surprising
    // behaviour, so one leading hash and surrounding whitespace are ignored.
    val normalized = query.trim().removePrefix("#").trim().lowercase(Locale.ROOT)
    if (normalized.isEmpty()) return false
    return code?.trim()?.lowercase(Locale.ROOT) == normalized ||
        formerCodes.any { former -> former.trim().lowercase(Locale.ROOT) == normalized }
}

fun searchCatalogueEntries(
    entries: List<CatalogueEntry>,
    query: String,
    scope: CatalogueScope,
): List<CatalogueEntry> {
    val tokens = normalizeSearch(query)
        .split(SEARCH_WHITESPACE)
        .filter(String::isNotEmpty)
    return entries.filter { entry ->
        val inScope = when (scope) {
            CatalogueScope.Everything -> true

            CatalogueScope.Items -> entry.isItem

            CatalogueScope.Places -> !entry.isItem

            CatalogueScope.Photos -> entry.hasPhoto

            CatalogueScope.Notes ->
                entry.localNote != null ||
                    entry.audioPath != null ||
                    entry.canonicalObservationNoteCount > 0

            CatalogueScope.Unsent -> entry.source == CatalogueEntrySource.Local

            CatalogueScope.Archived -> entry.isArchived && !entry.isDeleted
        }
        inScope && if (tokens.isEmpty()) {
            true
        } else {
            val searchable = normalizeSearch(
                buildList {
                    add(entry.title)
                    add(entry.id)
                    add(entry.kindKey)
                    // As stored, and as the list shows them in the reader's language.
                    add(entry.kindLabel)
                    add(kindName(entry.kindLabel))
                    add(entry.state.label)
                    add(entry.locationBreadcrumb)
                    entry.description?.let(::add)
                    entry.localNote?.let(::add)
                    addAll(entry.canonicalObservationNotes)
                    addAll(entry.labels)
                    addAll(entry.tags)
                    addAll(entry.searchTerms)
                    entry.facts.forEach { fact ->
                        add(fact.key)
                        add(fact.label)
                        add(propertyName(fact.label))
                        add(fact.value)
                    }
                }.joinToString("\n"),
            )
            tokens.all(searchable::contains) || entry.matchesRecordCode(query)
        }
    }.sortedWith(
        // Stable: an exact current or former code match is ranked first, and every
        // other result keeps the projection's own recency ordering.
        compareByDescending<CatalogueEntry> { entry -> entry.matchesRecordCode(query) },
    )
}

/**
 * Applies only the category identities already present in authoritative cached
 * details. Descendant expansion belongs to the server; a local fallback never
 * pretends to know a hierarchy that was not downloaded.
 */
fun filterCatalogueEntriesByCategory(
    entries: List<CatalogueEntry>,
    categoryId: String?,
): List<CatalogueEntry> {
    val normalized = categoryId?.trim()?.takeIf(String::isNotEmpty) ?: return entries
    return entries.filter { entry ->
        entry.categories.any { category ->
            category.isCanonical && category.categoryId == normalized
        }
    }
}

/** Offline filtering uses only the exact accepted collection projection in Room. */
fun filterCatalogueEntriesByCollection(
    entries: List<CatalogueEntry>,
    collectionId: String?,
): List<CatalogueEntry> {
    val normalized = collectionId?.trim()?.takeIf(String::isNotEmpty) ?: return entries
    return entries.filter { entry ->
        entry.collections.any { collection ->
            collection.id == normalized && collection.archivedAt == null
        }
    }
}

internal fun displayKey(value: String, fallback: String): String = value
    .trim()
    .takeIf(String::isNotEmpty)
    ?.replace('-', ' ')
    ?.replace('_', ' ')
    ?.lowercase(Locale.ROOT)
    ?.replaceFirstChar { character ->
        if (character.isLowerCase()) character.titlecase(Locale.ROOT) else character.toString()
    }
    ?: fallback

private val SEARCH_DIACRITICS = Regex("\\p{M}+")
private val SEARCH_WHITESPACE = Regex("\\s+")

private fun normalizeSearch(value: String): String = value
    .let { Normalizer.normalize(it, Normalizer.Form.NFD) }
    .replace(SEARCH_DIACRITICS, "")
    .lowercase(Locale.ROOT)
    .replace('ł', 'l')
    .replace(SEARCH_WHITESPACE, " ")
    .trim()
