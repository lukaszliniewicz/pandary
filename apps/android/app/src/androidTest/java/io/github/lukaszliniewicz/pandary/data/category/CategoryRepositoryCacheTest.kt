package io.github.lukaszliniewicz.pandary.data.category

import android.content.Context
import androidx.room.Room
import androidx.test.core.app.ApplicationProvider
import androidx.test.ext.junit.runners.AndroidJUnit4
import io.github.lukaszliniewicz.pandary.data.collectionAuthorityKey
import io.github.lukaszliniewicz.pandary.data.local.PandaryDatabase
import io.github.lukaszliniewicz.pandary.sync.CategoryApi
import io.github.lukaszliniewicz.pandary.sync.StoredServerSession
import java.io.IOException
import kotlinx.coroutines.delay
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.withTimeout
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith

@RunWith(AndroidJUnit4::class)
class CategoryRepositoryCacheTest {
    private lateinit var database: PandaryDatabase

    @Before
    fun setUp() {
        val context = ApplicationProvider.getApplicationContext<Context>()
        database = Room.inMemoryDatabaseBuilder(context, PandaryDatabase::class.java)
            .allowMainThreadQueries()
            .build()
    }

    @After
    fun tearDown() = database.close()

    @Test
    fun offlineColdStartReadsCachedCategoriesAfterProcessDeath() = runBlocking {
        val session = session(workspaceId = "workspace-a")
        val online = CategoryRepository(
            activeSession = { session },
            apiFactory = { api(listOf(toolsCategory())) },
            storedSession = { session },
            database = database,
        )
        online.refresh("workspace-a")
        assertEquals(CategoryMetadataAvailability.Ready, online.state.value.availability)

        // A fresh repository instance models a cold process start while offline.
        val offline = CategoryRepository(
            activeSession = { session },
            apiFactory = { throw IOException("offline") },
            storedSession = { session },
            database = database,
        )
        offline.refresh("workspace-a")

        assertEquals(
            listOf("tools"),
            offline.state.value.categories.map(RemoteCategory::id),
        )
        assertEquals(
            CategoryMetadataAvailability.Offline,
            offline.state.value.availability,
        )
        assertEquals(listOf("tools"), offline.state.value.activeOptions.map { it.id })
    }

    @Test
    fun cachedCategoriesStayScopedToAccountServerAndWorkspace() = runBlocking {
        val first = session(workspaceId = "workspace-a", accountId = "account-a")
        val repository = CategoryRepository(
            activeSession = { first },
            apiFactory = { api(listOf(toolsCategory())) },
            storedSession = { first },
            database = database,
        )
        repository.refresh("workspace-a")
        assertEquals(
            1,
            database.pandaryDao().getCachedCategories(
                first.collectionAuthorityKey(),
                "workspace-a",
            ).size,
        )

        val cases = listOf(
            session(workspaceId = "workspace-a", accountId = "account-b"),
            session(
                workspaceId = "workspace-a",
                accountId = "account-a",
                serverInstanceId = "other-server",
            ),
            session(
                workspaceId = "workspace-b",
                accountId = "account-a",
            ),
        )
        cases.forEach { other ->
            val isolated = CategoryRepository(
                activeSession = { other },
                apiFactory = { throw IOException("offline") },
                storedSession = { other },
                database = database,
            )
            isolated.refresh(other.workspaceId)
            assertTrue(
                "unexpected cached category for $other",
                isolated.state.value.categories.isEmpty(),
            )
        }
    }

    @Test
    fun reopeningTheAppOfflineKeepsCachedCategories() = runBlocking {
        val session = session(workspaceId = "workspace-a")
        var offline = false
        val repository = CategoryRepository(
            activeSession = { session },
            apiFactory = {
                if (offline) throw IOException("offline")
                api(listOf(toolsCategory()))
            },
            storedSession = { session },
            database = database,
        )
        repository.refresh("workspace-a")
        offline = true

        // A new screen starts without a workspace while this repository is still alive.
        repository.clearForWorkspace(null)
        repository.clearForWorkspace("workspace-a")
        repository.refresh("workspace-a")

        assertEquals(listOf("tools"), repository.state.value.categories.map(RemoteCategory::id))
    }

    @Test
    fun signOutClearsCachedCategories() = runBlocking {
        val session = session(workspaceId = "workspace-a")
        val repository = CategoryRepository(
            activeSession = { session },
            apiFactory = { api(listOf(toolsCategory())) },
            storedSession = { session },
            database = database,
        )
        repository.refresh("workspace-a")
        val authorityKey = session.collectionAuthorityKey()
        assertEquals(
            1,
            database.pandaryDao().getCachedCategories(authorityKey, "workspace-a").size,
        )

        repository.resetForSession(null)

        withTimeout(5_000) {
            while (
                database.pandaryDao().getCachedCategories(authorityKey, "workspace-a").isNotEmpty()
            ) {
                delay(10)
            }
        }
        assertTrue(repository.state.value.categories.isEmpty())
    }

    private fun api(categories: List<RemoteCategory>) = object : CategoryApi {
        override suspend fun categories(
            includeArchived: Boolean,
            includeLegacy: Boolean,
        ): List<RemoteCategory> = categories
    }

    private fun toolsCategory() = RemoteCategory(
        id = "tools",
        stableKey = "tools",
        displayName = "Tools",
        fullPath = listOf("Tools"),
        sortOrder = 1,
    )

    private fun session(
        workspaceId: String,
        accountId: String = "account-a",
        serverInstanceId: String? = "server-a",
    ) = StoredServerSession(
        serverUrl = "https://pandary.example.test",
        accessToken = "token",
        expiresAt = Long.MAX_VALUE,
        accountEmail = "person@example.test",
        workspaceName = "Test",
        accountId = accountId,
        workspaceId = workspaceId,
        deviceId = "device-a",
        serverInstanceId = serverInstanceId,
    )
}
