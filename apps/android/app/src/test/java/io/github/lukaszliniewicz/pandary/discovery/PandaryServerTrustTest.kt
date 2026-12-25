package io.github.lukaszliniewicz.pandary.discovery

import java.io.ByteArrayInputStream
import java.io.InputStream
import java.net.InetAddress
import java.security.MessageDigest
import okhttp3.Request
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import okhttp3.tls.HandshakeCertificates
import okhttp3.tls.HeldCertificate
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotEquals
import org.junit.Assert.assertNotSame
import org.junit.Assert.assertSame
import org.junit.Assert.assertThrows
import org.junit.Assert.assertTrue
import org.junit.Test

class PandaryServerTrustTest {
    @Test
    fun passwordlessSignInQrIsStrictAndKeepsPlatformAndPrivateTrustSeparate() {
        val platform = PandarySignInPayload.platform(
            origin = "https://pandary.example.test",
            instanceId = "018f159f-7ce2-7dc1-b15e-4c4f96a20613",
            grant = "a".repeat(43),
            accountDisplayName = "Field Owner",
            workspaceDisplayName = "Field Lab",
        )
        val encoded = platform.toUri()
        assertEquals(platform, PandarySignInPayload.parse(encoded))
        assertTrue(!encoded.contains("password", ignoreCase = true))
        assertTrue(!encoded.contains("token", ignoreCase = true))
        assertTrue(!platform.toString().contains(platform.grant))
        listOf(
            "$encoded&extra=nope",
            encoded.replace("trust=platform", "trust=private_ca"),
            encoded.replace("&grant=", "&grant=${"b".repeat(43)}&grant="),
            encoded.replace("pandary://signin/", "pandary://signin@evil.example/"),
            encoded.replace("pandary://signin/", "pandary://SIGNIN/"),
        ).forEach { malformed ->
            assertThrows(IllegalArgumentException::class.java) {
                PandarySignInPayload.parse(malformed)
            }
        }
    }

    @Test
    fun passwordlessPrivateSignInQrVerifiesItsScopedCaFingerprint() {
        val der = HeldCertificate.Builder()
            .certificateAuthority(0)
            .commonName("Pandary test CA")
            .build()
            .certificate
            .encoded
        val payload = PandarySignInPayload.privateCa(
            pairing = PandaryPairingPayload(
                origin = "https://pandary.local",
                instanceId = "018f159f-7ce2-7dc1-b15e-4c4f96a20613",
                caDer = der,
                caSha256 = sha256(der),
            ),
            grant = "a".repeat(43),
            accountDisplayName = "Field Owner",
            workspaceDisplayName = "Field Lab",
        )
        val encoded = payload.toUri()
        val parsed = PandarySignInPayload.parse(encoded)
        assertEquals(payload.origin, parsed.origin)
        assertEquals(payload.instanceId, parsed.instanceId)
        assertEquals(payload.trust, parsed.trust)
        assertEquals(payload.grant, parsed.grant)
        assertTrue(
            requireNotNull(
                payload.privateCaPairing,
            ).caDer.contentEquals(requireNotNull(parsed.privateCaPairing).caDer),
        )
        assertThrows(IllegalArgumentException::class.java) {
            PandarySignInPayload.parse(encoded.replace("ca_sha256=", "ca_sha256=AAAAAAAA"))
        }
        assertThrows(IllegalArgumentException::class.java) {
            PandarySignInPayload.parse(encoded.replace("&ca_der=", ""))
        }
    }

    @Test
    fun publicDomainConnectionQrIsStrictAndContainsOnlyIdentity() {
        val payload = PandaryConnectPayload(
            origin = "https://pandary.example.test",
            instanceId = "018f159f-7ce2-7dc1-b15e-4c4f96a20613",
        )

        val encoded = payload.toUri()
        assertEquals(payload, PandaryConnectPayload.parse(encoded))
        assertTrue(!encoded.contains("token", ignoreCase = true))
        assertTrue(!encoded.contains("password", ignoreCase = true))
        assertTrue(!encoded.contains("ca_", ignoreCase = true))
    }

    @Test
    fun publicDomainConnectionQrRejectsAmbiguousOrNonPublicInputs() {
        val valid = "pandary://connect/?v=1&origin=https%3A%2F%2Fpandary.example.test&" +
            "id=018f159f-7ce2-7dc1-b15e-4c4f96a20613&trust=platform"
        val invalid = listOf(
            valid.replace("trust=platform", "trust=private"),
            "$valid&token=not-allowed",
            valid.replace("&id=", "&id=018f159f-7ce2-7dc1-b15e-4c4f96a20613&id="),
            valid.replace("pandary://connect/", "pandary://connect@evil.example/"),
            valid.replace(
                "https%3A%2F%2Fpandary.example.test",
                "https%3A%2F%2Fpandary.example.test%2F",
            ),
            valid.replace(
                "https%3A%2F%2Fpandary.example.test",
                "https%3A%2F%2Fpandary.example.local",
            ),
            valid.replace("https%3A%2F%2Fpandary.example.test", "https%3A%2F%2F192.168.1.10"),
            valid.replace(
                "018f159f-7ce2-7dc1-b15e-4c4f96a20613",
                "018F159F-7CE2-7DC1-B15E-4C4F96A20613",
            ),
        )

        invalid.forEach { value ->
            assertThrows(IllegalArgumentException::class.java) {
                PandaryConnectPayload.parse(value)
            }
        }
        assertThrows(IllegalArgumentException::class.java) {
            PandaryConnectPayload.parse(
                "pandary://connect/?${"x".repeat(PandaryPairingPayload.MAX_PAIRING_URI_BYTES)}",
            )
        }
    }

    @Test
    fun pairingRoundTripRejectsFingerprintTampering() {
        val der = HeldCertificate.Builder()
            .certificateAuthority(0)
            .commonName("Pandary test CA")
            .build()
            .certificate
            .encoded
        val payload = PandaryPairingPayload(
            origin = "https://pandary.example.test",
            instanceId = "018f159f-7ce2-7dc1-b15e-4c4f96a20613",
            caDer = der,
            caSha256 = sha256(der),
        )

        val parsed = PandaryPairingPayload.parse(payload.toUri())

        assertEquals(payload.origin, parsed.origin)
        assertTrue(payload.caDer.contentEquals(parsed.caDer))
        assertThrows(IllegalArgumentException::class.java) {
            PandaryPairingPayload(
                payload.origin,
                payload.instanceId,
                der,
                ByteArray(32),
            )
        }
        assertThrows(IllegalArgumentException::class.java) {
            val malformed = byteArrayOf(1, 2, 3, 4)
            PandaryPairingPayload(
                payload.origin,
                payload.instanceId,
                malformed,
                sha256(malformed),
            )
        }
    }

    @Test
    fun privateCaIsScopedToItsExactOriginAndTlsHostname() {
        val server = MockWebServer()
        val held = HeldCertificate.Builder()
            .certificateAuthority(0)
            .commonName("pandary.example.test")
            .addSubjectAlternativeName("pandary.example.test")
            .build()
        val certificates = HandshakeCertificates.Builder().heldCertificate(held).build()
        server.useHttps(certificates.sslSocketFactory(), false)
        server.start()
        try {
            val origin = "https://pandary.example.test:${server.port}"
            val payload = PandaryPairingPayload(
                origin = origin,
                instanceId = "018f159f-7ce2-7dc1-b15e-4c4f96a20613",
                caDer = held.certificate.encoded,
                caSha256 = sha256(held.certificate.encoded),
            )
            val endpoint = PandaryServerEndpoint(
                origin,
                routingAddresses = listOf(InetAddress.getByName("127.0.0.1")),
            )
            server.enqueue(MockResponse().setBody("ok"))

            val response = PandaryTlsClients.strictClient(endpoint, payload)
                .newCall(Request.Builder().url(origin).build()).execute()

            response.use { assertEquals(200, it.code) }
            assertThrows(IllegalArgumentException::class.java) {
                PandaryTlsClients.strictClient(
                    PandaryServerEndpoint(
                        "https://evil.example.test:${server.port}",
                        listOf(InetAddress.getByName("127.0.0.1")),
                    ),
                    payload,
                )
            }
            assertThrows(IllegalArgumentException::class.java) {
                PandaryTlsClients.strictClient(
                    endpoint,
                    payload,
                    "018f159f-7ce2-7dc1-b15e-4c4f96a20614",
                )
            }
            assertTrue(payload.matchesDiscoveredServer(origin, payload.instanceId))
            assertTrue(
                !payload.matchesDiscoveredServer(origin, "018f159f-7ce2-7dc1-b15e-4c4f96a20614"),
            )
            assertTrue(
                !payload.matchesDiscoveredServer(
                    "https://evil.example.test:${server.port}",
                    payload.instanceId,
                ),
            )
            assertEquals(1, server.requestCount)
            assertNotEquals(
                endpoint.hostname,
                PandaryServerEndpoint("https://evil.example.test:${server.port}").hostname,
            )
        } finally {
            server.shutdown()
        }
    }

    @Test
    fun httpNeedsAnExplicitDebugEndpointAndOriginCannotContainUserInputTricks() {
        assertThrows(IllegalArgumentException::class.java) {
            PandaryServerEndpoint("http://192.168.1.2")
        }
        assertThrows(IllegalArgumentException::class.java) {
            PandaryServerEndpoint("https://user@pandary.example.test")
        }
        assertThrows(IllegalArgumentException::class.java) {
            PandaryServerEndpoint("https://pandary.example.test/path")
        }
        assertThrows(IllegalArgumentException::class.java) {
            PandaryServerEndpoint("https://pandary.example.test?x=1")
        }
        assertEquals(
            "192.168.1.2",
            PandaryServerEndpoint("http://192.168.1.2", allowDebugHttp = true).hostname,
        )
    }

    @Test
    fun pairingFileReaderHandlesShortReadsAndRejectsOverflow() {
        val content = "pandary://pair/?v=1&origin=https%3A%2F%2Fpandary.example.test"
        val shortReading = object : InputStream() {
            private val delegate = ByteArrayInputStream(content.toByteArray())
            override fun read(): Int = delegate.read()
            override fun read(buffer: ByteArray, offset: Int, length: Int): Int =
                delegate.read(buffer, offset, minOf(3, length))
        }

        assertEquals(content, readBoundedPairingText(shortReading))
        assertThrows(IllegalArgumentException::class.java) {
            readBoundedPairingText(
                ByteArrayInputStream(ByteArray(PandaryPairingPayload.MAX_PAIRING_URI_BYTES + 1)),
            )
        }
    }

    @Test
    fun strictClientsAreReusedForTheSameIdentityAndNeverSharedAcrossTrust() {
        val origin = "https://pandary.example.test"
        val endpoint = PandaryServerEndpoint(origin)
        val instanceA = "018f159f-7ce2-7dc1-b15e-4c4f96a20613"
        val instanceB = "018f159f-7ce2-7dc1-b15e-4c4f96a20614"
        val caOne = heldCertificateAuthority("Pandary test CA one")
        val caTwo = heldCertificateAuthority("Pandary test CA two")
        val pairingOne = pairing(origin, instanceA, caOne)
        val pairingTwo = pairing(origin, instanceA, caTwo)
        val pairingOtherInstance = pairing(origin, instanceB, caOne)
        try {
            val platform = PandaryTlsClients.strictClient(endpoint)
            assertSame(platform, PandaryTlsClients.strictClient(PandaryServerEndpoint(origin)))
            assertNotSame(
                platform,
                PandaryTlsClients.strictClient(
                    PandaryServerEndpoint(origin, allowDebugHttp = true),
                ),
            )
            val routedA = PandaryServerEndpoint(
                origin,
                routingAddresses = listOf(InetAddress.getByName("127.0.0.1")),
            )
            val routedB = PandaryServerEndpoint(
                origin,
                routingAddresses = listOf(InetAddress.getByName("127.0.0.2")),
            )
            val routedClient = PandaryTlsClients.strictClient(routedA)
            assertSame(
                routedClient,
                PandaryTlsClients.strictClient(
                    PandaryServerEndpoint(
                        origin,
                        routingAddresses = listOf(InetAddress.getByName("127.0.0.1")),
                    ),
                ),
            )
            assertNotSame(routedClient, PandaryTlsClients.strictClient(routedB))
            assertNotSame(platform, routedClient)
            val instanceClient = PandaryTlsClients.strictClient(
                endpoint,
                expectedInstanceId = instanceA,
            )
            assertNotSame(platform, instanceClient)
            assertNotSame(
                instanceClient,
                PandaryTlsClients.strictClient(endpoint, expectedInstanceId = instanceB),
            )
            val paired = PandaryTlsClients.strictClient(endpoint, pairingOne)
            assertSame(
                paired,
                PandaryTlsClients.strictClient(
                    PandaryServerEndpoint(origin),
                    pairingOne,
                    instanceA,
                ),
            )
            // Different pairing fingerprint, instance or transport each get their own client.
            assertNotSame(paired, PandaryTlsClients.strictClient(endpoint, pairingTwo))
            assertNotSame(paired, PandaryTlsClients.strictClient(endpoint, pairingOtherInstance))
            assertNotSame(platform, paired)
        } finally {
            PandaryTlsClients.forgetClients(origin)
        }
    }

    @Test
    fun pairingChangesAndSignOutDropCachedClientsForThatOrigin() {
        val origin = "https://pandary.example.test"
        val endpoint = PandaryServerEndpoint(origin)
        try {
            val first = PandaryTlsClients.strictClient(endpoint)
            PandaryNetworkClients.removePairing(origin)
            val afterUnpair = PandaryTlsClients.strictClient(endpoint)
            assertNotSame(first, afterUnpair)

            val beforeRepair = PandaryTlsClients.strictClient(endpoint)
            PandaryNetworkClients.forgetConnections(origin)
            val afterRepair = PandaryTlsClients.strictClient(endpoint)
            assertNotSame(beforeRepair, afterRepair)

            // Forgetting one origin must not disrupt another origin's cached client.
            val otherOrigin = "https://other.example.test"
            val other = PandaryTlsClients.strictClient(PandaryServerEndpoint(otherOrigin))
            PandaryTlsClients.forgetClients(origin)
            assertSame(
                other,
                PandaryTlsClients.strictClient(PandaryServerEndpoint(otherOrigin)),
            )
            PandaryTlsClients.forgetClients(otherOrigin)
        } finally {
            PandaryTlsClients.forgetClients(origin)
            PandaryTlsClients.forgetClients("https://other.example.test")
        }
    }

    @Test
    fun importPairingDropsCachedClientsForThatOrigin() {
        val origin = "https://pandary.example.test"
        val instanceA = "018f159f-7ce2-7dc1-b15e-4c4f96a20613"
        val instanceB = "018f159f-7ce2-7dc1-b15e-4c4f96a20614"
        val storage = MemoryPairingStorage()
        val payload = pairing(
            origin,
            instanceA,
            heldCertificateAuthority("Pandary test CA one"),
        )
        try {
            PandaryNetworkClients.usePairingStorageForTests(storage)
            val platformBefore = PandaryTlsClients.strictClient(PandaryServerEndpoint(origin))
            PandaryNetworkClients.importPairing(payload)
            assertEquals(payload, storage.loadForOrigin(origin))
            val platformAfter = PandaryTlsClients.strictClient(PandaryServerEndpoint(origin))
            assertNotSame(platformBefore, platformAfter)

            val pairedBefore = PandaryTlsClients.strictClient(
                PandaryServerEndpoint(origin),
                payload,
            )
            PandaryNetworkClients.importPairing(
                pairing(
                    origin,
                    instanceB,
                    heldCertificateAuthority("Pandary test CA two"),
                ),
            )
            assertNotSame(
                pairedBefore,
                PandaryTlsClients.strictClient(PandaryServerEndpoint(origin), payload),
            )
        } finally {
            PandaryNetworkClients.usePairingStorageForTests(null)
            PandaryTlsClients.forgetClients(origin)
        }
    }

    private class MemoryPairingStorage : PandaryPairingStorage {
        private val byOriginAndInstance =
            mutableMapOf<Pair<String, String>, PandaryPairingPayload>()
        private val instanceByOrigin = mutableMapOf<String, String>()

        override fun save(payload: PandaryPairingPayload) {
            instanceByOrigin[payload.origin]?.let { previous ->
                if (previous != payload.instanceId) {
                    byOriginAndInstance.remove(payload.origin to previous)
                }
            }
            byOriginAndInstance[payload.origin to payload.instanceId] = payload
            instanceByOrigin[payload.origin] = payload.instanceId
        }

        override fun load(origin: String, instanceId: String): PandaryPairingPayload? =
            byOriginAndInstance[origin to instanceId]

        override fun loadForOrigin(origin: String): PandaryPairingPayload? =
            instanceByOrigin[origin]?.let { instanceId ->
                byOriginAndInstance[origin to instanceId]
            }

        override fun remove(origin: String, instanceId: String?) {
            val id = instanceId ?: instanceByOrigin[origin]
            instanceByOrigin.remove(origin)
            if (id != null) byOriginAndInstance.remove(origin to id)
        }
    }

    private fun heldCertificateAuthority(commonName: String): ByteArray = HeldCertificate.Builder()
        .certificateAuthority(0)
        .commonName(commonName)
        .build()
        .certificate
        .encoded

    private fun pairing(origin: String, instanceId: String, caDer: ByteArray) =
        PandaryPairingPayload(
            origin = origin,
            instanceId = instanceId,
            caDer = caDer,
            caSha256 = sha256(caDer),
        )

    private fun sha256(value: ByteArray): ByteArray =
        MessageDigest.getInstance("SHA-256").digest(value)
}
