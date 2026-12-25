package io.github.lukaszliniewicz.pandary.discovery

import androidx.test.ext.junit.runners.AndroidJUnit4
import androidx.test.platform.app.InstrumentationRegistry
import java.security.MessageDigest
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import okhttp3.tls.HandshakeCertificates
import okhttp3.tls.HeldCertificate
import org.junit.Assert.assertEquals
import org.junit.Test
import org.junit.runner.RunWith

/** Only a device refuses network access on the main thread, so the unit tests cannot see this. */
@RunWith(AndroidJUnit4::class)
class PairingOnMainThreadTest {
    private val authority = HeldCertificate.Builder()
        .certificateAuthority(0)
        .commonName("Pandary test CA")
        .build()

    @Test
    fun pairingAndSignOutMayCloseAnOpenConnection() {
        val server = homeServer()
        val origin = "https://localhost:${server.port}"
        val pairing = pairingFor(origin)
        try {
            val signingIn = PandaryTlsClients.strictClient(PandaryServerEndpoint(origin), pairing)
            signingIn.get(origin)
            onMainThread { PandaryNetworkClients.importPairing(pairing) }
            signingIn.awaitClosedConnections()

            val signedIn = PandaryNetworkClients.clientForOrigin(origin, pairing.instanceId)
            signedIn.get(origin)
            onMainThread { PandaryNetworkClients.forgetConnections(origin) }
            signedIn.awaitClosedConnections()
        } finally {
            PandaryNetworkClients.removePairing(origin)
            server.shutdown()
        }
    }

    private fun homeServer(): MockWebServer {
        val certificate = HeldCertificate.Builder()
            .signedBy(authority)
            .addSubjectAlternativeName("localhost")
            .build()
        val tls = HandshakeCertificates.Builder().heldCertificate(certificate).build()
        return MockWebServer().apply {
            useHttps(tls.sslSocketFactory(), false)
            repeat(2) { enqueue(MockResponse()) }
            start()
        }
    }

    private fun pairingFor(origin: String): PandaryPairingPayload {
        val der = authority.certificate.encoded
        return PandaryPairingPayload(
            origin = origin,
            instanceId = "018f159f-7ce2-7dc1-b15e-4c4f96a20613",
            caDer = der,
            caSha256 = MessageDigest.getInstance("SHA-256").digest(der),
        )
    }

    private fun OkHttpClient.get(origin: String) {
        newCall(Request.Builder().url(origin).build()).execute().close()
        assertEquals(1, connectionPool.connectionCount())
    }

    private fun OkHttpClient.awaitClosedConnections() {
        repeat(50) { if (connectionPool.connectionCount() > 0) Thread.sleep(20) }
        assertEquals(0, connectionPool.connectionCount())
    }

    private fun onMainThread(action: () -> Unit) {
        var outcome = Result.success(Unit)
        InstrumentationRegistry.getInstrumentation().runOnMainSync {
            outcome = runCatching(action)
        }
        outcome.getOrThrow()
    }
}
