package io.github.lukaszliniewicz.pandary.printing.driver

import io.github.lukaszliniewicz.pandary.printing.PrinterGeometry
import io.github.lukaszliniewicz.pandary.printing.PrinterImagePipeline
import io.github.lukaszliniewicz.pandary.printing.PrinterModel
import io.github.lukaszliniewicz.pandary.printing.PrinterProtocol
import io.github.lukaszliniewicz.pandary.printing.PrinterTransport
import io.github.lukaszliniewicz.pandary.printing.PrinterTransportPolicy
import io.github.lukaszliniewicz.pandary.printing.bluetooth.PrinterBluetoothCharacteristic
import io.github.lukaszliniewicz.pandary.printing.bluetooth.PrinterBluetoothReport
import io.github.lukaszliniewicz.pandary.printing.bluetooth.PrinterBluetoothService
import kotlinx.coroutines.runBlocking
import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class PrinterDriverTest {
    @Test
    fun v5gKnownQueryAndRasterJobMatchTheFramedProtocol() {
        assertArrayEquals(
            "5178A30001000000FF".hexBytes(),
            V5gCodec.connectQuery(),
        )
        val job = V5gCodec.buildJob(
            raster = MonochromeRaster(8, 1, 1, byteArrayOf(0x80.toByte())),
            headWidthDots = 8,
            leftOffsetDots = 0,
            dpi = 200,
            density = 130,
        )
        val packets = V5gCodec.splitPackets(job)

        assertEquals(
            listOf(0xF2, 0xA3, 0xA4, 0xA6, 0xAF, 0xBE, 0xBD, 0xA2, 0xBD, 0xA1, 0xA6, 0xA3, 0xA3),
            packets.map(V5gCodec::command),
        )
        assertArrayEquals(byteArrayOf(0x01), V5gCodec.payload(packets[7]))
    }

    @Test
    fun niimbotCodecHandlesFragmentedPacketsAndRejectsBadChecksums() {
        val encoded = NiimbotCodec.encode(NiimbotPacket(0x21, byteArrayOf(0x03)))
        assertArrayEquals("555521010323AAAA".hexBytes(), encoded)
        val parser = NiimbotPacketParser()

        assertTrue(parser.feed(encoded.copyOfRange(0, 3)).isEmpty())
        val parsed = parser.feed(encoded.copyOfRange(3, encoded.size)).single()
        assertEquals(0x21, parsed.type)
        assertArrayEquals(byteArrayOf(0x03), parsed.data)

        val corrupted = encoded.copyOf().also { it[5] = 0x00 }
        assertNull(NiimbotCodec.decode(corrupted))
    }

    @Test
    fun niimbotDriverCompletesAgainstDeterministicFakeTransport() = runBlocking {
        val channel = AcknowledgingNiimbotChannel()
        val result = NiimbotPrinterDriver().print(
            channel,
            PrinterDriverRequest(
                model = model("niimbot_d110", "niimbot", 120),
                raster = MonochromeRaster(
                    width = 8,
                    height = 2,
                    bytesPerRow = 1,
                    data = byteArrayOf(0x80.toByte(), 0x40),
                ),
                copies = 1,
                density = 3,
            ),
        )

        assertEquals("confirmed", result.completionConfidence)
        val packetTypes = channel.writes.mapNotNull(NiimbotCodec::decode).map(NiimbotPacket::type)
        assertEquals(2, packetTypes.count { it == 0x85 })
        assertTrue(0x13 in packetTypes)
        assertTrue(0xE3 in packetTypes)
        assertTrue(channel.bytesSent > 0)
    }

    @Test
    fun onlyTheObservedPd01FingerprintUnlocksItsExactEndpoint() {
        val report = PrinterBluetoothReport(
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

        assertNotNull(VerifiedPrinterSupport.resolve(model("pd01_v5g", "v5g", 384), report))
        assertNull(
            VerifiedPrinterSupport.resolve(
                model("pd01_v5g", "v5g", 384),
                report.copy(fingerprint = "unverified"),
            ),
        )
    }

    @Test
    fun onlyTheObservedD11FingerprintUnlocksTheConfirmedNiimbotEndpoint() {
        val report = PrinterBluetoothReport(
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

        val support = VerifiedPrinterSupport.resolve(
            model("niimbot_d110", "niimbot", 120),
            report,
        )

        assertNotNull(support)
        assertEquals(PrinterSupportTier.VERIFIED, support?.tier)
        assertEquals(
            "bef8d6c9-9c21-4c9e-b632-bd58c1009f9f",
            support?.endpoint?.writeCharacteristicUuid,
        )
        assertNull(
            VerifiedPrinterSupport.resolve(
                model("niimbot_d110", "niimbot", 120),
                report.copy(fingerprint = "unverified"),
            ),
        )
    }

    @Test
    fun compatibleV5gEndpointRequiresExplicitExperimentalResolution() {
        val report = PrinterBluetoothReport(
            transport = "ble",
            deviceName = "BQ02",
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
                            descriptorUuids = listOf(
                                "00002902-0000-1000-8000-00805f9b34fb",
                            ),
                        ),
                    ),
                ),
            ),
            fingerprint = "unverified-v5g-signature",
            inspectedAt = 1,
        )
        val policy = PrinterTransportPolicy(
            standardChunkCap = 448,
            standardWriteDelayMs = 30,
            preferGenericNotify = true,
        )

        assertNull(
            PrinterSupportResolver.resolve(
                model("bq02_v5g", "v5g", 384),
                report,
                policy,
                setOf("v5g"),
                allowExperimental = false,
            ),
        )
        val support = PrinterSupportResolver.resolve(
            model("bq02_v5g", "v5g", 384),
            report,
            policy,
            setOf("v5g"),
            allowExperimental = true,
        )
        assertNotNull(support)
        assertEquals(PrinterSupportTier.EXPERIMENTAL, support?.tier)
        assertEquals(
            "0000ae01-0000-1000-8000-00805f9b34fb",
            support?.endpoint?.writeCharacteristicUuid,
        )
    }

    @Test
    fun experimentalNiimbotResolutionRejectsAnEndpointWithoutNotifications() {
        val report = PrinterBluetoothReport(
            transport = "ble",
            deviceName = "B1",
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
                            properties = listOf("write_without_response"),
                            descriptorUuids = emptyList(),
                        ),
                    ),
                ),
            ),
            fingerprint = "unsafe-niimbot-endpoint",
            inspectedAt = 1,
        )

        val policy = PrinterTransportPolicy(
            preferredServiceUuid = "e7810a71-73ae-499d-8c15-faa9aef0c3f2",
            preferGenericNotify = true,
        )
        assertNull(
            ExperimentalPrinterSupport.resolve(
                model = model("niimbot_b1", "niimbot", 384),
                report = report,
                policy = policy,
                supportedDriverKeys = setOf("niimbot"),
            ),
        )

        val compatibleReport = report.copy(
            services = report.services.map { service ->
                service.copy(
                    characteristics = service.characteristics.map { characteristic ->
                        characteristic.copy(
                            properties = listOf("write_without_response", "notify"),
                            descriptorUuids = listOf(
                                "00002902-0000-1000-8000-00805f9b34fb",
                            ),
                        )
                    },
                )
            },
        )
        val support = ExperimentalPrinterSupport.resolve(
            model = model("niimbot_b1", "niimbot", 384),
            report = compatibleReport,
            policy = policy,
            supportedDriverKeys = setOf("niimbot"),
        )
        assertEquals(PrinterSupportTier.EXPERIMENTAL, support?.tier)
        assertEquals(
            support?.endpoint?.writeCharacteristicUuid,
            support?.endpoint?.notifyCharacteristicUuid,
        )
    }

    private class AcknowledgingNiimbotChannel : PrinterChannel {
        val writes = mutableListOf<ByteArray>()
        private val responses = ArrayDeque<ByteArray>()
        override var bytesSent: Int = 0
            private set
        override val negotiatedMtu = 185

        override suspend fun write(data: ByteArray) {
            writes += data.copyOf()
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

        override suspend fun close() = Unit
    }

    private fun model(key: String, protocol: String, width: Int) = PrinterModel(
        key = key,
        displayName = key,
        vendor = "test",
        androidSupport = "experimental",
        protocol = PrinterProtocol(protocol),
        transport = PrinterTransport("ble", chunkSize = 20, delayMs = 10),
        geometry = PrinterGeometry(203, width, width, 0),
        imagePipeline = PrinterImagePipeline("packed_1bpp"),
    )

    private fun String.hexBytes(): ByteArray = chunked(2).map {
        it.toInt(16).toByte()
    }.toByteArray()
}
