package io.github.lukaszliniewicz.pandary.data

import io.github.lukaszliniewicz.pandary.data.local.LocationEntity
import io.github.lukaszliniewicz.pandary.domain.SyncedCatalogueNode
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class CaptureDestinationResolutionTest {
    @Test
    fun aLocalPlaceRowAlwaysWinsSoExistingDraftsStayUnchanged() {
        val resolved = resolveCaptureDestination(
            location = LocationEntity(
                id = "box-1",
                workspaceId = "workspace-1",
                parentId = "garage",
                parentScope = "garage",
                name = "Blue box",
                normalizedName = "blue box",
                kind = "Box",
                markerStrategy = "MarkLater",
                shortCode = "LOCAL",
                createdAt = 1L,
            ),
            node = containerNode(id = "box-1", title = "Blue box", code = "12"),
            workspaceId = "workspace-1",
        )

        assertEquals("box-1", resolved?.id)
        assertEquals("workspace-1", resolved?.workspaceId)
        assertEquals("Blue box", resolved?.breadcrumb)
        assertFalse(requireNotNull(resolved).isSyncedContainer)
    }

    @Test
    fun aCachedCanonicalContainerIsAcceptedWithoutALocationRow() {
        val resolved = resolveCaptureDestination(
            location = null,
            node = containerNode(id = "box-1", title = "Blue box", code = "12"),
            workspaceId = "workspace-1",
        )

        assertEquals("box-1", resolved?.id)
        assertEquals("workspace-1", resolved?.workspaceId)
        assertEquals("House › Garage › Blue box #12", resolved?.breadcrumb)
        assertTrue(requireNotNull(resolved).isSyncedContainer)
    }

    @Test
    fun aChosenSyncedContainerSurvivesWorkspaceActivationAndEveryDrain() {
        assertEquals(
            CurrentLocationDecision.Keep,
            currentLocationDecision(
                currentResolves = true,
                legacyId = "legacy-room",
                fallbackId = "first-place",
            ),
        )
    }

    @Test
    fun anUnresolvableCurrentPlaceFallsBackInTheExistingOrder() {
        assertEquals(
            CurrentLocationDecision.Replace("legacy-room"),
            currentLocationDecision(
                currentResolves = false,
                legacyId = "legacy-room",
                fallbackId = "first-place",
            ),
        )
        assertEquals(
            CurrentLocationDecision.Replace("first-place"),
            currentLocationDecision(
                currentResolves = false,
                legacyId = null,
                fallbackId = "first-place",
            ),
        )
        assertEquals(
            CurrentLocationDecision.Clear,
            currentLocationDecision(
                currentResolves = false,
                legacyId = null,
                fallbackId = null,
            ),
        )
    }

    @Test
    fun nonContainersAndInactiveRecordsAreNotDestinations() {
        listOf(
            containerNode(id = "plain", title = "Cable", isContainer = false),
            containerNode(id = "archived", title = "Old box", archived = true),
            containerNode(id = "deleted", title = "Gone box", deleted = true),
            containerNode(id = "uncached", title = "Not hydrated", validDetail = false),
        ).forEach { node ->
            assertNull(resolveCaptureDestination(null, node, "workspace-1"))
        }
        assertNull(resolveCaptureDestination(null, null, "workspace-1"))
        assertNull(resolveCaptureDestination(null, null, null))
        assertNull(
            resolveCaptureDestination(
                null,
                containerNode(id = "box-1", title = "Blue box"),
                null,
            ),
        )
    }

    private fun containerNode(
        id: String,
        title: String,
        code: String? = null,
        isContainer: Boolean = true,
        archived: Boolean = false,
        deleted: Boolean = false,
        validDetail: Boolean = true,
    ) = SyncedCatalogueNode(
        id = id,
        parentId = "garage",
        kindKey = "box",
        kindLabel = "Box",
        title = title,
        description = null,
        recordState = if (archived) "archived" else "ready",
        version = 3,
        locationBreadcrumb = "House › Garage",
        quantity = null,
        representativeMediaId = null,
        representativeMediaUrl = null,
        localRepresentativePath = null,
        labels = emptyList(),
        tags = emptyList(),
        facts = emptyList(),
        searchTerms = emptyList(),
        updatedAt = 200L,
        archivedAt = if (archived) 200L else null,
        deletedAt = if (deleted) 200L else null,
        isContainer = isContainer,
        code = code,
        hasValidCachedDetail = validDetail,
    )
}
