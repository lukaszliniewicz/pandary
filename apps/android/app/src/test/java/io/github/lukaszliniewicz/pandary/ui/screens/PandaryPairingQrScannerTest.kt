package io.github.lukaszliniewicz.pandary.ui.screens

import com.google.zxing.BarcodeFormat
import io.github.lukaszliniewicz.pandary.discovery.PandaryPairingPayload
import io.github.lukaszliniewicz.pandary.discovery.PandarySignInPayload
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

class PandaryPairingQrScannerTest {
    @Test
    fun acceptsBoundedPrivatePairingAndStrictPublicDomainConnectionText() {
        val pairingText = "pandary://pair/?v=1&origin=https%3A%2F%2Fpandary.local"
        val connectText = "pandary://connect/?v=1&origin=https%3A%2F%2Fpandary.example.test" +
            "&id=018f159f-7ce2-7dc1-b15e-4c4f96a20613&trust=platform"
        val signInText = PandarySignInPayload.platform(
            origin = "https://pandary.example.test",
            instanceId = "018f159f-7ce2-7dc1-b15e-4c4f96a20613",
            grant = "a".repeat(43),
            accountDisplayName = "Field Owner",
            workspaceDisplayName = "Field Lab",
        ).toUri()

        assertEquals(pairingText, acceptedPandaryPairingQrText(BarcodeFormat.QR_CODE, pairingText))
        assertEquals(connectText, acceptedPandaryPairingQrText(BarcodeFormat.QR_CODE, connectText))
        assertEquals(signInText, acceptedPandaryPairingQrText(BarcodeFormat.QR_CODE, signInText))
        assertNull(acceptedPandaryPairingQrText(BarcodeFormat.AZTEC, pairingText))
        assertNull(acceptedPandaryPairingQrText(BarcodeFormat.QR_CODE, "https://pandary.local"))
        assertNull(
            acceptedPandaryPairingQrText(
                BarcodeFormat.QR_CODE,
                connectText.replace("trust=platform", "trust=private"),
            ),
        )
        assertNull(
            acceptedPandaryPairingQrText(
                BarcodeFormat.QR_CODE,
                signInText.replace("&grant=", "&grant=short&grant="),
            ),
        )
        assertNull(
            acceptedPandaryPairingQrText(
                BarcodeFormat.QR_CODE,
                "pandary://pair/${"x".repeat(PandaryPairingPayload.MAX_PAIRING_URI_BYTES)}",
            ),
        )
    }
}
