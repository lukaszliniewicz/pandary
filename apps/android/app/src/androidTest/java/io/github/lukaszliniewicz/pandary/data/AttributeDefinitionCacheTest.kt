package io.github.lukaszliniewicz.pandary.data

import android.content.Context
import androidx.room.Room
import androidx.test.core.app.ApplicationProvider
import androidx.test.ext.junit.runners.AndroidJUnit4
import io.github.lukaszliniewicz.pandary.data.local.AttributeDefinitionEntity
import io.github.lukaszliniewicz.pandary.data.local.PandaryDatabase
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.runBlocking
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith

@RunWith(AndroidJUnit4::class)
class AttributeDefinitionCacheTest {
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
    fun successfulWorkspaceReplacementDoesNotTouchAnotherWorkspace() = runBlocking {
        val dao = database.pandaryDao()
        dao.replaceAttributeDefinitions(
            "workspace-a",
            listOf(definition("workspace-a", "colour", 1)),
        )
        dao.replaceAttributeDefinitions(
            "workspace-b",
            listOf(definition("workspace-b", "material", 1)),
        )

        dao.replaceAttributeDefinitions(
            "workspace-a",
            listOf(definition("workspace-a", "capacity", 2)),
        )

        assertEquals(
            listOf("capacity"),
            dao.observeAttributeDefinitions("workspace-a").first().map { it.stableKey },
        )
        assertEquals(
            listOf("material"),
            dao.observeAttributeDefinitions("workspace-b").first().map { it.stableKey },
        )
    }

    private fun definition(workspaceId: String, key: String, revision: Int) =
        AttributeDefinitionEntity(
            workspaceId = workspaceId,
            stableKey = key,
            definitionId = "$workspaceId-$key-$revision",
            revision = revision,
            displayName = key.replaceFirstChar(Char::titlecase),
            valueType = "text",
            valueSchemaJson = "{}",
            facetable = false,
            searchable = true,
            displayPriority = 0,
            searchWeight = 1.0,
            applicableKindKeysJson = "[\"item\"]",
            isSystem = false,
            retiredAt = null,
            mutationPinSupported = true,
        )
}
