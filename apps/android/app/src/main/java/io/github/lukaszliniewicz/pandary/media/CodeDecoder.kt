package io.github.lukaszliniewicz.pandary.media

import com.google.zxing.Binarizer
import com.google.zxing.BinaryBitmap
import com.google.zxing.DecodeHintType
import com.google.zxing.PlanarYUVLuminanceSource
import com.google.zxing.Reader
import com.google.zxing.ReaderException
import com.google.zxing.common.GlobalHistogramBinarizer
import com.google.zxing.common.HybridBinarizer
import com.google.zxing.oned.EAN13Reader
import com.google.zxing.qrcode.QRCodeReader

/**
 * Reads one code from a frame's brightness values: a QR code at any angle or, with [barcodes],
 * the EAN-13 barcode of a book. Not thread-safe; it reuses its buffers between frames.
 */
internal class CodeDecoder(private val barcodes: Boolean) {
    private val qr = QRCodeReader()
    private val ean = EAN13Reader()
    private var turned = ByteArray(0)

    fun decode(luminance: ByteArray, width: Int, height: Int): String? {
        val frame = source(luminance, width, height)
        read(qr, HybridBinarizer(frame), emptyMap())?.let { return it }
        if (!barcodes) return null
        read(ean, GlobalHistogramBinarizer(frame), MORE_ROWS)?.let { return it }
        // Camera frames are sideways when the phone is upright, and the barcode reader only
        // looks along rows.
        turn(luminance, width, height)
        return read(ean, GlobalHistogramBinarizer(source(turned, height, width)), MORE_ROWS)
    }

    private fun read(reader: Reader, bits: Binarizer, hints: Map<DecodeHintType, Any>): String? =
        try {
            reader.decode(BinaryBitmap(bits), hints).text?.takeIf(String::isNotEmpty)
        } catch (_: ReaderException) {
            null
        } finally {
            reader.reset()
        }

    private fun turn(luminance: ByteArray, width: Int, height: Int) {
        val size = width * height
        if (turned.size != size) turned = ByteArray(size)
        for (y in 0 until height) {
            for (x in 0 until width) {
                turned[x * height + (height - 1 - y)] = luminance[y * width + x]
            }
        }
    }

    private fun source(luminance: ByteArray, width: Int, height: Int) =
        PlanarYUVLuminanceSource(luminance, width, height, 0, 0, width, height, false)

    private companion object {
        val MORE_ROWS = mapOf(DecodeHintType.TRY_HARDER to true)
    }
}
