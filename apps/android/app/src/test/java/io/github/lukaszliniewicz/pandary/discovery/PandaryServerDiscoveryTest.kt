package io.github.lukaszliniewicz.pandary.discovery

import java.net.InetAddress
import java.util.UUID
import kotlinx.coroutines.delay
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.withTimeout
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class PandaryServerDiscoveryTest {
    @Test
    fun deduplicatesCompatibleDiscoveriesAndIgnoresCallbacksAfterStop() = runBlocking {
        val browser = FakeBrowser()
        val probe = FakeProbe()
        val discovery = PandaryServerDiscovery(
            browser = browser,
            probe = probe,
            scope = this,
            scanDurationMillis = 60_000,
            hasExactStoredPairing = { _, _ -> false },
        )
        val firstId = UUID.randomUUID().toString()

        discovery.start()
        assertTrue(discovery.state.value.scanning)
        browser.resolve(service(firstId))
        await { discovery.state.value.compatibleUntrustedServers.size == 1 }
        browser.resolve(service(firstId))
        await { probe.calls >= 2 }

        assertEquals(1, discovery.state.value.compatibleUntrustedServers.size)
        assertEquals(
            firstId,
            discovery.state.value.compatibleUntrustedServers.single().server.instanceId,
        )

        val probeCallsBeforeStop = probe.calls
        discovery.stop()
        browser.resolve(secureService(UUID.randomUUID().toString()))
        delay(25)

        assertFalse(discovery.state.value.scanning)
        assertEquals(1, discovery.state.value.compatibleUntrustedServers.size)
        assertEquals(probeCallsBeforeStop, probe.calls)
        assertTrue(browser.stopCount >= 1)
    }

    @Test
    fun incompatibleHttpIdentityNeverAppears() = runBlocking {
        val browser = FakeBrowser()
        val probe = FakeProbe(returnDifferentIdentity = true)
        val discovery = PandaryServerDiscovery(browser, probe, this, 60_000)

        discovery.start()
        browser.resolve(service(UUID.randomUUID().toString()))
        await { probe.calls == 1 }

        assertTrue(discovery.state.value.credentialAuthorizedServers.isEmpty())
        assertTrue(discovery.state.value.compatibleUntrustedServers.isEmpty())
        discovery.stop()
    }

    @Test
    fun compatibleUnpairedDiscoveryIsInformationalOnly() = runBlocking {
        val browser = FakeBrowser()
        val probe = FakeProbe()
        val discovery = PandaryServerDiscovery(
            browser = browser,
            probe = probe,
            scope = this,
            scanDurationMillis = 60_000,
            hasExactStoredPairing = { _, _ -> false },
        )

        discovery.start()
        browser.resolve(secureService(UUID.randomUUID().toString()))
        await { discovery.state.value.compatibleUntrustedServers.size == 1 }

        assertTrue(discovery.state.value.credentialAuthorizedServers.isEmpty())
        assertTrue(discovery.state.value.detail.orEmpty().contains("manually verified"))
        discovery.stop()
    }

    @Test
    fun aPairingForAnotherInstallationIsReportedNotHidden() = runBlocking {
        val browser = FakeBrowser()
        val probe = object : PandaryServerProbe() {
            override suspend fun probe(
                endpoint: PandaryServerEndpoint,
                expectedInstanceId: String?,
            ): PandaryServiceMetadata = throw PairedToAnotherInstallationException(endpoint.origin)
        }
        val discovery = PandaryServerDiscovery(
            browser = browser,
            probe = probe,
            scope = this,
            scanDurationMillis = 60_000,
            hasExactStoredPairing = { _, _ -> false },
        )

        discovery.start()
        browser.resolve(secureService(UUID.randomUUID().toString()))
        await { discovery.state.value.stalePairingOrigins.isNotEmpty() }

        assertEquals(
            listOf("https://pandary.example.test:8080"),
            discovery.state.value.stalePairingOrigins,
        )
        assertTrue(discovery.state.value.detail.orEmpty().contains("earlier installation"))
        discovery.stop()
    }

    @Test
    fun exactStoredPairingAllowsDiscoveredSelection() = runBlocking {
        val browser = FakeBrowser()
        val probe = FakeProbe()
        val expectedId = UUID.randomUUID().toString()
        val discovery = PandaryServerDiscovery(
            browser = browser,
            probe = probe,
            scope = this,
            scanDurationMillis = 60_000,
            hasExactStoredPairing = { origin, instanceId ->
                origin == "https://pandary.example.test:8080" && instanceId == expectedId
            },
        )

        discovery.start()
        browser.resolve(secureService(expectedId))
        await { discovery.state.value.credentialAuthorizedServers.size == 1 }

        assertTrue(discovery.state.value.compatibleUntrustedServers.isEmpty())
        assertTrue(discovery.state.value.detail.orEmpty().contains("previously paired"))
        discovery.stop()
    }

    @Test
    fun stopDuringPairingLookupCannotPublishAStaleAuthorizedServer() = runBlocking {
        val browser = FakeBrowser()
        val probe = FakeProbe()
        lateinit var discovery: PandaryServerDiscovery
        discovery = PandaryServerDiscovery(
            browser = browser,
            probe = probe,
            scope = this,
            scanDurationMillis = 60_000,
            hasExactStoredPairing = { _, _ ->
                discovery.stop()
                true
            },
        )

        discovery.start()
        browser.resolve(secureService(UUID.randomUUID().toString()))
        await { probe.calls == 1 }
        delay(25)

        assertFalse(discovery.state.value.scanning)
        assertTrue(discovery.state.value.credentialAuthorizedServers.isEmpty())
        assertTrue(discovery.state.value.compatibleUntrustedServers.isEmpty())
    }

    @Test
    fun restartAfterProbeGenerationCheckCannotPublishIntoNewScan() = runBlocking {
        val browser = FakeBrowser()
        val probe = FakeProbe()
        var restartTriggered = false
        lateinit var discovery: PandaryServerDiscovery
        discovery = PandaryServerDiscovery(
            browser = browser,
            probe = probe,
            scope = this,
            scanDurationMillis = 60_000,
            hasExactStoredPairing = { _, _ -> false },
            afterProbeGenerationCheck = {
                if (!restartTriggered) {
                    restartTriggered = true
                    discovery.start()
                }
            },
        )

        discovery.start()
        browser.resolve(secureService(UUID.randomUUID().toString()))
        await { probe.calls == 1 && restartTriggered }

        assertTrue(discovery.state.value.scanning)
        assertTrue(discovery.state.value.credentialAuthorizedServers.isEmpty())
        assertTrue(discovery.state.value.compatibleUntrustedServers.isEmpty())
        discovery.stop()
    }

    private suspend fun await(predicate: () -> Boolean) = withTimeout(1_000) {
        while (!predicate()) delay(5)
    }

    private fun service(id: String) = ResolvedPandaryService(
        serviceName = "Pandary Garage",
        port = 8080,
        attributes = mapOf(
            "txtvers" to "1".encodeToByteArray(),
            "protovers" to "1".encodeToByteArray(),
            "path" to "/api/v1".encodeToByteArray(),
            "tls" to "0".encodeToByteArray(),
            "id" to id.encodeToByteArray(),
            "version" to "0.1.0".encodeToByteArray(),
        ),
        addresses = listOf(InetAddress.getByName("192.168.1.164")),
    )

    private fun secureService(id: String) = ResolvedPandaryService(
        serviceName = "Pandary Garage",
        port = 8080,
        attributes = mapOf(
            "txtvers" to "1".encodeToByteArray(),
            "protovers" to "2".encodeToByteArray(),
            "path" to "/api/v1".encodeToByteArray(),
            "tls" to "1".encodeToByteArray(),
            "id" to id.encodeToByteArray(),
            "origin" to "https://pandary.example.test:8080".encodeToByteArray(),
            "version" to "0.1.0".encodeToByteArray(),
        ),
        addresses = listOf(InetAddress.getByName("192.168.1.164")),
    )

    private class FakeBrowser : PandaryNsdBrowser {
        private var listener: PandaryNsdBrowser.Listener? = null
        var stopCount = 0

        override fun start(listener: PandaryNsdBrowser.Listener) {
            this.listener = listener
        }

        override fun stop() {
            stopCount += 1
        }

        fun resolve(service: ResolvedPandaryService) {
            listener?.onResolved(service)
        }
    }

    private class FakeProbe(private val returnDifferentIdentity: Boolean = false) :
        PandaryServerProbe() {
        var calls = 0

        override suspend fun probe(
            endpoint: PandaryServerEndpoint,
            expectedInstanceId: String?,
        ): PandaryServiceMetadata {
            calls += 1
            return PandaryServiceMetadata(
                name = "Pandary",
                service = "pandary-api",
                version = "0.1.0",
                descriptor = "A directory for physical things",
                apiVersion = "v1",
                pythonTarget = "3.14",
                instanceId = if (returnDifferentIdentity) {
                    UUID.randomUUID().toString()
                } else {
                    requireNotNull(expectedInstanceId)
                },
                discoveryProtocol = if (endpoint.origin.startsWith("https://")) 2 else 1,
            )
        }
    }
}
