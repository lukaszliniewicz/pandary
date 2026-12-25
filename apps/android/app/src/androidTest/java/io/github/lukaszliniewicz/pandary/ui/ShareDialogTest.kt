package io.github.lukaszliniewicz.pandary.ui

import android.graphics.Bitmap
import android.graphics.Color
import androidx.compose.runtime.MutableState
import androidx.compose.runtime.key
import androidx.compose.runtime.mutableStateOf
import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.assertIsOff
import androidx.compose.ui.test.assertIsOn
import androidx.compose.ui.test.isDialog
import androidx.compose.ui.test.junit4.v2.createComposeRule
import androidx.compose.ui.test.onNodeWithTag
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import androidx.compose.ui.test.performScrollTo
import androidx.test.ext.junit.runners.AndroidJUnit4
import io.github.lukaszliniewicz.pandary.sync.CreatedShareLink
import io.github.lukaszliniewicz.pandary.sync.RecordSharing
import io.github.lukaszliniewicz.pandary.sync.ShareLink
import io.github.lukaszliniewicz.pandary.sync.ShareLinkRequest
import io.github.lukaszliniewicz.pandary.sync.ShareOptions
import io.github.lukaszliniewicz.pandary.sync.SharePhoto
import io.github.lukaszliniewicz.pandary.sync.ShareProperty
import io.github.lukaszliniewicz.pandary.ui.screens.ShareDialog
import io.github.lukaszliniewicz.pandary.ui.screens.ShareState
import io.github.lukaszliniewicz.pandary.ui.theme.PandaryTheme
import java.io.ByteArrayOutputStream
import java.io.IOException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith

@RunWith(AndroidJUnit4::class)
class ShareDialogTest {
    @get:Rule
    val compose = createComposeRule()

    private class FakeSharing(val links: MutableList<ShareLink> = mutableListOf()) :
        RecordSharing {
        var failures = 0
        var answerLost = false
        val requests = mutableListOf<ShareLinkRequest>()

        override suspend fun read(nodeId: String): Pair<ShareOptions, List<ShareLink>> {
            if (failures-- > 0) throw IOException("No connection")
            return ShareOptions(
                title = "Cordless drill",
                description = "Two batteries, the charger and the original case.",
                photos = listOf(SharePhoto("front", true), SharePhoto("receipt", false)),
                properties = listOf(
                    ShareProperty("brand", "Brand", "text", "Bosch", true),
                    ShareProperty("purchase_price", "Purchase price", "json", "249.99 PLN", false),
                ),
            ) to links.toList()
        }

        override suspend fun create(nodeId: String, request: ShareLinkRequest): CreatedShareLink {
            requests += request
            val link = ShareLink("new", "2099-12-31T12:00:00Z")
            links += link
            if (answerLost) throw IOException("No answer")
            return CreatedShareLink(link, URL)
        }

        override suspend fun stop(linkId: String) {
            links.removeAll { it.id == linkId }
        }

        override suspend fun thumbnail(photoId: String): ByteArray {
            if (photoId == "receipt") throw IOException("No picture")
            val picture = Bitmap.createBitmap(600, 400, Bitmap.Config.ARGB_8888)
            picture.eraseColor(Color.rgb(56, 97, 140))
            return ByteArrayOutputStream().also {
                picture.compress(Bitmap.CompressFormat.PNG, 100, it)
            }.toByteArray()
        }
    }

    private val sent = mutableListOf<String>()
    private val scope = CoroutineScope(Dispatchers.Main.immediate + SupervisorJob())

    @After
    fun tearDown() = scope.cancel()

    /** The dialog as the app keeps it: the state stays while the screen is drawn anew. */
    private fun show(sharing: RecordSharing): MutableState<Int> {
        val turned = mutableStateOf(0)
        val state = ShareState("drill", emptyList(), sharing, scope)
        compose.runOnUiThread { state.load() }
        compose.setContent {
            PandaryTheme {
                key(turned.value) { ShareDialog(state, onDismiss = {}) { sent += it } }
            }
        }
        return turned
    }

    @Test
    fun sharesOnlyWhatIsTickedAndHandsTheLinkOverOnce() {
        val sharing = FakeSharing()
        val turned = show(sharing)
        compose.onNodeWithTag("share-photo-1").assertIsOn()
        compose.onNodeWithTag("share-photo-2").assertIsOff()
        compose.onNodeWithTag("share-description").assertIsOn()
        saveVisualEvidence("share-choices", compose.onNode(isDialog()))
        compose.onNodeWithTag("share-property:purchase_price").performScrollTo().assertIsOff()
        compose.onNodeWithTag("share-property:brand").performScrollTo().performClick()
        compose.onNodeWithText("1 month").performScrollTo().performClick()
        saveVisualEvidence("share-choices-end", compose.onNode(isDialog()))
        compose.onNodeWithTag("share-create").performClick()

        compose.onNodeWithTag("share-url").assertIsDisplayed()
        saveVisualEvidence("share-link", compose.onNode(isDialog()))
        // Turning the phone keeps the link and does not send it again.
        compose.runOnIdle { turned.value += 1 }
        compose.onNodeWithTag("share-url").assertIsDisplayed()
        compose.runOnIdle { assertEquals(listOf(URL), sent) }
        compose.onNodeWithTag("share-send").performClick()
        compose.runOnIdle {
            assertEquals(
                listOf(ShareLinkRequest(true, false, listOf("front"), emptyList(), 30)),
                sharing.requests,
            )
            assertEquals(listOf(URL, URL), sent)
        }
    }

    @Test
    fun showsALinkWhoseAnswerWasLost() {
        show(FakeSharing().apply { answerLost = true })
        compose.onNodeWithText("Not opened yet").assertDoesNotExist()
        compose.onNodeWithTag("share-create").performClick()
        compose.onNodeWithTag("share-problem").performScrollTo().assertIsDisplayed()
        compose.onNodeWithText("Not opened yet").performScrollTo().assertIsDisplayed()
    }

    @Test
    fun stopsALinkOnlyWhenConfirmed() {
        val sharing = FakeSharing(mutableListOf(ShareLink("old", "2099-12-31T12:00:00Z", 3)))
        show(sharing)
        compose.onNodeWithText("Opened 3 times").assertIsDisplayed()
        compose.onNodeWithTag("share-stop").performClick()
        saveVisualEvidence("share-stop", compose.onNode(isDialog()))
        compose.onNodeWithTag("share-stop").performClick()
        compose.onNodeWithTag("share-stop-confirm").assertDoesNotExist()
        compose.runOnIdle { assertEquals(1, sharing.links.size) }
        compose.onNodeWithTag("share-stop").performClick()
        compose.onNodeWithTag("share-stop-confirm").performClick()
        compose.onNodeWithTag("share-stop").assertDoesNotExist()
        compose.runOnIdle { assertTrue(sharing.links.isEmpty()) }
    }

    @Test
    fun saysWhyItCannotShareAndTriesAgain() {
        show(FakeSharing().apply { failures = 1 })
        compose.onNodeWithText("No connection").assertIsDisplayed()
        compose.onNodeWithTag("share-create").assertDoesNotExist()
        compose.onNodeWithText("Try again").performClick()
        compose.onNodeWithTag("share-create").assertIsDisplayed()
    }

    private companion object {
        const val URL = "https://home.example/shared#SSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSSS"
    }
}
