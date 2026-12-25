package io.github.lukaszliniewicz.pandary.ui.screens

import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.ui.Modifier
import com.google.zxing.BarcodeFormat
import io.github.lukaszliniewicz.pandary.discovery.PandaryConnectPayload
import io.github.lukaszliniewicz.pandary.discovery.PandaryPairingPayload
import io.github.lukaszliniewicz.pandary.discovery.PandarySignInPayload
import io.github.lukaszliniewicz.pandary.media.QrCodeScanner
import java.util.concurrent.atomic.AtomicBoolean

private const val PAIRING_QR_PREFIX = "pandary://pair/"
private const val CONNECT_QR_PREFIX = "pandary://connect/"
private const val SIGN_IN_QR_PREFIX = "pandary://signin/"

/**
 * Keep camera transport deliberately untrusted: a private pairing payload may
 * only fill its existing field, while a public connection payload must parse
 * completely before it can select the existing public-PKI path.
 */
internal fun acceptedPandaryPairingQrText(format: BarcodeFormat, text: String?): String? {
    if (format != BarcodeFormat.QR_CODE || text == null) return null
    if (text.toByteArray(Charsets.UTF_8).size >
        PandaryPairingPayload.MAX_PAIRING_URI_BYTES
    ) {
        return null
    }
    return when {
        text.startsWith(PAIRING_QR_PREFIX) -> text

        text.startsWith(CONNECT_QR_PREFIX) &&
            runCatching { PandaryConnectPayload.parse(text) }.isSuccess -> text

        text.startsWith(SIGN_IN_QR_PREFIX) &&
            runCatching { PandarySignInPayload.parse(text) }.isSuccess -> text

        else -> null
    }
}

@Composable
internal fun PandaryPairingQrPreview(
    onPairingText: (String) -> Unit,
    onUnavailable: () -> Unit,
    modifier: Modifier = Modifier,
) {
    val latestOnPairingText by rememberUpdatedState(onPairingText)
    // The first accepted code wins; the shared scanner may repeat the same code later.
    val delivered = remember { AtomicBoolean(false) }
    QrCodeScanner(
        onCode = { text ->
            val accepted = acceptedPandaryPairingQrText(BarcodeFormat.QR_CODE, text)
            if (accepted != null && delivered.compareAndSet(false, true)) {
                latestOnPairingText(accepted)
            }
        },
        modifier = modifier,
        onUnavailable = onUnavailable,
    )
}
