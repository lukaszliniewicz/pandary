package io.github.lukaszliniewicz.pandary.printing.driver

import io.github.lukaszliniewicz.pandary.text.t
import java.io.ByteArrayOutputStream

class V5gPrinterDriver : PrinterDriver {
    override val key = "v5g"
    override val version = "1"

    override suspend fun print(
        channel: PrinterChannel,
        request: PrinterDriverRequest,
    ): PrinterDriverResult {
        require(request.model.driverKey == key) { "The selected model does not use V5G." }
        require(request.copies in 1..100) { "Copy count must be between 1 and 100." }
        val density = (request.density ?: DEFAULT_DENSITY).coerceIn(1, 150)
        try {
            channel.write(V5gCodec.connectQuery())
            channel.write(V5gCodec.temperatureQuery())
            channel.beginPrintData()
            repeat(request.copies) {
                channel.write(
                    V5gCodec.buildJob(
                        raster = request.raster,
                        headWidthDots = request.model.geometry.headWidthDots,
                        leftOffsetDots = request.model.geometry.leftOffsetDots,
                        dpi = request.model.geometry.dpi,
                        density = density,
                    ),
                )
            }
            return PrinterDriverResult(
                completionConfidence = "assumed",
                diagnostics = mapOf(
                    "protocol" to key,
                    "copies" to request.copies.toString(),
                    "density" to density.toString(),
                    "mtu" to channel.negotiatedMtu.toString(),
                ),
            )
        } catch (error: Throwable) {
            throw PrinterExecutionException(
                message = error.message ?: t("V5G printing failed."),
                cause = error,
                bytesSent = channel.labelBytesSent,
            )
        }
    }

    private companion object {
        const val DEFAULT_DENSITY = 130
    }
}

object V5gCodec {
    private val prefix = byteArrayOf(0x51, 0x78)
    private val startLattice = "AA551738445F5F5F44382C".hexBytes()
    private val finishLattice = "AA55170000000000000017".hexBytes()
    private val qualityByLevel = intArrayOf(0x31, 0x32, 0x33, 0x34, 0x35)

    fun connectQuery(): ByteArray = packet(0xA3, byteArrayOf(0x00))

    fun temperatureQuery(): ByteArray = packet(0xD3, byteArrayOf(0x00))

    fun packet(command: Int, payload: ByteArray): ByteArray {
        require(payload.size <= 0xffff) { "V5G packet payload is too large." }
        return ByteArrayOutputStream(payload.size + 8).apply {
            write(prefix)
            write(command and 0xff)
            write(0)
            write(payload.size and 0xff)
            write((payload.size ushr 8) and 0xff)
            write(payload)
            write(crc8(payload))
            write(0xff)
        }.toByteArray()
    }

    fun buildJob(
        raster: MonochromeRaster,
        headWidthDots: Int,
        leftOffsetDots: Int,
        dpi: Int,
        density: Int,
        blackening: Int = 3,
        energy: Int = 10_000,
        postPrintFeedCount: Int = 1,
    ): ByteArray {
        require(headWidthDots % 8 == 0) { "V5G print-head width must be divisible by eight." }
        require(leftOffsetDots % 8 == 0) { "V5G byte raster requires byte-aligned left padding." }
        require(raster.width + leftOffsetDots <= headWidthDots) {
            "Raster exceeds the V5G print head."
        }
        val output = ByteArrayOutputStream()
        output.write(packet(0xF2, byteArrayOf(0x01, density.coerceIn(1, 200).toByte())))
        output.write(packet(0xA3, byteArrayOf(0x00)))
        output.write(
            packet(
                0xA4,
                byteArrayOf(qualityByLevel[blackening.coerceIn(1, 5) - 1].toByte()),
            ),
        )
        output.write(packet(0xA6, startLattice))
        if (energy > 0) {
            output.write(
                packet(
                    0xAF,
                    byteArrayOf((energy and 0xff).toByte(), ((energy ushr 8) and 0xff).toByte()),
                ),
            )
        }
        output.write(packet(0xBE, byteArrayOf(0x00)))
        output.write(packet(0xBD, byteArrayOf(0x0A)))

        val headBytes = headWidthDots / 8
        val leftBytes = leftOffsetDots / 8
        repeat(raster.height) { row ->
            val line = ByteArray(headBytes)
            val sourceOffset = row * raster.bytesPerRow
            val copyCount = minOf(raster.bytesPerRow, headBytes - leftBytes)
            repeat(copyCount) { index ->
                line[leftBytes + index] = reverseBits(raster.data[sourceOffset + index])
            }
            output.write(packet(0xA2, line))
        }

        output.write(packet(0xBD, byteArrayOf(0x19)))
        repeat(postPrintFeedCount.coerceAtLeast(0)) {
            val paper = if (dpi == 300) byteArrayOf(0x48, 0x00) else byteArrayOf(0x30, 0x00)
            output.write(packet(0xA1, paper))
        }
        output.write(packet(0xA6, finishLattice))
        output.write(packet(0xA3, byteArrayOf(0x00)))
        output.write(packet(0xA3, byteArrayOf(0x00)))
        return output.toByteArray()
    }

    fun splitPackets(data: ByteArray): List<ByteArray> {
        val packets = mutableListOf<ByteArray>()
        var offset = 0
        while (offset < data.size) {
            require(offset + 8 <= data.size) { "Truncated V5G packet." }
            require(data[offset] == prefix[0] && data[offset + 1] == prefix[1]) {
                "Invalid V5G prefix."
            }
            val payloadLength = (data[offset + 4].toInt() and 0xff) or
                ((data[offset + 5].toInt() and 0xff) shl 8)
            val length = payloadLength + 8
            require(offset + length <= data.size) { "Truncated V5G payload." }
            packets += data.copyOfRange(offset, offset + length)
            offset += length
        }
        return packets
    }

    fun command(packet: ByteArray): Int {
        require(packet.size >= 8 && packet[0] == prefix[0] && packet[1] == prefix[1]) {
            "Invalid V5G packet."
        }
        return packet[2].toInt() and 0xff
    }

    fun payload(packet: ByteArray): ByteArray {
        val length = (packet[4].toInt() and 0xff) or ((packet[5].toInt() and 0xff) shl 8)
        require(packet.size == length + 8) { "Invalid V5G packet length." }
        return packet.copyOfRange(6, 6 + length)
    }

    private fun crc8(data: ByteArray): Int {
        var crc = 0
        data.forEach { byte ->
            crc = crc xor (byte.toInt() and 0xff)
            repeat(8) {
                crc = if (crc and 0x80 != 0) {
                    ((crc shl 1) xor 0x07) and 0xff
                } else {
                    (crc shl 1) and 0xff
                }
            }
        }
        return crc
    }

    private fun reverseBits(value: Byte): Byte {
        var source = value.toInt() and 0xff
        var reversed = 0
        repeat(8) {
            reversed = (reversed shl 1) or (source and 1)
            source = source ushr 1
        }
        return reversed.toByte()
    }

    private fun String.hexBytes(): ByteArray {
        require(length % 2 == 0)
        return chunked(2).map { it.toInt(16).toByte() }.toByteArray()
    }
}
