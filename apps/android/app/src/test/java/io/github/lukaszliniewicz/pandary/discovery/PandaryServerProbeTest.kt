package io.github.lukaszliniewicz.pandary.discovery

import java.util.UUID
import java.util.concurrent.TimeUnit
import kotlinx.coroutines.runBlocking
import okhttp3.OkHttpClient
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertThrows
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test

class PandaryServerProbeTest {
    private lateinit var server: MockWebServer
    private val instanceId = UUID.fromString("018f159f-7ce2-7dc1-b15e-4c4f96a20613").toString()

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
    fun verifiesMetadataAndReadinessWithoutCredentials() = runBlocking {
        enqueueValidServer()

        val metadata = PandaryServerProbe().probe(server.url("/").toString(), instanceId)

        assertEquals(instanceId, metadata.instanceId)
        val metaRequest = server.takeRequest()
        val readyRequest = server.takeRequest()
        assertEquals("/api/v1/meta", metaRequest.path)
        assertEquals("/api/v1/ready", readyRequest.path)
        assertNull(metaRequest.getHeader("Authorization"))
        assertNull(readyRequest.getHeader("Authorization"))
    }

    @Test
    fun rejectsIdentityChangeBeforeSendingCredentials() {
        server.enqueue(jsonResponse(metadataJson(UUID.randomUUID().toString())))

        val error = assertThrows(IllegalArgumentException::class.java) {
            runBlocking { PandaryServerProbe().probe(server.url("/").toString(), instanceId) }
        }

        assertTrue(error.message.orEmpty().contains("identity changed"))
        assertEquals(1, server.requestCount)
    }

    @Test
    fun refusesRedirectsAndOversizedBodies() {
        server.enqueue(
            MockResponse()
                .setResponseCode(302)
                .addHeader("Location", server.url("/elsewhere")),
        )
        assertThrows(Exception::class.java) {
            runBlocking { PandaryServerProbe().probe(server.url("/").toString()) }
        }
        assertEquals(1, server.requestCount)

        server.enqueue(jsonResponse("x".repeat(32 * 1024 + 1)))
        assertThrows(Exception::class.java) {
            runBlocking { PandaryServerProbe().probe(server.url("/").toString()) }
        }
    }

    @Test
    fun timeoutIsBoundedByTheInjectedClient() {
        server.enqueue(
            MockResponse()
                .setHeadersDelay(2, TimeUnit.SECONDS)
                .setBody(metadataJson(instanceId)),
        )
        val client = OkHttpClient.Builder()
            .callTimeout(100, TimeUnit.MILLISECONDS)
            .followRedirects(false)
            .retryOnConnectionFailure(false)
            .build()

        assertThrows(Exception::class.java) {
            runBlocking { PandaryServerProbe(client).probe(server.url("/").toString()) }
        }
    }

    private fun enqueueValidServer() {
        server.enqueue(jsonResponse(metadataJson(instanceId)))
        server.enqueue(jsonResponse("""{"status":"ready"}"""))
    }

    private fun jsonResponse(body: String) = MockResponse()
        .setResponseCode(200)
        .addHeader("Content-Type", "application/json")
        .setBody(body)

    private fun metadataJson(id: String) = """
        {
          "name": "Pandary",
          "service": "pandary-api",
          "version": "0.1.0",
          "descriptor": "A directory for physical things",
          "api_version": "v1",
          "python_target": "3.14",
          "instance_id": "$id",
          "discovery_protocol": 2
        }
    """.trimIndent()
}
