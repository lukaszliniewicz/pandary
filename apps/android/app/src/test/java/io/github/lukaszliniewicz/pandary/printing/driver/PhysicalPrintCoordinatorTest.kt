package io.github.lukaszliniewicz.pandary.printing.driver

import io.github.lukaszliniewicz.pandary.printing.PrinterGeometry
import io.github.lukaszliniewicz.pandary.printing.PrinterImagePipeline
import io.github.lukaszliniewicz.pandary.printing.PrinterModel
import io.github.lukaszliniewicz.pandary.printing.PrinterProtocol
import io.github.lukaszliniewicz.pandary.printing.PrinterTransport
import io.github.lukaszliniewicz.pandary.printing.bluetooth.PrinterBluetoothCharacteristic
import io.github.lukaszliniewicz.pandary.printing.bluetooth.PrinterBluetoothReport
import io.github.lukaszliniewicz.pandary.printing.bluetooth.PrinterBluetoothService
import java.io.IOException
import java.util.concurrent.CancellationException
import kotlinx.coroutines.runBlocking
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertSame
import org.junit.Assert.assertTrue
import org.junit.Test

class PhysicalPrintCoordinatorTest {
    @Test
    fun normalNiimbotTransportCompletesAndReportsSentBytes() = runBlocking {
        val channel = AcknowledgingChannel()
        val coordinator = coordinator(channel)

        val result = coordinator.print(
            address = REPORT.deviceAddress,
            model = MODEL,
            report = REPORT,
            policy = null,
            allowExperimental = false,
            raster = RASTER,
            copies = 1,
            density = 3,
        )

        assertEquals("confirmed", result.completionConfidence)
        assertEquals(channel.bytesSent, result.bytesSent)
        assertTrue(result.bytesSent > 0)
        assertEquals(1, channel.closeCalls)
    }

    @Test
    fun successfulResultIncludesBytesReportedAfterDriverReturns() = runBlocking {
        val channel = AcknowledgingChannel(bytesOnClose = 5)
        val coordinator = coordinator(channel, SuccessfulDriver())

        val result = print(coordinator)

        assertEquals(5, result.bytesSent)
        assertEquals(channel.bytesSent, result.bytesSent)
        assertEquals(1, channel.closeCalls)
    }

    @Test
    fun closeFailureAfterSuccessfulDriverCarriesSentBytes() = runBlocking {
        val closeFailure = IOException("close failed")
        val channel = AcknowledgingChannel(closeFailure = closeFailure)
        val coordinator = coordinator(channel)

        val failure = runCatching {
            coordinator.print(
                address = REPORT.deviceAddress,
                model = MODEL,
                report = REPORT,
                policy = null,
                allowExperimental = false,
                raster = RASTER,
                copies = 1,
                density = 3,
            )
        }.exceptionOrNull()

        val executionFailure = failure as PrinterExecutionException
        assertEquals(channel.bytesSent, executionFailure.bytesSent)
        assertOriginalCause(closeFailure, executionFailure.cause)
        assertEquals(1, channel.closeCalls)
    }

    @Test
    fun bodyFailureRemainsPrimaryAndCloseFailureIsSuppressedWithByteEvidence() = runBlocking {
        val bodyFailure = IllegalStateException("body failed")
        val closeFailure = IOException("close failed")
        val channel = AcknowledgingChannel(closeFailure = closeFailure)
        val driver = WritingThenFailingDriver(bodyFailure)
        val coordinator = coordinator(channel, driver)

        val failure = runCatching {
            coordinator.print(
                address = REPORT.deviceAddress,
                model = MODEL,
                report = REPORT,
                policy = null,
                allowExperimental = false,
                raster = RASTER,
                copies = 1,
                density = 3,
            )
        }.exceptionOrNull()

        val executionFailure = failure as PrinterExecutionException
        assertEquals(3, executionFailure.bytesSent)
        assertSame(bodyFailure, executionFailure.cause)
        assertEquals(1, executionFailure.suppressed.size)
        assertOriginalCause(closeFailure, executionFailure.suppressed.single())
        assertEquals(1, channel.closeCalls)
    }

    @Test
    fun zeroByteCancellationKeepsIdentityAndCloseFailureAsSuppressedDiagnostic() = runBlocking {
        val cancellation = CancellationException("driver cancelled before writing")
        val closeFailure = IOException("close failed")
        val channel = AcknowledgingChannel(closeFailure = closeFailure)
        val coordinator = coordinator(channel, ThrowingDriver(cancellation, bytesToWrite = 0))

        val failure = runCatching { print(coordinator) }.exceptionOrNull()

        assertSame(cancellation, failure)
        assertEquals(1, channel.closeCalls)
        assertEquals(1, cancellation.suppressed.size)
        assertOriginalCause(closeFailure, cancellation.suppressed.single())
    }

    @Test
    fun zeroByteErrorKeepsIdentityAfterOneCloseAttempt() = runBlocking {
        val driverError = Error("fake driver error before writing")
        val channel = AcknowledgingChannel()
        val coordinator = coordinator(channel, ThrowingDriver(driverError, bytesToWrite = 0))

        val failure = runCatching { print(coordinator) }.exceptionOrNull()

        assertSame(driverError, failure)
        assertEquals(1, channel.closeCalls)
    }

    @Test
    fun cancellationAfterBytesIsCauseBearingAndNonRetryable() = runBlocking {
        val cancellation = CancellationException("driver cancelled after writing")
        val channel = AcknowledgingChannel()
        val coordinator = coordinator(channel, ThrowingDriver(cancellation, bytesToWrite = 3))

        val failure = runCatching { print(coordinator) }.exceptionOrNull()

        val executionFailure = failure as PrinterExecutionException
        assertEquals(3, executionFailure.bytesSent)
        assertFalse(executionFailure.retryable)
        assertSame(cancellation, executionFailure.cause)
        assertEquals(1, channel.closeCalls)
    }

    @Test
    fun errorAfterBytesIsCauseBearingAndNonRetryable() = runBlocking {
        val driverError = Error("fake driver error after writing")
        val channel = AcknowledgingChannel()
        val coordinator = coordinator(channel, ThrowingDriver(driverError, bytesToWrite = 3))

        val failure = runCatching { print(coordinator) }.exceptionOrNull()

        val executionFailure = failure as PrinterExecutionException
        assertEquals(3, executionFailure.bytesSent)
        assertFalse(executionFailure.retryable)
        assertSame(driverError, executionFailure.cause)
        assertEquals(1, channel.closeCalls)
    }

    @Test
    fun zeroByteChannelOpenFailureKeepsZeroBytes() = runBlocking {
        val openFailure = PrinterExecutionException(
            message = "connect failed",
            cause = IOException("BLE open failed"),
            bytesSent = 0,
        )
        var openCalls = 0
        val coordinator = PhysicalPrintCoordinator(
            channelFactory = PrinterChannelFactory { _, _ ->
                openCalls += 1
                throw openFailure
            },
        )

        val failure = runCatching {
            coordinator.print(
                address = REPORT.deviceAddress,
                model = MODEL,
                report = REPORT,
                policy = null,
                allowExperimental = false,
                raster = RASTER,
                copies = 1,
                density = 3,
            )
        }.exceptionOrNull()

        assertSame(openFailure, failure)
        assertEquals(0, (failure as PrinterExecutionException).bytesSent)
        assertEquals(1, openCalls)
    }

    // Coroutine stack-trace recovery can copy an exception while retaining its original cause.
    private fun assertOriginalCause(expected: Throwable, actual: Throwable?) {
        assertSame(
            expected,
            generateSequence(actual) { it.cause }.take(16).firstOrNull {
                it ===
                    expected
            },
        )
    }

    private fun coordinator(channel: AcknowledgingChannel, driver: PrinterDriver? = null) =
        PhysicalPrintCoordinator(
            channelFactory = PrinterChannelFactory { _, _ -> channel },
            driverRegistry = if (driver == null) {
                PrinterDriverRegistry()
            } else {
                PrinterDriverRegistry(listOf(driver))
            },
        )

    private suspend fun print(coordinator: PhysicalPrintCoordinator) = coordinator.print(
        address = REPORT.deviceAddress,
        model = MODEL,
        report = REPORT,
        policy = null,
        allowExperimental = false,
        raster = RASTER,
        copies = 1,
        density = 3,
    )

    private class ThrowingDriver(private val failure: Throwable, private val bytesToWrite: Int) :
        PrinterDriver {
        override val key = "niimbot"
        override val version = "test"

        override suspend fun print(
            channel: PrinterChannel,
            request: PrinterDriverRequest,
        ): PrinterDriverResult {
            if (bytesToWrite > 0) channel.write(ByteArray(bytesToWrite) { 1 })
            throw failure
        }
    }

    private class SuccessfulDriver : PrinterDriver {
        override val key = "niimbot"
        override val version = "test"

        override suspend fun print(
            channel: PrinterChannel,
            request: PrinterDriverRequest,
        ): PrinterDriverResult = PrinterDriverResult(completionConfidence = "confirmed")
    }

    private class WritingThenFailingDriver(private val bodyFailure: Throwable) : PrinterDriver {
        override val key = "niimbot"
        override val version = "test"

        override suspend fun print(
            channel: PrinterChannel,
            request: PrinterDriverRequest,
        ): PrinterDriverResult {
            channel.write(byteArrayOf(1, 2, 3))
            throw bodyFailure
        }
    }

    private class AcknowledgingChannel(
        private val closeFailure: Throwable? = null,
        private val bytesOnClose: Int = 0,
    ) : PrinterChannel {
        private val responses = ArrayDeque<ByteArray>()
        override var bytesSent: Int = 0
            private set
        override val negotiatedMtu = 185
        var closeCalls = 0
            private set

        override suspend fun write(data: ByteArray) {
            bytesSent += data.size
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

        override suspend fun close() {
            closeCalls += 1
            bytesSent += bytesOnClose
            closeFailure?.let { throw it }
        }
    }

    private companion object {
        val MODEL = PrinterModel(
            key = "niimbot_d110",
            displayName = "D11",
            vendor = "NIIMBOT",
            androidSupport = "verified",
            protocol = PrinterProtocol("niimbot"),
            transport = PrinterTransport("ble", chunkSize = 20, delayMs = 10),
            geometry = PrinterGeometry(203, 120, 120, 0),
            imagePipeline = PrinterImagePipeline("packed_1bpp"),
        )
        val REPORT = PrinterBluetoothReport(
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
        val RASTER = MonochromeRaster(8, 2, 1, byteArrayOf(0x80.toByte(), 0x40))
    }
}
