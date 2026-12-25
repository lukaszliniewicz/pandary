package io.github.lukaszliniewicz.pandary.ui.screens

import android.Manifest
import android.content.pm.PackageManager
import android.content.res.Configuration
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.relocation.BringIntoViewRequester
import androidx.compose.foundation.relocation.bringIntoViewRequester
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Visibility
import androidx.compose.material.icons.rounded.VisibilityOff
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.focus.onFocusChanged
import androidx.compose.ui.platform.LocalConfiguration
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.text.input.VisualTransformation
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.core.content.ContextCompat
import io.github.lukaszliniewicz.pandary.BuildConfig
import io.github.lukaszliniewicz.pandary.discovery.PandaryConnectPayload
import io.github.lukaszliniewicz.pandary.discovery.PandaryPairingPayload
import io.github.lukaszliniewicz.pandary.discovery.PandarySignInPayload
import io.github.lukaszliniewicz.pandary.discovery.ServerDiscoveryState
import io.github.lukaszliniewicz.pandary.discovery.readBoundedPairingText
import io.github.lukaszliniewicz.pandary.sync.MobileBootstrapTarget
import io.github.lukaszliniewicz.pandary.sync.MobileLoginTrust
import io.github.lukaszliniewicz.pandary.sync.PrinterServerState
import io.github.lukaszliniewicz.pandary.text.t
import io.github.lukaszliniewicz.pandary.ui.CredentialAttemptState
import io.github.lukaszliniewicz.pandary.ui.components.CheckboxRow
import io.github.lukaszliniewicz.pandary.ui.theme.PandaryDesign

@Composable
internal fun ServerLoginDialog(
    state: PrinterServerState,
    discoveryState: ServerDiscoveryState,
    initialTarget: MobileBootstrapTarget? = null,
    initialLaunchMode: ServerLoginLaunchMode = ServerLoginLaunchMode.Manual,
    attempt: CredentialAttemptState = CredentialAttemptState(),
    onScan: () -> Unit,
    onLaunchModeConsumed: () -> Unit = {},
    onDismiss: () -> Unit,
    /** Address, email, password, installation, pairing, trust, and a code once asked for. */
    onConnect: (String, String, String, String?, String?, MobileLoginTrust, String?) -> Unit,
    onRedeemPairingGrant: (PandarySignInPayload) -> Unit = {},
    onRemovePrivateCaPairing: (String, String?) -> Unit,
    onCheckOwnerSetup: (MobileBootstrapTarget) -> Unit = {},
) {
    // Seeded once: the server state is reset while signing in, which must not clear the form.
    var serverUrl by rememberSaveable(initialTarget) {
        mutableStateOf(initialTarget?.origin ?: state.serverUrl)
    }
    var expectedInstanceId by rememberSaveable(initialTarget) {
        mutableStateOf(initialTarget.expectedInstanceId())
    }
    var selectedStoredOrigin by rememberSaveable(initialTarget) {
        mutableStateOf((initialTarget as? MobileBootstrapTarget.StoredPairing)?.origin)
    }
    var selectedStoredInstanceId by rememberSaveable(initialTarget) {
        mutableStateOf((initialTarget as? MobileBootstrapTarget.StoredPairing)?.instanceId)
    }
    var manualPublicOrigin by rememberSaveable(initialTarget) {
        mutableStateOf((initialTarget as? MobileBootstrapTarget.PublicPki)?.origin)
    }
    var email by rememberSaveable(initialTarget) {
        mutableStateOf(state.accountEmail.orEmpty())
    }
    var password by remember(initialTarget) { mutableStateOf("") }
    var passwordVisible by rememberSaveable(initialTarget) { mutableStateOf(false) }
    var pairingCode by rememberSaveable(initialTarget) {
        mutableStateOf(
            (initialTarget as? MobileBootstrapTarget.NewPairing)?.pairingPayload.orEmpty(),
        )
    }
    var pairingConfirmed by rememberSaveable(initialTarget) { mutableStateOf(false) }
    var showPairingQrScanner by rememberSaveable { mutableStateOf(false) }
    var pairingQrScannerMessage by rememberSaveable { mutableStateOf<String?>(null) }
    var pendingSignInPayload by remember { mutableStateOf<PandarySignInPayload?>(null) }
    val loginScrollState = rememberScrollState()
    val serverUrlRequester = remember { BringIntoViewRequester() }
    val pairingCodeRequester = remember { BringIntoViewRequester() }
    val emailRequester = remember { BringIntoViewRequester() }
    val passwordRequester = remember { BringIntoViewRequester() }
    var focusedLoginRequester by remember { mutableStateOf<BringIntoViewRequester?>(null) }
    var showConnectionOptions by rememberSaveable {
        mutableStateOf(initialTarget is MobileBootstrapTarget.NewPairing)
    }
    val context = LocalContext.current
    val configuration = LocalConfiguration.current
    val isLandscape = configuration.orientation == Configuration.ORIENTATION_LANDSCAPE
    // AlertDialog reserves its action row after the text slot. At large portrait font scales,
    // the regular body cap can otherwise extend beneath that fixed row before scrolling starts.
    val loginBodyMaxHeight = if (!isLandscape && configuration.fontScale >= 1.3f) {
        180.dp
    } else {
        260.dp
    }
    val cameraPermissionLauncher = rememberLauncherForActivityResult(
        ActivityResultContracts.RequestPermission(),
    ) { granted ->
        if (granted) {
            showPairingQrScanner = true
        } else {
            pairingQrScannerMessage =
                t("Camera permission was not granted. Paste or import the pairing code instead.")
        }
    }
    fun requestPairingQrScanner() {
        pairingQrScannerMessage = null
        when {
            !context.packageManager.hasSystemFeature(PackageManager.FEATURE_CAMERA_ANY) -> {
                pairingQrScannerMessage =
                    t("This device has no camera. Paste or import the pairing code instead.")
            }

            ContextCompat.checkSelfPermission(context, Manifest.permission.CAMERA) ==
                PackageManager.PERMISSION_GRANTED -> {
                showPairingQrScanner = true
            }

            else -> cameraPermissionLauncher.launch(Manifest.permission.CAMERA)
        }
    }
    val pairingFilePicker =
        rememberLauncherForActivityResult(ActivityResultContracts.GetContent()) { uri ->
            if (uri != null) {
                pairingCode = runCatching {
                    context.contentResolver.openInputStream(uri)?.use { input ->
                        readBoundedPairingText(input)
                    }.orEmpty()
                }.getOrDefault("")
            }
        }
    val pairingPreview = remember(pairingCode) {
        pairingCode.trim().takeIf(String::isNotBlank)?.let { encoded ->
            runCatching {
                io.github.lukaszliniewicz.pandary.discovery.PandaryPairingPayload.parse(encoded)
            }
        }
    }
    LaunchedEffect(pairingCode) {
        pairingPreview?.getOrNull()?.let { pairing ->
            serverUrl = pairing.origin
            expectedInstanceId = pairing.instanceId
        }
        if (pairingCode.isNotBlank()) {
            showConnectionOptions = true
            selectedStoredOrigin = null
            selectedStoredInstanceId = null
        }
        pairingConfirmed = false
    }

    val ownerSetupTarget = remember(
        serverUrl,
        expectedInstanceId,
        pairingCode,
        pairingConfirmed,
        selectedStoredOrigin,
        selectedStoredInstanceId,
        manualPublicOrigin,
    ) {
        ownerSetupTargetForLogin(
            serverUrl = serverUrl,
            expectedInstanceId = expectedInstanceId,
            pairingPayload = pairingCode,
            pairingConfirmed = pairingConfirmed,
            selectedStoredOrigin = selectedStoredOrigin,
            selectedStoredInstanceId = selectedStoredInstanceId,
            manualPublicOrigin = manualPublicOrigin,
        )
    }

    LaunchedEffect(discoveryState.credentialAuthorizedServers) {
        if (serverUrl.isBlank() && discoveryState.credentialAuthorizedServers.size == 1) {
            val server = discoveryState.credentialAuthorizedServers.single().server
            serverUrl = server.serverUrl
            expectedInstanceId = server.instanceId
            manualPublicOrigin = null
        }
    }
    LaunchedEffect(initialLaunchMode) {
        consumeServerLoginLaunchMode(
            launchMode = initialLaunchMode,
            onLaunchModeConsumed = onLaunchModeConsumed,
            onRequestPairingQrScanner = ::requestPairingQrScanner,
        )
    }
    LaunchedEffect(focusedLoginRequester) {
        focusedLoginRequester?.bringIntoView()
    }

    fun loginFieldModifier(tag: String, requester: BringIntoViewRequester): Modifier = Modifier
        .fillMaxWidth()
        .testTag(tag)
        .bringIntoViewRequester(requester)
        .onFocusChanged { focusState ->
            if (focusState.isFocused) focusedLoginRequester = requester
        }

    fun connect(code: String?) = onConnect(
        serverUrl,
        email,
        password,
        expectedInstanceId,
        pairingCode.trim().takeIf(String::isNotBlank),
        mobileLoginTrustFor(ownerSetupTarget),
        code,
    )

    // Both steps are sent together, so the password stays in this dialog's memory. After a
    // rotation it is gone, and the form asks for it again.
    if (attempt.codeRequired && password.isNotBlank()) {
        ServerLoginCodeDialog(email, attempt, onDismiss = onDismiss, onSubmit = ::connect)
        return
    }

    val serverUrlContent: @Composable () -> Unit = {
        OutlinedTextField(
            value = serverUrl,
            onValueChange = {
                serverUrl = it
                expectedInstanceId = null
                selectedStoredOrigin = null
                selectedStoredInstanceId = null
                manualPublicOrigin = normalizedHttpsOriginOrNull(it)
            },
            modifier = loginFieldModifier("server-url-field", serverUrlRequester),
            label = { Text(t("Server URL")) },
            placeholder = { Text("https://pandary.example") },
            singleLine = true,
        )
    }

    val emailContent: @Composable () -> Unit = {
        OutlinedTextField(
            value = email,
            onValueChange = { email = it },
            modifier = loginFieldModifier("server-email-field", emailRequester),
            label = { Text(t("Email")) },
            singleLine = true,
        )
    }

    val passwordContent: @Composable () -> Unit = {
        OutlinedTextField(
            value = password,
            onValueChange = { password = it },
            modifier = loginFieldModifier("server-password-field", passwordRequester),
            label = { Text(t("Password")) },
            visualTransformation = if (passwordVisible) {
                VisualTransformation.None
            } else {
                PasswordVisualTransformation()
            },
            keyboardOptions = KeyboardOptions(
                autoCorrectEnabled = false,
                keyboardType = KeyboardType.Password,
                imeAction = ImeAction.Done,
            ),
            trailingIcon = {
                IconButton(
                    onClick = { passwordVisible = !passwordVisible },
                    modifier = Modifier.testTag("server-password-visibility"),
                ) {
                    Icon(
                        imageVector = if (passwordVisible) {
                            Icons.Rounded.VisibilityOff
                        } else {
                            Icons.Rounded.Visibility
                        },
                        contentDescription = if (passwordVisible) {
                            t("Hide password")
                        } else {
                            t("Show password")
                        },
                    )
                }
            },
            singleLine = true,
        )
    }

    val accountCredentialsContent: @Composable () -> Unit = {
        if (isLandscape) {
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.spacedBy(9.dp),
            ) {
                Box(Modifier.weight(0.85f)) { emailContent() }
                Box(Modifier.weight(1.15f)) { passwordContent() }
            }
        } else {
            emailContent()
            passwordContent()
        }
        if (BuildConfig.DEBUG) {
            Text(
                t("The debug build permits a local HTTP server; release builds require HTTPS."),
                color = PandaryDesign.colors.muted,
                style = MaterialTheme.typography.bodySmall,
            )
        }
    }

    AlertDialog(
        onDismissRequest = onDismiss,
        modifier = Modifier
            .imePadding()
            .testTag("server-login-dialog"),
        title = {
            Column(verticalArrangement = Arrangement.spacedBy(9.dp)) {
                Text(t("Connect Pandary server"))
                CredentialAttemptError(attempt)
            }
        },
        text = {
            Column(
                modifier = Modifier
                    .fillMaxWidth()
                    .heightIn(max = loginBodyMaxHeight)
                    .verticalScroll(loginScrollState)
                    .testTag("server-login-body"),
                verticalArrangement = Arrangement.spacedBy(9.dp),
            ) {
                serverUrlContent()
                accountCredentialsContent()
                TextButton(
                    modifier = Modifier.testTag("scan-pairing-qr"),
                    onClick = ::requestPairingQrScanner,
                ) { Text(t("Scan connection QR")) }
                pairingQrScannerMessage?.let { message ->
                    Text(message, color = PandaryDesign.colors.muted, fontSize = 11.sp)
                }
                if (serverUrl.startsWith("http://", ignoreCase = true)) {
                    Text(
                        t(
                            "Debug HTTP sends your password without encryption. Use only on a trusted test network.",
                        ),
                        color = MaterialTheme.colorScheme.error,
                        style = MaterialTheme.typography.bodySmall,
                    )
                }
                TextButton(
                    modifier = Modifier.testTag("server-connection-options"),
                    onClick = { showConnectionOptions = !showConnectionOptions },
                ) {
                    Text(
                        if (showConnectionOptions) {
                            t("Hide connection options")
                        } else {
                            t("Pairing, nearby servers and owner setup")
                        },
                    )
                }
                if (showConnectionOptions) {
                    Text(
                        t(
                            "The access token is encrypted with Android Keystore. The password is used for this sign-in only and is never stored.",
                        ),
                        color = PandaryDesign.colors.muted,
                        style = MaterialTheme.typography.bodySmall,
                    )
                    Text(
                        t(
                            "Nearby search finds advertised internal-LAN servers only. Domain servers do not appear there: scan their connection QR or enter the exact public HTTPS address. Discovery never verifies identity or authorizes credentials; remembered paired servers can be selected below.",
                        ),
                        color = PandaryDesign.colors.muted,
                        style = MaterialTheme.typography.bodySmall,
                    )
                    if (discoveryState.credentialAuthorizedServers.isNotEmpty()) {
                        discoveryState.credentialAuthorizedServers.take(4).forEach { authorized ->
                            val server = authorized.server
                            OutlinedButton(
                                modifier = Modifier
                                    .fillMaxWidth()
                                    .testTag("paired-nearby-server-${server.instanceId}"),
                                onClick = {
                                    serverUrl = server.serverUrl
                                    expectedInstanceId = server.instanceId
                                    selectedStoredOrigin = server.serverUrl
                                    selectedStoredInstanceId = server.instanceId
                                    manualPublicOrigin = null
                                    pairingCode = ""
                                    pairingConfirmed = false
                                },
                            ) {
                                Column(
                                    modifier = Modifier.weight(1f),
                                    horizontalAlignment = Alignment.Start,
                                ) {
                                    Text(server.serviceName, fontWeight = FontWeight.SemiBold)
                                    Text(
                                        server.serverUrl,
                                        maxLines = 1,
                                        overflow = TextOverflow.Ellipsis,
                                        fontFamily = FontFamily.Monospace,
                                        style = MaterialTheme.typography.bodySmall,
                                    )
                                }
                                Text(
                                    if (server.secure) {
                                        t("PREVIOUSLY PAIRED · HTTPS")
                                    } else {
                                        t("PREVIOUSLY PAIRED · HTTP · debug")
                                    },
                                    color = if (server.secure) {
                                        PandaryDesign.colors.positive
                                    } else {
                                        MaterialTheme.colorScheme.error
                                    },
                                    style = MaterialTheme.typography.bodySmall,
                                    fontWeight = FontWeight.Bold,
                                )
                            }
                        }
                        if (discoveryState.credentialAuthorizedServers.size > 4) {
                            Text(
                                t(
                                    "+{count, plural, one {# more previously paired server} other {# more previously paired servers}}",
                                    "count" to discoveryState.credentialAuthorizedServers.size - 4,
                                ),
                                color = PandaryDesign.colors.muted,
                                style = MaterialTheme.typography.bodySmall,
                            )
                        }
                    }
                    discoveryState.stalePairingOrigins.take(4).forEach { origin ->
                        Text(
                            t(
                                "{origin} is paired with an earlier installation, so it cannot be used. Remove the old pairing, then pair again.",
                                "origin" to origin,
                            ),
                            color = MaterialTheme.colorScheme.error,
                            style = MaterialTheme.typography.bodySmall,
                        )
                        TextButton(
                            modifier = Modifier.testTag("remove-stale-pairing-$origin"),
                            onClick = {
                                onRemovePrivateCaPairing(origin, null)
                                onScan()
                            },
                        ) { Text(t("Remove old pairing")) }
                    }
                    if (discoveryState.compatibleUntrustedServers.isNotEmpty()) {
                        Text(
                            t(
                                "{count, plural, one {# compatible nearby server was found but is not trusted or selected automatically.} other {# compatible nearby servers were found but are not trusted or selected automatically.}}",
                                "count" to discoveryState.compatibleUntrustedServers.size,
                            ),
                            color = PandaryDesign.colors.muted,
                            style = MaterialTheme.typography.bodySmall,
                        )
                    }
                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        horizontalArrangement = Arrangement.SpaceBetween,
                        verticalAlignment = Alignment.CenterVertically,
                    ) {
                        Text(
                            discoveryState.detail ?: if (discoveryState.scanning) {
                                t("Looking for nearby servers…")
                            } else {
                                t("Manual address entry is always available.")
                            },
                            modifier = Modifier.weight(1f),
                            color = PandaryDesign.colors.muted,
                            style = MaterialTheme.typography.bodySmall,
                        )
                        TextButton(
                            modifier = Modifier.testTag("scan-nearby-servers"),
                            enabled = !discoveryState.scanning,
                            onClick = onScan,
                        ) {
                            if (discoveryState.scanning) {
                                CircularProgressIndicator(
                                    modifier = Modifier.size(14.dp),
                                    strokeWidth = 2.dp,
                                )
                            } else {
                                Text(t("Scan again"))
                            }
                        }
                    }
                    TextButton(onClick = { pairingFilePicker.launch("text/plain") }) {
                        Text(t("Import pairing file"))
                    }
                    if (serverUrl.startsWith("http://", ignoreCase = true)) {
                        Text(
                            t(
                                "Local HTTP sends the password without transport encryption. It is enabled only in this debug build for a trusted test LAN.",
                            ),
                            color = MaterialTheme.colorScheme.error,
                            style = MaterialTheme.typography.bodySmall,
                        )
                    }
                    OutlinedTextField(
                        value = pairingCode,
                        onValueChange = { pairingCode = it },
                        modifier = loginFieldModifier(
                            "server-pairing-code-field",
                            pairingCodeRequester,
                        ),
                        label = { Text(t("Private-CA pairing code (optional)")) },
                        placeholder = { Text("pandary://pair/…") },
                        minLines = 2,
                        maxLines = 3,
                    )
                    pairingPreview?.getOrNull()?.let { pairing ->
                        Text(
                            t("Private CA for {origin}", "origin" to pairing.origin) + "\n" +
                                t(
                                    "SHA-256 {fingerprint}",
                                    "fingerprint" to
                                        pairing.caSha256.joinToString("") { "%02x".format(it) },
                                ),
                            color = PandaryDesign.colors.muted,
                            fontFamily = FontFamily.Monospace,
                            style = MaterialTheme.typography.bodySmall,
                        )
                        CheckboxRow(
                            label = t("I verified this private-CA fingerprint"),
                            checked = pairingConfirmed,
                            onCheckedChange = { pairingConfirmed = it },
                        )
                    }
                    pairingPreview?.exceptionOrNull()?.let {
                        Text(
                            t("This pairing code is invalid and will not be used."),
                            color = MaterialTheme.colorScheme.error,
                            style = MaterialTheme.typography.bodySmall,
                        )
                    }
                    if (serverUrl.startsWith("https://", ignoreCase = true)) {
                        // With no installation identity, this removes whichever pairing is
                        // saved for the address, which is how a stale one is cleared.
                        TextButton(
                            onClick = { onRemovePrivateCaPairing(serverUrl, expectedInstanceId) },
                        ) { Text(t("Remove saved private-CA pairing")) }
                    }
                    OutlinedButton(
                        modifier = Modifier
                            .fillMaxWidth()
                            .testTag("check-owner-setup"),
                        enabled = ownerSetupTarget != null,
                        onClick = { ownerSetupTarget?.let(onCheckOwnerSetup) },
                    ) {
                        Text(t("Set up first owner"))
                    }
                    Text(
                        t(
                            "Checks only a confirmed private-CA pairing, a selected previously paired HTTPS server, or a manual public HTTPS address. Debug HTTP cannot create an owner.",
                        ),
                        color = PandaryDesign.colors.muted,
                        style = MaterialTheme.typography.bodySmall,
                    )
                }
            }
        },
        confirmButton = {
            Button(
                modifier = Modifier.testTag("server-login-submit"),
                enabled = !attempt.running && serverUrl.isNotBlank() && email.isNotBlank() &&
                    password.isNotBlank() &&
                    (pairingPreview?.getOrNull() == null || pairingConfirmed),
                onClick = { connect(null) },
            ) { Text(if (attempt.running) t("Signing in…") else t("Sign in & sync")) }
        },
        dismissButton = {
            TextButton(
                modifier = Modifier.testTag("server-login-cancel"),
                onClick = onDismiss,
            ) { Text(t("Cancel")) }
        },
    )

    if (showPairingQrScanner) {
        AlertDialog(
            onDismissRequest = { showPairingQrScanner = false },
            title = { Text(t("Scan Pandary connection QR")) },
            text = {
                Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    Text(
                        t(
                            "A private pairing QR only fills the pairing field; verify its fingerprint before confirming. A public-domain connection QR selects platform TLS and its exact server identity before sign-in.",
                        ),
                        color = PandaryDesign.colors.muted,
                        style = MaterialTheme.typography.bodySmall,
                    )
                    PandaryPairingQrPreview(
                        onPairingText = { text ->
                            if (text.startsWith("pandary://signin/")) {
                                pendingSignInPayload =
                                    runCatching { PandarySignInPayload.parse(text) }.getOrNull()
                                if (pendingSignInPayload == null) {
                                    pairingQrScannerMessage =
                                        t(
                                            "This sign-in QR is invalid. Generate another QR and scan it again.",
                                        )
                                }
                            } else if (text.startsWith("pandary://connect/")) {
                                val connection = runCatching {
                                    PandaryConnectPayload.parse(
                                        text,
                                    )
                                }.getOrNull()
                                if (connection != null) {
                                    serverUrl = connection.origin
                                    expectedInstanceId = connection.instanceId
                                    selectedStoredOrigin = null
                                    selectedStoredInstanceId = null
                                    manualPublicOrigin = connection.origin
                                    pairingCode = ""
                                    pairingConfirmed = false
                                }
                            } else {
                                pairingCode = text
                            }
                            showPairingQrScanner = false
                        },
                        onUnavailable = {
                            pairingQrScannerMessage =
                                t(
                                    "The camera could not start. Paste or import the pairing code instead.",
                                )
                            showPairingQrScanner = false
                        },
                        modifier = Modifier.fillMaxWidth().height(
                            300.dp,
                        ).testTag("pairing-qr-camera-preview"),
                    )
                }
            },
            confirmButton = {},
            dismissButton = {
                TextButton(onClick = {
                    showPairingQrScanner = false
                }) { Text(t("Use manual entry")) }
            },
        )
    }

    pendingSignInPayload?.let { payload ->
        AlertDialog(
            onDismissRequest = { pendingSignInPayload = null },
            title = { Text(t("Sign in this phone?")) },
            text = {
                Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    Text(
                        t(
                            "This phone will sign in without a password after checking this server's identity.",
                        ),
                        color = PandaryDesign.colors.muted,
                        style = MaterialTheme.typography.bodySmall,
                    )
                    Text(
                        t("Server: {origin}", "origin" to payload.origin),
                        fontFamily = FontFamily.Monospace,
                        fontSize = 10.sp,
                    )
                    Text(
                        t(
                            "Account: {accountDisplayName}",
                            "accountDisplayName" to payload.accountDisplayName,
                        ),
                        fontSize = 12.sp,
                    )
                    Text(
                        t(
                            "Workspace: {workspaceDisplayName}",
                            "workspaceDisplayName" to payload.workspaceDisplayName,
                        ),
                        fontSize = 12.sp,
                    )
                    Text(
                        t(
                            "This one-time QR expires soon and can be used by only one phone. If it fails, generate another QR rather than scanning it again.",
                        ),
                        color = PandaryDesign.colors.muted,
                        style = MaterialTheme.typography.bodySmall,
                    )
                }
            },
            confirmButton = {
                Button(
                    modifier = Modifier.testTag("confirm-passwordless-sign-in"),
                    onClick = {
                        pendingSignInPayload = null
                        onRedeemPairingGrant(payload)
                    },
                ) { Text(t("Sign in this phone")) }
            },
            dismissButton = {
                TextButton(
                    modifier = Modifier.testTag("cancel-passwordless-sign-in"),
                    onClick = { pendingSignInPayload = null },
                ) { Text(t("Cancel")) }
            },
        )
    }
}
