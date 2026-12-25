package io.github.lukaszliniewicz.pandary.discovery

import java.net.InetAddress
import java.util.UUID
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class ServerDiscoveryContractTest {
    private val instanceId = UUID.fromString("018f159f-7ce2-7dc1-b15e-4c4f96a20613").toString()

    @Test
    fun validAdvertisementProducesBoundedIpv4FirstEndpoints() {
        val candidate = service(
            addresses = listOf(
                InetAddress.getByName("2001:db8::5"),
                InetAddress.getByName("192.168.1.164"),
                InetAddress.getByName("127.0.0.1"),
                InetAddress.getByName("fe80::5"),
            ),
        ).toCandidate()

        requireNotNull(candidate)
        assertEquals(instanceId, candidate.instanceId)
        assertEquals("http://192.168.1.164:8080", candidate.serverUrls.first())
        assertTrue(candidate.serverUrls.any { it == "http://[2001:db8::5]:8080" })
        assertFalse(candidate.serverUrls.any { "127.0.0.1" in it || "fe80" in it })
    }

    @Test
    fun v2SecureAdvertisementUsesHostnameNotRoutingIp() {
        val candidate = service(
            attributes = attributes(
                "tls" to "1",
                "protovers" to "2",
                "origin" to "https://pandary.example.test:8080",
            ),
        ).toCandidate()

        requireNotNull(candidate)
        assertTrue(candidate.secure)
        assertEquals("https://pandary.example.test:8080", candidate.serverUrls.single())
        assertEquals("192.168.1.164", candidate.routingAddresses.single().hostAddress)
    }

    @Test
    fun malformedOrIncompatibleTxtIsRejected() {
        assertNull(service(attributes = attributes("protovers" to "3")).toCandidate())
        assertNull(service(attributes = attributes("protovers" to "2", "tls" to "1")).toCandidate())
        assertNull(service(attributes = attributes("path" to "/wrong")).toCandidate())
        assertNull(service(attributes = attributes("tls" to "maybe")).toCandidate())
        assertNull(service(attributes = attributes("id" to "not-a-uuid")).toCandidate())
        assertNull(
            service(
                attributes = validAttributes() + ("version" to byteArrayOf(0xc3.toByte(), 0x28)),
            ).toCandidate(),
        )
    }

    @Test
    fun httpMetadataMustMatchAdvertisedIdentityAndProtocol() {
        val candidate = requireNotNull(service().toCandidate())
        val metadata = metadata(instanceId)

        val compatible = candidate.compatibleWith(candidate.serverUrls.single(), metadata)

        requireNotNull(compatible)
        assertEquals("Pandary", compatible.serviceName)
        assertEquals("0.1.0", compatible.version)
        assertNull(
            candidate.compatibleWith(
                candidate.serverUrls.single(),
                metadata(UUID.randomUUID().toString()),
            ),
        )
        assertNull(
            candidate.compatibleWith(
                candidate.serverUrls.single(),
                metadata.copy(discoveryProtocol = 2),
            ),
        )
    }

    private fun service(
        attributes: Map<String, ByteArray> = validAttributes(),
        addresses: List<InetAddress> = listOf(InetAddress.getByName("192.168.1.164")),
    ) = ResolvedPandaryService(
        serviceName = "Pandary",
        port = 8080,
        attributes = attributes,
        addresses = addresses,
    )

    private fun validAttributes(): Map<String, ByteArray> = attributes()

    private fun attributes(vararg overrides: Pair<String, String>): Map<String, ByteArray> {
        val values = linkedMapOf(
            "txtvers" to "1",
            "protovers" to "1",
            "path" to "/api/v1",
            "tls" to "0",
            "id" to instanceId,
            "version" to "0.1.0",
        )
        values.putAll(overrides)
        return values.mapValues { it.value.encodeToByteArray() }
    }

    private fun metadata(id: String) = PandaryServiceMetadata(
        name = "Pandary",
        service = "pandary-api",
        version = "0.1.0",
        descriptor = "A directory for physical things",
        apiVersion = "v1",
        pythonTarget = "3.14",
        instanceId = id,
        discoveryProtocol = 1,
    )
}
