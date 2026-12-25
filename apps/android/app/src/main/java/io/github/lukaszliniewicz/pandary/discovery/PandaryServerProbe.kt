package io.github.lukaszliniewicz.pandary.discovery

import io.github.lukaszliniewicz.pandary.printing.PrinterJson
import io.github.lukaszliniewicz.pandary.sync.PandaryPrinterApi
import io.github.lukaszliniewicz.pandary.text.t
import java.io.IOException
import java.util.concurrent.TimeUnit
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.suspendCancellableCoroutine
import kotlinx.coroutines.withContext
import kotlinx.coroutines.withTimeout
import kotlinx.serialization.decodeFromString
import okhttp3.Call
import okhttp3.Callback
import okhttp3.MediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.Response

open class PandaryServerProbe(private val injectedClient: OkHttpClient? = null) {
    open suspend fun probe(
        serverUrl: String,
        expectedInstanceId: String? = null,
    ): PandaryServiceMetadata = withTimeout(PROBE_TIMEOUT_MILLIS) {
        val normalized = PandaryPrinterApi.normalizeServerUrl(serverUrl)
        probeWithClient(
            normalized,
            expectedInstanceId,
            injectedClient ?: PandaryNetworkClients.clientForOrigin(normalized),
            PANDARY_DISCOVERY_PROTOCOL,
        )
    }

    /**
     * V2 uses the DNS origin for the request URL/SNI and mDNS addresses only
     * through a scoped DNS implementation. Redirects are still forbidden.
     */
    open suspend fun probe(
        endpoint: PandaryServerEndpoint,
        expectedInstanceId: String? = null,
    ): PandaryServiceMetadata = probeWithClient(
        PandaryPrinterApi.normalizeServerUrl(endpoint.origin),
        expectedInstanceId,
        PandaryNetworkClients.clientFor(endpoint, expectedInstanceId),
        endpoint.discoveryProtocol,
    )

    private suspend fun probeWithClient(
        normalized: String,
        expectedInstanceId: String?,
        requestClient: OkHttpClient,
        expectedDiscoveryProtocol: Int,
    ): PandaryServiceMetadata = withTimeout(PROBE_TIMEOUT_MILLIS) {
        val metadata = getJson<PandaryServiceMetadata>(endpoint(normalized, "meta"), requestClient)
        require(metadata.name == "Pandary" && metadata.service == "pandary-api") {
            t("The selected address is not a Pandary server")
        }
        require(metadata.apiVersion == "v1") {
            t("This Pandary server uses an incompatible API version")
        }
        require(metadata.discoveryProtocol == expectedDiscoveryProtocol) {
            t("This Pandary server uses an incompatible discovery protocol")
        }
        require(runCatching { java.util.UUID.fromString(metadata.instanceId) }.isSuccess) {
            t("The Pandary server returned an invalid identity")
        }
        require(
            expectedInstanceId == null ||
                metadata.instanceId.equals(expectedInstanceId, ignoreCase = true),
        ) {
            t("The discovered server identity changed before sign-in")
        }
        val readiness = getJson<PandaryReadiness>(endpoint(normalized, "ready"), requestClient)
        require(readiness.status == "ready") {
            t("The Pandary server is not ready yet")
        }
        metadata
    }

    private suspend inline fun <reified T> getJson(url: String, requestClient: OkHttpClient): T {
        val request = Request.Builder()
            .url(url)
            .header("Accept", JSON_MEDIA_TYPE)
            .get()
            .build()
        return execute(request, requestClient).use { response ->
            if (!response.isSuccessful) {
                throw IOException(
                    t(
                        "Pandary compatibility check returned HTTP {code}",
                        "code" to response.code,
                    ),
                )
            }
            val contentType = response.body.contentType()
            if (contentType != null && contentType.type != "application") {
                throw IOException(t("Pandary compatibility check did not return JSON"))
            }
            val body = withContext(Dispatchers.IO) { response.boundedUtf8Body() }
            withContext(Dispatchers.Default) { PrinterJson.format.decodeFromString(body) }
        }
    }

    private suspend fun execute(request: Request, requestClient: OkHttpClient): Response =
        suspendCancellableCoroutine { continuation ->
            val call = requestClient.newCall(request)
            continuation.invokeOnCancellation { call.cancel() }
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

    private fun endpoint(serverUrl: String, resource: String): String {
        val apiBase = if (serverUrl.endsWith("/api/v1")) serverUrl else "$serverUrl/api/v1"
        return "$apiBase/$resource"
    }

    private fun Response.boundedUtf8Body(): String {
        val source = body.source()
        source.request(MAX_RESPONSE_BYTES + 1L)
        if (source.buffer.size > MAX_RESPONSE_BYTES) {
            throw IOException(t("Pandary compatibility response is too large"))
        }
        return source.buffer.clone().readUtf8().takeIf(String::isNotBlank)
            ?: throw IOException(t("Pandary compatibility response is empty"))
    }

    companion object {
        private const val PROBE_TIMEOUT_MILLIS = 5_000L
        private const val MAX_RESPONSE_BYTES = 32 * 1024L
        private const val JSON_MEDIA_TYPE = "application/json"
        private val defaultClient = OkHttpClient.Builder()
            .callTimeout(PROBE_TIMEOUT_MILLIS, TimeUnit.MILLISECONDS)
            .connectTimeout(2, TimeUnit.SECONDS)
            .readTimeout(3, TimeUnit.SECONDS)
            .retryOnConnectionFailure(false)
            .followRedirects(false)
            .followSslRedirects(false)
            .build()
    }
}
