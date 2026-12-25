package io.github.lukaszliniewicz.pandary.ui.screens

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.Logout
import androidx.compose.material.icons.rounded.Refresh
import androidx.compose.material3.Button
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import io.github.lukaszliniewicz.pandary.discovery.ServerDiscoveryState
import io.github.lukaszliniewicz.pandary.sync.PrinterServerState
import io.github.lukaszliniewicz.pandary.text.Translations
import io.github.lukaszliniewicz.pandary.text.t
import io.github.lukaszliniewicz.pandary.ui.theme.PandaryDesign
import java.text.DateFormat
import java.util.Date

@Composable
internal fun ServerConnectionCard(
    state: PrinterServerState,
    discoveryState: ServerDiscoveryState,
    onConnect: () -> Unit,
    onScanPairingQr: () -> Unit,
    onSearchNearbyServers: () -> Unit,
    onChangePassword: () -> Unit,
    onSync: () -> Unit,
    onDisconnect: () -> Unit,
) {
    val busy = state.status in setOf("connecting", "syncing", "switching_workspace")
    Card(colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surface)) {
        Column(
            modifier = Modifier.padding(14.dp),
            verticalArrangement = Arrangement.spacedBy(7.dp),
        ) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Column(modifier = Modifier.weight(1f)) {
                    Text(t("Pandary account"), fontWeight = FontWeight.SemiBold)
                    Text(
                        if (state.authenticated) {
                            state.accountEmail.orEmpty()
                        } else {
                            t(
                                "Sign in for shared search and sync; capture remains available offline",
                            )
                        },
                        color = PandaryDesign.colors.muted,
                        fontSize = 11.sp,
                    )
                }
                Text(
                    serverConnectionStatus(state).uppercase(),
                    color = serverConnectionStatusColor(state),
                    fontSize = 9.sp,
                    fontWeight = FontWeight.Bold,
                )
            }
            if (state.serverUrl.isNotBlank()) {
                Text(
                    state.serverUrl,
                    color = PandaryDesign.colors.muted,
                    fontFamily = FontFamily.Monospace,
                    fontSize = 9.sp,
                    maxLines = 1,
                    overflow = TextOverflow.Ellipsis,
                )
            }
            state.lastSyncAt?.let { timestamp ->
                Text(
                    t(
                        "Last synchronized {time}",
                        "time" to DateFormat.getDateTimeInstance(
                            DateFormat.DEFAULT,
                            DateFormat.DEFAULT,
                            Translations.locale,
                        ).format(Date(timestamp)),
                    ),
                    color = PandaryDesign.colors.muted,
                    fontSize = 10.sp,
                )
            }
            state.lastError?.let { error ->
                Text(error, color = MaterialTheme.colorScheme.error, fontSize = 10.sp)
            }
            if (!state.authenticated) {
                Text(
                    t(
                        "Nearby search finds advertised internal-LAN servers. Domain servers are connected by connection QR or exact public HTTPS address. Use Connect server to select a remembered paired server.",
                    ),
                    color = PandaryDesign.colors.muted,
                    fontSize = 10.sp,
                )
                when {
                    discoveryState.scanning -> Row(
                        verticalAlignment = Alignment.CenterVertically,
                        horizontalArrangement = Arrangement.spacedBy(8.dp),
                    ) {
                        CircularProgressIndicator(
                            modifier = Modifier.size(15.dp),
                            strokeWidth = 2.dp,
                        )
                        Text(
                            t("Looking for nearby servers…"),
                            color = PandaryDesign.colors.muted,
                            fontSize = 10.sp,
                        )
                    }

                    discoveryState.credentialAuthorizedServers.isNotEmpty() -> Text(
                        t(
                            "{count, plural, one {# previously paired nearby server} other {# previously paired nearby servers}}",
                            "count" to discoveryState.credentialAuthorizedServers.size,
                        ),
                        color = PandaryDesign.colors.positive,
                        fontSize = 10.sp,
                    )

                    discoveryState.compatibleUntrustedServers.isNotEmpty() -> Text(
                        t(
                            "{count, plural, one {# compatible nearby server needs manual trust} other {# compatible nearby servers need manual trust}}",
                            "count" to discoveryState.compatibleUntrustedServers.size,
                        ),
                        color = PandaryDesign.colors.muted,
                        fontSize = 10.sp,
                    )

                    discoveryState.detail != null -> Text(
                        discoveryState.detail,
                        color = PandaryDesign.colors.muted,
                        fontSize = 10.sp,
                    )
                }
                Column(verticalArrangement = Arrangement.spacedBy(2.dp)) {
                    Button(
                        modifier = Modifier
                            .fillMaxWidth()
                            .testTag("scan-pairing-qr-from-account"),
                        enabled = !busy,
                        onClick = onScanPairingQr,
                    ) {
                        Text(t("Scan connection QR"))
                    }
                    OutlinedButton(
                        modifier = Modifier
                            .fillMaxWidth()
                            .testTag("connect-server"),
                        enabled = !busy,
                        onClick = onConnect,
                    ) {
                        Text(t("Connect server"))
                    }
                    TextButton(
                        modifier = Modifier
                            .fillMaxWidth()
                            .testTag("search-nearby-servers"),
                        enabled = !busy && !discoveryState.scanning,
                        onClick = onSearchNearbyServers,
                    ) {
                        Icon(
                            Icons.Rounded.Refresh,
                            contentDescription = null,
                            modifier = Modifier.size(16.dp),
                        )
                        Spacer(Modifier.width(4.dp))
                        Text(t("Search nearby servers"))
                    }
                }
            } else {
                if (state.mustChangePassword) {
                    Text(
                        t(
                            "This account has a temporary password. Change it before catalogue or queue synchronization can begin.",
                        ),
                        color = MaterialTheme.colorScheme.error,
                        fontSize = 10.sp,
                    )
                    Button(enabled = !busy, onClick = onChangePassword) {
                        Text(t("Change password"))
                    }
                } else {
                    Button(enabled = !busy, onClick = onSync) {
                        Icon(
                            Icons.Rounded.Refresh,
                            contentDescription = null,
                            modifier = Modifier.size(17.dp),
                        )
                        Spacer(Modifier.width(5.dp))
                        Text(if (busy) t("Working") else t("Sync now"))
                    }
                }
                HorizontalDivider(Modifier.padding(top = 3.dp))
                TextButton(
                    modifier = Modifier.testTag("account-sign-out"),
                    enabled = !busy,
                    onClick = onDisconnect,
                ) {
                    Icon(
                        Icons.AutoMirrored.Rounded.Logout,
                        contentDescription = null,
                        modifier = Modifier.size(16.dp),
                    )
                    Spacer(Modifier.width(4.dp))
                    Text(t("Sign out"))
                }
            }
        }
    }
}

/**
 * Plain words for the account connection. When a sync fails while the account is still
 * signed in, the error line explains the cause; the chip must not claim the account is
 * offline because a printer setting was rejected.
 */
internal fun serverConnectionStatus(state: PrinterServerState): String = when (state.status) {
    "connected" -> t("Connected")

    "connecting" -> t("Connecting")

    "syncing" -> t("Syncing")

    "switching_workspace" -> t("Switching")

    "password_change_required" -> t("Password needed")

    "offline" -> if (state.authenticated &&
        state.lastError != null
    ) {
        t("Sync issue")
    } else {
        t("Offline")
    }

    "error" -> t("Needs attention")

    "disconnected" -> t("Signed out")

    else -> state.status.replace('_', ' ').replaceFirstChar { it.titlecase() }
}

@Composable
private fun serverConnectionStatusColor(state: PrinterServerState) = when (state.status) {
    "connected" -> PandaryDesign.colors.positive

    "offline" -> if (state.authenticated && state.lastError != null) {
        PandaryDesign.colors.warning
    } else {
        PandaryDesign.colors.muted
    }

    "error", "password_change_required" -> PandaryDesign.colors.warning

    else -> PandaryDesign.colors.muted
}
