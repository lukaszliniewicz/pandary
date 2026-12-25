package io.github.lukaszliniewicz.pandary.sync

import io.github.lukaszliniewicz.pandary.ui.screens.shareHeading
import io.github.lukaszliniewicz.pandary.ui.screens.shareRequest
import io.github.lukaszliniewicz.pandary.ui.screens.shareText
import io.github.lukaszliniewicz.pandary.ui.screens.suggestedTicks
import java.time.Instant
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.runBlocking
import okhttp3.mockwebserver.Dispatcher
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import okhttp3.mockwebserver.RecordedRequest
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertThrows
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test

class ShareRepositoryTest {
    private val server = MockWebServer()
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Default)
    private val seen = mutableListOf<String>()
    private var stopAnswer = 204

    @Before
    fun setUp() {
        server.dispatcher = object : Dispatcher() {
            override fun dispatch(request: RecordedRequest): MockResponse {
                val line = "${request.method} ${request.path}"
                synchronized(seen) { seen += line }
                return when {
                    request.getHeader("Authorization") != "Bearer fresh" ->
                        MockResponse().setResponseCode(401).setBody("{}")

                    line == "GET /api/v1/nodes/drill/share-options" ->
                        MockResponse().setBody(OPTIONS)

                    line == "GET /api/v1/share-links?node_id=drill" ->
                        MockResponse().setBody("""{"items":[$LINK]}""")

                    line == "POST /api/v1/nodes/drill/share-links" -> {
                        synchronized(seen) { seen += request.body.readUtf8() }
                        MockResponse().setResponseCode(201)
                            .setBody(
                                """{"link":$LINK,"url":"https://home.example/shared#secret"}""",
                            )
                    }

                    line == "GET /api/v1/media/assets/front?variant=thumbnail" ->
                        MockResponse().setBody("picture")

                    else -> MockResponse().setResponseCode(stopAnswer)
                }
            }
        }
        server.start()
    }

    @After
    fun tearDown() {
        scope.cancel()
        server.shutdown()
    }

    @Test
    fun readsMakesAndStopsWithARefreshedSession() = runBlocking {
        val sharing = repository("stale")
        val (options, links) = sharing.read("drill")
        assertEquals(
            listOf("description", "photo:front", "property:brand"),
            suggestedTicks(options),
        )
        assertEquals(1, links.single().openedCount)

        assertEquals("Share “Drill”", shareHeading(options))
        assertEquals("Share “Unnamed (Item)”", shareHeading(options.copy(title = null)))

        val ticks = suggestedTicks(options) + "property:purchase_price" + "photo:gone"
        val created = sharing.create("drill", shareRequest(options, ticks, days = 30))
        assertEquals("https://home.example/shared#secret", created.url)
        assertTrue(
            """{"description":true,"book":false,"photo_ids":["front"],""" +
                """"property_keys":["brand","purchase_price"],"days":30}""" in seen,
        )

        assertEquals("picture", sharing.thumbnail("front").decodeToString())

        sharing.stop("link")
        stopAnswer = 404
        sharing.stop("link")
        stopAnswer = 403
        assertThrows(PandaryApiException::class.java) { runBlocking { sharing.stop("link") } }
        Unit
    }

    @Test
    fun saysToSignInFirst() {
        val error = assertThrows(IllegalStateException::class.java) {
            runBlocking { repository(null).read("drill") }
        }
        assertEquals("Sign in first.", error.message)
    }

    @Test
    fun wordsValuesAsTheyAreShared() {
        val property = ShareProperty("brand", "Brand", "text", "2024-05-12", suggested = true)
        assertEquals("2024-05-12", shareText(property))
        assertTrue("2024" in shareText(property.copy(valueType = "date")))
        assertTrue(shareText(property.copy(valueType = "date")) != "2024-05-12")
        assertEquals("Le Guin, Gollancz", shareText(ShareBook(null, listOf("Le Guin"), "Gollancz")))
        assertEquals("Its details", shareText(ShareBook()))
    }

    private fun repository(accessToken: String?): ShareRepository {
        val store = object : MobileSessionStore {
            private var value = accessToken?.let(::session)
            override fun load() = value
            override fun save(value: StoredServerSession) {
                this.value = value
            }
            override fun clear() {
                value = null
            }
        }
        val authentication = object : MobileAuthenticationApi {
            override suspend fun refresh(request: MobileRefreshRequest) = MobileAuthResponse(
                account = RemoteAccount("account", "owner@example.test", "Owner", false),
                workspace = RemoteWorkspace("workspace", "Home", "home"),
                expiresAt = Instant.now().plusSeconds(300).toString(),
                refreshExpiresAt = Instant.now().plusSeconds(3_600).toString(),
                role = "owner",
                accessToken = "fresh",
                refreshToken = "next",
                tokenType = "bearer",
            )
        }
        val sessions = MobileSessionManager(store, scope, apiFactory = { authentication })
        return ShareRepository(
            SignedInServer(sessions) {
                PandaryPrinterApi(server.url("/").toString(), it.accessToken)
            },
        )
    }

    private fun session(accessToken: String) = StoredServerSession(
        serverUrl = "https://pandary.invalid",
        accessToken = accessToken,
        expiresAt = System.currentTimeMillis() + 60_000,
        accountEmail = "owner@example.test",
        workspaceName = "Home",
        accountId = "account",
        workspaceId = "workspace",
        refreshToken = "refresh",
        refreshExpiresAt = System.currentTimeMillis() + 60_000,
        role = "owner",
    )

    private companion object {
        const val LINK = """{"id":"link","node_id":"drill","title":"Drill",""" +
            """"expires_at":"2027-01-10T12:00:00Z","opened_count":1}"""
        const val OPTIONS = """{"title":"Drill","kind":"Item","description":"With batteries.",
            "book":null,"photos":[{"id":"front","suggested":true},{"id":"receipt","suggested":false}],
            "properties":[
              {"key":"brand","display_name":"Brand","value_type":"text","text":"Bosch","suggested":true},
              {"key":"purchase_price","display_name":"Purchase price","value_type":"json",
               "text":"249.99 PLN","suggested":false}]}"""
    }
}
