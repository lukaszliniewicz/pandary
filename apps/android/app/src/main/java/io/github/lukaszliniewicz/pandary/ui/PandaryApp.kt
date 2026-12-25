package io.github.lukaszliniewicz.pandary.ui

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.WindowInsetsSides
import androidx.compose.foundation.layout.consumeWindowInsets
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.only
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.ArrowBack
import androidx.compose.material.icons.automirrored.rounded.FactCheck
import androidx.compose.material.icons.rounded.AccountTree
import androidx.compose.material.icons.rounded.AddAPhoto
import androidx.compose.material.icons.rounded.CloudQueue
import androidx.compose.material.icons.rounded.Event
import androidx.compose.material.icons.rounded.Handshake
import androidx.compose.material.icons.rounded.Search
import androidx.compose.material.icons.rounded.Settings
import androidx.compose.material.icons.rounded.ShoppingCart
import androidx.compose.material3.Badge
import androidx.compose.material3.BadgedBox
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.NavigationBar
import androidx.compose.material3.NavigationBarItem
import androidx.compose.material3.NavigationBarItemDefaults
import androidx.compose.material3.NavigationRail
import androidx.compose.material3.NavigationRailDefaults
import androidx.compose.material3.NavigationRailItem
import androidx.compose.material3.NavigationRailItemDefaults
import androidx.compose.material3.Scaffold
import androidx.compose.material3.SnackbarDuration
import androidx.compose.material3.SnackbarHost
import androidx.compose.material3.SnackbarHostState
import androidx.compose.material3.SnackbarResult
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.TopAppBar
import androidx.compose.material3.TopAppBarDefaults
import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.key
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.saveable.rememberSaveableStateHolder
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.viewmodel.compose.viewModel
import io.github.lukaszliniewicz.pandary.domain.CaptureMode
import io.github.lukaszliniewicz.pandary.domain.CaptureRecord
import io.github.lukaszliniewicz.pandary.domain.CatalogueEntry
import io.github.lukaszliniewicz.pandary.domain.DueDate
import io.github.lukaszliniewicz.pandary.domain.LAST_SERVICED_KEY
import io.github.lukaszliniewicz.pandary.domain.LocationNode
import io.github.lukaszliniewicz.pandary.domain.NodeReclassificationRecord
import io.github.lukaszliniewicz.pandary.domain.OutboxOperation
import io.github.lukaszliniewicz.pandary.domain.PandaryIdentity
import io.github.lukaszliniewicz.pandary.domain.PandarySnapshot
import io.github.lukaszliniewicz.pandary.domain.ProcessingRunRecord
import io.github.lukaszliniewicz.pandary.domain.SyncState
import io.github.lukaszliniewicz.pandary.domain.canRecordService
import io.github.lukaszliniewicz.pandary.domain.dueDates
import io.github.lukaszliniewicz.pandary.domain.lentRecords
import io.github.lukaszliniewicz.pandary.domain.newManualSplitDraft
import io.github.lukaszliniewicz.pandary.domain.newProposalSplitDraft
import io.github.lukaszliniewicz.pandary.domain.stockedRecords
import io.github.lukaszliniewicz.pandary.media.LocalServerPhotos
import io.github.lukaszliniewicz.pandary.media.ServerPhotos
import io.github.lukaszliniewicz.pandary.printing.AutoPrintOutcome
import io.github.lukaszliniewicz.pandary.text.t
import io.github.lukaszliniewicz.pandary.text.tc
import io.github.lukaszliniewicz.pandary.ui.components.KeptUnderneath
import io.github.lukaszliniewicz.pandary.ui.components.LocalOpenBeside
import io.github.lukaszliniewicz.pandary.ui.components.MovingPages
import io.github.lukaszliniewicz.pandary.ui.components.NothingChosen
import io.github.lukaszliniewicz.pandary.ui.components.ReadableWidth
import io.github.lukaszliniewicz.pandary.ui.components.StatusPill
import io.github.lukaszliniewicz.pandary.ui.components.StatusTone
import io.github.lukaszliniewicz.pandary.ui.components.TwoPanes
import io.github.lukaszliniewicz.pandary.ui.components.rememberWindowLayout
import io.github.lukaszliniewicz.pandary.ui.screens.AccountScreen
import io.github.lukaszliniewicz.pandary.ui.screens.AttributeDefinitionSettingsScreen
import io.github.lukaszliniewicz.pandary.ui.screens.CaptureScreen
import io.github.lukaszliniewicz.pandary.ui.screens.CatalogueDetailScreen
import io.github.lukaszliniewicz.pandary.ui.screens.CatalogueScreen
import io.github.lukaszliniewicz.pandary.ui.screens.DueScreen
import io.github.lukaszliniewicz.pandary.ui.screens.LentOutScreen
import io.github.lukaszliniewicz.pandary.ui.screens.PlaceScreen
import io.github.lukaszliniewicz.pandary.ui.screens.PlacesScreen
import io.github.lukaszliniewicz.pandary.ui.screens.PrinterSettingsScreen
import io.github.lukaszliniewicz.pandary.ui.screens.QueueScreen
import io.github.lukaszliniewicz.pandary.ui.screens.RecoveryScreen
import io.github.lukaszliniewicz.pandary.ui.screens.ReviewScreen
import io.github.lukaszliniewicz.pandary.ui.screens.SettingsHubScreen
import io.github.lukaszliniewicz.pandary.ui.screens.ShareDialog
import io.github.lukaszliniewicz.pandary.ui.screens.ShoppingScreen
import io.github.lukaszliniewicz.pandary.ui.screens.SplitEditorScreen
import io.github.lukaszliniewicz.pandary.ui.screens.SupplementCaptureContext
import io.github.lukaszliniewicz.pandary.ui.screens.canSupplementOnThisPhone
import io.github.lukaszliniewicz.pandary.ui.screens.displayTitle
import io.github.lukaszliniewicz.pandary.ui.screens.placeContents
import io.github.lukaszliniewicz.pandary.ui.screens.placeItemCounts
import io.github.lukaszliniewicz.pandary.ui.screens.rememberToday
import io.github.lukaszliniewicz.pandary.ui.theme.PandaryDesign
import java.time.LocalDate
import kotlinx.coroutines.launch
import kotlinx.serialization.json.JsonPrimitive

private enum class MainDestination(
    private val labelText: () -> String,
    val icon: ImageVector,
    val bottomNavigation: Boolean = true,
    /** What it opens can be shown beside it. */
    val hasListPane: Boolean = false,
) {
    Capture({ t("Capture") }, Icons.Rounded.AddAPhoto),
    Find({ t("Find") }, Icons.Rounded.Search),
    Places({ t("Places") }, Icons.Rounded.AccountTree, hasListPane = true),
    Queue({ t("Queue") }, Icons.Rounded.CloudQueue),
    Recovery({ t("Recovery") }, Icons.Rounded.CloudQueue, bottomNavigation = false),
    Review({ t("Review") }, Icons.AutoMirrored.Rounded.FactCheck, bottomNavigation = false),
    Due({ tc("page", "Coming up") }, Icons.Rounded.Event, false, hasListPane = true),
    LentOut({ t("Lent out") }, Icons.Rounded.Handshake, false, hasListPane = true),
    Shopping({ t("Shopping list") }, Icons.Rounded.ShoppingCart, false, hasListPane = true),
    Settings({ t("Setup") }, Icons.Rounded.Settings, hasListPane = true),
    ;

    val label get() = labelText()
}

internal enum class SetupPage(private val titleText: () -> String) {
    Hub({ t("Setup") }),
    ServerAndAccount({ t("Server & account") }),
    PrintersAndLabels({ t("Printers & labels") }),
    Properties({ t("Properties") }),
    ;

    val title get() = titleText()
}

private const val CATALOGUE_SCREEN_STATE_KEY = "catalogue-screen"

internal fun isOpenCatalogueNodeMutation(operation: OutboxOperation, state: SyncState): Boolean =
    state !in setOf(SyncState.Synced, SyncState.Superseded) && operation in setOf(
        OutboxOperation.CreateLocation,
        OutboxOperation.UpsertLocation,
        OutboxOperation.EditNode,
        OutboxOperation.SetNodeAttribute,
        OutboxOperation.ClearNodeAttribute,
        OutboxOperation.SetNodeLoan,
        OutboxOperation.SetNodeStock,
        OutboxOperation.ChangeNodeQuantity,
        OutboxOperation.MoveNode,
        OutboxOperation.SplitNode,
        OutboxOperation.SetRepresentativeMedia,
        OutboxOperation.ArchiveNode,
        OutboxOperation.RestoreNode,
    )

@Composable
fun PandaryApp(
    viewModel: PandaryViewModel = viewModel(),
    /** Grows each time a notification asks for the Queue. */
    queueRequests: Int = 0,
    onRequestRecoveryUnlock: () -> Unit = {},
    onRecoveryDestinationChanged: (active: Boolean, workspaceId: String?) -> Unit = { _, _ -> },
) {
    val snapshot by viewModel.snapshot.collectAsStateWithLifecycle()
    val printingSnapshot by viewModel.printingSnapshot.collectAsStateWithLifecycle()
    val printerServerState by viewModel.printerServerState.collectAsStateWithLifecycle()
    val catalogueSearch by viewModel.catalogueSearch.collectAsStateWithLifecycle()
    val catalogueCorpus by viewModel.catalogueCorpus.collectAsStateWithLifecycle()
    val splitDraft by viewModel.manualSplitDraft.collectAsStateWithLifecycle()
    val reviewState by viewModel.review.collectAsStateWithLifecycle()
    var destination by rememberSaveable { mutableStateOf(MainDestination.Capture) }
    var setupPage by rememberSaveable { mutableStateOf(SetupPage.Hub) }
    var selectedCatalogueEntryId by rememberSaveable { mutableStateOf<String?>(null) }
    var supplementNodeId by rememberSaveable { mutableStateOf<String?>(null) }
    var supplementSequence by rememberSaveable { mutableStateOf(emptyList<String>()) }
    var supplementMode by rememberSaveable { mutableStateOf(CaptureMode.Speak) }
    var supplementAutoStart by rememberSaveable { mutableStateOf(false) }
    var supplementReturnToDetail by rememberSaveable { mutableStateOf(false) }
    var supplementAuthorityKey by rememberSaveable { mutableStateOf<String?>(null) }
    var supplementReturnDestination by rememberSaveable { mutableStateOf<MainDestination?>(null) }
    var placePhotoNodeId by rememberSaveable { mutableStateOf<String?>(null) }
    var selectedPlaceId by rememberSaveable { mutableStateOf<String?>(null) }
    // A record opened from the capture home or a place page returns there on Back.
    var recordReturnDestination by rememberSaveable { mutableStateOf<MainDestination?>(null) }
    // The records a person went through to get to the open one, which is the last.
    var recordTrail by rememberSaveable { mutableStateOf(emptyList<String>()) }

    /** Opens a record from anywhere but another record, and returns there on Back. */
    fun openRecord(nodeId: String, returnTo: MainDestination? = null) {
        recordTrail = emptyList()
        selectedCatalogueEntryId = nodeId
        recordReturnDestination = returnTo
        destination = MainDestination.Find
    }

    fun openRecordFrom(current: String, next: String) {
        recordTrail = (if (recordTrail.lastOrNull() == current) recordTrail else listOf(current)) +
            next
        selectedCatalogueEntryId = next
    }

    /** Back to the record it was opened from, or out of the records. */
    fun closeRecord() {
        val trail = recordTrail.takeIf { it.lastOrNull() == selectedCatalogueEntryId }
            ?.dropLast(1).orEmpty()
        recordTrail = trail
        if (trail.isNotEmpty()) {
            selectedCatalogueEntryId = trail.last()
            return
        }
        selectedCatalogueEntryId = null
        recordReturnDestination?.let { destination = it }
        recordReturnDestination = null
    }
    var savingSplit by remember { mutableStateOf(false) }
    val catalogueStateHolder = rememberSaveableStateHolder()
    val pages = remember { MovingPages() }
    val layout = rememberWindowLayout()
    // A place that sync has taken away is not open any more, though its id is still held.
    val openPlace = selectedPlaceId?.let { id -> snapshot.places.firstOrNull { it.id == id } }
    val snackbarHostState = remember { SnackbarHostState() }
    val scope = rememberCoroutineScope()
    val authenticated = printerServerState.authenticated
    val leaveRecovery = {
        viewModel.clearCaptureRecoveryForBackground()
        onRecoveryDestinationChanged(false, null)
    }
    val closeRecovery = {
        leaveRecovery()
        destination = MainDestination.Queue
    }
    val openRecovery = {
        val workspaceId = snapshot.workspaceId
        if (authenticated && workspaceId != null) {
            onRecoveryDestinationChanged(true, workspaceId)
            destination = MainDestination.Recovery
        }
    }
    val selectTab = { selected: MainDestination ->
        if (destination == MainDestination.Recovery) leaveRecovery()
        destination = selected
        selectedPlaceId = null
        recordReturnDestination = null
        if (selected != MainDestination.Find) selectedCatalogueEntryId = null
        if (selected == MainDestination.Settings) setupPage = SetupPage.Hub
    }
    var captureHasUnsavedInput by remember { mutableStateOf(false) }
    // Starts again with the activity, which counts the requests.
    var answeredQueueRequests by remember { mutableIntStateOf(0) }
    LaunchedEffect(queueRequests) {
        // Leaving Capture would discard a recording or a note. The badge still leads to the Queue.
        if (queueRequests > answeredQueueRequests && !captureHasUnsavedInput) {
            selectTab(MainDestination.Queue)
        }
        answeredQueueRequests = queueRequests
    }
    val visibleQueueEntries = if (authenticated) snapshot.outbox else snapshot.unscopedOutbox
    val visibleQueueCount =
        if (authenticated) snapshot.pendingCount else snapshot.unscopedPendingCount
    val cachedActiveCatalogueEntries = catalogueCorpus
        .takeIf { corpus ->
            corpus.isReady && corpus.workspaceId == snapshot.workspaceId &&
                corpus.authorityKey == snapshot.authorityKey
        }
        ?.entries
        .orEmpty()
    val cachedArchivedCatalogueEntries = catalogueCorpus
        .takeIf { corpus ->
            corpus.isReady && corpus.workspaceId == snapshot.workspaceId &&
                corpus.authorityKey == snapshot.authorityKey
        }
        ?.archivedEntries
        .orEmpty()
    val cachedCatalogueEntries = cachedActiveCatalogueEntries + cachedArchivedCatalogueEntries
    val activeSearchEntries = catalogueSearch
        .takeIf { search -> search.workspaceId == snapshot.workspaceId }
        ?.entries
        .orEmpty()
    val selectedCatalogueEntry = selectedCatalogueEntryId?.let { selectedId ->
        cachedCatalogueEntries.firstOrNull { entry -> entry.id == selectedId }
            ?: activeSearchEntries.firstOrNull { entry ->
                entry.id == selectedId && entry.isVisibleCatalogueRecord()
            }
    }
    val selectedCatalogueEntryIsCached = selectedCatalogueEntryId != null &&
        cachedCatalogueEntries.any { entry -> entry.id == selectedCatalogueEntryId }
    val selectedCatalogueNodeMutation = selectedCatalogueEntryId
        ?.takeIf { selectedCatalogueEntryIsCached }
        ?.let { selectedId ->
            snapshot.outbox.firstOrNull { operation ->
                operation.aggregateId == selectedId && isOpenCatalogueNodeMutation(
                    operation.operation,
                    operation.state,
                )
            }
        }
    val pendingNodeMutationIds = snapshot.outbox
        .asSequence()
        .filter { operation ->
            isOpenCatalogueNodeMutation(operation.operation, operation.state)
        }
        .map { operation -> operation.aggregateId }
        .toSet()
    val today = rememberToday()
    val attributeChanges = remember(snapshot.outbox) {
        snapshot.outbox.mapNotNull { operation ->
            operation.attributeChanges.takeIf { it.isNotEmpty() }
                ?.let { operation.aggregateId to it }
        }.toMap()
    }
    val dueDates = remember(
        cachedActiveCatalogueEntries,
        snapshot.attributeDefinitions,
        attributeChanges,
        today,
    ) {
        dueDates(
            cachedActiveCatalogueEntries,
            snapshot.attributeDefinitions,
            today,
            attributeChanges,
        )
    }
    val lentRecords = remember(
        cachedActiveCatalogueEntries,
        snapshot.attributeDefinitions,
        attributeChanges,
    ) {
        lentRecords(cachedActiveCatalogueEntries, snapshot.attributeDefinitions, attributeChanges)
    }
    val quantityChanges = remember(snapshot.outbox) {
        snapshot.outbox.filter { it.quantityChange != null }.sortedBy { it.createdAt }
            .groupBy({ it.aggregateId }, { requireNotNull(it.quantityChange) })
    }
    val stockedRecords = remember(
        cachedActiveCatalogueEntries,
        snapshot.attributeDefinitions,
        attributeChanges,
        quantityChanges,
    ) {
        stockedRecords(
            cachedActiveCatalogueEntries,
            snapshot.attributeDefinitions,
            attributeChanges,
            quantityChanges,
        )
    }
    val toBuy = remember(stockedRecords) {
        stockedRecords.filter { it.stock.buy > 0 }.associate { it.entry.id to it.stock.buy }
    }
    val lentTo = remember(lentRecords) { lentRecords.associate { it.entry.id to it.lentTo } }
    fun closeSupplement() {
        // A place photo session that ends without a saved photo must not leave its cover request
        // behind for unrelated evidence added later.
        placePhotoNodeId?.let(viewModel::cancelPlaceCover)
        placePhotoNodeId = null
        supplementNodeId = null
        supplementAutoStart = false
        supplementSequence = emptyList()
        destination = supplementReturnDestination ?: MainDestination.Find
        supplementReturnDestination = null
    }

    fun openSupplement(entry: CatalogueEntry, mode: CaptureMode, sequence: List<CatalogueEntry>) {
        if (snapshot.workspaceId == null || snapshot.authorityKey == null ||
            !entry.canSupplementOnThisPhone() ||
            cachedActiveCatalogueEntries.none { it.id == entry.id }
        ) {
            return
        }
        val draft = snapshot.activeCaptureDraft
        if (draft != null && draft.targetNodeId != entry.id) {
            scope.launch {
                snackbarHostState.showSnackbar(
                    t("Finish or discard your current draft before adding to another record."),
                )
            }
            destination = MainDestination.Capture
            return
        }
        supplementReturnToDetail = selectedCatalogueEntryId != null
        supplementSequence = sequence.filter { it.canSupplementOnThisPhone() }
            .map(CatalogueEntry::id).distinct().let { ids ->
                ids.takeIf { entry.id in it } ?: listOf(entry.id)
            }
        supplementNodeId = entry.id
        supplementMode = mode
        supplementAutoStart = draft == null
        supplementAuthorityKey = snapshot.authorityKey
        destination = MainDestination.Find
    }

    fun supplementContextFor(nodeId: String, autoStart: Boolean): SupplementCaptureContext? {
        val workspace = snapshot.workspaceId ?: return null
        val authority = snapshot.authorityKey ?: return null
        val entry = cachedActiveCatalogueEntries.firstOrNull { it.id == nodeId }
        val draft = snapshot.activeCaptureDraft?.takeIf { it.targetNodeId == nodeId }
        val title = draft?.targetNodeTitle ?: entry?.title ?: return null
        val position = supplementSequence.indexOf(nodeId).takeIf { it >= 0 } ?: 0
        val next = supplementSequence.drop(position + 1).firstNotNullOfOrNull { id ->
            cachedActiveCatalogueEntries.firstOrNull {
                it.id == id && it.canSupplementOnThisPhone()
            }
        }
        return SupplementCaptureContext(
            placePhoto = nodeId == placePhotoNodeId,
            nodeId = nodeId,
            title = title,
            workspaceId = workspace,
            authorityKey = draft?.targetAuthorityKey ?: authority,
            initialMode = draft?.mode ?: supplementMode,
            autoStart = autoStart,
            position = position + 1,
            total = supplementSequence.size.coerceAtLeast(1),
            nextTitle = next?.title,
        )
    }

    val supplementContext = supplementNodeId?.takeIf {
        supplementAuthorityKey == snapshot.authorityKey
    }?.let { supplementContextFor(it, supplementAutoStart) }

    fun supplementSaved(record: CaptureRecord, advance: Boolean) {
        if (record.targetNodeId != supplementNodeId ||
            record.targetAuthorityKey != snapshot.authorityKey
        ) {
            return
        }
        if (record.targetNodeId == placePhotoNodeId) placePhotoNodeId = null
        val index = supplementSequence.indexOf(record.targetNodeId)
        val next = if (advance && index >= 0) {
            supplementSequence.drop(index + 1).firstOrNull { id ->
                cachedActiveCatalogueEntries.any { it.id == id && it.canSupplementOnThisPhone() }
            }
        } else {
            null
        }
        if (next == null) {
            if (supplementReturnToDetail) selectedCatalogueEntryId = record.targetNodeId
            closeSupplement()
        } else {
            supplementNodeId = next
            supplementAutoStart = false
        }
    }

    fun placePhotoTarget(nodeId: String?): String? = nodeId?.takeIf { id ->
        cachedActiveCatalogueEntries.any { it.id == id && it.canSupplementOnThisPhone() }
    }

    // Photographs a place as added evidence and returns to where the user started.
    // replaceCover makes the session's first photo the place's cover.
    fun openPlacePhoto(nodeId: String, replaceCover: Boolean = true) {
        val entry = cachedActiveCatalogueEntries.firstOrNull {
            it.id == nodeId && it.canSupplementOnThisPhone()
        } ?: return
        val origin = destination
        openSupplement(entry, CaptureMode.Snap, listOf(entry))
        if (supplementNodeId == nodeId) {
            supplementReturnToDetail = false
            supplementReturnDestination = origin
            placePhotoNodeId = nodeId
            if (replaceCover) viewModel.requestPlaceCover(nodeId)
        }
    }

    LaunchedEffect(snapshot.workspaceId, snapshot.authorityKey) {
        if (supplementAuthorityKey != null && supplementAuthorityKey != snapshot.authorityKey) {
            supplementNodeId = null
            supplementAutoStart = false
        }
    }

    val selectedProcessingRun = selectedCatalogueEntryId
        ?.takeIf { selectedCatalogueEntryIsCached }
        ?.let { selectedId ->
            snapshot.processingRuns
                .filter { run -> run.nodeId == selectedId }
                .maxWithOrNull(compareBy<ProcessingRunRecord> { it.updatedAt }.thenBy { it.id })
        }
    val selectedProcessingOperation = selectedCatalogueEntryId
        ?.takeIf { selectedCatalogueEntryIsCached }
        ?.let { selectedId ->
            snapshot.outbox.firstOrNull { operation ->
                operation.aggregateId == selectedId &&
                    operation.operation == OutboxOperation.ProcessNode &&
                    operation.state !in setOf(SyncState.Synced, SyncState.Superseded)
            }
        }
    val selectedProcessingRetryOperation = selectedProcessingRun?.let { run ->
        snapshot.outbox.firstOrNull { operation ->
            operation.aggregateId == run.id &&
                operation.operation == OutboxOperation.RetryProcessingRun &&
                operation.state !in setOf(SyncState.Synced, SyncState.Superseded)
        }
    }

    LaunchedEffect(destination, authenticated, snapshot.workspaceId) {
        if (destination == MainDestination.Recovery) {
            if (!authenticated || snapshot.workspaceId == null) {
                closeRecovery()
            } else {
                onRecoveryDestinationChanged(true, snapshot.workspaceId)
            }
        } else {
            viewModel.clearCaptureRecoveryForBackground()
            onRecoveryDestinationChanged(false, null)
        }
    }
    val selectedReclassification = selectedCatalogueEntryId
        ?.takeIf { selectedCatalogueEntryIsCached }
        ?.let { selectedId ->
            snapshot.reclassifications
                .filter { correction -> correction.nodeId == selectedId }
                .maxWithOrNull(
                    compareBy<NodeReclassificationRecord> {
                        it.updatedAt
                    }.thenBy { it.id },
                )
        }
    val selectedReclassificationOperation = selectedCatalogueEntryId
        ?.takeIf { selectedCatalogueEntryIsCached }
        ?.let { selectedId ->
            snapshot.outbox.firstOrNull { operation ->
                operation.aggregateId == selectedId &&
                    operation.operation == OutboxOperation.RequestReclassification &&
                    operation.state !in setOf(SyncState.Synced, SyncState.Superseded)
            }
        }
    val selectedLabelOperation = selectedCatalogueEntryId
        ?.takeIf { selectedCatalogueEntryIsCached }
        ?.let { selectedId ->
            snapshot.outbox.firstOrNull { operation ->
                operation.aggregateId == selectedId &&
                    operation.operation == OutboxOperation.BindLabel &&
                    operation.state !in setOf(SyncState.Synced, SyncState.Superseded)
            }
        }

    LaunchedEffect(
        selectedCatalogueEntryId,
        catalogueCorpus.isReady,
        catalogueCorpus.workspaceId,
        snapshot.workspaceId,
        selectedCatalogueEntry,
    ) {
        if (
            selectedCatalogueEntryId != null &&
            catalogueCorpus.isReady &&
            catalogueCorpus.workspaceId == snapshot.workspaceId &&
            selectedCatalogueEntry == null
        ) {
            selectedCatalogueEntryId = null
            recordReturnDestination = null
        }
    }

    LaunchedEffect(snapshot.workspaceId, splitDraft?.source?.workspaceId) {
        val draftWorkspaceId = splitDraft?.source?.workspaceId ?: return@LaunchedEffect
        if (snapshot.workspaceId != draftWorkspaceId) {
            savingSplit = false
            viewModel.closeManualSplitDraft()
        }
    }

    LaunchedEffect(
        destination,
        selectedCatalogueEntryId,
        splitDraft?.editorId,
        snapshot.workspaceId,
    ) {
        if (destination == MainDestination.Find && selectedCatalogueEntryId == null &&
            splitDraft == null
        ) {
            viewModel.refreshReview()
        }
    }

    LaunchedEffect(
        destination,
        printerServerState.authenticated,
        printerServerState.workspaceId,
        reviewState.workspaceId,
        snapshot.workspaceId,
    ) {
        if (
            destination == MainDestination.Review &&
            (
                !printerServerState.authenticated ||
                    printerServerState.workspaceId != snapshot.workspaceId ||
                    reviewState.workspaceId != snapshot.workspaceId
                )
        ) {
            destination = MainDestination.Find
        }
    }

    LaunchedEffect(viewModel) {
        viewModel.messages.collect { message -> snackbarHostState.showSnackbar(message) }
    }

    LaunchedEffect(viewModel) {
        viewModel.labelPrintEvents.collect { event ->
            when (val outcome = event.outcome) {
                is AutoPrintOutcome.Printed -> launch {
                    snackbarHostState.showSnackbar(
                        t(
                            "Label for {locationName} sent to {printerName}.",
                            "locationName" to event.locationName,
                            "printerName" to outcome.printerName,
                        ),
                    )
                }

                is AutoPrintOutcome.NeedsAttention -> launch {
                    val action = outcome.reason.snackbarAction()
                    val result = snackbarHostState.showSnackbar(
                        message = "${event.locationName}: ${outcome.message}",
                        actionLabel = action.label,
                        withDismissAction = true,
                        duration = SnackbarDuration.Long,
                    )
                    if (result == SnackbarResult.ActionPerformed) {
                        when (action) {
                            LabelPrintAction.Retry -> viewModel.retryLabelPrint(event.jobId)

                            LabelPrintAction.Printers -> {
                                destination = MainDestination.Settings
                                setupPage = SetupPage.PrintersAndLabels
                            }
                        }
                    }
                }
            }
        }
    }

    androidx.activity.compose.BackHandler(
        enabled = destination == MainDestination.Find && selectedCatalogueEntryId != null,
    ) {
        closeRecord()
    }

    androidx.activity.compose.BackHandler(
        enabled = destination == MainDestination.Find && splitDraft != null && !savingSplit,
    ) {
        viewModel.closeManualSplitDraft()
    }

    androidx.activity.compose.BackHandler(
        enabled = destination == MainDestination.Places && openPlace != null,
    ) {
        selectedPlaceId = null
    }

    androidx.activity.compose.BackHandler(
        enabled = destination == MainDestination.Review || destination == MainDestination.Due ||
            destination == MainDestination.LentOut || destination == MainDestination.Shopping,
    ) {
        destination = MainDestination.Find
    }

    androidx.activity.compose.BackHandler(enabled = destination == MainDestination.Recovery) {
        closeRecovery()
    }

    androidx.activity.compose.BackHandler(
        enabled = destination == MainDestination.Settings && setupPage != SetupPage.Hub &&
            // Beside the list of pages, the first one stands in for the hub.
            !(layout.twoPanes && setupPage == SetupPage.ServerAndAccount),
    ) {
        setupPage = SetupPage.Hub
    }

    // Registered after the record handler so Back leaves Add evidence first, as the top-bar
    // arrow does, instead of closing the record underneath or the whole app.
    androidx.activity.compose.BackHandler(
        enabled = destination == MainDestination.Find && supplementContext != null,
    ) {
        closeSupplement()
    }

    val findListVisible = supplementContext == null && splitDraft == null &&
        selectedCatalogueEntry == null
    val onFindList = destination == MainDestination.Find && findListVisible &&
        selectedCatalogueEntryId == null
    val reviewLabel = reviewState
        .takeIf { review ->
            printerServerState.authenticated &&
                printerServerState.workspaceId == snapshot.workspaceId &&
                review.workspaceId == snapshot.workspaceId &&
                review.loaded
        }
        ?.let { review ->
            val count = review.affectedRecordCount + viewModel.requests.ready.size
            if (count >
                0
            ) if (review.complete) {
                t("Review {count, number}", "count" to count)
            } else {
                t(
                    "Review {count, number}+",
                    "count" to count,
                )
            } else {
                null
            }
        }

    // With room for two panes, the list a page was opened from stays beside it.
    val listBeside = when {
        !layout.twoPanes -> null

        destination == MainDestination.Find ->
            (
                recordReturnDestination?.takeIf { it != MainDestination.Capture }
                    ?: MainDestination.Find
                )
                .takeIf { supplementContext == null && splitDraft == null }

        else -> destination.takeIf { it.hasListPane }
    }
    val shownSetupPage = if (listBeside != null && setupPage == SetupPage.Hub) {
        SetupPage.ServerAndAccount
    } else {
        setupPage
    }
    // What was shown and perhaps filled in stays open when the window gets narrower.
    LaunchedEffect(destination, setupPage, shownSetupPage) {
        if (destination == MainDestination.Settings) setupPage = shownSetupPage
    }

    @Composable
    fun PageBar(beside: Boolean = false) {
        PandaryTopBar(
            title = when {
                destination == MainDestination.Find &&
                    supplementContext?.placePhoto == true ->
                    t("Photo of place")

                destination == MainDestination.Find && supplementContext != null ->
                    t("Add evidence")

                destination == MainDestination.Find && splitDraft != null ->
                    t("Split into items")

                // The page header carries the name; the bar only says what kind of page this is.
                destination == MainDestination.Find && selectedCatalogueEntry != null ->
                    if (selectedCatalogueEntry.isContainer) t("Place") else t("Item")

                destination == MainDestination.Places && openPlace != null ->
                    t("Place")

                destination == MainDestination.Review -> t("Review")

                destination == MainDestination.Recovery -> t("Recovery")

                destination == MainDestination.Settings -> shownSetupPage.title

                else -> destination.label
            },
            code = selectedCatalogueEntry
                ?.takeIf {
                    destination == MainDestination.Find &&
                        supplementContext == null &&
                        splitDraft == null
                }
                ?.code,
            onNavigateBack = when {
                // The list beside the page is the way back.
                beside && recordTrail.size <= 1 -> null

                destination == MainDestination.Find && supplementContext != null -> {
                    { closeSupplement() }
                }

                destination == MainDestination.Find &&
                    splitDraft != null && !savingSplit -> {
                    { viewModel.closeManualSplitDraft() }
                }

                destination == MainDestination.Find && selectedCatalogueEntryId != null -> {
                    { closeRecord() }
                }

                destination == MainDestination.Settings && setupPage != SetupPage.Hub -> {
                    { setupPage = SetupPage.Hub }
                }

                destination == MainDestination.Places && openPlace != null -> {
                    { selectedPlaceId = null }
                }

                destination == MainDestination.Review ||
                    destination == MainDestination.Due ||
                    destination == MainDestination.LentOut ||
                    destination == MainDestination.Shopping -> {
                    { destination = MainDestination.Find }
                }

                destination == MainDestination.Recovery -> {
                    closeRecovery
                }

                else -> null
            },
            inPane = beside,
            backContentDescription = when {
                destination == MainDestination.Find && splitDraft != null -> t("Cancel split")

                destination == MainDestination.Find && recordTrail.size > 1 ->
                    t("Back to the record before")

                destination == MainDestination.Find && selectedCatalogueEntryId != null ->
                    when (recordReturnDestination) {
                        MainDestination.Capture -> t("Back to Capture")
                        MainDestination.Places -> t("Back to the place")
                        MainDestination.Due -> t("Back to what is coming up")
                        MainDestination.LentOut -> t("Back to what is lent out")
                        MainDestination.Shopping -> t("Back to the shopping list")
                        else -> t("Back to Find")
                    }

                destination == MainDestination.Review ||
                    destination == MainDestination.Due ||
                    destination == MainDestination.LentOut ||
                    destination == MainDestination.Shopping -> t("Back to catalogue")

                destination == MainDestination.Places -> t("Back to Places")

                else -> t("Back to Setup")
            },
        )
    }

    @Composable
    fun CatalogueList(shown: Boolean) {
        pages.Page("find") {
            catalogueStateHolder.SaveableStateProvider(CATALOGUE_SCREEN_STATE_KEY) {
                FindList(
                    viewModel = viewModel,
                    shown = shown,
                    snapshot = snapshot,
                    entries = cachedActiveCatalogueEntries,
                    archivedEntries = cachedArchivedCatalogueEntries,
                    searchState = catalogueSearch,
                    reviewLabel = reviewLabel,
                    onOpenReview = { destination = MainDestination.Review },
                    dueDates = dueDates,
                    today = today,
                    onOpenDue = { destination = MainDestination.Due },
                    lentTo = lentTo,
                    onOpenLent = { destination = MainDestination.LentOut },
                    toBuy = toBuy,
                    onOpenShopping = { destination = MainDestination.Shopping },
                    onOpenEntry = { entry -> openRecord(entry.id) },
                    onOpenScanned = { nodeId ->
                        // A box is scanned to see what is in it, which its place shows.
                        if (snapshot.places.any { it.id == nodeId }) {
                            selectedPlaceId = nodeId
                            destination = MainDestination.Places
                        } else {
                            openRecord(nodeId)
                        }
                    },
                    onMessage = { message ->
                        scope.launch { snackbarHostState.showSnackbar(message) }
                    },
                )
            }
        }
    }

    @Composable
    fun CapturePage() {
        val creatingLocation by viewModel.creatingLocation.collectAsStateWithLifecycle()
        val lastCapture = snapshot.captures.firstOrNull { it.targetNodeId == null }
        val lastCaptureEntry = remember(lastCapture?.id, cachedActiveCatalogueEntries) {
            lastCapture?.let { capture ->
                cachedActiveCatalogueEntries.firstOrNull { it.id == capture.id }
            }
        }
        val currentPlaceId = snapshot.currentCaptureDestination?.id
        val currentPlaceEntry = remember(currentPlaceId, cachedActiveCatalogueEntries) {
            currentPlaceId?.let { id ->
                cachedActiveCatalogueEntries.firstOrNull { it.id == id }
            }
        }
        val currentPlaceItems = remember(
            currentPlaceId,
            snapshot.places,
            cachedActiveCatalogueEntries,
        ) {
            currentPlaceId?.let { placeId ->
                placeContents(placeId, snapshot.places, cachedActiveCatalogueEntries)
                    .items
            }.orEmpty()
        }
        CaptureScreen(
            nodeKinds = snapshot.nodeKinds,
            locations = snapshot.captureDestinations,
            currentLocation = snapshot.currentCaptureDestination,
            lastCapture = lastCapture,
            lastCaptureEntry = lastCaptureEntry,
            currentPlaceEntry = currentPlaceEntry,
            currentPlaceItems = currentPlaceItems,
            activeDraft = snapshot.activeCaptureDraft,
            queueCount = visibleQueueCount,
            allocateCaptureTarget = viewModel::allocateCaptureTarget,
            captureTargetFor = viewModel::captureTargetFor,
            onSelectLocation = viewModel::selectLocation,
            onCreateLocation = viewModel::createLocation,
            creatingLocation = creatingLocation,
            onPersistDraft = viewModel::persistCaptureDraft,
            onFinalizeDraft = viewModel::finalizeCaptureDraft,
            onDiscardDraft = viewModel::discardCaptureDraft,
            supplement = snapshot.activeCaptureDraft?.targetNodeId?.let {
                supplementContextFor(it, autoStart = false)
            },
            onSupplementSaved = { record, _ ->
                if (record.targetNodeId == placePhotoNodeId) placePhotoNodeId = null
                selectedCatalogueEntryId = record.targetNodeId
                closeSupplement()
            },
            onSupplementClosed = { closeSupplement() },
            onOpenQueue = { destination = MainDestination.Queue },
            onUnsavedInput = { captureHasUnsavedInput = it },
            onMessage = { message ->
                scope.launch { snackbarHostState.showSnackbar(message) }
            },
            onResolveLabel = viewModel::resolveScannedLabel,
            onOpenRecord = { nodeId ->
                openRecord(nodeId, MainDestination.Capture)
            },
            onPhotographPlace = placePhotoTarget(
                snapshot.currentCaptureDestination?.id,
            )?.let { nodeId -> { openPlacePhoto(nodeId) } },
        )
    }

    @Composable
    fun OpenOnFind() {
        pages.Page("open-on-find") {
            // Whatever is open on top of the Find list, if anything.
            supplementContext?.let { context ->
                key(context.nodeId, context.authorityKey) {
                    CaptureScreen(
                        nodeKinds = snapshot.nodeKinds,
                        locations = snapshot.captureDestinations,
                        currentLocation = snapshot.currentCaptureDestination,
                        lastCapture = null,
                        activeDraft = snapshot.activeCaptureDraft?.takeIf {
                            it.targetNodeId == context.nodeId &&
                                it.targetAuthorityKey == context.authorityKey
                        },
                        queueCount = visibleQueueCount,
                        allocateCaptureTarget = viewModel::allocateCaptureTarget,
                        captureTargetFor = viewModel::captureTargetFor,
                        onSelectLocation = viewModel::selectLocation,
                        onCreateLocation = viewModel::createLocation,
                        onPersistDraft = viewModel::persistCaptureDraft,
                        onFinalizeDraft = viewModel::finalizeCaptureDraft,
                        onDiscardDraft = viewModel::discardCaptureDraft,
                        onOpenQueue = {
                            supplementNodeId = null
                            destination = MainDestination.Queue
                        },
                        onMessage = { message ->
                            scope.launch { snackbarHostState.showSnackbar(message) }
                        },
                        onUnsavedInput = { captureHasUnsavedInput = it },
                        supplement = context,
                        onSupplementSaved = ::supplementSaved,
                        onSupplementClosed = ::closeSupplement,
                    )
                }
            } ?: splitDraft?.let { draft ->
                SplitEditorScreen(
                    draft = draft,
                    onDraftChange = viewModel::updateManualSplitDraft,
                    onCancel = viewModel::closeManualSplitDraft,
                    onSave = { submitted ->
                        savingSplit = true
                        viewModel.queueSplit(submitted) {
                            savingSplit = false
                        }
                    },
                    allocatePartId = { PandaryIdentity.newUuidV7().toString() },
                    saving = savingSplit,
                )
            } ?: selectedCatalogueEntry?.let { entry ->
                viewModel.sharing?.let { ShareDialog(it, viewModel::closeSharing) }
                CatalogueDetailScreen(
                    entry = entry,
                    cachedOnDevice = selectedCatalogueEntryIsCached,
                    onSupplement = { mode -> openSupplement(entry, mode, listOf(entry)) },
                    onDecideSuggestions = { decisions, onDone ->
                        viewModel.decideCatalogueSuggestions(entry.id, decisions, onDone)
                    },
                    pendingNodeMutation = selectedCatalogueNodeMutation?.state,
                    pendingAttributeChanges = selectedCatalogueNodeMutation
                        ?.attributeChanges.orEmpty(),
                    pendingNodeOperation = selectedCatalogueNodeMutation?.operation,
                    onEditCanonical = { name, description, descriptionEdited ->
                        selectedCatalogueEntryId?.let { nodeId ->
                            viewModel.editCanonicalNode(
                                nodeId = nodeId,
                                name = name,
                                description = description,
                                descriptionEdited = descriptionEdited,
                            )
                        }
                    },
                    attributeDefinitions = snapshot.attributeDefinitions.filter { definition ->
                        definition.appliesTo(entry.kindKey)
                    },
                    onSetCanonicalAttribute = { stableKey, value, unit ->
                        selectedCatalogueEntryId?.let { nodeId ->
                            viewModel.setCanonicalNodeAttribute(
                                nodeId,
                                stableKey,
                                value,
                                unit,
                            )
                        }
                    },
                    onClearCanonicalAttribute = { stableKey ->
                        selectedCatalogueEntryId?.let { nodeId ->
                            viewModel.clearCanonicalNodeAttribute(nodeId, stableKey)
                        }
                    },
                    onSetLoan = { loan ->
                        selectedCatalogueEntryId?.let { nodeId ->
                            viewModel.setCanonicalNodeLoan(nodeId, loan)
                        }
                    },
                    pendingCounts = quantityChanges[entry.id].orEmpty(),
                    onSetStock = { version, numbers ->
                        selectedCatalogueEntryId?.let { nodeId ->
                            viewModel.setCanonicalNodeStock(nodeId, version, numbers)
                        }
                    },
                    onCount = { by ->
                        selectedCatalogueEntryId?.let { nodeId ->
                            viewModel.changeCanonicalNodeQuantity(nodeId, by)
                        }
                    },
                    borrowers = remember(lentRecords) {
                        lentRecords.map { it.lentTo }.distinctBy(String::lowercase)
                    },
                    onShare = { viewModel.openSharing(entry) }.takeIf {
                        printerServerState.role in setOf("owner", "admin")
                    },
                    moveDestinationEntries = cachedCatalogueEntries,
                    onResolveLabel = viewModel::resolveScannedLabel,
                    onMoveCanonical = { destinationId ->
                        selectedCatalogueEntryId?.let { nodeId ->
                            viewModel.moveCanonicalItem(nodeId, destinationId)
                        }
                    },
                    onOpenSplitEditor = {
                        val workspaceId = snapshot.workspaceId
                        if (workspaceId == null) {
                            scope.launch {
                                snackbarHostState.showSnackbar(
                                    t("Sign in before splitting a catalogue record."),
                                )
                            }
                        } else {
                            runCatching {
                                entry.newManualSplitDraft(
                                    workspaceId = workspaceId,
                                    allocateId = { PandaryIdentity.newUuidV7().toString() },
                                )
                            }.onSuccess(viewModel::openManualSplitDraft)
                                .onFailure { error ->
                                    scope.launch {
                                        snackbarHostState.showSnackbar(
                                            error.message.orEmpty(),
                                        )
                                    }
                                }
                        }
                    },
                    onSetRepresentativeMedia = { mediaAssetId ->
                        selectedCatalogueEntryId?.let { nodeId ->
                            viewModel.setCanonicalRepresentativeMedia(nodeId, mediaAssetId)
                        }
                    },
                    onFit = viewModel::fitPart,
                    onOpenRecord = { nodeId -> openRecordFrom(entry.id, nodeId) },
                    onSetCanonicalArchived = { archived, reason ->
                        selectedCatalogueEntryId?.let { nodeId ->
                            viewModel.setCanonicalNodeArchived(nodeId, archived, reason)
                        }
                    },
                    onRefreshCropDerivative = entry.cropDerivativeStatus
                        ?.takeIf { selectedCatalogueNodeMutation == null }
                        ?.let {
                            selectedCatalogueEntryId?.let { nodeId ->
                                { viewModel.refreshCachedNodeDetail(nodeId) }
                            }
                        },
                    onRefreshCanonicalDetail = selectedCatalogueEntryId?.let { nodeId ->
                        { viewModel.refreshCachedNodeDetail(nodeId) }
                    },
                    processingRun = selectedProcessingRun,
                    pendingProcessingOperation = selectedProcessingOperation?.state,
                    pendingProcessingRetry = selectedProcessingRetryOperation?.state,
                    onProcessCanonical = { observationId, contextNote ->
                        selectedCatalogueEntryId?.let { nodeId ->
                            viewModel.processCanonicalNode(
                                nodeId,
                                observationId,
                                contextNote,
                            )
                        }
                    },
                    onRefreshProcessing = (
                        entry.processingSummary?.activeRun?.id
                            ?: entry.processingSummary?.latestRun?.id
                            ?: selectedProcessingRun?.id
                        )?.let { runId ->
                        { viewModel.refreshProcessingRun(entry.id, runId) }
                    },
                    onRetryProcessing = selectedProcessingRun?.let { run ->
                        { viewModel.retryProcessingRun(run.id) }
                    },
                    reclassification = selectedReclassification,
                    pendingReclassificationOperation = selectedReclassificationOperation?.state,
                    onRequestReclassification = { observationId, correctionNote ->
                        selectedCatalogueEntryId?.let { nodeId ->
                            viewModel.requestNodeReclassification(
                                nodeId,
                                observationId,
                                correctionNote,
                            )
                        }
                    },
                    onRefreshReclassification = selectedReclassification?.let { correction ->
                        { viewModel.refreshNodeReclassification(correction.id) }
                    },
                    pendingLabelOperation = selectedLabelOperation?.state,
                    onQueueLabel = {
                        selectedCatalogueEntryId?.let(viewModel::queueCanonicalNodeLabel)
                    },
                    availableCollections = snapshot.collections.filter {
                        it.archivedAt == null
                    },
                    onReplaceCollections = { desiredIds ->
                        selectedCatalogueEntryId?.let {
                            viewModel.replaceNodeCollections(it, desiredIds)
                        }
                    },
                    onUseServerCollections = {
                        selectedCatalogueEntryId?.let(viewModel::useServerCollections)
                    },
                    onKeepMyCollections = {
                        selectedCatalogueEntryId?.let(viewModel::retryMyCollections)
                    },
                )
            }
        }
    }

    @Composable
    fun PlacesPage(place: LocationNode?) {
        val creatingLocation by viewModel.creatingLocation.collectAsStateWithLifecycle()
        val placeEntries = remember(snapshot.places, cachedActiveCatalogueEntries) {
            val ids = snapshot.places.mapTo(HashSet(), LocationNode::id)
            cachedActiveCatalogueEntries.filter { it.id in ids }.associateBy { it.id }
        }
        val placeItemCounts =
            remember(snapshot.places, cachedActiveCatalogueEntries) {
                placeItemCounts(snapshot.places, cachedActiveCatalogueEntries)
            }
        if (place != null) {
            pages.Page("place") {
                PlaceScreen(
                    place = place,
                    entry = placeEntries[place.id],
                    locations = snapshot.places,
                    entries = cachedActiveCatalogueEntries,
                    isCurrent = snapshot.currentCaptureDestination?.id == place.id,
                    itemCounts = placeItemCounts,
                    onSaveHere = { viewModel.selectLocation(place.id) },
                    onOpenPlace = { selectedPlaceId = it },
                    onOpenRecord = { nodeId ->
                        openRecord(nodeId, MainDestination.Places)
                    },
                    onCreateLocation = viewModel::createLocation,
                    creatingLocation = creatingLocation,
                    nodeKinds = snapshot.nodeKinds,
                    onPhotograph = placePhotoTarget(place.id)?.let { id ->
                        { replaceCover -> openPlacePhoto(id, replaceCover) }
                    },
                    onPrintLabel = placePhotoTarget(place.id)?.let { id ->
                        { viewModel.queueCanonicalNodeLabel(id) }
                    },
                )
            }
        } else {
            pages.Page("places") {
                catalogueStateHolder.SaveableStateProvider(key = "places-list") {
                    PlacesScreen(
                        nodeKinds = snapshot.nodeKinds,
                        locations = snapshot.places,
                        currentLocation = snapshot.currentCaptureDestination,
                        onOpenPlace = { selectedPlaceId = it },
                        onCreateLocation = viewModel::createLocation,
                        creatingLocation = creatingLocation,
                        placeEntries = placeEntries,
                        itemCounts = placeItemCounts,
                    )
                }
            }
        }
    }

    @Composable
    fun QueuePage() {
        QueueScreen(
            entries = visibleQueueEntries,
            recentActivity =
                if (authenticated) snapshot.recentSyncActivity else emptyList(),
            authenticated = authenticated,
            inactiveWorkspaceRetainedCount = if (authenticated) {
                snapshot.inactiveWorkspaceRetainedCount
            } else {
                0
            },
            onRetry = viewModel::retrySyncOperation,
            onResolveConflict = viewModel::resolveSyncConflict,
            onShown = viewModel::markSyncAttentionSeen,
            onOpenRecovery = openRecovery,
            captures = snapshot.captures,
            entityNames = remember(cachedActiveCatalogueEntries) {
                cachedActiveCatalogueEntries.associate { it.id to it.displayTitle() }
            },
        )
    }

    @Composable
    fun RecoveryPage() {
        val captureRecoveryState by
            viewModel.captureRecovery.collectAsStateWithLifecycle()
        RecoveryScreen(
            state = captureRecoveryState,
            locations = snapshot.locations,
            onUnlock = onRequestRecoveryUnlock,
            onSelectCandidate = viewModel::selectCaptureRecoveryCandidate,
            onSelectLocation = viewModel::selectCaptureRecoveryTargetLocation,
            onCreatePlan = viewModel::createSelectedCaptureRecoveryPlan,
            onResumePlan = viewModel::resumeCaptureRecoveryPlan,
            onContinuePlan = viewModel::drainCaptureRecoveryPlan,
        )
    }

    @Composable
    fun DueList() {
        pages.Page("due") {
            catalogueStateHolder.SaveableStateProvider("due-list") {
                DueScreen(
                    dates = dueDates,
                    today = today,
                    pendingNodeIds = pendingNodeMutationIds,
                    ready = catalogueCorpus.isReady,
                    onOpenRecord = { entry ->
                        openRecord(entry.id, MainDestination.Due)
                    },
                    onServiced = { entry: CatalogueEntry ->
                        viewModel.setCanonicalNodeAttribute(
                            entry.id,
                            LAST_SERVICED_KEY,
                            JsonPrimitive(LocalDate.now().toString()),
                        )
                    }.takeIf { canRecordService(snapshot.attributeDefinitions) },
                    onReturned = { entry -> viewModel.setCanonicalNodeLoan(entry.id, null) },
                )
            }
        }
    }

    @Composable
    fun LentList() {
        pages.Page("lent-out") {
            catalogueStateHolder.SaveableStateProvider("lent-out") {
                LentOutScreen(
                    lent = lentRecords,
                    today = today,
                    pendingNodeIds = pendingNodeMutationIds,
                    ready = catalogueCorpus.isReady,
                    onOpenRecord = { entry ->
                        openRecord(entry.id, MainDestination.LentOut)
                    },
                    onReturned = { entry -> viewModel.setCanonicalNodeLoan(entry.id, null) },
                )
            }
        }
    }

    @Composable
    fun ShoppingList() {
        pages.Page("shopping") {
            catalogueStateHolder.SaveableStateProvider("shopping") {
                ShoppingScreen(
                    stocked = stockedRecords,
                    blockedNodeIds = pendingNodeMutationIds - quantityChanges.keys,
                    ready = catalogueCorpus.isReady,
                    onOpenRecord = { entry ->
                        openRecord(entry.id, MainDestination.Shopping)
                    },
                    onCount = { entry, by ->
                        viewModel.changeCanonicalNodeQuantity(entry.id, by)
                    },
                )
            }
        }
    }

    @Composable
    fun ReviewPage() {
        ReviewScreen(
            state = reviewState,
            cachedEntries = cachedActiveCatalogueEntries,
            pendingNodeMutationIds = pendingNodeMutationIds,
            onRefresh = viewModel::refreshReview,
            requests = viewModel.requests,
            onReviewSplit = { proposal ->
                val workspaceId = snapshot.workspaceId
                val source = cachedActiveCatalogueEntries.firstOrNull { entry ->
                    entry.id ==
                        proposal.nodeId
                }
                if (workspaceId == null || source == null) {
                    scope.launch {
                        snackbarHostState.showSnackbar(
                            t("Sync or open this record in Catalogue before reviewing the split."),
                        )
                    }
                } else {
                    runCatching {
                        source.newProposalSplitDraft(
                            workspaceId = workspaceId,
                            proposal = proposal,
                            activeKinds = reviewState.nodeKinds,
                            allocateId = { PandaryIdentity.newUuidV7().toString() },
                        )
                    }.onSuccess { draft ->
                        viewModel.openManualSplitDraft(draft)
                        destination = MainDestination.Find
                    }.onFailure { error ->
                        scope.launch {
                            snackbarHostState.showSnackbar(error.message.orEmpty())
                        }
                    }
                }
            },
        )
    }

    @Composable
    fun SetupHub() {
        pages.Page("setup") {
            SettingsHubScreen(
                serverState = printerServerState,
                printingSnapshot = printingSnapshot,
                onOpenServerAndAccount = { setupPage = SetupPage.ServerAndAccount },
                onOpenPrintersAndLabels = { setupPage = SetupPage.PrintersAndLabels },
                onOpenProperties = { setupPage = SetupPage.Properties },
            )
        }
    }

    @Composable
    fun SetupPageContent(page: SetupPage) {
        pages.Page("setup-${page.name}") {
            when (page) {
                SetupPage.Hub -> SetupHub()

                SetupPage.ServerAndAccount -> {
                    val serverDiscoveryState by
                        viewModel.serverDiscoveryState.collectAsStateWithLifecycle()
                    val ownerSetupState by viewModel.ownerSetup.collectAsStateWithLifecycle()
                    val credentialAttempt by
                        viewModel.credentialAttempt.collectAsStateWithLifecycle()
                    val accountSecurityState by
                        viewModel.accountSecurity.collectAsStateWithLifecycle()
                    val workspaceSwitcherState by
                        viewModel.workspaceSwitcher.collectAsStateWithLifecycle()
                    AccountScreen(
                        serverState = printerServerState,
                        serverDiscoveryState = serverDiscoveryState,
                        ownerSetupState = ownerSetupState,
                        accountSecurityState = accountSecurityState,
                        workspaceSwitcherState = workspaceSwitcherState,
                        credentialAttempt = credentialAttempt,
                        onLeaveCredentialAttempt = viewModel::leaveCredentialAttempt,
                        onConnectServer = viewModel::connectPrinterServer,
                        onRedeemServerPairingGrant = viewModel::redeemServerPairingGrant,
                        onRemovePrivateCaPairing = viewModel::removePrivateCaPairing,
                        onStartServerDiscovery = viewModel::startServerDiscovery,
                        onStopServerDiscovery = viewModel::stopServerDiscovery,
                        onChangeServerPassword = viewModel::changePrinterServerPassword,
                        onSyncServer = viewModel::syncPrinterConfiguration,
                        onDisconnectServer = viewModel::disconnectPrinterServer,
                        onRefreshAccountSecurity = viewModel::refreshAccountSecurity,
                        onRefreshAccountWorkspaces = viewModel::refreshAccountWorkspaces,
                        onSwitchAccountWorkspace = viewModel::switchAccountWorkspace,
                        onRevokeAccountSession = viewModel::revokeAccountSession,
                        onRevokeAccountDevice = viewModel::revokeAccountDevice,
                        onInspectOwnerSetup = viewModel::inspectOwnerSetup,
                        onRefreshOwnerSetup = viewModel::refreshOwnerSetup,
                        onSubmitOwnerSetup = viewModel::submitOwnerSetup,
                        onClearOwnerSetup = viewModel::clearOwnerSetup,
                    )
                }

                SetupPage.PrintersAndLabels -> {
                    val labelPreview by viewModel.labelPreview.collectAsStateWithLifecycle()
                    PrinterSettingsScreen(
                        snapshot = printingSnapshot,
                        preview = labelPreview,
                        onSaveProfile = { name, model, media, existingId ->
                            viewModel.saveSimulatedPrinter(name, model, media, existingId)
                        },
                        onPreview = viewModel::previewLabel,
                        onSimulateTest = viewModel::simulateTestPrint,
                        onPrintTest = viewModel::physicalTestPrint,
                        onSimulateJob = viewModel::simulatePrintJob,
                        onPrintJob = viewModel::physicalPrintJob,
                        onReportPrintOutcome = viewModel::reportPhysicalPrintOutcome,
                        onRememberAssociation = viewModel::rememberPrinterAssociation,
                        onInspectBinding = viewModel::inspectPrinter,
                        onAssignBinding = viewModel::assignPrinter,
                        onSetExperimentalPrinting = viewModel::setExperimentalPhysicalPrinting,
                        onForgetBinding = viewModel::forgetPrinter,
                        onReprintLabel = viewModel::reprintLabel,
                        onMessage = { message ->
                            scope.launch { snackbarHostState.showSnackbar(message) }
                        },
                    )
                }

                SetupPage.Properties -> {
                    val attributeDefinitionAdministration by
                        viewModel.attributeDefinitionAdministration
                            .collectAsStateWithLifecycle()
                    AttributeDefinitionSettingsScreen(
                        state = attributeDefinitionAdministration,
                        onRefresh = viewModel::refreshAttributeDefinitionAdministration,
                        onCreate = viewModel::createAttributeDefinition,
                        onRevise = viewModel::reviseAttributeDefinition,
                        onRetire = viewModel::retireAttributeDefinition,
                        onRestore = viewModel::restoreAttributeDefinition,
                    )
                }
            }
        }
    }

    @Composable
    fun ListPane(of: MainDestination) {
        fun leaveFor(next: MainDestination) {
            selectedCatalogueEntryId = null
            recordReturnDestination = null
            recordTrail = emptyList()
            destination = next
        }
        when (of) {
            MainDestination.Find -> CatalogueList(shown = true)

            MainDestination.Places -> {
                // A record opened from a place has that place beside it.
                val place = openPlace.takeIf { destination == MainDestination.Find }
                val toPlaces = {
                    leaveFor(MainDestination.Places)
                    selectedPlaceId = null
                }
                PandaryTopBar(
                    title = if (place != null) t("Place") else t("Places"),
                    onNavigateBack = toPlaces.takeIf { place != null },
                    backContentDescription = t("Back to Places"),
                    inPane = true,
                )
                PlacesPage(place)
            }

            MainDestination.Settings -> {
                PandaryTopBar(
                    title = SetupPage.Hub.title,
                    onNavigateBack = null,
                    backContentDescription = "",
                    inPane = true,
                )
                SetupHub()
            }

            else -> {
                PandaryTopBar(
                    title = of.label,
                    onNavigateBack = { leaveFor(MainDestination.Find) },
                    backContentDescription = t("Back to catalogue"),
                    inPane = true,
                )
                when (of) {
                    MainDestination.Due -> DueList()
                    MainDestination.LentOut -> LentList()
                    else -> ShoppingList()
                }
            }
        }
    }

    @Composable
    fun PageBeside(list: MainDestination) {
        when {
            destination == MainDestination.Settings -> {
                PageBar(beside = true)
                ReadableWidth { SetupPageContent(shownSetupPage) }
            }

            destination == MainDestination.Places && openPlace != null -> {
                PageBar(beside = true)
                ReadableWidth { PlacesPage(openPlace) }
            }

            destination == MainDestination.Find && selectedCatalogueEntry != null -> {
                PageBar(beside = true)
                ReadableWidth { OpenOnFind() }
            }

            list == MainDestination.Places ->
                NothingChosen(t("Choose a place to see what is in it."))

            else -> NothingChosen(t("Choose a record to see it here."))
        }
    }

    val serverPhotos = remember(authenticated, snapshot.authorityKey, snapshot.workspaceId) {
        ServerPhotos(fetch = viewModel::serverPhoto).takeIf { authenticated }
    }
    CompositionLocalProvider(LocalServerPhotos provides serverPhotos) {
        Row(Modifier.fillMaxSize()) {
            if (layout.sideNavigation) {
                PandaryRail(
                    // A record opened from a place still belongs to Places while that is beside it.
                    selected = listBeside?.takeIf(MainDestination::bottomNavigation) ?: destination,
                    queueCount = visibleQueueCount,
                    onSelect = selectTab,
                )
            }
            Scaffold(
                modifier = Modifier.weight(1f).then(
                    if (layout.sideNavigation) {
                        // The rail takes the side only; bars at the top and bottom cross this part too.
                        Modifier.consumeWindowInsets(
                            NavigationRailDefaults.windowInsets.only(WindowInsetsSides.Start),
                        )
                    } else {
                        Modifier
                    },
                ),
                containerColor = MaterialTheme.colorScheme.background,
                topBar = {
                    // Find has no bar of its own: its search field comes first.
                    if (listBeside == null && destination != MainDestination.Capture &&
                        !onFindList
                    ) {
                        PageBar()
                    }
                },
                bottomBar = {
                    if (!layout.sideNavigation) {
                        PandaryBottomBar(
                            selected = destination,
                            queueCount = visibleQueueCount,
                            onSelect = selectTab,
                        )
                    }
                },
                snackbarHost = { SnackbarHost(snackbarHostState) },
            ) { innerPadding ->
                if (listBeside != null) {
                    TwoPanes(
                        modifier = Modifier.padding(innerPadding),
                        list = {
                            val open = when (destination) {
                                MainDestination.Places -> openPlace?.id
                                MainDestination.Settings -> shownSetupPage.name
                                else -> selectedCatalogueEntryId
                            }
                            CompositionLocalProvider(LocalOpenBeside provides open) {
                                ListPane(listBeside)
                            }
                        },
                        page = { PageBeside(listBeside) },
                    )
                    return@Scaffold
                }
                Box(Modifier.fillMaxSize().padding(innerPadding)) {
                    // The camera and the split editor use all the room there is.
                    ReadableWidth(
                        limited = layout.sideNavigation &&
                            destination != MainDestination.Capture &&
                            !(
                                destination == MainDestination.Find &&
                                    (supplementContext != null || splitDraft != null)
                                ),
                    ) {
                        if (destination == MainDestination.Find) {
                            KeptUnderneath(visible = findListVisible) {
                                CatalogueList(shown = findListVisible)
                            }
                        }
                        when (destination) {
                            MainDestination.Capture -> CapturePage()
                            MainDestination.Find -> OpenOnFind()
                            MainDestination.Places -> PlacesPage(openPlace)
                            MainDestination.Queue -> QueuePage()
                            MainDestination.Recovery -> RecoveryPage()
                            MainDestination.Due -> DueList()
                            MainDestination.LentOut -> LentList()
                            MainDestination.Shopping -> ShoppingList()
                            MainDestination.Review -> ReviewPage()
                            MainDestination.Settings -> SetupPageContent(setupPage)
                        }
                    }
                }
            }
        }
    }
}

private fun CatalogueEntry.isVisibleCatalogueRecord(): Boolean = !isArchived && !isDeleted

@Composable
private fun FindList(
    viewModel: PandaryViewModel,
    shown: Boolean,
    snapshot: PandarySnapshot,
    entries: List<CatalogueEntry>,
    archivedEntries: List<CatalogueEntry>,
    searchState: CatalogueSearchUiState,
    reviewLabel: String?,
    onOpenReview: () -> Unit,
    dueDates: List<DueDate>,
    today: LocalDate,
    onOpenDue: () -> Unit,
    lentTo: Map<String, String>,
    onOpenLent: () -> Unit,
    toBuy: Map<String, Int>,
    onOpenShopping: () -> Unit,
    onOpenEntry: (CatalogueEntry) -> Unit,
    onOpenScanned: (nodeId: String) -> Unit,
    onMessage: (String) -> Unit,
) {
    val categoryMetadata by viewModel.categoryMetadata.collectAsStateWithLifecycle()
    CatalogueScreen(
        shown = shown,
        workspaceId = snapshot.workspaceId,
        authorityKey = snapshot.authorityKey,
        attributeDefinitions = snapshot.attributeDefinitions,
        onSearchWithProperties = viewModel::searchCatalogueWithProperties,
        onImageSearchWithProperties = viewModel::searchCatalogueImageWithProperties,
        onRefineImageSearch = viewModel::refineCatalogueImage,
        onFilterValues = viewModel::catalogueFilterValues,
        entries = entries,
        archivedEntries = archivedEntries,
        searchState = searchState,
        onSearch = { query, mode, sources, scope ->
            viewModel.searchCatalogue(query, mode, sources, scope)
        },
        onSearchWithCategory = viewModel::searchCatalogue,
        onSearchWithFilters = viewModel::searchCatalogue,
        onImageSearch = { bytes, mediaType, name, scope ->
            viewModel.searchCatalogueImage(bytes, mediaType, name, scope)
        },
        onImageSearchWithCategory = viewModel::searchCatalogueImage,
        onImageSearchWithFilters = viewModel::searchCatalogueImage,
        onLoadMore = viewModel::loadMoreCatalogue,
        categories = remember(categoryMetadata) { categoryMetadata.activeOptions },
        categoryMetadataLoading = categoryMetadata.loading,
        categoryMetadataAvailability = categoryMetadata.availability,
        categoryMetadataError = categoryMetadata.error,
        onRefreshCategories = viewModel::refreshCategoryMetadataIfNeeded,
        reviewLabel = reviewLabel,
        onOpenReview = onOpenReview,
        dueDates = dueDates,
        today = today,
        onOpenDue = onOpenDue,
        lentTo = lentTo,
        onOpenLent = onOpenLent,
        toBuy = toBuy,
        onOpenShopping = onOpenShopping,
        collections = snapshot.collections,
        places = snapshot.captureDestinations,
        onOpenEntry = onOpenEntry,
        onResolveLabel = viewModel::resolveScannedLabel,
        onOpenScanned = onOpenScanned,
        onMessage = onMessage,
    )
}

@Composable
@OptIn(ExperimentalMaterial3Api::class)
private fun PandaryTopBar(
    title: String,
    code: String? = null,
    onNavigateBack: (() -> Unit)?,
    backContentDescription: String,
    /** Inside a pane the window's edges are already kept clear. */
    inPane: Boolean = false,
) {
    TopAppBar(
        windowInsets = if (inPane) WindowInsets(0) else TopAppBarDefaults.windowInsets,
        title = {
            Row(
                horizontalArrangement = Arrangement.spacedBy(8.dp),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Text(
                    text = title,
                    modifier = Modifier
                        .weight(1f, fill = false)
                        .semantics { heading() },
                    style = MaterialTheme.typography.titleLarge,
                    maxLines = 1,
                    overflow = TextOverflow.Ellipsis,
                )
                code?.takeIf(String::isNotBlank)?.let { value ->
                    StatusPill(
                        text = "#$value",
                        tone = StatusTone.Neutral,
                        modifier = Modifier.testTag("catalogue-record-code"),
                    )
                }
            }
        },
        navigationIcon = {
            if (onNavigateBack != null) {
                IconButton(onClick = onNavigateBack) {
                    Icon(
                        Icons.AutoMirrored.Rounded.ArrowBack,
                        contentDescription = backContentDescription,
                    )
                }
            }
        },
        colors = TopAppBarDefaults.topAppBarColors(
            containerColor = MaterialTheme.colorScheme.surface,
        ),
    )
}

@Composable
private fun PandaryBottomBar(
    selected: MainDestination,
    queueCount: Int,
    onSelect: (MainDestination) -> Unit,
) {
    NavigationBar(
        containerColor = MaterialTheme.colorScheme.surface,
        tonalElevation = 0.dp,
    ) {
        MainDestination.entries.filter(MainDestination::bottomNavigation).forEach { destination ->
            NavigationBarItem(
                selected = destination == selected,
                onClick = { onSelect(destination) },
                icon = { DestinationIcon(destination, queueCount) },
                label = { Text(destination.label) },
                colors = NavigationBarItemDefaults.colors(
                    selectedIconColor = MaterialTheme.colorScheme.onPrimaryContainer,
                    selectedTextColor = MaterialTheme.colorScheme.onSurface,
                    indicatorColor = MaterialTheme.colorScheme.primaryContainer,
                    unselectedIconColor = PandaryDesign.colors.muted,
                    unselectedTextColor = PandaryDesign.colors.muted,
                ),
            )
        }
    }
}

/** The same destinations at the side, where a wide window has room to spare. */
@Composable
private fun PandaryRail(
    selected: MainDestination,
    queueCount: Int,
    onSelect: (MainDestination) -> Unit,
) {
    NavigationRail(containerColor = MaterialTheme.colorScheme.surface) {
        Spacer(Modifier.weight(1f))
        MainDestination.entries.filter(MainDestination::bottomNavigation).forEach { destination ->
            NavigationRailItem(
                selected = destination == selected,
                onClick = { onSelect(destination) },
                icon = { DestinationIcon(destination, queueCount) },
                label = { Text(destination.label) },
                modifier = Modifier.padding(vertical = 4.dp),
                colors = NavigationRailItemDefaults.colors(
                    selectedIconColor = MaterialTheme.colorScheme.onPrimaryContainer,
                    selectedTextColor = MaterialTheme.colorScheme.onSurface,
                    indicatorColor = MaterialTheme.colorScheme.primaryContainer,
                    unselectedIconColor = PandaryDesign.colors.muted,
                    unselectedTextColor = PandaryDesign.colors.muted,
                ),
            )
        }
        Spacer(Modifier.weight(1f))
    }
}

@Composable
private fun DestinationIcon(destination: MainDestination, queueCount: Int) {
    BadgedBox(
        badge = {
            if (destination == MainDestination.Queue && queueCount > 0) {
                Badge { Text(queueCount.coerceAtMost(99).toString()) }
            }
        },
    ) {
        Icon(destination.icon, contentDescription = destination.label)
    }
}

private enum class LabelPrintAction(private val labelText: () -> String) {
    Retry({ t("Retry") }),
    Printers({ t("Printers") }),
    ;

    val label get() = labelText()
}

/** Retrying helps when the printer was away; anything else needs the printer setup or its queue. */
private fun AutoPrintOutcome.Reason.snackbarAction(): LabelPrintAction = when (this) {
    AutoPrintOutcome.Reason.BluetoothOff,
    AutoPrintOutcome.Reason.PrinterUnavailable,
    -> LabelPrintAction.Retry

    AutoPrintOutcome.Reason.Failed,
    AutoPrintOutcome.Reason.NoPrinterSetUp,
    AutoPrintOutcome.Reason.PermissionMissing,
    AutoPrintOutcome.Reason.OutcomeUnknown,
    AutoPrintOutcome.Reason.InProgress,
    -> LabelPrintAction.Printers
}
