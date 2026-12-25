package io.github.lukaszliniewicz.pandary.ui.screens

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalUriHandler
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import io.github.lukaszliniewicz.pandary.sync.AccountDevice
import io.github.lukaszliniewicz.pandary.sync.AccountSecuritySnapshot
import io.github.lukaszliniewicz.pandary.sync.AccountSession
import io.github.lukaszliniewicz.pandary.text.Translations
import io.github.lukaszliniewicz.pandary.text.t
import io.github.lukaszliniewicz.pandary.ui.AccountSecurityUiState
import io.github.lukaszliniewicz.pandary.ui.components.HelpButton
import io.github.lukaszliniewicz.pandary.ui.theme.PandaryDesign
import java.time.Instant
import java.time.ZoneId
import java.time.format.DateTimeFormatter

private sealed interface AccountRevokeTarget {
    val id: String
    val label: String

    data class Session(override val id: String, override val label: String) : AccountRevokeTarget

    data class Device(override val id: String, override val label: String) : AccountRevokeTarget
}

@Composable
fun AccountSecurityCard(
    state: AccountSecurityUiState,
    onRefresh: () -> Unit,
    onRevokeSession: (String) -> Unit,
    onRevokeDevice: (String) -> Unit,
    serverUrl: String = "",
) {
    var showDevices by rememberSaveable { mutableStateOf(false) }
    var revokeTarget by remember { mutableStateOf<AccountRevokeTarget?>(null) }
    val uriHandler = LocalUriHandler.current
    Card(
        colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surface),
    ) {
        Column(
            modifier = Modifier
                .fillMaxWidth()
                .padding(14.dp),
            verticalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            Row(
                modifier = Modifier.fillMaxWidth(),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.SpaceBetween,
            ) {
                Row(
                    modifier = Modifier.weight(1f),
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    Text(t("Signed-in devices"), fontWeight = FontWeight.SemiBold)
                    HelpButton(
                        title = t("Signing in"),
                        text = t(
                            "Signing out keeps unsent captures on this phone. The phone stays signed in while it is used at least once every 90 days, and the session is stored with Android Keystore.",
                        ),
                    )
                }
                TextButton(onClick = onRefresh, enabled = !state.loading) {
                    Text(t("Refresh"))
                }
            }
            when {
                state.loading && !state.loaded -> Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.Center,
                ) {
                    CircularProgressIndicator()
                }

                state.error != null -> {
                    Text(
                        state.error,
                        color = MaterialTheme.colorScheme.error,
                        fontSize = 11.sp,
                    )
                    TextButton(onClick = onRefresh, enabled = !state.loading) {
                        Text(t("Try again"))
                    }
                }

                state.loaded -> {
                    val count = activeSignInCount(state.snapshot)
                    Text(
                        t(
                            "Signed in on {count, plural, one {# device} other {# devices}}",
                            "count" to count,
                        ),
                        style = MaterialTheme.typography.bodyMedium,
                    )
                    if (serverUrl.isNotBlank()) {
                        TextButton(
                            modifier = Modifier.testTag("manage-devices-in-web-app"),
                            onClick = { uriHandler.openUri(accountWebUrl(serverUrl)) },
                        ) {
                            Text(t("Manage in the web app"))
                        }
                    }
                    TextButton(
                        modifier = Modifier.testTag("toggle-account-devices"),
                        onClick = { showDevices = !showDevices },
                    ) {
                        Text(if (showDevices) t("Hide devices") else t("Show devices"))
                    }
                    if (showDevices) {
                        AccountSessionList(
                            sessions = state.snapshot.sessions,
                            onRevoke = { session ->
                                revokeTarget = AccountRevokeTarget.Session(
                                    session.id,
                                    session.deviceName
                                        ?: sessionKindLabel(session.clientKind),
                                )
                            },
                        )
                        HorizontalDivider()
                        AccountDeviceList(
                            devices = state.snapshot.devices,
                            onRevoke = { device ->
                                revokeTarget = AccountRevokeTarget.Device(
                                    device.id,
                                    device.displayName,
                                )
                            },
                        )
                    }
                }
            }
        }
    }

    revokeTarget?.let { target ->
        AlertDialog(
            onDismissRequest = { revokeTarget = null },
            title = {
                Text(
                    if (target is AccountRevokeTarget.Device) {
                        t(
                            "Revoke device?",
                        )
                    } else {
                        t("End session?")
                    },
                )
            },
            text = {
                Text(
                    if (target is AccountRevokeTarget.Device) {
                        t(
                            "{label} will be signed out. All of its sessions in this workspace will end.",
                            "label" to target.label,
                        )
                    } else {
                        t(
                            "{label} will be signed out. Other sessions stay active.",
                            "label" to target.label,
                        )
                    },
                )
            },
            confirmButton = {
                TextButton(
                    modifier = Modifier.testTag("confirm-account-revocation"),
                    onClick = {
                        when (target) {
                            is AccountRevokeTarget.Device -> onRevokeDevice(target.id)
                            is AccountRevokeTarget.Session -> onRevokeSession(target.id)
                        }
                        revokeTarget = null
                    },
                ) { Text(t("Revoke")) }
            },
            dismissButton = {
                TextButton(onClick = { revokeTarget = null }) { Text(t("Cancel")) }
            },
        )
    }
}

/**
 * The account page counts sign-ins, one per session. Only when the server reports no
 * sessions at all does it fall back to registered devices.
 */
internal fun activeSignInCount(snapshot: AccountSecuritySnapshot): Int {
    val activeSessions = snapshot.sessions.count { it.revokedAt == null }
    if (snapshot.sessions.isEmpty()) return snapshot.devices.count { it.revokedAt == null }
    return activeSessions
}

/** Where the web app lets the same account manage its sessions and devices. */
internal fun accountWebUrl(serverUrl: String): String =
    serverUrl.trim().trimEnd('/') + "/account?tab=sessions"

private fun sessionKindLabel(clientKind: String): String = when (clientKind) {
    "web" -> t("web session")
    "mobile" -> t("mobile session")
    else -> t("{clientKind} session", "clientKind" to clientKind)
}

private fun platformLabel(platform: String): String = when (platform) {
    "web" -> t("web")
    "other" -> t("other")
    else -> platform
}

@Composable
private fun AccountSessionList(
    sessions: List<AccountSession>,
    onRevoke: (AccountSession) -> Unit,
) {
    val visible = sessions.sortedWith(
        compareBy<AccountSession> { it.revokedAt != null }.thenByDescending { it.createdAt },
    ).take(MAX_VISIBLE_ACCOUNT_RECORDS)
    Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
        Text(t("Sessions"), fontWeight = FontWeight.Medium, fontSize = 13.sp)
        if (visible.isEmpty()) {
            Text(t("No sessions reported."), color = PandaryDesign.colors.muted, fontSize = 11.sp)
        }
        visible.forEach { session ->
            AccountSecurityRow(
                title = session.deviceName ?: if (session.clientKind == "web") {
                    t("Web browser")
                } else {
                    t("Mobile session")
                },
                detail = when {
                    session.revokedAt != null -> t(
                        "Revoked {revokedAt}",
                        "revokedAt" to accountSecurityTime(session.revokedAt),
                    )

                    session.current -> t(
                        "This phone · expires {time}",
                        "time" to accountSecurityTime(
                            session.refreshExpiresAt ?: session.expiresAt,
                        ),
                    )

                    else -> t(
                        "Last used {time}",
                        "time" to accountSecurityTime(
                            session.lastUsedAt ?: session.createdAt,
                        ),
                    )
                },
                current = session.current,
                canRevoke = !session.current && session.revokedAt == null,
                onRevoke = { onRevoke(session) },
            )
        }
        HiddenAccountRecordCount(sessions.size - visible.size)
    }
}

@Composable
private fun AccountDeviceList(devices: List<AccountDevice>, onRevoke: (AccountDevice) -> Unit) {
    val visible = devices.sortedWith(
        compareBy<AccountDevice> { it.revokedAt != null }.thenByDescending { it.createdAt },
    ).take(MAX_VISIBLE_ACCOUNT_RECORDS)
    Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
        Text(t("Registered devices"), fontWeight = FontWeight.Medium, fontSize = 13.sp)
        if (visible.isEmpty()) {
            Text(t("No devices reported."), color = PandaryDesign.colors.muted, fontSize = 11.sp)
        }
        visible.forEach { device ->
            AccountSecurityRow(
                title = device.displayName,
                detail = when {
                    device.revokedAt != null -> t(
                        "Revoked {revokedAt}",
                        "revokedAt" to accountSecurityTime(device.revokedAt),
                    )

                    device.current -> t(
                        "This phone · {platform}",
                        "platform" to platformLabel(device.platform),
                    )

                    else -> t(
                        "{platform} · seen {time}",
                        "platform" to platformLabel(device.platform),
                        "time" to accountSecurityTime(
                            device.lastSeenAt ?: device.createdAt,
                        ),
                    )
                },
                current = device.current,
                canRevoke = !device.current && device.revokedAt == null,
                onRevoke = { onRevoke(device) },
            )
        }
        HiddenAccountRecordCount(devices.size - visible.size)
    }
}

@Composable
private fun AccountSecurityRow(
    title: String,
    detail: String,
    current: Boolean,
    canRevoke: Boolean,
    onRevoke: () -> Unit,
) {
    Row(
        modifier = Modifier.fillMaxWidth(),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(8.dp),
    ) {
        Column(modifier = Modifier.weight(1f)) {
            Text(title, fontWeight = FontWeight.Medium, fontSize = 12.sp, maxLines = 2)
            Text(detail, color = PandaryDesign.colors.muted, fontSize = 10.sp, maxLines = 2)
        }
        if (current) {
            Text(t("Current"), color = MaterialTheme.colorScheme.primary, fontSize = 10.sp)
        } else if (canRevoke) {
            TextButton(onClick = onRevoke) { Text(t("Revoke")) }
        }
    }
}

@Composable
private fun HiddenAccountRecordCount(count: Int) {
    if (count > 0) {
        Text(
            t(
                "{count, plural, one {# older record} other {# older records}} available in the web app",
                "count" to count,
            ),
            color = PandaryDesign.colors.muted,
            fontSize = 10.sp,
        )
    }
}

internal fun accountSecurityTime(value: Long): String = ACCOUNT_SECURITY_TIME_FORMATTER.format(
    Instant.ofEpochMilli(value),
)

private val ACCOUNT_SECURITY_TIME_FORMATTER: DateTimeFormatter
    get() = DateTimeFormatter
        .ofPattern("d MMM yyyy, HH:mm", Translations.locale)
        .withZone(ZoneId.systemDefault())

private const val MAX_VISIBLE_ACCOUNT_RECORDS = 6
