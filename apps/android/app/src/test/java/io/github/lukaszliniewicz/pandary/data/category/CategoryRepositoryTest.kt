package io.github.lukaszliniewicz.pandary.data.category

import io.github.lukaszliniewicz.pandary.sync.CategoryApi
import io.github.lukaszliniewicz.pandary.sync.StoredServerSession
import java.io.IOException
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.async
import kotlinx.coroutines.runBlocking
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

class CategoryRepositoryTest {
    @Test
    fun readsActiveChoicesFromTheServerAndFiltersNonGovernedRows() = runBlocking {
        val api = object : CategoryApi {
            override suspend fun categories(includeArchived: Boolean, includeLegacy: Boolean) =
                listOf(
                    RemoteCategory(
                        id = "tools",
                        stableKey = "tools",
                        displayName = "Tools",
                        fullPath = listOf("Tools"),
                        sortOrder = 1,
                    ),
                    RemoteCategory(
                        id = "legacy",
                        stableKey = "legacy",
                        displayName = "Legacy",
                        fullPath = listOf("Legacy"),
                        governanceState = "legacy",
                    ),
                )
        }
        val repository = CategoryRepository(
            activeSession = { session("workspace-a") },
            apiFactory = { api },
        )

        repository.refresh("workspace-a")

        assertEquals(
            listOf("tools"),
            repository.state.value.activeOptions.map(CategoryFilterOption::id),
        )
        assertTrue(repository.state.value.categories.any { it.governanceState == "legacy" })
    }

    @Test
    fun openingFindAgainFetchesOnlyMissingFailedOrOldCategories() = runBlocking {
        var now = 0L
        var fetches = 0
        var offline = true
        val repository = CategoryRepository(
            activeSession = { session("workspace-a") },
            apiFactory = {
                object : CategoryApi {
                    override suspend fun categories(
                        includeArchived: Boolean,
                        includeLegacy: Boolean,
                    ): List<RemoteCategory> {
                        fetches += 1
                        if (offline) throw IOException("offline")
                        return listOf(RemoteCategory("a", stableKey = "a", displayName = "A"))
                    }
                }
            },
            nowMillis = { now },
        )
        suspend fun fetchesAfterOpening(): Int {
            repository.refreshIfNeeded("workspace-a")
            return fetches
        }

        assertEquals("missing", 1, fetchesAfterOpening())
        offline = false
        assertEquals("failed before", 2, fetchesAfterOpening())
        now += 60_000
        assertEquals("a minute old", 2, fetchesAfterOpening())
        now += 10 * 60_000
        assertEquals("over ten minutes old", 3, fetchesAfterOpening())
        repository.resetForSession("workspace-a")
        assertEquals("a new session", 4, fetchesAfterOpening())
        now -= 60 * 60_000
        assertEquals("the clock was put back", 5, fetchesAfterOpening())
    }

    @Test
    fun signingOutWhileTheCacheIsReadLeavesNothingLoading() = runBlocking {
        lateinit var repository: CategoryRepository
        repository = CategoryRepository(
            activeSession = { session("workspace-a") },
            apiFactory = { error("no request after signing out") },
            storedSession = {
                repository.resetForSession(null)
                session("workspace-a")
            },
        )

        repository.refresh("workspace-a")

        assertEquals(CategoryMetadataState(), repository.state.value)
    }

    @Test
    fun switchingWorkspaceClearsTheReadThroughList() = runBlocking {
        val repository = CategoryRepository(
            activeSession = { session("workspace-a") },
            apiFactory = {
                object : CategoryApi {
                    override suspend fun categories(
                        includeArchived: Boolean,
                        includeLegacy: Boolean,
                    ) = listOf(RemoteCategory("a", stableKey = "a", displayName = "A"))
                }
            },
        )
        repository.refresh("workspace-a")
        repository.clearForWorkspace("workspace-b")

        assertEquals("workspace-b", repository.state.value.workspaceId)
        assertTrue(repository.state.value.categories.isEmpty())
    }

    @Test
    fun logoutInvalidatesAnInFlightAuthorizedResponse() = runBlocking {
        val started = CompletableDeferred<Unit>()
        val response = CompletableDeferred<List<RemoteCategory>>()
        var active: StoredServerSession? = session("workspace-a")
        val repository = CategoryRepository(
            activeSession = { active },
            apiFactory = {
                object : CategoryApi {
                    override suspend fun categories(
                        includeArchived: Boolean,
                        includeLegacy: Boolean,
                    ): List<RemoteCategory> {
                        started.complete(Unit)
                        return response.await()
                    }
                }
            },
        )

        val refresh = async { repository.refresh("workspace-a") }
        started.await()
        active = null
        repository.resetForSession(null)
        response.complete(
            listOf(RemoteCategory("private", stableKey = "private", displayName = "Private")),
        )
        refresh.await()

        assertEquals(null, repository.state.value.workspaceId)
        assertTrue(repository.state.value.categories.isEmpty())
    }

    @Test
    fun workspaceSwitchInvalidatesAnInFlightPreviousWorkspaceResponse() = runBlocking {
        val started = CompletableDeferred<Unit>()
        val response = CompletableDeferred<List<RemoteCategory>>()
        var active = session("workspace-a")
        val repository = CategoryRepository(
            activeSession = { active },
            apiFactory = {
                object : CategoryApi {
                    override suspend fun categories(
                        includeArchived: Boolean,
                        includeLegacy: Boolean,
                    ): List<RemoteCategory> {
                        started.complete(Unit)
                        return response.await()
                    }
                }
            },
        )

        val refresh = async { repository.refresh("workspace-a") }
        started.await()
        active = session("workspace-b")
        repository.resetForSession("workspace-b")
        response.complete(listOf(RemoteCategory("a", stableKey = "a", displayName = "A")))
        refresh.await()

        assertEquals("workspace-b", repository.state.value.workspaceId)
        assertTrue(repository.state.value.categories.isEmpty())
    }

    private fun session(workspaceId: String) = StoredServerSession(
        serverUrl = "https://pandary.example.test",
        accessToken = "token",
        expiresAt = Long.MAX_VALUE,
        accountEmail = "person@example.test",
        workspaceName = "Test",
        workspaceId = workspaceId,
    )
}
