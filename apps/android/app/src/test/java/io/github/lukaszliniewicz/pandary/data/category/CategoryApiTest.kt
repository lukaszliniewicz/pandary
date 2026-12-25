package io.github.lukaszliniewicz.pandary.data.category

import io.github.lukaszliniewicz.pandary.sync.PandaryPrinterApi
import java.util.concurrent.TimeUnit
import kotlinx.coroutines.runBlocking
import okhttp3.OkHttpClient
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Before
import org.junit.Test

class CategoryApiTest {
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
    fun requestsActiveGovernedCategoriesWithExplicitHistoryFlags() = runBlocking {
        server.enqueue(
            MockResponse()
                .setResponseCode(200)
                .setHeader("Content-Type", "application/json")
                .setBody(
                    """
                    [{
                      "id":"category-tools",
                      "parent_id":null,
                      "stable_key":"tools",
                      "display_name":"Tools",
                      "full_path":["Tools"],
                      "revision":2,
                      "sort_order":1,
                      "archived_at":null,
                      "origin":"admin",
                      "governance_state":"governed"
                    }]
                    """.trimIndent(),
                ),
        )
        val api = PandaryPrinterApi(
            serverUrl = server.url("/").toString(),
            accessToken = "token",
            client = OkHttpClient.Builder()
                .callTimeout(10, TimeUnit.SECONDS)
                .retryOnConnectionFailure(false)
                .build(),
        )

        val categories = api.categories()

        assertEquals("Tools", categories.single().pathLabel)
        val request = requireNotNull(server.takeRequest(1, TimeUnit.SECONDS))
        assertEquals("false", request.requestUrl?.queryParameter("include_archived"))
        assertEquals("false", request.requestUrl?.queryParameter("include_legacy"))
        assertEquals("Bearer token", request.getHeader("Authorization"))
    }
}
