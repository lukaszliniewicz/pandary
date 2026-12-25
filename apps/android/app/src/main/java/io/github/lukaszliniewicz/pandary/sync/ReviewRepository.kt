package io.github.lukaszliniewicz.pandary.sync

import io.github.lukaszliniewicz.pandary.domain.ReviewDecompositionProposal
import io.github.lukaszliniewicz.pandary.domain.isValidNodeKindKey
import io.github.lukaszliniewicz.pandary.text.t
import java.util.UUID
import java.util.concurrent.atomic.AtomicLong
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.async
import kotlinx.coroutines.coroutineScope
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock

/**
 * Online-only, workspace-scoped Review discovery. It deliberately neither caches
 * proposed data in Room nor calls node detail: acceptance remains possible only
 * against a complete canonical source already present on the phone.
 */
class ReviewRepository(
    private val sessionManager: MobileSessionManager,
    private val apiFactory: (StoredServerSession) -> ReviewApi = { session ->
        PandaryPrinterApi(
            session.serverUrl,
            session.accessToken,
            client = clientForStoredServerSession(session),
            serverInstanceId = session.serverInstanceId,
        )
    },
) {
    private val mutex = Mutex()
    private val stateLock = Any()
    private val generation = AtomicLong()
    private val mutableState = MutableStateFlow(ReviewUiState())
    val state = mutableState.asStateFlow()

    suspend fun refresh() = mutex.withLock {
        val requestGeneration = generation.get()
        val knownWorkspaceId = mutableState.value.workspaceId
        val session = try {
            sessionManager.activeSession()
        } catch (error: Throwable) {
            if (error is CancellationException) throw error
            // Review is an online-only projection. If the session manager cannot
            // establish an active authorization boundary, previously loaded model
            // suggestions must stop being actionable immediately.
            invalidateUnavailableSession(error, knownWorkspaceId, requestGeneration)
            throw error
        }
        if (generation.get() != requestGeneration) return@withLock
        if (session == null || session.mustChangePassword || session.workspaceId.isBlank()) {
            publishIfCurrent(
                requestGeneration,
                ReviewUiState(
                    error = when {
                        session == null -> t("Sign in to check Review.")

                        session.mustChangePassword ->
                            t("Change the temporary account password before using Review.")

                        else ->
                            t(
                                "The active server session has no workspace identity. Reconnect and try again.",
                            )
                    },
                ),
            )
            return@withLock
        }

        val workspaceId = session.workspaceId
        val prior = mutableState.value.takeIf { it.workspaceId == workspaceId }
        if (!publishIfCurrent(
                requestGeneration,
                (prior ?: ReviewUiState(workspaceId = workspaceId)).copy(
                    workspaceId = workspaceId,
                    loading = true,
                    error = null,
                ),
            )
        ) {
            return@withLock
        }
        try {
            val result = executeWithSessionRetry(session) { api ->
                coroutineScope {
                    val inbox = async { api.reviewSplits(REVIEW_INBOX_LIMIT) }
                    val kinds = async { api.nodeKinds().also(::requireActiveReviewKinds) }
                    val activeKinds = kinds.await()
                    val activeKeys = activeKinds.mapTo(mutableSetOf(), RemoteManagedNodeKind::key)
                    val splits = inbox.await()
                    ReviewLoad(
                        proposals = splits.proposals.filter { proposal ->
                            // A provided model kind cannot be guessed or replaced.
                            // Hide that proposal rather than making a different split
                            // appear accept-ready on a phone.
                            proposal.items.all { item ->
                                item.kindKey == null ||
                                    item.kindKey in activeKeys
                            }
                        },
                        nodeKinds = activeKinds,
                        complete = splits.complete,
                    )
                }
            }
            if (generation.get() != requestGeneration) return@withLock
            // A workspace switch may win the race with an in-flight GET. The Review
            // response has no value outside the session that authorized it.
            val activeWorkspace = sessionManager.activeSession()?.workspaceId
            if (activeWorkspace != result.session.workspaceId) {
                publishIfCurrent(requestGeneration, ReviewUiState())
                return@withLock
            }
            publishLoadedIfCurrent(requestGeneration, result)
        } catch (error: Throwable) {
            if (error is CancellationException) throw error
            if (error is PandaryApiException && error.statusCode in setOf(401, 403)) {
                invalidateUnavailableSession(error, workspaceId, requestGeneration)
            } else {
                publishFailure(error, workspaceId, requestGeneration)
            }
            throw error
        }
    }

    /**
     * Called synchronously by session/workspace observation. It intentionally does
     * not wait behind an in-flight GET: incrementing the generation prevents that
     * old authorized response from republishing after logout or a workspace switch.
     */
    fun clearForWorkspace(workspaceId: String?) {
        synchronized(stateLock) {
            if (workspaceId == null || mutableState.value.workspaceId != workspaceId) {
                generation.incrementAndGet()
                mutableState.value = ReviewUiState(workspaceId = workspaceId)
            }
        }
    }

    /**
     * Starts a new authenticated account/session boundary even when two accounts are
     * members of the same workspace. Workspace equality alone is not authorization
     * equality for this online-only projection.
     */
    fun resetForSession(workspaceId: String?) {
        synchronized(stateLock) {
            generation.incrementAndGet()
            mutableState.value = ReviewUiState(workspaceId = workspaceId)
        }
    }

    /** Marks only an already queued local decision; it never mutates server Review state. */
    fun markQueued(proposalId: String?) {
        if (proposalId.isNullOrBlank()) return
        synchronized(stateLock) {
            val state = mutableState.value
            if (state.workspaceId == null ||
                proposalId !in state.proposals.map(ReviewDecompositionProposal::id)
            ) {
                return
            }
            mutableState.value =
                state.copy(queuedProposalIds = state.queuedProposalIds + proposalId)
        }
    }

    private suspend fun <T> executeWithSessionRetry(
        source: StoredServerSession,
        action: suspend (ReviewApi) -> T,
    ): ReviewSessionResult<T> = try {
        ReviewSessionResult(action(apiFactory(source)), source)
    } catch (error: PandaryApiException) {
        if (error.statusCode != 401) throw error
        val refreshed = sessionManager.refreshAfterUnauthorized(source.accessToken) ?: throw error
        if (refreshed.mustChangePassword || refreshed.workspaceId.isBlank()) throw error
        ReviewSessionResult(action(apiFactory(refreshed)), refreshed)
    }

    private fun publishFailure(error: Throwable, workspaceId: String?, requestGeneration: Long) {
        synchronized(stateLock) {
            if (generation.get() != requestGeneration) return
            val prior = mutableState.value.takeIf { it.workspaceId == workspaceId }
            mutableState.value = (prior ?: ReviewUiState(workspaceId = workspaceId)).copy(
                workspaceId = workspaceId,
                loading = false,
                error = when {
                    error is PandaryApiException && error.statusCode == 401 ->
                        t("Sign in again to check Review.")

                    error is PandaryApiException && error.statusCode == 403 ->
                        t("This account cannot view Review in this workspace.")

                    else -> error.message?.takeIf(String::isNotBlank)
                        ?: t("Pandary could not load Review. Check the connection and try again.")
                },
            )
        }
    }

    private fun invalidateUnavailableSession(
        error: Throwable,
        workspaceId: String?,
        requestGeneration: Long,
    ) {
        synchronized(stateLock) {
            if (generation.get() != requestGeneration) return
            // Incrementing here also invalidates any concurrent response that was
            // authorized by the now-expired session.
            generation.incrementAndGet()
            mutableState.value = ReviewUiState(
                workspaceId = if (error is PandaryApiException &&
                    error.statusCode == 401
                ) {
                    null
                } else {
                    workspaceId
                },
                error = if (error is PandaryApiException && error.statusCode == 403) {
                    t("This account cannot view Review in this workspace.")
                } else if (error is PandaryApiException && error.statusCode == 401) {
                    t("Sign in again to check Review.")
                } else {
                    error.message?.takeIf(String::isNotBlank)
                        ?: t(
                            "Pandary could not establish the server session needed for Review.",
                        )
                },
            )
        }
    }

    private fun publishIfCurrent(requestGeneration: Long, next: ReviewUiState): Boolean =
        synchronized(stateLock) {
            if (generation.get() != requestGeneration) {
                false
            } else {
                mutableState.value = next
                true
            }
        }

    private fun publishLoadedIfCurrent(
        requestGeneration: Long,
        result: ReviewSessionResult<ReviewLoad>,
    ): Boolean = synchronized(stateLock) {
        if (generation.get() != requestGeneration) {
            false
        } else {
            val currentProposalIds = result.value.proposals.map(
                ReviewDecompositionProposal::id,
            ).toSet()
            mutableState.value = ReviewUiState(
                workspaceId = result.session.workspaceId,
                loaded = true,
                proposals = result.value.proposals,
                nodeKinds = result.value.nodeKinds,
                complete = result.value.complete,
                // A locally queued proposal remains visibly pending until a fresh
                // inbox no longer contains it. Preserve a mark that raced this GET.
                queuedProposalIds = mutableState.value.queuedProposalIds.intersect(
                    currentProposalIds,
                ),
            )
            true
        }
    }
}

data class ReviewUiState(
    val workspaceId: String? = null,
    val loaded: Boolean = false,
    val loading: Boolean = false,
    val proposals: List<ReviewDecompositionProposal> = emptyList(),
    val nodeKinds: List<RemoteManagedNodeKind> = emptyList(),
    /** Ephemeral guard against retrying an already-queued acceptance before refresh. */
    val queuedProposalIds: Set<String> = emptySet(),
    /** False when the phone stopped reading before the end of the inbox. */
    val complete: Boolean = true,
    val error: String? = null,
) {
    /** Review badges count records, never individual proposal rows/fields. */
    val affectedRecordCount: Int
        get() = proposals.asSequence().map(ReviewDecompositionProposal::nodeId).distinct().count()
}

private data class ReviewLoad(
    val proposals: List<ReviewDecompositionProposal>,
    val nodeKinds: List<RemoteManagedNodeKind>,
    val complete: Boolean,
)

private data class ReviewSessionResult<T>(val value: T, val session: StoredServerSession)

private fun requireActiveReviewKinds(kinds: List<RemoteManagedNodeKind>) {
    require(kinds.isNotEmpty()) { "Pandary returned no active record types." }
    require(kinds.size <= 200) { "Pandary returned too many active record types." }
    require(kinds.map(RemoteManagedNodeKind::key).distinct().size == kinds.size) {
        "Pandary returned duplicate active record types."
    }
    kinds.forEach { kind ->
        require(UUID.fromString(kind.id).toString() == kind.id) {
            "Pandary returned an invalid record type."
        }
        require(kind.archivedAt == null) { "Pandary returned an archived record type as active." }
        require(isValidNodeKindKey(kind.key)) {
            "Pandary returned an invalid record type."
        }
        require(
            kind.displayName.isNotBlank() && kind.displayName.length <= 120 && kind.version >= 1,
        ) {
            "Pandary returned an invalid record type."
        }
    }
}
