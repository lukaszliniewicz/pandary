package io.github.lukaszliniewicz.pandary.media

import android.graphics.BitmapFactory
import android.os.SystemClock
import androidx.compose.runtime.Composable
import androidx.compose.runtime.key
import androidx.compose.runtime.produceState
import androidx.compose.runtime.staticCompositionLocalOf
import androidx.compose.ui.graphics.ImageBitmap
import androidx.compose.ui.graphics.asImageBitmap
import io.github.lukaszliniewicz.pandary.sync.PandaryApiException
import java.util.concurrent.ConcurrentHashMap
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.sync.Semaphore
import kotlinx.coroutines.sync.withPermit
import kotlinx.coroutines.withContext

/** Which copy of a photo to ask the server for. */
internal enum class ServerPhotoSize(val variant: String, val shortSide: Int) {
    Tile("thumbnail", 240),
    Page("preview", 1_000),
}

/** Decodes no more than it takes for the shorter side to have about [shortSide] pixels. */
internal fun smallPicture(
    bytes: ByteArray,
    shortSide: Int = ServerPhotoSize.Tile.shortSide,
): ImageBitmap? {
    val size = BitmapFactory.Options().apply { inJustDecodeBounds = true }
    BitmapFactory.decodeByteArray(bytes, 0, bytes.size, size)
    var sample = 1
    while (minOf(size.outWidth, size.outHeight) / (sample * 2) >= shortSide) sample *= 2
    val options = BitmapFactory.Options().apply { inSampleSize = sample }
    return BitmapFactory.decodeByteArray(bytes, 0, bytes.size, options)?.asImageBitmap()
}

/**
 * Photos this phone has no file of, because they were taken somewhere else. They are fetched
 * while somebody looks at them and kept in memory only, so that nothing stays behind after a
 * sign-out or a deletion.
 */
internal class ServerPhotos(
    private val now: () -> Long = SystemClock::elapsedRealtime,
    private val decode: (ByteArray, Int) -> ImageBitmap? = ::smallPicture,
    private val fetch: suspend (mediaId: String, variant: String) -> ByteArray,
) {
    private val pictures = BoundedLruCache<String, ImageBitmap>(
        maxEntries = 300,
        maxWeight = 24 * 1024 * 1024,
        weightOf = { it.width * it.height * 4 },
    )
    private val refused = ConcurrentHashMap.newKeySet<String>()
    private val lines = Semaphore(permits = 4)

    @Volatile
    private var quietUntil = 0L

    fun seen(mediaId: String, size: ServerPhotoSize): ImageBitmap? =
        pictures.get(key(mediaId, size))

    /** The picture, waiting for as long as it takes to reach the server. Null: there is none. */
    suspend fun await(mediaId: String, size: ServerPhotoSize): ImageBitmap? {
        while (key(mediaId, size) !in refused) {
            picture(mediaId, size)?.let { return it }
            if (key(mediaId, size) !in refused) delay(QUIET_MILLIS)
        }
        return null
    }

    suspend fun picture(mediaId: String, size: ServerPhotoSize): ImageBitmap? = lines.withPermit {
        seen(mediaId, size)?.let { return it }
        if (now() < quietUntil) return null
        try {
            val picture = withContext(Dispatchers.Default) {
                decode(fetch(mediaId, size.variant), size.shortSide)
            }
            if (picture == null) refused += key(mediaId, size)
            picture?.also { pictures.put(key(mediaId, size), it) }
        } catch (error: CancellationException) {
            throw error
        } catch (error: PandaryApiException) {
            // One photo that the server doesn't have says nothing about the others.
            when (error.statusCode) {
                401, 429 -> quietUntil = now() + QUIET_MILLIS
                in 400..499 -> refused += key(mediaId, size)
            }
            null
        } catch (_: Exception) {
            // Away from home every row of a long list would try, and wait, by itself.
            quietUntil = now() + QUIET_MILLIS
            null
        }
    }

    private fun key(mediaId: String, size: ServerPhotoSize) = "${size.variant}/$mediaId"

    private companion object {
        const val QUIET_MILLIS = 20_000L
    }
}

/** Null while nobody is signed in. */
internal val LocalServerPhotos = staticCompositionLocalOf<ServerPhotos?> { null }

@Composable
internal fun rememberServerPhoto(mediaId: String?, size: ServerPhotoSize): ImageBitmap? {
    val photos = LocalServerPhotos.current
    if (mediaId == null || photos == null) return null
    // Without the key a new record would show the photo of the one before until its own arrives.
    return key(photos, mediaId, size) {
        produceState(photos.seen(mediaId, size)) {
            if (value == null) value = photos.await(mediaId, size)
        }.value
    }
}
