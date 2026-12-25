package io.github.lukaszliniewicz.pandary.data.search

import io.github.lukaszliniewicz.pandary.domain.CatalogueAttributeValue
import io.github.lukaszliniewicz.pandary.domain.CatalogueCategoryAssignment
import io.github.lukaszliniewicz.pandary.domain.CatalogueCollection
import io.github.lukaszliniewicz.pandary.domain.CatalogueEntry
import io.github.lukaszliniewicz.pandary.domain.CatalogueEntrySource
import io.github.lukaszliniewicz.pandary.domain.CatalogueFact
import io.github.lukaszliniewicz.pandary.domain.CataloguePropertyFilter
import io.github.lukaszliniewicz.pandary.domain.CatalogueScope
import io.github.lukaszliniewicz.pandary.domain.CatalogueTitleSource
import io.github.lukaszliniewicz.pandary.domain.RecordState
import io.github.lukaszliniewicz.pandary.domain.filterCatalogueEntriesByProperties
import io.github.lukaszliniewicz.pandary.domain.searchCatalogueEntries
import java.time.Instant
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.intOrNull

internal fun mergeServerCatalogueResults(
    response: RemoteCatalogueSearchResponse,
    localCorpus: List<CatalogueEntry>,
    query: String,
    scope: CatalogueScope,
    includeLocalPending: Boolean = true,
    categoryId: String? = null,
    collectionId: String? = null,
    propertyFilters: List<CataloguePropertyFilter> = emptyList(),
    tag: String? = null,
): List<CatalogueEntry> {
    val localById = localCorpus.associateBy(CatalogueEntry::id)
    val projected = response.results
        .map { remote -> remote.toCatalogueEntry(localById[remote.id]) }
        // The server already applied a scope it knows. Re-checking it here would use
        // local-only evidence (a Notes match needs no cached note), so only the scopes
        // the server cannot apply are filtered on the phone.
        .let { entries ->
            if (scope.serverScope != null) {
                entries
            } else {
                searchCatalogueEntries(entries, query = "", scope = scope)
            }
        }
        .toMutableList()
    val seen = projected.mapTo(mutableSetOf(), CatalogueEntry::id)

    val localRemainder = localCorpus.asSequence().filter { local ->
        local.id !in seen && includeLocalPending && local.source == CatalogueEntrySource.Local
    }
    val filteredRemainder = filterCatalogueEntriesByProperties(
        searchCatalogueEntries(
            localRemainder.toList(),
            query = query,
            scope = scope,
        ).filter { entry ->
            (
                categoryId == null || entry.categories.any { category ->
                    category.isCanonical && category.categoryId == categoryId
                }
                ) && (
                collectionId == null || entry.collections.any { collection ->
                    // A collection filter is an active-membership filter. Historical
                    // memberships remain visible on a detail but are never search hits.
                    collection.id == collectionId && collection.archivedAt == null
                }
                )
        },
        filters = propertyFilters,
        tag = tag,
    )
    projected += filteredRemainder
    return projected
}

private fun RemoteCatalogueSearchResult.toCatalogueEntry(local: CatalogueEntry?): CatalogueEntry {
    val facts = attributes.mapNotNull { (key, value) ->
        value.displayValue()?.let { rendered ->
            CatalogueFact(key = key, label = displayKey(key), value = rendered)
        }
    }
    val tags = tags.mapNotNull(JsonElement::tagName).distinct()
    val taxonomy = taxonomyPaths.mapNotNull(JsonElement::displayValue)
    val categories = taxonomyPaths.mapNotNull(JsonElement::toCategoryAssignment)
    val bibliography = bibliographic.values.mapNotNull(JsonElement::displayValue)
    val path = breadcrumb
        .dropLastWhile { part -> part.id == id }
        .mapNotNull { part -> part.name?.trim()?.takeIf(String::isNotEmpty) }
        .joinToString(" › ")
    val quantity = attributes["quantity"]?.asInt()
        ?: attributes["declared_quantity"]?.asInt()
        ?: local?.quantity
    val serverTitle = title?.trim()?.takeIf(String::isNotEmpty)
    val serverEntry = CatalogueEntry(
        id = id,
        source = CatalogueEntrySource.Canonical,
        title = serverTitle ?: "Untitled ${kind.displayName.lowercase()}",
        // The server's search title includes unreviewed proposals; only the cached
        // detail can tell, so a matching cached suggestion keeps its marker.
        titleSource = when {
            serverTitle == null -> CatalogueTitleSource.Placeholder

            local?.titleSource == CatalogueTitleSource.Suggested && local.title == serverTitle ->
                CatalogueTitleSource.Suggested

            else -> CatalogueTitleSource.Accepted
        },
        kindKey = kind.key,
        kindLabel = kind.displayName,
        state = RecordState.ofServer(recordState),
        locationBreadcrumb = path.ifBlank { local?.locationBreadcrumb.orEmpty() },
        description = description?.trim()?.takeIf(String::isNotEmpty),
        localNote = local?.localNote,
        quantity = quantity,
        quantityIsCanonical = local?.quantityIsCanonical == true,
        localPhotoPath = local?.localPhotoPath,
        representativeMediaId = matchedMediaId ?: representativeMediaId,
        representativeMediaUrl = local
            ?.takeIf { entry -> entry.representativeMediaId == representativeMediaId }
            ?.representativeMediaUrl,
        audioPath = local?.audioPath,
        labels = local?.labels.orEmpty(),
        tags = tags,
        facts = facts,
        attributeValues = attributes.mapNotNull { (key, value) ->
            val primitive = value as? JsonPrimitive ?: return@mapNotNull null
            if (primitive === JsonNull) return@mapNotNull null
            CatalogueAttributeValue(
                stableKey = key,
                displayName = displayKey(key),
                value = primitive,
                unit = attributeUnits[key]?.trim()?.takeIf(String::isNotEmpty),
            )
        },
        categories = categories,
        collections = collections.map { collection ->
            CatalogueCollection(
                id = collection.id,
                displayName = collection.displayName,
                revision = collection.revision,
                archivedAt = collection.archivedAt,
            )
        },
        searchTerms = (
            taxonomy + bibliography + local?.searchTermsWithoutCategories().orEmpty()
            ).distinct(),
        sortTimestamp = parseInstant(updatedAt),
        score = score,
        matchReasons = matchReasons,
        isStructural = kind.isStructural,
        // Codes belong to the record, not to a search response; reuse the cached
        // projection's exact code data for a paired row rather than inventing one.
        isContainer = local?.isContainer == true,
        isPart = isPart,
        keptBeforeId = local?.keptBeforeId,
        leftAs = local?.leftAs,
        code = local?.code,
        formerCodes = local?.formerCodes.orEmpty(),
        // The search response deliberately has no observations. Preserve note evidence
        // only when this row is paired with its cached canonical projection.
        canonicalObservationNotes = local?.canonicalObservationNotes.orEmpty(),
        canonicalObservationEvidence = local?.canonicalObservationEvidence.orEmpty(),
        canonicalObservationNoteCount = local?.canonicalObservationNoteCount ?: 0,
        canonicalObservationNotesArePartial = local?.canonicalObservationNotesArePartial ?: false,
        processingObservationIds = local?.processingObservationIds.orEmpty(),
        parentId = local?.parentId,
        lineageEvents = local?.lineageEvents.orEmpty(),
        lineageEventCount = local?.lineageEventCount ?: 0,
        evidenceImages = local?.evidenceImages.orEmpty(),
        evidenceImageCount = local?.evidenceImageCount ?: 0,
        evidenceAudio = local?.evidenceAudio.orEmpty(),
        evidenceAudioCount = local?.evidenceAudioCount ?: 0,
        transcriptHistory = local?.transcriptHistory.orEmpty(),
        transcriptHistoryCount = local?.transcriptHistoryCount ?: 0,
        transcriptHistoryTruncated = local?.transcriptHistoryTruncated ?: false,
        transcriptHistoryIsPartial = local?.transcriptHistoryIsPartial ?: false,
        representativeMediaSource = local?.representativeMediaSource,
        cropDerivativeStatus = local?.cropDerivativeStatus,
        // A server result paired with any current local projection is not genuinely
        // remote-only.  If it later vanishes from both Room corpora, Find must not
        // resurrect its old saved card after a delete acknowledgement.
        isCachedCanonical = local != null,
    )
    return if (local == null) {
        serverEntry
    } else {
        serverEntry.copy(
            labels = (serverEntry.labels + local.labels).distinct(),
            tags = (serverEntry.tags + local.tags).distinct(),
            facts = (serverEntry.facts + local.facts)
                .distinctBy { fact -> fact.key to fact.value },
            sortTimestamp = maxOf(serverEntry.sortTimestamp, local.sortTimestamp),
        )
    }
}

private fun CatalogueEntry.searchTermsWithoutCategories(): List<String> {
    val categoryTerms = categories
        .flatMap { category -> category.fullPath + category.displayName + category.pathLabel }
        .toSet()
    return searchTerms.filterNot(categoryTerms::contains)
}

private fun JsonElement.tagName(): String? = when (this) {
    is JsonPrimitive -> contentOrNull?.trim()?.takeIf(String::isNotEmpty)
    is JsonObject -> (get("name") ?: get("display_name") ?: get("value"))?.displayValue()
    else -> null
}

private fun JsonElement.toCategoryAssignment(): CatalogueCategoryAssignment? = when (this) {
    is JsonPrimitive -> contentOrNull?.trim()?.takeIf(String::isNotEmpty)?.let { path ->
        val parts = path.split("/").map(String::trim).filter(String::isNotEmpty)
        CatalogueCategoryAssignment(
            categoryId = null,
            stableKey = null,
            displayName = parts.lastOrNull() ?: path,
            fullPath = parts.ifEmpty { listOf(path) },
            governanceState = "governed",
            isCanonical = true,
        )
    }

    is JsonObject -> {
        val path = (get("full_path") as? JsonArray)
            ?.mapNotNull { part -> (part as? JsonPrimitive)?.contentOrNull?.trim() }
            ?.filter(String::isNotEmpty)
            .orEmpty()
        val displayName = (get("display_name") ?: get("name"))?.displayValue()
            ?: path.lastOrNull()
            ?: return null
        val reviewState = (get("review_state") as? JsonPrimitive)?.contentOrNull
            ?.trim()?.lowercase()
        val governanceState = (get("governance_state") as? JsonPrimitive)?.contentOrNull
        val archivedAt = (get("archived_at") as? JsonPrimitive)?.contentOrNull
        val accepted = reviewState == null || reviewState in setOf("accepted", "edited")
        val isCanonical = accepted && archivedAt == null &&
            governanceState?.equals("governed", ignoreCase = true) != false
        CatalogueCategoryAssignment(
            categoryId = (get("category_id") ?: get("taxon_id") ?: get("id"))
                .let { value -> (value as? JsonPrimitive)?.contentOrNull },
            stableKey = (get("stable_key") as? JsonPrimitive)?.contentOrNull,
            displayName = displayName,
            fullPath = path.ifEmpty { listOf(displayName) },
            archivedAt = archivedAt,
            governanceState = governanceState,
            origin = (get("origin") as? JsonPrimitive)?.contentOrNull,
            reviewState = reviewState,
            isCanonical = isCanonical,
            isHistorical = accepted && !isCanonical,
        )
    }

    else -> null
}

private fun JsonElement?.asInt(): Int? = when (this) {
    is JsonPrimitive -> intOrNull ?: contentOrNull?.toDoubleOrNull()
        ?.takeIf { number -> number % 1.0 == 0.0 }
        ?.toInt()

    is JsonObject -> (get("value") ?: get("amount"))?.asInt()

    else -> null
}

private fun JsonElement?.displayValue(): String? = when (this) {
    null, JsonNull -> null

    is JsonPrimitive -> contentOrNull?.trim()?.takeIf(String::isNotEmpty)

    is JsonArray -> mapNotNull(JsonElement::displayValue)
        .joinToString(", ")
        .takeIf(String::isNotEmpty)

    is JsonObject -> (get("name") ?: get("display_name") ?: get("value"))?.displayValue()
}

private fun displayKey(key: String): String = key
    .replace('-', ' ')
    .replace('_', ' ')
    .replaceFirstChar { character ->
        if (character.isLowerCase()) character.titlecase() else character.toString()
    }

private fun parseInstant(value: String): Long = runCatching {
    Instant.parse(value).toEpochMilli()
}.getOrDefault(0L)
