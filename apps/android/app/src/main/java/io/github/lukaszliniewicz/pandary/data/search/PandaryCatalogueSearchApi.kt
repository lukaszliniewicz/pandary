package io.github.lukaszliniewicz.pandary.data.search

import io.github.lukaszliniewicz.pandary.discovery.PandaryNetworkClients
import io.github.lukaszliniewicz.pandary.domain.validateCatalogueFilters
import io.github.lukaszliniewicz.pandary.printing.PrinterJson
import io.github.lukaszliniewicz.pandary.sync.PandaryApiException
import io.github.lukaszliniewicz.pandary.sync.PandaryPrinterApi
import io.github.lukaszliniewicz.pandary.text.t
import java.io.IOException
import java.io.OutputStream
import java.util.Base64
import java.util.concurrent.TimeUnit
import kotlin.coroutines.resume
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.suspendCancellableCoroutine
import kotlinx.coroutines.withContext
import kotlinx.serialization.decodeFromString
import kotlinx.serialization.encodeToString
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import okhttp3.Call
import okhttp3.Callback
import okhttp3.HttpUrl
import okhttp3.HttpUrl.Companion.toHttpUrl
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody
import okhttp3.Response
import okio.BufferedSink

class PandaryCatalogueSearchApi(
    serverUrl: String,
    private val accessToken: String,
    client: OkHttpClient? = null,
    serverInstanceId: String? = null,
) : CatalogueSearchApi {
    private val apiBase: HttpUrl = normalizeApiBase(serverUrl)
    private val requestClient: OkHttpClient =
        client ?: PandaryNetworkClients.clientForOrigin(serverUrl, serverInstanceId)

    init {
        require(accessToken.isNotBlank()) { "An authenticated mobile session is required" }
    }

    override suspend fun search(
        request: CatalogueTextSearchRequest,
    ): RemoteCatalogueSearchResponse {
        validateCatalogueFilters(request.propertyFilters, request.tag).getOrThrow()
        require(request.query.length <= MAX_TEXT_QUERY_CHARACTERS) {
            "Catalogue searches must be $MAX_TEXT_QUERY_CHARACTERS characters or fewer"
        }
        require(request.offset >= 0) { "Catalogue search offset cannot be negative" }
        if (request.mode != CatalogueSearchMode.Lexical) {
            require(request.semanticSources.isNotEmpty()) {
                "Select at least one semantic search source"
            }
        }
        val url = resolve("catalogue").newBuilder()
            .addQueryParameter("search_mode", request.mode.wireValue)
            .addQueryParameter("limit", request.limit.coerceIn(1, MAX_RESULTS).toString())
            .addQueryParameter("offset", request.offset.coerceAtMost(MAX_OFFSET).toString())
            .apply {
                request.query.trim().takeIf(String::isNotEmpty)?.let { addQueryParameter("q", it) }
                request.scope?.let { addQueryParameter("scope", it.wireValue) }
                request.categoryId
                    ?.trim()
                    ?.takeIf(String::isNotEmpty)
                    ?.let { addQueryParameter("category_id", it) }
                request.collectionId
                    ?.trim()
                    ?.takeIf(String::isNotEmpty)
                    ?.let { addQueryParameter("collection_id", it) }
                if (request.propertyFilters.isNotEmpty()) {
                    addQueryParameter(
                        "property_filters",
                        PrinterJson.format.encodeToString(request.propertyFilters),
                    )
                }
                request.tag?.trim()?.takeIf(String::isNotEmpty)?.let { tagValue ->
                    addQueryParameter("tag", tagValue)
                }
                if (request.mode != CatalogueSearchMode.Lexical) {
                    CatalogueSemanticSource.entries
                        .filter(request.semanticSources::contains)
                        .forEach { source ->
                            addQueryParameter("semantic_sources", source.wireValue)
                        }
                }
            }
            .build()
        return executeJson(Request.Builder().url(url).get().build())
    }

    override suspend fun searchByImage(
        request: CatalogueImageSearchRequest,
    ): RemoteCatalogueSearchResponse {
        validateCatalogueFilters(request.propertyFilters, request.tag).getOrThrow()
        require(request.bytes.isNotEmpty()) { "Choose a non-empty image" }
        require(request.bytes.size <= MAX_IMAGE_BYTES) { "Choose an image no larger than 10 MB" }
        val mediaType = request.mediaType.substringBefore(';').trim().lowercase()
        require(mediaType in ALLOWED_IMAGE_MEDIA_TYPES) { "That image type is not supported" }
        require(request.offset >= 0) { "Catalogue image-search offset cannot be negative" }
        val payload = CatalogueImageSearchPayload(
            mediaType = mediaType,
            base64Data = "",
            locationId = request.locationId,
            kind = request.kind,
            state = request.recordState,
            includeArchived = request.includeArchived,
            scope = request.scope?.wireValue,
            categoryId = request.categoryId?.trim()?.takeIf(String::isNotEmpty),
            collectionId = request.collectionId?.trim()?.takeIf(String::isNotEmpty),
            limit = request.limit.coerceIn(1, MAX_RESULTS),
            offset = request.offset.coerceAtMost(MAX_OFFSET),
            propertyFilters = request.propertyFilters,
            tag = request.tag?.trim()?.takeIf(String::isNotEmpty),
        )
        return executeJson(
            Request.Builder()
                .url(resolve("catalogue/image-search"))
                .post(StreamingImageSearchBody(payload, request.bytes))
                .build(),
        )
    }

    override suspend fun filterValues(
        request: CatalogueFilterValuesRequest,
    ): RemoteCatalogueFilterValues {
        validateFilterValuesRequest(request)
        val url = resolve("catalogue/filter-values").newBuilder()
            .addQueryParameter("field", request.field)
            .addQueryParameter(
                "limit",
                request.limit.coerceIn(MIN_FILTER_LIMIT, MAX_FILTER_LIMIT).toString(),
            )
            .apply {
                request.key?.let { addQueryParameter("key", it) }
                request.query.trim().takeIf(String::isNotEmpty)?.let { addQueryParameter("q", it) }
                request.scope?.let { addQueryParameter("scope", it.wireValue) }
                request.categoryId
                    ?.trim()
                    ?.takeIf(String::isNotEmpty)
                    ?.let { addQueryParameter("category_id", it) }
                request.collectionId
                    ?.trim()
                    ?.takeIf(String::isNotEmpty)
                    ?.let { addQueryParameter("collection_id", it) }
                if (request.propertyFilters.isNotEmpty()) {
                    addQueryParameter(
                        "property_filters",
                        PrinterJson.format.encodeToString(request.propertyFilters),
                    )
                }
                request.tag?.trim()?.takeIf(String::isNotEmpty)?.let { tagValue ->
                    addQueryParameter("tag", tagValue)
                }
            }
            .build()
        return executeJson(Request.Builder().url(url).get().build())
    }

    private suspend inline fun <reified T> executeJson(request: Request): T {
        val responseBody = execute(request).use { response ->
            if (!response.isSuccessful) throw apiError(response)
            withContext(Dispatchers.IO) { response.body.string() }
        }
        if (responseBody.isBlank()) {
            throw IOException(
                "Pandary returned an empty catalogue response",
            )
        }
        return withContext(Dispatchers.Default) {
            PrinterJson.format.decodeFromString(responseBody)
        }
    }

    private suspend fun execute(request: Request): Response =
        suspendCancellableCoroutine { continuation ->
            val authenticated = request.newBuilder()
                .header("Authorization", "Bearer $accessToken")
                .header("Accept", "application/json")
                .build()
            val call = requestClient.newCall(authenticated)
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
                                requestClient.dispatcher.executorService.execute(value::close)
                            }
                        } else {
                            response.close()
                        }
                    }
                },
            )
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
            ?: detailObject?.get("code")?.jsonPrimitive?.contentOrNull
        return PandaryApiException(
            statusCode = response.code,
            errorCode = detailObject?.get("code")?.jsonPrimitive?.contentOrNull,
            message = detail?.take(800)
                ?: t("Pandary returned HTTP {code}", "code" to response.code),
        )
    }

    private fun resolve(path: String): HttpUrl = requireNotNull(apiBase.resolve(path)) {
        "Invalid Pandary catalogue API path"
    }

    private fun validateFilterValuesRequest(request: CatalogueFilterValuesRequest) {
        require(request.field == PROPERTY_FIELD || request.field == TAG_FIELD) {
            "Filter suggestions must target a property or tag."
        }
        require(
            if (request.field == PROPERTY_FIELD) {
                request.key != null && request.key.matches(CANONICAL_PROPERTY_KEY)
            } else {
                request.key == null
            },
        ) { "Property suggestions need a canonical key; tag suggestions do not use one." }
        require(
            request.query.codePointCount(0, request.query.length) <= MAX_FILTER_QUERY_CHARACTERS,
        ) {
            "Filter suggestion queries must be $MAX_FILTER_QUERY_CHARACTERS characters or fewer."
        }
        validateCatalogueFilters(request.propertyFilters, request.tag).getOrThrow()
    }

    companion object {
        const val MAX_IMAGE_BYTES = 10 * 1024 * 1024
        const val MAX_TEXT_QUERY_CHARACTERS = 500
        private const val MAX_FILTER_QUERY_CHARACTERS = 200
        private const val MIN_FILTER_LIMIT = 1
        private const val MAX_FILTER_LIMIT = 50
        private const val PROPERTY_FIELD = "property"
        private const val TAG_FIELD = "tag"
        private val CANONICAL_PROPERTY_KEY = Regex("^[a-z0-9][a-z0-9_-]{0,79}$")
        private const val MAX_RESULTS = 200
        private const val MAX_OFFSET = 100_000
        private val ALLOWED_IMAGE_MEDIA_TYPES = setOf(
            "image/jpeg",
            "image/png",
            "image/webp",
            "image/gif",
            "image/heic",
            "image/heif",
        )
        private val defaultClient = OkHttpClient.Builder()
            .callTimeout(8, TimeUnit.SECONDS)
            .connectTimeout(3, TimeUnit.SECONDS)
            .readTimeout(8, TimeUnit.SECONDS)
            .writeTimeout(8, TimeUnit.SECONDS)
            .retryOnConnectionFailure(false)
            .build()

        private fun normalizeApiBase(value: String): HttpUrl {
            val server = PandaryPrinterApi.normalizeServerUrl(value)
            val withApi = if (server.endsWith("/api/v1")) server else "$server/api/v1"
            return "$withApi/".toHttpUrl()
        }
    }
}

/** Streams the Base64 field directly to OkHttp instead of allocating a second 13 MB string. */
private class StreamingImageSearchBody(
    payload: CatalogueImageSearchPayload,
    private val imageBytes: ByteArray,
) : RequestBody() {
    private val prefix: ByteArray
    private val suffix: ByteArray

    init {
        val envelope = PrinterJson.format.encodeToString(payload.copy(base64Data = ""))
        val marker = "\"base64_data\":\"\""
        val markerIndex = envelope.indexOf(marker)
        require(markerIndex >= 0) { "Image-search JSON envelope is missing its data field" }
        prefix = (envelope.substring(0, markerIndex) + "\"base64_data\":\"")
            .toByteArray(Charsets.UTF_8)
        suffix = ("\"" + envelope.substring(markerIndex + marker.length))
            .toByteArray(Charsets.UTF_8)
    }

    override fun contentType() = JSON_MEDIA_TYPE

    override fun contentLength(): Long = prefix.size.toLong() +
        4L * ((imageBytes.size.toLong() + 2L) / 3L) +
        suffix.size.toLong()

    override fun writeTo(sink: BufferedSink) {
        sink.write(prefix)
        Base64.getEncoder().wrap(NonClosingSinkOutputStream(sink)).use { encoded ->
            encoded.write(imageBytes)
        }
        sink.write(suffix)
    }

    private class NonClosingSinkOutputStream(private val sink: BufferedSink) : OutputStream() {
        override fun write(value: Int) {
            sink.writeByte(value)
        }

        override fun write(bytes: ByteArray, offset: Int, length: Int) {
            sink.write(bytes, offset, length)
        }

        override fun close() = Unit
    }

    private companion object {
        val JSON_MEDIA_TYPE = "application/json; charset=utf-8".toMediaType()
    }
}
