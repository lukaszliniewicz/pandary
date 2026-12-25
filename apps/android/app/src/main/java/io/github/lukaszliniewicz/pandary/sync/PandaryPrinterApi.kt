package io.github.lukaszliniewicz.pandary.sync

import io.github.lukaszliniewicz.pandary.data.category.RemoteCategory
import io.github.lukaszliniewicz.pandary.discovery.PandaryNetworkClients
import io.github.lukaszliniewicz.pandary.printing.PrinterJson
import io.github.lukaszliniewicz.pandary.text.t
import java.io.File
import java.io.IOException
import java.util.concurrent.TimeUnit
import kotlin.coroutines.resume
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.suspendCancellableCoroutine
import kotlinx.coroutines.withContext
import kotlinx.serialization.decodeFromString
import kotlinx.serialization.encodeToString
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.intOrNull
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import okhttp3.Call
import okhttp3.Callback
import okhttp3.HttpUrl
import okhttp3.HttpUrl.Companion.toHttpUrl
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.asRequestBody
import okhttp3.RequestBody.Companion.toRequestBody
import okhttp3.Response

class PandaryApiException(
    val statusCode: Int,
    message: String,
    val errorCode: String? = null,
    val expectedVersion: Int? = null,
    val currentVersion: Int? = null,
    val retryAfterMillis: Long? = null,
    /** Answers the second sign-in step together with a code; never shown or logged. */
    val challenge: String? = null,
    cause: Throwable? = null,
) : IOException(message, cause)

class PandaryPrinterApi(
    serverUrl: String,
    private val accessToken: String? = null,
    client: OkHttpClient? = null,
    serverInstanceId: String? = null,
) : PrinterQueueApi,
    MobileAuthenticationApi,
    CatalogueSyncApi,
    MobileBootstrapApi,
    ReviewApi,
    CategoryApi,
    LabelLookupApi {
    private val apiBase: HttpUrl = normalizeApiBase(serverUrl)
    private val client =
        boundedClient(client ?: PandaryNetworkClients.clientForOrigin(serverUrl, serverInstanceId))

    /**
     * After repeated failed sign-ins a server may ask for a Cloudflare Turnstile
     * check, which is a browser widget with no native form. Such a server is
     * signed in to on the web, and the phone is then connected with a QR code.
     *
     * An account may also ask for a [code] from an authenticator app. Without one this
     * fails with [SECOND_FACTOR_REQUIRED]; the caller asks for it and signs in again.
     */
    suspend fun login(request: MobileLoginRequest, code: String? = null): MobileAuthResponse = try {
        post("auth/login", request)
    } catch (error: PandaryApiException) {
        when (error.errorCode) {
            VERIFICATION_REQUIRED -> throw error.reworded(BROWSER_CHECK_REQUIRED)

            SECOND_FACTOR_REQUIRED -> answerSecondFactor(
                request,
                challenge = error.challenge ?: throw error,
                code = code ?: throw error.reworded(CODE_REQUIRED),
            )

            else -> throw error
        }
    }

    private suspend fun answerSecondFactor(
        request: MobileLoginRequest,
        challenge: String,
        code: String,
    ): MobileAuthResponse = try {
        post(
            "auth/login/second-factor",
            MobileSecondFactorRequest(
                challenge = challenge,
                code = code.trim(),
                workspaceSlug = request.workspaceSlug,
                device = request.device,
            ),
        )
    } catch (error: PandaryApiException) {
        throw if (error.errorCode == SECOND_FACTOR_WRONG) error.reworded(CODE_WRONG) else error
    }

    private fun PandaryApiException.reworded(message: String) = PandaryApiException(
        statusCode = statusCode,
        message = message,
        errorCode = errorCode,
        retryAfterMillis = retryAfterMillis,
        cause = this,
    )

    /** A single, non-retried exchange of a scanned short-lived sign-in grant. */
    suspend fun redeemPairingGrant(request: MobilePairingGrantRedeemRequest): MobileAuthResponse =
        post("auth/pairing-grants/redeem", request)

    override suspend fun authStatus(): MobileBootstrapStatus = MobileBootstrapStatus.fromRaw(
        getJsonObject("auth/status"),
    )

    /**
     * The one-time setup capability is intentionally accepted only as this
     * short-lived method argument.  It is never represented in the JSON DTO
     * and no retry policy is layered over this request.
     */
    override suspend fun bootstrap(
        request: MobileBootstrapRequest,
        bootstrapCapability: String?,
    ): MobileAuthResponse {
        val builder = Request.Builder()
            .url(resolve("auth/bootstrap"))
            .post(PrinterJson.format.encodeToString(request).toRequestBody(JSON_MEDIA_TYPE))
        bootstrapCapability
            ?.trim()
            ?.takeIf(String::isNotEmpty)
            ?.let { builder.header(BOOTSTRAP_CAPABILITY_HEADER, it) }
        return try {
            executeJson(builder.build())
        } catch (error: PandaryApiException) {
            // A hostile or misconfigured target must not get to reflect a
            // header capability into a propagated exception message.
            throw PandaryApiException(error.statusCode, "Pandary rejected owner setup")
        }
    }

    override suspend fun refresh(request: MobileRefreshRequest): MobileAuthResponse =
        post("auth/refresh", request)

    override suspend fun me(): MobileSessionView = get("auth/me")

    suspend fun changePassword(request: MobilePasswordChangeRequest) {
        execute(
            Request.Builder()
                .url(resolve("auth/change-password"))
                .post(PrinterJson.format.encodeToString(request).toRequestBody(JSON_MEDIA_TYPE))
                .build(),
        ).use { response ->
            if (!response.isSuccessful) throw apiError(response)
        }
    }

    suspend fun identitySessions(): List<RemoteIdentitySession> {
        val sessions = mutableListOf<RemoteIdentitySession>()
        var cursor: String? = null
        repeat(ACCOUNT_SECURITY_MAX_PAGES) {
            val page: RemoteIdentitySessionPage = getPage("identity/sessions", cursor)
            sessions += page.items
            cursor = page.nextCursor ?: return sessions
        }
        return sessions
    }

    suspend fun identityDevices(): List<RemoteIdentityDevice> {
        val devices = mutableListOf<RemoteIdentityDevice>()
        var cursor: String? = null
        repeat(ACCOUNT_SECURITY_MAX_PAGES) {
            val page: RemoteIdentityDevicePage = getPage("identity/devices", cursor)
            devices += page.items
            cursor = page.nextCursor ?: return devices
        }
        return devices
    }

    private suspend inline fun <reified T> getPage(path: String, cursor: String?): T = executeJson(
        Request.Builder()
            .url(
                resolve(path).newBuilder()
                    .addQueryParameter("limit", ACCOUNT_SECURITY_PAGE_SIZE.toString())
                    .apply { cursor?.let { addQueryParameter("cursor", it) } }
                    .build(),
            )
            .get()
            .build(),
    )

    suspend fun identityWorkspaces(): List<MobileWorkspaceMembership> = get("identity/workspaces")

    /**
     * The server revokes the current session when this succeeds. Callers must
     * never retry this request after an uncertain transport result.
     */
    suspend fun switchWorkspace(request: MobileWorkspaceSwitchRequest): MobileAuthResponse =
        post("auth/switch-workspace", request)

    suspend fun revokeIdentitySession(sessionId: String) {
        bodylessPost("identity/sessions/${canonicalIdentityId(sessionId)}/revoke")
    }

    suspend fun revokeIdentityDevice(deviceId: String) {
        bodylessPost("identity/devices/${canonicalIdentityId(deviceId)}/revoke")
    }

    suspend fun configuration(): RemotePrintingConfiguration = get("printing-configuration")

    override suspend fun changes(afterCursor: String?, limit: Int): RemoteChangePage {
        val url = resolve("sync/changes").newBuilder()
            .addQueryParameter("limit", limit.coerceIn(1, 2_000).toString())
            .apply { afterCursor?.let { addQueryParameter("after_cursor", it) } }
            .build()
        return executeJson(Request.Builder().url(url).get().build())
    }

    override suspend fun attributeDefinitions(): List<RemoteAttributeDefinition> =
        get("metadata/attribute-definitions")

    /** Categories are metadata choices only; lifecycle mutations stay server-admin-only. */
    override suspend fun categories(
        includeArchived: Boolean,
        includeLegacy: Boolean,
    ): List<RemoteCategory> {
        val url = resolve("metadata/categories").newBuilder()
            .addQueryParameter("include_archived", includeArchived.toString())
            .addQueryParameter("include_legacy", includeLegacy.toString())
            .build()
        return executeJson(Request.Builder().url(url).get().build())
    }

    override suspend fun resolveLabel(identifier: String): RemoteLabelLookup {
        val url = apiBase.newBuilder()
            .addPathSegment("labels")
            .addPathSegment(identifier.trim())
            .build()
        return executeJson(Request.Builder().url(url).get().build())
    }

    override suspend fun managedAttributeDefinitions(): List<RemoteAttributeDefinition> =
        get("metadata/attribute-definitions/manage")

    override suspend fun nodeKinds(): List<RemoteManagedNodeKind> = get("nodes/kinds")

    /**
     * Review values are intentionally decoded by a strict, bounded contract rather
     * than the permissive general API JSON decoder. A model proposal must never be
     * made actionable merely because an unknown response field was discarded.
     */
    override suspend fun reviewInbox(
        limit: Int,
    ): List<io.github.lukaszliniewicz.pandary.domain.ReviewDecompositionProposal> =
        reviewSplits(limit).proposals

    override suspend fun reviewSplits(limit: Int): ReviewSplitInbox {
        val boundedLimit = limit.coerceIn(1, REVIEW_INBOX_LIMIT)
        // The inbox mixes every kind of suggestion in confidence order; the phone acts on
        // splits only, so it follows the cursor until it has a full page of them.
        val collected =
            mutableListOf<io.github.lukaszliniewicz.pandary.domain.ReviewDecompositionProposal>()
        val seen = mutableSetOf<String>()
        var cursor: String? = null
        repeat(REVIEW_INBOX_MAX_PAGES) {
            val page = reviewInboxPage(REVIEW_INBOX_LIMIT, cursor)
            page.proposals.filterTo(collected) { seen.add(it.id) }
            cursor = page.nextCursor
            if (collected.size >= boundedLimit || cursor == null) {
                return ReviewSplitInbox(
                    proposals = collected.take(boundedLimit),
                    complete = cursor == null && collected.size <= boundedLimit,
                )
            }
        }
        return ReviewSplitInbox(collected.take(boundedLimit), complete = false)
    }

    private suspend fun reviewInboxPage(limit: Int, cursor: String?): ReviewInboxPage {
        val url = resolve("review").newBuilder()
            .addQueryParameter("limit", limit.toString())
            .apply { cursor?.let { addQueryParameter("cursor", it) } }
            .build()
        return execute(Request.Builder().url(url).get().build()).use { response ->
            if (!response.isSuccessful) throw apiError(response)
            val body = withContext(Dispatchers.IO) { response.boundedReviewUtf8Body() }
            withContext(Dispatchers.Default) { decodeReviewInboxPage(body, limit) }
        }
    }

    private fun Response.boundedReviewUtf8Body(): String {
        val declaredLength = body.contentLength()
        if (declaredLength > MAX_REVIEW_RESPONSE_BYTES) {
            throw IOException("Pandary Review response is too large")
        }
        val source = body.source()
        source.request(MAX_REVIEW_RESPONSE_BYTES + 1L)
        if (source.buffer.size > MAX_REVIEW_RESPONSE_BYTES) {
            throw IOException("Pandary Review response is too large")
        }
        return source.buffer.clone().readUtf8().takeIf(String::isNotBlank)
            ?: throw IOException("Pandary returned an empty response")
    }

    override suspend fun managedNodeKinds(): List<RemoteManagedNodeKind> = get("nodes/kinds/manage")

    override suspend fun createAttributeDefinition(
        request: AttributeDefinitionCreateRequest,
    ): RemoteAttributeDefinition = post("metadata/attribute-definitions", request)

    override suspend fun createAttributeDefinitionRevision(
        definitionId: String,
        request: AttributeDefinitionRevisionRequest,
    ): RemoteAttributeDefinition = post(
        "metadata/attribute-definitions/${canonicalAttributeDefinitionId(definitionId)}/revisions",
        request,
    )

    override suspend fun retireAttributeDefinition(
        definitionId: String,
        request: AttributeDefinitionLifecycleRequest,
    ): RemoteAttributeDefinition = post(
        "metadata/attribute-definitions/${canonicalAttributeDefinitionId(definitionId)}/retire",
        request,
    )

    override suspend fun restoreAttributeDefinition(
        definitionId: String,
        request: AttributeDefinitionLifecycleRequest,
    ): RemoteAttributeDefinition = post(
        "metadata/attribute-definitions/${canonicalAttributeDefinitionId(definitionId)}/restore",
        request,
    )

    override suspend fun node(nodeId: String): RemoteNodeDetail = get("nodes/$nodeId")

    override suspend fun collections(includeArchived: Boolean): List<RemoteCollection> =
        executeJson(
            Request.Builder()
                .url(
                    resolve("collections").newBuilder()
                        .addQueryParameter("include_archived", includeArchived.toString())
                        .build(),
                )
                .get()
                .build(),
        )

    override suspend fun replaceNodeCollections(
        nodeId: String,
        request: NodeCollectionsReplaceRequest,
        idempotencyKey: String,
    ): NodeCollectionsResponse = executeJson(
        Request.Builder()
            .url(resolve("nodes/$nodeId/collections"))
            .header("Idempotency-Key", idempotencyKey)
            .put(PrinterJson.format.encodeToString(request).toRequestBody(JSON_MEDIA_TYPE))
            .build(),
    )

    /** Idempotent by operation UUID: a lost response can be replayed safely. */
    override suspend fun decideReviewProposals(
        request: ReviewDecisionBatchRequest,
    ): ReviewDecisionBatchResult = executeJson(
        Request.Builder()
            .url(resolve("review/decisions"))
            .header("Idempotency-Key", request.operationId)
            .post(PrinterJson.format.encodeToString(request).toRequestBody(JSON_MEDIA_TYPE))
            .build(),
    )

    override suspend fun appendNodeObservation(
        nodeId: String,
        request: NodeObservationAppendRequest,
    ): RemoteNodeDetail = post("nodes/$nodeId/observations", request)

    override suspend fun createNode(
        request: NodeCreateRequest,
        idempotencyKey: String,
    ): RemoteNodeDetail = executeJson(
        Request.Builder()
            .url(resolve("nodes"))
            .header("Idempotency-Key", idempotencyKey)
            .post(PrinterJson.format.encodeToString(request).toRequestBody(JSON_MEDIA_TYPE))
            .build(),
    )

    override suspend fun updateNode(nodeId: String, request: NodeUpdateRequest): RemoteNodeDetail =
        patch("nodes/$nodeId", request)

    override suspend fun setNodeAttribute(
        nodeId: String,
        attributeKey: String,
        request: NodeAttributeValueRequest,
    ): RemoteNodeDetail = executeJson(
        Request.Builder()
            .url(resolve("nodes/$nodeId/attributes/$attributeKey"))
            .put(PrinterJson.format.encodeToString(request).toRequestBody(JSON_MEDIA_TYPE))
            .build(),
    )

    override suspend fun clearNodeAttribute(
        nodeId: String,
        attributeKey: String,
        request: NodeAttributeClearRequest,
    ): RemoteNodeDetail = post("nodes/$nodeId/attributes/$attributeKey/clear", request)

    suspend fun shareOptions(nodeId: String): ShareOptions = get("nodes/$nodeId/share-options")

    suspend fun shareLinks(nodeId: String): List<ShareLink> =
        get<ShareLinkList>("share-links?node_id=$nodeId").items

    suspend fun createShareLink(nodeId: String, request: ShareLinkRequest): CreatedShareLink =
        post("nodes/$nodeId/share-links", request)

    suspend fun stopShareLink(linkId: String) {
        execute(Request.Builder().url(resolve("share-links/$linkId")).delete().build()).use {
            if (!it.isSuccessful) throw apiError(it)
        }
    }

    internal suspend fun openRequests(): List<CatalogueRequest> =
        get<CatalogueRequestList>("requests").items

    internal suspend fun runRequest(id: String, answer: RequestRun): CatalogueRequest =
        post("requests/$id/do", answer)

    internal suspend fun undoRequest(id: String, answer: RequestAnswer): CatalogueRequest =
        post("requests/$id/undo", answer)

    internal suspend fun returnRequest(id: String, answer: RequestReturn): CatalogueRequest =
        post("requests/$id/return", answer)

    internal suspend fun dropRequest(id: String, version: Int) {
        val url = resolve("requests/$id?expected_version=$version")
        execute(Request.Builder().url(url).delete().build()).use {
            if (!it.isSuccessful) throw apiError(it)
        }
    }

    /** The small copy of a photo. The server may send the original while it has none yet. */
    suspend fun thumbnail(mediaId: String): ByteArray = photo(mediaId, "thumbnail")

    suspend fun photo(mediaId: String, variant: String): ByteArray {
        val request = Request.Builder().url(resolve("media/assets/$mediaId?variant=$variant"))
        return execute(request.get().build()).use { response ->
            if (!response.isSuccessful) throw apiError(response)
            withContext(Dispatchers.IO) {
                val source = response.body.source()
                if (source.request(
                        MAX_THUMBNAIL_BYTES + 1L,
                    )
                ) {
                    throw PandaryApiException(413, "Photo too large")
                }
                source.readByteArray()
            }
        }
    }

    override suspend fun runCommands(request: CatalogueCommandRequest) {
        post<CatalogueCommandRequest, JsonObject>("catalogue/commands", request)
    }

    override suspend fun moveNode(nodeId: String, request: NodeMoveRequest): RemoteNodeDetail =
        post("nodes/$nodeId/move", request)

    override suspend fun splitNode(
        nodeId: String,
        request: NodeSplitRequest,
        idempotencyKey: String,
    ): RemoteNodeLineageResult = executeJson(
        Request.Builder()
            .url(resolve("nodes/$nodeId/split"))
            .header("Idempotency-Key", idempotencyKey)
            .post(PrinterJson.format.encodeToString(request).toRequestBody(JSON_MEDIA_TYPE))
            .build(),
    )

    override suspend fun setRepresentativeMedia(
        nodeId: String,
        request: NodeRepresentativeMediaRequest,
        idempotencyKey: String,
    ): RemoteNodeDetail = executeJson(
        Request.Builder()
            .url(resolve("nodes/$nodeId/representative-media"))
            .header("Idempotency-Key", idempotencyKey)
            .put(PrinterJson.format.encodeToString(request).toRequestBody(JSON_MEDIA_TYPE))
            .build(),
    )

    override suspend fun archiveNode(
        nodeId: String,
        expectedVersion: Int,
        operationId: String,
        reason: String?,
    ): RemoteNodeDetail = lifecycleNodeMutation(
        nodeId = nodeId,
        route = "archive",
        expectedVersion = expectedVersion,
        operationId = operationId,
        reason = reason,
    )

    override suspend fun restoreNode(
        nodeId: String,
        expectedVersion: Int,
        operationId: String,
    ): RemoteNodeDetail = lifecycleNodeMutation(
        nodeId = nodeId,
        route = "restore",
        expectedVersion = expectedVersion,
        operationId = operationId,
    )

    override suspend fun processNode(
        nodeId: String,
        request: NodeProcessRequest,
    ): RemoteNodeProcess = post("nodes/$nodeId/process", request)

    override suspend fun processingRun(runId: String): RemoteProcessingRun =
        get("processing-runs/$runId")

    /**
     * This endpoint is deliberately bodyless. `idempotencyKey` is the canonical
     * durable outbox UUID and must remain identical across network retries.
     */
    override suspend fun retryProcessingRun(
        runId: String,
        idempotencyKey: String,
    ): RemoteProcessingRun = executeJson(
        Request.Builder()
            .url(resolve("processing-runs/$runId/retry"))
            .header("Idempotency-Key", idempotencyKey)
            .post(ByteArray(0).toRequestBody())
            .build(),
    )

    override suspend fun requestNodeReclassification(
        nodeId: String,
        request: NodeReclassificationRequest,
    ): RemoteNodeReclassification = post("nodes/$nodeId/reclassifications", request)

    override suspend fun nodeReclassification(
        reclassificationId: String,
    ): RemoteNodeReclassification = get("reclassifications/$reclassificationId")

    override suspend fun nodeReclassifications(
        nodeId: String,
        limit: Int,
    ): RemoteNodeReclassificationList {
        val url = resolve("reclassifications").newBuilder()
            .addQueryParameter("node_id", nodeId)
            .addQueryParameter("limit", limit.coerceIn(1, 100).toString())
            .build()
        return executeJson(Request.Builder().url(url).get().build())
    }

    override suspend fun createIngestionBatch(
        request: IngestionBatchRequest,
        idempotencyKey: String,
    ): RemoteIngestionBatch = executeJson(
        Request.Builder()
            .url(resolve("ingestion-batches"))
            .header("Idempotency-Key", idempotencyKey)
            .post(PrinterJson.format.encodeToString(request).toRequestBody(JSON_MEDIA_TYPE))
            .build(),
    )

    override suspend fun createUploadSession(request: UploadSessionRequest): RemoteUploadSession =
        post("media/uploads", request)

    override suspend fun uploadMedia(uploadUrl: String, file: File): RemoteUploadSession =
        executeJson(
            Request.Builder()
                .url(resolveUpload(uploadUrl))
                .put(file.asRequestBody(OCTET_STREAM_MEDIA_TYPE))
                .build(),
        )

    override suspend fun createCaptureRecovery(
        request: CaptureRecoveryCreateRequest,
    ): RemoteCaptureRecoveryView = executeRecoveryJson(
        Request.Builder()
            .url(resolve("capture-recoveries"))
            .post(PrinterJson.format.encodeToString(request).toRequestBody(JSON_MEDIA_TYPE))
            .build(),
    )

    override suspend fun completeCaptureRecovery(receiptId: String): RemoteCaptureRecoveryView =
        executeRecoveryJson(
            Request.Builder()
                .url(
                    resolve("capture-recoveries/${canonicalRecoveryReceiptId(receiptId)}/complete"),
                )
                .post(ByteArray(0).toRequestBody())
                .build(),
        )

    override suspend fun createLabel(request: LabelCreateRequest): List<RemoteLabel> =
        post("labels", request)

    suspend fun registerAgent(request: PrintAgentRegisterRequest): RemotePrintAgent =
        post("print-agents/register", request)

    override suspend fun heartbeatAgent(agentId: String): RemotePrintAgent =
        post("print-agents/$agentId/heartbeat", JsonObject(emptyMap()))

    override suspend fun claimJobs(
        agentId: String,
        request: PrintJobClaimRequest,
    ): List<RemoteClaimedPrintJob> = post("print-agents/$agentId/claim", request)

    override suspend fun startAttempt(
        jobId: String,
        request: PrintAttemptStartRequest,
    ): RemotePrintAttempt = post("print-jobs/$jobId/attempts", request)

    override suspend fun transitionAttempt(
        jobId: String,
        attemptId: String,
        request: PrintAttemptTransitionRequest,
    ): RemotePrintJob = post("print-jobs/$jobId/attempts/$attemptId/state", request)

    override suspend fun finishAttempt(
        jobId: String,
        attemptId: String,
        request: PrintAttemptFinishRequest,
    ): RemotePrintJob = post("print-jobs/$jobId/attempts/$attemptId/finish", request)

    suspend fun createProfile(request: RemotePrinterProfileCreate): RemotePrinterProfile =
        post("printer-profiles", request)

    suspend fun updateProfile(
        profileId: String,
        request: RemotePrinterProfilePatch,
    ): RemotePrinterProfile = patch("printer-profiles/$profileId", request)

    suspend fun logout() {
        execute(Request.Builder().url(resolve("auth/logout")).post(emptyJsonBody()).build()).use {
            if (!it.isSuccessful) throw apiError(it)
        }
    }

    private suspend fun bodylessPost(path: String) {
        execute(
            Request.Builder()
                .url(resolve(path))
                .post(ByteArray(0).toRequestBody())
                .build(),
        ).use { response ->
            if (!response.isSuccessful) throw apiError(response)
        }
    }

    private suspend inline fun <reified T> get(path: String): T = executeJson(
        Request.Builder().url(resolve(path)).get().build(),
    )

    private suspend fun getJsonObject(path: String): JsonObject = executeJson(
        Request.Builder().url(resolve(path)).get().build(),
    )

    private suspend inline fun <reified RequestType, reified ResponseType> post(
        path: String,
        body: RequestType,
    ): ResponseType = executeJson(
        Request.Builder()
            .url(resolve(path))
            .post(PrinterJson.format.encodeToString(body).toRequestBody(JSON_MEDIA_TYPE))
            .build(),
    )

    private suspend inline fun <reified RequestType, reified ResponseType> patch(
        path: String,
        body: RequestType,
    ): ResponseType = executeJson(
        Request.Builder()
            .url(resolve(path))
            .patch(PrinterJson.format.encodeToString(body).toRequestBody(JSON_MEDIA_TYPE))
            .build(),
    )

    /**
     * The lifecycle contract is a bodyless POST, not an empty JSON body. OkHttp
     * requires a RequestBody object for POST, so it receives a zero-byte body with
     * no media type; on the wire this is `Content-Length: 0` and no JSON payload.
     */
    private suspend fun lifecycleNodeMutation(
        nodeId: String,
        route: String,
        expectedVersion: Int,
        operationId: String,
        reason: String? = null,
    ): RemoteNodeDetail {
        val url = resolve("nodes/$nodeId/$route").newBuilder()
            .addQueryParameter("expected_version", expectedVersion.toString())
            .addQueryParameter("operation_id", operationId)
            .apply { reason?.let { addQueryParameter("reason", it) } }
            .build()
        return executeJson(
            Request.Builder()
                .url(url)
                .header("Idempotency-Key", operationId)
                .post(ByteArray(0).toRequestBody())
                .build(),
        )
    }

    private suspend inline fun <reified T> executeJson(request: Request): T =
        execute(request).use { response ->
            if (!response.isSuccessful) throw apiError(response)
            val body = withContext(Dispatchers.IO) { response.body.string() }
            if (body.isBlank()) throw IOException("Pandary returned an empty response")
            withContext(Dispatchers.Default) {
                PrinterJson.format.decodeFromString(body)
            }
        }

    /** Recovery views are a closed response contract; silently dropping a new
     * server field could otherwise make an identity or manifest check incomplete. */
    private suspend inline fun <reified T> executeRecoveryJson(request: Request): T =
        execute(request).use { response ->
            if (!response.isSuccessful) throw apiError(response)
            val body = withContext(Dispatchers.IO) { response.body.string() }
            if (body.isBlank()) throw IOException("Pandary returned an empty recovery response")
            withContext(Dispatchers.Default) {
                strictRecoveryJson.decodeFromString<T>(body)
            }
        }

    private suspend fun execute(request: Request): Response =
        suspendCancellableCoroutine { continuation ->
            val authenticated = if (accessToken.isNullOrBlank()) {
                request
            } else {
                request.newBuilder()
                    .header("Authorization", "Bearer $accessToken")
                    .build()
            }
            val call = client.newCall(authenticated)
            continuation.invokeOnCancellation {
                call.cancel()
            }
            call.enqueue(
                object : Callback {
                    override fun onFailure(call: Call, e: IOException) {
                        if (continuation.isActive) continuation.resumeWith(Result.failure(e))
                    }

                    override fun onResponse(call: Call, response: Response) {
                        if (continuation.isActive) {
                            // Closing may read from the network, so not on the caller's thread.
                            continuation.resume(response) { _, value, _ ->
                                client.dispatcher.executorService.execute(value::close)
                            }
                        } else {
                            response.close()
                        }
                    }
                },
            )
        }

    private fun resolve(path: String): HttpUrl = requireNotNull(apiBase.resolve(path)) {
        "Invalid Pandary API path"
    }

    private fun resolveUpload(path: String): HttpUrl = requireNotNull(apiBase.resolve(path)) {
        "Invalid Pandary upload URL"
    }

    private fun canonicalAttributeDefinitionId(value: String): String {
        val normalized = value.trim()
        require(
            normalized == normalized.lowercase() &&
                normalized.matches(ATTRIBUTE_DEFINITION_ID_PATTERN),
        ) {
            "Property definition identity is invalid"
        }
        return normalized
    }

    private fun canonicalRecoveryReceiptId(value: String): String {
        val normalized = value.trim()
        require(normalized.matches(RECOVERY_UUID_PATTERN)) {
            "Recovery receipt identity is invalid"
        }
        return normalized
    }

    private suspend fun apiError(response: Response): PandaryApiException {
        val raw = withContext(Dispatchers.IO) {
            runCatching { response.body.string() }.getOrDefault("")
        }
        val root = withContext(Dispatchers.Default) {
            runCatching { PrinterJson.format.decodeFromString<JsonObject>(raw) }.getOrNull()
        }
        val detailElement = root?.get("detail")
        val detailObject = runCatching { detailElement?.jsonObject }.getOrNull()
        val detail = runCatching { detailElement?.jsonPrimitive?.contentOrNull }.getOrNull()
            ?: detailObject?.get("message")?.jsonPrimitive?.contentOrNull
            ?: detailObject?.get("code")?.jsonPrimitive?.contentOrNull
        val retryAfterMillis = response.header("Retry-After")
            ?.trim()
            ?.toLongOrNull()
            ?.coerceAtLeast(0)
            ?.times(1_000)
        return PandaryApiException(
            statusCode = response.code,
            errorCode = detailObject?.get("code")?.jsonPrimitive?.contentOrNull,
            expectedVersion = detailObject?.get("expected_version")?.jsonPrimitive?.intOrNull,
            currentVersion = detailObject?.get("current_version")?.jsonPrimitive?.intOrNull,
            retryAfterMillis = retryAfterMillis,
            challenge = detailObject?.get("challenge")?.jsonPrimitive?.contentOrNull,
            message = detail?.take(800)
                ?: t("Pandary returned HTTP {code}", "code" to response.code),
        )
    }

    companion object {
        private val JSON_MEDIA_TYPE = "application/json; charset=utf-8".toMediaType()
        private val OCTET_STREAM_MEDIA_TYPE = "application/octet-stream".toMediaType()
        private const val BOOTSTRAP_CAPABILITY_HEADER = "X-Pandary-Bootstrap-Token"
        const val VERIFICATION_REQUIRED = "verification_required"
        val BROWSER_CHECK_REQUIRED: String
            get() = t(
                "This server wants a browser check before this sign-in. Sign in to Pandary in a browser, then use Account, Connect a phone to sign this phone in with a QR code.",
            )
        const val SECOND_FACTOR_REQUIRED = "second_factor_required"
        const val SECOND_FACTOR_WRONG = "second_factor_wrong"
        val CODE_REQUIRED: String
            get() = t("This account also asks for a code from an authenticator app.")

        val CODE_WRONG: String
            get() = t(
                "That code does not work. Codes change every 30 seconds, and each works once.",
            )
        private val ATTRIBUTE_DEFINITION_ID_PATTERN = Regex(
            "^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$",
        )
        private val RECOVERY_UUID_PATTERN = Regex(
            "^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$",
        )
        private val strictRecoveryJson = Json(PrinterJson.format) {
            ignoreUnknownKeys = false
        }
        private val defaultClient = OkHttpClient.Builder()
            .callTimeout(MAX_CALL_TIMEOUT_MILLIS, TimeUnit.MILLISECONDS)
            .connectTimeout(10, TimeUnit.SECONDS)
            .readTimeout(30, TimeUnit.SECONDS)
            .writeTimeout(30, TimeUnit.SECONDS)
            .retryOnConnectionFailure(false)
            .build()

        private const val MAX_CALL_TIMEOUT_MILLIS = 60_000L

        // Review is optional online assistance, so mobile fails closed instead of
        // materializing a server/model response beyond this explicit memory budget.
        private const val MAX_REVIEW_RESPONSE_BYTES = 16L * 1024L * 1024L
        private const val MAX_THUMBNAIL_BYTES = 16L * 1024L * 1024L

        private fun boundedClient(client: OkHttpClient): OkHttpClient {
            val configuredTimeout = client.callTimeoutMillis.toLong()
            return client.newBuilder()
                .followRedirects(false)
                .followSslRedirects(false)
                .apply {
                    if (configuredTimeout !in 1L..MAX_CALL_TIMEOUT_MILLIS) {
                        callTimeout(MAX_CALL_TIMEOUT_MILLIS, TimeUnit.MILLISECONDS)
                    }
                }
                .build()
        }

        private fun emptyJsonBody() = "{}".toRequestBody(JSON_MEDIA_TYPE)

        fun normalizeServerUrl(value: String): String {
            val trimmed = value.trim().trimEnd('/')
            require(trimmed.isNotEmpty()) { t("Enter the Pandary server URL") }
            val parsed = trimmed.toHttpUrl()
            require(parsed.scheme in setOf("http", "https")) {
                t("Pandary server URLs must use HTTP or HTTPS")
            }
            require(parsed.username.isEmpty() && parsed.password.isEmpty()) {
                t("Do not put credentials in the Pandary server URL")
            }
            require(parsed.query == null && parsed.fragment == null) {
                t("The Pandary server URL cannot contain a query or fragment")
            }
            return parsed.toString().trimEnd('/')
        }

        private fun normalizeApiBase(value: String): HttpUrl {
            val server = normalizeServerUrl(value)
            val withApi = if (server.endsWith("/api/v1")) server else "$server/api/v1"
            return "$withApi/".toHttpUrl()
        }
    }
}
