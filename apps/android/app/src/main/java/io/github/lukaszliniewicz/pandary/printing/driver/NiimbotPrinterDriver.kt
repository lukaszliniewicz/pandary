package io.github.lukaszliniewicz.pandary.printing.driver

import io.github.lukaszliniewicz.pandary.text.t
import java.io.ByteArrayOutputStream
import kotlin.math.max
import kotlinx.coroutines.delay

class NiimbotPrinterDriver : PrinterDriver {
    override val key = "niimbot"
    override val version = "2"

    override suspend fun print(
        channel: PrinterChannel,
        request: PrinterDriverRequest,
    ): PrinterDriverResult {
        require(request.model.driverKey == key) {
            "The selected model does not use NIIMBOT packets."
        }
        require(request.copies in 1..100) { "Copy count must be between 1 and 100." }
        require(request.raster.width <= request.model.geometry.printableWidthDots) {
            "Raster exceeds the NIIMBOT print head."
        }
        val density = (request.density ?: DEFAULT_DENSITY).coerceIn(1, 5)
        val session = NiimbotSession(channel)
        var confirmedPages = 0
        try {
            repeat(request.copies) { copy ->
                session.command(Command.END_PRINT, byteArrayOf(0x01), required = false)
                session.command(Command.ALLOW_PRINT_CLEAR, byteArrayOf(0x01), required = false)
                session.command(Command.SET_LABEL_DENSITY, byteArrayOf(density.toByte()))
                session.command(Command.SET_LABEL_TYPE, byteArrayOf(0x01))
                session.command(Command.START_PRINT, byteArrayOf(0x01))
                session.command(Command.START_PAGE_PRINT, byteArrayOf(0x01))
                session.command(
                    Command.SET_DIMENSION,
                    bigEndianShort(request.raster.height) + bigEndianShort(request.raster.width),
                )
                session.command(Command.SET_QUANTITY, bigEndianShort(1))
                channel.beginPrintData()
                repeat(request.raster.height) { row ->
                    val sourceOffset = row * request.raster.bytesPerRow
                    val rowBytes = request.raster.data.copyOfRange(
                        sourceOffset,
                        sourceOffset + request.raster.bytesPerRow,
                    )
                    val header = byteArrayOf(
                        ((row ushr 8) and 0xff).toByte(),
                        (row and 0xff).toByte(),
                        0x00,
                        0x00,
                        0x00,
                        0x01,
                    )
                    channel.write(
                        NiimbotCodec.encode(
                            NiimbotPacket(
                                Command.PRINT_ROW,
                                header + rowBytes,
                            ),
                        ),
                    )
                    if (row > 0 && row % 32 == 0) delay(10)
                }
                session.waitForEndPage()
                confirmedPages += 1
                session.command(Command.END_PRINT, byteArrayOf(0x01))
                if (copy < request.copies - 1) delay(2_500)
            }
            return PrinterDriverResult(
                completionConfidence = "confirmed",
                diagnostics = mapOf(
                    "protocol" to key,
                    "confirmed_pages" to confirmedPages.toString(),
                    "density" to density.toString(),
                    "mtu" to channel.negotiatedMtu.toString(),
                ),
            )
        } catch (error: Throwable) {
            throw PrinterExecutionException(
                message = error.message ?: t("NIIMBOT printing failed."),
                cause = error,
                bytesSent = channel.labelBytesSent,
            )
        } finally {
            runCatching {
                session.command(Command.END_PRINT, byteArrayOf(0x01), required = false)
            }
        }
    }

    private class NiimbotSession(private val channel: PrinterChannel) {
        private val parser = NiimbotPacketParser()

        suspend fun command(
            type: Int,
            data: ByteArray,
            required: Boolean = true,
            timeoutMillis: Long = 2_000,
        ): NiimbotPacket? {
            channel.write(NiimbotCodec.encode(NiimbotPacket(type, data)))
            val response = awaitResponse(type, timeoutMillis)
            if (response == null && required) {
                error(
                    t(
                        "NIIMBOT command {command} timed out.",
                        "command" to "0x${type.toString(16)}",
                    ),
                )
            }
            return response
        }

        suspend fun waitForEndPage(timeoutMillis: Long = 15_000) {
            val started = System.nanoTime()
            do {
                val response = command(
                    Command.END_PAGE_PRINT,
                    byteArrayOf(0x01),
                    required = false,
                    timeoutMillis = 1_000,
                )
                if (response?.data?.firstOrNull()?.toInt() == 1) return
                delay(200)
            } while ((System.nanoTime() - started) / 1_000_000 < timeoutMillis)
            error(t("NIIMBOT did not confirm page completion."))
        }

        private suspend fun awaitResponse(requestType: Int, timeoutMillis: Long): NiimbotPacket? {
            val started = System.nanoTime()
            var remaining = max(1, timeoutMillis)
            while (remaining > 0) {
                val chunk = channel.receive(remaining) ?: return null
                val packets = parser.feed(chunk)
                val expectedTypes = buildSet {
                    add(requestType)
                    add((requestType + 1) and 0xff)
                    RESPONSE_TYPES[requestType]?.let(::add)
                }
                val response = packets.firstOrNull { it.type in expectedTypes }
                    ?: packets.firstOrNull { it.type !in UNSOLICITED_TYPES }
                if (response != null) return response
                remaining = timeoutMillis - ((System.nanoTime() - started) / 1_000_000)
            }
            return null
        }
    }

    private object Command {
        const val SET_LABEL_DENSITY = 0x21
        const val SET_LABEL_TYPE = 0x23
        const val START_PRINT = 0x01
        const val END_PRINT = 0xF3
        const val START_PAGE_PRINT = 0x03
        const val END_PAGE_PRINT = 0xE3
        const val ALLOW_PRINT_CLEAR = 0x20
        const val SET_DIMENSION = 0x13
        const val SET_QUANTITY = 0x15
        const val PRINT_ROW = 0x85
    }

    private fun bigEndianShort(value: Int): ByteArray {
        require(value in 0..0xffff) { "NIIMBOT dimension is out of range." }
        return byteArrayOf(((value ushr 8) and 0xff).toByte(), (value and 0xff).toByte())
    }

    private companion object {
        const val DEFAULT_DENSITY = 3
        val RESPONSE_TYPES = mapOf(
            Command.ALLOW_PRINT_CLEAR to 0x30,
            Command.SET_LABEL_DENSITY to 0x31,
            Command.SET_LABEL_TYPE to 0x33,
        )
        val UNSOLICITED_TYPES = setOf(0xA3, 0xDC)
    }
}

data class NiimbotPacket(val type: Int, val data: ByteArray)

object NiimbotCodec {
    fun encode(packet: NiimbotPacket): ByteArray {
        require(packet.type in 0..0xff) { "NIIMBOT packet type is invalid." }
        require(packet.data.size <= 0xff) { "NIIMBOT packet payload is too large." }
        var checksum = packet.type xor packet.data.size
        packet.data.forEach { checksum = checksum xor (it.toInt() and 0xff) }
        return ByteArrayOutputStream(packet.data.size + 7).apply {
            write(0x55)
            write(0x55)
            write(packet.type)
            write(packet.data.size)
            write(packet.data)
            write(checksum)
            write(0xAA)
            write(0xAA)
        }.toByteArray()
    }

    fun decode(bytes: ByteArray): NiimbotPacket? {
        if (bytes.size < 7 || bytes[0] != 0x55.toByte() || bytes[1] != 0x55.toByte()) return null
        val length = bytes[3].toInt() and 0xff
        if (bytes.size != length + 7) return null
        if (bytes[bytes.lastIndex - 1] != 0xAA.toByte() ||
            bytes.last() != 0xAA.toByte()
        ) {
            return null
        }
        val type = bytes[2].toInt() and 0xff
        val data = bytes.copyOfRange(4, 4 + length)
        var checksum = type xor length
        data.forEach { checksum = checksum xor (it.toInt() and 0xff) }
        if ((bytes[bytes.lastIndex - 2].toInt() and 0xff) != checksum) return null
        return NiimbotPacket(type, data)
    }
}

class NiimbotPacketParser {
    private var buffer = ByteArray(0)

    fun feed(value: ByteArray): List<NiimbotPacket> {
        buffer += value
        val packets = mutableListOf<NiimbotPacket>()
        while (true) {
            val start = buffer.indices.firstOrNull { index ->
                index + 1 < buffer.size &&
                    buffer[index] == 0x55.toByte() && buffer[index + 1] == 0x55.toByte()
            }
            if (start == null) {
                buffer =
                    if (buffer.lastOrNull() == 0x55.toByte()) byteArrayOf(0x55) else ByteArray(0)
                break
            }
            if (start > 0) buffer = buffer.copyOfRange(start, buffer.size)
            if (buffer.size < 7) break
            val total = (buffer[3].toInt() and 0xff) + 7
            if (buffer.size < total) break
            val candidate = buffer.copyOfRange(0, total)
            val packet = NiimbotCodec.decode(candidate)
            if (packet == null) {
                buffer = buffer.copyOfRange(2, buffer.size)
            } else {
                packets += packet
                buffer = buffer.copyOfRange(total, buffer.size)
            }
        }
        return packets
    }
}
