package io.github.lukaszliniewicz.pandary.printing.driver

import io.github.lukaszliniewicz.pandary.printing.PrinterGeometry
import io.github.lukaszliniewicz.pandary.printing.PrinterImagePipeline
import io.github.lukaszliniewicz.pandary.printing.PrinterModel
import io.github.lukaszliniewicz.pandary.printing.PrinterProtocol
import io.github.lukaszliniewicz.pandary.printing.PrinterTransport
import io.github.lukaszliniewicz.pandary.printing.bluetooth.PrinterBluetoothCharacteristic
import io.github.lukaszliniewicz.pandary.printing.bluetooth.PrinterBluetoothReport
import io.github.lukaszliniewicz.pandary.printing.bluetooth.PrinterBluetoothService
import kotlinx.coroutines.TimeoutCancellationException
import kotlinx.coroutines.awaitCancellation
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.withTimeout
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class PrintDataAccountingTest {
    @Test
    fun v5gHandshakeTimeoutBeforePrintDataStaysZeroByteAndRetryable() = runBlocking {
        val channel = TimeoutOnWriteChannel(failAtWrite = 2)

        val failure = printWith(model = V5G_MODEL, report = V5G_REPORT, channel = channel)

        assertTrue(failure is TimeoutCancellationException)
        assertEquals(0, channel.labelBytesSent)
        assertTrue(channel.bytesSent > 0)
    }

    @Test
    fun v5gPrintDataTimeoutIsAmbiguous() = runBlocking {
        val channel = TimeoutOnWriteChannel(failAtWrite = 3)

        val failure = printWith(model = V5G_MODEL, report = V5G_REPORT, channel = channel)

        val executionFailure = failure as PrinterExecutionException
        assertTrue(channel.labelBytesSent > 0)
        assertEquals(channel.labelBytesSent, executionFailure.bytesSent)
        assertFalse(executionFailure.retryable)
    }

    @Test
    fun niimbotHandshakeTimeoutBeforePrintDataStaysZeroByteAndRetryable() = runBlocking {
        val channel = TimeoutOnWriteChannel(failAtWrite = 3)

        val failure = printWith(model = NIIMBOT_MODEL, report = NIIMBOT_REPORT, channel = channel)

        assertTrue(failure is TimeoutCancellationException)
        assertEquals(0, channel.labelBytesSent)
        assertTrue(channel.bytesSent > 0)
    }

    @Test
    fun niimbotPrintDataTimeoutIsAmbiguous() = runBlocking {
        val channel = TimeoutOnWriteChannel(failAtWrite = 9)

        val failure = printWith(model = NIIMBOT_MODEL, report = NIIMBOT_REPORT, channel = channel)

        val executionFailure = failure as PrinterExecutionException
        assertTrue(channel.labelBytesSent > 0)
        assertEquals(channel.labelBytesSent, executionFailure.bytesSent)
        assertFalse(executionFailure.retryable)
    }

    private suspend fun printWith(
        model: PrinterModel,
        report: PrinterBluetoothReport,
        channel: TimeoutOnWriteChannel,
    ): Throwable? = runCatching {
        PhysicalPrintCoordinator(
            channelFactory = PrinterChannelFactory { _, _ -> channel },
        ).print(
            address = report.deviceAddress,
            model = model,
            report = report,
            policy = null,
            allowExperimental = false,
            raster = MonochromeRaster(
                width = 8,
                height = 2,
                bytesPerRow = 1,
                data = byteArrayOf(0x80.toByte(), 0x40),
            ),
            copies = 1,
            density = 3,
        )
    }.exceptionOrNull()

    private class TimeoutOnWriteChannel(private val failAtWrite: Int) : PrinterChannel {
        private val responses = ArrayDeque<ByteArray>()
        private var writeCount = 0
        private var printDataStarted = false
        private var totalBytes = 0
        private var labelBytes = 0

        override val bytesSent: Int
            get() = totalBytes
        override val labelBytesSent: Int
            get() = labelBytes
        override val negotiatedMtu = 185

        override fun beginPrintData() {
            printDataStarted = true
        }

        override suspend fun write(data: ByteArray) {
            writeCount += 1
            totalBytes += data.size
            if (printDataStarted) labelBytes += data.size
            if (writeCount == failAtWrite) {
                withTimeout(1) { awaitCancellation() }
            }
            val packet = NiimbotCodec.decode(data) ?: return
            if (packet.type != 0x85) {
                val responseType = when (packet.type) {
                    0x20 -> 0x30
                    0x21 -> 0x31
                    0x23 -> 0x33
                    else -> (packet.type + 1) and 0xff
                }
                responses += NiimbotCodec.encode(
                    NiimbotPacket(responseType, byteArrayOf(0x01)),
                )
            }
        }

        override suspend fun receive(timeoutMillis: Long): ByteArray? =
            responses.removeFirstOrNull()

        override suspend fun close() = Unit
    }

    private companion object {
        val V5G_MODEL = PrinterModel(
            key = "pd01_v5g",
            displayName = "PD01",
            vendor = "generic",
            androidSupport = "verified",
            protocol = PrinterProtocol(family = "v5g"),
            transport = PrinterTransport(kind = "ble"),
            geometry = PrinterGeometry(
                dpi = 203,
                headWidthDots = 384,
                printableWidthDots = 384,
                leftOffsetDots = 0,
            ),
            imagePipeline = PrinterImagePipeline(encoding = "raster"),
        )
        val V5G_REPORT = PrinterBluetoothReport(
            transport = "ble",
            deviceName = "PD01",
            deviceAddress = "00:00:00:00:00:00",
            bondState = 10,
            deviceType = 2,
            services = listOf(
                PrinterBluetoothService(
                    uuid = "0000ae30-0000-1000-8000-00805f9b34fb",
                    type = 0,
                    characteristics = listOf(
                        PrinterBluetoothCharacteristic(
                            uuid = "0000ae01-0000-1000-8000-00805f9b34fb",
                            properties = listOf("write_without_response"),
                            descriptorUuids = emptyList(),
                        ),
                        PrinterBluetoothCharacteristic(
                            uuid = "0000ae02-0000-1000-8000-00805f9b34fb",
                            properties = listOf("notify"),
                            descriptorUuids = listOf("00002902-0000-1000-8000-00805f9b34fb"),
                        ),
                    ),
                ),
            ),
            fingerprint = "03affa63282df8699c650bcaf82e481df86d5409d979124b3bbccd4a65d58796",
            inspectedAt = 1,
        )
        val NIIMBOT_MODEL = PrinterModel(
            key = "niimbot_d110",
            displayName = "D11",
            vendor = "NIIMBOT",
            androidSupport = "verified",
            protocol = PrinterProtocol(family = "niimbot"),
            transport = PrinterTransport(kind = "ble"),
            geometry = PrinterGeometry(
                dpi = 203,
                headWidthDots = 120,
                printableWidthDots = 120,
                leftOffsetDots = 0,
            ),
            imagePipeline = PrinterImagePipeline(encoding = "raster"),
        )
        val NIIMBOT_REPORT = PrinterBluetoothReport(
            transport = "ble",
            deviceName = "D11",
            deviceAddress = "00:00:00:00:00:00",
            bondState = 10,
            deviceType = 2,
            services = listOf(
                PrinterBluetoothService(
                    uuid = "e7810a71-73ae-499d-8c15-faa9aef0c3f2",
                    type = 0,
                    characteristics = listOf(
                        PrinterBluetoothCharacteristic(
                            uuid = "bef8d6c9-9c21-4c9e-b632-bd58c1009f9f",
                            properties = listOf("read", "write_without_response", "notify"),
                            descriptorUuids = listOf(
                                "00002902-0000-1000-8000-00805f9b34fb",
                            ),
                        ),
                    ),
                ),
            ),
            fingerprint = "990ec01c513995a04e99a7bc66800d9d2f723d2c71d4692ee2874cd8597259a9",
            inspectedAt = 1,
        )
    }
}
