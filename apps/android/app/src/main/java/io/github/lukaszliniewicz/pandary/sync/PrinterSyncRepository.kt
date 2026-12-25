package io.github.lukaszliniewicz.pandary.sync

import android.content.Context
import android.content.pm.ApplicationInfo
import android.os.Build
import androidx.room.withTransaction
import io.github.lukaszliniewicz.pandary.BuildConfig
import io.github.lukaszliniewicz.pandary.data.PandaryRepository
import io.github.lukaszliniewicz.pandary.data.collectionAuthorityKey
import io.github.lukaszliniewicz.pandary.data.local.LabelTemplateEntity
import io.github.lukaszliniewicz.pandary.data.local.PandaryDatabase
import io.github.lukaszliniewicz.pandary.data.local.PrintAgentEntity
import io.github.lukaszliniewicz.pandary.data.local.PrinterMediaEntity
import io.github.lukaszliniewicz.pandary.data.local.PrinterProfileEntity
import io.github.lukaszliniewicz.pandary.discovery.PandaryNetworkClients
import io.github.lukaszliniewicz.pandary.discovery.PandaryPairingPayload
import io.github.lukaszliniewicz.pandary.discovery.PandaryServerEndpoint
import io.github.lukaszliniewicz.pandary.discovery.PandaryServerProbe
import io.github.lukaszliniewicz.pandary.discovery.PandarySignInPayload
import io.github.lukaszliniewicz.pandary.discovery.PandaryTlsClients
import io.github.lukaszliniewicz.pandary.domain.PandaryIdentity
import io.github.lukaszliniewicz.pandary.printing.LabelTemplateSpecification
import io.github.lukaszliniewicz.pandary.printing.PrinterCatalogueStore
import io.github.lukaszliniewicz.pandary.printing.PrinterJson
import io.github.lukaszliniewicz.pandary.text.t
import java.io.IOException
import java.time.Instant
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.NonCancellable
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withContext
import kotlinx.serialization.SerializationException
import kotlinx.serialization.decodeFromString
import kotlinx.serialization.encodeToString
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.put
import okhttp3.OkHttpClient

data class PrinterServerState(
    val status: String = "disconnected",
    val serverUrl: String = "",
    val authenticated: Boolean = false,
    val accountEmail: String? = null,
    val workspaceName: String? = null,
    val accountId: String? = null,
    val workspaceId: String? = null,
    /** Non-secret cache namespace; changes invalidate visible collection state. */
    val collectionAuthorityKey: String? = null,
    /** Role comes from the current encrypted mobile session, never a UI guess. */
    val role: String = "member",
    val mustChangePassword: Boolean = false,
    val lastSyncAt: Long? = null,
    val lastError: String? = null,
)

/**
 * Commits private trust before the durable session.  A failure rolls that
 * trust back before propagating, so a restarted phone cannot load a session
 * whose required private CA was never committed.
 */
internal fun commitRedeemedPairingGrantSession(
    authentication: MobileAuthResponse,
    sessionFactory: (MobileAuthResponse) -> StoredServerSession,
    pairingImporter: (() -> Unit)?,
    pairingRestorer: (() -> Unit)?,
    sessionSaver: (StoredServerSession) -> Unit,
): StoredServerSession {
    val session = sessionFactory(authentication)
    try {
        pairingImporter?.invoke()
        sessionSaver(session)
    } catch (error: Throwable) {
        // Preserve the original failure: the caller needs its safe recovery
        // message, and a rollback failure cannot make redemption retryable.
        runCatching { pairingRestorer?.invoke() }
        throw error
    }
    return session
}

/**
 * Runs the [sync] that follows a sign-in or password change the server has already accepted.
 * Its failure is returned, not thrown, so it is never mistaken for a refusal.
 */
internal suspend fun syncFailureAfterAcceptance(sync: suspend () -> Unit): Throwable? =
    runCatching { sync() }
        .exceptionOrNull()
        ?.also { failure -> if (failure is CancellationException) throw failure }

/**
 * The grant is bound to the Pandary server installation, whereas device.id is
 * only this phone's installation hint.  Keep that distinction at the one
 * repository-to-transport boundary where both identities are available.
 */
internal fun pairingGrantRedeemRequest(
    grant: String,
    serverInstanceId: String,
    phoneInstallationId: String,
    deviceDisplayName: String,
    appVersion: String?,
): MobilePairingGrantRedeemRequest = MobilePairingGrantRedeemRequest(
    grant = grant,
    installationId = serverInstanceId,
    device = MobileDeviceRequest(
        id = phoneInstallationId,
        displayName = deviceDisplayName,
        appVersion = appVersion,
    ),
)

/**
 * Selects the TLS policy for one mobile sign-in. Platform-PKI is an explicit
 * public-origin decision: it must never fall back to a private-CA pairing that
 * happens to be stored for the same origin.
 */
enum class MobileLoginTrust {
    ExistingPairingOrPlatform,
    PlatformPki,
}

/** Keeps the client choice independent of the process-wide pairing store. */
internal sealed interface MobileLoginTransport {
    data object ExistingPairingOrPlatform : MobileLoginTransport

    data object PlatformPki : MobileLoginTransport

    data class NewPrivatePairing(val pairing: PandaryPairingPayload) : MobileLoginTransport
}

internal fun mobileLoginTransportFor(
    trust: MobileLoginTrust,
    pairing: PandaryPairingPayload?,
): MobileLoginTransport = when (trust) {
    MobileLoginTrust.PlatformPki -> {
        require(pairing == null) {
            "A platform-PKI connection cannot include a private-CA pairing"
        }
        MobileLoginTransport.PlatformPki
    }

    MobileLoginTrust.ExistingPairingOrPlatform ->
        pairing
            ?.let(MobileLoginTransport::NewPrivatePairing)
            ?: MobileLoginTransport.ExistingPairingOrPlatform
}

/**
 * A null client deliberately preserves the established stored-pairing path.
 * Platform-PKI and new private pairings instead receive a fresh strict client,
 * so neither path consults the process-wide pairing store for this login.
 */
internal fun clientForMobileLoginTransport(
    endpoint: PandaryServerEndpoint,
    transport: MobileLoginTransport,
    strictClient: (
        PandaryServerEndpoint,
        PandaryPairingPayload?,
    ) -> OkHttpClient = { target, pairing ->
        PandaryTlsClients.strictClient(target, pairing)
    },
): OkHttpClient? = when (transport) {
    MobileLoginTransport.ExistingPairingOrPlatform -> null
    MobileLoginTransport.PlatformPki -> strictClient(endpoint, null)
    is MobileLoginTransport.NewPrivatePairing -> strictClient(endpoint, transport.pairing)
}

/**
 * Rebuilds the transport policy for a persisted session without retaining QR
 * content or private trust material. Platform sessions always get a new strict
 * platform client; legacy/default sessions intentionally keep the established
 * process-wide pairing-aware fallback.
 */
internal fun clientForStoredServerSession(
    session: StoredServerSession,
    strictClient: (
        PandaryServerEndpoint,
        PandaryPairingPayload?,
    ) -> OkHttpClient = { target, pairing ->
        PandaryTlsClients.strictClient(target, pairing)
    },
): OkHttpClient? = clientForMobileLoginTransport(
    endpoint = PandaryServerEndpoint(session.serverUrl, allowDebugHttp = BuildConfig.DEBUG),
    transport = when (session.trust) {
        MobileLoginTrust.ExistingPairingOrPlatform -> MobileLoginTransport.ExistingPairingOrPlatform
        MobileLoginTrust.PlatformPki -> MobileLoginTransport.PlatformPki
    },
    strictClient = strictClient,
)

/** Converts an owner-setup outcome into a stable non-authenticated repository state. */
internal fun ownerSetupOutcomeState(
    serverUrl: String,
    accountEmail: String,
    outcome: MobileBootstrapOutcome,
): PrinterServerState = PrinterServerState(
    status = "disconnected",
    serverUrl = serverUrl,
    accountEmail = accountEmail,
    lastError = when (outcome) {
        is MobileBootstrapOutcome.OwnerCreatedSignInRequired -> when (outcome.recovery) {
            OwnerSignInRecovery.CREATED_ELSEWHERE ->
                t("An owner already exists. Sign in instead.")

            OwnerSignInRecovery.PAIRING_NOT_SAVED ->
                t(
                    "The owner was created, but this phone could not save pairing. Scan the pairing code again, then sign in.",
                )

            OwnerSignInRecovery.LOCAL_SESSION_NOT_SAVED ->
                t(
                    "The owner was created, but this phone could not store a session. Sign in instead.",
                )
        }

        is MobileBootstrapOutcome.State -> outcome.state.recoveryDetail()

        is MobileBootstrapOutcome.Created ->
            t("The owner account was created, but this phone could not finish signing in.")
    },
)

private fun MobileBootstrapCoordinatorState.recoveryDetail(): String = when (this) {
    is MobileBootstrapCoordinatorState.Available -> detail ?: if (status.bootstrapTokenRequired) {
        t("Enter the server setup code to create the first owner.")
    } else {
        t("Owner setup did not complete. Check the server and try again.")
    }

    is MobileBootstrapCoordinatorState.Expired ->
        t("The server setup code expired. Ask the server administrator to reissue it.")

    is MobileBootstrapCoordinatorState.Consumed ->
        t("The server setup code was already used. Sign in instead.")

    is MobileBootstrapCoordinatorState.Revoked ->
        t("The server setup code was revoked. Ask the server administrator to reissue it.")

    is MobileBootstrapCoordinatorState.Bootstrapped ->
        t("An owner already exists. Sign in instead.")

    is MobileBootstrapCoordinatorState.Unavailable ->
        detail
            ?: t("Owner setup is unavailable for this server.")

    MobileBootstrapCoordinatorState.Loading -> t("Owner setup was cancelled.")
}

internal sealed interface CreatedOwnerSessionFinalization {
    data class Stored(val session: StoredServerSession) : CreatedOwnerSessionFinalization

    data class SignInRequired(val outcome: MobileBootstrapOutcome.OwnerCreatedSignInRequired) :
        CreatedOwnerSessionFinalization
}

class WorkspaceSwitchStatusUnknownException :
    IOException(
        t(
            "The workspace switch may have completed on the server. Sign in again before synchronizing.",
        ),
    )

/** A reachable server rejected a printer-profile write; the connection itself is fine. */
class PrinterSettingsSyncException(message: String) : IOException(message)

internal fun PrinterServerState.withLocalSyncError(message: String): PrinterServerState =
    if (!authenticated || lastError == message) this else copy(lastError = message)

internal data class RejectedRemoteLabelTemplate(val label: String, val reason: String)

internal data class RemoteLabelTemplatePartition(
    val accepted: List<RemoteLabelTemplate>,
    val rejected: List<RejectedRemoteLabelTemplate>,
)

/** Keeps usable server templates and reports the ones this app cannot decode. */
internal fun partitionRemoteLabelTemplates(
    templates: List<RemoteLabelTemplate>,
): RemoteLabelTemplatePartition {
    val accepted = mutableListOf<RemoteLabelTemplate>()
    val rejected = mutableListOf<RejectedRemoteLabelTemplate>()
    templates.forEach { template ->
        try {
            PrinterJson.format.decodeFromString<LabelTemplateSpecification>(
                template.specification.toString(),
            )
            accepted += template
        } catch (error: SerializationException) {
            rejected += RejectedRemoteLabelTemplate(
                label = "${template.stableKey} r${template.revision}",
                reason = error.message ?: error.javaClass.name,
            )
        }
    }
    return RemoteLabelTemplatePartition(accepted, rejected)
}

internal fun validatedWorkspaceMemberships(
    session: StoredServerSession,
    memberships: List<MobileWorkspaceMembership>,
): List<MobileWorkspaceMembership> {
    require(memberships.isNotEmpty()) { "The account has no available workspaces" }
    require(memberships.size <= 256) { "The server returned too many workspaces" }
    val sessionWorkspaceId = canonicalIdentityId(session.workspaceId)
    val workspaceIds = mutableSetOf<String>()
    val membershipIds = mutableSetOf<String>()
    val validated = memberships.map { membership ->
        val workspaceId = canonicalIdentityId(membership.id)
        val membershipId = canonicalIdentityId(membership.membershipId)
        require(workspaceIds.add(workspaceId)) { "The server returned a duplicate workspace" }
        require(membershipIds.add(membershipId)) {
            "The server returned a duplicate workspace membership"
        }
        require(membership.name.isNotBlank() && membership.name.length <= 160) {
            "The server returned an invalid workspace name"
        }
        require(membership.slug.isNotBlank() && membership.slug.length <= 80) {
            "The server returned an invalid workspace slug"
        }
        require(membership.role in setOf("owner", "admin", "member")) {
            "The server returned an invalid workspace role"
        }
        require(membership.membershipVersion >= 1) {
            "The server returned an invalid workspace membership version"
        }
        membership.copy(id = workspaceId, membershipId = membershipId)
    }
    val current = validated.singleOrNull(MobileWorkspaceMembership::current)
        ?: throw IllegalArgumentException(
            "The server did not identify exactly one current workspace",
        )
    require(current.id == sessionWorkspaceId) {
        "The server returned a current workspace that does not match this session"
    }
    return validated
}

internal fun validatedWorkspaceSwitchDeviceId(
    session: StoredServerSession,
    target: MobileWorkspaceMembership,
    authentication: MobileAuthResponse,
): String {
    require(authentication.tokenType.equals("bearer", ignoreCase = true)) {
        "The server returned an unsupported mobile token type"
    }
    require(authentication.accessToken.isNotBlank()) {
        "The server omitted the mobile access token"
    }
    require(!authentication.refreshToken.isNullOrBlank()) {
        "The server omitted the mobile refresh token"
    }
    require(
        canonicalIdentityId(authentication.account.id) == canonicalIdentityId(session.accountId),
    ) {
        "The server switched to a different account"
    }
    require(canonicalIdentityId(authentication.workspace.id) == target.id) {
        "The server switched to a different workspace"
    }
    require(authentication.role == target.role) {
        "The server returned a different workspace role"
    }
    val deviceId = canonicalIdentityId(
        requireNotNull(authentication.deviceId) {
            "The server omitted the replacement mobile device identity"
        },
    )
    require(deviceId != session.deviceId) {
        "The server did not rotate the mobile device identity"
    }
    return deviceId
}

/**
 * The installation identity is only a login hint.  A server may allocate a
 * different identity when that hint is already bound to another account or
 * workspace, so authenticated sessions must follow the response identity.
 * Keep the hint unchanged in the printing settings; it identifies this
 * physical installation rather than the current server session.
 */
internal fun authoritativeMobileDeviceId(
    authentication: MobileAuthResponse,
    requestedDeviceId: String,
): String = authentication.deviceId
    ?.takeIf(String::isNotBlank)
    ?.let { canonicalIdentityId(it) }
    ?: requestedDeviceId

/**
 * A server-created owner cannot be safely bootstrapped again if this phone
 * fails to construct or save its local session.  Keep that recovery explicit
 * and independently testable without exposing session persistence details.
 */
internal fun finalizeCreatedOwnerSession(
    created: MobileBootstrapOutcome.Created,
    sessionFactory: (MobileBootstrapOutcome.Created) -> StoredServerSession,
    sessionSaver: (StoredServerSession) -> Unit,
): CreatedOwnerSessionFinalization = try {
    val session = sessionFactory(created)
    sessionSaver(session)
    CreatedOwnerSessionFinalization.Stored(session)
} catch (error: Throwable) {
    if (error is CancellationException) throw error
    CreatedOwnerSessionFinalization.SignInRequired(
        MobileBootstrapOutcome.OwnerCreatedSignInRequired(
            recovery = OwnerSignInRecovery.LOCAL_SESSION_NOT_SAVED,
        ),
    )
}

class PrinterSyncRepository(
    context: Context,
    private val database: PandaryDatabase,
    private val catalogueRepository: PandaryRepository,
    private val catalogueStore: PrinterCatalogueStore,
    private val sessionStore: SecureSessionStore = SecureSessionStore(context),
    private val sessionManager: MobileSessionManager = MobileSessionManager(sessionStore),
    private val supportedDriverKeys: List<String> = emptyList(),
    private val serverProbe: PandaryServerProbe = PandaryServerProbe(),
    private val bootstrapCoordinator: MobileBootstrapCoordinator = MobileBootstrapCoordinator(),
) {
    private val applicationContext = context.applicationContext
    private val dao = database.printingDao()
    private val mutex = Mutex()
    private val mutableState = MutableStateFlow(initialState())
    val state = mutableState.asStateFlow()

    /** Records a local printing configuration problem where sync errors are shown. */
    fun reportLocalSyncError(message: String) {
        mutableState.value = mutableState.value.withLocalSyncError(message)
    }

    private suspend fun saveSession(
        session: StoredServerSession,
        afterSave: (() -> Unit)? = null,
    ) {
        withContext(Dispatchers.IO) {
            sessionStore.save(session)
            afterSave?.invoke()
        }
    }

    private suspend fun clearSession() {
        val origin = withContext(Dispatchers.IO) {
            val stored = sessionStore.load()
            sessionStore.clear()
            stored?.serverUrl
        }
        // An expired session also drops pooled connections and cached trust reuse.
        origin?.let(PandaryNetworkClients::forgetConnections)
    }

    suspend fun restoreAndSync() = mutex.withLock {
        val stored = sessionStore.load() ?: return@withLock
        mutableState.value = stateFromSession(stored, status = "connecting")
        val session = try {
            sessionManager.activeSession()
        } catch (error: Throwable) {
            if (error is CancellationException) throw error
            mutableState.value = stateFromSession(
                stored,
                status = "offline",
                error = error.userMessage(),
            )
            return@withLock
        }
        if (session == null) {
            mutableState.value = PrinterServerState(
                status = "disconnected",
                serverUrl = stored.serverUrl,
                lastError = t("The mobile session expired. Sign in again."),
            )
            return@withLock
        }
        try {
            withAuthenticatedSession(session) { api, active ->
                val me = api.me()
                val refreshed = active.copy(
                    accountEmail = me.account.email,
                    workspaceName = me.workspace.name,
                    accountId = me.account.id,
                    workspaceId = me.workspace.id,
                    deviceId = me.deviceId.orEmpty(),
                    expiresAt = instantMillis(me.expiresAt),
                    role = me.role,
                    mustChangePassword = me.account.mustChangePassword,
                )
                saveSession(refreshed)
                if (refreshed.mustChangePassword) {
                    mutableState.value = stateFromSession(
                        refreshed,
                        status = "password_change_required",
                    )
                } else {
                    mutableState.value = stateFromSession(refreshed, status = "connected")
                    performSync(api, refreshed)
                }
            }
        } catch (error: Throwable) {
            if (error is CancellationException) throw error
            if (error is PandaryApiException && error.statusCode == 401) {
                clearSession()
                mutableState.value = PrinterServerState(
                    status = "disconnected",
                    serverUrl = session.serverUrl,
                    lastError = t("The mobile session expired. Sign in again."),
                )
            } else {
                mutableState.value = stateFromSession(
                    session,
                    status = when (error) {
                        is PrinterSettingsSyncException -> "connected"
                        is PandaryApiException -> "error"
                        else -> "offline"
                    },
                    error = error.userMessage(),
                )
            }
        }
    }

    /**
     * Signs in, then syncs. Once this returns the phone is signed in; the result is the sync
     * failure that followed, if any. A refused sign-in throws, also when the account asks for
     * a [code] and none was given.
     */
    suspend fun login(
        serverUrl: String,
        email: String,
        password: String,
        workspaceSlug: String? = null,
        expectedServerInstanceId: String? = null,
        pairingPayload: String? = null,
        trust: MobileLoginTrust = MobileLoginTrust.ExistingPairingOrPlatform,
        code: String? = null,
    ): Throwable? = mutex.withLock {
        val normalizedUrl = validateServerUrl(serverUrl)
        require(email.isNotBlank()) { t("Enter the account email") }
        require(password.isNotBlank()) { t("Enter the account password") }
        val pairing = pairingPayload?.trim()?.takeIf(String::isNotBlank)?.let { encoded ->
            val pairing = PandaryPairingPayload.parse(encoded)
            require(pairing.origin.equals(normalizedUrl, ignoreCase = true)) {
                t(
                    "The pairing code belongs to {origin}, not this server URL",
                    "origin" to pairing.origin,
                )
            }
            require(
                expectedServerInstanceId == null ||
                    pairing.instanceId.equals(expectedServerInstanceId, ignoreCase = true),
            ) { t("The pairing code belongs to a different Pandary installation") }
            pairing
        }
        val endpoint = PandaryServerEndpoint(normalizedUrl, allowDebugHttp = BuildConfig.DEBUG)
        val loginTransport = mobileLoginTransportFor(trust, pairing)
        val previousPairing = pairing?.let { PandaryNetworkClients.pairingForOrigin(normalizedUrl) }
        val loginClient = clientForMobileLoginTransport(endpoint, loginTransport)
        var pairingImported = false
        var pairingCommitted = false
        mutableState.value = PrinterServerState(
            status = "connecting",
            serverUrl = normalizedUrl,
            accountEmail = email.trim(),
        )
        try {
            // Keep newly supplied trust material local to this login until both
            // the compatibility probe and credential exchange have succeeded.
            // Importing it process-wide before then could affect an already
            // running sync for the previous installation at the same origin.
            val metadata = if (loginClient == null) {
                serverProbe.probe(
                    normalizedUrl,
                    expectedServerInstanceId,
                )
            } else {
                PandaryServerProbe(loginClient).probe(
                    normalizedUrl,
                    expectedServerInstanceId
                        ?: (loginTransport as? MobileLoginTransport.NewPrivatePairing)
                            ?.pairing
                            ?.instanceId,
                )
            }
            val deviceId = requireNotNull(dao.getInstallationPrintDeviceId()) {
                "Android device identity is not initialized"
            }
            val auth = PandaryPrinterApi(
                normalizedUrl,
                client = loginClient,
                serverInstanceId = metadata.instanceId,
            ).login(
                MobileLoginRequest(
                    email = email.trim(),
                    password = password,
                    workspaceSlug = workspaceSlug?.trim()?.takeIf(String::isNotBlank),
                    device = MobileDeviceRequest(
                        id = deviceId,
                        displayName = "${Build.MANUFACTURER} ${Build.MODEL}".trim(),
                        appVersion = appVersion(),
                    ),
                ),
                code = code,
            )
            val session = sessionFromAuthentication(
                serverUrl = normalizedUrl,
                auth = auth,
                deviceId = deviceId,
                serverInstanceId = metadata.instanceId,
                trust = trust,
            )
            if (pairing != null) {
                pairingImported = true
                PandaryNetworkClients.importPairing(pairing)
            }
            saveSession(session) { pairingCommitted = true }
            if (session.mustChangePassword) {
                mutableState.value = stateFromSession(
                    session,
                    status = "password_change_required",
                )
                null
            } else {
                mutableState.value = stateFromSession(session, status = "connected")
                syncFailureAfterAcceptance {
                    withAuthenticatedSession(session) { api, active -> performSync(api, active) }
                }
            }
        } catch (error: Throwable) {
            try {
                pairing?.takeIf { pairingImported && !pairingCommitted }?.let {
                    if (previousPairing == null) {
                        PandaryNetworkClients.removePairing(normalizedUrl, it.instanceId)
                    } else {
                        PandaryNetworkClients.importPairing(previousPairing)
                    }
                }
            } catch (cleanupError: Throwable) {
                if (error is CancellationException) {
                    if (cleanupError !== error) error.addSuppressed(cleanupError)
                } else {
                    throw cleanupError
                }
            }
            if (error is CancellationException) throw error
            if (!mutableState.value.authenticated) {
                mutableState.value = PrinterServerState(
                    status = "error",
                    serverUrl = normalizedUrl,
                    accountEmail = email.trim(),
                    lastError = error.userMessage(),
                )
            }
            throw error
        }
    }

    /**
     * Exchanges a scanned, short-lived browser-issued QR grant after the same
     * exact-origin TLS and installation probe used by password sign-in.  The
     * grant never enters repository state, disk, logs, or retry queues. As with [login],
     * the result is the failure of the sync that followed, if any.
     */
    suspend fun redeemPairingGrant(payload: PandarySignInPayload): Throwable? = mutex.withLock {
        val normalizedUrl = validateServerUrl(payload.origin)
        val pairing = payload.privateCaPairing
        val trust = when (payload.trust) {
            PandarySignInPayload.Trust.Platform -> MobileLoginTrust.PlatformPki
            PandarySignInPayload.Trust.PrivateCa -> MobileLoginTrust.ExistingPairingOrPlatform
        }
        require((payload.trust == PandarySignInPayload.Trust.PrivateCa) == (pairing != null)) {
            "The sign-in QR has inconsistent trust material"
        }
        val endpoint = PandaryServerEndpoint(normalizedUrl, allowDebugHttp = BuildConfig.DEBUG)
        val transport = mobileLoginTransportFor(trust, pairing)
        val loginClient = clientForMobileLoginTransport(endpoint, transport)
        val previousPairing = pairing?.let { PandaryNetworkClients.pairingForOrigin(normalizedUrl) }
        val restorePairing: (() -> Unit)? = pairing?.let { scannedPairing ->
            {
                if (previousPairing == null) {
                    PandaryNetworkClients.removePairing(normalizedUrl, scannedPairing.instanceId)
                } else {
                    PandaryNetworkClients.importPairing(previousPairing)
                }
            }
        }
        mutableState.value = PrinterServerState(status = "connecting", serverUrl = normalizedUrl)
        try {
            // Trust and exact app-instance verification precede capability redemption.
            val metadata = if (loginClient == null) {
                serverProbe.probe(normalizedUrl, payload.instanceId)
            } else {
                PandaryServerProbe(loginClient).probe(normalizedUrl, payload.instanceId)
            }
            val deviceId = requireNotNull(dao.getInstallationPrintDeviceId()) {
                "Android device identity is not initialized"
            }
            val auth = PandaryPrinterApi(
                normalizedUrl,
                client = loginClient,
                serverInstanceId = metadata.instanceId,
            ).redeemPairingGrant(
                pairingGrantRedeemRequest(
                    grant = payload.grant,
                    serverInstanceId = metadata.instanceId,
                    phoneInstallationId = deviceId,
                    deviceDisplayName = "${Build.MANUFACTURER} ${Build.MODEL}".trim(),
                    appVersion = appVersion(),
                ),
            )
            val session = withContext(Dispatchers.IO) {
                commitRedeemedPairingGrantSession(
                    authentication = auth,
                    sessionFactory = { authenticated ->
                        sessionFromAuthentication(
                            serverUrl = normalizedUrl,
                            auth = authenticated,
                            deviceId = deviceId,
                            serverInstanceId = metadata.instanceId,
                            trust = trust,
                        )
                    },
                    pairingImporter = pairing?.let { scannedPairing ->
                        { PandaryNetworkClients.importPairing(scannedPairing) }
                    },
                    pairingRestorer = restorePairing,
                    sessionSaver = sessionStore::save,
                )
            }
            if (session.mustChangePassword) {
                mutableState.value = stateFromSession(session, status = "password_change_required")
                null
            } else {
                mutableState.value = stateFromSession(session, status = "connected")
                syncFailureAfterAcceptance {
                    withAuthenticatedSession(session) { api, active -> performSync(api, active) }
                }
            }
        } catch (error: Throwable) {
            if (error is CancellationException) throw error
            if (!mutableState.value.authenticated) {
                mutableState.value = PrinterServerState(
                    status = "error",
                    serverUrl = normalizedUrl,
                    lastError = pairingGrantErrorMessage(error),
                )
            }
            throw error
        }
    }

    /**
     * Reads owner-setup capability only after the target's pairing or public
     * PKI metadata boundary has been established.  The returned type gives a
     * later ViewModel every lifecycle state without handling raw JSON.
     */
    suspend fun ownerSetupStatus(target: MobileBootstrapTarget): MobileBootstrapCoordinatorState =
        mutex.withLock { bootstrapCoordinator.status(target) }

    /**
     * Creates the first mobile owner, then persists and activates the same
     * refreshable session shape used by ordinary mobile sign-in.  The setup
     * capability remains only a method argument through the request.
     */
    suspend fun bootstrapOwner(
        target: MobileBootstrapTarget,
        email: String,
        password: String,
        displayName: String?,
        workspaceName: String,
        bootstrapCapability: String?,
    ): MobileBootstrapOutcome = mutex.withLock {
        require(email.isNotBlank()) { t("Enter the account email") }
        require(password.isNotBlank()) { t("Enter the account password") }
        require(workspaceName.isNotBlank()) { t("Enter a workspace name") }
        val deviceId = requireNotNull(dao.getInstallationPrintDeviceId()) {
            "Android device identity is not initialized"
        }
        mutableState.value = PrinterServerState(
            status = "connecting",
            serverUrl = target.origin,
            accountEmail = email.trim(),
        )
        val accountEmail = email.trim()
        val outcome = try {
            bootstrapCoordinator.bootstrap(
                target = target,
                request = MobileBootstrapRequest(
                    email = accountEmail,
                    password = password,
                    displayName = displayName?.trim()?.takeIf(String::isNotBlank),
                    workspaceName = workspaceName.trim(),
                    device = MobileDeviceRequest(
                        id = deviceId,
                        displayName = "${Build.MANUFACTURER} ${Build.MODEL}".trim(),
                        appVersion = appVersion(),
                    ),
                ),
                bootstrapCapability = bootstrapCapability,
            )
        } catch (error: Throwable) {
            if (error is CancellationException) throw error
            mutableState.value = PrinterServerState(
                status = "error",
                serverUrl = target.origin,
                accountEmail = accountEmail,
                lastError = t("Could not complete owner setup with this server."),
            )
            throw error
        }
        val created = outcome as? MobileBootstrapOutcome.Created
        if (created == null) {
            mutableState.value = ownerSetupOutcomeState(target.origin, accountEmail, outcome)
            return@withLock outcome
        }
        val finalization = try {
            withContext(Dispatchers.IO) {
                finalizeCreatedOwnerSession(
                    created = created,
                    sessionFactory = { authenticated ->
                        sessionFromAuthentication(
                            serverUrl = authenticated.origin,
                            auth = authenticated.authentication,
                            deviceId = deviceId,
                            serverInstanceId = authenticated.instanceId,
                            trust = when (target) {
                                is MobileBootstrapTarget.PublicPki -> MobileLoginTrust.PlatformPki
                                else -> MobileLoginTrust.ExistingPairingOrPlatform
                            },
                        )
                    },
                    sessionSaver = sessionStore::save,
                )
            }
        } catch (error: CancellationException) {
            mutableState.value = PrinterServerState(
                status = "disconnected",
                serverUrl = created.origin,
                accountEmail = accountEmail,
            )
            throw error
        }
        val session = when (finalization) {
            is CreatedOwnerSessionFinalization.Stored -> finalization.session

            is CreatedOwnerSessionFinalization.SignInRequired -> {
                mutableState.value = ownerSetupOutcomeState(
                    created.origin,
                    accountEmail,
                    finalization.outcome,
                )
                return@withLock finalization.outcome
            }
        }
        if (session.mustChangePassword) {
            mutableState.value = stateFromSession(session, status = "password_change_required")
        } else {
            mutableState.value = stateFromSession(session, status = "connected")
            // Owner creation is durable before optional printing sync.  A
            // later retry can synchronize a temporarily unavailable server.
            try {
                withAuthenticatedSession(session) { api, active -> performSync(api, active) }
            } catch (error: Throwable) {
                if (error is CancellationException) throw error
            }
        }
        outcome
    }

    suspend fun syncNow() = mutex.withLock {
        val session = requireNotNull(sessionManager.activeSession()) {
            t("Sign in to the Pandary server first")
        }
        require(!session.mustChangePassword) {
            t("Change the temporary account password before synchronizing")
        }
        withAuthenticatedSession(session) { api, active -> performSync(api, active) }
    }

    /**
     * Changes the password, then syncs. Once this returns the password has changed; the
     * result is the sync failure that followed, if any, so it is never mistaken for a
     * failed change and the user does not retry with the old temporary password.
     */
    suspend fun changePassword(currentPassword: String, newPassword: String): Throwable? =
        mutex.withLock {
            require(currentPassword.isNotBlank()) { t("Enter the temporary password") }
            require(newPassword.length >= 10) {
                t("The new password needs at least 10 characters")
            }
            require(currentPassword != newPassword) { t("Choose a different new password") }
            val session = requireNotNull(sessionManager.activeSession()) {
                t("Sign in to the Pandary server first")
            }
            val api = PandaryPrinterApi(
                session.serverUrl,
                session.accessToken,
                client = clientForStoredServerSession(session),
                serverInstanceId = session.serverInstanceId,
            )
            api.changePassword(MobilePasswordChangeRequest(currentPassword, newPassword))
            val updated = session.copy(mustChangePassword = false)
            saveSession(updated)
            mutableState.value = stateFromSession(updated, status = "connected")
            syncFailureAfterAcceptance { performSync(api, updated) }
        }

    suspend fun accountSecurity(): AccountSecuritySnapshot = mutex.withLock {
        val session = requireAccountSession()
        withAuthenticatedSession(session) { api, active ->
            loadAccountSecurity(api, active)
        }
    }

    suspend fun accountWorkspaces(): List<MobileWorkspaceMembership> = mutex.withLock {
        val session = requireAccountSession()
        withAuthenticatedSession(session) { api, active ->
            validatedWorkspaceMemberships(active, api.identityWorkspaces())
        }
    }

    /**
     * Switches once and never retries the revoking POST. A transport failure
     * after dispatch has an unknowable server outcome, so the old session is
     * cleared and the user must authenticate again.
     */
    suspend fun switchAccountWorkspace(workspaceId: String) = mutex.withLock {
        val requestedId = canonicalIdentityId(workspaceId)
        val initial = requireAccountSession()
        val (active, memberships) = withAuthenticatedSession(initial) { api, session ->
            session to validatedWorkspaceMemberships(session, api.identityWorkspaces())
        }
        require(requestedId != active.workspaceId) { t("This workspace is already active") }
        val target = memberships.singleOrNull { it.id == requestedId }
            ?: throw IllegalArgumentException(t("That workspace is no longer available"))
        mutableState.value = stateFromSession(active, status = "switching_workspace")

        val authentication = try {
            PandaryPrinterApi(
                active.serverUrl,
                active.accessToken,
                client = clientForStoredServerSession(active),
                serverInstanceId = active.serverInstanceId,
            ).switchWorkspace(MobileWorkspaceSwitchRequest(requestedId))
        } catch (error: PandaryApiException) {
            mutableState.value =
                stateFromSession(active, status = "connected", error = error.userMessage())
            throw error
        } catch (error: Throwable) {
            if (error is CancellationException) {
                try {
                    markWorkspaceSwitchUnknown(active)
                } catch (cleanupError: Throwable) {
                    if (cleanupError !== error) error.addSuppressed(cleanupError)
                }
                throw error
            }
            markWorkspaceSwitchUnknown(active)
            throw WorkspaceSwitchStatusUnknownException()
        }

        val next = try {
            val deviceId = validatedWorkspaceSwitchDeviceId(active, target, authentication)
            val nextSession = sessionFromAuthentication(
                serverUrl = active.serverUrl,
                auth = authentication,
                deviceId = deviceId,
                serverInstanceId = active.serverInstanceId,
                trust = active.trust,
            )
            saveSession(nextSession)
            nextSession
        } catch (error: Throwable) {
            if (error is CancellationException) {
                try {
                    markWorkspaceSwitchUnknown(active)
                } catch (cleanupError: Throwable) {
                    if (cleanupError !== error) error.addSuppressed(cleanupError)
                }
                throw error
            }
            markWorkspaceSwitchUnknown(active)
            throw WorkspaceSwitchStatusUnknownException()
        }

        try {
            catalogueRepository.activateWorkspace(next.workspaceId, next.collectionAuthorityKey())
        } catch (error: Throwable) {
            if (error is CancellationException) throw error
            mutableState.value = stateFromSession(
                next,
                status = "offline",
                error = t(
                    "Workspace changed, but local data is still loading. Restart Pandary to recover.",
                ),
            )
            throw error
        }
        mutableState.value = stateFromSession(next, status = "connected")
    }

    suspend fun revokeAccountSession(sessionId: String): AccountSecuritySnapshot = mutex.withLock {
        val canonicalId = canonicalIdentityId(sessionId)
        val session = requireAccountSession()
        withAuthenticatedSession(session) { api, active ->
            val before = loadAccountSecurity(api, active)
            revocableAccountSession(before, canonicalId)
            api.revokeIdentitySession(canonicalId)
            loadAccountSecurity(api, active)
        }
    }

    suspend fun revokeAccountDevice(deviceId: String): AccountSecuritySnapshot = mutex.withLock {
        val canonicalId = canonicalIdentityId(deviceId)
        val session = requireAccountSession()
        withAuthenticatedSession(session) { api, active ->
            val before = loadAccountSecurity(api, active)
            revocableAccountDevice(before, canonicalId, active.deviceId)
            api.revokeIdentityDevice(canonicalId)
            loadAccountSecurity(api, active)
        }
    }

    suspend fun logout() = mutex.withLock {
        var stored: StoredServerSession? = null
        var primaryFailure: Throwable? = null
        try {
            stored = sessionStore.load()
            val session = try {
                sessionManager.activeSession()
            } catch (error: Throwable) {
                if (error is CancellationException) throw error
                null
            }
            if (session != null) {
                PandaryPrinterApi(
                    session.serverUrl,
                    session.accessToken,
                    client = clientForStoredServerSession(session),
                    serverInstanceId = session.serverInstanceId,
                ).logout()
            }
        } catch (error: Throwable) {
            primaryFailure = error
        }
        val cleanupFailure = try {
            withContext(NonCancellable + Dispatchers.IO) {
                try {
                    sessionStore.clear()
                } finally {
                    // Sign-out drops pooled connections so nothing outlives the session
                    // that built them; the next sign-in opens fresh transport state.
                    stored?.serverUrl?.let(PandaryNetworkClients::forgetConnections)
                }
            }
            null
        } catch (error: Throwable) {
            error
        }
        mutableState.value = PrinterServerState(serverUrl = stored?.serverUrl.orEmpty())
        primaryFailure?.let { originalError ->
            if (cleanupFailure != null && cleanupFailure !== originalError) {
                originalError.addSuppressed(cleanupFailure)
            }
            throw originalError
        }
        cleanupFailure?.let { throw it }
    }

    /** Removes only this app's private CA anchor; it never changes Android-wide trust. */
    fun removePrivateCaPairing(serverUrl: String, instanceId: String? = null) {
        val origin = PandaryPrinterApi.normalizeServerUrl(serverUrl)
        PandaryNetworkClients.removePairing(origin, instanceId)
    }

    private suspend fun <T> withAuthenticatedSession(
        initial: StoredServerSession,
        operation: suspend (PandaryPrinterApi, StoredServerSession) -> T,
    ): T = try {
        operation(
            PandaryPrinterApi(
                initial.serverUrl,
                initial.accessToken,
                client = clientForStoredServerSession(initial),
                serverInstanceId = initial.serverInstanceId,
            ),
            initial,
        )
    } catch (error: PandaryApiException) {
        if (error.statusCode != 401) throw error
        val refreshed = sessionManager.refreshAfterUnauthorized(initial.accessToken)
            ?: throw error
        operation(
            PandaryPrinterApi(
                refreshed.serverUrl,
                refreshed.accessToken,
                client = clientForStoredServerSession(refreshed),
                serverInstanceId = refreshed.serverInstanceId,
            ),
            refreshed,
        )
    }

    private suspend fun requireAccountSession(): StoredServerSession {
        val session = requireNotNull(sessionManager.activeSession()) {
            t("Sign in to the Pandary server first")
        }
        require(!session.mustChangePassword) {
            t("Change the temporary account password first")
        }
        return session
    }

    private suspend fun loadAccountSecurity(
        api: PandaryPrinterApi,
        session: StoredServerSession,
    ): AccountSecuritySnapshot = accountSecuritySnapshot(
        accountId = session.accountId,
        sessions = api.identitySessions(),
        devices = api.identityDevices(),
    )

    private suspend fun markWorkspaceSwitchUnknown(previous: StoredServerSession) {
        withContext(NonCancellable) {
            try {
                withContext(Dispatchers.IO) { sessionStore.clear() }
            } finally {
                mutableState.value = PrinterServerState(
                    status = "workspace_switch_unknown",
                    serverUrl = previous.serverUrl,
                    accountEmail = previous.accountEmail,
                    lastError = t(
                        "Workspace switch status is unknown. Sign in again before synchronizing.",
                    ),
                )
            }
        }
    }

    private suspend fun performSync(api: PandaryPrinterApi, session: StoredServerSession) {
        mutableState.value = stateFromSession(session, status = "syncing")
        try {
            val workspaceId = session.workspaceId.trim().takeIf(String::isNotEmpty)
                ?: error("The mobile session has no workspace identity")
            val printAgentKey = session.printAgentSettingBaseKey()
            val localAgentId = dao.getPrintSetting(workspaceId, printAgentKey)?.value
                ?: PandaryIdentity.newUuidV7().toString().also { agentId ->
                    dao.upsertPrintSetting(workspaceId, printAgentKey, agentId)
                }
            val agent = api.registerAgent(
                PrintAgentRegisterRequest(
                    id = localAgentId,
                    displayName = "${Build.MANUFACTURER} ${Build.MODEL}",
                    catalogRevision = catalogueStore.catalogue.catalogRevision,
                    supportedDriverKeys = (supportedDriverKeys + "simulator").distinct().sorted(),
                    capabilities = buildJsonObject {
                        put("simulation", true)
                        put("companion_pairing", true)
                        put("read_only_service_inspection", true)
                        put("protocol_writes", supportedDriverKeys.isNotEmpty())
                        put("verified_signature_required", true)
                    },
                ),
            )
            persistAgent(workspaceId, printAgentKey, agent)

            var configuration = api.configuration()
            require(configuration.schemaVersion == 1) {
                t(
                    "This app does not understand printing configuration schema {schema}",
                    "schema" to configuration.schemaVersion,
                )
            }
            require(configuration.catalogRevision == catalogueStore.catalogue.catalogRevision) {
                t(
                    "The server printer catalogue is {server}, but this app contains {app}. Update the app before printing.",
                    "server" to configuration.catalogRevision,
                    "app" to catalogueStore.catalogue.catalogRevision,
                )
            }

            val remoteById = configuration.profiles.associateBy(RemotePrinterProfile::id)
            val policyTemplate = PrintTemplateSelection(
                configuration.policy.defaultTemplateKey,
                configuration.policy.defaultTemplateRevision,
            )
            val activeTemplates = configuration.templates
                .filter { it.lifecycleState == "active" }
                .map { PrintTemplateSelection(it.stableKey, it.revision) }
            val now = System.currentTimeMillis()
            var pushedAny = false
            val settingsFailures = mutableListOf<String>()
            dao.getPrinterProfiles(workspaceId)
                .filter { it.lifecycleState == "active" && it.syncState != SYNCED }
                .forEach { local ->
                    val current = remoteById[local.id]
                    val prepared = local.healedForTemplate(
                        policy = policyTemplate,
                        remoteProfile = current?.let {
                            PrintTemplateSelection(
                                it.defaultTemplateKey,
                                it.defaultTemplateRevision,
                            )
                        },
                        activeTemplates = activeTemplates,
                        now = now,
                    )
                    if (prepared != local) dao.upsertPrinterProfile(prepared)
                    try {
                        if (current == null) {
                            api.createProfile(prepared.createRequest(agent.id))
                        } else {
                            api.updateProfile(
                                prepared.id,
                                prepared.patchRequest(current.version, agent.id),
                            )
                        }
                        pushedAny = true
                    } catch (error: PandaryApiException) {
                        if (error.statusCode == 401) throw error
                        settingsFailures += error.userMessage()
                    }
                }
            if (settingsFailures.isNotEmpty()) {
                throw PrinterSettingsSyncException(
                    listOf(
                        t("Printer settings could not be saved to Pandary."),
                        settingsFailures.first(),
                    ).joinToString(" "),
                )
            }
            if (pushedAny) configuration = api.configuration()
            val skippedTemplates = applyConfiguration(workspaceId, configuration, agent.id)
            if (skippedTemplates.isNotEmpty()) {
                throw PrinterSettingsSyncException(
                    t(
                        "Label template {template} could not be read and was skipped. Check the template on the server.",
                        "template" to skippedTemplates.joinToString(", "),
                    ),
                )
            }
            mutableState.value = stateFromSession(
                session,
                status = "connected",
                lastSyncAt = System.currentTimeMillis(),
            )
        } catch (error: Throwable) {
            if (error is CancellationException) throw error
            mutableState.value = stateFromSession(
                session,
                status = when (error) {
                    is PrinterSettingsSyncException -> "connected"
                    is PandaryApiException -> "error"
                    else -> "offline"
                },
                error = error.userMessage(),
            )
            throw error
        }
    }

    private suspend fun persistAgent(
        workspaceId: String,
        printAgentKey: String,
        agent: RemotePrintAgent,
    ) = database.withTransaction {
        val oldAgentId = dao.getPrintSetting(workspaceId, printAgentKey)?.value
        dao.upsertPrintAgent(
            PrintAgentEntity(
                id = agent.id,
                workspaceId = workspaceId,
                deviceId = agent.deviceId,
                displayName = agent.displayName,
                catalogRevision = agent.catalogRevision,
                supportedDriverKeysJson = PrinterJson.format.encodeToString(
                    agent.supportedDriverKeys,
                ),
                capabilitiesJson = agent.capabilities.toString(),
                status = agent.status,
                lastSeenAt = agent.lastSeenAt?.let(::instantMillis),
                syncState = SYNCED,
            ),
        )
        if (oldAgentId != agent.id) {
            dao.upsertPrintSetting(workspaceId, printAgentKey, agent.id)
        }
    }

    private suspend fun applyConfiguration(
        workspaceId: String,
        configuration: RemotePrintingConfiguration,
        localAgentId: String,
    ): List<String> = database.withTransaction {
        configuration.customMedia.forEach { remote ->
            dao.upsertPrinterMedia(
                PrinterMediaEntity(
                    id = remote.id,
                    workspaceId = workspaceId,
                    stableKey = remote.stableKey,
                    displayName = remote.displayName,
                    mediaType = remote.mediaType,
                    shape = remote.shape,
                    widthMm = remote.widthMm,
                    heightMm = remote.heightMm,
                    gapMm = remote.gapMm,
                    preferredRotation = remote.preferredRotation,
                    sourceCatalogKey = remote.sourceCatalogKey,
                    archivedAt = remote.archivedAt?.let(::instantMillis),
                    syncState = SYNCED,
                    updatedAt = instantMillis(remote.updatedAt),
                ),
            )
        }
        val templatePartition = partitionRemoteLabelTemplates(configuration.templates)
        templatePartition.accepted.forEach { remote ->
            val existing = dao.getLabelTemplate(workspaceId, remote.stableKey, remote.revision)
            dao.upsertLabelTemplate(
                LabelTemplateEntity(
                    id = existing?.id ?: remote.id,
                    workspaceId = workspaceId,
                    stableKey = remote.stableKey,
                    revision = remote.revision,
                    displayName = remote.displayName,
                    layoutFamily = remote.layoutFamily,
                    specificationJson = remote.specification.toString(),
                    lifecycleState = remote.lifecycleState,
                    syncState = SYNCED,
                    createdAt = instantMillis(remote.createdAt),
                ),
            )
        }
        configuration.profiles.forEach { remote ->
            val existing = dao.getPrinterProfile(workspaceId, remote.id)
            dao.upsertPrinterProfile(
                PrinterProfileEntity(
                    id = remote.id,
                    workspaceId = workspaceId,
                    displayName = remote.displayName,
                    catalogModelKey = remote.catalogModelKey,
                    catalogRevision = remote.catalogRevision,
                    mediaProfileId = remote.mediaProfileId,
                    catalogMediaKey = remote.catalogMediaKey,
                    assignedAgentId = remote.assignedAgentId.takeIf { it == localAgentId },
                    defaultTemplateKey = remote.defaultTemplateKey,
                    defaultTemplateRevision = remote.defaultTemplateRevision,
                    settingOverridesJson = remote.settingOverrides.toString(),
                    version = remote.version,
                    lifecycleState = remote.lifecycleState,
                    lastTestStatus = remote.lastTestStatus,
                    lastTestedAt = remote.lastTestedAt?.let(::instantMillis),
                    simulationOnly = existing?.simulationOnly ?: true,
                    syncState = SYNCED,
                    createdAt = instantMillis(remote.createdAt),
                    updatedAt = instantMillis(remote.updatedAt),
                ),
            )
        }
        val policy = configuration.policy
        if (policy.defaultProfileId == null) {
            dao.deletePrintSetting(workspaceId, DEFAULT_PROFILE_KEY)
        } else {
            dao.upsertPrintSetting(workspaceId, DEFAULT_PROFILE_KEY, policy.defaultProfileId)
        }
        dao.upsertPrintSetting(workspaceId, POLICY_MODE_KEY, policy.onLabelCreate)
        dao.upsertPrintSetting(
            workspaceId,
            PRINTING_POLICY_COPIES_KEY,
            policy.defaultCopies.toString(),
        )
        dao.upsertPrintSetting(workspaceId, POLICY_VERSION_KEY, policy.version.toString())
        dao.upsertPrintSetting(
            workspaceId,
            PRINTING_POLICY_TEMPLATE_KEY,
            policy.defaultTemplateKey,
        )
        dao.upsertPrintSetting(
            workspaceId,
            PRINTING_POLICY_TEMPLATE_REVISION,
            policy.defaultTemplateRevision.toString(),
        )
        templatePartition.rejected.map(RejectedRemoteLabelTemplate::label)
    }

    private fun PrinterProfileEntity.createRequest(agentId: String) = RemotePrinterProfileCreate(
        id = id,
        displayName = displayName,
        catalogModelKey = catalogModelKey,
        mediaProfileId = mediaProfileId,
        catalogMediaKey = catalogMediaKey,
        assignedAgentId = agentId,
        defaultTemplateKey = defaultTemplateKey,
        defaultTemplateRevision = defaultTemplateRevision,
        settingOverrides = settingsObject(),
    )

    private fun PrinterProfileEntity.patchRequest(expectedVersion: Int, agentId: String) =
        RemotePrinterProfilePatch(
            expectedVersion = expectedVersion,
            displayName = displayName,
            catalogModelKey = catalogModelKey,
            mediaProfileId = mediaProfileId,
            catalogMediaKey = catalogMediaKey,
            assignedAgentId = agentId,
            defaultTemplateKey = defaultTemplateKey,
            defaultTemplateRevision = defaultTemplateRevision,
            settingOverrides = settingsObject(),
        )

    private fun PrinterProfileEntity.settingsObject(): JsonObject = runCatching {
        PrinterJson.format.parseToJsonElement(settingOverridesJson).jsonObject
    }.getOrDefault(JsonObject(emptyMap()))

    private fun validateServerUrl(value: String): String {
        val normalized = PandaryPrinterApi.normalizeServerUrl(value)
        val secure = normalized.startsWith("https://", ignoreCase = true)
        val debugBuild = applicationContext.applicationInfo.flags and
            ApplicationInfo.FLAG_DEBUGGABLE != 0
        require(secure || debugBuild) {
            t("Release builds require an HTTPS Pandary server")
        }
        return normalized
    }

    @Suppress("DEPRECATION")
    private fun appVersion(): String? = applicationContext.packageManager
        .getPackageInfo(applicationContext.packageName, 0)
        .versionName

    private fun initialState(): PrinterServerState {
        val session = sessionStore.load() ?: return PrinterServerState()
        return stateFromSession(
            session,
            status = if (session.mustChangePassword) "password_change_required" else "offline",
        )
    }

    private fun stateFromSession(
        session: StoredServerSession,
        status: String,
        error: String? = null,
        lastSyncAt: Long? = null,
    ) = PrinterServerState(
        status = status,
        serverUrl = session.serverUrl,
        authenticated = true,
        accountEmail = session.accountEmail,
        workspaceName = session.workspaceName,
        accountId = session.accountId,
        workspaceId = session.workspaceId,
        collectionAuthorityKey = runCatching { session.collectionAuthorityKey() }.getOrNull(),
        role = session.role,
        mustChangePassword = session.mustChangePassword,
        lastSyncAt = lastSyncAt,
        lastError = error,
    )

    private fun Throwable.userMessage(): String = message
        ?.takeIf(String::isNotBlank)
        ?: t("Could not reach the Pandary server")

    /** Redemption must not be retried after an uncertain request outcome. */
    private fun pairingGrantErrorMessage(error: Throwable): String =
        when ((error as? PandaryApiException)?.statusCode) {
            401, 403, 410 ->
                t(
                    "This sign-in QR was used, expired, or revoked. Generate another QR and scan it again.",
                )

            else -> t("Could not sign in with this QR. Generate another QR and scan it again.")
        }

    private fun instantMillis(value: String): Long = Instant.parse(value).toEpochMilli()

    private fun sessionFromAuthentication(
        serverUrl: String,
        auth: MobileAuthResponse,
        deviceId: String,
        serverInstanceId: String?,
        trust: MobileLoginTrust = MobileLoginTrust.ExistingPairingOrPlatform,
    ): StoredServerSession = StoredServerSession(
        serverUrl = serverUrl,
        accessToken = auth.accessToken,
        expiresAt = instantMillis(auth.expiresAt),
        accountEmail = auth.account.email,
        workspaceName = auth.workspace.name,
        accountId = auth.account.id,
        workspaceId = auth.workspace.id,
        deviceId = authoritativeMobileDeviceId(auth, deviceId),
        refreshToken = requireNotNull(auth.refreshToken) {
            "The Pandary server did not issue a mobile refresh token"
        },
        refreshExpiresAt = auth.refreshExpiresAt?.let(::instantMillis)
            ?: error("The Pandary server omitted the refresh-token expiry"),
        role = auth.role,
        mustChangePassword = auth.account.mustChangePassword,
        serverInstanceId = serverInstanceId,
        trust = trust,
    )

    companion object {
        private const val DEFAULT_PROFILE_KEY = "printing_default_profile_id"
        private const val POLICY_MODE_KEY = "printing_policy_mode"
        private const val POLICY_VERSION_KEY = "printing_policy_version"
        private const val SYNCED = "Synced"
    }
}
