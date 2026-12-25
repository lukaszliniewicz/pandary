package io.github.lukaszliniewicz.pandary.media

import androidx.compose.material3.Text
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.compose.ui.graphics.ImageBitmap
import androidx.compose.ui.test.ExperimentalTestApi
import androidx.compose.ui.test.hasText
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.onNodeWithText
import androidx.test.ext.junit.runners.AndroidJUnit4
import kotlinx.coroutines.CompletableDeferred
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith

@OptIn(ExperimentalTestApi::class)
@RunWith(AndroidJUnit4::class)
class ServerPhotoOnScreenTest {
    @get:Rule
    val compose = createComposeRule()

    @Test
    fun theNextRecordNeverShowsThePhotoOfTheOneBefore() {
        val slow = CompletableDeferred<Unit>()
        val photos = ServerPhotos(decode = { _, _ -> ImageBitmap(1, 1) }) { id, _ ->
            if (id == "tent") slow.await()
            ByteArray(1)
        }
        var shown by mutableStateOf("lamp")
        compose.setContent {
            CompositionLocalProvider(LocalServerPhotos provides photos) {
                if (rememberServerPhoto(shown, ServerPhotoSize.Page) !=
                    null
                ) {
                    Text("Photo of $shown")
                }
            }
        }
        compose.waitUntilAtLeastOneExists(hasText("Photo of lamp"))

        shown = "tent"
        compose.waitForIdle()
        compose.onNodeWithText("Photo of tent").assertDoesNotExist()

        slow.complete(Unit)
        compose.waitUntilAtLeastOneExists(hasText("Photo of tent"))
    }
}
