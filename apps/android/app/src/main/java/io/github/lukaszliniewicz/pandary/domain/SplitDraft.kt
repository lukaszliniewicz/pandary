package io.github.lukaszliniewicz.pandary.domain

import io.github.lukaszliniewicz.pandary.media.SplitCropLocalSource
import io.github.lukaszliniewicz.pandary.media.isSyntacticallyValid
import io.github.lukaszliniewicz.pandary.sync.NORMALIZED_ORIENTATION_V1
import io.github.lukaszliniewicz.pandary.sync.NodeSplitCrop
import io.github.lukaszliniewicz.pandary.sync.RemoteManagedNodeKind
import io.github.lukaszliniewicz.pandary.text.t
import java.util.UUID
import kotlinx.serialization.Serializable

const val MIN_SPLIT_PARTS = 2
const val MAX_SPLIT_PARTS = 50
const val MAX_SPLIT_NAME_LENGTH = 320
const val MAX_MOBILE_SPLIT_DESCRIPTION_LENGTH = 10_000
const val MAX_SPLIT_QUANTITY = 1_000_000
const val MAX_SPLIT_NOTE_LENGTH = 2_000

private val NODE_KIND_KEY_PATTERN = Regex("^[a-z0-9][a-z0-9_-]{0,79}$")

/** Matches the server's canonical NodeKind stable-key contract. */
fun isValidNodeKindKey(value: String): Boolean = NODE_KIND_KEY_PATTERN.matches(value)

/** Android's two manual split intents. Proposal-backed splits remain a separate surface. */
@Serializable
enum class ManualSplitMode {
    DivideQuantity,
    CreateDistinctItems,
}

/**
 * Immutable cached source facts captured when a manual split editor opens. The
 * repository re-reads and verifies each concurrency-sensitive field before it queues
 * the outbox row; this data is deliberately not an authority to mutate from.
 */
@Serializable
data class SplitDraftSource(
    val workspaceId: String,
    val nodeId: String,
    val expectedVersion: Int,
    val kindKey: String,
    val kindLabel: String,
    val title: String,
    /** Present only for an accepted cached canonical quantity. */
    val canonicalQuantity: Int?,
    val evidenceImages: List<SplitDraftEvidenceImage>,
    /** Active kinds verified when the editor opened; never inferred during queueing. */
    val availableKinds: List<SplitDraftKind> = listOf(SplitDraftKind(kindKey, kindLabel)),
)

/** A selectable exact cached image; [localPath] is presentation-only. */
@Serializable
data class SplitDraftEvidenceImage(
    val mediaId: String,
    val label: String,
    val localPath: String?,
    /** Present only for the exact workspace upload that reached the server. */
    val localUploadId: String? = null,
    val localSha256: String? = null,
    val localByteSize: Long? = null,
)

/** Metadata-only candidate; disk integrity and app-private confinement are checked later. */
internal fun SplitDraftEvidenceImage.localCropSourceOrNull(): SplitCropLocalSource? = runCatching {
    SplitCropLocalSource(
        localUploadId = requireNotNull(localUploadId),
        mediaId = mediaId,
        path = requireNotNull(localPath),
        sha256 = requireNotNull(localSha256),
        byteSize = requireNotNull(localByteSize),
    ).takeIf(SplitCropLocalSource::isSyntacticallyValid)
}.getOrNull()

/**
 * A part gets its UUID at creation, never at Save. Crop stays distinct from choosing
 * an original representative: it asks the server to create a derived representative.
 */
@Serializable
data class SplitDraftPart(
    val id: String,
    val name: String,
    val description: String = "",
    /** Empty means no quantity for Create distinct items. */
    val quantityText: String = "",
    /** Null means automatic representative selection. */
    val representativeMediaId: String? = null,
    /** Non-null only for a server decomposition proposal; positions are immutable. */
    val proposalPosition: Int? = null,
    /** Manual drafts use the source kind; proposal drafts pin an active reviewed kind. */
    val kindKey: String? = null,
    val kindLabel: String? = null,
    /** Proposal results may choose only from their server-assigned cached evidence. */
    val allowedEvidenceMediaIds: List<String> = emptyList(),
    /** A malformed or remote-only proposal crop remains available only on the web. */
    val hasWebOnlyCrop: Boolean = false,
    /** A valid model crop is advisory until the user opens and explicitly applies it. */
    val suggestedCrop: NodeSplitCrop? = null,
    val crop: NodeSplitCrop? = null,
    /** Original effective proposal values let transport omit untouched overrides. */
    val proposalOriginalName: String? = null,
    val proposalOriginalDescription: String? = null,
    val proposalOriginalQuantity: Int? = null,
    val proposalOriginalKindKey: String? = null,
    val proposalOriginalRepresentativeMediaId: String? = null,
)

@Serializable
data class SplitDraft(
    val source: SplitDraftSource,
    val mode: ManualSplitMode,
    val parts: List<SplitDraftPart>,
    /** A non-null proposal ID makes the exact item count and positions immutable. */
    val proposalId: String? = null,
    /** Distinguishes a reopened editor from stale callbacks for the same source. */
    val editorId: String = parts.firstOrNull()?.id.orEmpty(),
    val note: String = "",
) {
    val isProposal: Boolean
        get() = proposalId != null

    fun canAddPart(): Boolean {
        // A proposal must acknowledge every server item exactly once. The UI also
        // hides this action; keeping the guard in the model stops stale callbacks
        // from manufacturing a different request shape.
        if (isProposal) return false
        return when (mode) {
            ManualSplitMode.DivideQuantity -> {
                val quantity = source.canonicalQuantity ?: return false
                parts.size < minOf(MAX_SPLIT_PARTS, quantity)
            }

            ManualSplitMode.CreateDistinctItems -> parts.size < MAX_SPLIT_PARTS
        }
    }

    fun addPart(newId: String): SplitDraft {
        require(canAddPart()) { t("This split cannot contain another result.") }
        require(isCanonicalUuid(newId)) { t("A split result identity is invalid.") }
        require(
            parts.none { part ->
                part.id == newId
            },
        ) { t("A split result identity is repeated.") }
        val added = SplitDraftPart(
            id = newId,
            name = defaultPartName(source.title, parts.size + 1),
        )
        // Adding a result must not silently rewrite a partition the user already
        // entered. Divide mode deliberately becomes invalid until the new quantity
        // is supplied and the existing quantities are adjusted to conserve the total.
        return copy(parts = parts + added)
    }

    fun removePart(partId: String): SplitDraft {
        require(!isProposal) { t("A proposed split must keep every proposed result.") }
        require(parts.size > MIN_SPLIT_PARTS) { t("A split needs at least two results.") }
        val remaining = parts.filterNot { part -> part.id == partId }
        require(remaining.size == parts.size - 1) { t("That split result no longer exists.") }
        // Preserve every remaining user-entered quantity. The user can then decide
        // how to redistribute the removed result's units.
        return copy(parts = remaining)
    }

    fun changeMode(requestedMode: ManualSplitMode): SplitDraft {
        require(!isProposal) { t("A proposed split always creates distinct items.") }
        if (requestedMode == mode) return this
        require(canUseMode(requestedMode)) {
            t("This source quantity cannot be divided into the current number of results.")
        }
        return copy(
            parts = parts.withQuantitiesForMode(requestedMode, source.canonicalQuantity),
            mode = requestedMode,
        )
    }

    fun canUseMode(requestedMode: ManualSplitMode): Boolean = when (requestedMode) {
        ManualSplitMode.DivideQuantity -> (source.canonicalQuantity ?: 0) >= parts.size
        ManualSplitMode.CreateDistinctItems -> true
    }

    companion object {
        fun create(source: SplitDraftSource, allocateId: () -> String): SplitDraft {
            val mode = if ((source.canonicalQuantity ?: 0) >= MIN_SPLIT_PARTS) {
                ManualSplitMode.DivideQuantity
            } else {
                ManualSplitMode.CreateDistinctItems
            }
            val firstId = allocateId()
            val secondId = allocateId()
            require(isCanonicalUuid(firstId) && isCanonicalUuid(secondId) && firstId != secondId) {
                t("The split editor could not allocate distinct result identities.")
            }
            val parts = listOf(
                SplitDraftPart(id = firstId, name = defaultPartName(source.title, 1)),
                SplitDraftPart(id = secondId, name = defaultPartName(source.title, 2)),
            ).withQuantitiesForMode(mode, source.canonicalQuantity)
            return SplitDraft(source = source, mode = mode, parts = parts)
        }
    }
}

/** Creates the editor from the rendered cached canonical detail, never a search-only row. */
fun CatalogueEntry.newManualSplitDraft(workspaceId: String, allocateId: () -> String): SplitDraft {
    require(source == CatalogueEntrySource.Canonical && isCachedCanonical && hasValidCachedDetail) {
        t("This record is not available for an offline split.")
    }
    return SplitDraft.create(newSplitDraftSource(workspaceId), allocateId)
}

/** Seeds a proposal-backed editor from Review plus the already-cached canonical source. */
fun CatalogueEntry.newProposalSplitDraft(
    workspaceId: String,
    proposal: ReviewDecompositionProposal,
    activeKinds: List<RemoteManagedNodeKind>,
    allocateId: () -> String,
): SplitDraft {
    require(source == CatalogueEntrySource.Canonical && isCachedCanonical && hasValidCachedDetail) {
        t("This record is not available for an offline Review split.")
    }
    require(proposal.nodeId == id) { t("This Review proposal belongs to another record.") }
    require(proposal.nodeKindKey == kindKey) {
        t("This record's type changed after Review loaded. Refresh and try again.")
    }
    require(proposal.items.size in MIN_SPLIT_PARTS..MAX_SPLIT_PARTS) {
        t("This Review proposal has an invalid number of item groups.")
    }
    val kinds = activeKinds.map { kind ->
        require(kind.archivedAt == null && isValidNodeKindKey(kind.key)) {
            t("Pandary returned an invalid active record type.")
        }
        SplitDraftKind(
            kind.key,
            kind.displayName.trim().also { label ->
                require(label.isNotEmpty() && label.length <= 120) {
                    t("Pandary returned an invalid active record type.")
                }
            },
        )
    }
    require(kinds.isNotEmpty() && kinds.map(SplitDraftKind::key).distinct().size == kinds.size) {
        t("Pandary returned invalid active record types.")
    }
    val source = newSplitDraftSource(workspaceId).copy(availableKinds = kinds)
    val kindsByKey = kinds.associateBy(SplitDraftKind::key)
    val evidenceIds = source.evidenceImages.mapTo(mutableSetOf(), SplitDraftEvidenceImage::mediaId)
    require(
        proposal.items.map(ReviewDecompositionItem::proposalPosition).toSet() ==
            (0 until proposal.items.size).toSet(),
    ) {
        t("This Review proposal has invalid item positions.")
    }
    val parts = proposal.items.map { item ->
        require(item.proposalPosition in 0 until proposal.items.size) {
            t("This Review proposal has an invalid item position.")
        }
        val selectedKindKey = item.kindKey ?: source.kindKey
        val selectedKind = kindsByKey[selectedKindKey]
            ?: throw IllegalArgumentException(
                t("This Review proposal uses an unavailable record type. Refresh Review."),
            )
        require(item.mediaAssetIds.all { mediaId -> mediaId in evidenceIds }) {
            t(
                "Android cannot safely show every image assigned to this proposal. Review it on the web.",
            )
        }
        val assigned = item.mediaAssetIds
        require(assigned.distinct().size == assigned.size) {
            t("This Review proposal repeats an assigned image.")
        }
        val resultId = allocateId()
        require(isCanonicalUuid(resultId)) {
            t("The split editor could not allocate a result identity.")
        }
        SplitDraftPart(
            id = resultId,
            name = item.name,
            description = item.description,
            quantityText = item.quantity?.toString().orEmpty(),
            // Automatic is the server proposal's original behavior. Merely opening
            // the editor must not turn the first assigned image into a user edit.
            representativeMediaId = null,
            proposalPosition = item.proposalPosition,
            kindKey = selectedKind.key,
            kindLabel = selectedKind.label,
            allowedEvidenceMediaIds = assigned,
            hasWebOnlyCrop = item.containsCrop && item.suggestedCrop == null,
            suggestedCrop = item.suggestedCrop,
            // A model crop remains advisory. It does not become durable until the
            // user enters the crop editor and presses Apply.
            crop = null,
            proposalOriginalName = item.name,
            proposalOriginalDescription = item.description,
            proposalOriginalQuantity = item.quantity,
            proposalOriginalKindKey = selectedKind.key,
            proposalOriginalRepresentativeMediaId = null,
        )
    }
    require(parts.map(SplitDraftPart::id).distinct().size == parts.size) {
        t("The split editor could not allocate distinct result identities.")
    }
    return SplitDraft(
        source = source,
        mode = ManualSplitMode.CreateDistinctItems,
        parts = parts,
        proposalId = proposal.id,
    )
}

private fun CatalogueEntry.newSplitDraftSource(workspaceId: String): SplitDraftSource =
    SplitDraftSource(
        workspaceId = workspaceId.trim(),
        nodeId = id,
        expectedVersion = requireNotNull(version) {
            t("This record is missing a cached server version.")
        },
        kindKey = kindKey,
        kindLabel = kindLabel,
        title = title,
        canonicalQuantity = quantity.takeIf { quantityIsCanonical },
        evidenceImages = evidenceImages.mapIndexed { index, image ->
            SplitDraftEvidenceImage(
                mediaId = image.mediaId,
                label = buildString {
                    append(image.mimeType)
                    image.role.trim().takeIf(String::isNotEmpty)?.let { role ->
                        append(" · ")
                        append(role.replace('_', ' '))
                    }
                    append(" · evidence ${index + 1}")
                },
                localPath = image.localPath,
                localUploadId = image.localUploadId,
                localSha256 = image.localSha256,
                localByteSize = image.localByteSize,
            )
        },
    )

/** The normalized form consumed by the repository after all local validation passes. */
data class ValidatedSplitDraft(
    val source: SplitDraftSource,
    val mode: ManualSplitMode,
    val proposalId: String?,
    val parts: List<ValidatedSplitPart>,
    val note: String?,
) {
    val inheritSourceFacts: Boolean
        get() = proposalId == null && mode == ManualSplitMode.DivideQuantity

    val isProposal: Boolean
        get() = proposalId != null
}

data class ValidatedSplitPart(
    val id: String,
    /** Null for an untouched proposal title; non-null for manual or edited title. */
    val name: String?,
    val description: String?,
    val quantity: Int?,
    val representativeMediaId: String?,
    val proposalPosition: Int?,
    /** Null for an untouched proposal kind; non-null for manual or edited kind. */
    val kindKey: String?,
    val allowedEvidenceMediaIds: List<String>,
    val crop: NodeSplitCrop?,
    /** The exact locally synced source required to revalidate a crop before queueing. */
    val cropSource: SplitCropLocalSource?,
)

/**
 * Normalizes manual and proposal-backed text once before any Room work. Repository
 * validation repeats all concurrency-sensitive checks in its durable transaction.
 */
fun SplitDraft.requireValidSplit(): ValidatedSplitDraft {
    require(source.workspaceId.isNotBlank()) { t("The split source workspace is missing.") }
    require(isCanonicalUuid(source.nodeId)) { t("The split source identity is invalid.") }
    require(source.expectedVersion >= 1) { t("The split source version is invalid.") }
    require(isCanonicalUuid(editorId)) { t("The split editor identity is invalid.") }
    require(isValidNodeKindKey(source.kindKey)) {
        t("The split source kind is invalid.")
    }
    val proposal = proposalId?.also { id ->
        require(isCanonicalUuid(id)) { t("The split proposal identity is invalid.") }
    }
    require(!isProposal || mode == ManualSplitMode.CreateDistinctItems) {
        t("A proposed split must create distinct items.")
    }
    val availableKinds = source.availableKinds.associateBy(SplitDraftKind::key)
    require(availableKinds.isNotEmpty() && availableKinds.size == source.availableKinds.size) {
        t("The split editor has no valid active record types.")
    }
    source.availableKinds.forEach { kind ->
        require(
            isValidNodeKindKey(kind.key) &&
                kind.label.isNotBlank() && kind.label.length <= 120,
        ) {
            t("The split editor has an invalid active record type.")
        }
    }
    require(source.kindKey in availableKinds) { t("The split source type is no longer active.") }
    require(parts.size in MIN_SPLIT_PARTS..MAX_SPLIT_PARTS) {
        t(
            "A split requires between {min} and {max} results.",
            "min" to MIN_SPLIT_PARTS,
            "max" to MAX_SPLIT_PARTS,
        )
    }

    val evidenceIds = source.evidenceImages.mapTo(mutableSetOf()) { image ->
        require(isCanonicalUuid(image.mediaId)) { t("A cached split image identity is invalid.") }
        image.mediaId
    }
    require(evidenceIds.size == source.evidenceImages.size) {
        t("A cached split image identity is repeated.")
    }
    val resultIds = mutableSetOf<String>()
    val proposalPositions = mutableSetOf<Int>()
    val validatedParts = parts.map { part ->
        require(isCanonicalUuid(part.id)) { t("A split result identity is invalid.") }
        require(resultIds.add(part.id)) { t("A split result identity is repeated.") }
        val name = part.name.trim()
        require(name.length in 1..MAX_SPLIT_NAME_LENGTH) {
            t(
                "Each split result needs a name of {max} characters or fewer.",
                "max" to MAX_SPLIT_NAME_LENGTH,
            )
        }
        val description = part.description.trim().takeIf(String::isNotEmpty)
        require(description == null || description.length <= MAX_MOBILE_SPLIT_DESCRIPTION_LENGTH) {
            t(
                "Each split description must be {max} characters or fewer.",
                "max" to MAX_MOBILE_SPLIT_DESCRIPTION_LENGTH,
            )
        }
        val quantity = part.quantityText.trim().takeIf(String::isNotEmpty)?.let { value ->
            value.toIntOrNull()
                ?: throw IllegalArgumentException(t("A split quantity must be a whole number."))
        }
        require(quantity == null || quantity in 1..MAX_SPLIT_QUANTITY) {
            t(
                "A split quantity must be between 1 and {max}.",
                "max" to MAX_SPLIT_QUANTITY,
            )
        }
        val selectedKindKey = if (proposal == null) {
            require(part.kindKey == null || part.kindKey == source.kindKey) {
                t("Manual split results must keep the source type.")
            }
            source.kindKey
        } else {
            val position =
                requireNotNull(part.proposalPosition) {
                    t("A proposed result position is missing.")
                }
            require(position in 0 until parts.size && proposalPositions.add(position)) {
                t("A proposed result position is invalid.")
            }
            requireNotNull(part.kindKey) {
                t("A proposed result type is missing.")
            }.also { selected ->
                require(selected in availableKinds) {
                    t("A proposed result type is no longer active.")
                }
            }
        }
        val allowedEvidence = if (proposal == null) {
            require(
                part.proposalPosition == null && part.allowedEvidenceMediaIds.isEmpty() &&
                    !part.hasWebOnlyCrop && part.suggestedCrop == null,
            ) {
                t("Manual split results cannot restrict proposal evidence.")
            }
            evidenceIds
        } else {
            require(
                part.allowedEvidenceMediaIds.distinct().size == part.allowedEvidenceMediaIds.size,
            ) {
                t("A proposed result repeats assigned evidence.")
            }
            part.allowedEvidenceMediaIds.onEach { mediaId ->
                require(mediaId in evidenceIds) {
                    t("A proposed image is not cached on this record.")
                }
            }.toSet()
        }
        part.representativeMediaId?.let { mediaId ->
            require(mediaId in allowedEvidence) {
                t("Choose an image from this cached record or use automatic selection.")
            }
        }
        part.suggestedCrop?.let { crop ->
            require(proposal != null) { t("Only Review proposals can carry a suggested crop.") }
            require(
                crop.sourceMediaId in allowedEvidence &&
                    crop.coordinateSpace == NORMALIZED_ORIENTATION_V1,
            ) {
                t("A suggested crop is not assigned to this split result.")
            }
            require(SplitCropGeometry.containsPersisted(crop.rect)) {
                t("A suggested crop is invalid.")
            }
        }
        val cropSource = part.crop?.let { crop ->
            require(part.representativeMediaId == null) {
                t("A split result cannot choose both an original representative and a crop.")
            }
            require(
                crop.coordinateSpace == NORMALIZED_ORIENTATION_V1 &&
                    crop.sourceMediaId in allowedEvidence,
            ) {
                t("Choose a crop source assigned to this split result.")
            }
            require(SplitCropGeometry.contains(crop.rect)) {
                t("The crop is outside the original image.")
            }
            val evidence =
                source.evidenceImages.singleOrNull { image -> image.mediaId == crop.sourceMediaId }
                    ?: throw IllegalArgumentException(
                        t("The crop source is not cached on this record."),
                    )
            evidence.localCropSourceOrNull()
                ?: throw IllegalArgumentException(
                    t("This original is not available for a safe crop on this phone."),
                )
        }
        if (proposal != null && part.proposalOriginalDescription?.isNotEmpty() == true &&
            description == null
        ) {
            throw IllegalArgumentException(
                t("Removing a proposed description is not supported on Android yet."),
            )
        }
        if (proposal != null && part.proposalOriginalQuantity != null && quantity == null) {
            throw IllegalArgumentException(
                t("Removing a proposed quantity is not supported on Android yet."),
            )
        }
        val nameOverride = if (proposal != null && name == part.proposalOriginalName) null else name
        val descriptionOverride = if (proposal != null &&
            description.orEmpty() == part.proposalOriginalDescription.orEmpty()
        ) {
            null
        } else {
            description
        }
        val quantityOverride = if (proposal != null &&
            quantity == part.proposalOriginalQuantity
        ) {
            null
        } else {
            quantity
        }
        val kindOverride = if (proposal != null &&
            selectedKindKey == part.proposalOriginalKindKey
        ) {
            null
        } else {
            selectedKindKey
        }
        val representativeOverride = if (
            proposal != null &&
            part.representativeMediaId == part.proposalOriginalRepresentativeMediaId
        ) {
            null
        } else {
            part.representativeMediaId
        }
        ValidatedSplitPart(
            id = part.id,
            name = nameOverride,
            description = descriptionOverride,
            quantity = quantityOverride,
            representativeMediaId = representativeOverride,
            proposalPosition = part.proposalPosition,
            kindKey = kindOverride,
            allowedEvidenceMediaIds = allowedEvidence.toList(),
            crop = part.crop,
            cropSource = cropSource,
        )
    }

    if (proposal != null) {
        require(proposalPositions == (0 until parts.size).toSet()) {
            t("A proposed split must keep every proposed result position.")
        }
    }

    when (mode) {
        ManualSplitMode.DivideQuantity -> {
            val sourceQuantity = source.canonicalQuantity
                ?: throw IllegalArgumentException(
                    t("This record has no accepted quantity to divide."),
                )
            require(sourceQuantity >= MIN_SPLIT_PARTS) {
                t("A quantity needs at least two units before it can be divided.")
            }
            require(validatedParts.size <= sourceQuantity) {
                t(
                    "A quantity of {quantity} cannot be divided into {results, plural, one {# result} other {# results}}.",
                    "quantity" to sourceQuantity,
                    "results" to validatedParts.size,
                )
            }
            val quantities = validatedParts.map { part ->
                requireNotNull(part.quantity) { t("Every divided result needs a quantity.") }
            }
            require(quantities.sum() == sourceQuantity) {
                t(
                    "Divided quantities must add up to {quantity}.",
                    "quantity" to sourceQuantity,
                )
            }
        }

        ManualSplitMode.CreateDistinctItems -> Unit
    }
    val note = note.trim().takeIf(String::isNotEmpty)
    require(note == null || note.length <= MAX_SPLIT_NOTE_LENGTH) {
        t(
            "The split note must be {max} characters or fewer.",
            "max" to MAX_SPLIT_NOTE_LENGTH,
        )
    }
    return ValidatedSplitDraft(
        source = source,
        mode = mode,
        proposalId = proposal,
        parts = validatedParts,
        note = note,
    )
}

/** Existing manual callers retain their narrower contract and rejection copy. */
fun SplitDraft.requireValidManualSplit(): ValidatedSplitDraft {
    require(proposalId == null) { t("This Review proposal must use the proposal split flow.") }
    return requireValidSplit()
}

/** A UI-friendly single validation message; persistence still calls the throwing form. */
fun SplitDraft.validationMessage(): String? = runCatching { requireValidSplit() }
    .fold(
        onSuccess = { null },
        onFailure = { error -> error.message ?: t("This split is not valid yet.") },
    )

private fun List<SplitDraftPart>.withQuantitiesForMode(
    mode: ManualSplitMode,
    sourceQuantity: Int?,
): List<SplitDraftPart> = when (mode) {
    ManualSplitMode.CreateDistinctItems -> map { part -> part.copy(quantityText = "") }

    ManualSplitMode.DivideQuantity -> {
        val quantity =
            requireNotNull(sourceQuantity) { t("This record has no accepted quantity to divide.") }
        require(quantity >= size) {
            t(
                "This quantity cannot be divided into {results, plural, one {# result} other {# results}}.",
                "results" to size,
            )
        }
        val base = quantity / size
        val remainder = quantity % size
        mapIndexed { index, part ->
            part.copy(quantityText = (base + if (index < remainder) 1 else 0).toString())
        }
    }
}

private fun defaultPartName(sourceTitle: String, number: Int): String =
    "${sourceTitle.trim().ifEmpty { "Untitled item" }} · $number".take(MAX_SPLIT_NAME_LENGTH)

private fun isCanonicalUuid(value: String): Boolean = runCatching {
    UUID.fromString(value).toString() == value
}.getOrDefault(false)
