package io.github.lukaszliniewicz.pandary.ui

import android.graphics.Bitmap
import android.graphics.Color
import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.assertIsNotEnabled
import androidx.compose.ui.test.junit4.v2.createComposeRule
import androidx.compose.ui.test.onNodeWithTag
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import androidx.compose.ui.test.performScrollTo
import androidx.compose.ui.test.performTextInput
import androidx.test.ext.junit.runners.AndroidJUnit4
import io.github.lukaszliniewicz.pandary.sync.CatalogueRequest
import io.github.lukaszliniewicz.pandary.sync.PandaryApiException
import io.github.lukaszliniewicz.pandary.sync.RequestAnswers
import io.github.lukaszliniewicz.pandary.sync.RequestChange
import io.github.lukaszliniewicz.pandary.sync.RequestPart
import io.github.lukaszliniewicz.pandary.sync.RequestPlan
import io.github.lukaszliniewicz.pandary.sync.RequestRecord
import io.github.lukaszliniewicz.pandary.sync.ReviewUiState
import io.github.lukaszliniewicz.pandary.ui.screens.RequestsState
import io.github.lukaszliniewicz.pandary.ui.screens.ReviewScreen
import io.github.lukaszliniewicz.pandary.ui.theme.PandaryTheme
import java.io.ByteArrayOutputStream
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith

@RunWith(AndroidJUnit4::class)
class RequestCardsTest {
    @get:Rule
    val compose = createComposeRule()

    private class FakeAnswers(var open: List<CatalogueRequest>) : RequestAnswers {
        val given = mutableListOf<String>()
        var outdated = false

        override suspend fun open() = open

        override suspend fun doIt(
            request: CatalogueRequest,
            picks: Map<Int, String>,
        ): CatalogueRequest {
            given += "do $picks"
            if (outdated) {
                open = listOf(request.copy(state = "waiting", version = 3, plan = null))
                throw PandaryApiException(409, "Moved", errorCode = "request_plan_outdated")
            }
            open = open - request
            return request.copy(
                state = "done",
                version = 3,
                record = request.record.copy(title = "Temperature sensor"),
                canUndo = true,
            )
        }

        override suspend fun undo(request: CatalogueRequest): CatalogueRequest {
            given += "undo ${request.version}"
            open = listOf(READY.copy(version = 4))
            return open.first()
        }

        override suspend fun sendBack(request: CatalogueRequest, words: String): CatalogueRequest {
            given += "back $words"
            open = listOf(request.copy(state = "waiting", plan = null, feedback = words))
            return open.first()
        }

        override suspend fun drop(request: CatalogueRequest) {
            given += "drop"
            open = open - request
        }

        override suspend fun thumbnail(photoId: String): ByteArray {
            val picture = Bitmap.createBitmap(300, 300, Bitmap.Config.ARGB_8888)
            picture.eraseColor(Color.HSVToColor(floatArrayOf(photoId.length * 47f % 360, .5f, .5f)))
            return ByteArrayOutputStream().also {
                picture.compress(Bitmap.CompressFormat.PNG, 100, it)
            }.toByteArray()
        }
    }

    private val scope = CoroutineScope(Dispatchers.Main.immediate + SupervisorJob())

    @After
    fun tearDown() = scope.cancel()

    private fun show(answers: FakeAnswers): RequestsState {
        val state = RequestsState(answers, scope)
        compose.runOnUiThread { state.load() }
        compose.setContent {
            PandaryTheme {
                ReviewScreen(
                    state = ReviewUiState(workspaceId = "workspace", loaded = true),
                    cachedEntries = emptyList(),
                    pendingNodeMutationIds = emptySet(),
                    onRefresh = state::load,
                    onReviewSplit = {},
                    requests = state,
                )
            }
        }
        return state
    }

    @Test
    fun asksOneQuestionThenDoesItAndTakesItBack() {
        val answers = FakeAnswers(listOf(READY, WAITING))
        show(answers)
        compose.onNodeWithText("Is this the pressure sensor?").assertIsDisplayed()
        compose.onNodeWithText("Is this the ESP32 board?").assertDoesNotExist()
        compose.onNodeWithText("Old weather station: Archived the record as worn out")
            .assertIsDisplayed()
        compose.waitForIdle()
        saveVisualEvidence("request-ready", compose.onNodeWithTag("review-screen"))
        // The chosen records are in sight, so that a wrong one is noticed.
        compose.onNodeWithText("“Temperature sensor” in Living room").assertIsDisplayed()
        compose.onNodeWithText("1 of 8, from Electronics 1").assertIsDisplayed()

        compose.onNodeWithText("Another one").performScrollTo().performClick()
        compose.onNodeWithText("BMP280 pressure sensor").assertIsDisplayed()
        compose.onNodeWithTag("request-do").performScrollTo().performClick()
        compose.onNodeWithText("“Temperature sensor” is done.").assertIsDisplayed()
        compose.onNodeWithTag("request-one").assertDoesNotExist()
        saveVisualEvidence("request-done", compose.onNodeWithTag("review-screen"))
        compose.onNodeWithText("Undo").performClick()
        compose.onNodeWithTag("request-one").assertIsDisplayed()
        compose.runOnIdle { assertEquals(listOf("do {1=bmp280}", "undo 3"), answers.given) }
    }

    @Test
    fun sendsItBackWithWords() {
        val answers = FakeAnswers(listOf(READY))
        show(answers)
        compose.onNodeWithText("Not like this").performScrollTo().performClick()
        compose.onNodeWithText("Send back").performScrollTo().assertIsNotEnabled()
        compose.onNodeWithTag("request-words").performTextInput("The smaller one.")
        saveVisualEvidence("request-back", compose.onNodeWithTag("review-screen"))
        compose.onNodeWithText("Send back").performScrollTo().performClick()
        compose.onNodeWithTag("requests-waiting").performClick()
        compose.onNodeWithText("The smaller one.").assertIsDisplayed()
        compose.runOnIdle { assertEquals(listOf("back The smaller one."), answers.given) }
    }

    @Test
    fun saysWhenThePlanIsTooOld() {
        val answers = FakeAnswers(listOf(READY)).apply { outdated = true }
        show(answers)
        compose.onNodeWithTag("request-do").performScrollTo().performClick()
        compose.onNodeWithText("so nothing was done", substring = true).assertIsDisplayed()
        compose.onNodeWithText("1 request waits for your assistant").assertIsDisplayed()
    }

    private companion object {
        val READY = CatalogueRequest(
            id = "one",
            state = "ready",
            version = 2,
            record = RequestRecord("sensor"),
            photoIds = listOf("front"),
            words = "A temp sensor using an ESP32 board, a DHT sensor and a pressure sensor. " +
                "Please find where they were, take them out and put it in the living room.",
            plan = RequestPlan(
                summary = "Your temperature sensor goes in the living room, made of two boards " +
                    "from Electronics 1.",
                name = "Temperature sensor",
                place = "Living room",
                parts = listOf(
                    RequestPart(
                        said = "ESP32 board",
                        record = RequestRecord(
                            "esp32",
                            "ESP32 development board",
                            photoId = "esp32-photo",
                            place = "Electronics 1",
                            quantity = 8,
                        ),
                    ),
                    RequestPart(
                        said = "pressure sensor",
                        sure = false,
                        record = RequestRecord(
                            "bmp180",
                            "BMP180 pressure sensor",
                            code = "14",
                            photoId = "bmp",
                            place = "Electronics 1",
                        ),
                        others = listOf(
                            RequestRecord(
                                "bmp280",
                                "BMP280 pressure sensor",
                                photoId = "another",
                                place = "Electronics 1",
                            ),
                        ),
                    ),
                ),
                also = listOf(
                    RequestChange(
                        RequestRecord("station", "Old weather station"),
                        "Archived the record as worn out",
                    ),
                ),
            ),
        )
        val WAITING = READY.copy(id = "two", state = "waiting", plan = null, words = "")
            .copy(arriving = true)
    }
}
