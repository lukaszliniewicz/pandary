package io.github.lukaszliniewicz.pandary.ui.screens

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import io.github.lukaszliniewicz.pandary.discovery.PandarySignInPayload
import io.github.lukaszliniewicz.pandary.discovery.ServerDiscoveryState
import io.github.lukaszliniewicz.pandary.sync.MobileBootstrapTarget
import io.github.lukaszliniewicz.pandary.sync.MobileLoginTrust
import io.github.lukaszliniewicz.pandary.sync.PrinterServerState
import io.github.lukaszliniewicz.pandary.text.t
import io.github.lukaszliniewicz.pandary.ui.AccountSecurityUiState
import io.github.lukaszliniewicz.pandary.ui.CredentialAttemptState
import io.github.lukaszliniewicz.pandary.ui.OwnerSetupUiState
import io.github.lukaszliniewicz.pandary.ui.WorkspaceSwitcherUiState
import io.github.lukaszliniewicz.pandary.ui.theme.PandaryDesign

@Composable
fun AccountScreen(
    serverState: PrinterServerState,
    serverDiscoveryState: ServerDiscoveryState,
    ownerSetupState: OwnerSetupUiState,
    accountSecurityState: AccountSecurityUiState,
    workspaceSwitcherState: WorkspaceSwitcherUiState = WorkspaceSwitcherUiState(),
    credentialAttempt: CredentialAttemptState = CredentialAttemptState(),
    onLeaveCredentialAttempt: () -> Unit = {},
    onConnectServer: (String, String, String, String?, String?, MobileLoginTrust, String?) -> Unit,
    onRedeemServerPairingGrant: (PandarySignInPayload) -> Unit = {},
    onRemovePrivateCaPairing: (String, String?) -> Unit,
    onStartServerDiscovery: () -> Unit,
    onStopServerDiscovery: () -> Unit,
    onChangeServerPassword: (String, String) -> Unit,
    onSyncServer: () -> Unit,
    onDisconnectServer: () -> Unit,
    onRefreshAccountSecurity: () -> Unit,
    onRefreshAccountWorkspaces: () -> Unit = {},
    onSwitchAccountWorkspace: (String) -> Unit = {},
    onRevokeAccountSession: (String) -> Unit,
    onRevokeAccountDevice: (String) -> Unit,
    onInspectOwnerSetup: (MobileBootstrapTarget) -> Unit,
    onRefreshOwnerSetup: () -> Unit,
    onSubmitOwnerSetup: (String, String, String, String, String?) -> Unit,
    onClearOwnerSetup: () -> Unit,
) {
    var showLogin by rememberSaveable { mutableStateOf(false) }
    var showPasswordChange by rememberSaveable { mutableStateOf(false) }
    var loginInitialTarget by remember { mutableStateOf<MobileBootstrapTarget?>(null) }
    var loginLaunchMode by remember { mutableStateOf(ServerLoginLaunchMode.Manual) }
    var pendingWorkspaceId by rememberSaveable { mutableStateOf<String?>(null) }

    fun closeCredentialDialogs() {
        showLogin = false
        showPasswordChange = false
        loginInitialTarget = null
        loginLaunchMode = ServerLoginLaunchMode.Manual
        onLeaveCredentialAttempt()
    }
    LaunchedEffect(credentialAttempt.succeeded) {
        if (credentialAttempt.succeeded) closeCredentialDialogs()
    }
    // The open form is saved state, so it can come back after the app was closed mid-sign-in.
    LaunchedEffect(serverState.authenticated) {
        if (serverState.authenticated && !credentialAttempt.running) showLogin = false
    }
    DisposableEffect(serverState.authenticated) {
        if (!serverState.authenticated) onStartServerDiscovery()
        onDispose(onStopServerDiscovery)
    }
    LaunchedEffect(serverState.authenticated, ownerSetupState.target) {
        if (serverState.authenticated && ownerSetupState.target != null) {
            onClearOwnerSetup()
        }
    }
    LaunchedEffect(
        serverState.authenticated,
        serverState.accountId,
        serverState.workspaceId,
    ) {
        if (serverState.authenticated) {
            onRefreshAccountSecurity()
            onRefreshAccountWorkspaces()
        }
    }

    LazyColumn(
        modifier = Modifier.padding(horizontal = 16.dp),
        contentPadding = androidx.compose.foundation.layout.PaddingValues(vertical = 12.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        item {
            ServerConnectionCard(
                state = serverState,
                discoveryState = serverDiscoveryState,
                onConnect = {
                    loginInitialTarget = null
                    loginLaunchMode = ServerLoginLaunchMode.Manual
                    showLogin = true
                },
                onScanPairingQr = {
                    loginInitialTarget = null
                    loginLaunchMode = ServerLoginLaunchMode.PairingQr
                    showLogin = true
                },
                onSearchNearbyServers = onStartServerDiscovery,
                onChangePassword = { showPasswordChange = true },
                onSync = onSyncServer,
                onDisconnect = onDisconnectServer,
            )
        }
        if (serverState.authenticated) {
            item {
                if (workspaceSwitcherState.memberships.size > 1) {
                    WorkspaceSwitcherCard(
                        state = workspaceSwitcherState,
                        onRefresh = onRefreshAccountWorkspaces,
                        onSwitch = { pendingWorkspaceId = it },
                    )
                } else {
                    WorkspaceSummaryLine(
                        name = workspaceSwitcherState.memberships.singleOrNull()?.name
                            ?: serverState.workspaceName,
                        role = workspaceSwitcherState.memberships.singleOrNull()?.role
                            ?: serverState.role,
                    )
                }
            }
            item {
                AccountSecurityCard(
                    state = accountSecurityState,
                    serverUrl = serverState.serverUrl,
                    onRefresh = onRefreshAccountSecurity,
                    onRevokeSession = onRevokeAccountSession,
                    onRevokeDevice = onRevokeAccountDevice,
                )
            }
        }
        item { Spacer(Modifier.height(18.dp)) }
    }

    if (showLogin) {
        ServerLoginDialog(
            state = serverState,
            discoveryState = serverDiscoveryState,
            initialTarget = loginInitialTarget,
            initialLaunchMode = loginLaunchMode,
            onScan = onStartServerDiscovery,
            onLaunchModeConsumed = { loginLaunchMode = ServerLoginLaunchMode.Manual },
            attempt = credentialAttempt,
            onDismiss = ::closeCredentialDialogs,
            onConnect = onConnectServer,
            onRedeemPairingGrant = onRedeemServerPairingGrant,
            onRemovePrivateCaPairing = onRemovePrivateCaPairing,
            onCheckOwnerSetup = { target ->
                closeCredentialDialogs()
                onInspectOwnerSetup(target)
            },
        )
    }
    if (ownerSetupState.target != null && !serverState.authenticated) {
        OwnerSetupDialog(
            state = ownerSetupState,
            onDismiss = {
                onClearOwnerSetup()
            },
            onRefresh = onRefreshOwnerSetup,
            onSubmit = onSubmitOwnerSetup,
            onSignIn = { target ->
                onClearOwnerSetup()
                loginInitialTarget = target
                loginLaunchMode = ServerLoginLaunchMode.Manual
                showLogin = true
            },
        )
    }
    if (showPasswordChange) {
        ServerPasswordChangeDialog(
            attempt = credentialAttempt,
            onDismiss = ::closeCredentialDialogs,
            onChange = onChangeServerPassword,
        )
    }
    pendingWorkspaceId?.let { workspaceId ->
        workspaceSwitcherState.memberships.singleOrNull { it.id == workspaceId }?.let { target ->
            AlertDialog(
                onDismissRequest = { pendingWorkspaceId = null },
                title = { Text(t("Switch to {name}?", "name" to target.name)) },
                text = {
                    Text(
                        t(
                            "Pandary will show this workspace's places, catalogue, queues, and printing setup. Work waiting in the current workspace stays separate.",
                        ),
                    )
                },
                confirmButton = {
                    Button(
                        onClick = {
                            pendingWorkspaceId = null
                            onSwitchAccountWorkspace(workspaceId)
                        },
                    ) { Text(t("Switch workspace")) }
                },
                dismissButton = {
                    TextButton(onClick = { pendingWorkspaceId = null }) { Text(t("Cancel")) }
                },
            )
        }
    }
}

@Composable
private fun WorkspaceSummaryLine(name: String?, role: String?) {
    if (name.isNullOrBlank()) return
    val label = role?.takeIf(String::isNotBlank)?.let { roleName ->
        t("Workspace: {name} ({role})", "name" to name, "role" to roleLabel(roleName))
    } ?: t("Workspace: {name}", "name" to name)
    Text(
        label,
        color = PandaryDesign.colors.muted,
        fontSize = 12.sp,
        modifier = Modifier.padding(horizontal = 4.dp),
    )
}

private fun roleLabel(role: String): String = when (role) {
    "owner" -> t("owner")
    "admin" -> t("admin")
    "member" -> t("member")
    else -> role
}

private fun roleTitle(role: String): String = when (role) {
    "owner" -> t("Owner")
    "admin" -> t("Admin")
    "member" -> t("Member")
    else -> role.replaceFirstChar { it.titlecase() }
}

@Composable
internal fun WorkspaceSwitcherCard(
    state: WorkspaceSwitcherUiState,
    onRefresh: () -> Unit,
    onSwitch: (String) -> Unit,
) {
    Card(
        colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surface),
    ) {
        Column(
            modifier = Modifier
                .fillMaxWidth()
                .padding(14.dp),
            verticalArrangement = Arrangement.spacedBy(10.dp),
        ) {
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.spacedBy(10.dp),
            ) {
                Column(Modifier.weight(1f)) {
                    Text(t("Workspace"), fontWeight = FontWeight.SemiBold)
                    Text(
                        t("Choose which workspace this phone shows."),
                        color = PandaryDesign.colors.muted,
                        fontSize = 11.sp,
                    )
                }
                OutlinedButton(
                    onClick = onRefresh,
                    enabled = !state.loading && state.switchingWorkspaceId == null,
                ) { Text(t("Refresh")) }
            }
            if (state.loading && !state.loaded) {
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    CircularProgressIndicator(Modifier.size(18.dp), strokeWidth = 2.dp)
                    Text(t("Loading workspaces…"), color = PandaryDesign.colors.muted)
                }
            }
            state.error?.let { error ->
                Text(error, color = MaterialTheme.colorScheme.error, fontSize = 11.sp)
            }
            state.memberships.forEach { membership ->
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.spacedBy(10.dp),
                ) {
                    Column(Modifier.weight(1f)) {
                        Text(membership.name, fontWeight = FontWeight.Medium)
                        Text(
                            if (membership.current) {
                                t("Current · {role}", "role" to roleLabel(membership.role))
                            } else {
                                roleTitle(membership.role)
                            },
                            color = PandaryDesign.colors.muted,
                            fontSize = 11.sp,
                        )
                    }
                    if (membership.current) {
                        Text(
                            t("Active"),
                            color = MaterialTheme.colorScheme.primary,
                            fontWeight = FontWeight.Medium,
                        )
                    } else {
                        Button(
                            onClick = { onSwitch(membership.id) },
                            enabled = state.switchingWorkspaceId == null,
                        ) {
                            if (state.switchingWorkspaceId == membership.id) {
                                CircularProgressIndicator(Modifier.size(16.dp), strokeWidth = 2.dp)
                            } else {
                                Text(t("Switch"))
                            }
                        }
                    }
                }
            }
        }
    }
}
