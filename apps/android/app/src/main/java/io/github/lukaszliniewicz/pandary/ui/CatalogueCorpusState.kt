package io.github.lukaszliniewicz.pandary.ui

import io.github.lukaszliniewicz.pandary.domain.CatalogueEntry

data class CatalogueCorpusState(
    val workspaceId: String? = null,
    val authorityKey: String? = null,
    val entries: List<CatalogueEntry> = emptyList(),
    val archivedEntries: List<CatalogueEntry> = emptyList(),
    val isReady: Boolean = false,
)
