package io.github.lukaszliniewicz.pandary.data.search

import io.github.lukaszliniewicz.pandary.domain.CatalogueFilterOperator
import io.github.lukaszliniewicz.pandary.domain.CataloguePropertyFilter
import io.github.lukaszliniewicz.pandary.printing.PrinterJson
import java.math.BigDecimal
import java.util.concurrent.TimeUnit
import kotlinx.coroutines.runBlocking
import kotlinx.serialization.decodeFromString
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.jsonPrimitive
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

class PandaryCatalogueSearchApiTest {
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
    fun serializesAuthenticatedSemanticSearchWithRepeatedSources() = runBlocking {
        server.enqueue(jsonResponse(emptyResponse(requested = "semantic")))
        val api = api(accessToken = "access-token")

        api.search(
            CatalogueTextSearchRequest(
                query = "  red & żółty wrench  ",
                mode = CatalogueSearchMode.Semantic,
                semanticSources = setOf(
                    CatalogueSemanticSource.Image,
                    CatalogueSemanticSource.Description,
                ),
                scope = CatalogueServerScope.Photos,
                limit = 73,
                offset = 11,
            ),
        )

        val recorded = server.takeRequest(1, TimeUnit.SECONDS)
        requireNotNull(recorded)
        assertEquals("GET", recorded.method)
        assertEquals("/api/v1/catalogue", recorded.requestUrl?.encodedPath)
        assertEquals("red & żółty wrench", recorded.requestUrl?.queryParameter("q"))
        assertEquals("semantic", recorded.requestUrl?.queryParameter("search_mode"))
        assertEquals("73", recorded.requestUrl?.queryParameter("limit"))
        assertEquals("11", recorded.requestUrl?.queryParameter("offset"))
        assertEquals("photos", recorded.requestUrl?.queryParameter("scope"))
        assertEquals(
            listOf("description", "image"),
            recorded.requestUrl?.queryParameterValues("semantic_sources"),
        )
        assertEquals("Bearer access-token", recorded.getHeader("Authorization"))
        assertEquals("application/json", recorded.getHeader("Accept"))
    }

    @Test
    fun serializesCategoryFilterForTextSearch() = runBlocking {
        server.enqueue(jsonResponse(emptyResponse(requested = "lexical")))
        api().search(
            CatalogueTextSearchRequest(
                query = "hammer",
                categoryId = "category-tools",
            ),
        )

        val recorded = requireNotNull(server.takeRequest(1, TimeUnit.SECONDS))
        assertEquals("category-tools", recorded.requestUrl?.queryParameter("category_id"))
    }

    @Test
    fun serializesCollectionFilterForTextSearch() = runBlocking {
        server.enqueue(jsonResponse(emptyResponse(requested = "lexical")))
        api().search(
            CatalogueTextSearchRequest(
                query = "hammer",
                collectionId = "collection-tools",
            ),
        )

        val recorded = requireNotNull(server.takeRequest(1, TimeUnit.SECONDS))
        assertEquals("collection-tools", recorded.requestUrl?.queryParameter("collection_id"))
    }

    @Test
    fun serializesLargeIntegerPropertyFilterAsAnExactJsonNumberInRequest() = runBlocking {
        val integerLiteral = "9".repeat(400)
        server.enqueue(
            MockResponse()
                .setResponseCode(200)
                .setHeader("Content-Type", "application/json")
                .setBody("""{"field":"property","suggestions":[]}"""),
        )

        api().filterValues(
            CatalogueFilterValuesRequest(
                key = "material",
                propertyFilters = listOf(
                    CataloguePropertyFilter(
                        key = "quantity",
                        operator = CatalogueFilterOperator.Equal,
                        value = JsonPrimitive(BigDecimal(integerLiteral)),
                    ),
                ),
            ),
        )

        val recorded = requireNotNull(server.takeRequest(1, TimeUnit.SECONDS))
        val encodedFilters = requireNotNull(
            recorded.requestUrl?.queryParameter("property_filters"),
        )
        assertTrue(encodedFilters.contains("\"value\":$integerLiteral"))

        val decodedFilter = PrinterJson.format
            .decodeFromString<List<CataloguePropertyFilter>>(encodedFilters)
            .single()
        assertEquals(integerLiteral, decodedFilter.value.content)
        assertFalse(decodedFilter.value.isString)
    }

    @Test
    fun serializesImageSearchAsTheDocumentedJsonContract() = runBlocking {
        server.enqueue(jsonResponse(emptyResponse(requested = "image")))

        api().searchByImage(
            CatalogueImageSearchRequest(
                bytes = byteArrayOf(1, 2, 3),
                mediaType = "image/png; charset=binary",
                locationId = "019f-location",
                kind = "item",
                recordState = "ready",
                includeArchived = true,
                scope = CatalogueServerScope.Items,
                categoryId = "category-tools",
                collectionId = "collection-tools",
                limit = 81,
                offset = 37,
            ),
        )

        val recorded = server.takeRequest(1, TimeUnit.SECONDS)
        requireNotNull(recorded)
        assertEquals("POST", recorded.method)
        assertEquals("/api/v1/catalogue/image-search", recorded.requestUrl?.encodedPath)
        val body = PrinterJson.format.decodeFromString<JsonObject>(recorded.body.readUtf8())
        assertEquals("image/png", body.getValue("media_type").jsonPrimitive.content)
        assertEquals("AQID", body.getValue("base64_data").jsonPrimitive.content)
        assertEquals("019f-location", body.getValue("location_id").jsonPrimitive.content)
        assertEquals("item", body.getValue("kind").jsonPrimitive.content)
        assertEquals("ready", body.getValue("state").jsonPrimitive.content)
        assertEquals(true, body.getValue("include_archived").jsonPrimitive.content.toBoolean())
        assertEquals("items", body.getValue("scope").jsonPrimitive.content)
        assertEquals("category-tools", body.getValue("category_id").jsonPrimitive.content)
        assertEquals("collection-tools", body.getValue("collection_id").jsonPrimitive.content)
        assertEquals(81, body.getValue("limit").jsonPrimitive.content.toInt())
        assertEquals(37, body.getValue("offset").jsonPrimitive.content.toInt())
        assertNull(recorded.requestUrl?.query)
    }

    @Test
    fun decodesAnIndependentServerFixtureRatherThanItsOwnDtoRoundTrip() = runBlocking {
        server.enqueue(
            MockResponse()
                .setResponseCode(200)
                .setHeader("Content-Type", "application/json")
                .setBody(
                    """
                    {
                      "query": "hammer",
                      "requested_mode": "hybrid",
                      "applied_mode": "hybrid",
                      "semantic_state": "ready",
                      "semantic_model_revision_id": null,
                      "semantic_detail": null,
                      "results": [{
                        "id": "node-1",
                        "parent_id": null,
                        "kind": {
                          "id": "kind-1",
                          "key": "item",
                          "display_name": "Item",
                          "icon": null,
                          "suggests_children": false,
                          "label_by_default": false,
                          "usually_portable": true,
                          "is_structural": false
                        },
                        "title": "Claw hammer",
                        "description": null,
                        "record_state": "ready",
                        "version": 2,
                        "breadcrumb": [],
                        "representative_media_id": null,
                        "matched_media_id": null,
                        "taxonomy_paths": [],
                        "attributes": {},
                        "tags": [],
                        "bibliographic": {},
                        "score": 0.75,
                        "match_reasons": ["semantic_description"],
                        "created_at": "2026-08-08T10:00:00Z",
                        "updated_at": "2026-08-08T11:00:00Z"
                      }],
                      "limit": 50,
                      "offset": 0,
                      "has_more": false
                    }
                    """.trimIndent(),
                ),
        )

        val response = api().search(
            CatalogueTextSearchRequest("hammer", mode = CatalogueSearchMode.Hybrid),
        )

        assertEquals("node-1", response.results.single().id)
        assertEquals("Claw hammer", response.results.single().title)
        assertEquals(listOf("semantic_description"), response.results.single().matchReasons)
    }

    private fun api(accessToken: String = "token") = PandaryCatalogueSearchApi(
        serverUrl = server.url("/").toString(),
        accessToken = accessToken,
        client = OkHttpClient.Builder()
            .callTimeout(10, TimeUnit.SECONDS)
            .retryOnConnectionFailure(false)
            .build(),
    )
}
