package io.github.lukaszliniewicz.pandary.data.search

import io.github.lukaszliniewicz.pandary.domain.CatalogueAttributeValue
import io.github.lukaszliniewicz.pandary.domain.CatalogueCategoryAssignment
import io.github.lukaszliniewicz.pandary.domain.CatalogueCollection
import io.github.lukaszliniewicz.pandary.domain.CatalogueEntry
import io.github.lukaszliniewicz.pandary.domain.CatalogueEntrySource
import io.github.lukaszliniewicz.pandary.domain.CatalogueFilterOperator
import io.github.lukaszliniewicz.pandary.domain.CataloguePropertyFilter
import io.github.lukaszliniewicz.pandary.domain.CatalogueScope
import io.github.lukaszliniewicz.pandary.domain.CatalogueTitleSource
import io.github.lukaszliniewicz.pandary.domain.RecordState
import io.github.lukaszliniewicz.pandary.domain.filterCatalogueEntriesByProperties
import io.github.lukaszliniewicz.pandary.printing.PrinterJson
import io.github.lukaszliniewicz.pandary.sync.StoredServerSession
import java.io.IOException
import java.util.concurrent.CancellationException
import java.util.concurrent.TimeUnit
import kotlinx.coroutines.runBlocking
import kotlinx.serialization.decodeFromString
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import kotlinx.serialization.json.put
import okhttp3.OkHttpClient
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test

class CatalogueSearchFilterTest {
    private lateinit var server: MockWebServer

    @Before
    fun startServer() {
        server = MockWebServer()
        server.start()
    }

    @After
    fun stopServer() {
        server.shutdown()
    }

    @Test
    fun aServerResultIsMarkedSuggestedOnlyWhileItShowsTheCachedSuggestion() {
        val cached = entry("bag").copy(
            title = "Cable zip bag",
            titleSource = CatalogueTitleSource.Suggested,
        )
        fun merged(title: String) = mergeServerCatalogueResults(
            emptyResponse(results = listOf(remoteResult("bag", title, buildJsonObject {}))),
            listOf(cached),
            query = "",
            scope = CatalogueScope.Everything,
        ).single { result -> result.id == "bag" }

        assertEquals(CatalogueTitleSource.Suggested, merged("Cable zip bag").titleSource)
        assertEquals(CatalogueTitleSource.Accepted, merged("Zip bag").titleSource)
    }

    @Test
    fun serverScopedMatchesAreKeptWithoutLocalEvidence() {
        // The server matched these by their notes; this phone has none of them cached.
        val response = emptyResponse(
            results = listOf(
                remoteResult("lamp", "Desk lamp", buildJsonObject {}),
                remoteResult("drill", "Cordless drill", buildJsonObject {}),
            ),
        )

        val notes = mergeServerCatalogueResults(
            response,
            emptyList(),
            query = "battery",
            scope = CatalogueScope.Notes,
        )

        assertEquals(listOf("lamp", "drill"), notes.map(CatalogueEntry::id))
        // A scope the server cannot apply is still checked on the phone: nothing the
        // server returns is unsent.
        assertEquals(
            emptyList<String>(),
            mergeServerCatalogueResults(
                response,
                emptyList(),
                query = "battery",
                scope = CatalogueScope.Unsent,
            ).map(CatalogueEntry::id),
        )
    }

    @Test
    fun textGetEncodesTypedFiltersAndOmitsAbsentDefaults() = runBlocking {
        server.enqueue(jsonResponse(emptyResponse()))
        api().search(
            CatalogueTextSearchRequest(
                query = "steel",
                propertyFilters = listOf(
                    filter("weight", CatalogueFilterOperator.AtLeast, JsonPrimitive(12.5)),
                ),
                tag = "repair",
            ),
        )
        val filtered = requireNotNull(server.takeRequest(1, TimeUnit.SECONDS))
        assertEquals("repair", filtered.requestUrl?.queryParameter("tag"))
        val encoded = requireNotNull(filtered.requestUrl?.queryParameter("property_filters"))
        val filters = PrinterJson.format.decodeFromString<List<CataloguePropertyFilter>>(encoded)
        assertEquals(1, filters.size)
        assertEquals(CatalogueFilterOperator.AtLeast, filters.single().operator)
        assertFalse(filters.single().value.isString)
        assertEquals("12.5", filters.single().value.content)

        server.enqueue(jsonResponse(emptyResponse()))
        api().search(CatalogueTextSearchRequest(query = "steel"))
        val defaults = requireNotNull(server.takeRequest(1, TimeUnit.SECONDS))
        assertNull(defaults.requestUrl?.queryParameter("property_filters"))
        assertNull(defaults.requestUrl?.queryParameter("tag"))
    }

    @Test
    fun imagePostAddsTypedFiltersWithoutChangingImageEncoding() = runBlocking {
        server.enqueue(jsonResponse(emptyResponse(requested = "image")))
        api().searchByImage(
            CatalogueImageSearchRequest(
                bytes = byteArrayOf(1, 2, 3),
                mediaType = "image/png",
                propertyFilters = listOf(
                    filter("available", CatalogueFilterOperator.Equal, JsonPrimitive(false)),
                ),
                tag = "repair",
            ),
        )
        val recorded = requireNotNull(server.takeRequest(1, TimeUnit.SECONDS))
        val body = PrinterJson.format.decodeFromString<JsonObject>(recorded.body.readUtf8())
        assertEquals("AQID", body.getValue("base64_data").jsonPrimitive.content)
        assertEquals("repair", body.getValue("tag").jsonPrimitive.content)
        val wireFilters = body.getValue("property_filters").jsonArray
        assertEquals(
            "eq",
            wireFilters.single().jsonObject.getValue("operator").jsonPrimitive.content,
        )
        assertFalse(wireFilters.single().jsonObject.getValue("value").jsonPrimitive.isString)
        assertEquals(
            "false",
            wireFilters.single().jsonObject.getValue("value").jsonPrimitive.content,
        )

        server.enqueue(jsonResponse(emptyResponse(requested = "image")))
        api().searchByImage(CatalogueImageSearchRequest(byteArrayOf(4), "image/jpeg"))
        val defaults = requireNotNull(server.takeRequest(1, TimeUnit.SECONDS))
        val defaultBody = PrinterJson.format.decodeFromString<JsonObject>(defaults.body.readUtf8())
        assertFalse("property_filters" in defaultBody)
        assertFalse("tag" in defaultBody)
    }

    @Test
    fun filterValuesGetSerializesAuthenticatedContextAndClampsLimit() = runBlocking {
        server.enqueue(
            MockResponse()
                .setResponseCode(200)
                .setHeader("Content-Type", "application/json")
                .setBody(
                    """{"field":"property","key":"material","suggestions":[{"value":"Steel","count":3}],"has_more":true}""",
                ),
        )
        val response = api(accessToken = "suggestion-token").filterValues(
            CatalogueFilterValuesRequest(
                field = "property",
                key = "material",
                query = "  ste  ",
                scope = CatalogueServerScope.Items,
                categoryId = "category-tools",
                collectionId = "collection-tools",
                propertyFilters = listOf(
                    filter("weight", CatalogueFilterOperator.AtLeast, JsonPrimitive(2)),
                ),
                tag = "repair",
                limit = 99,
            ),
        )
        assertEquals("Steel", response.suggestions.single().value)
        assertTrue(response.hasMore)
        val recorded = requireNotNull(server.takeRequest(1, TimeUnit.SECONDS))
        assertEquals("GET", recorded.method)
        assertEquals("/api/v1/catalogue/filter-values", recorded.requestUrl?.encodedPath)
        assertEquals("property", recorded.requestUrl?.queryParameter("field"))
        assertEquals("material", recorded.requestUrl?.queryParameter("key"))
        assertEquals("ste", recorded.requestUrl?.queryParameter("q"))
        assertEquals("items", recorded.requestUrl?.queryParameter("scope"))
        assertEquals("category-tools", recorded.requestUrl?.queryParameter("category_id"))
        assertEquals("collection-tools", recorded.requestUrl?.queryParameter("collection_id"))
        assertEquals("repair", recorded.requestUrl?.queryParameter("tag"))
        assertEquals("50", recorded.requestUrl?.queryParameter("limit"))
        val filters = PrinterJson.format.decodeFromString<List<CataloguePropertyFilter>>(
            requireNotNull(recorded.requestUrl?.queryParameter("property_filters")),
        )
        assertEquals("weight", filters.single().key)
        assertEquals("Bearer suggestion-token", recorded.getHeader("Authorization"))
    }

    @Test
    fun filterValueBoundsCountUnicodeCodePointsAtRepositoryAndApi() = runBlocking {
        val maximumTag = "😀".repeat(200)
        server.enqueue(
            MockResponse()
                .setResponseCode(200)
                .setHeader("Content-Type", "application/json")
                .setBody(
                    PrinterJson.format.encodeToString(
                        RemoteCatalogueFilterValues(
                            field = "tag",
                            suggestions = listOf(
                                RemoteCatalogueFilterSuggestion(maximumTag, count = 1),
                            ),
                        ),
                    ),
                ),
        )
        val serverResult = repository().filterValues(
            request = CatalogueFilterValuesRequest(field = "tag", query = maximumTag),
            scope = CatalogueScope.Everything,
            localCorpus = emptyList(),
            activeWorkspaceId = WORKSPACE_ID,
        )
        assertTrue(serverResult.fromServer)
        assertEquals(maximumTag, serverResult.suggestions.single().value)
        val recorded = requireNotNull(server.takeRequest(1, TimeUnit.SECONDS))
        assertEquals(maximumTag, recorded.requestUrl?.queryParameter("q"))

        val maximumValue = "ą".repeat(199) + "😀"
        assertEquals(200, maximumValue.codePointCount(0, maximumValue.length))
        val localResult = repository(searchApi = failingApi(IOException("offline"))).filterValues(
            request = CatalogueFilterValuesRequest(field = "property", key = "label", query = "😀"),
            scope = CatalogueScope.Everything,
            localCorpus = listOf(
                entry(
                    "unicode-property",
                    attributes = listOf("label" to JsonPrimitive(maximumValue)),
                ),
            ),
            activeWorkspaceId = WORKSPACE_ID,
        )
        assertFalse(localResult.fromServer)
        assertEquals(maximumValue, localResult.suggestions.single().value)

        val overLimitValue = "😀".repeat(201)
        server.enqueue(
            MockResponse()
                .setResponseCode(200)
                .setHeader("Content-Type", "application/json")
                .setBody(
                    PrinterJson.format.encodeToString(
                        RemoteCatalogueFilterValues(
                            field = "property",
                            key = "label",
                            suggestions = listOf(
                                RemoteCatalogueFilterSuggestion(overLimitValue, count = 1),
                            ),
                        ),
                    ),
                ),
        )
        val invalidServerSuggestion = repository().filterValues(
            request = CatalogueFilterValuesRequest(field = "property", key = "label"),
            scope = CatalogueScope.Everything,
            localCorpus = listOf(
                entry(
                    "bounded-property",
                    attributes = listOf("label" to JsonPrimitive(maximumValue)),
                ),
                entry(
                    "oversized-property",
                    attributes = listOf("label" to JsonPrimitive(overLimitValue)),
                ),
            ),
            activeWorkspaceId = WORKSPACE_ID,
        )
        assertFalse(invalidServerSuggestion.fromServer)
        assertEquals(maximumValue, invalidServerSuggestion.suggestions.single().value)

        val tooLong = "😀".repeat(201)
        assertTrue(
            runCatching {
                repository().filterValues(
                    request = CatalogueFilterValuesRequest(field = "tag", query = tooLong),
                    scope = CatalogueScope.Everything,
                    localCorpus = emptyList(),
                    activeWorkspaceId = WORKSPACE_ID,
                )
            }.exceptionOrNull() is IllegalArgumentException,
        )
        assertTrue(
            runCatching {
                api().filterValues(CatalogueFilterValuesRequest(field = "tag", query = tooLong))
            }.exceptionOrNull() is IllegalArgumentException,
        )
        assertEquals(2, server.requestCount)
    }

    @Test
    fun repositoryExcludesQueriedPropertyAndRejectsMismatchedServerResponseIntoLocalFallback() =
        runBlocking {
            server.enqueue(
                MockResponse()
                    .setResponseCode(200)
                    .setHeader("Content-Type", "application/json")
                    .setBody(
                        """{"field":"property","key":"material","suggestions":[{"value":"Steel","count":4}],"has_more":false}""",
                    ),
            )
            val filters = listOf(
                filter("material", CatalogueFilterOperator.Equal, JsonPrimitive("stale-selection")),
                filter("weight", CatalogueFilterOperator.AtLeast, JsonPrimitive(4)),
            )
            val outcome = repository().filterValues(
                request = CatalogueFilterValuesRequest(
                    field = "property",
                    key = "material",
                    query = "ste",
                    scope = CatalogueServerScope.Places,
                    propertyFilters = filters,
                    tag = "repair",
                ),
                scope = CatalogueScope.Items,
                localCorpus = emptyList(),
                activeWorkspaceId = WORKSPACE_ID,
            )
            assertTrue(outcome.fromServer)
            assertEquals("Steel", outcome.suggestions.single().value)
            val recorded = requireNotNull(server.takeRequest(1, TimeUnit.SECONDS))
            assertEquals("items", recorded.requestUrl?.queryParameter("scope"))
            assertNull(
                recorded.requestUrl?.queryParameter("property_filters")?.let { encoded ->
                    PrinterJson.format.decodeFromString<List<CataloguePropertyFilter>>(encoded)
                        .firstOrNull { filter -> filter.key == "material" }
                },
            )
            assertEquals(
                "weight",
                PrinterJson.format.decodeFromString<List<CataloguePropertyFilter>>(
                    requireNotNull(recorded.requestUrl?.queryParameter("property_filters")),
                ).single().key,
            )

            server.enqueue(
                MockResponse()
                    .setResponseCode(200)
                    .setHeader("Content-Type", "application/json")
                    .setBody(
                        """{"field":"tag","key":"wrong","suggestions":[],"has_more":false}""",
                    ),
            )
            val invalidResponse = repository().filterValues(
                request = CatalogueFilterValuesRequest(field = "tag", query = "r"),
                scope = CatalogueScope.Everything,
                localCorpus = listOf(entry("local", tags = listOf("repair"))),
                activeWorkspaceId = WORKSPACE_ID,
            )
            assertFalse(invalidResponse.fromServer)
            assertEquals(
                listOf(RemoteCatalogueFilterSuggestion("repair", 1)),
                invalidResponse.suggestions,
            )
        }

    @Test
    fun offlineSuggestionsCountDistinctNodesAndApplyOtherContextAfterSelfExclusion() = runBlocking {
        val inCategory = CatalogueCategoryAssignment(
            categoryId = "tools",
            stableKey = "tools",
            displayName = "Tools",
            fullPath = listOf("Tools"),
            isCanonical = true,
        )
        val activeCollection = CatalogueCollection("collection-1", "Tools", revision = 1)
        val corpus = listOf(
            entry(
                "one",
                attributes = listOf(
                    "material" to JsonPrimitive("Steel"),
                    "material" to JsonPrimitive("Steel"),
                    "grade" to JsonPrimitive("A"),
                ),
                tags = listOf("repair"),
                categories = listOf(inCategory),
                collections = listOf(activeCollection),
            ),
            entry(
                "two",
                attributes = listOf(
                    "material" to JsonPrimitive("steel"),
                    "grade" to JsonPrimitive("A"),
                ),
                tags = listOf("repair"),
                categories = listOf(inCategory),
                collections = listOf(activeCollection),
            ),
            entry(
                "three",
                attributes = listOf(
                    "material" to JsonPrimitive("Stainless steel"),
                    "grade" to JsonPrimitive("B"),
                ),
                tags = listOf("repair"),
                categories = listOf(inCategory),
                collections = listOf(activeCollection),
            ),
            entry(
                "four",
                attributes = listOf(
                    "material" to JsonPrimitive("Steel"),
                    "grade" to JsonPrimitive("A"),
                ),
                tags = listOf("repair"),
                categories = listOf(inCategory),
                collections = emptyList(),
            ),
        )
        val offlineRepository = repository(searchApi = failingApi(IOException("offline")))
        val propertyValues = offlineRepository.filterValues(
            request = CatalogueFilterValuesRequest(
                field = "property",
                key = "material",
                query = "STEEL",
                categoryId = "tools",
                collectionId = "collection-1",
                propertyFilters = listOf(
                    filter("material", CatalogueFilterOperator.Equal, JsonPrimitive("excluded")),
                    filter("grade", CatalogueFilterOperator.Equal, JsonPrimitive("A")),
                ),
                tag = "repair",
                limit = 1,
            ),
            scope = CatalogueScope.Everything,
            localCorpus = corpus,
            activeWorkspaceId = WORKSPACE_ID,
        )
        assertFalse(propertyValues.fromServer)
        assertEquals(
            RemoteCatalogueFilterSuggestion("Steel", 1),
            propertyValues.suggestions.single(),
        )
        assertTrue(propertyValues.hasMore)

        val tagValues = offlineRepository.filterValues(
            request = CatalogueFilterValuesRequest(
                field = "tag",
                query = "rep",
                categoryId = "tools",
                collectionId = "collection-1",
                propertyFilters = listOf(filter("grade", value = JsonPrimitive("A"))),
                tag = "repair",
                limit = 10,
            ),
            scope = CatalogueScope.Everything,
            localCorpus = corpus,
            activeWorkspaceId = WORKSPACE_ID,
        )
        assertEquals(RemoteCatalogueFilterSuggestion("repair", 2), tagValues.suggestions.single())
    }

    @Test
    fun cancellationPropagatesFromFilterValuesApi() = runBlocking {
        val repository = repository(searchApi = failingApi(CancellationException("cancelled")))
        try {
            repository.filterValues(
                CatalogueFilterValuesRequest(field = "tag"),
                CatalogueScope.Everything,
                emptyList(),
                WORKSPACE_ID,
            )
            throw AssertionError("Cancellation should propagate")
        } catch (expected: CancellationException) {
            assertEquals("cancelled", expected.message)
        }
    }

    @Test
    fun serverProjectionReplacesCachedTypedValuesAndFiltersOnlyPendingAppend() = runBlocking {
        server.enqueue(
            jsonResponse(
                emptyResponse(
                    results = listOf(
                        remoteResult(
                            id = "canonical",
                            title = "Current server result",
                            attributes = buildJsonObject {
                                put("material", "steel")
                                put("quantity", 3)
                            },
                        ),
                    ),
                ),
            ),
        )
        val cached = entry(
            "canonical",
            attributes = listOf("material" to JsonPrimitive("brass")),
            tags = listOf("old-tag"),
        )
        val matchingPending = entry(
            "pending-match",
            source = CatalogueEntrySource.Local,
            attributes = listOf("material" to JsonPrimitive("STEEL")),
            tags = listOf("repair"),
        )
        val excludedPending = entry(
            "pending-excluded",
            source = CatalogueEntrySource.Local,
            attributes = listOf("material" to JsonPrimitive("brass")),
            tags = listOf("repair"),
        )
        val outcome = repository().searchText(
            request = CatalogueTextSearchRequest(
                query = "",
                propertyFilters = listOf(filter("material", value = JsonPrimitive("steel"))),
                tag = "repair",
            ),
            scope = CatalogueScope.Everything,
            localCorpus = listOf(cached, matchingPending, excludedPending),
            activeWorkspaceId = WORKSPACE_ID,
        )
        assertEquals(listOf("canonical", "pending-match"), outcome.entries.map(CatalogueEntry::id))
        val current = outcome.entries.first().attributeValues.single { it.stableKey == "material" }
        assertEquals("material", current.stableKey)
        assertTrue(current.value is JsonPrimitive)
        assertEquals("steel", (current.value as JsonPrimitive).content)

        val offline = repository(searchApi = failingApi(IOException("offline"))).searchText(
            request = CatalogueTextSearchRequest(
                query = "",
                propertyFilters = listOf(filter("material", value = JsonPrimitive("steel"))),
                tag = "repair",
            ),
            scope = CatalogueScope.Everything,
            localCorpus = listOf(cached, matchingPending, excludedPending),
            activeWorkspaceId = WORKSPACE_ID,
        )
        assertEquals(CatalogueSearchOrigin.LocalOffline, offline.origin)
        assertEquals(listOf("pending-match"), offline.entries.map(CatalogueEntry::id))
    }

    @Test
    fun serverSearchResultsKeepAttributeUnitsForLocalUnitFiltering() {
        val response = emptyResponse(
            results = listOf(
                remoteResult(
                    "nas",
                    "NAS",
                    buildJsonObject { put("capacity", 1) },
                ).copy(attributeUnits = mapOf("capacity" to "TB")),
            ),
        )
        val merged = mergeServerCatalogueResults(
            response,
            localCorpus = emptyList(),
            query = "",
            scope = CatalogueScope.Everything,
        ).single()
        assertEquals("TB", merged.attributeValues.single().unit)
        assertEquals(
            listOf("nas"),
            filterCatalogueEntriesByProperties(
                listOf(merged),
                listOf(
                    CataloguePropertyFilter(
                        "capacity",
                        CatalogueFilterOperator.Equal,
                        JsonPrimitive(1),
                        unit = "TB",
                    ),
                ),
                tag = null,
            ).map(CatalogueEntry::id),
        )
        assertTrue(
            filterCatalogueEntriesByProperties(
                listOf(merged),
                listOf(
                    CataloguePropertyFilter(
                        "capacity",
                        CatalogueFilterOperator.Equal,
                        JsonPrimitive(1),
                        unit = "GB",
                    ),
                ),
                tag = null,
            ).isEmpty(),
        )
    }

    private fun api(accessToken: String = "token") = PandaryCatalogueSearchApi(
        serverUrl = server.url("/").toString(),
        accessToken = accessToken,
        client = OkHttpClient.Builder()
            .callTimeout(10, TimeUnit.SECONDS)
            .retryOnConnectionFailure(false)
            .build(),
    )

    private fun repository(searchApi: CatalogueSearchApi = api()) = CatalogueSearchRepository(
        activeSession = { session() },
        refreshAfterUnauthorized = { null },
        apiFactory = { searchApi },
        requestTimeoutMillis = 1_000,
    )

    private fun failingApi(error: Throwable) = object : CatalogueSearchApi {
        override suspend fun search(
            request: CatalogueTextSearchRequest,
        ): RemoteCatalogueSearchResponse = throw error

        override suspend fun searchByImage(
            request: CatalogueImageSearchRequest,
        ): RemoteCatalogueSearchResponse = throw error

        override suspend fun filterValues(
            request: CatalogueFilterValuesRequest,
        ): RemoteCatalogueFilterValues = throw error
    }

    private fun session() = StoredServerSession(
        serverUrl = server.url("/").toString(),
        accessToken = "token",
        expiresAt = Long.MAX_VALUE,
        accountEmail = "person@example.test",
        workspaceName = "Test workspace",
        workspaceId = WORKSPACE_ID,
    )

    private fun entry(
        id: String,
        source: CatalogueEntrySource = CatalogueEntrySource.Canonical,
        attributes: List<Pair<String, JsonPrimitive>> = emptyList(),
        tags: List<String> = emptyList(),
        categories: List<CatalogueCategoryAssignment> = emptyList(),
        collections: List<CatalogueCollection> = emptyList(),
    ) = CatalogueEntry(
        id = id,
        source = source,
        title = id,
        kindKey = "item",
        kindLabel = "Item",
        state = if (source == CatalogueEntrySource.Local) {
            RecordState.WaitingToUpload
        } else {
            RecordState.Ready
        },
        locationBreadcrumb = "Home",
        description = null,
        localNote = null,
        quantity = null,
        localPhotoPath = null,
        representativeMediaId = null,
        representativeMediaUrl = null,
        audioPath = null,
        labels = emptyList(),
        tags = tags,
        facts = emptyList(),
        attributeValues = attributes.map { (key, value) ->
            CatalogueAttributeValue(key, key, value)
        },
        searchTerms = emptyList(),
        sortTimestamp = 0,
        categories = categories,
        collections = collections,
    )

    private fun filter(
        key: String,
        operator: CatalogueFilterOperator = CatalogueFilterOperator.Equal,
        value: JsonPrimitive = JsonPrimitive("steel"),
    ) = CataloguePropertyFilter(key, operator, value)

    private fun remoteResult(id: String, title: String, attributes: JsonObject) =
        RemoteCatalogueSearchResult(
            id = id,
            kind = RemoteCatalogueKind(
                id = "kind-item",
                key = "item",
                displayName = "Item",
            ),
            title = title,
            recordState = "ready",
            version = 2,
            attributes = attributes,
            score = 1.0,
            createdAt = "2026-10-07T10:00:00Z",
            updatedAt = "2026-10-07T10:00:00Z",
        )

    private companion object {
        const val WORKSPACE_ID = "workspace-a"
    }
}
