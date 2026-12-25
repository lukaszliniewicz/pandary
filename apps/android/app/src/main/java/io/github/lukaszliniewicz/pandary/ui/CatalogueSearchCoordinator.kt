package io.github.lukaszliniewicz.pandary.ui

import io.github.lukaszliniewicz.pandary.data.search.CatalogueFilterValuesOutcome
import io.github.lukaszliniewicz.pandary.data.search.CatalogueFilterValuesRequest
import io.github.lukaszliniewicz.pandary.data.search.CatalogueImageSearchRequest
import io.github.lukaszliniewicz.pandary.data.search.CatalogueSearchMode
import io.github.lukaszliniewicz.pandary.data.search.CatalogueSearchOrigin
import io.github.lukaszliniewicz.pandary.data.search.CatalogueSearchOutcome
import io.github.lukaszliniewicz.pandary.data.search.CatalogueSearchRepository
import io.github.lukaszliniewicz.pandary.data.search.CatalogueSemanticSource
import io.github.lukaszliniewicz.pandary.data.search.CatalogueTextSearchRequest
import io.github.lukaszliniewicz.pandary.data.search.PandaryCatalogueSearchApi
import io.github.lukaszliniewicz.pandary.domain.CatalogueEntry
import io.github.lukaszliniewicz.pandary.domain.CataloguePropertyFilter
import io.github.lukaszliniewicz.pandary.domain.CatalogueScope
import io.github.lukaszliniewicz.pandary.domain.PandarySnapshot
import io.github.lukaszliniewicz.pandary.domain.filterCatalogueEntriesByCategory
import io.github.lukaszliniewicz.pandary.domain.filterCatalogueEntriesByCollection
import io.github.lukaszliniewicz.pandary.domain.filterCatalogueEntriesByProperties
import io.github.lukaszliniewicz.pandary.domain.mergeCatalogueEntries
import io.github.lukaszliniewicz.pandary.domain.searchCatalogueEntries
import io.github.lukaszliniewicz.pandary.domain.validateCatalogueFilters
import io.github.lukaszliniewicz.pandary.text.t
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

/** Owns Find's request lifetime; selected image bytes never enter Android saved state. */
internal class CatalogueSearchCoordinator(
    scope: CoroutineScope,
    private val repository: CatalogueSearchRepository,
    private val snapshot: () -> PandarySnapshot,
    private val corpus: () -> CatalogueCorpusState,
) {
    private val coroutineScope = scope
    private val mutableState = MutableStateFlow(CatalogueSearchUiState())
    val state = mutableState.asStateFlow()
    private var job: Job? = null
    private var generation = 0L
    private var retainedImage: RetainedImage? = null

    fun resetForWorkspace(workspaceId: String?, authorityKey: String?) {
        val current = mutableState.value
        if (current.active &&
            (current.workspaceId != workspaceId || current.authorityKey != authorityKey)
        ) {
            generation += 1
            job?.cancel()
            job = null
            retainedImage = null
            mutableState.value = CatalogueSearchUiState()
        }
    }

    fun searchText(
        query: String,
        mode: CatalogueSearchMode,
        semanticSources: Set<CatalogueSemanticSource>,
        scope: CatalogueScope,
        categoryId: String? = null,
        collectionId: String? = null,
        propertyFilters: List<CataloguePropertyFilter> = emptyList(),
        tag: String? = null,
    ) {
        validateCatalogueFilters(propertyFilters, tag).getOrThrow()
        retainedImage = null
        val current = snapshot()
        val archived = scope == CatalogueScope.Archived
        val request = CatalogueTextSearchRequest(
            query = query.trim().take(PandaryCatalogueSearchApi.MAX_TEXT_QUERY_CHARACTERS),
            mode = if (archived) CatalogueSearchMode.Lexical else mode,
            semanticSources = if (archived) emptySet() else semanticSources,
            categoryId = if (archived) null else categoryId,
            collectionId = if (archived) null else collectionId,
            propertyFilters = propertyFilters,
            tag = tag,
        )
        begin(
            current,
            CatalogueSearchUiState(
                active = true,
                workspaceId = current.workspaceId,
                authorityKey = current.authorityKey,
                query = request.query,
                mode = request.mode,
                semanticSources = request.semanticSources,
                scope = scope,
                categoryId = request.categoryId,
                collectionId = request.collectionId,
                propertyFilters = propertyFilters,
                tag = tag,
                loading = true,
                semanticState = if (request.mode == CatalogueSearchMode.Lexical) {
                    "not_requested"
                } else {
                    "pending"
                },
            ),
        ) { entries ->
            repository.searchText(request, scope, entries, current.workspaceId)
        }
    }

    fun searchImage(
        bytes: ByteArray,
        mediaType: String,
        imageName: String,
        scope: CatalogueScope,
        categoryId: String? = null,
        collectionId: String? = null,
        propertyFilters: List<CataloguePropertyFilter> = emptyList(),
        tag: String? = null,
    ) {
        if (scope == CatalogueScope.Archived) {
            searchText(
                "",
                CatalogueSearchMode.Lexical,
                emptySet(),
                scope,
                propertyFilters = propertyFilters,
                tag = tag,
            )
            return
        }
        require(bytes.isNotEmpty() && bytes.size <= PandaryCatalogueSearchApi.MAX_IMAGE_BYTES) {
            t("Choose a non-empty image no larger than 10 MB.")
        }
        validateCatalogueFilters(propertyFilters, tag).getOrThrow()
        val current = snapshot()
        val request = CatalogueImageSearchRequest(
            bytes = bytes,
            mediaType = mediaType,
            categoryId = categoryId,
            collectionId = collectionId,
            propertyFilters = propertyFilters,
            tag = tag,
        )
        retainedImage = RetainedImage(current.workspaceId, current.authorityKey, imageName, request)
        begin(
            current,
            CatalogueSearchUiState(
                active = true,
                workspaceId = current.workspaceId,
                authorityKey = current.authorityKey,
                scope = scope,
                categoryId = categoryId,
                collectionId = collectionId,
                propertyFilters = propertyFilters,
                tag = tag,
                imageName = imageName,
                retainedImageQuery = true,
                loading = true,
                semanticState = "pending",
            ),
        ) { entries ->
            repository.searchImage(request, scope, entries, current.workspaceId)
        }
    }

    fun refineImage(
        scope: CatalogueScope,
        categoryId: String?,
        collectionId: String?,
        propertyFilters: List<CataloguePropertyFilter>,
        tag: String?,
    ): Boolean {
        val image = retainedImage ?: return false
        val current = snapshot()
        if (image.workspaceId != current.workspaceId ||
            image.authorityKey != current.authorityKey
        ) {
            resetForWorkspace(current.workspaceId, current.authorityKey)
            return false
        }
        searchImage(
            image.request.bytes,
            image.request.mediaType,
            image.name,
            scope,
            categoryId,
            collectionId,
            propertyFilters,
            tag,
        )
        return true
    }

    private fun begin(
        current: PandarySnapshot,
        controls: CatalogueSearchUiState,
        request: suspend (List<CatalogueEntry>) -> CatalogueSearchOutcome,
    ) {
        job?.cancel()
        val requestGeneration = ++generation
        mutableState.value = controls
        job = coroutineScope.launch {
            try {
                val entries = currentCorpus(current, controls.scope)
                val preview = withContext(Dispatchers.Default) {
                    filterCatalogueEntriesByProperties(
                        filterCatalogueEntriesByCollection(
                            filterCatalogueEntriesByCategory(
                                searchCatalogueEntries(entries, controls.query, controls.scope),
                                controls.categoryId,
                            ),
                            controls.collectionId,
                        ),
                        controls.propertyFilters,
                        controls.tag,
                    )
                }
                if (!isCurrent(current, requestGeneration)) return@launch
                mutableState.value = controls.copy(entries = preview)
                val outcome = request(entries)
                if (!isCurrent(current, requestGeneration)) return@launch
                mutableState.value = mutableState.value.withOutcome(outcome)
            } catch (error: Exception) {
                if (error is CancellationException) throw error
                if (isCurrent(current, requestGeneration)) {
                    mutableState.value = mutableState.value.copy(
                        loading = false,
                        detail = error.message?.take(480) ?: t("Could not complete this search."),
                    )
                }
            }
        }
    }

    fun loadMore() {
        val search = mutableState.value
        if (search.scope == CatalogueScope.Archived || !search.active || search.loading) return
        val offset = search.nextOffset ?: return
        val current = snapshot()
        if (search.workspaceId != current.workspaceId ||
            search.authorityKey != current.authorityKey
        ) {
            return
        }
        val image = retainedImage
        if (search.imageName != null && image == null) return
        job?.cancel()
        val requestGeneration = ++generation
        mutableState.value = search.copy(loading = true, detail = t("Loading more server matches…"))
        job = coroutineScope.launch {
            try {
                val entries = currentCorpus(current, search.scope)
                val outcome = if (image != null && search.imageName != null) {
                    repository.searchImage(
                        image.request.copy(offset = offset),
                        search.scope,
                        entries,
                        current.workspaceId,
                    )
                } else {
                    repository.searchText(
                        CatalogueTextSearchRequest(
                            query = search.query,
                            mode = search.mode,
                            semanticSources = search.semanticSources,
                            categoryId = search.categoryId,
                            collectionId = search.collectionId,
                            propertyFilters = search.propertyFilters,
                            tag = search.tag,
                            offset = offset,
                        ),
                        search.scope,
                        entries,
                        current.workspaceId,
                    )
                }
                if (!isCurrent(current, requestGeneration)) return@launch
                if (outcome.origin in setOf(
                        CatalogueSearchOrigin.Server,
                        CatalogueSearchOrigin.ServerDegraded,
                    )
                ) {
                    val merged = withContext(Dispatchers.Default) {
                        mergeCataloguePages(search.entries, outcome.entries)
                    }
                    if (!isCurrent(current, requestGeneration)) return@launch
                    mutableState.value = search.withOutcome(outcome).copy(entries = merged)
                } else {
                    mutableState.value = search.copy(
                        loading = false,
                        detail = listOf(
                            t("Could not load more matches."),
                            outcome.detail.orEmpty(),
                        ).joinToString(" ").trim(),
                    )
                }
            } catch (error: Exception) {
                if (error is CancellationException) throw error
                if (isCurrent(current, requestGeneration)) {
                    mutableState.value = search.copy(
                        loading = false,
                        detail = t("Could not load more matches. Try again."),
                    )
                }
            }
        }
    }

    suspend fun filterValues(
        request: CatalogueFilterValuesRequest,
        scope: CatalogueScope,
    ): CatalogueFilterValuesOutcome {
        val current = snapshot()
        val entries = currentCorpus(current, scope)
        val outcome = repository.filterValues(request, scope, entries, current.workspaceId)
        val latest = snapshot()
        return if (latest.workspaceId == current.workspaceId &&
            latest.authorityKey == current.authorityKey
        ) {
            outcome
        } else {
            CatalogueFilterValuesOutcome(emptyList(), false, false)
        }
    }

    private suspend fun currentCorpus(
        current: PandarySnapshot,
        scope: CatalogueScope,
    ): List<CatalogueEntry> {
        val cached = corpus().takeIf {
            it.isReady && it.workspaceId == current.workspaceId &&
                it.authorityKey == current.authorityKey
        }
        return cached?.let {
            if (scope == CatalogueScope.Archived) it.archivedEntries else it.entries
        } ?: withContext(Dispatchers.Default) {
            mergeCatalogueEntries(
                current.captures,
                current.syncedNodes,
                archivedOnly = scope == CatalogueScope.Archived,
            )
        }
    }

    private fun isCurrent(current: PandarySnapshot, requestGeneration: Long): Boolean {
        val latest = snapshot()
        return generation == requestGeneration && current.workspaceId == latest.workspaceId &&
            current.authorityKey == latest.authorityKey
    }

    private fun CatalogueSearchUiState.withOutcome(outcome: CatalogueSearchOutcome) = copy(
        entries = outcome.entries,
        loading = false,
        origin = outcome.origin,
        appliedMode = outcome.appliedMode,
        semanticState = outcome.semanticState,
        detail = outcome.detail,
        hasMore = outcome.hasMore,
        nextOffset = outcome.nextOffset,
    )

    private data class RetainedImage(
        val workspaceId: String?,
        val authorityKey: String?,
        val name: String,
        val request: CatalogueImageSearchRequest,
    )
}
