package io.github.lukaszliniewicz.pandary.sync

import io.github.lukaszliniewicz.pandary.discovery.PandaryNetworkClients
import io.github.lukaszliniewicz.pandary.discovery.PandaryPairingPayload
import io.github.lukaszliniewicz.pandary.discovery.PandaryServerEndpoint
import io.github.lukaszliniewicz.pandary.discovery.PandaryServerProbe
import io.github.lukaszliniewicz.pandary.discovery.PandaryServiceMetadata
import io.github.lukaszliniewicz.pandary.discovery.PandaryTlsClients
import io.github.lukaszliniewicz.pandary.text.t
import kotlinx.coroutines.CancellationException
import okhttp3.HttpUrl.Companion.toHttpUrl
import okhttp3.OkHttpClient

/**
 * Owner setup intentionally has no discovery-result constructor.  A caller
 * must name one of the three trust decisions that can authorize credentials:
 * an exact stored pairing, a newly scanned pairing, or a user-entered public
 * PKI HTTPS origin.
 */
sealed interface MobileBootstrapTarget {
    val origin: String

    data class StoredPairing(override val origin: String, val instanceId: String) :
        MobileBootstrapTarget

    data class NewPairing(
        override val origin: String,
        val pairingPayload: String,
        val expectedInstanceId: String? = null,
    ) : MobileBootstrapTarget

    data class PublicPki(override val origin: String, val expectedInstanceId: String? = null) :
        MobileBootstrapTarget
}

/** Future UI can render every lifecycle state without reinterpreting wire data. */
sealed interface MobileBootstrapCoordinatorState {
    data object Loading : MobileBootstrapCoordinatorState

    /** A pre-commit validation/authentication rejection may safely reopen this exact form. */
    data class Available(val status: MobileBootstrapStatus, val detail: String? = null) :
        MobileBootstrapCoordinatorState

    data class Expired(val status: MobileBootstrapStatus) : MobileBootstrapCoordinatorState

    data class Consumed(val status: MobileBootstrapStatus) : MobileBootstrapCoordinatorState

    data class Revoked(val status: MobileBootstrapStatus) : MobileBootstrapCoordinatorState

    data class Unavailable(val status: MobileBootstrapStatus, val detail: String? = null) :
        MobileBootstrapCoordinatorState

    data class Bootstrapped(val status: MobileBootstrapStatus) : MobileBootstrapCoordinatorState
}

sealed interface MobileBootstrapOutcome {
    data class State(val state: MobileBootstrapCoordinatorState) : MobileBootstrapOutcome

    /**
     * The server has an owner, so bootstrap must never be retried.  The caller
     * should offer ordinary sign-in and, when local pairing was not saved,
     * another scan of the pairing code first.
     */
    data class OwnerCreatedSignInRequired(
        val recovery: OwnerSignInRecovery,
        val authoritativeState: MobileBootstrapCoordinatorState? = null,
    ) : MobileBootstrapOutcome

    /**
     * Authentication has succeeded and any newly supplied pairing has been
     * committed.  It intentionally contains no setup capability.
     */
    class Created internal constructor(
        val authentication: MobileAuthResponse,
        val origin: String,
        val instanceId: String,
    ) : MobileBootstrapOutcome
}

enum class OwnerSignInRecovery {
    CREATED_ELSEWHERE,
    PAIRING_NOT_SAVED,
    LOCAL_SESSION_NOT_SAVED,
}

/** The small API surface the coordinator needs; it makes ordering testable. */
internal interface MobileBootstrapApi {
    suspend fun authStatus(): MobileBootstrapStatus

    suspend fun bootstrap(
        request: MobileBootstrapRequest,
        bootstrapCapability: String?,
    ): MobileAuthResponse
}

internal interface MobileBootstrapTargetAuthorizer {
    suspend fun authorize(target: MobileBootstrapTarget): AuthorizedMobileBootstrapTarget
}

internal interface AuthorizedMobileBootstrapTarget {
    val origin: String
    val instanceId: String
    val api: MobileBootstrapApi

    /** A new pairing is persisted only after the server accepted owner setup. */
    fun commitAfterOwnerAuthentication()
}

/**
 * The Android-specific trust primitives are behind this narrow boundary so
 * focused JVM tests can prove the authorization order without an Android
 * keystore or a live TLS server.
 */
internal interface MobileBootstrapTrustBoundary {
    fun loadStoredPairing(origin: String): MobileBootstrapPairing?

    fun parsePairing(payload: String): MobileBootstrapPairing

    fun privateCaClient(
        origin: String,
        pairing: MobileBootstrapPairing,
        expectedInstanceId: String,
    ): OkHttpClient

    fun publicPkiClient(origin: String): OkHttpClient

    suspend fun probe(
        origin: String,
        client: OkHttpClient,
        expectedInstanceId: String?,
    ): PandaryServiceMetadata

    fun api(origin: String, client: OkHttpClient, instanceId: String): MobileBootstrapApi

    fun commitPairing(pairing: MobileBootstrapPairing)
}

internal interface MobileBootstrapPairing {
    val origin: String
    val instanceId: String
}

class MobileBootstrapCoordinator internal constructor(
    private val authorizer: MobileBootstrapTargetAuthorizer,
) {
    constructor() : this(NetworkMobileBootstrapTargetAuthorizer())

    suspend fun status(target: MobileBootstrapTarget): MobileBootstrapCoordinatorState = try {
        val authorized = authorizer.authorize(target)
        stateFor(authoritativeStatus(authorized))
    } catch (error: Throwable) {
        error.rethrowIfCancellation()
        MobileBootstrapCoordinatorState.Unavailable(
            MobileBootstrapStatus.unavailable(),
            safeDetail(error),
        )
    }

    suspend fun bootstrap(
        target: MobileBootstrapTarget,
        request: MobileBootstrapRequest,
        bootstrapCapability: String?,
    ): MobileBootstrapOutcome {
        val authorized = try {
            authorizer.authorize(target)
        } catch (error: Throwable) {
            error.rethrowIfCancellation()
            return MobileBootstrapOutcome.State(
                MobileBootstrapCoordinatorState.Unavailable(
                    MobileBootstrapStatus.unavailable(),
                    safeDetail(error),
                ),
            )
        }
        val initial = try {
            authoritativeStatus(authorized)
        } catch (error: Throwable) {
            error.rethrowIfCancellation()
            return MobileBootstrapOutcome.State(
                MobileBootstrapCoordinatorState.Unavailable(
                    MobileBootstrapStatus.unavailable(),
                    safeDetail(error),
                ),
            )
        }
        if (!initial.acceptsOwnerCreation) return MobileBootstrapOutcome.State(stateFor(initial))
        val normalizedCapability = bootstrapCapability?.trim()?.takeIf(String::isNotEmpty)
        if (initial.bootstrapTokenRequired && normalizedCapability == null) {
            return MobileBootstrapOutcome.State(
                MobileBootstrapCoordinatorState.Unavailable(
                    initial,
                    t("Enter the server setup code to create the first owner."),
                ),
            )
        }

        val auth = try {
            authorized.api.bootstrap(
                request,
                normalizedCapability.takeIf { initial.bootstrapTokenRequired },
            )
        } catch (error: PandaryApiException) {
            return when (error.statusCode) {
                401, 403, 422 -> MobileBootstrapOutcome.State(
                    MobileBootstrapCoordinatorState.Available(
                        initial,
                        correctableBootstrapDetail(error.statusCode),
                    ),
                )

                409 -> MobileBootstrapOutcome.OwnerCreatedSignInRequired(
                    recovery = OwnerSignInRecovery.CREATED_ELSEWHERE,
                    authoritativeState = authoritativeStateAfterRace(authorized),
                )

                410 -> MobileBootstrapOutcome.State(stateAfterTerminalRace(authorized))

                else -> MobileBootstrapOutcome.State(
                    MobileBootstrapCoordinatorState.Unavailable(initial, safeDetail(error)),
                )
            }
        } catch (error: Throwable) {
            error.rethrowIfCancellation()
            return MobileBootstrapOutcome.State(
                MobileBootstrapCoordinatorState.Unavailable(initial, safeDetail(error)),
            )
        }
        return try {
            // This is the first process-wide mutation for a newly scanned CA.
            // If status or bootstrap fails, no pairing has been persisted.
            authorized.commitAfterOwnerAuthentication()
            MobileBootstrapOutcome.Created(auth, authorized.origin, authorized.instanceId)
        } catch (error: Throwable) {
            error.rethrowIfCancellation()
            // The server has created an owner, but this device cannot safely
            // continue until the pairing is scanned/imported again.  Refresh
            // status once so the caller enters sign-in recovery, never retry.
            MobileBootstrapOutcome.OwnerCreatedSignInRequired(
                recovery = OwnerSignInRecovery.PAIRING_NOT_SAVED,
                authoritativeState = authoritativeStateAfterRace(authorized),
            )
        }
    }

    private suspend fun authoritativeStateAfterRace(
        authorized: AuthorizedMobileBootstrapTarget,
    ): MobileBootstrapCoordinatorState = try {
        stateFor(authoritativeStatus(authorized))
    } catch (error: Throwable) {
        error.rethrowIfCancellation()
        MobileBootstrapCoordinatorState.Unavailable(
            MobileBootstrapStatus.unavailable(),
            safeDetail(error),
        )
    }

    private suspend fun stateAfterTerminalRace(
        authorized: AuthorizedMobileBootstrapTarget,
    ): MobileBootstrapCoordinatorState = try {
        stateFor(authoritativeStatus(authorized))
    } catch (error: Throwable) {
        error.rethrowIfCancellation()
        MobileBootstrapCoordinatorState.Unavailable(
            MobileBootstrapStatus.unavailable(),
            safeDetail(error),
        )
    }

    private suspend fun authoritativeStatus(
        authorized: AuthorizedMobileBootstrapTarget,
    ): MobileBootstrapStatus = authorized.api.authStatus().takeIf {
        it.isBoundTo(authorized.origin, authorized.instanceId)
    } ?: MobileBootstrapStatus.unavailable()

    private fun stateFor(status: MobileBootstrapStatus): MobileBootstrapCoordinatorState =
        when (status.state) {
            MobileBootstrapState.AVAILABLE -> MobileBootstrapCoordinatorState.Available(status)

            MobileBootstrapState.EXPIRED -> MobileBootstrapCoordinatorState.Expired(status)

            MobileBootstrapState.CONSUMED -> MobileBootstrapCoordinatorState.Consumed(status)

            MobileBootstrapState.REVOKED -> MobileBootstrapCoordinatorState.Revoked(status)

            MobileBootstrapState.BOOTSTRAPPED -> MobileBootstrapCoordinatorState.Bootstrapped(
                status,
            )

            MobileBootstrapState.UNAVAILABLE -> MobileBootstrapCoordinatorState.Unavailable(status)
        }

    private fun safeDetail(error: Throwable): String = when (error) {
        is PandaryApiException -> when (error.statusCode) {
            401, 403 -> t("The server rejected owner setup. Check the setup code.")
            409 -> t("Another owner was created. Sign in instead.")
            410 -> t("The server setup capability is no longer usable.")
            else -> t("Could not complete owner setup with this server.")
        }

        is IllegalArgumentException -> t("The selected server cannot be used for owner setup.")

        else -> t("Could not reach the Pandary server.")
    }

    /**
     * Only these explicit pre-commit responses can safely return to the same
     * form. Do not expose a server response body here: it can contain input or
     * header material and must not be reflected into UI state.
     */
    private fun correctableBootstrapDetail(statusCode: Int): String = when (statusCode) {
        401, 403 -> t("The server rejected the setup code. Enter it again and resubmit.")
        422 -> t("Check the owner details and setup code, then resubmit.")
        else -> t("Check the owner details and resubmit.")
    }

    private fun Throwable.rethrowIfCancellation() {
        if (this is CancellationException) throw this
    }
}

/** Android implementation of the exact pairing/public-PKI admission policy. */
internal class NetworkMobileBootstrapTargetAuthorizer(
    private val trust: MobileBootstrapTrustBoundary = AndroidMobileBootstrapTrustBoundary(),
) : MobileBootstrapTargetAuthorizer {
    override suspend fun authorize(target: MobileBootstrapTarget): AuthorizedMobileBootstrapTarget {
        val origin = normalizeHttpsOrigin(target.origin)
        return when (target) {
            is MobileBootstrapTarget.StoredPairing -> {
                requireValidInstanceId(target.instanceId)
                val pairing = requireNotNull(trust.loadStoredPairing(origin)) {
                    "Pair this Pandary server before creating an owner."
                }
                require(pairing.origin.equals(origin, ignoreCase = true)) {
                    "The stored pairing belongs to a different server origin"
                }
                require(pairing.instanceId.equals(target.instanceId, ignoreCase = true)) {
                    "The stored pairing belongs to a different Pandary installation"
                }
                val client = trust.privateCaClient(origin, pairing, target.instanceId)
                val metadata = trust.probe(origin, client, target.instanceId)
                requireMetadataIdentity(metadata, target.instanceId)
                authorized(origin, metadata, client, pairing = null)
            }

            is MobileBootstrapTarget.NewPairing -> {
                target.expectedInstanceId?.let(::requireValidInstanceId)
                val pairing = trust.parsePairing(target.pairingPayload)
                require(pairing.origin.equals(origin, ignoreCase = true)) {
                    "The pairing code belongs to a different server origin"
                }
                require(
                    target.expectedInstanceId == null ||
                        pairing.instanceId.equals(target.expectedInstanceId, ignoreCase = true),
                ) {
                    "The pairing code belongs to a different Pandary installation"
                }
                val client = trust.privateCaClient(origin, pairing, pairing.instanceId)
                val metadata = trust.probe(origin, client, pairing.instanceId)
                requireMetadataIdentity(metadata, pairing.instanceId)
                authorized(origin, metadata, client, pairing)
            }

            is MobileBootstrapTarget.PublicPki -> {
                target.expectedInstanceId?.let(::requireValidInstanceId)
                val client = trust.publicPkiClient(origin)
                val metadata = trust.probe(origin, client, target.expectedInstanceId)
                requireMetadataIdentity(metadata, target.expectedInstanceId)
                authorized(origin, metadata, client, pairing = null)
            }
        }
    }

    private fun authorized(
        origin: String,
        metadata: PandaryServiceMetadata,
        client: OkHttpClient,
        pairing: MobileBootstrapPairing?,
    ): AuthorizedMobileBootstrapTarget {
        requireValidInstanceId(metadata.instanceId)
        return object : AuthorizedMobileBootstrapTarget {
            override val origin: String = origin
            override val instanceId: String = metadata.instanceId
            override val api: MobileBootstrapApi = trust.api(origin, client, metadata.instanceId)

            override fun commitAfterOwnerAuthentication() {
                pairing?.let(trust::commitPairing)
            }
        }
    }
}

private class AndroidMobileBootstrapTrustBoundary : MobileBootstrapTrustBoundary {
    override fun loadStoredPairing(origin: String): MobileBootstrapPairing? =
        PandaryNetworkClients.pairingForOrigin(origin)?.let(::AndroidMobileBootstrapPairing)

    override fun parsePairing(payload: String): MobileBootstrapPairing =
        AndroidMobileBootstrapPairing(PandaryPairingPayload.parse(payload))

    override fun privateCaClient(
        origin: String,
        pairing: MobileBootstrapPairing,
        expectedInstanceId: String,
    ): OkHttpClient {
        val payload = (pairing as? AndroidMobileBootstrapPairing)?.payload
            ?: throw IllegalArgumentException("Invalid private CA pairing")
        return PandaryTlsClients.strictClient(
            PandaryServerEndpoint(origin),
            payload,
            expectedInstanceId,
        )
    }

    override fun publicPkiClient(origin: String): OkHttpClient =
        PandaryTlsClients.strictClient(PandaryServerEndpoint(origin))

    override suspend fun probe(
        origin: String,
        client: OkHttpClient,
        expectedInstanceId: String?,
    ): PandaryServiceMetadata = PandaryServerProbe(client).probe(origin, expectedInstanceId)

    override fun api(origin: String, client: OkHttpClient, instanceId: String): MobileBootstrapApi =
        PandaryPrinterApi(origin, client = client, serverInstanceId = instanceId)

    override fun commitPairing(pairing: MobileBootstrapPairing) {
        val payload = (pairing as? AndroidMobileBootstrapPairing)?.payload
            ?: throw IllegalArgumentException("Invalid private CA pairing")
        PandaryNetworkClients.importPairing(payload)
    }
}

private class AndroidMobileBootstrapPairing(val payload: PandaryPairingPayload) :
    MobileBootstrapPairing {
    override val origin: String get() = payload.origin
    override val instanceId: String get() = payload.instanceId
}

private fun normalizeHttpsOrigin(value: String): String {
    val normalized = PandaryPrinterApi.normalizeServerUrl(value)
    val parsed = normalized.toHttpUrl()
    require(parsed.scheme == "https") { "Owner setup requires an HTTPS Pandary server" }
    require(parsed.encodedPath in listOf("", "/")) {
        "Owner setup requires a Pandary server origin"
    }
    return normalized
}

private fun requireValidInstanceId(value: String) {
    require(runCatching { java.util.UUID.fromString(value) }.isSuccess) {
        "The Pandary server returned an invalid identity"
    }
}

private fun requireMetadataIdentity(metadata: PandaryServiceMetadata, expectedInstanceId: String?) {
    requireValidInstanceId(metadata.instanceId)
    require(
        expectedInstanceId == null ||
            metadata.instanceId.equals(expectedInstanceId, ignoreCase = true),
    ) {
        "The Pandary server identity changed before owner setup"
    }
}
