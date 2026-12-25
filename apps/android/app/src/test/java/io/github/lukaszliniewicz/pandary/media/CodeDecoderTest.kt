package io.github.lukaszliniewicz.pandary.media

import com.google.zxing.BarcodeFormat
import com.google.zxing.MultiFormatWriter
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

class CodeDecoderTest {
    private val label = "P1:01H8XGJWBWBAQ4ZZZZZZZZZZZZ"
    private val isbn = "9780141036144"

    @Test
    fun readsALabelWithOrWithoutBarcodes() {
        val frame = frame(label, BarcodeFormat.QR_CODE, 240, 240)
        assertEquals(label, CodeDecoder(barcodes = false).decode(frame))
        assertEquals(label, CodeDecoder(barcodes = true).decode(frame))
    }

    @Test
    fun readsABarcodeHeldEitherWay() {
        val decoder = CodeDecoder(barcodes = true)
        val frame = frame(isbn, BarcodeFormat.EAN_13, 400, 120)
        assertEquals(isbn, decoder.decode(frame))
        // How the camera sees it when both the phone and the book are upright.
        assertEquals(isbn, decoder.decode(frame.turned()))
        assertEquals(isbn, decoder.decode(frame.turned().turned()))
        // Buffers are reused between frames of different sizes.
        assertEquals(label, decoder.decode(frame(label, BarcodeFormat.QR_CODE, 200, 200)))
        assertEquals(isbn, decoder.decode(frame.turned()))
    }

    @Test
    fun ignoresBarcodesUnlessAskedAndEmptyFrames() {
        val frame = frame(isbn, BarcodeFormat.EAN_13, 400, 120)
        assertNull(CodeDecoder(barcodes = false).decode(frame))
        assertNull(CodeDecoder(barcodes = true).decode(Frame(ByteArray(40_000) { -1 }, 200, 200)))
    }

    private class Frame(val bytes: ByteArray, val width: Int, val height: Int) {
        fun turned() = Frame(
            ByteArray(bytes.size) { index ->
                val x = index % height
                val y = index / height
                bytes[(height - 1 - x) * width + y]
            },
            height,
            width,
        )
    }

    private fun CodeDecoder.decode(frame: Frame) = decode(frame.bytes, frame.width, frame.height)

    /** The code in the middle of a white frame, as brightness values. */
    private fun frame(text: String, format: BarcodeFormat, width: Int, height: Int): Frame {
        val margin = 40
        val code = MultiFormatWriter().encode(text, format, width, height)
        val fullWidth = code.width + 2 * margin
        val fullHeight = code.height + 2 * margin
        val bytes = ByteArray(fullWidth * fullHeight) { index ->
            val x = index % fullWidth - margin
            val y = index / fullWidth - margin
            val dark = x in 0 until code.width && y in 0 until code.height && code[x, y]
            if (dark) 20 else 235.toByte()
        }
        return Frame(bytes, fullWidth, fullHeight)
    }
}
