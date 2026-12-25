package io.github.lukaszliniewicz.pandary.ui.screens

import io.github.lukaszliniewicz.pandary.discovery.PandaryPairingPayload
import io.github.lukaszliniewicz.pandary.sync.MobileBootstrapTarget
import io.github.lukaszliniewicz.pandary.sync.MobileLoginTrust
import io.github.lukaszliniewicz.pandary.sync.PandaryPrinterApi
import okhttp3.HttpUrl.Companion.toHttpUrl

/**
 * This conversion is intentionally the only UI admission path to first-owner
 * setup. Compatibility discovery never appears in its inputs, debug HTTP is
 * rejected, and a private CA payload needs explicit confirmation first.
 */
internal fun ownerSetupTargetForLogin(
    serverUrl: String,
    expectedInstanceId: String?,
    pairingPayload: String,
    pairingConfirmed: Boolean,
    selectedStoredOrigin: String?,
    selectedStoredInstanceId: String?,
    manualPublicOrigin: String?,
): MobileBootstrapTarget? {
    val origin = normalizedHttpsOriginOrNull(serverUrl) ?: return null
    val normalizedPairing = pairingPayload.trim()
    if (normalizedPairing.isNotEmpty()) {
        val pairing = runCatching { PandaryPairingPayload.parse(normalizedPairing) }.getOrNull()
            ?: return null
        if (
            pairingConfirmed &&
            pairing.origin.equals(origin, ignoreCase = true) &&
            (
                expectedInstanceId == null ||
                    pairing.instanceId.equals(expectedInstanceId, ignoreCase = true)
                )
        ) {
            return MobileBootstrapTarget.NewPairing(
                origin = origin,
                pairingPayload = normalizedPairing,
                expectedInstanceId = pairing.instanceId,
            )
        }
        return null
    }
    if (
        selectedStoredOrigin?.let(
            ::normalizedHttpsOriginOrNull,
        )?.equals(origin, ignoreCase = true) ==
        true &&
        !selectedStoredInstanceId.isNullOrBlank() &&
        expectedInstanceId.equals(selectedStoredInstanceId, ignoreCase = true)
    ) {
        return MobileBootstrapTarget.StoredPairing(origin, selectedStoredInstanceId)
    }
    return if (
        manualPublicOrigin?.let(::normalizedHttpsOriginOrNull)?.equals(origin, ignoreCase = true) ==
        true
    ) {
        MobileBootstrapTarget.PublicPki(origin, expectedInstanceId)
    } else {
        null
    }
}

/** Public-origin admission must retain its platform-PKI selection through sign-in. */
internal fun mobileLoginTrustFor(target: MobileBootstrapTarget?): MobileLoginTrust = when (target) {
    is MobileBootstrapTarget.PublicPki -> MobileLoginTrust.PlatformPki
    else -> MobileLoginTrust.ExistingPairingOrPlatform
}

internal fun normalizedHttpsOriginOrNull(value: String): String? = runCatching {
    PandaryPrinterApi.normalizeServerUrl(value).takeIf { normalized ->
        normalized.toHttpUrl().let { parsed ->
            parsed.scheme == "https" && parsed.encodedPath in listOf("", "/")
        }
    }
}.getOrNull()

internal fun MobileBootstrapTarget?.expectedInstanceId(): String? = when (this) {
    is MobileBootstrapTarget.StoredPairing -> instanceId
    is MobileBootstrapTarget.NewPairing -> expectedInstanceId
    is MobileBootstrapTarget.PublicPki -> expectedInstanceId
    null -> null
}
