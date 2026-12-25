package io.github.lukaszliniewicz.pandary.sync

import io.github.lukaszliniewicz.pandary.printing.PrinterJson
import java.io.IOException
import java.util.concurrent.TimeUnit
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.async
import kotlinx.coroutines.cancelAndJoin
import kotlinx.coroutines.delay
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.withTimeout
import kotlinx.serialization.decodeFromString
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.jsonPrimitive
import okhttp3.OkHttpClient
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertThrows
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test

class PandaryPrinterApiTest {
    private lateinit var server: MockWebServer

    @Before
    fun startServer() {
        server = MockWebServer()
        server.start()
    }

    @After
    fun stopServer() {
        server.shutdown()
    }

    @Test
    fun appendObservationUsesAuthenticatedBodyIdentityWithoutExpectedVersion() = runBlocking {
        server.enqueue(
            MockResponse().setBody(
                """{"id":"0198ca25-1111-7000-8000-000000000004","parent_id":null,"kind":{"key":"item","display_name":"Item"},"provisional_name":"Glasses","description":null,"record_state":"ready","version":5,"properties":{},"created_at":"2026-10-12T10:00:00Z","updated_at":"2026-10-12T10:00:00Z","archived_at":null}""",
            ),
        )
        val api = PandaryPrinterApi(server.url("/").toString(), "access-token")
        val body = NodeObservationAppendRequest(
            observationId = "0198ca25-1111-7000-8000-000000000005",
            clientOperationId = "0198ca25-1111-7000-8000-000000000006",
            rawUserText = "  exact text  ",
            capturedAt = "2026-10-12T10:00:00Z",
        )
        api.appendNodeObservation("0198ca25-1111-7000-8000-000000000004", body)
        val request = requireNotNull(server.takeRequest(1, TimeUnit.SECONDS))
        assertEquals("POST", request.method)
        assertEquals(
            "/api/v1/nodes/0198ca25-1111-7000-8000-000000000004/observations",
            request.path,
        )
        assertEquals("Bearer access-token", request.getHeader("Authorization"))
        val json = request.body.readUtf8()
        assertTrue(json.contains("\"raw_user_text\":\"  exact text  \""))
        assertTrue(json.contains("\"client_operation_id\":\"${body.clientOperationId}\""))
        assertFalse(json.contains("expected_version"))
    }

    @Test
    fun cancelingCallerCancelsTheInFlightOkHttpCall() = runBlocking {
        server.enqueue(
            MockResponse()
                .setHeadersDelay(5, TimeUnit.SECONDS)
                .setResponseCode(204),
        )
        val client = OkHttpClient.Builder()
            .callTimeout(10, TimeUnit.SECONDS)
            .retryOnConnectionFailure(false)
            .build()
        val api = PandaryPrinterApi(
            serverUrl = server.url("/").toString(),
            accessToken = "access-token",
            client = client,
        )

        val request = async(Dispatchers.Default) { api.logout() }
        val recorded = server.takeRequest(1, TimeUnit.SECONDS)
        assertNotNull(recorded)

        withTimeout(1_000) { request.cancelAndJoin() }
        withTimeout(1_000) {
            while (client.dispatcher.runningCallsCount() != 0) delay(10)
        }

        assertTrue(request.isCancelled)
        assertEquals("/api/v1/auth/logout", recorded?.path)
    }

    @Test
    fun apiCallsNeverFollowRedirects() {
        server.enqueue(
            MockResponse()
                .setResponseCode(307)
                .addHeader("Location", server.url("/credential-sink")),
        )
        val api = PandaryPrinterApi(server.url("/").toString(), "access-token")

        val error = assertThrows(PandaryApiException::class.java) {
            runBlocking { api.logout() }
        }

        assertEquals(307, error.statusCode)
        assertEquals(1, server.requestCount)
    }

    @Test
    fun serverUrlsCannotEmbedCredentialsQueryOrFragment() {
        assertThrows(IllegalArgumentException::class.java) {
            PandaryPrinterApi.normalizeServerUrl("https://user:secret@pandary.example")
        }
        assertThrows(IllegalArgumentException::class.java) {
            PandaryPrinterApi.normalizeServerUrl("https://pandary.example?next=elsewhere")
        }
        assertThrows(IllegalArgumentException::class.java) {
            PandaryPrinterApi.normalizeServerUrl("https://pandary.example/#fragment")
        }
    }

    @Test
    fun mobileBootstrapUsesOnlyTheTransientHeaderForTheSetupCapability() = runBlocking {
        server.enqueue(
            MockResponse()
                .setResponseCode(201)
                .setBody(
                    """
                    {"account":{"id":"0198d903-704d-7a00-a062-41df48cc9501","email":"owner@example.test","display_name":"Owner","must_change_password":false},"workspace":{"id":"0198d903-704d-7a00-a062-41df48cc9502","name":"Home","slug":"home"},"expires_at":"2026-08-11T12:00:00Z","refresh_expires_at":"2026-08-12T12:00:00Z","role":"owner","access_token":"access-token","refresh_token":"refresh-token","token_type":"bearer"}
                    """.trimIndent(),
                ),
        )
        val api = PandaryPrinterApi(server.url("/").toString())

        api.bootstrap(
            MobileBootstrapRequest(
                email = "owner@example.test",
                password = "correct horse battery staple",
                displayName = "Owner",
                workspaceName = "Home",
                device = MobileDeviceRequest(
                    id = "0198d903-704d-7a00-a062-41df48cc9503",
                    displayName = "Android test device",
                ),
            ),
            "private-bootstrap-capability",
        )

        val request = requireNotNull(server.takeRequest(1, TimeUnit.SECONDS))
        val body = request.body.readUtf8()
        assertEquals("/api/v1/auth/bootstrap", request.path)
        assertEquals("private-bootstrap-capability", request.getHeader("X-Pandary-Bootstrap-Token"))
        assertFalse(body.contains("private-bootstrap-capability"))
        assertFalse(request.requestUrl.toString().contains("private-bootstrap-capability"))
        assertTrue(body.contains("\"client_kind\":\"mobile\""))

        server.enqueue(
            MockResponse().setResponseCode(201).setBody(
                """
                {"account":{"id":"0198d903-704d-7a00-a062-41df48cc9501","email":"owner@example.test","display_name":null,"must_change_password":false},"workspace":{"id":"0198d903-704d-7a00-a062-41df48cc9502","name":"Home","slug":"home"},"expires_at":"2026-08-11T12:00:00Z","refresh_expires_at":"2026-08-12T12:00:00Z","role":"owner","access_token":"access-token","refresh_token":"refresh-token","token_type":"bearer"}
                """.trimIndent(),
            ),
        )
        api.bootstrap(
            MobileBootstrapRequest(
                email = "owner@example.test",
                password = "correct horse battery staple",
                workspaceName = "Home",
                device = MobileDeviceRequest(
                    id = "0198d903-704d-7a00-a062-41df48cc9503",
                    displayName = "Android test device",
                ),
            ),
            "   ",
        )
        assertNull(
            requireNotNull(
                server.takeRequest(1, TimeUnit.SECONDS),
            ).getHeader("X-Pandary-Bootstrap-Token"),
        )

        server.enqueue(
            MockResponse().setResponseCode(403).setBody(
                """{"detail":"private-bootstrap-capability"}""",
            ),
        )
        val error = assertThrows(PandaryApiException::class.java) {
            runBlocking {
                api.bootstrap(
                    MobileBootstrapRequest(
                        email = "owner@example.test",
                        password = "correct horse battery staple",
                        workspaceName = "Home",
                        device = MobileDeviceRequest(
                            id = "0198d903-704d-7a00-a062-41df48cc9503",
                            displayName = "Android test device",
                        ),
                    ),
                    "private-bootstrap-capability",
                )
            }
        }
        assertFalse(requireNotNull(error.message).contains("private-bootstrap-capability"))
    }

    @Test
    fun loginPointsToQrPairingWhenTheServerWantsABrowserCheck() = runBlocking {
        server.enqueue(verificationRequired())
        val api = PandaryPrinterApi(server.url("/").toString())

        val error = assertThrows(PandaryApiException::class.java) {
            runBlocking { api.login(loginRequest()) }
        }

        assertEquals(403, error.statusCode)
        assertEquals(PandaryPrinterApi.VERIFICATION_REQUIRED, error.errorCode)
        assertEquals(PandaryPrinterApi.BROWSER_CHECK_REQUIRED, error.message)
        assertEquals(
            "Confirm that you are a person to continue signing in.",
            error.cause?.message,
        )
        assertEquals(1, server.requestCount)
    }

    @Test
    fun loginSaysThatTheAccountAlsoAsksForACode() = runBlocking {
        server.enqueue(secondFactorRequired())
        val api = PandaryPrinterApi(server.url("/").toString())

        val error = assertThrows(PandaryApiException::class.java) {
            runBlocking { api.login(loginRequest()) }
        }

        assertEquals(PandaryPrinterApi.SECOND_FACTOR_REQUIRED, error.errorCode)
        assertEquals(PandaryPrinterApi.CODE_REQUIRED, error.message)
        assertEquals(1, server.requestCount)
    }

    @Test
    fun loginAnswersTheChallengeWithTheCode() = runBlocking {
        server.enqueue(secondFactorRequired())
        server.enqueue(
            MockResponse().setBody(
                """{"account":{"id":"0198d903-704d-7a00-a062-41df48cc9501","email":"owner@example.test","display_name":null,"must_change_password":false},"workspace":{"id":"0198d903-704d-7a00-a062-41df48cc9502","name":"Home","slug":"home"},"expires_at":"2026-08-11T12:00:00Z","refresh_expires_at":"2026-08-12T12:00:00Z","role":"owner","access_token":"access-token","refresh_token":"refresh-token","token_type":"bearer"}""",
            ),
        )
        val api = PandaryPrinterApi(server.url("/").toString())

        val session = api.login(loginRequest(), code = " 123 456 ")

        assertEquals("access-token", session.accessToken)
        server.takeRequest(1, TimeUnit.SECONDS)
        val second = requireNotNull(server.takeRequest(1, TimeUnit.SECONDS))
        assertEquals("/api/v1/auth/login/second-factor", second.path)
        val body = PrinterJson.format.decodeFromString<JsonObject>(second.body.readUtf8())
        assertEquals("signed-challenge", body["challenge"]?.jsonPrimitive?.content)
        assertEquals("123 456", body["code"]?.jsonPrimitive?.content)
        assertEquals("mobile", body["client_kind"]?.jsonPrimitive?.content)
        assertFalse("password" in body)
    }

    @Test
    fun aWrongCodeIsExplained() = runBlocking {
        server.enqueue(secondFactorRequired())
        server.enqueue(
            MockResponse().setResponseCode(401).setBody(
                """{"detail":{"code":"second_factor_wrong","message":"The code is not valid."}}""",
            ),
        )
        val api = PandaryPrinterApi(server.url("/").toString())

        val error = assertThrows(PandaryApiException::class.java) {
            runBlocking { api.login(loginRequest(), code = "000000") }
        }

        assertEquals(PandaryPrinterApi.SECOND_FACTOR_WRONG, error.errorCode)
        assertEquals(PandaryPrinterApi.CODE_WRONG, error.message)
    }

    @Test
    fun structuredErrorsSurfaceTheirMessageRatherThanTheirCode() = runBlocking {
        server.enqueue(
            MockResponse().setResponseCode(503).setBody(
                """{"detail":{"code":"verification_unavailable","message":"Pandary cannot check this sign-in right now. Try again shortly.","provider":"turnstile"}}""",
            ),
        )
        val api = PandaryPrinterApi(server.url("/").toString())

        val error = assertThrows(PandaryApiException::class.java) {
            runBlocking { api.login(loginRequest()) }
        }

        assertEquals("verification_unavailable", error.errorCode)
        assertEquals(
            "Pandary cannot check this sign-in right now. Try again shortly.",
            error.message,
        )
        assertEquals(1, server.requestCount)
    }

    @Test
    fun pairingGrantRedeemSendsTheProbedServerInstallationSeparatelyFromThePhone() = runBlocking {
        val serverInstallationId = "0198d903-704d-7a00-a062-41df48cc9501"
        val phoneInstallationId = "0198d903-704d-7a00-a062-41df48cc9503"
        server.enqueue(
            MockResponse().setResponseCode(200).setBody(
                """{"account":{"id":"0198d903-704d-7a00-a062-41df48cc9504","email":"owner@example.test","display_name":"Owner","must_change_password":false},"workspace":{"id":"0198d903-704d-7a00-a062-41df48cc9505","name":"Home","slug":"home"},"device_id":"$phoneInstallationId","expires_at":"2026-08-11T12:00:00Z","refresh_expires_at":"2026-08-12T12:00:00Z","role":"owner","access_token":"access-token","refresh_token":"refresh-token","token_type":"bearer"}""",
            ),
        )
        val api = PandaryPrinterApi(server.url("/").toString())

        api.redeemPairingGrant(
            pairingGrantRedeemRequest(
                grant = "short-lived-test-grant",
                serverInstanceId = serverInstallationId,
                phoneInstallationId = phoneInstallationId,
                deviceDisplayName = "Android test device",
                appVersion = "1.2.3",
            ),
        )

        val request = requireNotNull(server.takeRequest(1, TimeUnit.SECONDS))
        val body = request.body.readUtf8()
        assertEquals("POST", request.method)
        assertEquals("/api/v1/auth/pairing-grants/redeem", request.path)
        assertTrue(body.contains("\"installation_id\":\"$serverInstallationId\""))
        assertTrue(body.contains("\"device\":{\"id\":\"$phoneInstallationId\""))
        assertFalse(body.contains("\"installation_id\":\"$phoneInstallationId\""))
    }

    @Test
    fun archiveAndRestoreUseBodylessPostsWithTheSameOperationIdInQueryAndHeader() = runBlocking {
        repeat(2) {
            server.enqueue(
                MockResponse().setResponseCode(200).setBody(remoteNodeJson()),
            )
        }
        val api = PandaryPrinterApi(server.url("/").toString(), "access-token")

        api.archiveNode(
            "node-1",
            expectedVersion = 7,
            operationId = "archive-operation",
            reason = "worn_out",
        )
        api.restoreNode("node-1", expectedVersion = 8, operationId = "restore-operation")

        val archive = requireNotNull(server.takeRequest(1, TimeUnit.SECONDS))
        assertEquals("POST", archive.method)
        assertEquals(
            "/api/v1/nodes/node-1/archive?expected_version=7&operation_id=archive-operation" +
                "&reason=worn_out",
            archive.path,
        )
        assertEquals("archive-operation", archive.getHeader("Idempotency-Key"))
        assertEquals(0L, archive.bodySize)
        assertNull(archive.getHeader("Content-Type"))

        val restore = requireNotNull(server.takeRequest(1, TimeUnit.SECONDS))
        assertEquals("POST", restore.method)
        assertEquals(
            "/api/v1/nodes/node-1/restore?expected_version=8&operation_id=restore-operation",
            restore.path,
        )
        assertEquals("restore-operation", restore.getHeader("Idempotency-Key"))
        assertEquals(0L, restore.bodySize)
        assertNull(restore.getHeader("Content-Type"))
    }

    @Test
    fun processUsesTheDurableUuidInItsBodyAndRetryUsesItOnlyAsABodylessHeader() = runBlocking {
        server.enqueue(
            MockResponse().setResponseCode(202).setBody(
                """{"run_id":"019ff900-0000-7000-8000-000000000001","state":"pending","profile_revision_id":"019ff900-0000-7000-8000-000000000002","observation_id":"019ff900-0000-7000-8000-000000000003","reused":false}""",
            ),
        )
        server.enqueue(
            MockResponse().setResponseCode(200).setBody(processingRunJson()),
        )
        val api = PandaryPrinterApi(server.url("/").toString(), "access-token")
        val operationId = "019ff900-0000-7000-8000-000000000004"

        api.processNode(
            "node-1",
            NodeProcessRequest(
                idempotencyKey = operationId,
                observationId = "019ff900-0000-7000-8000-000000000003",
                contextNote = "Only this run should use this hint",
            ),
        )
        api.retryProcessingRun("019ff900-0000-7000-8000-000000000001", operationId)

        val process = requireNotNull(server.takeRequest(1, TimeUnit.SECONDS))
        assertEquals("POST", process.method)
        assertEquals("/api/v1/nodes/node-1/process", process.path)
        assertNull(process.getHeader("Idempotency-Key"))
        val processBody = process.body.readUtf8()
        assertTrue(processBody.contains("\"idempotency_key\":\"$operationId\""))
        assertTrue(processBody.contains("\"observation_id\""))

        val retry = requireNotNull(server.takeRequest(1, TimeUnit.SECONDS))
        assertEquals("POST", retry.method)
        assertEquals(
            "/api/v1/processing-runs/019ff900-0000-7000-8000-000000000001/retry",
            retry.path,
        )
        assertEquals(operationId, retry.getHeader("Idempotency-Key"))
        assertEquals(0L, retry.bodySize)
        assertNull(retry.getHeader("Content-Type"))
    }

    @Test
    fun processingRunMissingRetryCapabilityDefaultsFailClosed() = runBlocking {
        server.enqueue(
            MockResponse().setResponseCode(200).setBody(
                processingRunJson().replace(
                    ",\"retry_idempotency_supported\":true",
                    "",
                ),
            ),
        )
        val api = PandaryPrinterApi(server.url("/").toString(), "access-token")

        val run = api.processingRun("019ff900-0000-7000-8000-000000000001")

        assertFalse(run.retryIdempotencySupported)
        assertEquals(
            "/api/v1/processing-runs/019ff900-0000-7000-8000-000000000001",
            requireNotNull(server.takeRequest(1, TimeUnit.SECONDS)).path,
        )
    }

    @Test
    fun correctionRequestKeepsIdempotencyInTheBodyAndExactStatusUsesGet() = runBlocking {
        server.enqueue(MockResponse().setResponseCode(201).setBody(reclassificationJson()))
        server.enqueue(MockResponse().setResponseCode(200).setBody(reclassificationJson()))
        val api = PandaryPrinterApi(server.url("/").toString(), "access-token")
        val operationId = "019ff900-0000-7000-8000-000000000004"

        val created = api.requestNodeReclassification(
            "019ff900-0000-7000-8000-000000000005",
            NodeReclassificationRequest(
                idempotencyKey = operationId,
                observationId = "019ff900-0000-7000-8000-000000000003",
                correctionNote = "This is a printer",
            ),
        )
        api.nodeReclassification(created.id)

        val request = requireNotNull(server.takeRequest(1, TimeUnit.SECONDS))
        assertEquals("POST", request.method)
        assertEquals(
            "/api/v1/nodes/019ff900-0000-7000-8000-000000000005/reclassifications",
            request.path,
        )
        assertNull(request.getHeader("Idempotency-Key"))
        val body = request.body.readUtf8()
        assertTrue(body.contains("\"idempotency_key\":\"$operationId\""))
        assertTrue(body.contains("\"correction_note\":\"This is a printer\""))

        val refresh = requireNotNull(server.takeRequest(1, TimeUnit.SECONDS))
        assertEquals("GET", refresh.method)
        assertEquals("/api/v1/reclassifications/${created.id}", refresh.path)
    }

    @Test
    fun personalSessionsAndDevicesNeverRequestAllAccountsAndRevocationIsBodyless() = runBlocking {
        server.enqueue(
            MockResponse().setResponseCode(200).setBody(
                """{"items":[{"id":"019ff900-0000-7000-8000-000000000011","account_id":"019ff900-0000-7000-8000-000000000010","account_email":"member@example.test","device_id":null,"device_name":"Firefox","client_kind":"web","created_at":"2026-08-12T10:00:00Z","last_used_at":null,"expires_at":"2026-08-12T11:00:00Z","refresh_expires_at":null,"revoked_at":null,"current":false}],"total":1,"next_cursor":null,"has_more":false}""",
            ),
        )
        server.enqueue(
            MockResponse().setResponseCode(200).setBody(
                """{"items":[{"id":"019ff900-0000-7000-8000-000000000012","account_id":"019ff900-0000-7000-8000-000000000010","account_email":"member@example.test","display_name":"Phone","platform":"android","app_version":"0.2","api_version":"v1","last_seen_at":"2026-08-12T10:00:00Z","revoked_at":null,"created_at":"2026-08-11T10:00:00Z","current":true}],"total":1,"next_cursor":null,"has_more":false}""",
            ),
        )
        server.enqueue(MockResponse().setResponseCode(204))
        server.enqueue(MockResponse().setResponseCode(204))
        val api = PandaryPrinterApi(server.url("/").toString(), "access-token")

        api.identitySessions()
        api.identityDevices()
        api.revokeIdentitySession("019ff900-0000-7000-8000-000000000011")
        api.revokeIdentityDevice("019ff900-0000-7000-8000-000000000012")

        val sessions = requireNotNull(server.takeRequest(1, TimeUnit.SECONDS))
        assertEquals("/api/v1/identity/sessions?limit=200", sessions.path)
        assertEquals("Bearer access-token", sessions.getHeader("Authorization"))
        assertFalse(
            requireNotNull(sessions.requestUrl).queryParameterNames.contains("all_accounts"),
        )
        val devices = requireNotNull(server.takeRequest(1, TimeUnit.SECONDS))
        assertEquals("/api/v1/identity/devices?limit=200", devices.path)
        assertFalse(requireNotNull(devices.requestUrl).queryParameterNames.contains("all_accounts"))
        val revokeSession = requireNotNull(server.takeRequest(1, TimeUnit.SECONDS))
        assertEquals(
            "/api/v1/identity/sessions/019ff900-0000-7000-8000-000000000011/revoke",
            revokeSession.path,
        )
        assertEquals(0L, revokeSession.bodySize)
        assertNull(revokeSession.getHeader("Content-Type"))
        val revokeDevice = requireNotNull(server.takeRequest(1, TimeUnit.SECONDS))
        assertEquals(
            "/api/v1/identity/devices/019ff900-0000-7000-8000-000000000012/revoke",
            revokeDevice.path,
        )
        assertEquals(0L, revokeDevice.bodySize)
        assertNull(revokeDevice.getHeader("Content-Type"))
    }

    @Test
    fun identityRevocationRejectsNonCanonicalIdsBeforeNetwork() {
        val api = PandaryPrinterApi(server.url("/").toString(), "access-token")

        assertThrows(IllegalArgumentException::class.java) {
            runBlocking {
                api.revokeIdentitySession("019FF900-0000-7000-8000-000000000011")
            }
        }

        assertEquals(0, server.requestCount)
    }

    @Test
    fun propertyDefinitionAdministrationUsesExactPathsBearerAndJsonBodies() = runBlocking {
        repeat(4) {
            server.enqueue(
                MockResponse().setResponseCode(
                    if (it ==
                        0
                    ) {
                        201
                    } else {
                        200
                    },
                ).setBody(attributeDefinitionJson()),
            )
        }
        val api = PandaryPrinterApi(server.url("/").toString(), "access-token")
        val definitionId = "019ff900-0000-7000-8000-000000000099"

        api.createAttributeDefinition(
            AttributeDefinitionCreateRequest(
                stableKey = "finish",
                displayName = "Finish",
                valueType = "enum",
                valueSchema = JsonObject(emptyMap()),
                applicableKindKeys = listOf("item"),
            ),
        )
        api.createAttributeDefinitionRevision(
            definitionId,
            AttributeDefinitionRevisionRequest(expectedRevision = 1, searchable = false),
        )
        api.retireAttributeDefinition(definitionId, AttributeDefinitionLifecycleRequest(2))
        api.restoreAttributeDefinition(definitionId, AttributeDefinitionLifecycleRequest(2))

        val create = requireNotNull(server.takeRequest(1, TimeUnit.SECONDS))
        assertEquals("POST", create.method)
        assertEquals("/api/v1/metadata/attribute-definitions", create.path)
        assertEquals("Bearer access-token", create.getHeader("Authorization"))
        assertNull(create.getHeader("X-CSRF-Token"))
        assertTrue(create.body.readUtf8().contains("\"stable_key\":\"finish\""))

        val revision = requireNotNull(server.takeRequest(1, TimeUnit.SECONDS))
        assertEquals(
            "/api/v1/metadata/attribute-definitions/$definitionId/revisions",
            revision.path,
        )
        assertTrue(revision.body.readUtf8().contains("\"expected_revision\":1"))

        val retire = requireNotNull(server.takeRequest(1, TimeUnit.SECONDS))
        assertEquals("/api/v1/metadata/attribute-definitions/$definitionId/retire", retire.path)
        assertTrue(retire.body.readUtf8().contains("\"expected_revision\":2"))

        val restore = requireNotNull(server.takeRequest(1, TimeUnit.SECONDS))
        assertEquals("/api/v1/metadata/attribute-definitions/$definitionId/restore", restore.path)
        assertTrue(restore.body.readUtf8().contains("\"expected_revision\":2"))
    }

    @Test
    fun propertyDefinitionAdministrationLoadsActiveAndManagedKindViewsSeparately() = runBlocking {
        val kind = """[{"id":"019ff900-0000-7000-8000-000000000002","key":"ite""" +
            """m","display_name":"Item","icon":null,"suggests_childre""" +
            """n":false,"label_by_default":false,"usually_portable":fal""" +
            """se,"is_structural":false,"is_system":true,"version":1,"a""" +
            """rchived_at":null}]"""
        server.enqueue(MockResponse().setResponseCode(200).setBody(kind))
        server.enqueue(MockResponse().setResponseCode(200).setBody(kind))
        val api = PandaryPrinterApi(server.url("/").toString(), "access-token")

        api.nodeKinds()
        api.managedNodeKinds()

        assertEquals(
            "/api/v1/nodes/kinds",
            requireNotNull(server.takeRequest(1, TimeUnit.SECONDS)).path,
        )
        assertEquals(
            "/api/v1/nodes/kinds/manage",
            requireNotNull(server.takeRequest(1, TimeUnit.SECONDS)).path,
        )
    }

    @Test
    fun workspaceListAndSwitchUseExactBearerContracts() = runBlocking {
        val workspaceId = "019ff900-0000-7000-8000-000000000001"
        val deviceId = "019ff900-0000-7000-8000-000000000002"
        server.enqueue(
            MockResponse().setResponseCode(200).setBody(
                """[{"id":"$workspaceId","name":"Home","slug":"home","role":"owner","membership_id":"019ff900-0000-7000-8000-000000000003","membership_version":2,"current":false}]""",
            ),
        )
        server.enqueue(
            MockResponse().setResponseCode(200).setBody(
                """{"account":{"id":"019ff900-0000-7000-8000-000000000004","email":"owner@example.test","display_name":null,"must_change_password":false},"workspace":{"id":"$workspaceId","name":"Home","slug":"home"},"device_id":"$deviceId","expires_at":"2026-08-14T10:00:00Z","refresh_expires_at":"2026-11-12T10:00:00Z","role":"owner","access_token":"next-access","refresh_token":"next-refresh","token_type":"bearer"}""",
            ),
        )
        val api = PandaryPrinterApi(server.url("/").toString(), "access-token")

        val memberships = api.identityWorkspaces()
        val switched = api.switchWorkspace(MobileWorkspaceSwitchRequest(workspaceId))

        assertEquals(workspaceId, memberships.single().id)
        assertEquals(2, memberships.single().membershipVersion)
        assertEquals(deviceId, switched.deviceId)
        val list = requireNotNull(server.takeRequest(1, TimeUnit.SECONDS))
        assertEquals("GET", list.method)
        assertEquals("/api/v1/identity/workspaces", list.path)
        assertEquals("Bearer access-token", list.getHeader("Authorization"))
        val change = requireNotNull(server.takeRequest(1, TimeUnit.SECONDS))
        assertEquals("POST", change.method)
        assertEquals("/api/v1/auth/switch-workspace", change.path)
        assertEquals("Bearer access-token", change.getHeader("Authorization"))
        assertEquals("{\"workspace_id\":\"$workspaceId\"}", change.body.readUtf8())
    }

    @Test
    fun propertyDefinitionAdministrationRejectsNonCanonicalIdBeforeNetwork() {
        val api = PandaryPrinterApi(server.url("/").toString(), "access-token")

        assertThrows(IllegalArgumentException::class.java) {
            runBlocking {
                api.retireAttributeDefinition(
                    "019FF900-0000-7000-8000-000000000099",
                    AttributeDefinitionLifecycleRequest(1),
                )
            }
        }
        assertEquals(0, server.requestCount)
    }

    @Test
    fun reviewResponseIsTransportBoundedBeforeJsonDecoding() = runBlocking {
        server.enqueue(
            MockResponse().setResponseCode(200).setBody("x".repeat(16 * 1024 * 1024 + 1)),
        )
        val api = PandaryPrinterApi(server.url("/").toString(), "access-token")

        val failure = runCatching { api.reviewInbox() }.exceptionOrNull()

        assertTrue(failure is IOException)
        assertTrue(failure?.message.orEmpty().contains("too large"))
    }

    @Test
    fun reviewFollowsTheCursorPastPagesWithoutSplits() = runBlocking {
        val node = "019ff900-0000-7000-8000-000000000020"
        fun proposal(id: Int, subject: String, field: String, valueType: String, value: String) =
            """{"id":"019ff900-0000-7000-8000-0000000000$id","node_id":"$node",""" +
                """"node_title":"Desk capture","node_kind":"item",""" +
                """"representative_media_id":null,""" +
                """"subject_type":"$subject","field_key":"$field","value":$value,"unit":null,""" +
                """"value_type":"$valueType","value_schema":{},"previous_value":null,""" +
                """"source_kind":"model","confidence":0.9,"evidence_note":null,""" +
                """"evidence_media":[],"created_at":"2026-08-14T10:00:00Z"}"""
        server.enqueue(
            MockResponse().setResponseCode(200).setBody(
                """{"proposals":[${proposal(31, "field", "title", "text", "\"Lamp\"")}],""" +
                    """"affected_record_count":1,"pending_count":2,""" +
                    """"next_cursor":"second page","has_more":true}""",
            ),
        )
        server.enqueue(
            MockResponse().setResponseCode(200).setBody(
                """{"proposals":[${proposal(
                    32,
                    "decomposition",
                    "record_split",
                    "item_list",
                    """[{"title":"Desk lamp"},{"title":"USB cable"}]""",
                )}],"affected_record_count":1,"pending_count":2,""" +
                    """"next_cursor":null,"has_more":false}""",
            ),
        )
        val api = PandaryPrinterApi(server.url("/").toString(), "access-token")

        val splits = api.reviewSplits()

        assertEquals(
            listOf("019ff900-0000-7000-8000-000000000032"),
            splits.proposals.map { it.id },
        )
        assertTrue(splits.complete)
        val first = requireNotNull(server.takeRequest(1, TimeUnit.SECONDS))
        assertEquals("/api/v1/review?limit=100", first.path)
        val second = requireNotNull(server.takeRequest(1, TimeUnit.SECONDS))
        assertEquals("/api/v1/review?limit=100&cursor=second%20page", second.path)
    }

    private fun secondFactorRequired() = MockResponse()
        .setResponseCode(403)
        .setBody(
            """{"detail":{"code":"second_factor_required","message":"This account asks for a code.","challenge":"signed-challenge","expires_in":300}}""",
        )

    private fun verificationRequired() = MockResponse()
        .setResponseCode(403)
        .setBody(
            """{"detail":{"code":"verification_required","message":"Confirm that you are a person to continue signing in.","provider":"turnstile"}}""",
        )

    private fun loginRequest() = MobileLoginRequest(
        email = "owner@example.test",
        password = "correct horse battery staple",
        device = MobileDeviceRequest(
            id = "0198d903-704d-7a00-a062-41df48cc9503",
            displayName = "Android test device",
        ),
    )

    private fun remoteNodeJson() =
        """{"id":"node-1","parent_id":null,"kind":{"key":"item","display_name":"Item"},"provisional_name":"Record","description":null,"record_state":"ready","version":7,"properties":{},"created_at":"2026-08-12T10:00:00Z","updated_at":"2026-08-12T10:00:00Z","archived_at":null}"""

    private fun processingRunJson() =
        """{"id":"019ff900-0000-7000-8000-000000000001","profile_revision_id":"019ff900-0000-7000-8000-000000000002","observation_id":"019ff900-0000-7000-8000-000000000003","state":"retry_wait","failure_code":"temporary","failure_detail":"Try again","created_at":"2026-08-12T10:00:00Z","started_at":null,"completed_at":"2026-08-12T10:01:00Z","updated_at":"2026-08-12T10:01:00Z","retry_idempotency_supported":true}"""

    private fun reclassificationJson() =
        """{"id":"019ff900-0000-7000-8000-000000000006","node_id":"019ff900-0000-7000-8000-000000000005","source_observation_id":"019ff900-0000-7000-8000-000000000003","processing_run_id":"019ff900-0000-7000-8000-000000000001","state":"generating","correction_note":"This is a printer","failure_code":null,"failure_detail":null,"version":1,"created_at":"2026-08-12T10:00:00Z","updated_at":"2026-08-12T10:00:00Z","reused":false}"""

    private fun attributeDefinitionJson() =
        """{"id":"019ff900-0000-7000-8000-000000000099","key":"finish","revision":2,"display_name":"Finish","value_type":"enum","value_schema":{"enum":["matte","gloss"]},"facetable":false,"searchable":true,"display_priority":0,"search_weight":1.0,"applicable_kind_keys":["item"],"is_system":false,"retired_at":null,"mutation_pin_supported":true}"""
}
