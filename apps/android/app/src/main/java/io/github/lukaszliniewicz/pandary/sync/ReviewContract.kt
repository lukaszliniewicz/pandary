package io.github.lukaszliniewicz.pandary.sync

import io.github.lukaszliniewicz.pandary.data.MAX_CACHED_EVIDENCE_IMAGES
import io.github.lukaszliniewicz.pandary.domain.MAX_MOBILE_SPLIT_DESCRIPTION_LENGTH
import io.github.lukaszliniewicz.pandary.domain.MAX_SPLIT_NAME_LENGTH
import io.github.lukaszliniewicz.pandary.domain.MAX_SPLIT_PARTS
import io.github.lukaszliniewicz.pandary.domain.MIN_SPLIT_PARTS
import io.github.lukaszliniewicz.pandary.domain.ReviewDecompositionItem
import io.github.lukaszliniewicz.pandary.domain.ReviewDecompositionProposal
import io.github.lukaszliniewicz.pandary.domain.SplitCropGeometry
import io.github.lukaszliniewicz.pandary.domain.isValidNodeKindKey
import java.math.BigDecimal
import java.time.Instant
import java.util.UUID
import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.decodeFromString
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.doubleOrNull
import kotlinx.serialization.json.intOrNull
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive

const val REVIEW_INBOX_LIMIT = 100

/** Inbox pages a phone reads while collecting split proposals among other suggestions. */
const val REVIEW_INBOX_MAX_PAGES = 10

/** Minimal authenticated Review surface; it has no Room cache or mutation API. */
interface ReviewApi {
    suspend fun reviewInbox(limit: Int = REVIEW_INBOX_LIMIT): List<ReviewDecompositionProposal>

    /** Split proposals, and whether the inbox was read to its end to find them. */
    suspend fun reviewSplits(limit: Int = REVIEW_INBOX_LIMIT): ReviewSplitInbox =
        ReviewSplitInbox(reviewInbox(limit), complete = true)

    suspend fun nodeKinds(): List<RemoteManagedNodeKind>
}

/**
 * The envelope is decoded while tolerating fields this client does not know yet, so a
 * newer server response cannot blank the whole Review inbox. Every field Android acts on
 * stays required and validated; `value` remains raw so one malformed or newer proposal
 * still fails closed without making an otherwise usable inbox unsafe to render.
 */
@Serializable
internal data class ReviewInboxWire(
    val proposals: List<ReviewProposalWire>,
    @SerialName("affected_record_count") val affectedRecordCount: Int,
    @SerialName("next_cursor") val nextCursor: String? = null,
)

data class ReviewSplitInbox(
    val proposals: List<ReviewDecompositionProposal>,
    /** False when more splits may exist beyond those collected. */
    val complete: Boolean,
)

/** One server page: the split proposals Android can act on and where the next page starts. */
internal data class ReviewInboxPage(
    val proposals: List<ReviewDecompositionProposal>,
    val nextCursor: String?,
)

@Serializable
internal data class ReviewProposalWire(
    val id: String,
    @SerialName("node_id") val nodeId: String,
    @SerialName("node_title") val nodeTitle: String,
    @SerialName("node_kind") val nodeKind: String,
    @SerialName("representative_media_id") val representativeMediaId: String? = null,
    @SerialName("subject_type") val subjectType: String,
    @SerialName("field_key") val fieldKey: String,
    val value: JsonElement,
    val unit: String? = null,
    @SerialName("value_type") val valueType: String,
    @SerialName("value_schema") val valueSchema: JsonObject = JsonObject(emptyMap()),
    @SerialName("previous_value") val previousValue: JsonElement? = null,
    @SerialName("source_kind") val sourceKind: String,
    val confidence: Double? = null,
    @SerialName("evidence_note") val evidenceNote: String? = null,
    @SerialName("evidence_media") val evidenceMedia: List<ReviewEvidenceMediaWire> = emptyList(),
    @SerialName("created_at") val createdAt: String,
)

@Serializable
internal data class ReviewEvidenceMediaWire(
    val id: String,
    @SerialName("mime_type") val mimeType: String,
)

private val strictReviewJson = Json {
    // New server fields must not blank the inbox. Unknown keys are ignored here, while
    // every required field and every validated proposal value stays strict.
    ignoreUnknownKeys = true
    explicitNulls = true
}

/** Visible for JVM contract tests and used by [PandaryPrinterApi]. */
internal fun decodeReviewInbox(body: String, limit: Int): List<ReviewDecompositionProposal> =
    decodeReviewInboxPage(body, limit).proposals

internal fun decodeReviewInboxPage(body: String, limit: Int): ReviewInboxPage {
    require(limit in 1..REVIEW_INBOX_LIMIT) { "Review limit is invalid" }
    val inbox = strictReviewJson.decodeFromString<ReviewInboxWire>(body)
    require(inbox.proposals.size <= limit) {
        "Pandary returned more Review proposals than requested"
    }
    require(inbox.affectedRecordCount in 0..1_000_000) {
        "Pandary returned an invalid Review count"
    }
    require(inbox.nextCursor == null || inbox.nextCursor.length in 1..MAX_REVIEW_CURSOR_LENGTH) {
        "Pandary returned an invalid Review page cursor"
    }
    return ReviewInboxPage(proposals = inbox.splitProposals(), nextCursor = inbox.nextCursor)
}

private const val MAX_REVIEW_CURSOR_LENGTH = 200

// A tighter bound than the photos a record holds would hide the whole proposal rather
// than trim it.
private const val MAX_REVIEW_MEDIA = MAX_CACHED_EVIDENCE_IMAGES

private fun ReviewInboxWire.splitProposals(): List<ReviewDecompositionProposal> =
    proposals.mapNotNull { proposal ->
        if (
            proposal.subjectType != "decomposition" ||
            proposal.fieldKey != "record_split" ||
            proposal.valueType != "item_list"
        ) {
            null
        } else {
            runCatching { proposal.projectDecomposition() }.getOrNull()
        }
    }

private fun ReviewProposalWire.projectDecomposition(): ReviewDecompositionProposal {
    val id = canonicalReviewUuid(id, "proposal")
    val nodeId = canonicalReviewUuid(nodeId, "record")
    val nodeTitle = nodeTitle.trim().also {
        require(it.isNotEmpty() && it.length <= MAX_SPLIT_NAME_LENGTH) {
            "Review record title is invalid"
        }
    }
    val nodeKind = nodeKind.trim().also(::requireReviewKindKey)
    val representative = representativeMediaId?.let {
        canonicalReviewUuid(it, "representative media")
    }
    val source = sourceKind.trim().also {
        require(it.isNotEmpty() && it.length <= 80) { "Review source is invalid" }
    }
    confidence?.let { value ->
        require(value.isFinite() && value in 0.0..1.0) { "Review confidence is invalid" }
    }
    val note = evidenceNote?.trim()?.takeIf(String::isNotEmpty)?.also {
        require(it.length <= MAX_MOBILE_SPLIT_DESCRIPTION_LENGTH) {
            "Review evidence note is too long"
        }
    }
    require(evidenceMedia.size <= MAX_REVIEW_MEDIA) { "Review evidence list is too long" }
    val evidenceIds = evidenceMedia.map { evidence ->
        require(
            evidence.mimeType.length in 3..200 && '/' in evidence.mimeType &&
                evidence.mimeType.none(Char::isWhitespace) &&
                evidence.mimeType.none(Char::isISOControl),
        ) {
            "Review evidence type is invalid"
        }
        canonicalReviewUuid(evidence.id, "evidence media")
    }
    require(evidenceIds.distinct().size == evidenceIds.size) { "Review evidence is repeated" }
    Instant.parse(createdAt)

    val rawItems =
        value as? JsonArray
            ?: throw IllegalArgumentException("Split proposal value must be an item list")
    require(rawItems.size in MIN_SPLIT_PARTS..MAX_SPLIT_PARTS) {
        "Split proposals require between $MIN_SPLIT_PARTS and $MAX_SPLIT_PARTS items"
    }
    val items = rawItems.mapIndexed { position, raw -> raw.projectDecompositionItem(position) }
    return ReviewDecompositionProposal(
        id = id,
        nodeId = nodeId,
        nodeTitle = nodeTitle,
        nodeKindKey = nodeKind,
        representativeMediaId = representative,
        sourceKind = source,
        confidence = confidence,
        evidenceNote = note,
        evidenceMediaIds = evidenceIds,
        createdAt = createdAt,
        items = items,
    )
}

private fun JsonElement.projectDecompositionItem(position: Int): ReviewDecompositionItem {
    val objectValue =
        this as? JsonObject ?: throw IllegalArgumentException("A proposed item is not an object")
    val allowedKeys = setOf(
        "title",
        "description",
        "search_description",
        "transcription",
        "ocr_text",
        "quantity",
        "attributes",
        "taxonomy_paths",
        "tags",
        "kind_key",
        "media_indices",
        "media_asset_ids",
        "crop",
    )
    require(objectValue.keys.all { it in allowedKeys }) { "A proposed item has unsupported fields" }
    require(objectValue.toString().length <= MAX_REVIEW_ITEM_CHARS) {
        "A proposed item is too large"
    }
    objectValue.requireKnownIgnoredFieldsAreBounded()
    // Model normalization permits 1,000 title characters, while split results and
    // Node storage deliberately use the first 320. Match the server's acceptance
    // behavior without turning that deterministic truncation into a user override.
    val name = objectValue.requiredUnwrappedString("title", MAX_REVIEW_MODEL_TITLE_LENGTH)
        .take(MAX_SPLIT_NAME_LENGTH)
    val description = objectValue.optionalUnwrappedString(
        "description",
        MAX_MOBILE_SPLIT_DESCRIPTION_LENGTH,
    )
        .orEmpty()
    val directQuantity = objectValue["quantity"]?.let { raw -> raw.unwrappedPositiveQuantity() }
    val attributeQuantity = if (directQuantity == null) {
        objectValue["attributes"]?.quantityAttribute()
    } else {
        null
    }
    val kind = objectValue.optionalUnwrappedString("kind_key", 80)?.also(::requireReviewKindKey)
    val mediaIds = objectValue["media_asset_ids"]?.let { raw ->
        val values =
            raw as? JsonArray ?: throw IllegalArgumentException("Proposed media must be a list")
        require(values.size <= MAX_REVIEW_MEDIA) { "Too many proposed images" }
        values.map { value ->
            val primitive = value as? JsonPrimitive
                ?: throw IllegalArgumentException("A proposed image identity is invalid")
            require(primitive.isString) { "A proposed image identity is invalid" }
            val id = primitive.contentOrNull
                ?: throw IllegalArgumentException("A proposed image identity is invalid")
            canonicalReviewUuid(id, "proposed image")
        }.also { ids ->
            require(ids.distinct().size == ids.size) { "A proposed image is repeated" }
        }
    }.orEmpty()
    // Individual malformed model crops are advisory/web-only, not a reason to hide a
    // safely actionable item proposal. A valid crop must remain within that item's
    // exact assigned evidence; it is never inferred from the proposal-wide evidence.
    val rawCrop = objectValue["crop"]?.takeUnless { value -> value is JsonNull }
    val suggestedCrop = rawCrop?.let { raw ->
        runCatching { raw.toSuggestedSplitCrop(mediaIds) }.getOrNull()
    }
    val containsCrop = rawCrop != null && suggestedCrop == null
    return ReviewDecompositionItem(
        proposalPosition = position,
        name = name,
        description = description,
        quantity = directQuantity ?: attributeQuantity,
        kindKey = kind,
        mediaAssetIds = mediaIds,
        containsCrop = containsCrop,
        suggestedCrop = suggestedCrop,
    )
}

private fun JsonElement.toSuggestedSplitCrop(assignedMediaIds: List<String>): NodeSplitCrop {
    val crop = this as? JsonObject ?: throw IllegalArgumentException("Proposed crop is invalid")
    require(crop.keys == setOf("source_media_id", "coordinate_space", "rect")) {
        "Proposed crop has unsupported fields"
    }
    val sourceMediaId = crop.requiredCanonicalUuid("source_media_id", "crop source")
    require(sourceMediaId in assignedMediaIds) { "Proposed crop source is not assigned" }
    val coordinateSpace = crop.requiredString("coordinate_space", "crop coordinate space")
    require(coordinateSpace == NORMALIZED_ORIENTATION_V1) {
        "Proposed crop coordinate space is invalid"
    }
    val rect =
        crop["rect"] as? JsonObject
            ?: throw IllegalArgumentException("Proposed crop rectangle is invalid")
    require(rect.keys == setOf("x", "y", "width", "height")) {
        "Proposed crop rectangle has unsupported fields"
    }
    return NodeSplitCrop(
        sourceMediaId = sourceMediaId,
        coordinateSpace = coordinateSpace,
        rect = SplitCropGeometry.persistedRect(
            rect.requiredCanonicalDecimal("x"),
            rect.requiredCanonicalDecimal("y"),
            rect.requiredCanonicalDecimal("width"),
            rect.requiredCanonicalDecimal("height"),
        ),
    )
}

private fun JsonObject.requiredCanonicalUuid(key: String, label: String): String {
    val value = requiredString(key, label)
    return canonicalReviewUuid(value, label)
}

private fun JsonObject.requiredString(key: String, label: String): String =
    (get(key) as? JsonPrimitive)
        ?.takeIf(JsonPrimitive::isString)
        ?.contentOrNull
        ?.takeIf(String::isNotBlank)
        ?: throw IllegalArgumentException("Proposed $label is invalid")

private fun JsonObject.requiredCanonicalDecimal(key: String): BigDecimal {
    val primitive = get(key) as? JsonPrimitive
        ?: throw IllegalArgumentException("Proposed crop $key is invalid")
    val raw =
        primitive.contentOrNull ?: throw IllegalArgumentException("Proposed crop $key is invalid")
    val value =
        raw.toBigDecimalOrNull() ?: throw IllegalArgumentException("Proposed crop $key is invalid")
    val canonical = runCatching { value.canonicalSplitCropDecimal() }.getOrElse {
        throw IllegalArgumentException("Proposed crop $key is invalid")
    }
    require(raw == canonical) { "Proposed crop $key must use canonical decimals" }
    return value
}

private fun JsonObject.requiredUnwrappedString(key: String, maxLength: Int): String =
    optionalUnwrappedString(key, maxLength)
        ?: throw IllegalArgumentException("Proposed $key is missing")

private fun JsonObject.optionalUnwrappedString(key: String, maxLength: Int): String? {
    val raw = get(key) ?: return null
    val primitive = raw.unwrapValue() as? JsonPrimitive
        ?: throw IllegalArgumentException("Proposed $key is invalid")
    require(primitive.isString) { "Proposed $key is invalid" }
    return primitive.content.trim().takeIf(String::isNotEmpty)?.also {
        require(it.length <= maxLength) { "Proposed $key is too long" }
    }
}

private fun JsonElement.unwrapValue(): JsonElement {
    val wrapper = this as? JsonObject ?: return this
    require(wrapper.keys == setOf("value") || wrapper.keys == setOf("value", "confidence")) {
        "A proposed value wrapper is invalid"
    }
    wrapper["confidence"]?.let { raw ->
        val confidence = (raw as? JsonPrimitive)
            ?.takeIf { primitive -> !primitive.isString }
            ?.doubleOrNull
            ?: throw IllegalArgumentException("A proposed confidence is invalid")
        require(confidence.isFinite() && confidence in 0.0..1.0) {
            "A proposed confidence is invalid"
        }
    }
    return requireNotNull(wrapper["value"])
}

private fun JsonElement.unwrappedPositiveQuantity(): Int {
    val primitive = unwrapValue() as? JsonPrimitive
        ?: throw IllegalArgumentException("Proposed quantity is invalid")
    require(!primitive.isString) { "Proposed quantity is invalid" }
    return primitive.intOrNull?.also { value ->
        require(value in 1..1_000_000) { "Proposed quantity is invalid" }
    } ?: throw IllegalArgumentException("Proposed quantity is invalid")
}

private fun JsonElement.quantityAttribute(): Int? {
    val attributes =
        this as? JsonArray ?: throw IllegalArgumentException("Proposed attributes are invalid")
    require(attributes.size <= 50) { "Too many proposed attributes" }
    return attributes.firstNotNullOfOrNull { raw ->
        val attribute =
            raw as? JsonObject ?: throw IllegalArgumentException("Proposed attribute is invalid")
        require(attribute.keys.all { it in REVIEW_ATTRIBUTE_KEYS }) {
            "Proposed attribute has unsupported fields"
        }
        val key = (attribute["key"] as? JsonPrimitive)
            ?.takeIf(JsonPrimitive::isString)
            ?.contentOrNull
            ?.trim()
            ?.takeIf(String::isNotEmpty)
            ?.also { value ->
                require(value.length <= MAX_REVIEW_ATTRIBUTE_KEY_LENGTH) {
                    "Proposed attribute key is too long"
                }
            }
            ?: throw IllegalArgumentException("Proposed attribute key is invalid")
        attribute.validateOptionalAttributeMetadata()
        if (key != "quantity") return@firstNotNullOfOrNull null
        val value =
            attribute["value"] ?: throw IllegalArgumentException("Proposed quantity is invalid")
        if (value is JsonObject && "value" !in value.keys) {
            return@firstNotNullOfOrNull value.projectNestedQuantityValue()
        }
        value.unwrappedPositiveQuantity()
    }
}

private fun JsonObject.validateOptionalAttributeMetadata() {
    if ("value" !in keys) throw IllegalArgumentException("Proposed attribute value is invalid")
    validateAttributeMetadata()
}

private fun JsonObject.validateAttributeMetadata() {
    get("confidence")?.validateAttributeConfidence()
    get("unit")?.let { raw ->
        val unit = (raw as? JsonPrimitive)
            ?.takeIf(JsonPrimitive::isString)
            ?.contentOrNull
            ?.trim()
            ?.takeIf(String::isNotEmpty)
            ?: throw IllegalArgumentException("Proposed attribute unit is invalid")
        require(unit.length <= MAX_REVIEW_ATTRIBUTE_UNIT_LENGTH) {
            "Proposed attribute unit is too long"
        }
    }
}

private fun JsonObject.projectNestedQuantityValue(): Int? {
    require(keys.isNotEmpty() && keys.all { it in REVIEW_NESTED_QUANTITY_KEYS }) {
        "Proposed quantity is invalid"
    }
    validateAttributeMetadata()
    return get("quantity")?.unwrappedPositiveQuantity()
}

private fun JsonElement.validateAttributeConfidence() {
    val confidence = (this as? JsonPrimitive)
        ?.takeIf { primitive -> !primitive.isString }
        ?.doubleOrNull
        ?: throw IllegalArgumentException("A proposed attribute confidence is invalid")
    require(confidence.isFinite() && confidence in 0.0..1.0) {
        "A proposed attribute confidence is invalid"
    }
}

/**
 * These are known server-normalized proposal fields that Android does not edit yet.
 * Validate their bounded shape before discarding them so a future/hostile payload
 * cannot smuggle an unbounded nested surface through an otherwise actionable item.
 */
private fun JsonObject.requireKnownIgnoredFieldsAreBounded() {
    listOf("search_description", "transcription", "ocr_text").forEach { key ->
        optionalUnwrappedString(key, MAX_REVIEW_IGNORED_TEXT_LENGTH)
    }
    get("media_indices")?.let { raw ->
        val values =
            raw as? JsonArray
                ?: throw IllegalArgumentException("Proposed media indices are invalid")
        require(values.size <= MAX_REVIEW_MEDIA) { "Too many proposed media indices" }
        val indices = values.map { value ->
            val primitive = value as? JsonPrimitive
                ?: throw IllegalArgumentException("A proposed media index is invalid")
            require(!primitive.isString) { "A proposed media index is invalid" }
            primitive.intOrNull?.also { index ->
                require(index in 1..MAX_REVIEW_MEDIA) { "A proposed media index is invalid" }
            } ?: throw IllegalArgumentException("A proposed media index is invalid")
        }
        require(indices.distinct().size == indices.size) { "A proposed media index is repeated" }
    }
    get("tags")?.let { raw ->
        val tags = raw as? JsonArray ?: throw IllegalArgumentException("Proposed tags are invalid")
        require(tags.size <= 100) { "Too many proposed tags" }
        tags.forEach { tag ->
            val primitive = tag as? JsonPrimitive
                ?: throw IllegalArgumentException("A proposed tag is invalid")
            require(primitive.isString && primitive.content.length <= 200) {
                "A proposed tag is invalid"
            }
        }
    }
    get("taxonomy_paths")?.let { raw ->
        val paths =
            raw as? JsonArray ?: throw IllegalArgumentException("Proposed taxonomy is invalid")
        require(paths.size <= 100) { "Too many proposed taxonomy paths" }
        // Canonical normalized paths are either a string array or an object carrying
        // that array plus confidence. A compact serialized cap safely admits both.
        require(raw.toString().length <= MAX_REVIEW_IGNORED_TAXONOMY_CHARS) {
            "Proposed taxonomy is too large"
        }
    }
}

private fun canonicalReviewUuid(value: String, label: String): String {
    val trimmed = value.trim()
    require(UUID.fromString(trimmed).toString() == trimmed) { "Review $label identity is invalid" }
    return trimmed
}

private fun requireReviewKindKey(value: String) {
    require(isValidNodeKindKey(value)) { "Review kind is invalid" }
}

private const val MAX_REVIEW_IGNORED_TEXT_LENGTH = 100_000
private const val MAX_REVIEW_IGNORED_TAXONOMY_CHARS = 64 * 1024
private const val MAX_REVIEW_ITEM_CHARS = 768 * 1024
private const val MAX_REVIEW_MODEL_TITLE_LENGTH = 1_000
private const val MAX_REVIEW_ATTRIBUTE_KEY_LENGTH = 160
private const val MAX_REVIEW_ATTRIBUTE_UNIT_LENGTH = 40
private val REVIEW_ATTRIBUTE_KEYS = setOf("key", "value", "confidence", "unit")
private val REVIEW_NESTED_QUANTITY_KEYS = setOf("quantity", "unit", "confidence")
