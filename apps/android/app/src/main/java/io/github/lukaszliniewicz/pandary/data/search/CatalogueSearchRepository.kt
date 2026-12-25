package io.github.lukaszliniewicz.pandary.data.search

import io.github.lukaszliniewicz.pandary.domain.CatalogueEntry
import io.github.lukaszliniewicz.pandary.domain.CatalogueScope
import io.github.lukaszliniewicz.pandary.domain.filterCatalogueEntriesByCategory
import io.github.lukaszliniewicz.pandary.domain.filterCatalogueEntriesByCollection
import io.github.lukaszliniewicz.pandary.domain.filterCatalogueEntriesByProperties
import io.github.lukaszliniewicz.pandary.domain.searchCatalogueEntries
import io.github.lukaszliniewicz.pandary.domain.validateCatalogueFilters
import io.github.lukaszliniewicz.pandary.sync.MobileSessionManager
import io.github.lukaszliniewicz.pandary.sync.PandaryApiException
import io.github.lukaszliniewicz.pandary.sync.StoredServerSession
import io.github.lukaszliniewicz.pandary.sync.clientForStoredServerSession
import io.github.lukaszliniewicz.pandary.text.t
import java.io.IOException
import java.net.SocketTimeoutException
import java.util.Locale
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import kotlinx.coroutines.withTimeoutOrNull
import kotlinx.serialization.json.JsonPrimitive

enum class CatalogueSearchOrigin {
    Server,
    ServerDegraded,
    LocalSignedOut,
    LocalOffline,
    LocalUnauthorized,
    LocalWorkspaceMismatch,
    LocalScopeOnly,
    LocalSemanticUnavailable,
    LocalServerError,
}

data class CatalogueSearchOutcome(
    val entries: List<CatalogueEntry>,
    val origin: CatalogueSearchOrigin,
    val requestedMode: String,
    val appliedMode: String,
    val semanticState: String,
    val detail: String? = null,
    val hasMore: Boolean = false,
    val nextOffset: Int? = null,
)

class CatalogueSearchRepository(
    private val activeSession: suspend () -> StoredServerSession?,
    private val refreshAfterUnauthorized: suspend (String) -> StoredServerSession?,
    private val apiFactory: (StoredServerSession) -> CatalogueSearchApi = { session ->
        PandaryCatalogueSearchApi(
            session.serverUrl,
            session.accessToken,
            client = clientForStoredServerSession(session),
            serverInstanceId = session.serverInstanceId,
        )
    },
    private val requestTimeoutMillis: Long = DEFAULT_REQUEST_TIMEOUT_MILLIS,
) {
    init {
        require(requestTimeoutMillis > 0) { "Catalogue search timeout must be positive" }
    }

    constructor(
        sessionManager: MobileSessionManager,
        apiFactory: (StoredServerSession) -> CatalogueSearchApi = { session ->
            PandaryCatalogueSearchApi(
                session.serverUrl,
                session.accessToken,
                client = clientForStoredServerSession(session),
                serverInstanceId = session.serverInstanceId,
            )
        },
    ) : this(
        activeSession = sessionManager::activeSession,
        refreshAfterUnauthorized = sessionManager::refreshAfterUnauthorized,
        apiFactory = apiFactory,
        requestTimeoutMillis = DEFAULT_REQUEST_TIMEOUT_MILLIS,
    )

    suspend fun searchText(
        request: CatalogueTextSearchRequest,
        scope: CatalogueScope,
        localCorpus: List<CatalogueEntry>,
        activeWorkspaceId: String?,
    ): CatalogueSearchOutcome {
        validateCatalogueFilters(request.propertyFilters, request.tag).getOrThrow()
        val fallback = withContext(Dispatchers.Default) {
            filterCatalogueEntriesByProperties(
                filterCatalogueEntriesByCollection(
                    filterCatalogueEntriesByCategory(
                        searchCatalogueEntries(localCorpus, request.query, scope),
                        request.categoryId,
                    ),
                    request.collectionId,
                ),
                request.propertyFilters,
                request.tag,
            )
        }
        if (scope in setOf(CatalogueScope.Unsent, CatalogueScope.Archived)) {
            return localScopeOutcome(
                entries = fallback,
                requestedMode = request.mode.wireValue,
                detail = if (scope == CatalogueScope.Archived) {
                    t(
                        "Archived records are cached on this phone, so no query was sent to the server.",
                    )
                } else {
                    t(
                        "Unsent captures live only on this phone, so no query was sent to the server.",
                    )
                },
            )
        }
        val response = when (
            val call = authenticatedCall(activeWorkspaceId) { api ->
                api.search(request.copy(scope = scope.serverScope))
            }
        ) {
            is AuthenticatedCall.Failure -> return localOutcome(
                entries = fallback,
                failure = call.failure,
                requestedMode = request.mode.wireValue,
            )

            is AuthenticatedCall.Success -> call.value
        }
        val semanticUnavailable = request.mode != CatalogueSearchMode.Lexical &&
            response.semanticState != "ready" && response.results.isEmpty()
        if (semanticUnavailable) {
            return CatalogueSearchOutcome(
                entries = fallback,
                origin = CatalogueSearchOrigin.LocalSemanticUnavailable,
                requestedMode = request.mode.wireValue,
                appliedMode = response.appliedMode,
                semanticState = response.semanticState,
                detail = response.semanticDetail
                    ?: t(
                        "Smart search is unavailable; showing the catalogue cached on this phone.",
                    ),
            )
        }
        return CatalogueSearchOutcome(
            entries = withContext(Dispatchers.Default) {
                mergeServerCatalogueResults(
                    response = response,
                    localCorpus = localCorpus,
                    query = request.query,
                    scope = scope,
                    categoryId = request.categoryId,
                    collectionId = request.collectionId,
                    propertyFilters = request.propertyFilters,
                    tag = request.tag,
                )
            },
            origin = if (response.semanticState in setOf("degraded", "unavailable")) {
                CatalogueSearchOrigin.ServerDegraded
            } else {
                CatalogueSearchOrigin.Server
            },
            requestedMode = request.mode.wireValue,
            appliedMode = response.appliedMode,
            semanticState = response.semanticState,
            detail = response.semanticDetail,
            hasMore = response.hasMore,
            nextOffset = response.nextOffset(),
        )
    }

    suspend fun searchImage(
        request: CatalogueImageSearchRequest,
        scope: CatalogueScope,
        localCorpus: List<CatalogueEntry>,
        activeWorkspaceId: String?,
    ): CatalogueSearchOutcome {
        validateCatalogueFilters(request.propertyFilters, request.tag).getOrThrow()
        val fallback = withContext(Dispatchers.Default) {
            filterCatalogueEntriesByProperties(
                filterCatalogueEntriesByCollection(
                    filterCatalogueEntriesByCategory(
                        searchCatalogueEntries(localCorpus, query = "", scope = scope),
                        request.categoryId,
                    ),
                    request.collectionId,
                ),
                request.propertyFilters,
                request.tag,
            )
        }
        if (scope in setOf(CatalogueScope.Unsent, CatalogueScope.Archived)) {
            return localScopeOutcome(
                entries = fallback,
                requestedMode = "image",
                detail = if (scope == CatalogueScope.Archived) {
                    t(
                        "Archived records are cached on this phone, so no image was sent to the server.",
                    )
                } else {
                    t(
                        "Photo similarity is not available until these captures sync; showing all unsent captures without uploading the selected image.",
                    )
                },
            )
        }
        val response = when (
            val call = authenticatedCall(activeWorkspaceId) { api ->
                api.searchByImage(request.copy(scope = scope.serverScope))
            }
        ) {
            is AuthenticatedCall.Failure -> return localOutcome(
                entries = fallback,
                failure = call.failure,
                requestedMode = "image",
            )

            is AuthenticatedCall.Success -> call.value
        }
        if (response.semanticState != "ready") {
            return CatalogueSearchOutcome(
                entries = fallback,
                origin = CatalogueSearchOrigin.LocalSemanticUnavailable,
                requestedMode = "image",
                appliedMode = response.appliedMode,
                semanticState = response.semanticState,
                detail = response.semanticDetail
                    ?: t(
                        "Photo search is unavailable; showing the catalogue cached on this phone.",
                    ),
            )
        }
        return CatalogueSearchOutcome(
            entries = withContext(Dispatchers.Default) {
                mergeServerCatalogueResults(
                    response = response,
                    localCorpus = localCorpus,
                    query = "",
                    scope = scope,
                    includeLocalPending = false,
                    categoryId = request.categoryId,
                    collectionId = request.collectionId,
                    propertyFilters = request.propertyFilters,
                    tag = request.tag,
                )
            },
            origin = CatalogueSearchOrigin.Server,
            requestedMode = "image",
            appliedMode = response.appliedMode,
            semanticState = response.semanticState,
            detail = response.semanticDetail,
            hasMore = response.hasMore,
            nextOffset = response.nextOffset(),
        )
    }

    suspend fun filterValues(
        request: CatalogueFilterValuesRequest,
        scope: CatalogueScope,
        localCorpus: List<CatalogueEntry>,
        activeWorkspaceId: String?,
    ): CatalogueFilterValuesOutcome {
        require(request.field == PROPERTY_FIELD || request.field == TAG_FIELD) {
            "Filter suggestions must target a property or tag."
        }
        val propertyField = request.field == PROPERTY_FIELD
        require(
            if (propertyField) {
                request.key != null && request.key.matches(CANONICAL_PROPERTY_KEY)
            } else {
                request.key == null
            },
        ) { "Property suggestions need a canonical key; tag suggestions do not use one." }
        require(
            request.query.codePointCount(0, request.query.length) <= MAX_FILTER_QUERY_CHARACTERS,
        ) {
            "Filter suggestion queries must be $MAX_FILTER_QUERY_CHARACTERS characters or fewer."
        }
        validateCatalogueFilters(request.propertyFilters, request.tag).getOrThrow()

        // The server does not exclude the requested dimension automatically.
        val effectiveRequest = request.copy(
            query = request.query.trim(),
            scope = scope.serverScope,
            propertyFilters = request.propertyFilters.filterNot { filter ->
                propertyField && filter.key == request.key
            },
            tag = if (propertyField) request.tag else null,
            limit = request.limit.coerceIn(
                MIN_FILTER_SUGGESTION_LIMIT,
                MAX_FILTER_SUGGESTION_LIMIT,
            ),
        )
        val baseCorpus = withContext(Dispatchers.Default) {
            filterCatalogueEntriesByProperties(
                filterCatalogueEntriesByCollection(
                    filterCatalogueEntriesByCategory(
                        searchCatalogueEntries(localCorpus, query = "", scope = scope),
                        request.categoryId,
                    ),
                    request.collectionId,
                ),
                effectiveRequest.propertyFilters,
                effectiveRequest.tag,
            )
        }
        val local = localFilterSuggestions(
            entries = baseCorpus,
            field = request.field,
            key = request.key,
            query = request.query,
            limit = effectiveRequest.limit,
        )
        if (scope in setOf(CatalogueScope.Unsent, CatalogueScope.Archived)) {
            return local
        }

        return when (
            val call = authenticatedCall(activeWorkspaceId) { api ->
                api.filterValues(effectiveRequest).also { response ->
                    validateFilterValuesResponse(response, effectiveRequest)
                }
            }
        ) {
            is AuthenticatedCall.Failure -> local

            is AuthenticatedCall.Success -> CatalogueFilterValuesOutcome(
                suggestions = call.value.suggestions,
                hasMore = call.value.hasMore,
                fromServer = true,
            )
        }
    }

    private fun localFilterSuggestions(
        entries: List<CatalogueEntry>,
        field: String,
        key: String?,
        query: String,
        limit: Int,
    ): CatalogueFilterValuesOutcome {
        val nodeIdsByValue = mutableMapOf<String, MutableSet<String>>()
        entries.forEach { entry ->
            val values = if (field == TAG_FIELD) {
                entry.tags
            } else {
                entry.attributeValues.asSequence()
                    .filter { attribute -> attribute.stableKey == key }
                    .mapNotNull { attribute ->
                        val primitive = attribute.value as? JsonPrimitive
                        primitive?.takeIf { value -> value.isString }?.content
                    }
                    .toList()
            }
            values.asSequence()
                .filter { value ->
                    value.isNotBlank() &&
                        value.codePointCount(0, value.length) <= MAX_FILTER_VALUE_CHARACTERS
                }
                .filter { value -> value.contains(query.trim(), ignoreCase = true) }
                .distinct()
                .forEach { value ->
                    nodeIdsByValue.getOrPut(value) { mutableSetOf() }.add(entry.id)
                }
        }
        val ordered = nodeIdsByValue.map { (value, nodeIds) ->
            RemoteCatalogueFilterSuggestion(value, nodeIds.size)
        }.sortedWith(
            compareByDescending<RemoteCatalogueFilterSuggestion> { suggestion -> suggestion.count }
                .thenBy { suggestion -> suggestion.value.lowercase(Locale.ROOT) }
                .thenBy(RemoteCatalogueFilterSuggestion::value),
        )
        return CatalogueFilterValuesOutcome(
            suggestions = ordered.take(limit),
            hasMore = ordered.size > limit,
            fromServer = false,
        )
    }

    private fun validateFilterValuesResponse(
        response: RemoteCatalogueFilterValues,
        request: CatalogueFilterValuesRequest,
    ) {
        require(response.field == request.field && response.key == request.key) {
            "Catalogue filter suggestions do not match the requested field."
        }
        require(response.suggestions.size <= request.limit) {
            "Catalogue returned too many filter suggestions."
        }
        val values = response.suggestions.map(RemoteCatalogueFilterSuggestion::value)
        require(values.distinct().size == values.size) {
            "Catalogue returned duplicate filter suggestions."
        }
        require(
            response.suggestions.all { suggestion ->
                suggestion.value.isNotBlank() &&
                    suggestion.value.codePointCount(0, suggestion.value.length) <=
                    MAX_FILTER_VALUE_CHARACTERS &&
                    suggestion.count > 0
            },
        ) { "Catalogue returned an invalid filter suggestion." }
    }

    private suspend fun <T> authenticatedCall(
        activeWorkspaceId: String?,
        operation: suspend (CatalogueSearchApi) -> T,
    ): AuthenticatedCall<T> = withTimeoutOrNull(requestTimeoutMillis) {
        authenticatedCallWithinTimeout(activeWorkspaceId, operation)
    } ?: AuthenticatedCall.Failure(FallbackFailure.Offline(timeout = true))

    private suspend fun <T> authenticatedCallWithinTimeout(
        activeWorkspaceId: String?,
        operation: suspend (CatalogueSearchApi) -> T,
    ): AuthenticatedCall<T> {
        val initial = try {
            activeSession()
        } catch (error: Throwable) {
            if (error is CancellationException) throw error
            return AuthenticatedCall.Failure(FallbackFailure.from(error))
        } ?: return AuthenticatedCall.Failure(FallbackFailure.SignedOut)
        workspaceFailure(initial, activeWorkspaceId)?.let {
            return AuthenticatedCall.Failure(it)
        }
        return try {
            AuthenticatedCall.Success(operation(apiFactory(initial)))
        } catch (error: PandaryApiException) {
            if (error.statusCode != 401) {
                AuthenticatedCall.Failure(FallbackFailure.from(error))
            } else {
                retryAfterUnauthorized(initial, activeWorkspaceId, operation)
            }
        } catch (error: Throwable) {
            if (error is CancellationException) throw error
            AuthenticatedCall.Failure(FallbackFailure.from(error))
        }
    }

    private fun localScopeOutcome(
        entries: List<CatalogueEntry>,
        requestedMode: String,
        detail: String,
    ): CatalogueSearchOutcome = CatalogueSearchOutcome(
        entries = entries,
        origin = CatalogueSearchOrigin.LocalScopeOnly,
        requestedMode = requestedMode,
        appliedMode = "local",
        semanticState = "not_requested",
        detail = detail,
    )

    private suspend fun <T> retryAfterUnauthorized(
        initial: StoredServerSession,
        activeWorkspaceId: String?,
        operation: suspend (CatalogueSearchApi) -> T,
    ): AuthenticatedCall<T> {
        val refreshed = try {
            refreshAfterUnauthorized(initial.accessToken)
        } catch (error: Throwable) {
            if (error is CancellationException) throw error
            return AuthenticatedCall.Failure(FallbackFailure.from(error))
        } ?: return AuthenticatedCall.Failure(FallbackFailure.Unauthorized)
        workspaceFailure(refreshed, activeWorkspaceId)?.let {
            return AuthenticatedCall.Failure(it)
        }
        return try {
            AuthenticatedCall.Success(operation(apiFactory(refreshed)))
        } catch (error: Throwable) {
            if (error is CancellationException) throw error
            AuthenticatedCall.Failure(FallbackFailure.from(error))
        }
    }

    private fun workspaceFailure(
        session: StoredServerSession,
        activeWorkspaceId: String?,
    ): FallbackFailure? = if (
        activeWorkspaceId.isNullOrBlank() ||
        session.workspaceId.isBlank() ||
        session.workspaceId != activeWorkspaceId
    ) {
        FallbackFailure.WorkspaceMismatch
    } else {
        null
    }

    private fun localOutcome(
        entries: List<CatalogueEntry>,
        failure: FallbackFailure,
        requestedMode: String,
    ): CatalogueSearchOutcome = CatalogueSearchOutcome(
        entries = entries,
        origin = when (failure) {
            FallbackFailure.SignedOut -> CatalogueSearchOrigin.LocalSignedOut
            FallbackFailure.Unauthorized -> CatalogueSearchOrigin.LocalUnauthorized
            FallbackFailure.WorkspaceMismatch -> CatalogueSearchOrigin.LocalWorkspaceMismatch
            is FallbackFailure.Offline -> CatalogueSearchOrigin.LocalOffline
            is FallbackFailure.ServerError -> CatalogueSearchOrigin.LocalServerError
        },
        requestedMode = requestedMode,
        appliedMode = "local",
        semanticState = "unavailable",
        detail = when (failure) {
            FallbackFailure.SignedOut ->
                t("Sign in to search the server; showing this phone's catalogue.")

            FallbackFailure.Unauthorized ->
                t("The server session expired; showing this phone's catalogue.")

            FallbackFailure.WorkspaceMismatch ->
                t("The active server and local workspaces do not match; server search was blocked.")

            is FallbackFailure.Offline -> if (failure.timeout) {
                t("The server search timed out; showing this phone's catalogue.")
            } else {
                t("The server is unreachable; showing this phone's catalogue.")
            }

            is FallbackFailure.ServerError -> if (failure.statusCode != null) {
                t(
                    "Server search failed (HTTP {status}); showing this phone's catalogue.",
                    "status" to failure.statusCode,
                )
            } else {
                t(
                    "Server search failed (invalid response); showing this phone's catalogue.",
                )
            }
        },
    )

    private sealed interface AuthenticatedCall<out T> {
        data class Success<T>(val value: T) : AuthenticatedCall<T>
        data class Failure(val failure: FallbackFailure) : AuthenticatedCall<Nothing>
    }

    private sealed interface FallbackFailure {
        data object SignedOut : FallbackFailure
        data object Unauthorized : FallbackFailure
        data object WorkspaceMismatch : FallbackFailure
        data class Offline(val timeout: Boolean) : FallbackFailure
        data class ServerError(val statusCode: String?) : FallbackFailure

        companion object {
            fun from(error: Throwable): FallbackFailure = when {
                error is PandaryApiException && error.statusCode in setOf(401, 403) -> Unauthorized

                error is PandaryApiException -> ServerError(error.statusCode.toString())

                error !is IOException -> ServerError(null)

                else -> Offline(
                    timeout = error is SocketTimeoutException ||
                        error.cause is SocketTimeoutException ||
                        error.message?.contains("timeout", ignoreCase = true) == true,
                )
            }
        }
    }

    private companion object {
        const val DEFAULT_REQUEST_TIMEOUT_MILLIS = 12_000L
        const val PROPERTY_FIELD = "property"
        const val TAG_FIELD = "tag"
        const val MAX_FILTER_QUERY_CHARACTERS = 200
        const val MAX_FILTER_VALUE_CHARACTERS = 200
        const val MIN_FILTER_SUGGESTION_LIMIT = 1
        const val MAX_FILTER_SUGGESTION_LIMIT = 50
        val CANONICAL_PROPERTY_KEY = Regex("^[a-z0-9][a-z0-9_-]{0,79}$")
    }
}

internal val CatalogueScope.serverScope: CatalogueServerScope?
    get() = when (this) {
        CatalogueScope.Everything -> null
        CatalogueScope.Items -> CatalogueServerScope.Items
        CatalogueScope.Places -> CatalogueServerScope.Places
        CatalogueScope.Photos -> CatalogueServerScope.Photos
        CatalogueScope.Notes -> CatalogueServerScope.Notes
        CatalogueScope.Unsent -> null
        CatalogueScope.Archived -> null
    }

private fun RemoteCatalogueSearchResponse.nextOffset(): Int? = if (hasMore) offset + limit else null
