package io.github.lukaszliniewicz.pandary.ui.screens

internal enum class ServerLoginLaunchMode {
    Manual,
    PairingQr,
}

/**
 * A pairing-QR route is deliberately one-shot: it is consumed before requesting the
 * dialog-owned scanner, so a later manual connection cannot reopen the camera.
 */
internal fun consumeServerLoginLaunchMode(
    launchMode: ServerLoginLaunchMode,
    onLaunchModeConsumed: () -> Unit,
    onRequestPairingQrScanner: () -> Unit,
) {
    if (launchMode == ServerLoginLaunchMode.PairingQr) {
        onLaunchModeConsumed()
        onRequestPairingQrScanner()
    }
}
