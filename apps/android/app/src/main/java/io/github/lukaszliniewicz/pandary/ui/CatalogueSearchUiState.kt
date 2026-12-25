package io.github.lukaszliniewicz.pandary.ui

import io.github.lukaszliniewicz.pandary.data.search.CatalogueSearchMode
import io.github.lukaszliniewicz.pandary.data.search.CatalogueSearchOrigin
import io.github.lukaszliniewicz.pandary.data.search.CatalogueSemanticSource
import io.github.lukaszliniewicz.pandary.domain.CatalogueEntry
import io.github.lukaszliniewicz.pandary.domain.CataloguePropertyFilter
import io.github.lukaszliniewicz.pandary.domain.CatalogueScope

data class CatalogueSearchUiState(
    val active: Boolean = false,
    val workspaceId: String? = null,
    val authorityKey: String? = null,
    val query: String = "",
    val mode: CatalogueSearchMode = CatalogueSearchMode.Lexical,
    val semanticSources: Set<CatalogueSemanticSource> = CatalogueSemanticSource.entries.toSet(),
    val scope: CatalogueScope = CatalogueScope.Everything,
    val categoryId: String? = null,
    val collectionId: String? = null,
    val imageName: String? = null,
    val retainedImageQuery: Boolean = false,
    val propertyFilters: List<CataloguePropertyFilter> = emptyList(),
    val tag: String? = null,
    val entries: List<CatalogueEntry> = emptyList(),
    val loading: Boolean = false,
    val origin: CatalogueSearchOrigin? = null,
    val appliedMode: String = "local",
    val semanticState: String = "not_requested",
    val detail: String? = null,
    val hasMore: Boolean = false,
    val nextOffset: Int? = null,
)
