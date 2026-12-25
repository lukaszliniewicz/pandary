package io.github.lukaszliniewicz.pandary.sync

import io.github.lukaszliniewicz.pandary.discovery.PandaryPairingPayload
import io.github.lukaszliniewicz.pandary.discovery.PandaryServerEndpoint
import java.security.MessageDigest
import okhttp3.OkHttpClient
import okhttp3.tls.HeldCertificate
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertSame
import org.junit.Assert.assertThrows
import org.junit.Test

class MobileLoginTrustTest {
    @Test
    fun platformPkiAlwaysUsesFreshStrictClientWithoutAPrivatePairing() {
        val endpoint = PandaryServerEndpoint("https://pandary.example.test")
        val expectedClient = OkHttpClient()
        var strictCalls = 0
        var suppliedPairing: PandaryPairingPayload? = null

        val transport = mobileLoginTransportFor(MobileLoginTrust.PlatformPki, pairing = null)
        val client = clientForMobileLoginTransport(endpoint, transport) { _, pairing ->
            strictCalls += 1
            suppliedPairing = pairing
            expectedClient
        }

        assertEquals(MobileLoginTransport.PlatformPki, transport)
        assertEquals(1, strictCalls)
        assertNull(suppliedPairing)
        assertSame(expectedClient, client)
    }

    @Test
    fun existingTrustKeepsTheStoredPairingOrPlatformClientPath() {
        val endpoint = PandaryServerEndpoint("https://pandary.example.test")
        val transport = mobileLoginTransportFor(
            MobileLoginTrust.ExistingPairingOrPlatform,
            pairing = null,
        )

        assertEquals(MobileLoginTransport.ExistingPairingOrPlatform, transport)
        assertNull(clientForMobileLoginTransport(endpoint, transport))
    }

    @Test
    fun existingTrustKeepsNewPrivatePairingsOnTheirExistingStrictClientPath() {
        val endpoint = PandaryServerEndpoint("https://pandary.example.test")
        val pairing = pairingFixture()
        val expectedClient = OkHttpClient()
        var suppliedPairing: PandaryPairingPayload? = null

        val transport = mobileLoginTransportFor(
            MobileLoginTrust.ExistingPairingOrPlatform,
            pairing,
        )
        val client = clientForMobileLoginTransport(endpoint, transport) { _, supplied ->
            suppliedPairing = supplied
            expectedClient
        }

        assertEquals(MobileLoginTransport.NewPrivatePairing(pairing), transport)
        assertSame(pairing, suppliedPairing)
        assertSame(expectedClient, client)
    }

    @Test
    fun platformPkiRefusesToMixPrivateCaMaterialIntoTheConnection() {
        assertThrows(IllegalArgumentException::class.java) {
            mobileLoginTransportFor(
                MobileLoginTrust.PlatformPki,
                pairing = pairingFixture(),
            )
        }
    }

    @Test
    fun legacyMissingPersistedTrustDefaultsToExistingPairingOrPlatform() {
        assertEquals(
            MobileLoginTrust.ExistingPairingOrPlatform,
            mobileLoginTrustFromStoredValue(null),
        )
    }

    @Test
    fun unknownPersistedTrustIsRejectedInsteadOfDowngradingPlatformPolicy() {
        assertThrows(IllegalArgumentException::class.java) {
            mobileLoginTrustFromStoredValue("future-policy")
        }
    }

    @Test
    fun platformPkiSessionAlwaysSelectsFreshStrictClientWithoutStoredPairingFallback() {
        val expectedClient = OkHttpClient()
        var strictCalls = 0
        var suppliedPairing: PandaryPairingPayload? = pairingFixture()

        val client = clientForStoredServerSession(
            storedSession(trust = MobileLoginTrust.PlatformPki),
        ) { _, pairing ->
            strictCalls += 1
            suppliedPairing = pairing
            expectedClient
        }

        assertEquals(1, strictCalls)
        assertNull(suppliedPairing)
        assertSame(expectedClient, client)
    }

    @Test
    fun defaultPrivateOrLegacySessionRetainsThePairingAwareClientFactoryPath() {
        val client = clientForStoredServerSession(
            storedSession(trust = MobileLoginTrust.ExistingPairingOrPlatform),
        ) { _, _ -> error("default sessions must not construct a strict client") }

        assertNull(client)
    }

    private fun storedSession(trust: MobileLoginTrust) = StoredServerSession(
        serverUrl = "https://pandary.example.test",
        accessToken = "access-token",
        expiresAt = Long.MAX_VALUE,
        accountEmail = "owner@example.test",
        workspaceName = "Home",
        trust = trust,
    )

    private fun pairingFixture(): PandaryPairingPayload {
        val certificate = HeldCertificate.Builder()
            .certificateAuthority(0)
            .commonName("Pandary mobile login trust test CA")
            .build()
            .certificate
            .encoded
        return PandaryPairingPayload(
            origin = "https://pandary.example.test",
            instanceId = "018f159f-7ce2-7dc1-b15e-4c4f96a20613",
            caDer = certificate,
            caSha256 = MessageDigest.getInstance("SHA-256").digest(certificate),
        )
    }
}
