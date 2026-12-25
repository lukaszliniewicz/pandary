package io.github.lukaszliniewicz.pandary.ui.screens

import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.LazyListState
import androidx.compose.foundation.lazy.LazyRow
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.CallSplit
import androidx.compose.material.icons.rounded.Description
import androidx.compose.material.icons.rounded.Edit
import androidx.compose.material.icons.rounded.EditNote
import androidx.compose.material.icons.rounded.KeyboardArrowDown
import androidx.compose.material.icons.rounded.LocationOn
import androidx.compose.material.icons.rounded.Mic
import androidx.compose.material.icons.rounded.MoreHoriz
import androidx.compose.material.icons.rounded.PhotoCamera
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import io.github.lukaszliniewicz.pandary.domain.AttributeChange
import io.github.lukaszliniewicz.pandary.domain.AttributeDefinition
import io.github.lukaszliniewicz.pandary.domain.CaptureMode
import io.github.lukaszliniewicz.pandary.domain.CatalogueAttributeValue
import io.github.lukaszliniewicz.pandary.domain.CatalogueCategoryAssignment
import io.github.lukaszliniewicz.pandary.domain.CatalogueCollection
import io.github.lukaszliniewicz.pandary.domain.CatalogueEntry
import io.github.lukaszliniewicz.pandary.domain.CatalogueEntrySource
import io.github.lukaszliniewicz.pandary.domain.CatalogueEvidenceImage
import io.github.lukaszliniewicz.pandary.domain.CatalogueFact
import io.github.lukaszliniewicz.pandary.domain.CatalogueSuggestion
import io.github.lukaszliniewicz.pandary.domain.CatalogueTitleSource
import io.github.lukaszliniewicz.pandary.domain.LAST_SERVICED_KEY
import io.github.lukaszliniewicz.pandary.domain.LOAN_KEYS
import io.github.lukaszliniewicz.pandary.domain.LeftAs
import io.github.lukaszliniewicz.pandary.domain.Loan
import io.github.lukaszliniewicz.pandary.domain.NodeReclassificationRecord
import io.github.lukaszliniewicz.pandary.domain.OutboxOperation
import io.github.lukaszliniewicz.pandary.domain.ProcessingRunRecord
import io.github.lukaszliniewicz.pandary.domain.STOCK_KEYS
import io.github.lukaszliniewicz.pandary.domain.Stock
import io.github.lukaszliniewicz.pandary.domain.SyncState
import io.github.lukaszliniewicz.pandary.domain.TO_BUY_KEY
import io.github.lukaszliniewicz.pandary.domain.attributeDisplayValue
import io.github.lukaszliniewicz.pandary.domain.canChooseRepresentativeMediaOnThisPhone
import io.github.lukaszliniewicz.pandary.domain.canEditCanonicalOnThisPhone
import io.github.lukaszliniewicz.pandary.domain.canLend
import io.github.lukaszliniewicz.pandary.domain.canManageCanonicalLifecycleOnThisPhone
import io.github.lukaszliniewicz.pandary.domain.canMoveCanonicalOnThisPhone
import io.github.lukaszliniewicz.pandary.domain.canProcessCanonicalOnThisPhone
import io.github.lukaszliniewicz.pandary.domain.canQueueLabelOnThisPhone
import io.github.lukaszliniewicz.pandary.domain.canRecordService
import io.github.lukaszliniewicz.pandary.domain.canRequestReclassificationOnThisPhone
import io.github.lukaszliniewicz.pandary.domain.canShowAttributePropertiesOnThisPhone
import io.github.lukaszliniewicz.pandary.domain.canStartManualSplitOnThisPhone
import io.github.lukaszliniewicz.pandary.domain.canStock
import io.github.lukaszliniewicz.pandary.domain.fittedIn
import io.github.lukaszliniewicz.pandary.domain.isLot
import io.github.lukaszliniewicz.pandary.domain.loanDates
import io.github.lukaszliniewicz.pandary.domain.loanOf
import io.github.lukaszliniewicz.pandary.domain.nextService
import io.github.lukaszliniewicz.pandary.domain.stockChanges
import io.github.lukaszliniewicz.pandary.domain.stockOf
import io.github.lukaszliniewicz.pandary.domain.thingsThatFit
import io.github.lukaszliniewicz.pandary.domain.thingsToFitInto
import io.github.lukaszliniewicz.pandary.domain.withChanges
import io.github.lukaszliniewicz.pandary.domain.withoutLoan
import io.github.lukaszliniewicz.pandary.media.SplitCropLocalSource
import io.github.lukaszliniewicz.pandary.media.retainedPhotoManifestOrNull
import io.github.lukaszliniewicz.pandary.sync.ReviewDecisionRequest
import io.github.lukaszliniewicz.pandary.text.categoryName
import io.github.lukaszliniewicz.pandary.text.propertyName
import io.github.lukaszliniewicz.pandary.text.t
import io.github.lukaszliniewicz.pandary.ui.components.IconTile
import io.github.lukaszliniewicz.pandary.ui.components.PandaryCard
import io.github.lukaszliniewicz.pandary.ui.components.StatusPill
import io.github.lukaszliniewicz.pandary.ui.components.StatusTone
import io.github.lukaszliniewicz.pandary.ui.theme.PandaryDesign
import java.io.File
import java.time.LocalDate
import kotlinx.coroutines.delay
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonPrimitive

internal const val DETAIL_TITLE_MAX_CHARS = 160
internal const val DETAIL_DESCRIPTION_MAX_CHARS = 800
internal const val DETAIL_ROW_LABEL_MAX_CHARS = 96
internal const val DETAIL_ROW_VALUE_MAX_CHARS = 480
internal const val DETAIL_VALUE_MAX_CHARS = 96
internal const val DETAIL_MAX_FACTS = 24
internal const val DETAIL_MAX_VALUES_PER_SECTION = 24
internal const val DETAIL_MAX_CAPTURED_NOTES = 8
internal const val DETAIL_CAPTURED_NOTE_MAX_CHARS = 1_200
internal const val DETAIL_MAX_EVIDENCE_GROUPS = 16
internal const val DETAIL_MAX_TRANSCRIPTS_PER_GROUP = 6
internal const val DETAIL_MAX_AUDIO_EVIDENCE = 8

internal fun detailPreviewText(value: String, maxChars: Int): String = when {
    value.length <= maxChars -> value
    maxChars <= 1 -> "…"
    else -> value.take(maxChars - 1).trimEnd() + "…"
}

internal fun additionalDetailFacts(
    facts: List<CatalogueFact>,
    definitions: List<AttributeDefinition>,
    values: List<CatalogueAttributeValue>,
): List<CatalogueFact> {
    val representedKeys = definitions.map { it.stableKey }.toSet()
    val representedValues = values.filter { it.stableKey in representedKeys }
        .associate { it.stableKey to attributeDisplayValue(it.value) }
    return facts.filterNot { fact -> representedValues[fact.key] == fact.value }
}

/**
 * The record page: photos, name, place, details, the two action rows, properties and
 * collections. It reads the local catalogue projection and never follows
 * representative-media URLs: a search hit can be useful online, but it is not proof
 * that the corresponding photo is available to this phone offline.
 */
@Composable
fun CatalogueDetailScreen(
    entry: CatalogueEntry,
    cachedOnDevice: Boolean,
    modifier: Modifier = Modifier,
    pendingNodeMutation: SyncState? = null,
    pendingAttributeChanges: List<AttributeChange> = emptyList(),
    pendingNodeOperation: OutboxOperation? = null,
    onEditCanonical: (
        (
            name: String,
            description: String?,
            descriptionEdited: Boolean,
        ) -> Unit
    )? = null,
    attributeDefinitions: List<AttributeDefinition> = emptyList(),
    onSetCanonicalAttribute: (
        (stableKey: String, value: JsonElement, unit: String?) -> Unit
    )? = null,
    onClearCanonicalAttribute: ((stableKey: String) -> Unit)? = null,
    /** Records a loan, or ends it when there is none. */
    onSetLoan: ((Loan?) -> Unit)? = null,
    borrowers: List<String> = emptyList(),
    /** Counts still waiting to sync, oldest first: units added, or used when negative. */
    pendingCounts: List<Int> = emptyList(),
    /** Saves the numbers entered over those of a version; null clears one. */
    onSetStock: ((version: Int?, numbers: Map<String, Int?>) -> Unit)? = null,
    /** Counts units added, or used when negative. */
    onCount: ((by: Int) -> Unit)? = null,
    /** Opens the dialog for links to people without an account; null for those who may not. */
    onShare: (() -> Unit)? = null,
    moveDestinationEntries: List<CatalogueEntry> = emptyList(),
    onMoveCanonical: ((newParentId: String?) -> Unit)? = null,
    /** Fits one record in another; of a lot, one of them. */
    onFit: ((part: CatalogueEntry, wholeId: String) -> Unit)? = null,
    onOpenRecord: ((nodeId: String) -> Unit)? = null,
    /** Lets Move find its destination by scanning a label. */
    onResolveLabel: ResolveLabel? = null,
    onOpenSplitEditor: (() -> Unit)? = null,
    onSetRepresentativeMedia: ((mediaAssetId: String?) -> Unit)? = null,
    onSetCanonicalArchived: ((archived: Boolean, reason: LeftAs?) -> Unit)? = null,
    onRefreshCropDerivative: (() -> Unit)? = null,
    /** Exact detail refresh for legacy/unknown processing readiness. */
    onRefreshCanonicalDetail: (() -> Unit)? = null,
    processingRun: ProcessingRunRecord? = null,
    pendingProcessingOperation: SyncState? = null,
    pendingProcessingRetry: SyncState? = null,
    onProcessCanonical: ((observationId: String, contextNote: String?) -> Unit)? = null,
    onRefreshProcessing: (() -> Unit)? = null,
    onRetryProcessing: (() -> Unit)? = null,
    reclassification: NodeReclassificationRecord? = null,
    pendingReclassificationOperation: SyncState? = null,
    onRequestReclassification: ((observationId: String, correctionNote: String?) -> Unit)? = null,
    onRefreshReclassification: (() -> Unit)? = null,
    pendingLabelOperation: SyncState? = null,
    onQueueLabel: (() -> Unit)? = null,
    availableCollections: List<CatalogueCollection> = emptyList(),
    onReplaceCollections: ((Set<String>) -> Unit)? = null,
    onUseServerCollections: (() -> Unit)? = null,
    onKeepMyCollections: (() -> Unit)? = null,
    onSupplement: ((CaptureMode) -> Unit)? = null,
    /** Online accept or reject of AI suggestions; the callback runs when the request ends. */
    onDecideSuggestions: ((List<ReviewDecisionRequest>, onDone: () -> Unit) -> Unit)? = null,
) {
    var showHistory by rememberSaveable(entry.id) { mutableStateOf(false) }
    var openDialog by rememberSaveable(entry.id) { mutableStateOf<RecordDialog?>(null) }
    var deciding by remember(entry.id) { mutableStateOf(false) }
    var editingAttributeKey by rememberSaveable(entry.id) { mutableStateOf<String?>(null) }
    val context = LocalContext.current
    val photos = remember(entry.evidenceImages, entry.localCapturePhotoSources, entry.source) {
        entry.galleryPhotos()
    }
    val localAudioAvailable = remember(entry.audioPath, context.filesDir) {
        isReadableAppPrivateAudioFile(entry.audioPath, context.filesDir)
    }
    // A visible detail is the sole polling scope: at most three exact node refreshes
    // for a server-confirmed active run. No Find/catalogue-wide background poll.
    LaunchedEffect(
        entry.id,
        entry.processingSummary?.activeRun?.id,
        entry.processingSummary?.hasUnrepresentedActiveRun,
    ) {
        if ((
                entry.processingSummary?.activeRun != null ||
                    entry.processingSummary?.hasUnrepresentedActiveRun == true
                ) &&
            onRefreshCanonicalDetail != null
        ) {
            repeat(3) {
                delay(3_000)
                onRefreshCanonicalDetail()
            }
        }
    }

    val details = remember(
        entry.suggestions,
        entry.facts,
        entry.description,
        entry.categories,
    ) { recordDetails(entry) }
    val applicableDefinitions = attributeDefinitions.filter { it.appliesTo(entry.kindKey) }
    val showTypedProperties = applicableDefinitions.isNotEmpty() &&
        entry.canShowAttributePropertiesOnThisPhone(cachedOnDevice)
    val additionalFacts = (
        if (showTypedProperties) {
            additionalDetailFacts(entry.facts, applicableDefinitions, entry.attributeValues)
        } else {
            entry.facts
        }
        ).filterNot { isRecordDetailKey(it.key) }

    val idle = pendingNodeMutation == null
    val attributeValues = entry.attributeValues
        .withChanges(pendingAttributeChanges, attributeDefinitions)
    val loan = if (showTypedProperties) loanOf(attributeValues, attributeDefinitions) else null
    val canChangeLoan = onSetLoan != null && !entry.isArchived && !entry.isDeleted
    val canLendThis = canChangeLoan && showTypedProperties &&
        canLend(attributeDefinitions, entry.kindKey)
    val stock = if (showTypedProperties) {
        stockOf(attributeValues, attributeDefinitions).counted(pendingCounts)
    } else {
        Stock()
    }
    val stockable = showTypedProperties && !entry.isArchived && !entry.isDeleted &&
        canStock(attributeDefinitions, entry.kindKey)
    val canSetStock = stockable && onSetStock != null && idle
    val onSplit = onOpenSplitEditor?.takeIf {
        idle && entry.canStartManualSplitOnThisPhone(cachedOnDevice)
    }
    val onChooseCover = onSetRepresentativeMedia?.takeIf {
        idle && entry.canChooseRepresentativeMediaOnThisPhone(cachedOnDevice)
    }
    val parts = remember(entry.id, moveDestinationEntries) {
        fittedIn(entry.id, moveDestinationEntries)
    }
    val whole = entry.parentId?.takeIf { entry.isPart }
        ?.let { wholeId -> moveDestinationEntries.firstOrNull { it.id == wholeId } }
    val keptBefore = entry.keptBeforeId?.let { placeId ->
        moveDestinationEntries.firstOrNull {
            it.id == placeId && it.isContainer && !it.isArchived && !it.isDeleted
        }
    }
    val canFit = onFit != null && idle && entry.canMoveCanonicalOnThisPhone(cachedOnDevice)
    val archiveOrRestore: () -> Unit = {
        if (entry.isArchived) {
            onSetCanonicalArchived?.invoke(false, null)
        } else {
            openDialog = RecordDialog.Archive
        }
    }
    val actions = RecordActions(
        edit = { openDialog = RecordDialog.Edit }.takeIf {
            onEditCanonical != null && idle && entry.canEditCanonicalOnThisPhone(cachedOnDevice)
        },
        move = { openDialog = RecordDialog.Move }.takeIf {
            onMoveCanonical != null && idle && entry.canMoveCanonicalOnThisPhone(cachedOnDevice)
        },
        lend = { openDialog = RecordDialog.Lend }.takeIf { canLendThis && idle && loan == null },
        stock = { openDialog = RecordDialog.Stock }.takeIf { canSetStock && !stock.isKept },
        // The server shows what it knows, so a change on its way must arrive first.
        share = onShare?.takeIf {
            idle && entry.isCachedCanonical && !entry.isArchived && !entry.isDeleted
        },
        fitInto = { openDialog = RecordDialog.FitInto }.takeIf { canFit },
        addPart = { openDialog = RecordDialog.AddPart }.takeIf { canFit },
        split = onSplit,
        chooseCover = { openDialog = RecordDialog.Cover }.takeIf { onChooseCover != null },
        identify = { openDialog = RecordDialog.Identify }.takeIf {
            onProcessCanonical != null && pendingProcessingOperation == null &&
                entry.canProcessCanonicalOnThisPhone(cachedOnDevice) &&
                entry.canOfferEvidenceProcessing()
        },
        askAgain = { openDialog = RecordDialog.AskAgain }.takeIf {
            onRequestReclassification != null && idle &&
                pendingReclassificationOperation == null &&
                entry.canRequestReclassificationOnThisPhone(cachedOnDevice) &&
                reclassification?.state !in setOf("generating", "proposed")
        },
        printLabel = onQueueLabel?.takeIf {
            idle && pendingLabelOperation == null && entry.canQueueLabelOnThisPhone(cachedOnDevice)
        },
        archiveOrRestore = archiveOrRestore.takeIf {
            onSetCanonicalArchived != null && idle &&
                entry.canManageCanonicalLifecycleOnThisPhone(cachedOnDevice)
        },
    )
    val canDecideSuggestions = onDecideSuggestions != null && idle && cachedOnDevice &&
        entry.source == CatalogueEntrySource.Canonical && entry.isCachedCanonical &&
        !entry.isArchived && !entry.isDeleted
    val decide: (List<ReviewDecisionRequest>) -> Unit = { decisions ->
        if (decisions.isNotEmpty() && !deciding) {
            deciding = true
            onDecideSuggestions?.invoke(decisions) { deciding = false }
        }
    }
    val retryAction = onRetryProcessing?.takeIf {
        entry.processingSummary?.activeRun == null &&
            entry.processingSummary?.hasUnrepresentedActiveRun != true &&
            entry.processingSummary.retryRunId() == processingRun?.id &&
            entry.processingSummary?.latestRun?.retryAllowed == true &&
            processingRun?.isRetryEligible == true &&
            processingRun.retryIdempotencySupported && pendingProcessingRetry == null
    }
    val refreshStatusAction = when {
        entry.processingSummary != null -> onRefreshProcessing ?: onRefreshCanonicalDetail
        else -> onRefreshCanonicalDetail
    }

    LazyColumn(
        modifier = modifier.fillMaxSize().testTag("catalogue-detail-list"),
        // One record can open another, which starts at its top.
        state = rememberSaveable(entry.id, saver = LazyListState.Saver) { LazyListState() },
        contentPadding = PaddingValues(start = 16.dp, top = 12.dp, end = 16.dp, bottom = 30.dp),
        verticalArrangement = Arrangement.spacedBy(16.dp),
    ) {
        item {
            Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                RecordPhotoGallery(
                    entry = entry,
                    photos = photos,
                    appFilesDir = context.filesDir,
                    onUseAsCover = onChooseCover?.let { choose ->
                        { mediaId: String -> choose(mediaId) }
                    },
                    onMoveToNewItem = onSplit,
                )
                if (onSplit != null && photos.size >= 2) {
                    OutlinedButton(
                        onClick = onSplit,
                        modifier = Modifier.testTag("catalogue-split-button"),
                    ) {
                        Icon(Icons.AutoMirrored.Rounded.CallSplit, contentDescription = null)
                        Text(t("Split into items"), modifier = Modifier.padding(start = 8.dp))
                    }
                }
            }
        }
        item {
            RecordHeader(
                entry = entry,
                quantity = if (pendingCounts.isEmpty()) entry.quantity else stock.left,
                cachedOnDevice = cachedOnDevice,
                canEditName = actions.edit != null,
                canChangePlace = actions.move != null,
                pendingNodeMutation = pendingNodeMutation,
                pendingNodeOperation = pendingNodeOperation,
                onEditName = { openDialog = RecordDialog.Edit },
                onChangePlace = { openDialog = RecordDialog.Move },
                onShowStatus = { openDialog = RecordDialog.Status },
            )
        }
        if (entry.isPart) {
            item {
                PartOfCard(
                    wholeTitle = whole?.cardTitle() ?: t("another record"),
                    keptBefore = keptBefore?.cardTitle(),
                    canTakeOut = idle,
                    onOpen = whole?.let { { onOpenRecord?.invoke(it.id) } },
                    // Without an old place to go back to, somebody has to say where it goes.
                    onTakeOut = onMoveCanonical?.takeIf { !entry.isArchived }?.let { move ->
                        {
                            if (keptBefore == null) {
                                openDialog = RecordDialog.Move
                            } else {
                                move(keptBefore.id)
                            }
                        }
                    },
                )
            }
        }
        loan?.let {
            item {
                LoanCard(
                    loan = it,
                    canEdit = idle,
                    onReturned = { openDialog = RecordDialog.Return }.takeIf { canChangeLoan },
                    onChange = { openDialog = RecordDialog.Lend }.takeIf { canLendThis },
                )
            }
        }
        if (stock.isKept) {
            item {
                StockCard(
                    stock = stock,
                    canCount = idle || pendingCounts.isNotEmpty(),
                    onUsedOne = onCount?.takeIf { stockable }?.let { count -> { count(-1) } },
                    onAdd = { openDialog = RecordDialog.AddStock }
                        .takeIf { stockable && onCount != null },
                    onChange = { openDialog = RecordDialog.Stock }.takeIf { canSetStock },
                )
            }
        }
        if (parts.isNotEmpty()) {
            item {
                PartsCard(
                    parts = parts,
                    onOpen = { onOpenRecord?.invoke(it.id) },
                    onAdd = { openDialog = RecordDialog.AddPart }.takeIf { canFit },
                )
            }
        }
        if (details.rows.isNotEmpty() || details.textOnItem != null) {
            item {
                RecordDetailsSection(
                    details = details,
                    canDecide = canDecideSuggestions,
                    deciding = deciding,
                    onDecide = decide,
                )
            }
        }
        if (cachedOnDevice && entry.canSupplementOnThisPhone() && onSupplement != null) {
            item { SupplementActionsRow(onSupplement) }
        }
        if (entry.hasVoiceNotes()) {
            item {
                RecordAudioSection(
                    entry = entry,
                    localAudioAvailable = localAudioAvailable,
                    appFilesDir = context.filesDir,
                )
            }
        }
        if (actions.hasAny) {
            item { RecordActionsRow(entry, actions) }
        }
        if (showTypedProperties) {
            item {
                AttributePropertiesCard(
                    definitions = applicableDefinitions.withoutLoan(entry.kindKey, loan),
                    values = attributeValues,
                    pendingMutation = pendingNodeMutation,
                    canEdit = pendingNodeMutation == null && onSetCanonicalAttribute != null &&
                        onClearCanonicalAttribute != null,
                    onEdit = { definition -> editingAttributeKey = definition.stableKey },
                    shownElsewhere = details.confirmedKeys +
                        (if (loan == null) emptySet() else LOAN_KEYS) +
                        (if (stock.isKept) STOCK_KEYS else emptySet()),
                    nextService = nextService(attributeValues, attributeDefinitions),
                    onServiced = {
                        onSetCanonicalAttribute?.invoke(
                            LAST_SERVICED_KEY,
                            JsonPrimitive(LocalDate.now().toString()),
                            null,
                        )
                        Unit
                    }.takeIf { canRecordService(attributeDefinitions) },
                )
            }
        }
        if (entry.isCachedCanonical && !entry.isDeleted && onReplaceCollections != null) {
            item {
                CollectionMembershipCard(
                    entry = entry,
                    availableCollections = availableCollections,
                    onReplace = onReplaceCollections,
                    onUseServer = onUseServerCollections,
                    onKeepMine = onKeepMyCollections,
                )
            }
        }
        if (additionalFacts.isNotEmpty()) {
            item { FactsCard(facts = additionalFacts) }
        }
        if (entry.categories.any { category -> category.isHistorical }) {
            item { CategoriesCard(entry.categories) }
        }
        if (entry.labels.isNotEmpty()) {
            item { ValueListCard(title = t("Labels"), values = entry.labels) }
        }
        if (entry.formerCodes.isNotEmpty()) {
            item {
                Text(
                    text = t(
                        "Former codes: {codes}",
                        "codes" to entry.formerCodes.joinToString(", "),
                    ),
                    style = MaterialTheme.typography.bodySmall,
                    color = PandaryDesign.colors.muted,
                    modifier = Modifier.testTag("catalogue-former-codes"),
                )
            }
        }
        entry.document?.takeIf { it.hasReadableRevision() }?.let { document ->
            item {
                RecordSection(t("Document")) { CatalogueDocumentCard(document) }
            }
        }
        if (entry.tags.isNotEmpty()) {
            item { ValueListCard(title = t("Tags"), values = entry.tags) }
        }
        val textEvidenceGroups = groupedTextEvidence(entry)
        if (textEvidenceGroups.isNotEmpty()) {
            item {
                RecordSection(t("Notes and transcripts")) {
                    EvidenceTextCard(entry, textEvidenceGroups)
                }
            }
        }
        if (entry.lineageEvents.isNotEmpty()) {
            item {
                TextButton(
                    onClick = { showHistory = !showHistory },
                    modifier = Modifier.testTag("catalogue-history-toggle"),
                ) {
                    Text(
                        if (showHistory) {
                            t("Hide history")
                        } else {
                            t("History · {count}", "count" to entry.lineageEvents.size)
                        },
                    )
                }
            }
            if (showHistory) item { LineageHistoryCard(entry) }
        }
    }

    if (openDialog == RecordDialog.Status) {
        RecordStatusDialog(
            entry = entry,
            stateLabel = entry.state.label,
            cachedOnDevice = cachedOnDevice,
            processingRun = processingRun,
            processingSummary = entry.processingSummary,
            pendingProcessingOperation = pendingProcessingOperation,
            pendingProcessingRetry = pendingProcessingRetry,
            cropStatus = entry.cropDerivativeStatus,
            reclassification = reclassification,
            pendingReclassificationOperation = pendingReclassificationOperation,
            onProcess = actions.identify,
            onRefresh = refreshStatusAction,
            onRetry = retryAction,
            onRefreshCrop = onRefreshCropDerivative,
            onRefreshReclassification = onRefreshReclassification,
            onDismiss = { openDialog = null },
        )
    }

    if (openDialog == RecordDialog.Lend && onSetLoan != null) {
        LendDialog(
            title = entry.cardTitle(),
            loan = loan,
            borrowers = borrowers,
            dates = loanDates(attributeDefinitions, entry.kindKey),
            onDismiss = { openDialog = null },
            onSave = {
                onSetLoan(it)
                openDialog = null
            },
        )
    }
    if (openDialog == RecordDialog.Return && onSetLoan != null && loan != null) {
        ReturnDialog(
            title = entry.cardTitle(),
            loan = loan,
            onDismiss = { openDialog = null },
            onConfirm = {
                onSetLoan(null)
                openDialog = null
            },
        )
    }

    if (openDialog == RecordDialog.Stock && onSetStock != null) {
        // The fields keep these numbers, also when a sync brings newer ones behind them.
        val openedVersion by rememberSaveable { mutableStateOf(entry.version) }
        StockDialog(
            title = entry.cardTitle(),
            stock = stock,
            canAskToBuy = applicableDefinitions.any {
                it.stableKey == TO_BUY_KEY && it.valueType == "number" && it.retiredAt == null
            },
            onDismiss = { openDialog = null },
            onSave = { next ->
                stockChanges(stock, next).takeIf { it.isNotEmpty() }
                    ?.let { onSetStock(openedVersion, it) }
                openDialog = null
            },
        )
    }
    if (openDialog == RecordDialog.AddStock && onCount != null) {
        AddStockDialog(
            title = entry.cardTitle(),
            suggested = stock.buy,
            onDismiss = { openDialog = null },
            onAdd = { by ->
                onCount(by)
                openDialog = null
            },
        )
    }

    if (openDialog == RecordDialog.FitInto && onFit != null) {
        PickRecordDialog(
            title = if (entry.isLot) {
                t("Fit one of “{title}” into…", "title" to entry.cardTitle())
            } else {
                t(
                    "Fit “{title}” into…",
                    "title" to entry.cardTitle(),
                )
            },
            confirm = t("Fit it in"),
            choices = remember(entry, moveDestinationEntries) {
                thingsToFitInto(entry, moveDestinationEntries)
            },
            onDismiss = { openDialog = null },
            onPick = { thing ->
                onFit(entry, thing.id)
                openDialog = null
            },
        )
    }
    if (openDialog == RecordDialog.AddPart && onFit != null) {
        PickRecordDialog(
            title = t("A part of “{title}”", "title" to entry.cardTitle()),
            confirm = t("Add it"),
            choices = remember(entry, moveDestinationEntries) {
                thingsThatFit(entry, moveDestinationEntries)
            },
            onDismiss = { openDialog = null },
            onPick = { part ->
                onFit(part, entry.id)
                openDialog = null
            },
            takesFromLots = true,
        )
    }

    RecordActionDialogs(
        open = openDialog,
        entry = entry,
        moveDestinationEntries = moveDestinationEntries,
        onDismiss = { openDialog = null },
        onEdit = onEditCanonical,
        onMove = onMoveCanonical,
        onChooseCover = onSetRepresentativeMedia,
        onArchive = onSetCanonicalArchived?.let { setArchived ->
            { reason -> setArchived(true, reason) }
        },
        onIdentify = onProcessCanonical,
        onAskAgain = onRequestReclassification,
        onResolveLabel = onResolveLabel,
    )

    val editingDefinition = attributeDefinitions.firstOrNull { definition ->
        definition.stableKey == editingAttributeKey && definition.appliesTo(entry.kindKey)
    }
    if (editingDefinition != null && onSetCanonicalAttribute != null &&
        onClearCanonicalAttribute != null
    ) {
        AttributePropertyEditDialog(
            definition = editingDefinition,
            currentValue = entry.attributeValues.firstOrNull { value ->
                value.stableKey == editingDefinition.stableKey
            },
            onDismiss = { editingAttributeKey = null },
            onSet = { value, unit ->
                onSetCanonicalAttribute(editingDefinition.stableKey, value, unit)
                editingAttributeKey = null
            },
            onClear = {
                onClearCanonicalAttribute(editingDefinition.stableKey)
                editingAttributeKey = null
            },
        )
    }
}

@Composable
private fun CategoriesCard(categories: List<CatalogueCategoryAssignment>) {
    val history = categories.filter(CatalogueCategoryAssignment::isHistorical)
    RecordSection(t("Category history"), modifier = Modifier.testTag("catalogue-categories")) {
        PandaryCard(modifier = Modifier.fillMaxWidth()) {
            Column(
                modifier = Modifier.padding(16.dp),
                verticalArrangement = Arrangement.spacedBy(10.dp),
            ) {
                history.forEach { category ->
                    Column(verticalArrangement = Arrangement.spacedBy(2.dp)) {
                        Text(
                            detailPreviewText(
                                categoryPathLabel(category),
                                DETAIL_ROW_VALUE_MAX_CHARS,
                            ),
                            style = MaterialTheme.typography.bodyMedium,
                        )
                        Text(
                            listOfNotNull(
                                category.origin?.takeIf(String::isNotBlank)
                                    ?.let(::categoryOriginLabel),
                                category.governanceState?.takeIf(String::isNotBlank)
                                    ?.let(::categoryGovernanceLabel),
                            ).ifEmpty {
                                listOf(t("Earlier category"))
                            }.joinToString(" · "),
                            style = MaterialTheme.typography.bodySmall,
                            color = PandaryDesign.colors.muted,
                        )
                    }
                }
            }
        }
    }
}

/** A section heading outside its card, one size for the whole record page. */
@Composable
internal fun RecordSection(
    title: String,
    modifier: Modifier = Modifier,
    content: @Composable () -> Unit,
) {
    Column(modifier = modifier, verticalArrangement = Arrangement.spacedBy(6.dp)) {
        Text(title, style = MaterialTheme.typography.titleMedium)
        content()
    }
}

@Composable
private fun FactsCard(facts: List<CatalogueFact>) {
    var expanded by rememberSaveable { mutableStateOf(false) }
    val visibleFacts = facts.take(DETAIL_MAX_FACTS)
    RecordSection(t("Other details")) {
        PandaryCard(modifier = Modifier.fillMaxWidth()) {
            Column(
                modifier = Modifier.padding(16.dp),
                verticalArrangement = Arrangement.spacedBy(11.dp),
            ) {
                TextButton(
                    onClick = { expanded = !expanded },
                    modifier = Modifier.testTag("catalogue-details-toggle"),
                ) { Text(if (expanded) t("Hide") else t("Show ({count})", "count" to facts.size)) }
                if (expanded) {
                    visibleFacts.forEach { fact ->
                        DetailRow(
                            icon = Icons.Rounded.Description,
                            label = propertyName(fact.label),
                            value = fact.value,
                        )
                    }
                }
            }
        }
    }
}

internal fun categoryPathLabel(category: CatalogueCategoryAssignment): String =
    category.fullPath.ifEmpty { listOf(category.displayName) }
        .joinToString(" › ") { categoryName(it) }

private fun categoryOriginLabel(origin: String): String = when (origin.trim().lowercase()) {
    "seed" -> t("seed")
    "user" -> t("user")
    "legacy" -> t("legacy")
    else -> origin
}

private fun categoryGovernanceLabel(state: String): String = when (state.trim().lowercase()) {
    "governed" -> t("governed")
    "legacy" -> t("legacy")
    else -> state
}

@Composable
private fun ValueListCard(title: String, values: List<String>) {
    val visibleValues = values.take(DETAIL_MAX_VALUES_PER_SECTION)
    RecordSection(title) {
        LazyRow(horizontalArrangement = Arrangement.spacedBy(7.dp)) {
            items(visibleValues) { value ->
                StatusPill(
                    detailPreviewText(value, DETAIL_VALUE_MAX_CHARS),
                    StatusTone.Neutral,
                )
            }
        }
    }
}

@Composable
internal fun DetailRow(
    icon: androidx.compose.ui.graphics.vector.ImageVector,
    label: String,
    value: String,
) {
    Row(
        modifier = Modifier.fillMaxWidth(),
        horizontalArrangement = Arrangement.spacedBy(10.dp),
        verticalAlignment = Alignment.Top,
    ) {
        IconTile(
            icon = icon,
            contentDescription = null,
            modifier = Modifier.size(38.dp),
        )
        Column(
            modifier = Modifier.weight(1f),
            verticalArrangement = Arrangement.spacedBy(2.dp),
        ) {
            Text(
                text = detailPreviewText(label, DETAIL_ROW_LABEL_MAX_CHARS),
                style = MaterialTheme.typography.labelMedium,
                color = PandaryDesign.colors.muted,
            )
            Text(
                text = detailPreviewText(value, DETAIL_ROW_VALUE_MAX_CHARS),
                style = MaterialTheme.typography.bodyLarge,
                maxLines = 5,
                overflow = TextOverflow.Ellipsis,
            )
        }
    }
}

/**
 * Only an acknowledged direct-capture manifest can become a canonical image source.
 * A path from legacy cached detail is presentation data, not proof that it is still
 * the retained original; `loadVerifiedOrientedSplitCropBitmap` rechecks the file
 * under app-private captures/photos and its exact size/digest before decoding.
 */
internal fun CatalogueEvidenceImage.verifiedLocalOriginalOrNull(): SplitCropLocalSource? =
    runCatching {
        retainedPhotoManifestOrNull(localUploadId, mediaId, localPath, localSha256, localByteSize)
    }.getOrNull()

/**
 * Capture audio is app-private evidence, not an arbitrary device path.  Resolve both
 * sides before checking containment so a symlink under the capture directory cannot
 * point outside it.  `isFile` deliberately rejects directories, FIFOs and other
 * special paths; length keeps unfinished/empty recorder outputs out of the UI.
 */
internal fun isReadableAppPrivateAudioFile(path: String?, appFilesDir: File): Boolean {
    val requestedPath = path?.takeUnless(String::isBlank) ?: return false
    return runCatching {
        val audioRoot = File(appFilesDir, "captures/audio").canonicalFile
        val candidate = File(requestedPath).canonicalFile
        candidate.toPath().startsWith(audioRoot.toPath()) &&
            candidate.isFile && candidate.canRead() && candidate.length() > 0L
    }.getOrDefault(false)
}
