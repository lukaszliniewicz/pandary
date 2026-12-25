package io.github.lukaszliniewicz.pandary.sync

import io.github.lukaszliniewicz.pandary.ui.screens.afterTurns
import io.github.lukaszliniewicz.pandary.ui.screens.named
import io.github.lukaszliniewicz.pandary.ui.screens.whereFrom
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.runBlocking
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertThrows
import org.junit.Test

class RequestRepositoryTest {
    private val server = MockWebServer()
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Default)

    @After
    fun tearDown() {
        scope.cancel()
        server.shutdown()
    }

    @Test
    fun readsAPlanAndAnswersAtItsVersion() = runBlocking {
        val requests = repository()
        server.enqueue(MockResponse().setBody("""{"items":[$READY]}"""))
        val ready = requests.open().single()
        val part = checkNotNull(ready.plan).parts.single()
        assertEquals("BMP180, #14", part.record.named())
        assertEquals("BMP280", part.afterTurns(1).named())
        assertEquals("BMP180, #14", part.afterTurns(2).named())
        assertEquals(listOf(null, "Printer"), ready.plan.also.map { it.record?.title })

        repeat(3) { server.enqueue(MockResponse().setBody(READY)) }
        requests.doIt(ready, mapOf(0 to "bmp280"))
        requests.undo(ready)
        requests.sendBack(ready, "The smaller one.")
        server.enqueue(MockResponse().setResponseCode(204))
        requests.drop(ready)
        assertEquals(
            listOf(
                "GET /api/v1/requests ",
                """POST /api/v1/requests/one/do {"expected_version":4,"picks":{"0":"bmp280"}}""",
                """POST /api/v1/requests/one/undo {"expected_version":4}""",
                """POST /api/v1/requests/one/return """ +
                    """{"expected_version":4,"words":"The smaller one."}""",
                "DELETE /api/v1/requests/one?expected_version=4 ",
            ),
            List(5) { server.takeRequest() }.map {
                "${it.method} ${it.path} ${it.body.readUtf8()}"
            },
        )
    }

    @Test
    fun tellsAnOldPlanFromOtherConflicts() {
        val requests = repository()
        server.enqueue(MockResponse().setBody("""{"items":[$READY]}"""))
        val ready = runBlocking { requests.open().single() }
        server.enqueue(
            MockResponse().setResponseCode(409).setBody(
                """{"detail":{"code":"request_plan_outdated","message":"Moved"}}""",
            ),
        )
        val error = assertThrows(PandaryApiException::class.java) {
            runBlocking { requests.doIt(ready, emptyMap()) }
        }
        assertEquals("request_plan_outdated", error.errorCode)
    }

    @Test
    fun saysWhereAPartComesFrom() {
        val lot = RequestRecord("esp", "ESP32", place = "Electronics 1", quantity = 8)
        assertEquals("1 of 8, from Electronics 1", whereFrom(1, lot))
        assertEquals("all 8, from Electronics 1", whereFrom(8, lot))
        assertEquals("loose", whereFrom(1, RequestRecord("dht")))
        assertEquals("Untitled record", RequestRecord("dht").named())
    }

    private fun repository(): RequestRepository {
        val store = object : MobileSessionStore {
            override fun load() = SESSION
            override fun save(value: StoredServerSession) = Unit
            override fun clear() = Unit
        }
        val sessions = MobileSessionManager(
            store,
            scope,
            apiFactory = { error("The session is still good") },
        )
        return RequestRepository(
            SignedInServer(sessions) {
                PandaryPrinterApi(server.url("/").toString(), it.accessToken)
            },
        )
    }

    private companion object {
        val SESSION = StoredServerSession(
            serverUrl = "https://pandary.invalid",
            accessToken = "fresh",
            expiresAt = System.currentTimeMillis() + 3_600_000,
            accountEmail = "owner@example.test",
            workspaceName = "Home",
            accountId = "account",
            workspaceId = "workspace",
            refreshToken = "refresh",
            refreshExpiresAt = System.currentTimeMillis() + 3_600_000,
            role = "owner",
        )
        const val READY = """{"id":"one","state":"ready","version":4,
            "record":{"id":"sensor","title":null},"photo_ids":["front"],"words":"A sensor.",
            "plan":{"summary":"Your sensor.","name":"Sensor","place":"Living room","parts":[
              {"said":"pressure sensor","sure":false,"count":1,
               "record":{"id":"bmp180","title":"BMP180","code":"14"},
               "others":[{"id":"bmp280","title":"BMP280"}]}],
              "also":[{"record":null,"what":"New box “Spares”"},{"record":{"id":"p","title":"Printer","code":null,"photo_id":null,"place":null,"quantity":null},"what":"Moved to “Attic”"}]},
            "can_undo":false}"""
    }
}
