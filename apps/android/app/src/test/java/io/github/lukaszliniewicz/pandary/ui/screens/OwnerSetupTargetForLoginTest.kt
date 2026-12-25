package io.github.lukaszliniewicz.pandary.ui.screens

import io.github.lukaszliniewicz.pandary.discovery.PandaryPairingPayload
import io.github.lukaszliniewicz.pandary.sync.MobileBootstrapTarget
import io.github.lukaszliniewicz.pandary.sync.MobileLoginTrust
import java.security.MessageDigest
import java.util.UUID
import okhttp3.tls.HeldCertificate
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class OwnerSetupTargetForLoginTest {
    @Test
    fun onlyConfirmedExactNewPairingCreatesNewPairingTarget() {
        val pairing = pairingFor(ORIGIN, INSTALLATION_ID)

        assertNull(
            ownerSetupTargetForLogin(
                serverUrl = ORIGIN,
                expectedInstanceId = INSTALLATION_ID,
                pairingPayload = pairing.toUri(),
                pairingConfirmed = false,
                selectedStoredOrigin = null,
                selectedStoredInstanceId = null,
                manualPublicOrigin = null,
            ),
        )

        val target = ownerSetupTargetForLogin(
            serverUrl = ORIGIN,
            expectedInstanceId = INSTALLATION_ID,
            pairingPayload = pairing.toUri(),
            pairingConfirmed = true,
            selectedStoredOrigin = null,
            selectedStoredInstanceId = null,
            manualPublicOrigin = null,
        )

        assertTrue(target is MobileBootstrapTarget.NewPairing)
        target as MobileBootstrapTarget.NewPairing
        assertEquals(ORIGIN, target.origin)
        assertEquals(INSTALLATION_ID, target.expectedInstanceId)
    }

    @Test
    fun selectedStoredPairingAndManualPublicPkiHaveDistinctAdmissionPaths() {
        val stored = ownerSetupTargetForLogin(
            serverUrl = ORIGIN,
            expectedInstanceId = INSTALLATION_ID,
            pairingPayload = "",
            pairingConfirmed = false,
            selectedStoredOrigin = ORIGIN,
            selectedStoredInstanceId = INSTALLATION_ID,
            manualPublicOrigin = null,
        )
        assertEquals(MobileBootstrapTarget.StoredPairing(ORIGIN, INSTALLATION_ID), stored)
        assertEquals(MobileLoginTrust.ExistingPairingOrPlatform, mobileLoginTrustFor(stored))

        val publicPki = ownerSetupTargetForLogin(
            serverUrl = "https://pandary.example.test",
            expectedInstanceId = null,
            pairingPayload = "",
            pairingConfirmed = false,
            selectedStoredOrigin = null,
            selectedStoredInstanceId = null,
            manualPublicOrigin = "https://pandary.example.test",
        )
        assertEquals(MobileBootstrapTarget.PublicPki("https://pandary.example.test"), publicPki)
        assertEquals(MobileLoginTrust.PlatformPki, mobileLoginTrustFor(publicPki))
    }

    @Test
    fun publicDomainIdentityUsesOnlyTheExistingExactPublicPkiAdmissionPath() {
        val target = ownerSetupTargetForLogin(
            serverUrl = ORIGIN,
            expectedInstanceId = INSTALLATION_ID,
            pairingPayload = "",
            pairingConfirmed = false,
            selectedStoredOrigin = null,
            selectedStoredInstanceId = null,
            manualPublicOrigin = ORIGIN,
        )

        assertEquals(MobileBootstrapTarget.PublicPki(ORIGIN, INSTALLATION_ID), target)
        assertEquals(MobileLoginTrust.PlatformPki, mobileLoginTrustFor(target))
        assertNull(
            ownerSetupTargetForLogin(
                serverUrl = ORIGIN,
                expectedInstanceId = INSTALLATION_ID,
                pairingPayload = "",
                pairingConfirmed = false,
                selectedStoredOrigin = null,
                selectedStoredInstanceId = null,
                manualPublicOrigin = "https://different.example.test",
            ),
        )
    }

    @Test
    fun manualPublicOriginSurvivesPairingPasteAndClearButPairingStillHasPriority() {
        val pairing = pairingFor(ORIGIN, INSTALLATION_ID)
        val whilePasted = ownerSetupTargetForLogin(
            serverUrl = ORIGIN,
            expectedInstanceId = INSTALLATION_ID,
            pairingPayload = pairing.toUri(),
            pairingConfirmed = true,
            selectedStoredOrigin = null,
            selectedStoredInstanceId = null,
            manualPublicOrigin = ORIGIN,
        )
        assertTrue(whilePasted is MobileBootstrapTarget.NewPairing)

        val afterClearing = ownerSetupTargetForLogin(
            serverUrl = ORIGIN,
            expectedInstanceId = null,
            pairingPayload = "",
            pairingConfirmed = false,
            selectedStoredOrigin = null,
            selectedStoredInstanceId = null,
            manualPublicOrigin = ORIGIN,
        )
        assertEquals(MobileBootstrapTarget.PublicPki(ORIGIN), afterClearing)
    }

    @Test
    fun debugHttpInvalidPairingAndMismatchedSelectedIdentityCannotEnterOwnerSetup() {
        assertNull(
            ownerSetupTargetForLogin(
                serverUrl = "http://192.168.1.20:8080",
                expectedInstanceId = INSTALLATION_ID,
                pairingPayload = "",
                pairingConfirmed = false,
                selectedStoredOrigin = "http://192.168.1.20:8080",
                selectedStoredInstanceId = INSTALLATION_ID,
                manualPublicOrigin = null,
            ),
        )
        assertNull(
            ownerSetupTargetForLogin(
                serverUrl = ORIGIN,
                expectedInstanceId = INSTALLATION_ID,
                pairingPayload = "not-a-pairing-code",
                pairingConfirmed = true,
                selectedStoredOrigin = null,
                selectedStoredInstanceId = null,
                manualPublicOrigin = null,
            ),
        )
        assertNull(
            ownerSetupTargetForLogin(
                serverUrl = ORIGIN,
                expectedInstanceId = INSTALLATION_ID,
                pairingPayload = "",
                pairingConfirmed = false,
                selectedStoredOrigin = ORIGIN,
                selectedStoredInstanceId = UUID.randomUUID().toString(),
                manualPublicOrigin = null,
            ),
        )
    }

    private fun pairingFor(origin: String, instanceId: String): PandaryPairingPayload {
        val certificate = HeldCertificate.Builder()
            .certificateAuthority(0)
            .commonName("Pandary owner setup test CA")
            .build()
            .certificate
            .encoded
        return PandaryPairingPayload(
            origin = origin,
            instanceId = instanceId,
            caDer = certificate,
            caSha256 = MessageDigest.getInstance("SHA-256").digest(certificate),
        )
    }

    private companion object {
        const val ORIGIN = "https://pandary.example.test"
        const val INSTALLATION_ID = "018f159f-7ce2-7dc1-b15e-4c4f96a20613"
    }
}
