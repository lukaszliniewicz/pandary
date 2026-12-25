package io.github.lukaszliniewicz.pandary.sync

import io.github.lukaszliniewicz.pandary.discovery.PandaryServiceMetadata
import java.io.IOException
import java.time.Instant
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.runBlocking
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import okhttp3.OkHttpClient
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class MobileBootstrapCoordinatorTest {
    @Test
    fun validLifecycleStatesPreserveAllSevenFields() {
        val capabilityStates = listOf(
            MobileBootstrapState.AVAILABLE,
            MobileBootstrapState.EXPIRED,
            MobileBootstrapState.CONSUMED,
            MobileBootstrapState.REVOKED,
        )
        capabilityStates.forEach { state ->
            val status = MobileBootstrapStatus.fromRaw(statusJson(state = state))

            assertEquals(state, status.state)
            assertEquals(INSTALLATION_ID, status.installationId)
            assertEquals(ORIGIN, status.canonicalOrigin)
            assertEquals(EXPIRES_AT, status.expiresAt)
            assertEquals(state == MobileBootstrapState.AVAILABLE, status.acceptsOwnerCreation)
        }

        val bootstrapped = MobileBootstrapStatus.fromRaw(
            statusJson(
                state = MobileBootstrapState.BOOTSTRAPPED,
                bootstrapped = true,
                tokenRequired = false,
                available = false,
                expiresAt = null,
            ),
        )
        assertEquals(MobileBootstrapState.BOOTSTRAPPED, bootstrapped.state)
        assertFalse(bootstrapped.acceptsOwnerCreation)

        val unavailable = MobileBootstrapStatus.fromRaw(
            statusJson(
                state = MobileBootstrapState.UNAVAILABLE,
                available = false,
                expiresAt = null,
            ),
        )
        assertEquals(MobileBootstrapState.UNAVAILABLE, unavailable.state)
        assertFalse(unavailable.acceptsOwnerCreation)
    }

    @Test
    fun malformedMissingAndContradictoryStatusFailsClosed() {
        val malformed = listOf(
            statusJson().without("bootstrapped"),
            statusJson().without("bootstrap_token_required"),
            statusJson().without("bootstrap_available"),
            statusJson().without("bootstrap_state"),
            statusJson().without("expires_at"),
            statusJson().without("installation_id"),
            statusJson().without("canonical_origin"),
            statusJson(available = false),
            statusJson(state = MobileBootstrapState.UNAVAILABLE, expiresAt = EXPIRES_AT),
            statusJson(
                state = MobileBootstrapState.BOOTSTRAPPED,
                bootstrapped = true,
                tokenRequired = true,
                available = false,
                expiresAt = null,
            ),
            buildJsonObject {
                put("bootstrapped", true)
                put("bootstrap_token_required", false)
                put("bootstrap_available", false)
                put("bootstrap_state", "not-a-state")
                put("expires_at", JsonNull)
                put("installation_id", JsonNull)
                put("canonical_origin", JsonNull)
            },
            buildJsonObject {
                put("bootstrapped", "false")
                put("bootstrap_token_required", false)
                put("bootstrap_available", true)
                put("bootstrap_state", "available")
                put("expires_at", EXPIRES_AT)
                put("installation_id", INSTALLATION_ID)
                put("canonical_origin", ORIGIN)
            },
        )

        malformed.forEach { raw ->
            val status = MobileBootstrapStatus.fromRaw(raw)
            assertEquals(raw.toString(), MobileBootstrapState.UNAVAILABLE, status.state)
            assertFalse(status.acceptsOwnerCreation)
            assertFalse(status.bootstrapAvailable)
        }
    }

    @Test
    fun coordinatorAuthorizesTargetBeforeItReadsStatusAndRejectsIdentityMismatch() = runBlocking {
        val events = mutableListOf<String>()
        val api = FakeBootstrapApi(
            statuses = ArrayDeque(listOf(validStatus().copyWithInstanceId(OTHER_INSTALLATION_ID))),
            events = events,
        )
        val coordinator = MobileBootstrapCoordinator(
            FakeAuthorizer(events, FakeAuthorizedTarget(ORIGIN, INSTALLATION_ID, api, events)),
        )

        val state = coordinator.status(MobileBootstrapTarget.PublicPki(ORIGIN))

        assertEquals(listOf("authorize", "status"), events)
        assertTrue(state is MobileBootstrapCoordinatorState.Unavailable)
    }

    @Test
    fun statusAndConflictRefreshPropagateCancellation() = runBlocking {
        val statusError = runCatching {
            MobileBootstrapCoordinator(
                object : MobileBootstrapTargetAuthorizer {
                    override suspend fun authorize(
                        target: MobileBootstrapTarget,
                    ): AuthorizedMobileBootstrapTarget =
                        throw CancellationException("status cancelled")
                },
            ).status(MobileBootstrapTarget.PublicPki(ORIGIN))
        }.exceptionOrNull()
        assertTrue(statusError is CancellationException)

        val events = mutableListOf<String>()
        val api = RaceCancellingApi(events)
        val target = FakeAuthorizedTarget(ORIGIN, INSTALLATION_ID, api, events)
        val bootstrapError = runCatching {
            MobileBootstrapCoordinator(FakeAuthorizer(events, target)).bootstrap(
                MobileBootstrapTarget.NewPairing(ORIGIN, "pairing-public-data"),
                request(),
                "private-capability",
            )
        }.exceptionOrNull()

        assertTrue(bootstrapError is CancellationException)
        assertEquals(listOf("authorize", "status", "bootstrap", "status"), events)
        assertEquals(1, api.bootstrapCalls)
    }

    @Test
    fun explicitNoCodeStatusSuppressesCallerSuppliedCapability() = runBlocking {
        val events = mutableListOf<String>()
        val api = FakeBootstrapApi(
            statuses = ArrayDeque(listOf(statusFromJson(statusJson(tokenRequired = false)))),
            events = events,
        )
        val target = FakeAuthorizedTarget(ORIGIN, INSTALLATION_ID, api, events)

        val outcome = MobileBootstrapCoordinator(FakeAuthorizer(events, target)).bootstrap(
            MobileBootstrapTarget.PublicPki(ORIGIN),
            request(),
            "stale-private-capability",
        )

        assertTrue(outcome is MobileBootstrapOutcome.Created)
        assertEquals(listOf(null), api.capabilities)
        assertEquals(listOf("authorize", "status", "bootstrap", "commit"), events)
    }

    @Test
    fun definitivePreCommitRejectionsReopenAvailableFormWithoutRetryingBootstrap() = runBlocking {
        listOf(401, 403, 422).forEach { statusCode ->
            val events = mutableListOf<String>()
            val api = FakeBootstrapApi(
                statuses = ArrayDeque(listOf(validStatus())),
                bootstrapError = PandaryApiException(statusCode, "server response omitted"),
                events = events,
            )
            val target = FakeAuthorizedTarget(ORIGIN, INSTALLATION_ID, api, events)

            val outcome = MobileBootstrapCoordinator(FakeAuthorizer(events, target)).bootstrap(
                MobileBootstrapTarget.PublicPki(ORIGIN),
                request(),
                "transient-test-code",
            )

            val state = (outcome as? MobileBootstrapOutcome.State)?.state
            assertTrue(state is MobileBootstrapCoordinatorState.Available)
            state as MobileBootstrapCoordinatorState.Available
            assertTrue(state.status.acceptsOwnerCreation)
            assertTrue(state.detail.orEmpty().isNotBlank())
            assertEquals(listOf("authorize", "status", "bootstrap"), events)
            assertEquals(1, api.bootstrapCalls)
            assertEquals(0, target.commits)
        }
    }

    @Test
    fun ambiguousServerAndTransportFailuresRemainUnavailableWithoutRetryingBootstrap() =
        runBlocking {
            listOf<Throwable>(
                PandaryApiException(500, "server error"),
                IOException("network unavailable"),
            ).forEach { bootstrapError ->
                val events = mutableListOf<String>()
                val api = FakeBootstrapApi(
                    statuses = ArrayDeque(listOf(validStatus())),
                    bootstrapError = bootstrapError,
                    events = events,
                )
                val target = FakeAuthorizedTarget(ORIGIN, INSTALLATION_ID, api, events)

                val outcome = MobileBootstrapCoordinator(FakeAuthorizer(events, target)).bootstrap(
                    MobileBootstrapTarget.PublicPki(ORIGIN),
                    request(),
                    "transient-test-code",
                )

                val state = (outcome as? MobileBootstrapOutcome.State)?.state
                assertTrue(state is MobileBootstrapCoordinatorState.Unavailable)
                assertEquals(listOf("authorize", "status", "bootstrap"), events)
                assertEquals(1, api.bootstrapCalls)
                assertEquals(0, target.commits)
            }
        }

    @Test
    fun failedNewPairingNeverCommitsAnd409And410RefreshExactlyOnce() = runBlocking {
        val fourOhNineEvents = mutableListOf<String>()
        val fourOhNineApi = FakeBootstrapApi(
            statuses = ArrayDeque(
                listOf(
                    validStatus(),
                    statusFromJson(
                        statusJson(
                            state = MobileBootstrapState.BOOTSTRAPPED,
                            bootstrapped = true,
                            tokenRequired = false,
                            available = false,
                            expiresAt = null,
                        ),
                    ),
                ),
            ),
            bootstrapError = PandaryApiException(409, "owner-created"),
            events = fourOhNineEvents,
        )
        val fourOhNineTarget =
            FakeAuthorizedTarget(ORIGIN, INSTALLATION_ID, fourOhNineApi, fourOhNineEvents)
        val conflict = MobileBootstrapCoordinator(
            FakeAuthorizer(fourOhNineEvents, fourOhNineTarget),
        ).bootstrap(
            MobileBootstrapTarget.NewPairing(ORIGIN, "pairing-public-data"),
            request(),
            "private-capability",
        )

        assertTrue(conflict is MobileBootstrapOutcome.OwnerCreatedSignInRequired)
        assertEquals(listOf("authorize", "status", "bootstrap", "status"), fourOhNineEvents)
        assertEquals(0, fourOhNineTarget.commits)
        assertEquals(1, fourOhNineApi.bootstrapCalls)
        assertEquals("private-capability", fourOhNineApi.capabilities.single())

        val fourTenEvents = mutableListOf<String>()
        val fourTenApi = FakeBootstrapApi(
            statuses = ArrayDeque(
                listOf(
                    validStatus(),
                    statusFromJson(
                        statusJson(state = MobileBootstrapState.EXPIRED, available = false),
                    ),
                ),
            ),
            bootstrapError = PandaryApiException(410, "expired"),
            events = fourTenEvents,
        )
        val fourTenTarget = FakeAuthorizedTarget(ORIGIN, INSTALLATION_ID, fourTenApi, fourTenEvents)
        val gone = MobileBootstrapCoordinator(
            FakeAuthorizer(fourTenEvents, fourTenTarget),
        ).bootstrap(
            MobileBootstrapTarget.NewPairing(ORIGIN, "pairing-public-data"),
            request(),
            "private-capability",
        )

        assertTrue(gone is MobileBootstrapOutcome.State)
        assertEquals(listOf("authorize", "status", "bootstrap", "status"), fourTenEvents)
        assertEquals(0, fourTenTarget.commits)
        assertEquals(1, fourTenApi.bootstrapCalls)
    }

    @Test
    fun networkAuthorizerUsesStoredNewAndPublicTrustPathsBeforeStatus() = runBlocking {
        val pairing = FakePairing(ORIGIN, INSTALLATION_ID)

        val storedTrust = FakeTrust(storedPairing = pairing)
        NetworkMobileBootstrapTargetAuthorizer(storedTrust).authorize(
            MobileBootstrapTarget.StoredPairing(ORIGIN, INSTALLATION_ID),
        )
        assertEquals(listOf("stored", "private", "probe"), storedTrust.events)

        val newTrust = FakeTrust(parsedPairing = pairing)
        val authorizedNew = NetworkMobileBootstrapTargetAuthorizer(newTrust).authorize(
            MobileBootstrapTarget.NewPairing(ORIGIN, "pairing-public-data", INSTALLATION_ID),
        )
        assertEquals(listOf("parse", "private", "probe"), newTrust.events)
        assertFalse(newTrust.events.contains("commit"))
        authorizedNew.commitAfterOwnerAuthentication()
        assertEquals(listOf("parse", "private", "probe", "commit"), newTrust.events)

        val publicTrust = FakeTrust()
        NetworkMobileBootstrapTargetAuthorizer(publicTrust).authorize(
            MobileBootstrapTarget.PublicPki(ORIGIN, INSTALLATION_ID),
        )
        assertEquals(listOf("public", "probe"), publicTrust.events)
    }

    @Test
    fun networkAuthorizerRejectsPairingOrMetadataIdentityMismatchBeforeApiUse() = runBlocking {
        val pairingMismatch =
            FakeTrust(parsedPairing = FakePairing("https://other.example", INSTALLATION_ID))
        val pairingError = runCatching {
            NetworkMobileBootstrapTargetAuthorizer(pairingMismatch).authorize(
                MobileBootstrapTarget.NewPairing(ORIGIN, "pairing-public-data"),
            )
        }.exceptionOrNull()
        assertTrue(pairingError is IllegalArgumentException)
        assertEquals(listOf("parse"), pairingMismatch.events)

        val metadataMismatch = FakeTrust(metadataInstanceId = OTHER_INSTALLATION_ID)
        val metadataError = runCatching {
            NetworkMobileBootstrapTargetAuthorizer(metadataMismatch).authorize(
                MobileBootstrapTarget.PublicPki(ORIGIN, INSTALLATION_ID),
            )
        }.exceptionOrNull()
        assertTrue(metadataError is IllegalArgumentException)
        assertEquals(listOf("public", "probe"), metadataMismatch.events)
    }

    @Test
    fun successCommitsNewPairingOnlyAfterBootstrapWithoutPersistingCapabilityInOutcome() =
        runBlocking {
            val events = mutableListOf<String>()
            val api =
                FakeBootstrapApi(statuses = ArrayDeque(listOf(validStatus())), events = events)
            val target = FakeAuthorizedTarget(ORIGIN, INSTALLATION_ID, api, events)

            val outcome = MobileBootstrapCoordinator(FakeAuthorizer(events, target)).bootstrap(
                MobileBootstrapTarget.NewPairing(ORIGIN, "pairing-public-data"),
                request(),
                "private-capability",
            )

            assertTrue(outcome is MobileBootstrapOutcome.Created)
            assertEquals(listOf("authorize", "status", "bootstrap", "commit"), events)
            assertEquals(1, target.commits)
            assertFalse(outcome.toString().contains("private-capability"))
        }

    @Test
    fun pairingCommitFailureRepresentsServerCreatedOwnerAsSignInRecovery() = runBlocking {
        val events = mutableListOf<String>()
        val api = FakeBootstrapApi(
            statuses = ArrayDeque(
                listOf(
                    validStatus(),
                    statusFromJson(
                        statusJson(
                            state = MobileBootstrapState.BOOTSTRAPPED,
                            bootstrapped = true,
                            tokenRequired = false,
                            available = false,
                            expiresAt = null,
                        ),
                    ),
                ),
            ),
            events = events,
        )
        val target = FakeAuthorizedTarget(
            ORIGIN,
            INSTALLATION_ID,
            api,
            events,
            commitError = IllegalStateException("local pairing storage failed"),
        )

        val outcome = MobileBootstrapCoordinator(FakeAuthorizer(events, target)).bootstrap(
            MobileBootstrapTarget.NewPairing(ORIGIN, "pairing-public-data"),
            request(),
            "private-capability",
        )

        assertTrue(outcome is MobileBootstrapOutcome.OwnerCreatedSignInRequired)
        assertEquals(
            OwnerSignInRecovery.PAIRING_NOT_SAVED,
            (outcome as MobileBootstrapOutcome.OwnerCreatedSignInRequired).recovery,
        )
        assertEquals(listOf("authorize", "status", "bootstrap", "commit", "status"), events)
        assertEquals(1, api.bootstrapCalls)
    }

    private class FakeAuthorizer(
        private val events: MutableList<String>,
        private val target: AuthorizedMobileBootstrapTarget,
    ) : MobileBootstrapTargetAuthorizer {
        override suspend fun authorize(
            target: MobileBootstrapTarget,
        ): AuthorizedMobileBootstrapTarget {
            events += "authorize"
            return this.target
        }
    }

    private class FakeAuthorizedTarget(
        override val origin: String,
        override val instanceId: String,
        override val api: MobileBootstrapApi,
        private val events: MutableList<String>,
        private val commitError: Throwable? = null,
    ) : AuthorizedMobileBootstrapTarget {
        var commits = 0

        override fun commitAfterOwnerAuthentication() {
            commits += 1
            events += "commit"
            commitError?.let { throw it }
        }
    }

    private class FakeBootstrapApi(
        private val statuses: ArrayDeque<MobileBootstrapStatus>,
        private val bootstrapError: Throwable? = null,
        private val events: MutableList<String>,
    ) : MobileBootstrapApi {
        val capabilities = mutableListOf<String?>()
        var bootstrapCalls = 0

        override suspend fun authStatus(): MobileBootstrapStatus {
            events += "status"
            return statuses.removeFirstOrNull() ?: error("missing test status")
        }

        override suspend fun bootstrap(
            request: MobileBootstrapRequest,
            bootstrapCapability: String?,
        ): MobileAuthResponse {
            events += "bootstrap"
            bootstrapCalls += 1
            capabilities += bootstrapCapability
            bootstrapError?.let { throw it }
            return authResponse()
        }
    }

    private class RaceCancellingApi(private val events: MutableList<String>) : MobileBootstrapApi {
        private var statusCalls = 0
        var bootstrapCalls = 0

        override suspend fun authStatus(): MobileBootstrapStatus {
            events += "status"
            statusCalls += 1
            if (statusCalls == 1) return validStatus()
            throw CancellationException("race refresh cancelled")
        }

        override suspend fun bootstrap(
            request: MobileBootstrapRequest,
            bootstrapCapability: String?,
        ): MobileAuthResponse {
            events += "bootstrap"
            bootstrapCalls += 1
            throw PandaryApiException(409, "owner-created")
        }
    }

    private class FakePairing(override val origin: String, override val instanceId: String) :
        MobileBootstrapPairing

    private class FakeTrust(
        private val storedPairing: MobileBootstrapPairing? = null,
        private val parsedPairing: MobileBootstrapPairing = FakePairing(ORIGIN, INSTALLATION_ID),
        private val metadataInstanceId: String = INSTALLATION_ID,
    ) : MobileBootstrapTrustBoundary {
        val events = mutableListOf<String>()
        private val client = OkHttpClient()
        private val api = FakeBootstrapApi(ArrayDeque(listOf(validStatus())), events = events)

        override fun loadStoredPairing(origin: String): MobileBootstrapPairing? {
            events += "stored"
            return storedPairing
        }

        override fun parsePairing(payload: String): MobileBootstrapPairing {
            events += "parse"
            return parsedPairing
        }

        override fun privateCaClient(
            origin: String,
            pairing: MobileBootstrapPairing,
            expectedInstanceId: String,
        ): OkHttpClient {
            events += "private"
            return client
        }

        override fun publicPkiClient(origin: String): OkHttpClient {
            events += "public"
            return client
        }

        override suspend fun probe(
            origin: String,
            client: OkHttpClient,
            expectedInstanceId: String?,
        ): PandaryServiceMetadata {
            events += "probe"
            return metadata(metadataInstanceId)
        }

        override fun api(
            origin: String,
            client: OkHttpClient,
            instanceId: String,
        ): MobileBootstrapApi = api

        override fun commitPairing(pairing: MobileBootstrapPairing) {
            events += "commit"
        }
    }

    private companion object {
        const val ORIGIN = "https://pandary.example"
        const val INSTALLATION_ID = "0198d903-704d-7a00-a062-41df48cc9501"
        const val OTHER_INSTALLATION_ID = "0198d903-704d-7a00-a062-41df48cc9502"
        const val EXPIRES_AT = "2026-08-11T12:00:00Z"

        fun statusJson(
            state: MobileBootstrapState = MobileBootstrapState.AVAILABLE,
            bootstrapped: Boolean = false,
            tokenRequired: Boolean = true,
            available: Boolean = state == MobileBootstrapState.AVAILABLE,
            expiresAt: String? = EXPIRES_AT,
            installationId: String? = INSTALLATION_ID,
            origin: String? = ORIGIN,
        ) = buildJsonObject {
            put("bootstrapped", bootstrapped)
            put("bootstrap_token_required", tokenRequired)
            put("bootstrap_available", available)
            put("bootstrap_state", state.wireValue)
            if (expiresAt == null) put("expires_at", JsonNull) else put("expires_at", expiresAt)
            if (installationId ==
                null
            ) {
                put("installation_id", JsonNull)
            } else {
                put("installation_id", installationId)
            }
            if (origin ==
                null
            ) {
                put("canonical_origin", JsonNull)
            } else {
                put("canonical_origin", origin)
            }
        }

        fun statusFromJson(raw: JsonObject) = MobileBootstrapStatus.fromRaw(raw)

        fun JsonObject.without(name: String): JsonObject = JsonObject(filterKeys { it != name })

        fun validStatus() = statusFromJson(statusJson())

        fun MobileBootstrapStatus.copyWithInstanceId(instanceId: String): MobileBootstrapStatus =
            statusFromJson(
                statusJson(
                    state = state,
                    bootstrapped = bootstrapped,
                    tokenRequired = bootstrapTokenRequired,
                    available = bootstrapAvailable,
                    expiresAt = expiresAt,
                    installationId = instanceId,
                    origin = canonicalOrigin,
                ),
            )

        fun request() = MobileBootstrapRequest(
            email = "owner@example.test",
            password = "correct horse battery staple",
            displayName = "Owner",
            workspaceName = "Home",
            device = MobileDeviceRequest(
                id = "0198d903-704d-7a00-a062-41df48cc9503",
                displayName = "Android test device",
            ),
        )

        fun authResponse() = MobileAuthResponse(
            account = RemoteAccount(INSTALLATION_ID, "owner@example.test"),
            workspace = RemoteWorkspace(OTHER_INSTALLATION_ID, "Home", "home"),
            expiresAt = Instant.now().plusSeconds(300).toString(),
            refreshExpiresAt = Instant.now().plusSeconds(3_600).toString(),
            role = "owner",
            accessToken = "access-token",
            refreshToken = "refresh-token",
            tokenType = "bearer",
        )

        fun metadata(instanceId: String) = PandaryServiceMetadata(
            name = "Pandary",
            service = "pandary-api",
            version = "test",
            descriptor = "test",
            apiVersion = "v1",
            pythonTarget = "3.13",
            instanceId = instanceId,
            discoveryProtocol = 2,
        )
    }
}
