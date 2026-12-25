package io.github.lukaszliniewicz.pandary.ui.screens

import android.content.Context
import android.net.Uri
import android.provider.OpenableColumns
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.Image
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.IntrinsicSize
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.LazyRow
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Book
import androidx.compose.material.icons.rounded.Build
import androidx.compose.material.icons.rounded.Close
import androidx.compose.material.icons.rounded.Description
import androidx.compose.material.icons.rounded.GraphicEq
import androidx.compose.material.icons.rounded.Handshake
import androidx.compose.material.icons.rounded.Inventory2
import androidx.compose.material.icons.rounded.LocationOn
import androidx.compose.material.icons.rounded.PhotoCamera
import androidx.compose.material.icons.rounded.QrCodeScanner
import androidx.compose.material.icons.rounded.Search
import androidx.compose.material.icons.rounded.ShoppingCart
import androidx.compose.material3.Button
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.FilterChip
import androidx.compose.material3.FilterChipDefaults
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.rememberModalBottomSheetState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.paneTitle
import androidx.compose.ui.semantics.role
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import io.github.lukaszliniewicz.pandary.data.category.CategoryFilterOption
import io.github.lukaszliniewicz.pandary.data.category.CategoryMetadataAvailability
import io.github.lukaszliniewicz.pandary.data.search.CatalogueFilterValuesOutcome
import io.github.lukaszliniewicz.pandary.data.search.CatalogueFilterValuesRequest
import io.github.lukaszliniewicz.pandary.data.search.CatalogueSearchMode
import io.github.lukaszliniewicz.pandary.data.search.CatalogueSearchOrigin
import io.github.lukaszliniewicz.pandary.data.search.CatalogueSemanticSource
import io.github.lukaszliniewicz.pandary.data.search.PandaryCatalogueSearchApi
import io.github.lukaszliniewicz.pandary.domain.AttributeDefinition
import io.github.lukaszliniewicz.pandary.domain.CatalogueCollection
import io.github.lukaszliniewicz.pandary.domain.CatalogueEntry
import io.github.lukaszliniewicz.pandary.domain.CatalogueEntrySource
import io.github.lukaszliniewicz.pandary.domain.CataloguePropertyFilter
import io.github.lukaszliniewicz.pandary.domain.CatalogueScope
import io.github.lukaszliniewicz.pandary.domain.CatalogueTitleSource
import io.github.lukaszliniewicz.pandary.domain.DueDate
import io.github.lukaszliniewicz.pandary.domain.LocationNode
import io.github.lukaszliniewicz.pandary.domain.filterCatalogueEntriesByCategory
import io.github.lukaszliniewicz.pandary.domain.filterCatalogueEntriesByCollection
import io.github.lukaszliniewicz.pandary.domain.filterCatalogueEntriesByProperties
import io.github.lukaszliniewicz.pandary.domain.searchCatalogueEntries
import io.github.lukaszliniewicz.pandary.domain.validateCatalogueFilters
import io.github.lukaszliniewicz.pandary.domain.whereText
import io.github.lukaszliniewicz.pandary.printing.PrinterJson
import io.github.lukaszliniewicz.pandary.text.categoryName
import io.github.lukaszliniewicz.pandary.text.kindName
import io.github.lukaszliniewicz.pandary.text.t
import io.github.lukaszliniewicz.pandary.ui.CatalogueSearchUiState
import io.github.lukaszliniewicz.pandary.ui.components.IconTile
import io.github.lukaszliniewicz.pandary.ui.components.LocalOpenBeside
import io.github.lukaszliniewicz.pandary.ui.components.PandaryCard
import io.github.lukaszliniewicz.pandary.ui.theme.PandaryDesign
import java.io.ByteArrayOutputStream
import java.time.LocalDate
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.currentCoroutineContext
import kotlinx.coroutines.delay
import kotlinx.coroutines.ensureActive
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import kotlinx.serialization.SerializationException
import kotlinx.serialization.encodeToString

internal const val CATALOGUE_IMAGE_NAME_MAX_CHARS = 96
internal const val CATALOGUE_SERVER_COPY_MAX_CHARS = 480

internal fun catalogueSearchDisplayText(value: String, maxChars: Int): String = when {
    value.length <= maxChars -> value
    maxChars <= 1 -> "…"
    else -> value.take(maxChars - 1).trimEnd() + "…"
}

private val CatalogueScope.label: String
    get() = when (this) {
        CatalogueScope.Everything -> t("Everything")
        CatalogueScope.Items -> t("Items")
        CatalogueScope.Places -> t("Places")
        CatalogueScope.Photos -> t("Photos")
        CatalogueScope.Notes -> t("Notes")
        CatalogueScope.Unsent -> t("Unsent")
        CatalogueScope.Archived -> t("Archived")
    }

private val CatalogueSemanticSource.label: String
    get() = when (this) {
        CatalogueSemanticSource.Description -> t("Descriptions")
        CatalogueSemanticSource.Image -> t("Photo content")
    }

/** The scopes Find offers as chips. No chip selected means [CatalogueScope.Everything]. */
private val FIND_SCOPES = listOf(
    CatalogueScope.Items,
    CatalogueScope.Places,
    CatalogueScope.Unsent,
    CatalogueScope.Archived,
)

/** A trailing " #A12" is a record code, not part of the place's name. */
private val PLACE_CODE_SUFFIX = Regex("""\s+#\S+$""")

/** The one stand-in name shown on cards, whatever the source called the placeholder. */
internal fun CatalogueEntry.cardTitle(): String = displayTitle()

/** Normalises a breadcrumb path so a code suffix cannot break place matching. */
internal fun cataloguePlacePath(path: String): String = path
    .split('›')
    .joinToString(" › ") { part -> part.trim().replace(PLACE_CODE_SUFFIX, "").trim() }
    .trim()

/** A thing with parts need not be a container, so every record can be on the way up. */
internal fun parentsById(
    entries: List<CatalogueEntry>,
    places: List<LocationNode>,
): Map<String, String?> =
    entries.associate { it.id to it.parentId } + places.associate { it.id to it.parentId }

/**
 * True when the entry is the place itself or sits anywhere inside it. Ancestry is walked
 * by id through [parentOf], so two boxes with the same name stay apart. Only a server
 * result this phone has never cached has no parent id; for that one the breadcrumb path
 * is the fallback.
 */
internal fun CatalogueEntry.isInPlace(
    place: LocationNode?,
    parentOf: Map<String, String?> = emptyMap(),
): Boolean {
    if (place == null) return true
    if (id == place.id) return true
    val start = parentId
    if (start != null) {
        val seen = HashSet<String>()
        var cursor: String? = start
        while (cursor != null && seen.add(cursor)) {
            if (cursor == place.id) return true
            cursor = parentOf[cursor]
        }
        return false
    }
    val target = cataloguePlacePath(place.breadcrumb)
    if (target.isEmpty()) return true
    val own = cataloguePlacePath(locationBreadcrumb)
    return own == target || own.startsWith("$target › ")
}

/** A short note only when results come from this phone instead of the server. */
internal fun catalogueFallbackNote(state: CatalogueSearchUiState?): String? = when (state?.origin) {
    null,
    CatalogueSearchOrigin.Server,
    CatalogueSearchOrigin.ServerDegraded,
    -> null

    CatalogueSearchOrigin.LocalSignedOut ->
        t("Sign in to search the server. Showing this phone's catalogue.")

    CatalogueSearchOrigin.LocalOffline ->
        t("The server is unreachable. Showing this phone's catalogue.")

    CatalogueSearchOrigin.LocalUnauthorized ->
        t("The server session expired. Showing this phone's catalogue.")

    CatalogueSearchOrigin.LocalWorkspaceMismatch ->
        t("Server and phone workspaces differ. Showing this phone's catalogue.")

    CatalogueSearchOrigin.LocalScopeOnly -> t("This search stays on this phone.")

    CatalogueSearchOrigin.LocalSemanticUnavailable ->
        t("Best match is unavailable. Showing this phone's catalogue.")

    CatalogueSearchOrigin.LocalServerError ->
        t("The server search failed. Showing this phone's catalogue.")
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun CatalogueScreen(
    workspaceId: String?,
    entries: List<CatalogueEntry>,
    modifier: Modifier = Modifier,
    archivedEntries: List<CatalogueEntry> = emptyList(),
    searchState: CatalogueSearchUiState,
    onSearch: (
        String,
        CatalogueSearchMode,
        Set<CatalogueSemanticSource>,
        CatalogueScope,
    ) -> Unit,
    onSearchWithCategory: (
        (String, CatalogueSearchMode, Set<CatalogueSemanticSource>, CatalogueScope, String?) -> Unit
    )? = null,
    onSearchWithFilters: (
        (
            String,
            CatalogueSearchMode,
            Set<CatalogueSemanticSource>,
            CatalogueScope,
            String?,
            String?,
        ) -> Unit
    )? = null,
    onImageSearch: (ByteArray, String, String, CatalogueScope) -> Unit,
    onImageSearchWithCategory: (
        (
            ByteArray,
            String,
            String,
            CatalogueScope,
            String?,
        ) -> Unit
    )? = null,
    onImageSearchWithFilters: (
        (ByteArray, String, String, CatalogueScope, String?, String?) -> Unit
    )? = null,
    onLoadMore: () -> Unit,
    onMessage: (String) -> Unit,
    categories: List<CategoryFilterOption> = emptyList(),
    categoryMetadataLoading: Boolean = false,
    categoryMetadataAvailability: CategoryMetadataAvailability =
        CategoryMetadataAvailability.Unknown,
    categoryMetadataError: String? = null,
    onRefreshCategories: () -> Unit = {},
    /** False while a record covers Find. New results would then close that record. */
    shown: Boolean = true,
    /** Text of the button that opens Review; null when nothing waits for a decision. */
    reviewLabel: String? = null,
    onOpenReview: () -> Unit = {},
    dueDates: List<DueDate> = emptyList(),
    today: LocalDate = LocalDate.now(),
    onOpenDue: () -> Unit = {},
    /** Who has what, by record. */
    lentTo: Map<String, String> = emptyMap(),
    onOpenLent: () -> Unit = {},
    /** How many to buy, by record. */
    toBuy: Map<String, Int> = emptyMap(),
    onOpenShopping: () -> Unit = {},
    collections: List<CatalogueCollection> = emptyList(),
    places: List<LocationNode> = emptyList(),
    onOpenEntry: (CatalogueEntry) -> Unit = {},
    authorityKey: String? = null,
    attributeDefinitions: List<AttributeDefinition> = emptyList(),
    onSearchWithProperties: (
        (
            String,
            CatalogueSearchMode,
            Set<CatalogueSemanticSource>,
            CatalogueScope,
            String?,
            String?,
            List<CataloguePropertyFilter>,
            String?,
        ) -> Unit
    )? = null,
    onImageSearchWithProperties: (
        (
            ByteArray,
            String,
            String,
            CatalogueScope,
            String?,
            String?,
            List<CataloguePropertyFilter>,
            String?,
        ) -> Unit
    )? = null,
    onRefineImageSearch: (
        (
            CatalogueScope,
            String?,
            String?,
            List<CataloguePropertyFilter>,
            String?,
        ) -> Unit
    )? = null,
    onFilterValues: (
        suspend (CatalogueFilterValuesRequest, CatalogueScope) ->
        CatalogueFilterValuesOutcome
    )? = null,
    onResolveLabel: ResolveLabel? = null,
    /** Opens what a scanned label is on. */
    onOpenScanned: (nodeId: String) -> Unit = {},
) {
    var query by rememberSaveable { mutableStateOf("") }
    var scopeName by rememberSaveable { mutableStateOf(CatalogueScope.Everything.name) }
    var modeName by rememberSaveable { mutableStateOf(CatalogueSearchMode.Hybrid.name) }
    // Archived search is exact and local only. Keep the chosen mode to restore on return.
    var modeBeforeArchive by rememberSaveable { mutableStateOf(CatalogueSearchMode.Hybrid.name) }
    var includeDescriptionSource by rememberSaveable { mutableStateOf(true) }
    var includeImageSource by rememberSaveable { mutableStateOf(true) }
    // The detail preview temporarily leaves this composition.  Persist the selected
    // photo-search mode so Back restores the same result set rather than silently
    // replacing it with a text search.
    var imageMode by rememberSaveable { mutableStateOf(false) }
    var scanning by rememberSaveable { mutableStateOf(false) }
    var imageName by rememberSaveable { mutableStateOf<String?>(null) }
    var categoryId by rememberSaveable { mutableStateOf<String?>(null) }
    var collectionId by rememberSaveable { mutableStateOf<String?>(null) }
    var filtersOpen by rememberSaveable { mutableStateOf(false) }
    var placeFilterId by rememberSaveable { mutableStateOf<String?>(null) }
    var savedPropertyFilters by rememberSaveable { mutableStateOf("[]") }
    val propertyFilters = remember(savedPropertyFilters) {
        decodeSavedCatalogueFilters(savedPropertyFilters)
    }
    var tag by rememberSaveable { mutableStateOf<String?>(null) }
    var tagDraft by rememberSaveable(tag) { mutableStateOf(tag.orEmpty()) }
    var controlsWorkspaceId by rememberSaveable { mutableStateOf(workspaceId) }
    var controlsAuthorityKey by rememberSaveable { mutableStateOf(authorityKey) }
    val currentIdentity by rememberUpdatedState(workspaceId to authorityKey)
    // This is intentionally not saveable. It bridges the immediate picker callback
    // to the ViewModel's live search state, while a restored saved photo mode must
    // still be discarded unless the new ViewModel proves it live.
    var awaitingLiveImageSearch by remember { mutableStateOf(false) }
    var pendingImageSearchWorkspaceId by remember { mutableStateOf<String?>(null) }
    var pendingImageSearchAuthorityKey by remember { mutableStateOf<String?>(null) }
    var readingImage by remember { mutableStateOf(false) }
    val scope = FIND_SCOPES.firstOrNull { it.name == scopeName }
        ?: CatalogueScope.Everything
    val mode = if (scope == CatalogueScope.Archived) {
        // Archived search is exact and local only, whatever was chosen before.
        CatalogueSearchMode.Lexical
    } else {
        CatalogueSearchMode.entries.firstOrNull { it.name == modeName }
            ?: CatalogueSearchMode.Hybrid
    }
    val selectedPlace = places.firstOrNull { it.id == placeFilterId }
    val placeParents = remember(places, entries) { parentsById(entries, places) }
    val semanticSources = buildSet {
        if (includeDescriptionSource) add(CatalogueSemanticSource.Description)
        if (includeImageSource) add(CatalogueSemanticSource.Image)
    }
    val selectCategory: (String?) -> Unit = { categoryId = it }
    val selectCollection: (String?) -> Unit = { collectionId = it }
    val normalizedQuery = query.trim().take(500)
    val searchParametersMatch = if (imageMode) {
        searchState.imageName == imageName && searchState.scope == scope &&
            searchState.categoryId == categoryId && searchState.collectionId == collectionId
    } else if (scope == CatalogueScope.Archived) {
        // Archived is intentionally lexical and local-only. The saved state never
        // carries the visible semantic chip choices, so compare only the meaningful
        // local-search inputs.
        searchState.imageName == null &&
            searchState.query == normalizedQuery &&
            searchState.scope == CatalogueScope.Archived &&
            searchState.categoryId == null
    } else {
        searchState.imageName == null &&
            searchState.query == normalizedQuery &&
            searchState.mode == mode &&
            searchState.semanticSources == semanticSources &&
            searchState.scope == scope &&
            searchState.categoryId == categoryId && searchState.collectionId == collectionId
    }
    val stateMatches = searchState.active &&
        searchState.workspaceId == workspaceId &&
        searchState.authorityKey == authorityKey &&
        searchState.propertyFilters == propertyFilters && searchState.tag == tag &&
        searchParametersMatch
    val sourceEntries = if (scope == CatalogueScope.Archived) archivedEntries else entries
    val localMatches = rememberCatalogueLocalMatches(
        inputs = CatalogueLocalFilterInputs(
            entries = sourceEntries,
            query = normalizedQuery,
            scope = scope,
            categoryId = categoryId,
            collectionId = collectionId,
            propertyFilters = propertyFilters,
            tag = tag,
        ),
        workspaceId = workspaceId,
        authorityKey = authorityKey,
    )
    // SaveableStateHolder deliberately preserves the Find controls and its matching
    // live-search state while detail is open.  The result entries themselves are only
    // a snapshot, though: an archive/restore acknowledgement can change Room's active
    // versus archived corpus before Back recreates this composition.  Reconcile known
    // cached nodes below instead of treating that stale snapshot as authoritative.
    val displayedEntries = if (scope == CatalogueScope.Archived) {
        // Archived never asks the server, so the matches on this phone are the whole
        // answer, and unlike the saved search they carry the category and collection.
        localMatches
    } else if (stateMatches) {
        reconcileRestoredCatalogueResults(
            savedEntries = searchState.entries,
            activeEntries = entries,
            archivedEntries = archivedEntries,
            // Remote ranking stays intact; unsent captures come from today's Room
            // snapshot even when the matching search was opened before capture.
            matchingLocalEntries = if (imageMode) null else localMatches,
        )
    } else {
        localMatches
    }
    val results = displayedEntries
        .filter { entry ->
            if (scope == CatalogueScope.Archived) {
                entry.isArchived && !entry.isDeleted
            } else {
                entry.isVisibleCatalogueRecord()
            }
        }
        .filter { entry -> entry.isInPlace(selectedPlace, placeParents) }
    val context = LocalContext.current
    val coroutineScope = rememberCoroutineScope()
    val currentlyShown by rememberUpdatedState(shown)
    val imagePicker =
        rememberLauncherForActivityResult(ActivityResultContracts.GetContent()) { uri ->
            if (uri == null) return@rememberLauncherForActivityResult
            readingImage = true
            val pickerIdentity = workspaceId to authorityKey
            coroutineScope.launch {
                try {
                    val image = readSearchImage(context, uri)
                    currentCoroutineContext().ensureActive()
                    if (pickerIdentity != currentIdentity || !currentlyShown) return@launch
                    awaitingLiveImageSearch = true
                    pendingImageSearchWorkspaceId = workspaceId
                    pendingImageSearchAuthorityKey = authorityKey
                    imageMode = true
                    imageName = image.name
                    query = ""
                    if (onImageSearchWithProperties != null) {
                        onImageSearchWithProperties(
                            image.bytes,
                            image.mediaType,
                            image.name,
                            scope,
                            categoryId,
                            collectionId,
                            propertyFilters,
                            tag,
                        )
                    } else if (onImageSearchWithFilters != null) {
                        onImageSearchWithFilters(
                            image.bytes,
                            image.mediaType,
                            image.name,
                            scope,
                            categoryId,
                            collectionId,
                        )
                    } else if (onImageSearchWithCategory != null) {
                        onImageSearchWithCategory(
                            image.bytes,
                            image.mediaType,
                            image.name,
                            scope,
                            categoryId,
                        )
                    } else {
                        onImageSearch(image.bytes, image.mediaType, image.name, scope)
                    }
                } catch (error: Exception) {
                    if (error is CancellationException) throw error
                    if (pickerIdentity == currentIdentity) {
                        onMessage(error.message ?: t("Could not read that image."))
                    }
                } finally {
                    readingImage = false
                }
            }
        }

    // The filename is saveable; the image belongs only to the live ViewModel. A
    // criterion change refines that retained image instead of dropping photo mode.
    LaunchedEffect(
        workspaceId, authorityKey, imageMode, imageName,
        awaitingLiveImageSearch, pendingImageSearchWorkspaceId, pendingImageSearchAuthorityKey,
        searchState.active, searchState.workspaceId, searchState.authorityKey,
        searchState.imageName, searchState.retainedImageQuery,
    ) {
        val live = if (onRefineImageSearch != null) {
            imageMode && imageName != null && searchState.active &&
                searchState.retainedImageQuery && searchState.imageName == imageName &&
                searchState.workspaceId == workspaceId && searchState.authorityKey == authorityKey
        } else {
            hasLiveImageSearch(
                imageMode,
                imageName,
                workspaceId,
                searchState,
                categoryId,
                collectionId,
            )
        }
        if (live) {
            awaitingLiveImageSearch = false
            pendingImageSearchWorkspaceId = null
            pendingImageSearchAuthorityKey = null
        } else if (!awaitingLiveImageSearch ||
            pendingImageSearchWorkspaceId != workspaceId ||
            pendingImageSearchAuthorityKey != authorityKey
        ) {
            awaitingLiveImageSearch = false
            pendingImageSearchWorkspaceId = null
            pendingImageSearchAuthorityKey = null
            imageMode = false
            imageName = null
        }
    }

    LaunchedEffect(
        shown, workspaceId, authorityKey, imageMode, imageName, scope, categoryId,
        collectionId, propertyFilters, tag, searchState.retainedImageQuery, searchState.imageName,
    ) {
        if (!shown || !imageMode || stateMatches || !searchState.retainedImageQuery ||
            searchState.imageName != imageName || searchState.workspaceId != workspaceId ||
            searchState.authorityKey != authorityKey
        ) {
            return@LaunchedEffect
        }
        delay(280)
        onRefineImageSearch?.invoke(scope, categoryId, collectionId, propertyFilters, tag)
    }

    LaunchedEffect(
        shown, workspaceId, authorityKey, normalizedQuery, mode, semanticSources,
        scope, entries, imageMode, categoryId, collectionId, propertyFilters, tag,
    ) {
        if (!shown || imageMode || stateMatches) return@LaunchedEffect
        delay(280)
        if (onSearchWithProperties != null) {
            onSearchWithProperties(
                normalizedQuery,
                mode,
                semanticSources,
                scope,
                categoryId,
                collectionId,
                propertyFilters,
                tag,
            )
        } else if (onSearchWithFilters != null) {
            onSearchWithFilters(
                normalizedQuery,
                mode,
                semanticSources,
                scope,
                categoryId,
                collectionId,
            )
        } else if (onSearchWithCategory != null) {
            onSearchWithCategory(normalizedQuery, mode, semanticSources, scope, categoryId)
        } else {
            onSearch(normalizedQuery, mode, semanticSources, scope)
        }
    }

    LaunchedEffect(workspaceId, authorityKey) {
        if (controlsWorkspaceId != workspaceId || controlsAuthorityKey != authorityKey) {
            categoryId = null
            collectionId = null
            savedPropertyFilters = "[]"
            tag = null
            placeFilterId = null
            imageMode = false
            imageName = null
            controlsWorkspaceId = workspaceId
            controlsAuthorityKey = authorityKey
        }
        onRefreshCategories()
    }

    LaunchedEffect(places, placeFilterId) {
        if (placeFilterId != null && places.none { it.id == placeFilterId }) {
            placeFilterId = null
        }
    }

    LaunchedEffect(categoryMetadataAvailability, categories, categoryId) {
        if (
            categoryMetadataAvailability == CategoryMetadataAvailability.Ready &&
            categoryId != null &&
            categories.none { option -> option.id == categoryId }
        ) {
            categoryId = null
        }
    }

    val fallbackNote = searchState.takeIf { stateMatches }?.let(::catalogueFallbackNote)

    if (scanning && onResolveLabel != null) {
        CodeScannerDialog(
            title = t("Scan a label or book"),
            hint = t("Point the camera at a Pandary label or a book's barcode."),
            barcodes = true,
            onDismiss = { scanning = false },
            onCode = { code, answer ->
                if (isBarcodeNumber(code)) {
                    answer(
                        ScanAnswer.Use {
                            // A leftover filter, or a search by meaning, would hide the match.
                            categoryId = null
                            collectionId = null
                            savedPropertyFilters = "[]"
                            tag = null
                            placeFilterId = null
                            awaitingLiveImageSearch = false
                            pendingImageSearchWorkspaceId = null
                            imageMode = false
                            imageName = null
                            scopeName = CatalogueScope.Everything.name
                            modeName = CatalogueSearchMode.Lexical.name
                            query = code
                            scanning = false
                        },
                    )
                } else {
                    onResolveLabel(code) { result ->
                        val nodeId = result.nodeId
                        answer(
                            if (nodeId == null) {
                                ScanAnswer.Refused(result.problem.orEmpty())
                            } else {
                                ScanAnswer.Use {
                                    scanning = false
                                    onOpenScanned(nodeId)
                                }
                            },
                        )
                    }
                }
            },
        )
    }

    LazyColumn(
        modifier = modifier
            .fillMaxSize()
            .semantics { paneTitle = t("Find") }
            .testTag("catalogue-results"),
        contentPadding = PaddingValues(start = 20.dp, top = 8.dp, end = 20.dp, bottom = 30.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        item {
            OutlinedTextField(
                value = query,
                onValueChange = {
                    query = it.take(500)
                    awaitingLiveImageSearch = false
                    pendingImageSearchWorkspaceId = null
                    imageMode = false
                    imageName = null
                },
                modifier = Modifier
                    .fillMaxWidth()
                    .padding(top = 4.dp)
                    .testTag("catalogue-search-field"),
                singleLine = true,
                shape = MaterialTheme.shapes.large,
                label = { Text(t("Search the catalogue")) },
                placeholder = { Text(t("wrench, red, garage, label…")) },
                leadingIcon = { Icon(Icons.Rounded.Search, contentDescription = null) },
                trailingIcon = {
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        if (query.isNotEmpty()) {
                            IconButton(
                                onClick = {
                                    query = ""
                                    awaitingLiveImageSearch = false
                                    pendingImageSearchWorkspaceId = null
                                    imageMode = false
                                    imageName = null
                                },
                            ) {
                                Icon(Icons.Rounded.Close, contentDescription = t("Clear search"))
                            }
                        }
                        if (onResolveLabel != null) {
                            IconButton(
                                onClick = { scanning = true },
                                modifier = Modifier.testTag("catalogue-scan"),
                            ) {
                                Icon(
                                    Icons.Rounded.QrCodeScanner,
                                    contentDescription = t("Scan a label or book"),
                                )
                            }
                        }
                        IconButton(
                            onClick = { imagePicker.launch("image/*") },
                            enabled = !readingImage && scope != CatalogueScope.Archived,
                            modifier = Modifier.testTag("catalogue-search-by-photo"),
                        ) {
                            if (readingImage) {
                                CircularProgressIndicator(
                                    modifier = Modifier.size(18.dp),
                                    strokeWidth = 2.dp,
                                )
                            } else {
                                Icon(
                                    Icons.Rounded.PhotoCamera,
                                    contentDescription = t("Search by photo"),
                                )
                            }
                        }
                    }
                },
            )
        }
        item {
            CatalogueQueryControls(
                mode = mode,
                imageMode = imageMode,
                filterCount = listOfNotNull(categoryId, collectionId, tag, placeFilterId)
                    .size + propertyFilters.size,
                onMode = { option ->
                    modeName = option.name
                    awaitingLiveImageSearch = false
                    pendingImageSearchWorkspaceId = null
                    imageMode = false
                    imageName = null
                },
                onToggleFilters = { filtersOpen = !filtersOpen },
            )
        }
        val activeImageName = imageName
        if (imageMode && activeImageName != null) {
            item {
                FilterChip(
                    selected = true,
                    onClick = {
                        awaitingLiveImageSearch = false
                        pendingImageSearchWorkspaceId = null
                        imageMode = false
                        imageName = null
                    },
                    label = {
                        Text(
                            if (activeImageName.isEmpty()) {
                                t("Similar to selected photo")
                            } else {
                                t(
                                    "Similar to {imageName}",
                                    "imageName" to catalogueSearchDisplayText(
                                        activeImageName,
                                        CATALOGUE_IMAGE_NAME_MAX_CHARS,
                                    ),
                                )
                            },
                            maxLines = 1,
                            overflow = TextOverflow.Ellipsis,
                        )
                    },
                    leadingIcon = {
                        Icon(
                            Icons.Rounded.PhotoCamera,
                            contentDescription = null,
                            modifier = Modifier.size(16.dp),
                        )
                    },
                    trailingIcon = {
                        Icon(
                            Icons.Rounded.Close,
                            contentDescription = t("Clear photo search"),
                            modifier = Modifier.size(16.dp),
                        )
                    },
                )
            }
        }
        item {
            LazyRow(
                modifier = Modifier.testTag("catalogue-scope-controls"),
                horizontalArrangement = Arrangement.spacedBy(8.dp),
            ) {
                items(FIND_SCOPES) { option ->
                    FilterChip(
                        selected = scope == option,
                        onClick = {
                            val next = if (scope == option) {
                                CatalogueScope.Everything
                            } else {
                                option
                            }
                            if (next == CatalogueScope.Archived &&
                                scope != CatalogueScope.Archived
                            ) {
                                modeBeforeArchive = modeName
                                modeName = CatalogueSearchMode.Lexical.name
                                categoryId = null
                                collectionId = null
                            } else if (scope == CatalogueScope.Archived &&
                                next != CatalogueScope.Archived
                            ) {
                                modeName = modeBeforeArchive
                            }
                            scopeName = next.name
                            if (imageMode && next == CatalogueScope.Archived) {
                                awaitingLiveImageSearch = false
                                pendingImageSearchWorkspaceId = null
                                imageMode = false
                                imageName = null
                            }
                        },
                        label = { Text(option.label) },
                        colors = FilterChipDefaults.filterChipColors(
                            selectedContainerColor = MaterialTheme.colorScheme.primaryContainer,
                            selectedLabelColor = MaterialTheme.colorScheme.onPrimaryContainer,
                        ),
                    )
                }
            }
        }
        // While searching, the results matter more.
        if (query.isBlank() && !imageMode) {
            val tiles = buildList<@Composable (Modifier) -> Unit> {
                if (dueDates.isNotEmpty()) add { DueSummary(dueDates, today, onOpenDue, it) }
                if (lentTo.isNotEmpty()) add { LentSummary(lentTo.size, onOpenLent, it) }
                if (toBuy.isNotEmpty()) add { ShoppingSummary(toBuy.size, onOpenShopping, it) }
            }
            // Three side by side leave too little room for the dates.
            val rows = if (tiles.size > 2) listOf(tiles.take(1), tiles.drop(1)) else listOf(tiles)
            items(rows.filter { it.isNotEmpty() }) { row ->
                Row(
                    modifier = Modifier.height(IntrinsicSize.Max),
                    horizontalArrangement = Arrangement.spacedBy(8.dp),
                ) { row.forEach { tile -> tile(Modifier.weight(1f).fillMaxHeight()) } }
            }
        }
        item {
            Row(
                modifier = Modifier.fillMaxWidth().padding(top = 5.dp),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                // With more pages on the server, the count is only what has loaded so far.
                val more = stateMatches && searchState.hasMore
                Text(
                    text = if (more) {
                        t("{count, number}+ items and places", "count" to results.size)
                    } else {
                        t(
                            "{count, plural, one {# item or place} other {# items and places}}",
                            "count" to results.size,
                        )
                    },
                    style = MaterialTheme.typography.titleMedium,
                )
                Spacer(Modifier.weight(1f))
                if (searchState.loading) {
                    CircularProgressIndicator(
                        modifier = Modifier.size(14.dp),
                        strokeWidth = 2.dp,
                    )
                }
                reviewLabel?.let { label ->
                    TextButton(
                        onClick = onOpenReview,
                        modifier = Modifier.testTag("catalogue-open-review"),
                    ) { Text(label) }
                }
            }
        }
        if (scope == CatalogueScope.Archived) {
            item {
                Text(
                    t(
                        "Archived records cached on this phone. Search is local; deleted records are excluded.",
                    ),
                    style = MaterialTheme.typography.bodySmall,
                    color = PandaryDesign.colors.muted,
                )
            }
        }
        fallbackNote?.let { note ->
            item {
                Text(
                    note,
                    style = MaterialTheme.typography.bodySmall,
                    color = PandaryDesign.colors.muted,
                )
            }
        }
        if (fallbackNote == null) {
            searchState.takeIf { stateMatches }?.detail?.let { detail ->
                item {
                    Text(
                        catalogueSearchDisplayText(detail, CATALOGUE_SERVER_COPY_MAX_CHARS),
                        style = MaterialTheme.typography.bodySmall,
                        color = if (searchState.loading) {
                            PandaryDesign.colors.faint
                        } else {
                            PandaryDesign.colors.muted
                        },
                        maxLines = 4,
                        overflow = TextOverflow.Ellipsis,
                    )
                }
            }
        }
        if (results.isEmpty()) {
            item { EmptyCatalogueCard(hasAnyEntries = entries.isNotEmpty()) }
        } else {
            items(results, key = CatalogueEntry::id) { entry ->
                CatalogueCard(entry, lentTo[entry.id], toBuy[entry.id], onOpenEntry)
            }
        }
        if (stateMatches && searchState.hasMore) {
            item {
                OutlinedButton(
                    onClick = onLoadMore,
                    enabled = !searchState.loading,
                    modifier = Modifier.fillMaxWidth(),
                ) {
                    if (searchState.loading) {
                        CircularProgressIndicator(
                            modifier = Modifier.size(16.dp),
                            strokeWidth = 2.dp,
                        )
                        Spacer(Modifier.size(8.dp))
                    }
                    Text(if (searchState.loading) t("Loading more…") else t("Load more"))
                }
            }
        }
    }

    if (filtersOpen) {
        ModalBottomSheet(
            onDismissRequest = {
                tagDraft = tag.orEmpty()
                filtersOpen = false
            },
            // Half open, the sheet hides its own buttons on a short screen.
            sheetState = rememberModalBottomSheetState(skipPartiallyExpanded = true),
        ) {
            // Only the filters give way to the keyboard; the buttons stay above it.
            Column(
                modifier = Modifier
                    .fillMaxWidth()
                    .imePadding()
                    .padding(horizontal = 16.dp)
                    .padding(bottom = 20.dp),
            ) {
                Text(t("Filters"), style = MaterialTheme.typography.titleLarge)
                Column(
                    modifier = Modifier
                        .weight(1f, fill = false)
                        .heightIn(max = 440.dp)
                        .verticalScroll(rememberScrollState())
                        .padding(top = 8.dp),
                    verticalArrangement = Arrangement.spacedBy(14.dp),
                ) {
                    if (mode != CatalogueSearchMode.Lexical && !imageMode &&
                        scope != CatalogueScope.Archived
                    ) {
                        Text(t("Search in"), style = MaterialTheme.typography.labelLarge)
                        LazyRow(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                            items(CatalogueSemanticSource.entries) { source ->
                                FilterChip(
                                    selected = source in semanticSources,
                                    onClick = {
                                        val next = semanticSources.toMutableSet().apply {
                                            if (!add(source)) remove(source)
                                        }
                                        if (next.isEmpty()) {
                                            onMessage(
                                                t("Keep at least one semantic source selected."),
                                            )
                                        } else {
                                            includeDescriptionSource =
                                                CatalogueSemanticSource.Description in next
                                            includeImageSource =
                                                CatalogueSemanticSource.Image in next
                                        }
                                    },
                                    label = { Text(source.label) },
                                )
                            }
                        }
                    }
                    Text(t("Category"), style = MaterialTheme.typography.labelLarge)
                    if (categories.isNotEmpty()) {
                        LazyRow(
                            horizontalArrangement = Arrangement.spacedBy(8.dp),
                            modifier = Modifier.testTag("catalogue-category-filters"),
                        ) {
                            item {
                                FilterChip(
                                    selected = categoryId == null,
                                    onClick = { selectCategory(null) },
                                    label = { Text(t("All categories")) },
                                )
                            }
                            items(categories, key = CategoryFilterOption::id) { option ->
                                FilterChip(
                                    selected = categoryId == option.id,
                                    onClick = { selectCategory(option.id) },
                                    label = {
                                        Text(
                                            option.pathLabel.split(" › ")
                                                .joinToString(" › ") { categoryName(it) },
                                            maxLines = 1,
                                            overflow = TextOverflow.Ellipsis,
                                        )
                                    },
                                )
                            }
                        }
                        categoryMetadataError?.let { message ->
                            Text(
                                listOf(
                                    t("Using the last server category list."),
                                    message,
                                ).joinToString(" "),
                                style = MaterialTheme.typography.bodySmall,
                                color = PandaryDesign.colors.muted,
                                modifier = Modifier.testTag("catalogue-category-filter-status"),
                            )
                        }
                    } else {
                        Text(
                            categoryMetadataError
                                ?: if (categoryMetadataLoading) {
                                    t("Loading categories from the server…")
                                } else {
                                    when (categoryMetadataAvailability) {
                                        CategoryMetadataAvailability.Ready ->
                                            t("No active server categories are configured.")

                                        CategoryMetadataAvailability.Unauthorized ->
                                            t("Sign in to load server categories.")

                                        CategoryMetadataAvailability.Offline ->
                                            t("Server categories are unavailable offline.")

                                        else ->
                                            t(
                                                "Categories are available when connected to the server.",
                                            )
                                    }
                                },
                            style = MaterialTheme.typography.bodySmall,
                            color = PandaryDesign.colors.muted,
                            modifier = Modifier.testTag("catalogue-category-filter-status"),
                        )
                    }
                    if (collections.isNotEmpty()) {
                        Text(t("Collection"), style = MaterialTheme.typography.labelLarge)
                        LazyRow(
                            horizontalArrangement = Arrangement.spacedBy(8.dp),
                            modifier = Modifier.testTag("catalogue-collection-filters"),
                        ) {
                            item {
                                FilterChip(
                                    selected = collectionId == null,
                                    onClick = { selectCollection(null) },
                                    label = { Text(t("All collections")) },
                                )
                            }
                            items(
                                collections.filter { it.archivedAt == null },
                                key = CatalogueCollection::id,
                            ) { option ->
                                FilterChip(
                                    selected = collectionId == option.id,
                                    onClick = { selectCollection(option.id) },
                                    label = {
                                        Text(
                                            option.displayName,
                                            maxLines = 1,
                                            overflow = TextOverflow.Ellipsis,
                                        )
                                    },
                                )
                            }
                        }
                    }
                    CataloguePlaceFilter(
                        places = places,
                        selectedId = placeFilterId,
                        onSelect = { placeFilterId = it },
                    )
                    CataloguePropertyFilters(
                        definitions = attributeDefinitions,
                        filters = propertyFilters,
                        tag = tag,
                        tagDraft = tagDraft,
                        scope = scope,
                        workspaceId = workspaceId,
                        authorityKey = authorityKey,
                        categoryId = categoryId,
                        collectionId = collectionId,
                        onFilters = {
                            savedPropertyFilters = PrinterJson.format.encodeToString(it)
                        },
                        onTagDraft = { tagDraft = it },
                        onTag = { tag = it },
                        onValues = onFilterValues,
                    )
                }
                Row(
                    modifier = Modifier.fillMaxWidth().padding(top = 12.dp),
                    horizontalArrangement = Arrangement.spacedBy(8.dp),
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    TextButton(
                        onClick = {
                            categoryId = null
                            collectionId = null
                            savedPropertyFilters = "[]"
                            tag = null
                            tagDraft = ""
                            placeFilterId = null
                        },
                        modifier = Modifier.testTag("catalogue-filters-clear"),
                    ) { Text(t("Clear")) }
                    Button(
                        // A tag that was typed but not applied yet counts as well.
                        onClick = {
                            val typed = typedTag(tagDraft)
                            if (validateCatalogueFilters(propertyFilters, typed).isSuccess) {
                                tag = typed
                                filtersOpen = false
                            }
                        },
                        modifier = Modifier.weight(1f).testTag("catalogue-filters-show"),
                    ) {
                        Text(
                            t(
                                "{count, plural, one {Show # result} other {Show # results}}",
                                "count" to results.size,
                            ),
                        )
                    }
                }
            }
        }
    }
}

private data class CatalogueLocalFilterInputs(
    val entries: List<CatalogueEntry>,
    val query: String,
    val scope: CatalogueScope,
    val categoryId: String?,
    val collectionId: String?,
    val propertyFilters: List<CataloguePropertyFilter>,
    val tag: String?,
)

private data class CatalogueLocalMatchState(
    val inputs: CatalogueLocalFilterInputs,
    val matches: List<CatalogueEntry>,
)

private fun filterCatalogueLocalEntries(inputs: CatalogueLocalFilterInputs): List<CatalogueEntry> =
    filterCatalogueEntriesByProperties(
        filterCatalogueEntriesByCollection(
            filterCatalogueEntriesByCategory(
                searchCatalogueEntries(inputs.entries, inputs.query, inputs.scope),
                inputs.categoryId,
            ),
            inputs.collectionId,
        ),
        inputs.propertyFilters,
        inputs.tag,
    )

@Composable
private fun rememberCatalogueLocalMatches(
    inputs: CatalogueLocalFilterInputs,
    workspaceId: String?,
    authorityKey: String?,
): List<CatalogueEntry> {
    val state = remember(workspaceId, authorityKey) {
        mutableStateOf(
            CatalogueLocalMatchState(
                inputs = inputs,
                matches = filterCatalogueLocalEntries(inputs),
            ),
        )
    }
    LaunchedEffect(workspaceId, authorityKey, inputs) {
        if (state.value.inputs == inputs) return@LaunchedEffect
        val matches = withContext(Dispatchers.Default) { filterCatalogueLocalEntries(inputs) }
        currentCoroutineContext().ensureActive()
        state.value = CatalogueLocalMatchState(inputs, matches)
    }
    return state.value.matches
}

private fun CatalogueEntry.isVisibleCatalogueRecord(): Boolean = !isArchived && !isDeleted

/**
 * Makes a restored result snapshot honest after Room changes a cached node's lifecycle
 * state while its detail screen is open.  A canonical entry present in the current
 * cache is always rendered from that current projection; if it has been archived since,
 * it is excluded.  A server result not yet cached on this phone remains visible so a
 * live paginated search does not lose remote pages.  Local captures must still exist in
 * the active corpus rather than surviving as a phantom saved row.
 *
 * Archived results never come from here: that scope shows the matches on this phone.
 */
internal fun reconcileRestoredCatalogueResults(
    savedEntries: List<CatalogueEntry>,
    activeEntries: List<CatalogueEntry>,
    archivedEntries: List<CatalogueEntry>,
    matchingLocalEntries: List<CatalogueEntry>? = null,
): List<CatalogueEntry> {
    val activeById = activeEntries.associateBy(CatalogueEntry::id)
    val archivedIds = archivedEntries.mapTo(mutableSetOf(), CatalogueEntry::id)
    val currentLocals = matchingLocalEntries?.filter { it.source == CatalogueEntrySource.Local }
    val matchingLocalIds = currentLocals?.mapTo(mutableSetOf(), CatalogueEntry::id)
    val reconciled = savedEntries.mapNotNull { saved ->
        when (saved.source) {
            CatalogueEntrySource.Local -> activeById[saved.id]?.takeIf { current ->
                current.source == CatalogueEntrySource.Canonical ||
                    matchingLocalIds == null || current.id in matchingLocalIds
            }

            CatalogueEntrySource.Canonical -> {
                when {
                    activeById.containsKey(saved.id) -> activeById.getValue(saved.id)

                    // The record is known, but belongs only to the archived view.
                    saved.id in archivedIds -> null

                    // A cached canonical row that is now absent from both views
                    // is a deleted/tombstoned record.  It must not reappear from
                    // SaveableStateHolder's old result snapshot.
                    saved.isCachedCanonical -> null

                    // Keep a live server-page result that has not been cached on
                    // this phone. It has no local lifecycle state to reconcile.
                    else -> saved.takeIf(CatalogueEntry::isVisibleCatalogueRecord)
                }
            }
        }
    }
    val seen = reconciled.mapTo(mutableSetOf(), CatalogueEntry::id)
    val newLocals = currentLocals.orEmpty().filter {
        it.id !in seen && activeById[it.id]?.source == CatalogueEntrySource.Local
    }
    return (reconciled + newLocals).filter(CatalogueEntry::isVisibleCatalogueRecord)
}

internal fun decodeSavedCatalogueFilters(encoded: String): List<CataloguePropertyFilter> {
    if (encoded.codePointCount(0, encoded.length) > 8192) return emptyList()
    return try {
        PrinterJson.format.decodeFromString<List<CataloguePropertyFilter>>(encoded)
            .takeIf { validateCatalogueFilters(it, null).isSuccess }.orEmpty()
    } catch (_: SerializationException) {
        emptyList()
    } catch (_: IllegalArgumentException) {
        emptyList()
    }
}

internal fun hasLiveImageSearch(
    imageMode: Boolean,
    imageName: String?,
    workspaceId: String?,
    searchState: CatalogueSearchUiState,
    categoryId: String? = null,
    collectionId: String? = null,
): Boolean = imageMode &&
    imageName != null &&
    searchState.active &&
    searchState.workspaceId == workspaceId &&
    searchState.imageName == imageName &&
    searchState.categoryId == categoryId && searchState.collectionId == collectionId

internal fun hasLiveTextSearch(
    workspaceId: String?,
    query: String,
    mode: CatalogueSearchMode,
    semanticSources: Set<CatalogueSemanticSource>,
    scope: CatalogueScope,
    searchState: CatalogueSearchUiState,
    categoryId: String? = null,
    collectionId: String? = null,
): Boolean = searchState.active &&
    searchState.workspaceId == workspaceId &&
    searchState.imageName == null &&
    searchState.query == query &&
    searchState.scope == scope &&
    if (scope == CatalogueScope.Archived) {
        // Archived deliberately discards semantic input and never calls a server.
        // Its saved local search is identified only by workspace/query/scope.
        searchState.categoryId == null
    } else {
        searchState.mode == mode && searchState.semanticSources == semanticSources &&
            searchState.categoryId == categoryId && searchState.collectionId == collectionId
    }

@Composable
private fun CatalogueCard(
    entry: CatalogueEntry,
    lentTo: String?,
    toBuy: Int?,
    onOpen: (CatalogueEntry) -> Unit,
) {
    PandaryCard(
        modifier = Modifier
            .fillMaxWidth()
            .testTag("catalogue-entry-${entry.id}")
            .semantics { role = Role.Button },
        selected = entry.id == LocalOpenBeside.current,
        onClick = { onOpen(entry) },
    ) {
        Row(
            modifier = Modifier.padding(horizontal = 13.dp, vertical = 11.dp),
            horizontalArrangement = Arrangement.spacedBy(12.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            CatalogueThumbnail(entry, size = 48.dp)
            Column(
                modifier = Modifier.weight(1f),
                verticalArrangement = Arrangement.spacedBy(3.dp),
            ) {
                Text(
                    entry.cardTitle(),
                    style = MaterialTheme.typography.titleMedium,
                    maxLines = 2,
                    overflow = TextOverflow.Ellipsis,
                )
                Text(
                    listOfNotNull(
                        kindName(entry.kindLabel),
                        entry.state.label,
                        t("AI suggestion").takeIf {
                            entry.titleSource == CatalogueTitleSource.Suggested
                        },
                    ).joinToString(" · "),
                    style = MaterialTheme.typography.labelMedium,
                    color = PandaryDesign.colors.faint,
                    maxLines = 1,
                    overflow = TextOverflow.Ellipsis,
                )
                WhereLine(
                    if (entry.isPart) Icons.Rounded.Build else Icons.Rounded.LocationOn,
                    entry.whereText().ifBlank { t("No place assigned") },
                )
                // The place only says where it belongs.
                lentTo?.let {
                    WhereLine(Icons.Rounded.Handshake, t("Lent to {borrower}", "borrower" to it))
                }
                toBuy?.let {
                    WhereLine(
                        Icons.Rounded.ShoppingCart,
                        t("Buy {count, number}", "count" to it),
                    )
                }
            }
        }
    }
}

@Composable
private fun WhereLine(icon: ImageVector, text: String) {
    Row(
        horizontalArrangement = Arrangement.spacedBy(4.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Icon(
            icon,
            contentDescription = null,
            modifier = Modifier.size(13.dp),
            tint = PandaryDesign.colors.faint,
        )
        Text(
            text,
            color = PandaryDesign.colors.faint,
            style = MaterialTheme.typography.labelMedium,
            maxLines = 1,
            overflow = TextOverflow.Ellipsis,
        )
    }
}

@Composable
internal fun CatalogueThumbnail(entry: CatalogueEntry, size: Dp = 58.dp) {
    val bitmap = rememberEntryThumbnail(entry, tileSize = size)
    if (bitmap != null) {
        Image(
            bitmap = requireNotNull(bitmap),
            contentDescription = t("Photo of {title}", "title" to entry.cardTitle()),
            modifier = Modifier.size(size).clip(RoundedCornerShape(12.dp))
                .testTag("catalogue-thumbnail-${entry.id}"),
            contentScale = ContentScale.Crop,
        )
    } else {
        IconTile(
            icon = entry.primaryIcon,
            contentDescription = null,
            modifier = Modifier.size(size),
        )
    }
}

@Composable
private fun EmptyCatalogueCard(hasAnyEntries: Boolean) {
    PandaryCard(modifier = Modifier.fillMaxWidth()) {
        Column(
            modifier = Modifier.fillMaxWidth().padding(28.dp),
            horizontalAlignment = Alignment.CenterHorizontally,
            verticalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            Icon(
                if (hasAnyEntries) Icons.Rounded.Search else Icons.Rounded.Inventory2,
                contentDescription = null,
                modifier = Modifier.size(32.dp),
                tint = MaterialTheme.colorScheme.primary,
            )
            Text(
                if (hasAnyEntries) {
                    t(
                        "Nothing matches yet",
                    )
                } else {
                    t("Your first capture will appear here")
                },
                style = MaterialTheme.typography.titleMedium,
            )
            Text(
                if (hasAnyEntries) {
                    t("Try fewer words or another filter.")
                } else {
                    t("It does not need a good name, or any name at all.")
                },
                color = PandaryDesign.colors.muted,
                style = MaterialTheme.typography.bodyMedium,
            )
        }
    }
}

private suspend fun readSearchImage(context: Context, uri: Uri): SelectedSearchImage =
    withContext(Dispatchers.IO) {
        val resolver = context.contentResolver
        val declaredSize = resolver.openAssetFileDescriptor(uri, "r")?.use { it.length }
        require(
            declaredSize == null ||
                declaredSize < 0 ||
                declaredSize <= PandaryCatalogueSearchApi.MAX_IMAGE_BYTES,
        ) {
            t("Choose an image no larger than 10 MB.")
        }
        val bytes = requireNotNull(resolver.openInputStream(uri)) {
            t("Could not open that image.")
        }.use { input ->
            val output = ByteArrayOutputStream()
            val buffer = ByteArray(DEFAULT_IMAGE_BUFFER_SIZE)
            var total = 0
            while (true) {
                val count = input.read(buffer)
                if (count < 0) break
                total += count
                require(total <= PandaryCatalogueSearchApi.MAX_IMAGE_BYTES) {
                    t("Choose an image no larger than 10 MB.")
                }
                output.write(buffer, 0, count)
            }
            output.toByteArray()
        }
        require(bytes.isNotEmpty()) { t("That image is empty.") }
        val mediaType = resolver.getType(uri)
            ?.substringBefore(';')
            ?.trim()
            ?.lowercase()
            ?.takeIf(ALLOWED_SEARCH_IMAGE_TYPES::contains)
            ?: throw IllegalArgumentException(
                t("Choose a JPEG, PNG, WebP, GIF, HEIC, or HEIF image."),
            )
        val name = resolver.query(uri, arrayOf(OpenableColumns.DISPLAY_NAME), null, null, null)
            ?.use { cursor ->
                if (cursor.moveToFirst()) cursor.getString(0) else null
            }
            ?.trim()
            ?.takeIf(String::isNotEmpty)
            .orEmpty()
        SelectedSearchImage(bytes = bytes, mediaType = mediaType, name = name)
    }

private val CatalogueEntry.primaryIcon: ImageVector
    get() = when {
        kindKey == "book" -> Icons.Rounded.Book
        !isItem -> Icons.Rounded.LocationOn
        hasPhoto -> Icons.Rounded.PhotoCamera
        audioPath != null -> Icons.Rounded.GraphicEq
        localNote != null -> Icons.Rounded.Description
        else -> Icons.Rounded.Inventory2
    }

private data class SelectedSearchImage(
    val bytes: ByteArray,
    val mediaType: String,
    val name: String,
)

private const val DEFAULT_IMAGE_BUFFER_SIZE = 16 * 1024
private val ALLOWED_SEARCH_IMAGE_TYPES = setOf(
    "image/jpeg",
    "image/png",
    "image/webp",
    "image/gif",
    "image/heic",
    "image/heif",
)
