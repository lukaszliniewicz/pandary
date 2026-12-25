package io.github.lukaszliniewicz.pandary.ui

import androidx.compose.material3.Button
import androidx.compose.material3.Text
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveableStateHolder
import androidx.compose.runtime.setValue
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.SemanticsProperties
import androidx.compose.ui.test.SemanticsMatcher
import androidx.compose.ui.test.assert
import androidx.compose.ui.test.assertHasClickAction
import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.assertIsSelected
import androidx.compose.ui.test.assertTextContains
import androidx.compose.ui.test.hasText
import androidx.compose.ui.test.isDisplayed
import androidx.compose.ui.test.junit4.v2.createComposeRule
import androidx.compose.ui.test.onAllNodesWithTag
import androidx.compose.ui.test.onAllNodesWithText
import androidx.compose.ui.test.onNodeWithTag
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import androidx.compose.ui.test.performScrollTo
import androidx.compose.ui.test.performScrollToNode
import androidx.compose.ui.test.performTextReplacement
import io.github.lukaszliniewicz.pandary.data.category.CategoryFilterOption
import io.github.lukaszliniewicz.pandary.data.search.CatalogueSearchMode
import io.github.lukaszliniewicz.pandary.data.search.CatalogueSemanticSource
import io.github.lukaszliniewicz.pandary.domain.CatalogueCategoryAssignment
import io.github.lukaszliniewicz.pandary.domain.CatalogueEntry
import io.github.lukaszliniewicz.pandary.domain.CatalogueEntrySource
import io.github.lukaszliniewicz.pandary.domain.CatalogueScope
import io.github.lukaszliniewicz.pandary.domain.RecordState
import io.github.lukaszliniewicz.pandary.ui.screens.CatalogueScreen
import io.github.lukaszliniewicz.pandary.ui.theme.PandaryTheme
import java.util.concurrent.atomic.AtomicInteger
import java.util.concurrent.atomic.AtomicReference
import org.junit.Assert.assertEquals
import org.junit.Before
import org.junit.Rule
import org.junit.Test

class CatalogueScreenTest {
    @Before
    fun keepDisposableWindowAwake() {
        keepAuditActivityAwake()
    }

    @get:Rule
    val compose = createComposeRule()

    @Test
    fun newlySavedLocalCaptureAppearsWithoutReplacingAnExistingMatchingSearch() {
        var entries by mutableStateOf(emptyList<CatalogueEntry>())
        val searches = AtomicInteger()
        val fresh = entry("new-local", "Fresh capture").copy(source = CatalogueEntrySource.Local)
        compose.setContent {
            PandaryTheme {
                CatalogueScreen(
                    workspaceId = "workspace-a",
                    entries = entries,
                    searchState = CatalogueSearchUiState(
                        active = true,
                        workspaceId = "workspace-a",
                        mode = CatalogueSearchMode.Hybrid,
                        semanticSources = CatalogueSemanticSource.entries.toSet(),
                        entries = emptyList(),
                    ),
                    onSearch = { _, _, _, _ -> searches.incrementAndGet() },
                    onImageSearch = { _, _, _, _ -> },
                    onLoadMore = {},
                    onMessage = {},
                )
            }
        }
        compose.runOnIdle { entries = listOf(fresh) }
        compose.waitUntil(timeoutMillis = 2_000) {
            compose.onAllNodesWithTag("catalogue-entry-new-local")
                .fetchSemanticsNodes()
                .isNotEmpty()
        }
        compose.onNodeWithTag("catalogue-results").performScrollToNode(
            androidx.compose.ui.test.hasTestTag("catalogue-entry-new-local"),
        )
        compose.onNodeWithTag("catalogue-entry-new-local").assertIsDisplayed()
        assertEquals(0, searches.get())
    }

    @Test
    fun equalEmptyCorpusStillSearchesAgainWhenTheWorkspaceChanges() {
        var workspaceId by mutableStateOf<String?>("workspace-a")
        val searches = AtomicInteger()
        compose.setContent {
            PandaryTheme {
                CatalogueScreen(
                    workspaceId = workspaceId,
                    entries = emptyList(),
                    searchState = CatalogueSearchUiState(),
                    onSearch = { _, _, _, _ -> searches.incrementAndGet() },
                    onImageSearch = { _, _, _, _ -> },
                    onLoadMore = {},
                    onMessage = {},
                )
            }
        }

        compose.waitUntil(timeoutMillis = 2_000) { searches.get() == 1 }
        compose.runOnUiThread { workspaceId = "workspace-b" }
        compose.waitUntil(timeoutMillis = 2_000) { searches.get() == 2 }

        assertEquals(2, searches.get())
    }

    @Test
    fun categoryFilterUsesOnlyServerProvidedCanonicalChoices() {
        val selectedCategory = AtomicReference<String?>(null)
        compose.setContent {
            PandaryTheme {
                CatalogueScreen(
                    workspaceId = "workspace-a",
                    entries = emptyList(),
                    searchState = CatalogueSearchUiState(),
                    categories = listOf(
                        CategoryFilterOption(
                            id = "category-tools",
                            stableKey = "tools",
                            pathLabel = "Tools › Hand tools",
                            parentId = null,
                            sortOrder = 1,
                        ),
                    ),
                    onSearch = { _, _, _, _ -> },
                    onSearchWithCategory = { _, _, _, _, categoryId ->
                        selectedCategory.set(categoryId)
                    },
                    onImageSearch = { _, _, _, _ -> },
                    onLoadMore = {},
                    onMessage = {},
                )
            }
        }

        compose.onNodeWithTag("catalogue-toggle-filters").performScrollTo().performClick()
        compose.onNodeWithText("Tools › Hand tools").performScrollTo().performClick()

        compose.waitUntil(timeoutMillis = 5_000) { selectedCategory.get() == "category-tools" }
        assertEquals("category-tools", selectedCategory.get())
    }

    @Test
    fun loadMoreControlIsAnExplicitUserAction() {
        val loads = AtomicInteger()
        compose.setContent {
            PandaryTheme {
                CatalogueScreen(
                    workspaceId = "workspace-a",
                    entries = emptyList(),
                    searchState = CatalogueSearchUiState(
                        active = true,
                        workspaceId = "workspace-a",
                        query = "",
                        mode = CatalogueSearchMode.Hybrid,
                        semanticSources = CatalogueSemanticSource.entries.toSet(),
                        scope = CatalogueScope.Everything,
                        hasMore = true,
                        nextOffset = 100,
                    ),
                    onSearch = { _, _, _, _ -> },
                    onImageSearch = { _, _, _, _ -> },
                    onLoadMore = { loads.incrementAndGet() },
                    onMessage = {},
                )
            }
        }

        compose.onNodeWithText("Load more").performScrollTo().performClick()

        assertEquals(1, loads.get())
    }

    @Test
    fun findStartsNoSearchWhileARecordCoversIt() {
        val searches = AtomicInteger()
        var shown by mutableStateOf(false)
        compose.setContent {
            PandaryTheme {
                CatalogueScreen(
                    shown = shown,
                    workspaceId = "workspace-a",
                    entries = listOf(entry("entry-1", "Field lantern")),
                    searchState = CatalogueSearchUiState(),
                    onSearch = { _, _, _, _ -> searches.incrementAndGet() },
                    onImageSearch = { _, _, _, _ -> },
                    onLoadMore = {},
                    onMessage = {},
                )
            }
        }

        compose.mainClock.advanceTimeBy(1_000)
        compose.runOnIdle { assertEquals(0, searches.get()) }

        compose.runOnIdle { shown = true }
        compose.waitUntil(10_000) { searches.get() == 1 }
    }

    @Test
    fun aCatalogueCardOpensItsEntryThroughAccessibleClickSemantics() {
        val openedId = AtomicReference<String?>(null)
        compose.setContent {
            PandaryTheme {
                CatalogueScreen(
                    workspaceId = "workspace-a",
                    entries = listOf(entry("entry-1", "Field lantern")),
                    searchState = CatalogueSearchUiState(),
                    onSearch = { _, _, _, _ -> },
                    onImageSearch = { _, _, _, _ -> },
                    onLoadMore = {},
                    onOpenEntry = { entry -> openedId.set(entry.id) },
                    onMessage = {},
                )
            }
        }

        compose.onNodeWithText("Field lantern")
            .assertHasClickAction()
            .assert(SemanticsMatcher.expectValue(SemanticsProperties.Role, Role.Button))
            .performClick()

        assertEquals("entry-1", openedId.get())
    }

    @Test
    fun archivedSearchResultsAreNotExposedAsCatalogueCards() {
        compose.setContent {
            PandaryTheme {
                CatalogueScreen(
                    workspaceId = "workspace-a",
                    entries = emptyList(),
                    searchState = CatalogueSearchUiState(
                        active = true,
                        workspaceId = "workspace-a",
                        entries = listOf(
                            entry("retired", "Retired lantern").copy(state = RecordState.Archived),
                        ),
                    ),
                    onSearch = { _, _, _, _ -> },
                    onImageSearch = { _, _, _, _ -> },
                    onLoadMore = {},
                    onMessage = {},
                )
            }
        }

        compose.onNodeWithText("Your first capture will appear here").assertIsDisplayed()
        var archivedWasDisplayed = false
        try {
            compose.onNodeWithText("Retired lantern").assertIsDisplayed()
            archivedWasDisplayed = true
        } catch (_: AssertionError) {
            // Expected: stale archived rows are excluded before card composition.
        }
        assertEquals(false, archivedWasDisplayed)
    }

    @Test
    fun archivedScopeShowsOnlyCachedArchivedEntriesAndUsesTheSavedScope() {
        val searches = AtomicInteger()
        compose.setContent {
            PandaryTheme {
                CatalogueScreen(
                    workspaceId = "workspace-a",
                    entries = listOf(entry("active", "Active lantern")),
                    archivedEntries = listOf(
                        entry("archived", "Retired lantern").copy(
                            state = RecordState.Archived,
                            isArchived = true,
                        ),
                        entry("deleted", "Deleted lantern").copy(
                            state = RecordState.Deleted,
                            isDeleted = true,
                        ),
                    ),
                    searchState = CatalogueSearchUiState(),
                    onSearch = { _, _, _, scope ->
                        if (scope == CatalogueScope.Archived) searches.incrementAndGet()
                    },
                    onImageSearch = { _, _, _, _ -> },
                    onLoadMore = {},
                    onMessage = {},
                )
            }
        }

        chooseArchivedScope()
        compose.waitUntil(timeoutMillis = 2_000) { searches.get() > 0 }
        compose.waitUntil(timeoutMillis = 2_000) {
            compose.onAllNodesWithText("Retired lantern").fetchSemanticsNodes().isNotEmpty()
        }
        compose.onNodeWithText("Retired lantern").assertIsDisplayed()
        compose.onNodeWithText("Active lantern").assertDoesNotExist()
        compose.onNodeWithText("Deleted lantern").assertDoesNotExist()
        compose.onNodeWithText(
            "Archived records cached on this phone. Search is local; deleted records are excluded.",
        )
            .assertIsDisplayed()
    }

    @Test
    fun searchStateSurvivesTemporaryDetailCompositionRemoval() {
        compose.setContent {
            var showingDetail by remember { mutableStateOf(false) }
            val stateHolder = rememberSaveableStateHolder()
            PandaryTheme {
                if (showingDetail) {
                    Button(onClick = { showingDetail = false }) { Text("Back to results") }
                } else {
                    stateHolder.SaveableStateProvider("catalogue-test") {
                        CatalogueScreen(
                            workspaceId = "workspace-a",
                            entries = listOf(
                                entry("entry-1", "Field lantern"),
                                entry("entry-2", "Cordless drill"),
                            ),
                            searchState = CatalogueSearchUiState(),
                            onSearch = { _, _, _, _ -> },
                            onImageSearch = { _, _, _, _ -> },
                            onLoadMore = {},
                            onOpenEntry = { showingDetail = true },
                            onMessage = {},
                        )
                    }
                }
            }
        }

        compose.onNodeWithTag("catalogue-search-field").performTextReplacement("lantern")
        compose.waitUntil(timeoutMillis = 2_000) {
            compose.onAllNodesWithText("Cordless drill").fetchSemanticsNodes().isEmpty()
        }
        compose.onNodeWithText("Field lantern").performClick()
        compose.onNodeWithText("Back to results").performClick()

        compose.onNodeWithTag("catalogue-search-field").assertTextContains("lantern")
        compose.onNodeWithText("Field lantern").assertIsDisplayed()
    }

    @Test
    fun backAfterArchiveDropsTheStaleActiveResultWithoutRepeatingItsSearch() {
        val stale = entry("fixture", "Ready fixture")
        var activeEntries by mutableStateOf(listOf(stale))
        var archivedEntries by mutableStateOf(emptyList<CatalogueEntry>())
        val searches = AtomicInteger()
        compose.setContent {
            var showingDetail by remember { mutableStateOf(false) }
            val stateHolder = rememberSaveableStateHolder()
            PandaryTheme {
                if (showingDetail) {
                    Button(onClick = { showingDetail = false }) { Text("Back to results") }
                } else {
                    stateHolder.SaveableStateProvider("catalogue-archive-return") {
                        CatalogueScreen(
                            workspaceId = "workspace-a",
                            entries = activeEntries,
                            archivedEntries = archivedEntries,
                            searchState = CatalogueSearchUiState(
                                active = true,
                                workspaceId = "workspace-a",
                                mode = CatalogueSearchMode.Hybrid,
                                semanticSources = CatalogueSemanticSource.entries.toSet(),
                                scope = CatalogueScope.Everything,
                                entries = listOf(stale),
                            ),
                            onSearch = { _, _, _, _ -> searches.incrementAndGet() },
                            onImageSearch = { _, _, _, _ -> },
                            onLoadMore = {},
                            onOpenEntry = { showingDetail = true },
                            onMessage = {},
                        )
                    }
                }
            }
        }

        compose.onNodeWithText("Ready fixture").performClick()
        compose.runOnUiThread {
            activeEntries = emptyList()
            archivedEntries = listOf(stale.copy(state = RecordState.Archived, isArchived = true))
        }
        compose.onNodeWithText("Back to results").performClick()

        assertTextIsNotDisplayed("Ready fixture")
        compose.onNodeWithText("Your first capture will appear here").assertIsDisplayed()
        assertEquals(0, searches.get())
    }

    @Test
    fun backAfterRestoreDropsTheStaleArchivedResultWithoutRepeatingItsSearch() {
        val stale = entry("fixture", "Archived fixture").copy(
            state = RecordState.Archived,
            isArchived = true,
        )
        var activeEntries by mutableStateOf(emptyList<CatalogueEntry>())
        var archivedEntries by mutableStateOf(listOf(stale))
        val searches = AtomicInteger()
        compose.setContent {
            var showingDetail by remember { mutableStateOf(false) }
            val stateHolder = rememberSaveableStateHolder()
            PandaryTheme {
                if (showingDetail) {
                    Button(onClick = { showingDetail = false }) { Text("Back to archived") }
                } else {
                    stateHolder.SaveableStateProvider("catalogue-restore-return") {
                        CatalogueScreen(
                            workspaceId = "workspace-a",
                            entries = activeEntries,
                            archivedEntries = archivedEntries,
                            searchState = CatalogueSearchUiState(
                                active = true,
                                workspaceId = "workspace-a",
                                scope = CatalogueScope.Archived,
                                entries = listOf(stale),
                            ),
                            onSearch = { _, _, _, _ -> searches.incrementAndGet() },
                            onImageSearch = { _, _, _, _ -> },
                            onLoadMore = {},
                            onOpenEntry = { showingDetail = true },
                            onMessage = {},
                        )
                    }
                }
            }
        }

        chooseArchivedScope()
        compose.waitUntil(timeoutMillis = 2_000) {
            compose.onAllNodesWithText("Archived fixture").fetchSemanticsNodes().isNotEmpty()
        }
        val searchesBeforeDetail = searches.get()
        compose.onNodeWithText("Archived fixture").performClick()
        compose.runOnUiThread {
            activeEntries = listOf(stale.copy(state = RecordState.Ready, isArchived = false))
            archivedEntries = emptyList()
        }
        compose.onNodeWithText("Back to archived").performClick()

        assertTextIsNotDisplayed("Archived fixture")
        compose.onNodeWithText(
            "Archived records cached on this phone. Search is local; deleted records are excluded.",
        )
            .assertIsDisplayed()
        assertEquals(searchesBeforeDetail, searches.get())
    }

    @Test
    fun archivedSearchAppliesTheChosenCategory() {
        fun archived(id: String, title: String, category: String) = entry(id, title).copy(
            state = RecordState.Archived,
            isArchived = true,
            categories = listOf(
                CatalogueCategoryAssignment(
                    categoryId = category,
                    stableKey = category,
                    displayName = category,
                    fullPath = listOf(category),
                    isCanonical = true,
                ),
            ),
        )
        val both = listOf(
            archived("lamp", "Old lantern", "tools"),
            archived("toy", "Toy lantern", "toys"),
        )
        compose.setContent {
            PandaryTheme {
                CatalogueScreen(
                    workspaceId = "workspace-a",
                    entries = emptyList(),
                    archivedEntries = both,
                    categories = listOf(
                        CategoryFilterOption("tools", "tools", "Tools", null, 0),
                        CategoryFilterOption("toys", "toys", "Toys", null, 1),
                    ),
                    searchState = CatalogueSearchUiState(
                        active = true,
                        workspaceId = "workspace-a",
                        scope = CatalogueScope.Archived,
                        entries = both,
                    ),
                    onSearch = { _, _, _, _ -> },
                    onImageSearch = { _, _, _, _ -> },
                    onLoadMore = {},
                    onMessage = {},
                )
            }
        }

        chooseArchivedScope()
        compose.onNodeWithText("Toy lantern").assertIsDisplayed()
        compose.onNodeWithTag("catalogue-toggle-filters").performScrollTo().performClick()
        compose.onNodeWithText("Tools").performClick()
        compose.waitUntil(timeoutMillis = 2_000) {
            compose.onAllNodesWithText("Show 1 result").fetchSemanticsNodes().isNotEmpty()
        }
        compose.onNodeWithTag("catalogue-filters-show").performClick()

        compose.onNodeWithText("Old lantern").assertIsDisplayed()
        assertTextIsNotDisplayed("Toy lantern")
    }

    @Test
    fun backAfterDeletionDropsTheStaleCachedCanonicalResultWithoutRepeatingItsSearch() {
        val stale = entry("fixture", "Deleted fixture")
        var activeEntries by mutableStateOf(listOf(stale))
        var archivedEntries by mutableStateOf(emptyList<CatalogueEntry>())
        val searches = AtomicInteger()
        compose.setContent {
            var showingDetail by remember { mutableStateOf(false) }
            val stateHolder = rememberSaveableStateHolder()
            PandaryTheme {
                if (showingDetail) {
                    Button(onClick = { showingDetail = false }) { Text("Back to results") }
                } else {
                    stateHolder.SaveableStateProvider("catalogue-delete-return") {
                        CatalogueScreen(
                            workspaceId = "workspace-a",
                            entries = activeEntries,
                            archivedEntries = archivedEntries,
                            searchState = CatalogueSearchUiState(
                                active = true,
                                workspaceId = "workspace-a",
                                mode = CatalogueSearchMode.Hybrid,
                                semanticSources = CatalogueSemanticSource.entries.toSet(),
                                scope = CatalogueScope.Everything,
                                entries = listOf(stale),
                            ),
                            onSearch = { _, _, _, _ -> searches.incrementAndGet() },
                            onImageSearch = { _, _, _, _ -> },
                            onLoadMore = {},
                            onOpenEntry = { showingDetail = true },
                            onMessage = {},
                        )
                    }
                }
            }
        }

        compose.onNodeWithText("Deleted fixture").performClick()
        compose.runOnUiThread {
            activeEntries = emptyList()
            archivedEntries = emptyList()
        }
        compose.onNodeWithText("Back to results").performClick()

        assertTextIsNotDisplayed("Deleted fixture")
        compose.onNodeWithText("Your first capture will appear here").assertIsDisplayed()
        assertEquals(0, searches.get())
    }

    @Test
    fun backKeepsCategoryAndTagFiltersInTheSameAuthority() {
        var selectedTag: String? = null
        var selectedCategory: String? = null
        compose.setContent {
            var showingDetail by remember { mutableStateOf(false) }
            val holder = rememberSaveableStateHolder()
            var state by remember { mutableStateOf(CatalogueSearchUiState()) }
            val entries = listOf(entry("lamp", "Field lantern").copy(tags = listOf("camp")))
            PandaryTheme {
                if (showingDetail) {
                    Button(onClick = { showingDetail = false }) { Text("Back to filtered results") }
                } else {
                    holder.SaveableStateProvider("filtered-find") {
                        CatalogueScreen(
                            workspaceId = "workspace-a",
                            authorityKey = "https://fixture.example.test",
                            entries = entries, searchState = state,
                            categories = listOf(
                                CategoryFilterOption("tools", "tools", "Tools", null, 0),
                            ),
                            onSearch = { _, _, _, _ -> }, onImageSearch = { _, _, _, _ -> },
                            onLoadMore = {}, onMessage = {}, onOpenEntry = { showingDetail = true },
                            onSearchWithProperties = {
                                    query,
                                    mode,
                                    sources,
                                    scope,
                                    category,
                                    collection,
                                    filters,
                                    tag,
                                ->
                                selectedCategory = category
                                selectedTag = tag
                                state =
                                    CatalogueSearchUiState(
                                        active = true, workspaceId = "workspace-a",
                                        authorityKey = "https://fixture.example.test",
                                        query = query, mode = mode,
                                        semanticSources = sources, scope = scope,
                                        categoryId = category,
                                        collectionId = collection, propertyFilters = filters,
                                        tag = tag, entries = entries,
                                    )
                            },
                        )
                    }
                }
            }
        }
        compose.onNodeWithTag("catalogue-toggle-filters").performScrollTo().performClick()
        compose.onNodeWithText("Tools").performScrollTo().performClick()
        compose.onNodeWithTag(
            "catalogue-tag-value",
        ).performScrollTo().performTextReplacement("camp")
        // A tag that was only typed counts when the results are shown. The button has to be
        // on screen, above the keyboard once that has settled: a tap below the edge would
        // leave the sheet open.
        compose.waitUntil(5_000) {
            compose.onNodeWithTag("catalogue-filters-show").isDisplayed()
        }
        compose.onNodeWithTag("catalogue-filters-show").performClick()
        compose.onNodeWithTag("catalogue-filters-show").assertDoesNotExist()
        compose.waitUntil(10_000) { selectedCategory == "tools" && selectedTag == "camp" }
        compose.onNodeWithText("Field lantern").performScrollTo().performClick()
        compose.onNodeWithText("Back to filtered results").performClick()
        // The applied chips live inside the filter sheet, so reopen it after Back to
        // verify that both the category and tag filters were retained.
        compose.onNodeWithTag("catalogue-toggle-filters").performScrollTo().performClick()
        compose.onNodeWithTag("catalogue-applied-tag").performScrollTo().assertIsDisplayed()
        compose.onNodeWithText("Tools").performScrollTo().assertIsSelected()
        compose.runOnIdle {
            assertEquals("tools", selectedCategory)
            assertEquals("camp", selectedTag)
        }
    }

    @Test
    fun restoringFindWithActiveQueryShowsMatchesOnFirstFrameAndKeepsScrollPosition() {
        val entries = (0 until 40).map { index ->
            entry("entry-$index", "Wrench $index")
        } + entry("drill", "Cordless drill")
        compose.setContent {
            var showingDetail by remember { mutableStateOf(false) }
            val holder = rememberSaveableStateHolder()
            PandaryTheme {
                if (showingDetail) {
                    Button(onClick = { showingDetail = false }) { Text("Back to results") }
                } else {
                    holder.SaveableStateProvider("restored-find") {
                        CatalogueScreen(
                            workspaceId = "workspace-a",
                            authorityKey = "https://fixture.example.test",
                            entries = entries,
                            searchState = CatalogueSearchUiState(),
                            onSearch = { _, _, _, _ -> },
                            onImageSearch = { _, _, _, _ -> },
                            onLoadMore = {},
                            onOpenEntry = { showingDetail = true },
                            onMessage = {},
                        )
                    }
                }
            }
        }

        compose.onNodeWithTag("catalogue-search-field").performTextReplacement("wrench")
        compose.waitUntil(timeoutMillis = 2_000) {
            compose.onAllNodesWithText("Cordless drill").fetchSemanticsNodes().isEmpty()
        }
        compose.onNodeWithTag("catalogue-results").performScrollToNode(hasText("Wrench 39"))
        compose.onNodeWithText("Wrench 39").assertIsDisplayed().performClick()
        compose.onNodeWithText("Back to results").performClick()

        compose.onNodeWithText("Nothing matches yet").assertDoesNotExist()
        compose.onNodeWithText("Wrench 39").assertIsDisplayed()
        compose.onNodeWithText("Cordless drill").assertDoesNotExist()
    }

    @Test
    fun workspaceOrAuthorityChangeDropsOldMatchesImmediately() {
        var workspaceId by mutableStateOf("workspace-a")
        var authorityKey by mutableStateOf("authority-a")
        var entries by mutableStateOf(listOf(entry("old", "Old record")))
        compose.setContent {
            PandaryTheme {
                CatalogueScreen(
                    workspaceId = workspaceId,
                    authorityKey = authorityKey,
                    entries = entries,
                    searchState = CatalogueSearchUiState(),
                    onSearch = { _, _, _, _ -> },
                    onImageSearch = { _, _, _, _ -> },
                    onLoadMore = {},
                    onMessage = {},
                )
            }
        }

        compose.onNodeWithText("Old record").assertIsDisplayed()
        compose.runOnUiThread {
            workspaceId = "workspace-b"
            entries = listOf(entry("new", "New record"))
        }
        compose.onNodeWithText("New record").assertIsDisplayed()
        compose.onNodeWithText("Old record").assertDoesNotExist()
        compose.runOnUiThread {
            authorityKey = "authority-b"
            entries = listOf(entry("other", "Other record"))
        }
        compose.onNodeWithText("Other record").assertIsDisplayed()
        compose.onNodeWithText("New record").assertDoesNotExist()
    }

    private fun chooseArchivedScope() {
        compose.onNodeWithTag("catalogue-scope-controls").performScrollToNode(hasText("Archived"))
        compose.onNodeWithText("Archived").performClick()
    }

    private fun entry(id: String, title: String, isCachedCanonical: Boolean = true) =
        CatalogueEntry(
            id = id,
            source = CatalogueEntrySource.Canonical,
            title = title,
            kindKey = "item",
            kindLabel = "Item",
            state = RecordState.Ready,
            locationBreadcrumb = "Garage",
            description = null,
            localNote = null,
            quantity = null,
            localPhotoPath = null,
            representativeMediaId = null,
            representativeMediaUrl = null,
            audioPath = null,
            labels = emptyList(),
            tags = emptyList(),
            facts = emptyList(),
            searchTerms = emptyList(),
            sortTimestamp = 0,
            isCachedCanonical = isCachedCanonical,
        )

    private fun assertTextIsNotDisplayed(text: String) {
        var displayed = false
        try {
            compose.onNodeWithText(text).assertIsDisplayed()
            displayed = true
        } catch (_: AssertionError) {
            // Expected: reconciliation removes the stale restored card before composition.
        }
        assertEquals(false, displayed)
    }
}
