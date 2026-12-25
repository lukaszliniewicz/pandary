package io.github.lukaszliniewicz.pandary.data.category

import io.github.lukaszliniewicz.pandary.data.collectionAuthorityKey
import io.github.lukaszliniewicz.pandary.data.local.CategoryCacheEntity
import io.github.lukaszliniewicz.pandary.data.local.PandaryDao
import io.github.lukaszliniewicz.pandary.data.local.PandaryDatabase
import io.github.lukaszliniewicz.pandary.printing.PrinterJson
import io.github.lukaszliniewicz.pandary.sync.CategoryApi
import io.github.lukaszliniewicz.pandary.sync.MobileSessionManager
import io.github.lukaszliniewicz.pandary.sync.PandaryApiException
import io.github.lukaszliniewicz.pandary.sync.PandaryPrinterApi
import io.github.lukaszliniewicz.pandary.sync.StoredServerSession
import io.github.lukaszliniewicz.pandary.sync.clientForStoredServerSession
import io.github.lukaszliniewicz.pandary.text.t
import java.io.IOException
import java.util.concurrent.atomic.AtomicLong
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.launch
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.serialization.decodeFromString
import kotlinx.serialization.encodeToString

enum class CategoryMetadataAvailability {
    Unknown,
    Loading,
    Ready,
    Offline,
    Unauthorized,
    WorkspaceMismatch,
    ServerError,
}

data class CategoryMetadataState(
    val workspaceId: String? = null,
    val categories: List<RemoteCategory> = emptyList(),
    val availability: CategoryMetadataAvailability = CategoryMetadataAvailability.Unknown,
    val loading: Boolean = false,
    val error: String? = null,
) {
    val activeOptions: List<CategoryFilterOption>
        get() = categories
            .asSequence()
            .mapNotNull(CategoryFilterOption::from)
            .sortedWith(compareBy<CategoryFilterOption> { it.sortOrder }.thenBy { it.pathLabel })
            .distinctBy(CategoryFilterOption::id)
            .toList()
}

private const val MAX_CATEGORY_AGE_MILLIS = 10 * 60 * 1_000L

/**
 * Read-through category metadata. It keeps the last successful server list in memory
 * and, when a database is available, in an authority- and workspace-scoped read-only
 * Room cache so Find's category choices survive process death offline. There is
 * deliberately no offline category authoring path: identity and hierarchy stay
 * server-governed.
 */
class CategoryRepository(
    private val activeSession: suspend () -> StoredServerSession?,
    private val apiFactory: (StoredServerSession) -> CategoryApi,
    private val storedSession: () -> StoredServerSession? = { null },
    private val database: PandaryDatabase? = null,
    private val nowMillis: () -> Long = System::currentTimeMillis,
) {
    constructor(sessionManager: MobileSessionManager, database: PandaryDatabase? = null) : this(
        activeSession = sessionManager::activeSession,
        apiFactory = { session ->
            PandaryPrinterApi(
                session.serverUrl,
                session.accessToken,
                client = clientForStoredServerSession(session),
                serverInstanceId = session.serverInstanceId,
            )
        },
        storedSession = sessionManager::storedSessionSnapshot,
        database = database,
    )

    private val mutex = Mutex()
    private var loadedAtMillis = 0L
    private val cacheMutex = Mutex()
    private val cacheScope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
    private val sessionGeneration = AtomicLong(0)
    private val mutableState = MutableStateFlow(CategoryMetadataState())
    val state = mutableState.asStateFlow()

    @Volatile
    private var pendingCacheClear: Job? = null

    /** Fetches categories unless this workspace's list was loaded in the last ten minutes. */
    suspend fun refreshIfNeeded(workspaceId: String?): List<RemoteCategory> {
        mutex.withLock {
            val current = mutableState.value
            if (current.workspaceId == workspaceId &&
                current.availability == CategoryMetadataAvailability.Ready &&
                nowMillis() - loadedAtMillis in 0 until MAX_CATEGORY_AGE_MILLIS
            ) {
                return current.categories
            }
        }
        return refresh(workspaceId)
    }

    suspend fun refresh(workspaceId: String?): List<RemoteCategory> = mutex.withLock {
        val generation = sessionGeneration.get()
        val previous = mutableState.value
        if (workspaceId.isNullOrBlank()) {
            mutableState.value = CategoryMetadataState(workspaceId = workspaceId)
            return@withLock emptyList()
        }
        val retainedInMemory = previous.categories.takeIf {
            previous.workspaceId == workspaceId
        }.orEmpty()
        val stored = runCatching { storedSession() }.getOrNull()
            ?.takeIf { session -> session.workspaceId == workspaceId }
        val cachedFromStored = stored?.let { session ->
            runCatching { loadCachedCategories(session, workspaceId) }.getOrDefault(emptyList())
        }.orEmpty()
        // Reading the cache takes a moment, and signing out must win over it.
        if (sessionGeneration.get() != generation) {
            return@withLock mutableState.value.categories
        }
        val retainedCategories = retainedInMemory.ifEmpty { cachedFromStored }
        mutableState.value = previous.copy(
            workspaceId = workspaceId,
            categories = retainedCategories,
            loading = true,
            error = null,
            availability = CategoryMetadataAvailability.Loading,
        )
        val session = try {
            activeSession()
        } catch (error: Throwable) {
            if (error is CancellationException) throw error
            if (!canPublish(generation, workspaceId)) {
                return@withLock mutableState.value.categories
            }
            publishFailure(
                workspaceId,
                previous.copy(categories = retainedCategories),
                error,
            )
            return@withLock retainedCategories
        }
        if (!canPublish(generation, workspaceId)) {
            return@withLock mutableState.value.categories
        }
        if (session == null) {
            mutableState.value = CategoryMetadataState(
                workspaceId = workspaceId,
                availability = CategoryMetadataAvailability.Unauthorized,
                error = t("Sign in to load server categories."),
            )
            return@withLock emptyList()
        }
        if (session.workspaceId != workspaceId) {
            mutableState.value = CategoryMetadataState(
                workspaceId = workspaceId,
                availability = CategoryMetadataAvailability.WorkspaceMismatch,
                error = t("The active server workspace changed; category choices were cleared."),
            )
            return@withLock emptyList()
        }
        val cachedForSession = if (retainedCategories.isEmpty()) {
            runCatching { loadCachedCategories(session, workspaceId) }
                .getOrDefault(emptyList())
        } else {
            retainedCategories
        }
        if (cachedForSession.isNotEmpty() && mutableState.value.categories.isEmpty()) {
            mutableState.value = mutableState.value.copy(categories = cachedForSession)
        }
        val requestedSessionIdentity = session.categorySessionIdentity()
        return@withLock try {
            val categories = apiFactory(session).categories(
                includeArchived = false,
                includeLegacy = false,
            )
            val currentSession = runCatching { activeSession() }.getOrNull()
            if (
                !canPublish(generation, workspaceId) ||
                currentSession?.categorySessionIdentity() != requestedSessionIdentity
            ) {
                return@withLock mutableState.value.categories
            }
            runCatching {
                persistCachedCategories(generation, session, workspaceId, categories)
            }
            if (!canPublish(generation, workspaceId)) {
                return@withLock mutableState.value.categories
            }
            loadedAtMillis = nowMillis()
            mutableState.value = CategoryMetadataState(
                workspaceId = workspaceId,
                categories = categories,
                availability = CategoryMetadataAvailability.Ready,
            )
            categories
        } catch (error: Throwable) {
            if (error is CancellationException) throw error
            if (!canPublish(generation, workspaceId)) {
                return@withLock mutableState.value.categories
            }
            publishFailure(
                workspaceId,
                previous.copy(categories = cachedForSession),
                error,
            )
            cachedForSession
        }
    }

    /** Synchronous privacy boundary for logout and every authenticated identity change. */
    fun resetForSession(workspaceId: String?) {
        forgetLoaded(workspaceId)
        if (workspaceId == null) {
            scheduleCacheClear { dao -> dao.deleteAllCachedCategories() }
        }
    }

    /**
     * Follows the workspace on screen. That is briefly null whenever the app is reopened, so
     * this leaves the cache alone: only [resetForSession] deletes it.
     */
    fun clearForWorkspace(workspaceId: String?) {
        if (mutableState.value.workspaceId != workspaceId) forgetLoaded(workspaceId)
    }

    private fun forgetLoaded(workspaceId: String?) {
        sessionGeneration.incrementAndGet()
        mutableState.value = CategoryMetadataState(workspaceId = workspaceId)
    }

    private suspend fun loadCachedCategories(
        session: StoredServerSession,
        workspaceId: String,
    ): List<RemoteCategory> {
        val dao = database?.pandaryDao() ?: return emptyList()
        awaitPendingCacheClear()
        return cacheMutex.withLock {
            dao.getCachedCategories(session.cacheAuthorityKey(), workspaceId)
                .mapNotNull(CategoryCacheEntity::toRemoteCategoryOrNull)
        }
    }

    private suspend fun persistCachedCategories(
        generation: Long,
        session: StoredServerSession,
        workspaceId: String,
        categories: List<RemoteCategory>,
    ) {
        val dao = database?.pandaryDao() ?: return
        awaitPendingCacheClear()
        val authorityKey = session.cacheAuthorityKey()
        val rows = categories.map { category ->
            category.toCacheEntity(authorityKey, workspaceId)
        }
        cacheMutex.withLock {
            if (!canPublish(generation, workspaceId)) return
            dao.replaceCachedCategories(authorityKey, workspaceId, rows)
        }
    }

    private fun scheduleCacheClear(clear: suspend (PandaryDao) -> Unit) {
        val dao = database?.pandaryDao() ?: return
        val previous = pendingCacheClear
        pendingCacheClear = cacheScope.launch {
            previous?.join()
            // Rows left behind by a failure stay keyed to their account and are not shown.
            runCatching { cacheMutex.withLock { clear(dao) } }
        }
    }

    private suspend fun awaitPendingCacheClear() {
        while (true) {
            val pending = pendingCacheClear ?: return
            pending.join()
            if (pendingCacheClear === pending) return
        }
    }

    private fun canPublish(generation: Long, workspaceId: String): Boolean =
        sessionGeneration.get() == generation && mutableState.value.workspaceId == workspaceId

    private fun publishFailure(
        workspaceId: String,
        previous: CategoryMetadataState,
        error: Throwable,
    ) {
        val (availability, message) = when {
            error is PandaryApiException && error.statusCode in setOf(401, 403) ->
                CategoryMetadataAvailability.Unauthorized to
                    t("Sign in again to load server categories.")

            error is IOException ->
                CategoryMetadataAvailability.Offline to
                    t(
                        "Server categories are unavailable offline; no category choices were invented.",
                    )

            else ->
                CategoryMetadataAvailability.ServerError to
                    t("Could not load server categories; no category choices were invented.")
        }
        mutableState.value = previous.copy(
            workspaceId = workspaceId,
            loading = false,
            availability = availability,
            error = message,
        )
    }
}

private fun StoredServerSession.cacheAuthorityKey(): String = runCatching {
    collectionAuthorityKey()
}.getOrElse {
    listOf(
        serverInstanceId?.trim()?.takeIf(String::isNotEmpty)
            ?: PandaryPrinterApi.normalizeServerUrl(serverUrl),
        accountId.trim(),
        deviceId.trim(),
    ).joinToString("|")
}

private fun RemoteCategory.toCacheEntity(
    authorityKey: String,
    workspaceId: String,
): CategoryCacheEntity = CategoryCacheEntity(
    authorityKey = authorityKey,
    workspaceId = workspaceId,
    id = id,
    parentId = parentId,
    stableKey = stableKey,
    displayName = displayName,
    fullPathJson = PrinterJson.format.encodeToString(fullPath),
    revision = revision,
    sortOrder = sortOrder,
    archivedAt = archivedAt,
    origin = origin,
    governanceState = governanceState,
)

private fun CategoryCacheEntity.toRemoteCategoryOrNull(): RemoteCategory? = runCatching {
    RemoteCategory(
        id = id,
        parentId = parentId,
        stableKey = stableKey,
        displayName = displayName,
        fullPath = PrinterJson.format.decodeFromString<List<String>>(fullPathJson),
        revision = revision,
        sortOrder = sortOrder,
        archivedAt = archivedAt,
        origin = origin,
        governanceState = governanceState,
    )
}.getOrNull()

private fun StoredServerSession.categorySessionIdentity(): List<String?> = listOf(
    serverUrl,
    serverInstanceId,
    accountId,
    workspaceId,
    deviceId,
)
