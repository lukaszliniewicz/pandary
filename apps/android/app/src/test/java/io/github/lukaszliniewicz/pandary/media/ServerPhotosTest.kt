package io.github.lukaszliniewicz.pandary.media

import androidx.compose.ui.graphics.ImageBitmap
import io.github.lukaszliniewicz.pandary.sync.PandaryApiException
import java.io.IOException
import java.lang.reflect.Proxy
import kotlinx.coroutines.runBlocking
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Test

class ServerPhotosTest {
    private val asked = mutableListOf<String>()
    private var reachable = true
    private var clock = 0L
    private val photos = ServerPhotos(now = { clock }, decode = { _, _ -> picture() }) { id, size ->
        asked += "$id $size"
        if (id == "gone") throw PandaryApiException(404, "Media not found")
        if (reachable) ByteArray(1) else throw IOException("no way to the server")
    }

    @Test
    fun aPhotoIsFetchedOnceInEachSize() = runBlocking {
        repeat(2) { assertNotNull(photos.picture("lamp", ServerPhotoSize.Tile)) }
        assertNotNull(photos.picture("lamp", ServerPhotoSize.Page))

        assertEquals(listOf("lamp thumbnail", "lamp preview"), asked)
    }

    @Test
    fun anUnreachableServerIsLeftAloneForAWhile() = runBlocking {
        reachable = false
        assertNull(photos.picture("lamp", ServerPhotoSize.Tile))
        assertNull(photos.picture("tent", ServerPhotoSize.Tile))
        assertEquals(listOf("lamp thumbnail"), asked)

        reachable = true
        clock += 20_000
        assertNotNull(photos.picture("tent", ServerPhotoSize.Tile))
    }

    @Test
    fun aPhotoThatTheServerDoesNotHaveIsAskedForOnceAndSilencesNoOther() = runBlocking {
        repeat(2) { assertNull(photos.await("gone", ServerPhotoSize.Tile)) }
        assertNotNull(photos.await("lamp", ServerPhotoSize.Tile))

        assertEquals(listOf("gone thumbnail", "lamp thumbnail"), asked)
    }

    private fun picture() = Proxy.newProxyInstance(
        javaClass.classLoader,
        arrayOf(ImageBitmap::class.java),
    ) { _, method, _ -> if (method.returnType == Int::class.java) 10 else null } as ImageBitmap
}
