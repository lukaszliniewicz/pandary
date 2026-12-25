package io.github.lukaszliniewicz.pandary.discovery

import androidx.test.core.app.ApplicationProvider
import androidx.test.ext.junit.runners.AndroidJUnit4
import androidx.test.platform.app.InstrumentationRegistry
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.withTimeout
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Assume.assumeTrue
import org.junit.Test
import org.junit.runner.RunWith

/**
 * Conditional end-to-end gate for Android NSD, mDNS, and the unauthenticated server probe.
 *
 * Ordinary device suites skip this test. Run it against an isolated LAN-visible Pandary
 * deployment by supplying both instrumentation arguments documented below.
 */
@RunWith(AndroidJUnit4::class)
class RealLanServerDiscoveryTest {
    @Test
    fun discoversTheExpectedCompatibleServerOverLan() = runBlocking {
        val arguments = InstrumentationRegistry.getArguments()
        val expectedUrl = arguments.getString(SERVER_URL_ARGUMENT).orEmpty().trim().trimEnd('/')
        val expectedInstanceId = arguments.getString(INSTANCE_ID_ARGUMENT).orEmpty().trim()
        val pairingCode = arguments.getString(PAIRING_ARGUMENT).orEmpty().trim()
        assumeTrue(
            "Pass both $SERVER_URL_ARGUMENT and $INSTANCE_ID_ARGUMENT to run the live LAN gate",
            expectedUrl.isNotEmpty() && expectedInstanceId.isNotEmpty(),
        )

        val context = ApplicationProvider.getApplicationContext<android.content.Context>()
        if (pairingCode.isNotEmpty()) {
            PandaryNetworkClients.initialize(context)
            PandaryNetworkClients.importPairing(PandaryPairingPayload.parse(pairingCode))
        }
        val discoveryScope = CoroutineScope(SupervisorJob() + Dispatchers.Default)
        val discovery = PandaryServerDiscovery(
            context,
            discoveryScope,
        )
        try {
            discovery.start()
            val server = withTimeout(DISCOVERY_TIMEOUT_MILLIS) {
                discovery.state.first { state ->
                    val servers = state.credentialAuthorizedServers.map { it.server } +
                        state.compatibleUntrustedServers.map { it.server }
                    servers.any {
                        it.instanceId.equals(expectedInstanceId, ignoreCase = true)
                    }
                }.let { state ->
                    val servers = state.credentialAuthorizedServers.map { it.server } +
                        state.compatibleUntrustedServers.map { it.server }
                    servers.first {
                        it.instanceId.equals(expectedInstanceId, ignoreCase = true)
                    }
                }
            }
            assertEquals(expectedInstanceId.lowercase(), server.instanceId.lowercase())
            assertEquals(expectedUrl, server.serverUrl.trimEnd('/'))
            if (pairingCode.isNotEmpty()) {
                assertTrue(
                    "A supplied private-CA pairing must authorize the exact discovered server",
                    discovery.state.value.credentialAuthorizedServers.any {
                        it.server.instanceId.equals(expectedInstanceId, ignoreCase = true)
                    },
                )
            }
        } finally {
            discovery.stop()
            discoveryScope.cancel()
        }
    }

    private companion object {
        const val SERVER_URL_ARGUMENT = "pandaryDiscoveryServerUrl"
        const val INSTANCE_ID_ARGUMENT = "pandaryDiscoveryInstanceId"
        const val PAIRING_ARGUMENT = "pandaryDiscoveryPairingUri"
        const val DISCOVERY_TIMEOUT_MILLIS = 20_000L
    }
}
