package io.github.lukaszliniewicz.pandary.data.search

import io.github.lukaszliniewicz.pandary.domain.CataloguePropertyFilter
import kotlinx.serialization.EncodeDefault
import kotlinx.serialization.ExperimentalSerializationApi
import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject

enum class CatalogueSearchMode(val wireValue: String) {
    Lexical("lexical"),
    Hybrid("hybrid"),
    Semantic("semantic"),
}

enum class CatalogueSemanticSource(val wireValue: String) {
    Description("description"),
    Image("image"),
}

enum class CatalogueServerScope(val wireValue: String) {
    Items("items"),
    Places("places"),
    Photos("photos"),
    Notes("notes"),
}

data class CatalogueTextSearchRequest(
    val query: String,
    val mode: CatalogueSearchMode = CatalogueSearchMode.Lexical,
    val semanticSources: Set<CatalogueSemanticSource> = CatalogueSemanticSource.entries.toSet(),
    val scope: CatalogueServerScope? = null,
    val categoryId: String? = null,
    val collectionId: String? = null,
    val limit: Int = 100,
    val offset: Int = 0,
    val propertyFilters: List<CataloguePropertyFilter> = emptyList(),
    val tag: String? = null,
)

data class CatalogueImageSearchRequest(
    val bytes: ByteArray,
    val mediaType: String,
    val locationId: String? = null,
    val kind: String? = null,
    val recordState: String? = null,
    val includeArchived: Boolean = false,
    val scope: CatalogueServerScope? = null,
    val categoryId: String? = null,
    val collectionId: String? = null,
    val limit: Int = 100,
    val offset: Int = 0,
    val propertyFilters: List<CataloguePropertyFilter> = emptyList(),
    val tag: String? = null,
)

interface CatalogueSearchApi {
    suspend fun search(request: CatalogueTextSearchRequest): RemoteCatalogueSearchResponse
    suspend fun searchByImage(request: CatalogueImageSearchRequest): RemoteCatalogueSearchResponse

    suspend fun filterValues(request: CatalogueFilterValuesRequest): RemoteCatalogueFilterValues =
        throw UnsupportedOperationException("Catalogue filter suggestions are unavailable")
}

data class CatalogueFilterValuesRequest(
    val field: String = "property",
    val key: String? = null,
    val query: String = "",
    val scope: CatalogueServerScope? = null,
    val categoryId: String? = null,
    val collectionId: String? = null,
    val propertyFilters: List<CataloguePropertyFilter> = emptyList(),
    val tag: String? = null,
    val limit: Int = 20,
)

@Serializable
data class RemoteCatalogueFilterSuggestion(val value: String, val count: Int)

@Serializable
data class RemoteCatalogueFilterValues(
    val field: String,
    val key: String? = null,
    val suggestions: List<RemoteCatalogueFilterSuggestion>,
    @SerialName("has_more") val hasMore: Boolean = false,
)

data class CatalogueFilterValuesOutcome(
    val suggestions: List<RemoteCatalogueFilterSuggestion>,
    val hasMore: Boolean,
    val fromServer: Boolean,
)

@Serializable
data class RemoteCatalogueSearchResponse(
    val query: String? = null,
    @SerialName("requested_mode") val requestedMode: String,
    @SerialName("applied_mode") val appliedMode: String,
    @SerialName("semantic_state") val semanticState: String,
    @SerialName("semantic_model_revision_id") val semanticModelRevisionId: String? = null,
    @SerialName("semantic_detail") val semanticDetail: String? = null,
    val results: List<RemoteCatalogueSearchResult> = emptyList(),
    val limit: Int,
    val offset: Int,
    @SerialName("has_more") val hasMore: Boolean,
)

@Serializable
data class RemoteCatalogueSearchResult(
    val id: String,
    @SerialName("parent_id") val parentId: String? = null,
    val kind: RemoteCatalogueKind,
    val title: String? = null,
    val description: String? = null,
    @SerialName("record_state") val recordState: String,
    val version: Int,
    @SerialName("is_part") val isPart: Boolean = false,
    val breadcrumb: List<RemoteCatalogueBreadcrumb> = emptyList(),
    @SerialName("representative_media_id") val representativeMediaId: String? = null,
    @SerialName("matched_media_id") val matchedMediaId: String? = null,
    @SerialName("taxonomy_paths") val taxonomyPaths: List<JsonElement> = emptyList(),
    val attributes: JsonObject = JsonObject(emptyMap()),
    @SerialName("attribute_units") val attributeUnits: Map<String, String> = emptyMap(),
    val tags: List<JsonElement> = emptyList(),
    val bibliographic: JsonObject = JsonObject(emptyMap()),
    val score: Double = 0.0,
    @SerialName("match_reasons") val matchReasons: List<String> = emptyList(),
    val collections: List<RemoteCatalogueCollection> = emptyList(),
    @SerialName("created_at") val createdAt: String,
    @SerialName("updated_at") val updatedAt: String,
)

@Serializable
data class RemoteCatalogueCollection(
    val id: String,
    @SerialName("display_name") val displayName: String,
    val revision: Int = 1,
    @SerialName("archived_at") val archivedAt: String? = null,
)

@Serializable
data class RemoteCatalogueKind(
    val id: String,
    val key: String,
    @SerialName("display_name") val displayName: String,
    val icon: String? = null,
    @SerialName("suggests_children") val suggestsChildren: Boolean = false,
    @SerialName("label_by_default") val labelByDefault: Boolean = false,
    @SerialName("usually_portable") val usuallyPortable: Boolean = false,
    @SerialName("is_structural") val isStructural: Boolean = false,
)

@Serializable
data class RemoteCatalogueBreadcrumb(
    val id: String,
    val name: String? = null,
    @SerialName("kind_key") val kindKey: String,
)

@Serializable
@OptIn(ExperimentalSerializationApi::class)
internal data class CatalogueImageSearchPayload(
    @SerialName("media_type") val mediaType: String,
    @SerialName("base64_data") val base64Data: String,
    @SerialName("location_id") val locationId: String? = null,
    val kind: String? = null,
    val state: String? = null,
    @SerialName("include_archived") val includeArchived: Boolean = false,
    val scope: String? = null,
    @SerialName("category_id") val categoryId: String? = null,
    @SerialName("collection_id") val collectionId: String? = null,
    val limit: Int = 100,
    val offset: Int = 0,
    @EncodeDefault(EncodeDefault.Mode.NEVER)
    @SerialName("property_filters") val propertyFilters: List<CataloguePropertyFilter> =
        emptyList(),
    @EncodeDefault(EncodeDefault.Mode.NEVER) val tag: String? = null,
)
