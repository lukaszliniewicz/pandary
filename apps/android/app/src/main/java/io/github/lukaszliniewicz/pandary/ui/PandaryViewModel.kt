package io.github.lukaszliniewicz.pandary.ui

import android.app.Application
import android.graphics.Bitmap
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.lifecycle.AndroidViewModel
import androidx.lifecycle.viewModelScope
import io.github.lukaszliniewicz.pandary.PandaryApplication
import io.github.lukaszliniewicz.pandary.data.AndroidLabelScanSources
import io.github.lukaszliniewicz.pandary.data.isVoiceAttemptFileFor
import io.github.lukaszliniewicz.pandary.data.recoverableVoiceAttemptFile
import io.github.lukaszliniewicz.pandary.data.search.CatalogueFilterValuesOutcome
import io.github.lukaszliniewicz.pandary.data.search.CatalogueFilterValuesRequest
import io.github.lukaszliniewicz.pandary.data.search.CatalogueSearchMode
import io.github.lukaszliniewicz.pandary.data.search.CatalogueSemanticSource
import io.github.lukaszliniewicz.pandary.data.voiceAttemptMarkerFile
import io.github.lukaszliniewicz.pandary.discovery.PandarySignInPayload
import io.github.lukaszliniewicz.pandary.domain.CaptureDraft
import io.github.lukaszliniewicz.pandary.domain.CaptureRecord
import io.github.lukaszliniewicz.pandary.domain.CatalogueEntry
import io.github.lukaszliniewicz.pandary.domain.CatalogueEntrySource
import io.github.lukaszliniewicz.pandary.domain.CataloguePropertyFilter
import io.github.lukaszliniewicz.pandary.domain.CatalogueScope
import io.github.lukaszliniewicz.pandary.domain.LabelScanResolver
import io.github.lukaszliniewicz.pandary.domain.LabelScanResult
import io.github.lukaszliniewicz.pandary.domain.LeftAs
import io.github.lukaszliniewicz.pandary.domain.Loan
import io.github.lukaszliniewicz.pandary.domain.LocationNode
import io.github.lukaszliniewicz.pandary.domain.MarkerStrategy
import io.github.lukaszliniewicz.pandary.domain.NewLocationRequest
import io.github.lukaszliniewicz.pandary.domain.PandaryIdentity
import io.github.lukaszliniewicz.pandary.domain.PandarySnapshot
import io.github.lukaszliniewicz.pandary.domain.SplitDraft
import io.github.lukaszliniewicz.pandary.domain.isLot
import io.github.lukaszliniewicz.pandary.domain.mergeCatalogueEntries
import io.github.lukaszliniewicz.pandary.printing.AutoPrintOutcome
import io.github.lukaszliniewicz.pandary.printing.PrintingSnapshot
import io.github.lukaszliniewicz.pandary.printing.bluetooth.PrinterAssociationCandidate
import io.github.lukaszliniewicz.pandary.sync.AccountSecuritySnapshot
import io.github.lukaszliniewicz.pandary.sync.AttributeDefinitionCreateRequest
import io.github.lukaszliniewicz.pandary.sync.AttributeDefinitionRevisionRequest
import io.github.lukaszliniewicz.pandary.sync.CatalogueSyncWork
import io.github.lukaszliniewicz.pandary.sync.MobileBootstrapCoordinatorState
import io.github.lukaszliniewicz.pandary.sync.MobileBootstrapOutcome
import io.github.lukaszliniewicz.pandary.sync.MobileBootstrapStatus
import io.github.lukaszliniewicz.pandary.sync.MobileBootstrapTarget
import io.github.lukaszliniewicz.pandary.sync.MobileLoginTrust
import io.github.lukaszliniewicz.pandary.sync.MobileWorkspaceMembership
import io.github.lukaszliniewicz.pandary.sync.OwnerSignInRecovery
import io.github.lukaszliniewicz.pandary.sync.PandaryApiException
import io.github.lukaszliniewicz.pandary.sync.PandaryPrinterApi
import io.github.lukaszliniewicz.pandary.sync.PrinterQueueWork
import io.github.lukaszliniewicz.pandary.text.Translations
import io.github.lukaszliniewicz.pandary.text.t
import io.github.lukaszliniewicz.pandary.ui.screens.RequestsState
import io.github.lukaszliniewicz.pandary.ui.screens.ShareState
import java.io.File
import java.util.UUID
import java.util.concurrent.ConcurrentHashMap
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.Job
import kotlinx.coroutines.channels.BufferOverflow
import kotlinx.coroutines.flow.MutableSharedFlow
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.SharedFlow
import kotlinx.coroutines.flow.SharingStarted
import kotlinx.coroutines.flow.asSharedFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.distinctUntilChanged
import kotlinx.coroutines.flow.drop
import kotlinx.coroutines.flow.flatMapLatest
import kotlinx.coroutines.flow.map
import kotlinx.coroutines.flow.mapLatest
import kotlinx.coroutines.flow.stateIn
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import kotlinx.serialization.json.JsonElement

/** A distinct, app-private recording file that is not yet the durable draft audio pointer. */
data class VoiceCaptureAttempt(
    val captureId: String,
    val audioFile: File,
    internal val markerFile: File,
)

data class CaptureTarget(
    val id: String,
    val photoFile: File,
    val audioFile: File,
    val audioReadyMarker: File,
) {
    /** Fresh destinations keep remove-then-add from overwriting another retained photo. */
    fun newPhotoFile(): File = File(photoFile.parentFile, "$id-photo-${UUID.randomUUID()}.jpg")

    fun deleteOwnedPhotoFile(path: String): Boolean {
        val candidate = File(path).canonicalFile
        val directory = requireNotNull(photoFile.parentFile).canonicalFile
        if (candidate.parentFile != directory ||
            !(candidate.name == "$id.jpg" || candidate.name.startsWith("$id-")) ||
            !candidate.name.endsWith(".jpg")
        ) {
            return false
        }
        return !candidate.exists() || candidate.delete()
    }

    fun photoFile(position: Int): File = if (position == 0) {
        photoFile
    } else {
        File(photoFile.parentFile, "$id-${position + 1}.jpg")
    }

    fun markAudioReady(): Result<Unit> = runCatching {
        require(audioFile.isFile && audioFile.length() > 0L) { "The recording is empty." }
        audioReadyMarker.parentFile?.mkdirs()
        audioReadyMarker.writeText("ready\n")
    }

    fun hasRecoverableAudio(): Boolean =
        audioFile.isFile && audioFile.length() > 0L && audioReadyMarker.isFile

    fun clearAudioReadyMarker() {
        audioReadyMarker.delete()
    }

    /**
     * Creates a unique recording destination, so replacing a voice note never opens the old
     * durable file for writing. The attempt becomes recoverable only after [markVoiceAttemptReady].
     */
    fun newVoiceAttempt(): VoiceCaptureAttempt = VoiceCaptureAttempt(
        captureId = id,
        audioFile = File(
            requireNotNull(audioFile.parentFile),
            "$id-voice-${UUID.randomUUID()}.m4a",
        ),
        markerFile = voiceAttemptMarkerFile(requireNotNull(audioFile.parentFile), id),
    )

    fun markVoiceAttemptReady(attempt: VoiceCaptureAttempt): Result<Unit> = runCatching {
        require(attempt.captureId == id) { t("The voice attempt belongs to another capture.") }
        require(isOwnedVoiceAttempt(attempt.audioFile)) {
            t("The voice attempt is outside this capture.")
        }
        require(attempt.audioFile.isFile && attempt.audioFile.length() > 0L) {
            t("The recording is empty.")
        }
        val protected = recoverableVoiceAttempt()
        require(
            protected == null ||
                protected.audioFile.canonicalPath == attempt.audioFile.canonicalPath,
        ) {
            t("Another voice attempt is already protected for recovery.")
        }
        attempt.markerFile.parentFile?.mkdirs()
        attempt.markerFile.writeText("${attempt.audioFile.name}\n")
    }

    fun recoverableVoiceAttempt(): VoiceCaptureAttempt? {
        val directory = audioFile.parentFile ?: return null
        val candidate = recoverableVoiceAttemptFile(directory, id) ?: return null
        return VoiceCaptureAttempt(
            captureId = id,
            audioFile = candidate,
            markerFile = voiceAttemptMarkerFile(directory, id),
        )
    }

    /** Removes only the marker paired with [attempt], leaving any other protected attempt alone. */
    fun clearVoiceAttemptMarker(attempt: VoiceCaptureAttempt) {
        if (attempt.captureId != id || !isOwnedVoiceAttempt(attempt.audioFile)) return
        val protected = recoverableVoiceAttempt()
        if (protected?.audioFile?.canonicalPath == attempt.audioFile.canonicalPath) {
            attempt.markerFile.delete()
        }
    }

    /** Cancelling or failing an attempt may only remove its direct app-private attempt file. */
    fun discardVoiceAttempt(attempt: VoiceCaptureAttempt): Boolean {
        if (attempt.captureId != id || !isOwnedVoiceAttempt(attempt.audioFile)) return false
        clearVoiceAttemptMarker(attempt)
        return attempt.audioFile.delete()
    }

    /** Deletes a persisted canonical or attempt audio file only when it belongs to this capture. */
    fun deleteOwnedAudioFile(path: String): Boolean {
        val candidate = File(path)
        if (!isOwnedAudioFile(candidate)) return false
        return candidate.delete()
    }

    private fun isOwnedVoiceAttempt(candidate: File): Boolean =
        audioFile.parentFile?.let { directory ->
            isVoiceAttemptFileFor(id, candidate, directory)
        } ==
            true

    private fun isOwnedAudioFile(candidate: File): Boolean = runCatching {
        val directory = requireNotNull(audioFile.parentFile).canonicalFile
        val directCandidate = candidate.canonicalFile
        directCandidate.parentFile == directory &&
            (
                directCandidate.name == audioFile.name ||
                    isVoiceAttemptFileFor(id, directCandidate, directory)
                )
    }.getOrDefault(false)
}

/** The result of an unattended label print started for a new place, or of a retry. */
data class LabelPrintEvent(
    val locationName: String,
    val jobId: String,
    val outcome: AutoPrintOutcome,
)

data class AccountSecurityUiState(
    val loaded: Boolean = false,
    val loading: Boolean = false,
    val snapshot: AccountSecuritySnapshot = AccountSecuritySnapshot(),
    val error: String? = null,
)

data class WorkspaceSwitcherUiState(
    val loaded: Boolean = false,
    val loading: Boolean = false,
    val memberships: List<MobileWorkspaceMembership> = emptyList(),
    val switchingWorkspaceId: String? = null,
    val error: String? = null,
)

/**
 * Distinguishes the UI placeholder from a snapshot emitted by Room.  A saved
 * catalogue-detail selection must not be treated as stale while that first
 * database emission is still pending.
 */
internal data class RepositorySnapshotState(val snapshot: PandarySnapshot, val isReady: Boolean)

internal fun initialRepositorySnapshotState(): RepositorySnapshotState = RepositorySnapshotState(
    snapshot = PandarySnapshot(
        locations = emptyList(),
        captures = emptyList(),
        syncedNodes = emptyList(),
        outbox = emptyList(),
        currentLocationId = null,
    ),
    isReady = false,
)

internal fun repositorySnapshotState(snapshot: PandarySnapshot): RepositorySnapshotState =
    RepositorySnapshotState(snapshot = snapshot, isReady = true)

internal fun RepositorySnapshotState.toCatalogueCorpusState(): CatalogueCorpusState =
    CatalogueCorpusState(
        workspaceId = snapshot.workspaceId,
        authorityKey = snapshot.authorityKey,
        entries = mergeCatalogueEntries(snapshot.captures, snapshot.syncedNodes),
        archivedEntries = mergeCatalogueEntries(
            snapshot.captures,
            snapshot.syncedNodes,
            archivedOnly = true,
        ),
        isReady = isReady,
    )

/** Progress of the sign-in or password change the open dialog is waiting for. */
data class CredentialAttemptState(
    val running: Boolean = false,
    val error: String? = null,
    val succeeded: Boolean = false,
    /** The password was right, and the account also asks for a code. */
    val codeRequired: Boolean = false,
)

/** What the sign-in dialog shows after a refusal: the password, or the code that follows it. */
internal fun refusedCredentials(
    error: Throwable,
    message: String,
    codeGiven: Boolean,
): CredentialAttemptState {
    val answer = error as? PandaryApiException
    return when {
        answer?.errorCode == PandaryPrinterApi.SECOND_FACTOR_REQUIRED ->
            CredentialAttemptState(codeRequired = true)

        // A lost connection or a pause does not make the password wrong.
        codeGiven && (
            answer == null || answer.statusCode == 429 ||
                answer.errorCode == PandaryPrinterApi.SECOND_FACTOR_WRONG
            ) -> CredentialAttemptState(error = message, codeRequired = true)

        else -> CredentialAttemptState(error = message)
    }
}

/**
 * Deliberately excludes the one-time setup capability.  The capability belongs
 * only to the currently composed, masked input and is passed straight through
 * submitOwnerSetup without ever becoming ViewModel state.
 */
data class OwnerSetupUiState(
    val target: MobileBootstrapTarget? = null,
    val phase: OwnerSetupPhase = OwnerSetupPhase.Hidden,
)

sealed interface OwnerSetupPhase {
    data object Hidden : OwnerSetupPhase

    data object Loading : OwnerSetupPhase

    data class Status(val status: MobileBootstrapCoordinatorState) : OwnerSetupPhase

    data object Submitting : OwnerSetupPhase

    data class SignInRequired(
        val recovery: OwnerSignInRecovery,
        val authoritativeState: MobileBootstrapCoordinatorState?,
    ) : OwnerSetupPhase
}

class PandaryViewModel(application: Application) : AndroidViewModel(application) {
    private val pandaryApplication = application as PandaryApplication
    private val repository = pandaryApplication.repository
    private val printingRepository = pandaryApplication.printingRepository
    private val printerSyncRepository = pandaryApplication.printerSyncRepository
    private val attributeDefinitionAdminRepository =
        pandaryApplication.attributeDefinitionAdminRepository
    private val catalogueSearchRepository = pandaryApplication.catalogueSearchRepository
    private val collectionRepository = pandaryApplication.collectionRepository
    private val reviewRepository = pandaryApplication.reviewRepository
    private val serverDiscovery = pandaryApplication.serverDiscovery
    private val captureRecoveryCoordinator = CaptureRecoveryCoordinator(
        scope = viewModelScope,
        loadCandidates = repository::captureRecoveryCandidates,
        createPlan = repository::createCaptureRecoveryPlan,
        drainPlan = pandaryApplication.captureRecoveryDrainer::drain,
        activeWorkspaceId = { snapshot.value.workspaceId },
        activeTargetLocationIds = { snapshot.value.locations.map(LocationNode::id).toSet() },
    )

    /** Caller-authenticated recovery state; it is intentionally not saved across process death. */
    val captureRecovery = captureRecoveryCoordinator.state

    private val mutableCreatingLocation = MutableStateFlow(false)
    val creatingLocation = mutableCreatingLocation.asStateFlow()

    private val initialRepositorySnapshot = initialRepositorySnapshotState()

    @OptIn(ExperimentalCoroutinesApi::class)
    private val repositorySnapshot = Translations.changes
        .flatMapLatest { repository.observeSnapshot() }
        .map(::repositorySnapshotState)
        .stateIn(
            scope = viewModelScope,
            started = SharingStarted.WhileSubscribed(5_000),
            initialValue = initialRepositorySnapshot,
        )

    val snapshot = repositorySnapshot
        .map { it.snapshot }
        .stateIn(
            scope = viewModelScope,
            started = SharingStarted.WhileSubscribed(5_000),
            initialValue = initialRepositorySnapshot.snapshot,
        )

    val printingSnapshot = printingRepository.observeSnapshot().stateIn(
        scope = viewModelScope,
        started = SharingStarted.WhileSubscribed(5_000),
        initialValue = PrintingSnapshot(
            catalogueRevision = "loading",
            catalogueModels = emptyList(),
            catalogueMediaPresets = emptyList(),
            profiles = emptyList(),
            bindings = emptyList(),
            jobs = emptyList(),
        ),
    )

    @OptIn(ExperimentalCoroutinesApi::class)
    val catalogueCorpus = repositorySnapshot
        .mapLatest { current ->
            withContext(Dispatchers.Default) {
                current.toCatalogueCorpusState()
            }
        }
        .stateIn(
            scope = viewModelScope,
            started = SharingStarted.WhileSubscribed(5_000),
            initialValue = CatalogueCorpusState(),
        )

    val printerServerState = printerSyncRepository.state

    /** A copy of a photo this phone has no file of. */
    internal suspend fun serverPhoto(mediaId: String, variant: String): ByteArray =
        pandaryApplication.signedInServer.ask { it.photo(mediaId, variant) }

    val categoryMetadata = pandaryApplication.categoryRepository.state
    val attributeDefinitionAdministration = attributeDefinitionAdminRepository.state
    val review = reviewRepository.state

    /** The share dialog. It lives here, so turning the phone cannot lose a link just made. */
    var sharing by mutableStateOf<ShareState?>(null)
        private set
    val serverDiscoveryState = serverDiscovery.state

    private val mutableAccountSecurity = MutableStateFlow(AccountSecurityUiState())
    val accountSecurity = mutableAccountSecurity.asStateFlow()
    private var accountSecurityGeneration = 0L

    private val mutableWorkspaceSwitcher = MutableStateFlow(WorkspaceSwitcherUiState())
    val workspaceSwitcher = mutableWorkspaceSwitcher.asStateFlow()
    private var workspaceSwitcherGeneration = 0L

    private val mutableLabelPreview = MutableStateFlow<LabelPreviewState>(LabelPreviewState.Idle)
    val labelPreview = mutableLabelPreview.asStateFlow()
    private var previewJob: Job? = null

    private val mutableMessages = MutableSharedFlow<String>(extraBufferCapacity = 8)
    val messages = mutableMessages.asSharedFlow()

    private val mutableLabelPrintEvents = MutableSharedFlow<LabelPrintEvent>(
        extraBufferCapacity = 8,
        onBufferOverflow = BufferOverflow.DROP_OLDEST,
    )

    /**
     * One event per unattended label print (after creating a place, or a retry). Nothing is
     * replayed, so collect it for as long as the capture screen is visible.
     */
    val labelPrintEvents: SharedFlow<LabelPrintEvent> = mutableLabelPrintEvents.asSharedFlow()
    private val labelPrintNames = ConcurrentHashMap<String, String>()

    private val catalogueSearchCoordinator = CatalogueSearchCoordinator(
        scope = viewModelScope,
        repository = catalogueSearchRepository,
        snapshot = { snapshot.value },
        corpus = { catalogueCorpus.value },
    )
    val catalogueSearch = catalogueSearchCoordinator.state

    /**
     * An unsent split draft is configuration-safe but intentionally not durable.
     * Keeping its potentially large text in ViewModel memory avoids Android saved-state
     * Binder limits. Once Save succeeds, the Room outbox is the durable authority.
     */
    private val mutableManualSplitDraft = MutableStateFlow<SplitDraft?>(null)
    val manualSplitDraft = mutableManualSplitDraft.asStateFlow()

    fun openManualSplitDraft(draft: SplitDraft) {
        mutableManualSplitDraft.value = draft
    }

    fun updateManualSplitDraft(draft: SplitDraft) {
        val current = mutableManualSplitDraft.value
        if (current == null || current.editorId != draft.editorId ||
            current.source != draft.source
        ) {
            return
        }
        mutableManualSplitDraft.value = draft
    }

    fun closeManualSplitDraft() {
        mutableManualSplitDraft.value = null
    }

    fun openSharing(entry: CatalogueEntry) {
        sharing = ShareState(
            nodeId = entry.id,
            images = entry.evidenceImages,
            sharing = pandaryApplication.shareRepository,
            scope = viewModelScope,
        ).also(ShareState::load)
    }

    fun closeSharing() {
        sharing = null
    }

    /** Plans that wait for a yes. What they change on the server is then fetched. */
    val requests = RequestsState(
        answers = pandaryApplication.requestRepository,
        scope = viewModelScope,
        onChanged = ::triggerCatalogueDrain,
    )

    fun refreshReview() {
        requests.load()
        viewModelScope.launch {
            runCatching { reviewRepository.refresh() }
        }
    }

    private val mutableCredentialAttempt = MutableStateFlow(CredentialAttemptState())
    val credentialAttempt = mutableCredentialAttempt.asStateFlow()

    /** False once the dialog was closed; a failure is then announced as a message instead. */
    private var credentialAttemptShown = true
    private val mutableOwnerSetup = MutableStateFlow(OwnerSetupUiState())
    val ownerSetup = mutableOwnerSetup.asStateFlow()
    private var ownerSetupJob: Job? = null
    private var ownerSetupGeneration = 0L

    init {
        viewModelScope.launch {
            printerServerState
                .map { state ->
                    if (state.authenticated) {
                        listOf(
                            state.serverUrl,
                            state.accountId,
                            state.workspaceId,
                            state.collectionAuthorityKey,
                        )
                    } else {
                        null
                    }
                }
                .distinctUntilChanged()
                .drop(1)
                .collect { authenticatedIdentity ->
                    // Recovery details and in-flight candidate loads are
                    // cleared synchronously at every session identity boundary.
                    captureRecoveryCoordinator.clearSynchronously()
                    // Review is never an offline cache. Authentication loss or an
                    // account/workspace switch invalidates it synchronously.
                    reviewRepository.resetForSession(authenticatedIdentity?.get(2))
                    closeSharing()
                    requests.clear()
                    pandaryApplication.categoryRepository.resetForSession(
                        authenticatedIdentity?.get(2),
                    )
                    collectionRepository.resetForSession()
                    accountSecurityGeneration += 1
                    mutableAccountSecurity.value = AccountSecurityUiState()
                    workspaceSwitcherGeneration += 1
                    mutableWorkspaceSwitcher.value = WorkspaceSwitcherUiState()
                }
        }
        viewModelScope.launch {
            runCatching {
                pandaryApplication.ensureInitialized()
                printerSyncRepository.restoreAndSync()
                drainCatalogueQueue()
                drainServerPrintQueue()
            }
                .onFailure { mutableMessages.emit(it.userMessage()) }
        }
        viewModelScope.launch {
            snapshot
                .map { it.workspaceId to it.authorityKey }
                .distinctUntilChanged()
                .collect { (workspaceId, authorityKey) ->
                    captureRecoveryCoordinator.onActiveWorkspaceChanged(workspaceId)
                    catalogueSearchCoordinator.resetForWorkspace(workspaceId, authorityKey)
                    reviewRepository.clearForWorkspace(workspaceId)
                    pandaryApplication.categoryRepository.clearForWorkspace(workspaceId)
                    runCatching { pandaryApplication.categoryRepository.refresh(workspaceId) }
                    runCatching { collectionRepository.refreshCollections() }
                    mutableManualSplitDraft.value
                        ?.takeIf { draft -> draft.source.workspaceId != workspaceId }
                        ?.let { mutableManualSplitDraft.value = null }
                }
        }
    }

    fun allocateCaptureTarget(): CaptureTarget {
        val id = repository.allocateCaptureId()
        return captureTargetFor(id)
    }

    fun refreshAttributeDefinitionAdministration() {
        viewModelScope.launch {
            runCatching { attributeDefinitionAdminRepository.refresh() }
        }
    }

    fun refreshCategoryMetadataIfNeeded() {
        viewModelScope.launch {
            runCatching {
                pandaryApplication.categoryRepository.refreshIfNeeded(snapshot.value.workspaceId)
            }
        }
    }

    fun replaceNodeCollections(nodeId: String, desiredIds: Set<String>) {
        viewModelScope.launch {
            runCatching { collectionRepository.replaceNodeCollections(nodeId, desiredIds) }
                .onSuccess {
                    mutableMessages.emit(
                        t(
                            "Collection change queued. Pandary's accepted set remains visible until it confirms.",
                        ),
                    )
                    drainCatalogueQueue()
                }
                .onFailure { mutableMessages.emit(it.userMessage()) }
        }
    }

    fun useServerCollections(nodeId: String) {
        viewModelScope.launch {
            runCatching { collectionRepository.useServer(nodeId) }
                .onSuccess { mutableMessages.emit(t("Using Pandary's accepted collections.")) }
                .onFailure { mutableMessages.emit(it.userMessage()) }
        }
    }

    fun retryMyCollections(nodeId: String) {
        viewModelScope.launch {
            runCatching { collectionRepository.retryMine(nodeId) }
                .onSuccess {
                    mutableMessages.emit(t("Your collection choice was rebased and queued."))
                    drainCatalogueQueue()
                }
                .onFailure { mutableMessages.emit(it.userMessage()) }
        }
    }

    fun createAttributeDefinition(request: AttributeDefinitionCreateRequest) {
        viewModelScope.launch {
            runCatching { attributeDefinitionAdminRepository.create(request) }
                .onSuccess {
                    mutableMessages.emit(t("Property created and active definitions refreshed."))
                }
        }
    }

    fun reviseAttributeDefinition(
        definitionId: String,
        request: AttributeDefinitionRevisionRequest,
    ) {
        viewModelScope.launch {
            runCatching { attributeDefinitionAdminRepository.revise(definitionId, request) }
                .onSuccess { mutableMessages.emit(t("New property revision is active.")) }
        }
    }

    fun retireAttributeDefinition(definitionId: String, expectedRevision: Int) {
        viewModelScope.launch {
            runCatching {
                attributeDefinitionAdminRepository.retire(definitionId, expectedRevision)
            }
                .onSuccess {
                    mutableMessages.emit(
                        t("Property retired. Existing record values are preserved."),
                    )
                }
        }
    }

    fun restoreAttributeDefinition(definitionId: String, expectedRevision: Int) {
        viewModelScope.launch {
            runCatching {
                attributeDefinitionAdminRepository.restore(definitionId, expectedRevision)
            }
                .onSuccess {
                    mutableMessages.emit(
                        t("Property revision restored and active definitions refreshed."),
                    )
                }
        }
    }

    /** Re-opens the app-owned media paths for one exact durable capture draft. */
    fun captureTargetFor(id: String): CaptureTarget {
        require(runCatching { UUID.fromString(id).toString() == id }.getOrDefault(false)) {
            "Capture identity is invalid."
        }
        return CaptureTarget(
            id = id,
            photoFile = pandaryApplication.captureFiles.photoFile(id),
            audioFile = pandaryApplication.captureFiles.audioFile(id),
            audioReadyMarker = pandaryApplication.captureFiles.audioReadyMarker(id),
        )
    }

    /**
     * Entry point for a successful Android caller-authentication result. The
     * coordinator performs the first candidate query only from this method.
     */
    fun unlockCaptureRecoveryAfterCallerAuth() {
        val workspaceId = snapshot.value.workspaceId
        if (workspaceId == null) {
            captureRecoveryCoordinator.clearSynchronously()
        } else {
            captureRecoveryCoordinator.loadAfterUnlockGranted(workspaceId)
        }
    }

    fun selectCaptureRecoveryCandidate(sourceCaptureId: String) {
        captureRecoveryCoordinator.selectCandidate(sourceCaptureId)
    }

    fun selectCaptureRecoveryTargetLocation(locationId: String) {
        captureRecoveryCoordinator.selectTargetLocation(locationId)
    }

    fun createSelectedCaptureRecoveryPlan() {
        captureRecoveryCoordinator.createSelectedPlan()
    }

    /** Explicit resume action for a plan already bound to a target location. */
    fun resumeCaptureRecoveryPlan() {
        captureRecoveryCoordinator.resumeBoundPlan()
    }

    /** Explicit plan-ID action; no background or connectivity path calls this. */
    fun drainCaptureRecoveryPlan(planId: String) {
        captureRecoveryCoordinator.drainPlanExplicitly(planId)
    }

    /** Call from the host lifecycle when the recovery details should disappear. */
    fun clearCaptureRecoveryForBackground() {
        captureRecoveryCoordinator.clearSynchronously()
    }

    fun searchCatalogue(
        query: String,
        mode: CatalogueSearchMode,
        semanticSources: Set<CatalogueSemanticSource>,
        scope: CatalogueScope,
        categoryId: String? = null,
        collectionId: String? = null,
    ) = searchCatalogueWithProperties(
        query,
        mode,
        semanticSources,
        scope,
        categoryId,
        collectionId,
        emptyList(),
        null,
    )

    fun searchCatalogueWithProperties(
        query: String,
        mode: CatalogueSearchMode,
        semanticSources: Set<CatalogueSemanticSource>,
        scope: CatalogueScope,
        categoryId: String?,
        collectionId: String?,
        propertyFilters: List<CataloguePropertyFilter>,
        tag: String?,
    ) = catalogueSearchCoordinator.searchText(
        query,
        mode,
        semanticSources,
        scope,
        categoryId,
        collectionId,
        propertyFilters,
        tag,
    )

    fun searchCatalogueImage(
        bytes: ByteArray,
        mediaType: String,
        imageName: String,
        scope: CatalogueScope,
        categoryId: String? = null,
        collectionId: String? = null,
    ) = searchCatalogueImageWithProperties(
        bytes,
        mediaType,
        imageName,
        scope,
        categoryId,
        collectionId,
        emptyList(),
        null,
    )

    fun searchCatalogueImageWithProperties(
        bytes: ByteArray,
        mediaType: String,
        imageName: String,
        scope: CatalogueScope,
        categoryId: String?,
        collectionId: String?,
        propertyFilters: List<CataloguePropertyFilter>,
        tag: String?,
    ) = catalogueSearchCoordinator.searchImage(
        bytes,
        mediaType,
        imageName,
        scope,
        categoryId,
        collectionId,
        propertyFilters,
        tag,
    )

    fun refineCatalogueImage(
        scope: CatalogueScope,
        categoryId: String?,
        collectionId: String?,
        propertyFilters: List<CataloguePropertyFilter>,
        tag: String?,
    ) {
        catalogueSearchCoordinator.refineImage(
            scope,
            categoryId,
            collectionId,
            propertyFilters,
            tag,
        )
    }

    suspend fun catalogueFilterValues(
        request: CatalogueFilterValuesRequest,
        scope: CatalogueScope,
    ): CatalogueFilterValuesOutcome = catalogueSearchCoordinator.filterValues(request, scope)

    fun loadMoreCatalogue() = catalogueSearchCoordinator.loadMore()

    private val labelScanResolver = LabelScanResolver(
        AndroidLabelScanSources(
            snapshot = { snapshot.value },
            printingDao = pandaryApplication.database.printingDao(),
            sessionManager = pandaryApplication.mobileSessionManager,
        ),
    )

    /**
     * Resolves a scanned or typed label code against this phone first and the server
     * second (at most five seconds). It never switches workspace. For a
     * [LabelScanResult.Destination] the UI files captures there with [selectLocation],
     * which accepts local places and cached containers alike.
     */
    @Suppress("TooGenericExceptionCaught")
    fun resolveScannedLabel(raw: String, onResult: (LabelScanResult) -> Unit) {
        viewModelScope.launch {
            val result = try {
                labelScanResolver.resolve(raw)
            } catch (error: CancellationException) {
                throw error
            } catch (_: Exception) {
                LabelScanResult.NotOnPhone(t("This label could not be checked just now."))
            }
            onResult(result)
        }
    }

    fun selectLocation(locationId: String) {
        viewModelScope.launch {
            runCatching { repository.selectLocation(locationId) }
                .onFailure { mutableMessages.emit(it.userMessage()) }
        }
    }

    fun createLocation(
        request: NewLocationRequest,
        onCreated: (LocationNode) -> Unit = {},
        onError: (String) -> Unit = {},
    ) {
        // Admission happens before launching so two clicks cannot enqueue two commands.
        if (mutableCreatingLocation.value) {
            onError(t("A place is already being created."))
            return
        }
        mutableCreatingLocation.value = true
        viewModelScope.launch {
            try {
                val location = repository.createLocation(request)
                var labelJobId: String? = null
                if (request.markerStrategy == MarkerStrategy.PrintLabel) {
                    try {
                        val labelId = printingRepository.ensureLabelForLocation(location.id)
                        labelJobId = printingRepository.latestLabelJobId(labelId)
                    } catch (error: CancellationException) {
                        throw error
                    } catch (error: Exception) {
                        mutableMessages.emit(error.userMessage())
                    }
                }
                triggerCatalogueDrain()
                onCreated(location)
                mutableMessages.emit(
                    t(
                        "Created {name} · {shortCode}",
                        "name" to location.name,
                        "shortCode" to location.shortCode,
                    ),
                )
                labelJobId?.let { startLabelPrint(location.name, it, onlyIfPolicyAllows = true) }
            } catch (error: CancellationException) {
                throw error
            } catch (error: Exception) {
                val message = error.userMessage()
                onError(message)
                mutableMessages.emit(message)
            } finally {
                mutableCreatingLocation.value = false
            }
        }
    }

    /** Prints a queued label again (or for the first time) and reports through [labelPrintEvents]. */
    fun retryLabelPrint(jobId: String) {
        val name = labelPrintNames[jobId]
            ?: printingSnapshot.value.jobs.firstOrNull { it.id == jobId }?.humanCode
            ?: t("label")
        startLabelPrint(name, jobId, onlyIfPolicyAllows = false)
    }

    /**
     * Prints a past label again. A job that can still print is printed in place; a finished
     * one is copied first so its history stays intact.
     */
    fun reprintLabel(jobId: String) {
        val job = printingSnapshot.value.jobs.firstOrNull { it.id == jobId }
        val name = job?.labelName ?: job?.humanCode ?: t("label")
        viewModelScope.launch {
            val printableJobId = if (job == null || job.state !in finishedPrintStates) {
                jobId
            } else {
                runCatching { printingRepository.requeueForReprint(jobId) }
                    .onFailure { mutableMessages.emit(it.userMessage()) }
                    .getOrNull()
            }
            printableJobId?.let { startLabelPrint(name, it, onlyIfPolicyAllows = false) }
        }
    }

    /** Never awaited by capture: the label job is already durable and the printer may be away. */
    @Suppress("TooGenericExceptionCaught")
    private fun startLabelPrint(locationName: String, jobId: String, onlyIfPolicyAllows: Boolean) {
        labelPrintNames[jobId] = locationName
        viewModelScope.launch {
            val outcome = try {
                if (onlyIfPolicyAllows && !printingRepository.labelPrintOnCreateAllowed()) {
                    return@launch
                }
                printingRepository.printLabelJobNow(jobId)
            } catch (error: CancellationException) {
                throw error
            } catch (error: Exception) {
                AutoPrintOutcome.NeedsAttention(
                    jobId,
                    AutoPrintOutcome.Reason.Failed,
                    error.userMessage(),
                )
            }
            mutableLabelPrintEvents.emit(LabelPrintEvent(locationName, jobId, outcome))
        }
    }

    fun saveCapture(draft: CaptureDraft, onSaved: (CaptureRecord) -> Unit = {}) {
        viewModelScope.launch {
            runCatching { repository.saveCapture(draft) }
                .onSuccess { capture ->
                    onSaved(capture)
                    mutableMessages.emit(t("Saved locally · processing queued"))
                    triggerCatalogueDrain()
                }
                .onFailure { mutableMessages.emit(it.userMessage()) }
        }
    }

    fun persistCaptureDraft(
        draft: CaptureDraft,
        onComplete: (Result<CaptureRecord>) -> Unit = {},
    ) {
        viewModelScope.launch {
            val result = runCatching { repository.persistCaptureDraft(draft) }
            if (result.isSuccess && !draft.audioPath.isNullOrBlank()) {
                captureTargetFor(draft.id).clearAudioReadyMarker()
            }
            // Durable acknowledgements must not wait behind the snackbar queue.
            onComplete(result)
            result.onFailure { mutableMessages.emit(it.userMessage()) }
        }
    }

    fun finalizeCaptureDraft(captureId: String, onComplete: (Result<CaptureRecord>) -> Unit = {}) {
        viewModelScope.launch {
            val result = runCatching { repository.finalizeCaptureDraft(captureId) }
            onComplete(result)
            result.onSuccess { triggerCatalogueDrain() }
                .onFailure { mutableMessages.emit(it.userMessage()) }
        }
    }

    fun discardCaptureDraft(captureId: String, onComplete: (Result<Unit>) -> Unit = {}) {
        viewModelScope.launch {
            val result = runCatching {
                val paths = repository.discardCaptureDraft(captureId)
                withContext(Dispatchers.IO) {
                    pandaryApplication.captureFiles.deleteDiscardedDraftFiles(paths)
                    pandaryApplication.captureFiles.deleteDraftAudioRecovery(captureId)
                }
                Unit
            }
            result.onSuccess {
                mutableMessages.emit(t("Capture discarded"))
            }.onFailure { error ->
                mutableMessages.emit(error.userMessage())
            }
            onComplete(result)
        }
    }

    fun editCanonicalNode(
        nodeId: String,
        name: String,
        description: String?,
        descriptionEdited: Boolean,
    ) {
        viewModelScope.launch {
            runCatching {
                repository.editCanonicalNode(
                    nodeId = nodeId,
                    requestedName = name,
                    requestedDescription = description,
                    descriptionEdited = descriptionEdited,
                )
            }.onSuccess {
                mutableMessages.emit(t("Saved on this phone · synchronizing record details"))
                triggerCatalogueDrain()
            }.onFailure { error ->
                mutableMessages.emit(error.userMessage())
            }
        }
    }

    fun setCanonicalNodeAttribute(
        nodeId: String,
        stableKey: String,
        value: JsonElement,
        unit: String? = null,
    ) {
        viewModelScope.launch {
            runCatching {
                pandaryApplication.repository.setCanonicalNodeAttribute(
                    nodeId,
                    stableKey,
                    value,
                    unit,
                )
            }.onSuccess {
                mutableMessages.emit(t("Property saved on this phone · synchronizing record"))
                triggerCatalogueDrain()
            }.onFailure { error -> mutableMessages.emit(error.userMessage()) }
        }
    }

    fun clearCanonicalNodeAttribute(nodeId: String, stableKey: String) {
        viewModelScope.launch {
            runCatching {
                pandaryApplication.repository.clearCanonicalNodeAttribute(nodeId, stableKey)
            }.onSuccess {
                mutableMessages.emit(t("Property clear saved on this phone · synchronizing record"))
                triggerCatalogueDrain()
            }.onFailure { error -> mutableMessages.emit(error.userMessage()) }
        }
    }

    /** Records who has the thing now; a null [loan] takes it back. */
    fun setCanonicalNodeLoan(nodeId: String, loan: Loan?) {
        viewModelScope.launch {
            runCatching { repository.setCanonicalNodeLoan(nodeId, loan) }
                .onSuccess {
                    mutableMessages.emit(
                        if (loan == null) {
                            t("Marked as returned · synchronizing record")
                        } else {
                            t("Lent to {lentTo} · synchronizing record", "lentTo" to loan.lentTo)
                        },
                    )
                    triggerCatalogueDrain()
                }.onFailure { error -> mutableMessages.emit(error.userMessage()) }
        }
    }

    /** Saves the numbers entered for a thing kept in stock; null clears one. */
    fun setCanonicalNodeStock(nodeId: String, version: Int?, numbers: Map<String, Int?>) {
        viewModelScope.launch {
            runCatching { repository.setCanonicalNodeStock(nodeId, version, numbers) }
                .onSuccess {
                    mutableMessages.emit(t("Stock saved on this phone · synchronizing record"))
                    triggerCatalogueDrain()
                }.onFailure { error -> mutableMessages.emit(error.userMessage()) }
        }
    }

    /** Counts units added, or used when [by] is negative. */
    fun changeCanonicalNodeQuantity(nodeId: String, by: Int) {
        viewModelScope.launch {
            runCatching { repository.changeCanonicalNodeQuantity(nodeId, by) }
                .onSuccess {
                    mutableMessages.emit(
                        if (by < 0) {
                            t("{count, number} used · synchronizing record", "count" to -by)
                        } else {
                            t("{count, number} added · synchronizing record", "count" to by)
                        },
                    )
                    triggerCatalogueDrain()
                }.onFailure { error -> mutableMessages.emit(error.userMessage()) }
        }
    }

    fun setCanonicalNodeArchived(nodeId: String, archived: Boolean, reason: LeftAs?) {
        viewModelScope.launch {
            runCatching { repository.setCanonicalNodeArchived(nodeId, archived, reason) }
                .onSuccess {
                    mutableMessages.emit(
                        if (archived) {
                            t("Archive saved on this phone · synchronizing record")
                        } else {
                            t("Restore saved on this phone · synchronizing record")
                        },
                    )
                    triggerCatalogueDrain()
                }
                .onFailure { error -> mutableMessages.emit(error.userMessage()) }
        }
    }

    fun moveCanonicalItem(nodeId: String, newParentId: String?) {
        viewModelScope.launch {
            runCatching { repository.moveCanonicalItem(nodeId, newParentId) }
                .onSuccess {
                    mutableMessages.emit(t("Move saved on this phone · synchronizing containment"))
                    triggerCatalogueDrain()
                }
                .onFailure { error -> mutableMessages.emit(error.userMessage()) }
        }
    }

    // Asked again after a lost answer, the server takes one, not two.
    private var fitFromLot = "" to ""

    /** Fits a record in another. One of a lot is a new record, which only the server makes. */
    fun fitPart(part: CatalogueEntry, wholeId: String) {
        viewModelScope.launch {
            runCatching {
                if (part.isLot) {
                    val attempt = "${part.id} ${part.version} $wholeId"
                    if (fitFromLot.first != attempt) {
                        fitFromLot = attempt to PandaryIdentity.newUuidV7().toString()
                    }
                    pandaryApplication.catalogueSyncDrainer
                        .fitOneOfLot(part.id, wholeId, fitFromLot.second)
                } else {
                    repository.moveCanonicalItem(part.id, wholeId, asPart = true)
                }
            }.onSuccess {
                mutableMessages.emit(
                    if (part.isLot) {
                        t("One of them is fitted · fetching the new record")
                    } else {
                        t("Fitted on this phone · synchronizing record")
                    },
                )
                triggerCatalogueDrain()
            }.onFailure { error -> mutableMessages.emit(error.userMessage()) }
        }
    }

    fun splitCanonicalQuantity(
        nodeId: String,
        firstQuantity: Int,
        firstName: String,
        secondName: String,
    ) {
        viewModelScope.launch {
            runCatching {
                repository.splitCanonicalQuantity(nodeId, firstQuantity, firstName, secondName)
            }.onSuccess {
                mutableMessages.emit(
                    t("Quantity split saved on this phone · synchronizing lineage"),
                )
                triggerCatalogueDrain()
            }.onFailure { error -> mutableMessages.emit(error.userMessage()) }
        }
    }

    /** Keeps the full-screen editor open when local queue validation rejects its draft. */
    fun queueSplit(draft: SplitDraft, onComplete: (Boolean) -> Unit) {
        viewModelScope.launch {
            runCatching { repository.queueSplit(draft) }
                .onSuccess {
                    reviewRepository.markQueued(draft.proposalId)
                    if (mutableManualSplitDraft.value == draft) {
                        mutableManualSplitDraft.value = null
                    }
                    mutableMessages.emit(t("Split saved to Queue · synchronizing lineage"))
                    triggerCatalogueDrain()
                    onComplete(true)
                }
                .onFailure { error ->
                    mutableMessages.emit(error.userMessage())
                    onComplete(false)
                }
        }
    }

    /** Retained for existing manual callers; proposal drafts use [queueSplit]. */
    fun queueManualSplit(draft: SplitDraft, onComplete: (Boolean) -> Unit) =
        queueSplit(draft, onComplete)

    /** The next photo added to [nodeId] from this phone becomes its cover once synced. */
    fun requestPlaceCover(nodeId: String) {
        viewModelScope.launch { runCatching { repository.requestPlaceCover(nodeId) } }
    }

    fun cancelPlaceCover(nodeId: String) {
        viewModelScope.launch { runCatching { repository.cancelPlaceCover(nodeId) } }
    }

    fun setCanonicalRepresentativeMedia(nodeId: String, mediaAssetId: String?) {
        viewModelScope.launch {
            runCatching { repository.setCanonicalRepresentativeMedia(nodeId, mediaAssetId) }
                .onSuccess {
                    mutableMessages.emit(
                        t("Cover selection saved on this phone · synchronizing record"),
                    )
                    triggerCatalogueDrain()
                }
                .onFailure { error -> mutableMessages.emit(error.userMessage()) }
        }
    }

    fun processCanonicalNode(nodeId: String, observationId: String, contextNote: String?) {
        viewModelScope.launch {
            runCatching {
                repository.requestCanonicalNodeProcessing(nodeId, observationId, contextNote)
            }.onSuccess {
                mutableMessages.emit(
                    t("Processing request saved on this phone · sending to Pandary"),
                )
                triggerCatalogueDrain()
            }.onFailure { error -> mutableMessages.emit(error.userMessage()) }
        }
    }

    fun retryProcessingRun(runId: String) {
        viewModelScope.launch {
            runCatching { repository.retryProcessingRun(runId) }
                .onSuccess {
                    mutableMessages.emit(
                        t("Processing retry saved on this phone · sending to Pandary"),
                    )
                    triggerCatalogueDrain()
                }
                .onFailure { error -> mutableMessages.emit(error.userMessage()) }
        }
    }

    fun refreshProcessingRun(nodeId: String, runId: String) {
        viewModelScope.launch {
            runCatching {
                pandaryApplication.catalogueSyncDrainer.refreshProcessingRun(nodeId, runId)
            }
                .onSuccess { mutableMessages.emit(t("Processing status refreshed")) }
                .onFailure { error -> mutableMessages.emit(error.userMessage()) }
        }
    }

    fun requestNodeReclassification(
        nodeId: String,
        observationId: String,
        correctionNote: String?,
    ) {
        viewModelScope.launch {
            runCatching {
                repository.requestCanonicalNodeReclassification(
                    nodeId,
                    observationId,
                    correctionNote,
                )
            }.onSuccess {
                mutableMessages.emit(
                    t("Correction request saved on this phone · sending to Pandary"),
                )
                triggerCatalogueDrain()
            }.onFailure { error -> mutableMessages.emit(error.userMessage()) }
        }
    }

    fun refreshNodeReclassification(reclassificationId: String) {
        viewModelScope.launch {
            runCatching {
                pandaryApplication.catalogueSyncDrainer.refreshNodeReclassification(
                    reclassificationId,
                )
            }.onSuccess {
                mutableMessages.emit(t("Correction status refreshed"))
            }.onFailure { error -> mutableMessages.emit(error.userMessage()) }
        }
    }

    fun refreshCachedNodeDetail(nodeId: String) {
        viewModelScope.launch {
            runCatching { pandaryApplication.catalogueSyncDrainer.refreshCachedNodeDetail(nodeId) }
                .onSuccess { mutableMessages.emit(t("Crop preparation status refreshed")) }
                .onFailure { error -> mutableMessages.emit(error.userMessage()) }
        }
    }

    /**
     * Accepts or rejects AI suggestions online. The operation id is fresh for every
     * tap: a key derived from the content would make a repeat of an earlier decision
     * (for example rejecting a tag the AI proposed again) replay the cached result.
     */
    fun decideCatalogueSuggestions(
        nodeId: String,
        decisions: List<io.github.lukaszliniewicz.pandary.sync.ReviewDecisionRequest>,
        onDone: () -> Unit,
    ) {
        viewModelScope.launch {
            runCatching {
                pandaryApplication.catalogueSyncDrainer.decideNodeSuggestions(
                    nodeId = nodeId,
                    decisions = decisions,
                    operationId = newSuggestionDecisionOperationId(),
                )
            }.onSuccess {
                val accepted = decisions.count { it.decision == "accept" }
                val rejected = decisions.size - accepted
                mutableMessages.emit(
                    listOfNotNull(
                        accepted.takeIf { it > 0 }?.let {
                            t("Confirmed {count, number}", "count" to it)
                        },
                        rejected.takeIf { it > 0 }?.let {
                            t("Rejected {count, number}", "count" to it)
                        },
                    ).joinToString(" · "),
                )
            }.onFailure { error -> mutableMessages.emit(error.userMessage()) }
            onDone()
        }
    }

    fun queueCanonicalNodeLabel(nodeId: String) {
        viewModelScope.launch {
            runCatching { printingRepository.queueLabelForCanonicalNode(nodeId) }
                .onSuccess { result ->
                    mutableMessages.emit(
                        t(
                            "Label {code} queued · open Printers & labels to preview or print",
                            "code" to result.humanCode,
                        ),
                    )
                    if (result.bindingQueued) triggerCatalogueDrain()
                }
                .onFailure { error -> mutableMessages.emit(error.userMessage()) }
        }
    }

    fun markSyncAttentionSeen() {
        viewModelScope.launch { pandaryApplication.syncAttentionNotifier.markSeen() }
    }

    fun retrySyncOperation(operationId: String) {
        viewModelScope.launch {
            runCatching { repository.retryOperation(operationId) }
                .onSuccess { triggerCatalogueDrain() }
                .onFailure { mutableMessages.emit(it.userMessage()) }
        }
    }

    fun resolveSyncConflict(operationId: String, keepLocal: Boolean) {
        viewModelScope.launch {
            runCatching { repository.resolveConflict(operationId, keepLocal) }
                .onSuccess { triggerCatalogueDrain() }
                .onFailure { mutableMessages.emit(it.userMessage()) }
        }
    }

    fun saveSimulatedPrinter(
        displayName: String,
        modelKey: String,
        mediaKey: String,
        existingId: String? = null,
        onSaved: () -> Unit = {},
    ) {
        viewModelScope.launch {
            runCatching {
                printingRepository.saveSimulatedProfile(
                    displayName = displayName,
                    modelKey = modelKey,
                    mediaKey = mediaKey,
                    existingId = existingId,
                )
            }.onSuccess {
                onSaved()
                mutableMessages.emit(t("Printer profile saved locally"))
            }.onFailure { mutableMessages.emit(it.userMessage()) }
        }
    }

    fun previewLabel(profileId: String) {
        val profile = printingSnapshot.value.profiles.firstOrNull { it.id == profileId } ?: return
        val key = profile.labelPreviewKey()
        previewJob?.cancel()
        mutableLabelPreview.value = LabelPreviewState.Preparing(key)
        previewJob = viewModelScope.launch {
            runCatching { printingRepository.renderPreview(profileId) }
                .onSuccess { rendered ->
                    val current = mutableLabelPreview.value
                    if (current is LabelPreviewState.Preparing && current.key == key) {
                        mutableLabelPreview.value =
                            LabelPreviewState.Ready(key, rendered.previewBitmap)
                    }
                }
                .onFailure { error ->
                    if (error is CancellationException) return@onFailure
                    val current = mutableLabelPreview.value
                    if (current is LabelPreviewState.Preparing && current.key == key) {
                        mutableLabelPreview.value = LabelPreviewState.Failed(key)
                        mutableMessages.emit(error.userMessage())
                    }
                }
        }
    }

    private fun publishPreviewBitmap(profileId: String, bitmap: Bitmap) {
        val profile = printingSnapshot.value.profiles.firstOrNull { it.id == profileId } ?: return
        mutableLabelPreview.value = LabelPreviewState.Ready(profile.labelPreviewKey(), bitmap)
    }

    fun rememberPrinterAssociation(profileId: String?, candidate: PrinterAssociationCandidate) {
        viewModelScope.launch {
            runCatching {
                printingRepository.rememberPrinterAssociation(profileId, candidate)
            }.onSuccess {
                val printerName = candidate.displayName
                mutableMessages.emit(
                    if (printerName != null) {
                        t(
                            "Associated {printerName} · inspect it before printing",
                            "printerName" to printerName,
                        )
                    } else {
                        t("Associated Bluetooth printer · inspect it before printing")
                    },
                )
            }.onFailure { mutableMessages.emit(it.userMessage()) }
        }
    }

    fun inspectPrinter(bindingId: String) {
        viewModelScope.launch {
            runCatching { printingRepository.inspectPrinterBinding(bindingId) }
                .onSuccess { report ->
                    val count = report.services.size + report.classicServiceUuids.size
                    mutableMessages.emit(
                        t(
                            "Inspection complete · {count, plural, one {# service} other {# services}} · no print data sent",
                            "count" to count,
                        ),
                    )
                }
                .onFailure { mutableMessages.emit(it.userMessage()) }
        }
    }

    fun assignPrinter(bindingId: String, profileId: String) {
        viewModelScope.launch {
            runCatching { printingRepository.assignPrinterBinding(bindingId, profileId) }
                .onSuccess { mutableMessages.emit(t("Printer assigned to profile")) }
                .onFailure { mutableMessages.emit(it.userMessage()) }
        }
    }

    fun setExperimentalPhysicalPrinting(profileId: String, enabled: Boolean) {
        viewModelScope.launch {
            runCatching {
                printingRepository.setExperimentalPhysicalPrinting(profileId, enabled)
            }.onSuccess {
                mutableMessages.emit(
                    if (enabled) {
                        t("Experimental physical printing enabled for this inspected device")
                    } else {
                        t("Experimental physical printing disabled")
                    },
                )
            }.onFailure { mutableMessages.emit(it.userMessage()) }
        }
    }

    fun forgetPrinter(bindingId: String) {
        viewModelScope.launch {
            runCatching { printingRepository.forgetPrinterBinding(bindingId) }
                .onSuccess { mutableMessages.emit(t("Printer association removed")) }
                .onFailure { mutableMessages.emit(it.userMessage()) }
        }
    }

    fun connectPrinterServer(
        serverUrl: String,
        email: String,
        password: String,
        expectedServerInstanceId: String?,
        pairingPayload: String? = null,
        trust: MobileLoginTrust = MobileLoginTrust.ExistingPairingOrPlatform,
        code: String? = null,
    ) = attemptCredentials(
        codeGiven = code != null,
        attempt = {
            printerSyncRepository.login(
                serverUrl,
                email,
                password,
                null,
                expectedServerInstanceId,
                pairingPayload,
                trust,
                code,
            )
        },
        afterwards = { syncAfterSignIn(t("Printer configuration synchronized"), it) },
    )

    fun redeemServerPairingGrant(payload: PandarySignInPayload) = attemptCredentials(
        describeFailure = { error ->
            when ((error as? PandaryApiException)?.statusCode) {
                401, 403, 410 ->
                    t(
                        "This sign-in QR was used, expired, or revoked. Generate another QR and scan it again.",
                    )

                else ->
                    t("Could not sign in with this QR. Generate another QR and scan it again.")
            }
        },
        attempt = { printerSyncRepository.redeemPairingGrant(payload) },
        afterwards = { syncAfterSignIn(t("Phone connected and synchronized"), it) },
    )

    /** The dialog was closed. An attempt still running carries on and reports by message. */
    fun leaveCredentialAttempt() {
        credentialAttemptShown = false
        if (!mutableCredentialAttempt.value.running) {
            mutableCredentialAttempt.value = CredentialAttemptState()
        }
    }

    /**
     * Runs one sign-in or password change. The dialog stays open with what was typed until
     * the server accepts it; [afterwards] follows an accepted attempt and reports by message.
     */
    private fun <T> attemptCredentials(
        describeFailure: (Throwable) -> String = { it.userMessage() },
        codeGiven: Boolean = false,
        attempt: suspend () -> T,
        afterwards: suspend (T) -> Unit,
    ) {
        if (mutableCredentialAttempt.value.running) return
        credentialAttemptShown = true
        mutableCredentialAttempt.value =
            CredentialAttemptState(running = true, codeRequired = codeGiven)
        viewModelScope.launch {
            val accepted = runCatching { attempt() }.getOrElse { error ->
                if (error is CancellationException) throw error
                val message = describeFailure(error)
                if (credentialAttemptShown) {
                    mutableCredentialAttempt.value = refusedCredentials(error, message, codeGiven)
                } else {
                    mutableCredentialAttempt.value = CredentialAttemptState()
                    mutableMessages.emit(message)
                }
                return@launch
            }
            mutableCredentialAttempt.value = CredentialAttemptState(succeeded = true)
            afterwards(accepted)
        }
    }

    private suspend fun syncAfterSignIn(synchronized: String, failedSync: Throwable?) {
        if (printerSyncRepository.state.value.mustChangePassword) {
            mutableMessages.emit(
                t("Connected. Change the temporary password to start synchronization."),
            )
            return
        }
        // Waiting captures are sent even when the printer settings could not be synchronized.
        val failure = runCatching {
            drainCatalogueQueue()
            if (failedSync == null) drainServerPrintQueue()
        }.exceptionOrNull()
        mutableMessages.emit(
            (failedSync ?: failure)?.let {
                listOf(
                    t("Connected, but syncing failed."),
                    it.userMessage(),
                ).joinToString(" ")
            } ?: synchronized,
        )
    }

    /** Starts a fresh, exact-target status read and invalidates every older read. */
    fun inspectOwnerSetup(target: MobileBootstrapTarget) {
        val generation = nextOwnerSetupGeneration()
        mutableOwnerSetup.value = OwnerSetupUiState(target, OwnerSetupPhase.Loading)
        ownerSetupJob = viewModelScope.launch {
            try {
                val status = printerSyncRepository.ownerSetupStatus(target)
                if (generation == ownerSetupGeneration) {
                    mutableOwnerSetup.value = OwnerSetupUiState(
                        target,
                        OwnerSetupPhase.Status(status),
                    )
                }
            } catch (error: CancellationException) {
                throw error
            } catch (_: Throwable) {
                if (generation == ownerSetupGeneration) {
                    mutableOwnerSetup.value = OwnerSetupUiState(
                        target,
                        OwnerSetupPhase.Status(
                            MobileBootstrapCoordinatorState.Unavailable(
                                MobileBootstrapStatus.unavailable(),
                            ),
                        ),
                    )
                }
            }
        }
    }

    fun refreshOwnerSetup() {
        ownerSetup.value.target?.let(::inspectOwnerSetup)
    }

    /**
     * The capability is intentionally only a stack argument.  Callers clear
     * their input before invoking this method; neither this state flow nor a
     * message/outcome retains or logs it.
     */
    fun submitOwnerSetup(
        email: String,
        password: String,
        displayName: String,
        workspaceName: String,
        bootstrapCapability: String?,
    ) {
        val target = ownerSetup.value.target ?: return
        val current = ownerSetup.value.phase as? OwnerSetupPhase.Status ?: return
        val available = current.status as? MobileBootstrapCoordinatorState.Available ?: return
        if (!available.status.acceptsOwnerCreation) return
        if (!isValidOwnerSetupForm(
                email = email,
                password = password,
                displayName = displayName,
                workspaceName = workspaceName,
                bootstrapCapability = bootstrapCapability,
                setupCodeRequired = available.status.bootstrapTokenRequired,
            )
        ) {
            return
        }

        val generation = nextOwnerSetupGeneration()
        mutableOwnerSetup.value = OwnerSetupUiState(target, OwnerSetupPhase.Submitting)
        ownerSetupJob = viewModelScope.launch {
            try {
                when (
                    val outcome = printerSyncRepository.bootstrapOwner(
                        target = target,
                        email = email,
                        password = password,
                        displayName = displayName,
                        workspaceName = workspaceName,
                        bootstrapCapability = bootstrapCapability,
                    )
                ) {
                    is MobileBootstrapOutcome.Created -> {
                        if (generation != ownerSetupGeneration) return@launch
                        mutableOwnerSetup.value = OwnerSetupUiState()
                        ownerSetupJob = null
                        if (!printerSyncRepository.state.value.mustChangePassword) {
                            drainCatalogueQueue()
                            drainServerPrintQueue()
                        }
                        mutableMessages.emit(
                            if (printerSyncRepository.state.value.mustChangePassword) {
                                t(
                                    "Owner created. Change the temporary password to start synchronization.",
                                )
                            } else {
                                t("Owner created and server synchronized")
                            },
                        )
                    }

                    is MobileBootstrapOutcome.OwnerCreatedSignInRequired -> {
                        if (generation == ownerSetupGeneration) {
                            mutableOwnerSetup.value = OwnerSetupUiState(
                                target,
                                OwnerSetupPhase.SignInRequired(
                                    outcome.recovery,
                                    outcome.authoritativeState,
                                ),
                            )
                        }
                    }

                    is MobileBootstrapOutcome.State -> {
                        if (generation == ownerSetupGeneration) {
                            mutableOwnerSetup.value = OwnerSetupUiState(
                                target,
                                OwnerSetupPhase.Status(outcome.state),
                            )
                        }
                    }
                }
            } catch (error: CancellationException) {
                throw error
            } catch (_: Throwable) {
                if (generation == ownerSetupGeneration) {
                    mutableOwnerSetup.value = OwnerSetupUiState(
                        target,
                        OwnerSetupPhase.Status(
                            MobileBootstrapCoordinatorState.Unavailable(
                                MobileBootstrapStatus.unavailable(),
                            ),
                        ),
                    )
                }
            }
        }
    }

    fun clearOwnerSetup() {
        ownerSetupGeneration += 1
        ownerSetupJob?.cancel()
        ownerSetupJob = null
        mutableOwnerSetup.value = OwnerSetupUiState()
    }

    private fun nextOwnerSetupGeneration(): Long {
        ownerSetupGeneration += 1
        ownerSetupJob?.cancel()
        ownerSetupJob = null
        return ownerSetupGeneration
    }

    fun startServerDiscovery() = serverDiscovery.start()

    fun stopServerDiscovery() = serverDiscovery.stop()

    fun removePrivateCaPairing(serverUrl: String, instanceId: String?) {
        runCatching { printerSyncRepository.removePrivateCaPairing(serverUrl, instanceId) }
            .onSuccess {
                viewModelScope.launch { mutableMessages.emit(t("Private CA pairing removed")) }
            }
            .onFailure { error ->
                viewModelScope.launch { mutableMessages.emit(error.userMessage()) }
            }
    }

    override fun onCleared() {
        clearOwnerSetup()
        serverDiscovery.stop()
        super.onCleared()
    }

    fun syncPrinterConfiguration() {
        viewModelScope.launch {
            runCatching {
                printerSyncRepository.syncNow()
                drainServerPrintQueue()
            }
                .onSuccess { mutableMessages.emit(t("Printer configuration is up to date")) }
                .onFailure { mutableMessages.emit(it.userMessage()) }
        }
    }

    fun changePrinterServerPassword(currentPassword: String, newPassword: String) =
        attemptCredentials(
            attempt = { printerSyncRepository.changePassword(currentPassword, newPassword) },
            afterwards = { failedSync ->
                val syncFailure = failedSync
                    ?: runCatching { drainServerPrintQueue() }.exceptionOrNull()
                mutableMessages.emit(
                    syncFailure?.let {
                        listOf(
                            t("Password changed, but syncing failed."),
                            it.userMessage(),
                        ).joinToString(" ")
                    } ?: t("Password changed and server synchronized"),
                )
            },
        )

    fun refreshAccountSecurity() {
        viewModelScope.launch {
            val generation = ++accountSecurityGeneration
            mutableAccountSecurity.value = mutableAccountSecurity.value.copy(
                loading = true,
                error = null,
            )
            runCatching { printerSyncRepository.accountSecurity() }
                .onSuccess { snapshot ->
                    if (generation == accountSecurityGeneration) {
                        mutableAccountSecurity.value = AccountSecurityUiState(
                            loaded = true,
                            snapshot = snapshot,
                        )
                    }
                }
                .onFailure { error ->
                    if (generation == accountSecurityGeneration) {
                        mutableAccountSecurity.value = mutableAccountSecurity.value.copy(
                            loaded = true,
                            loading = false,
                            error = error.userMessage(),
                        )
                    }
                }
        }
    }

    fun refreshAccountWorkspaces() {
        viewModelScope.launch {
            val generation = ++workspaceSwitcherGeneration
            mutableWorkspaceSwitcher.value = mutableWorkspaceSwitcher.value.copy(
                loading = true,
                error = null,
            )
            runCatching { printerSyncRepository.accountWorkspaces() }
                .onSuccess { memberships ->
                    if (generation == workspaceSwitcherGeneration) {
                        mutableWorkspaceSwitcher.value = WorkspaceSwitcherUiState(
                            loaded = true,
                            memberships = memberships,
                        )
                    }
                }
                .onFailure { error ->
                    if (generation == workspaceSwitcherGeneration) {
                        mutableWorkspaceSwitcher.value = mutableWorkspaceSwitcher.value.copy(
                            loaded = true,
                            loading = false,
                            error = error.userMessage(),
                        )
                    }
                }
        }
    }

    fun switchAccountWorkspace(workspaceId: String) {
        // A workspace switch changes which target may receive a recovery. Do
        // this before any network/I/O so no callback can republish old details.
        captureRecoveryCoordinator.clearSynchronously()
        if (mutableWorkspaceSwitcher.value.switchingWorkspaceId != null) return
        viewModelScope.launch {
            val generation = ++workspaceSwitcherGeneration
            mutableWorkspaceSwitcher.value = mutableWorkspaceSwitcher.value.copy(
                loading = false,
                switchingWorkspaceId = workspaceId,
                error = null,
            )
            runCatching { printerSyncRepository.switchAccountWorkspace(workspaceId) }
                .onSuccess {
                    pandaryApplication.syncAttentionNotifier.withdraw()
                    mutableAccountSecurity.value = AccountSecurityUiState()
                    mutableMessages.emit(t("Workspace changed · synchronizing its catalogue"))
                    runCatching { drainCatalogueQueue() }
                        .onFailure { mutableMessages.emit(it.userMessage()) }
                    runCatching { printerSyncRepository.syncNow() }
                        .onFailure {
                            mutableMessages.emit(
                                t("Workspace changed · printing sync can retry later"),
                            )
                        }
                    runCatching { drainServerPrintQueue() }
                        .onFailure { mutableMessages.emit(it.userMessage()) }
                    refreshAccountWorkspaces()
                }
                .onFailure { error ->
                    if (generation == workspaceSwitcherGeneration) {
                        mutableWorkspaceSwitcher.value = mutableWorkspaceSwitcher.value.copy(
                            switchingWorkspaceId = null,
                            error = error.userMessage(),
                        )
                    }
                    mutableMessages.emit(error.userMessage())
                }
        }
    }

    fun revokeAccountSession(sessionId: String) {
        mutateAccountSecurity(t("Session revoked")) {
            printerSyncRepository.revokeAccountSession(sessionId)
        }
    }

    fun revokeAccountDevice(deviceId: String) {
        mutateAccountSecurity(t("Device revoked and its sessions ended")) {
            printerSyncRepository.revokeAccountDevice(deviceId)
        }
    }

    private fun mutateAccountSecurity(
        successMessage: String,
        operation: suspend () -> AccountSecuritySnapshot,
    ) {
        viewModelScope.launch {
            val generation = ++accountSecurityGeneration
            mutableAccountSecurity.value = mutableAccountSecurity.value.copy(
                loading = true,
                error = null,
            )
            runCatching { operation() }
                .onSuccess { snapshot ->
                    if (generation == accountSecurityGeneration) {
                        mutableAccountSecurity.value = AccountSecurityUiState(
                            loaded = true,
                            snapshot = snapshot,
                        )
                        mutableMessages.emit(successMessage)
                    }
                }
                .onFailure { error ->
                    if (generation == accountSecurityGeneration) {
                        mutableAccountSecurity.value = mutableAccountSecurity.value.copy(
                            loading = false,
                            error = error.userMessage(),
                        )
                    }
                }
        }
    }

    fun disconnectPrinterServer() {
        // Privacy boundary: clear the online-only Review projection immediately,
        // without waiting for logout I/O or an in-flight Review GET.
        captureRecoveryCoordinator.clearSynchronously()
        reviewRepository.clearForWorkspace(null)
        pandaryApplication.categoryRepository.resetForSession(null)
        pandaryApplication.syncAttentionNotifier.withdraw()
        viewModelScope.launch {
            runCatching { printerSyncRepository.logout() }
                .onSuccess {
                    mutableAccountSecurity.value = AccountSecurityUiState()
                    mutableWorkspaceSwitcher.value = WorkspaceSwitcherUiState()
                    mutableMessages.emit(t("Disconnected from the Pandary server"))
                }
                .onFailure { mutableMessages.emit(it.userMessage()) }
        }
    }

    private suspend fun drainServerPrintQueue() {
        val result = pandaryApplication.printerQueueDrainer.drainAvailable()
        when {
            result.retryRecommended -> {
                PrinterQueueWork.enqueueImmediate(pandaryApplication, delaySeconds = 15)
            }

            result.continuationRecommended -> {
                PrinterQueueWork.enqueueImmediate(pandaryApplication)
            }
        }
    }

    private fun triggerCatalogueDrain() {
        CatalogueSyncWork.enqueueImmediate(pandaryApplication)
        viewModelScope.launch { runCatching { drainCatalogueQueue() } }
    }

    private suspend fun drainCatalogueQueue() {
        val result = pandaryApplication.catalogueSyncDrainer.drainAvailable()
        result.error?.let { mutableMessages.emit("${t("Catalogue sync")} · $it") }
        result.retryAfterMillis?.let { delay ->
            CatalogueSyncWork.enqueueRetry(pandaryApplication, delay)
        }
    }

    fun simulateTestPrint(profileId: String) {
        viewModelScope.launch {
            runCatching {
                val jobId = printingRepository.queueTest(profileId)
                printingRepository.simulate(jobId)
            }.onSuccess {
                publishPreviewBitmap(profileId, it.previewBitmap)
                mutableMessages.emit(
                    t(
                        "Simulation passed · {width} × {height} dots",
                        "width" to it.bitmap.width,
                        "height" to it.bitmap.height,
                    ),
                )
            }.onFailure { mutableMessages.emit(it.userMessage()) }
        }
    }

    fun simulatePrintJob(jobId: String) {
        viewModelScope.launch {
            runCatching { printingRepository.simulate(jobId) }
                .onSuccess {
                    mutableMessages.emit(t("Simulation passed · no Bluetooth bytes were sent"))
                }
                .onFailure { mutableMessages.emit(it.userMessage()) }
        }
    }

    fun physicalTestPrint(profileId: String) {
        viewModelScope.launch {
            runCatching {
                val jobId = printingRepository.queueTest(profileId)
                printingRepository.print(jobId)
            }.onSuccess {
                publishPreviewBitmap(profileId, it.previewBitmap)
                mutableMessages.emit(t("Test label sent · verify and scan the physical output"))
            }.onFailure { mutableMessages.emit(it.userMessage()) }
        }
    }

    fun physicalPrintJob(jobId: String) {
        viewModelScope.launch {
            runCatching { printingRepository.print(jobId) }
                .onSuccess {
                    mutableMessages.emit(t("Label sent to the configured physical printer"))
                }
                .onFailure { mutableMessages.emit(it.userMessage()) }
        }
    }

    fun reportPhysicalPrintOutcome(jobId: String, outcome: String, qrReadable: Boolean?) {
        viewModelScope.launch {
            runCatching {
                printingRepository.recordPhysicalPrintOutcome(jobId, outcome, qrReadable)
            }.onSuccess {
                mutableMessages.emit(t("Physical output recorded for compatibility diagnostics"))
            }.onFailure { mutableMessages.emit(it.userMessage()) }
        }
    }
}

/** Jobs in these states have nothing left to print, so a reprint starts a fresh copy. */
private val finishedPrintStates = setOf("printed", "outcome_unknown", "cancelled")

internal fun mergeCataloguePages(
    existing: List<CatalogueEntry>,
    next: List<CatalogueEntry>,
): List<CatalogueEntry> {
    val combined = existing + next
    val canonical = combined
        .filter { it.source != CatalogueEntrySource.Local }
        .distinctBy(CatalogueEntry::id)
    val pending = combined
        .filter { it.source == CatalogueEntrySource.Local }
        .distinctBy(CatalogueEntry::id)
    return canonical + pending
}

private fun Throwable.userMessage(): String = message
    ?.takeIf(String::isNotBlank)
    ?: t("Something went wrong. Your existing captures are still safe.")

/** One random idempotency key per user tap; never derived from the decision content. */
internal fun newSuggestionDecisionOperationId(): String = java.util.UUID.randomUUID().toString()
