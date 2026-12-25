package io.github.lukaszliniewicz.pandary.discovery

import java.net.Inet4Address
import java.net.Inet6Address
import java.net.InetAddress
import java.nio.ByteBuffer
import java.nio.charset.CodingErrorAction
import java.util.UUID
import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import okhttp3.HttpUrl
import okhttp3.HttpUrl.Companion.toHttpUrl

internal const val PANDARY_DNS_SD_SERVICE_TYPE = "_pandary._tcp."
internal const val PANDARY_DISCOVERY_PROTOCOL = 2
private const val PANDARY_API_PATH = "/api/v1"
private const val MAX_TXT_VALUE_BYTES = 255
private const val MAX_ENDPOINTS = 4

@Serializable
data class PandaryServiceMetadata(
    val name: String,
    val service: String,
    val version: String,
    val descriptor: String,
    @SerialName("api_version") val apiVersion: String,
    @SerialName("python_target") val pythonTarget: String,
    @SerialName("instance_id") val instanceId: String,
    @SerialName("discovery_protocol") val discoveryProtocol: Int,
)

@Serializable
internal data class PandaryReadiness(val status: String)

internal data class ResolvedPandaryService(
    val serviceName: String,
    val port: Int,
    val attributes: Map<String, ByteArray>,
    val addresses: List<InetAddress>,
)

internal data class PandaryDiscoveryCandidate(
    val serviceName: String,
    val instanceId: String,
    val serverUrls: List<String>,
    val secure: Boolean,
    val advertisedVersion: String?,
    val protocol: Int,
    val routingAddresses: List<InetAddress>,
)

data class NearbyPandaryServer(
    val serviceName: String,
    val instanceId: String,
    val serverUrl: String,
    val secure: Boolean,
    val version: String,
    val routingAddresses: List<String> = emptyList(),
)

/** A compatibility result promoted only after an exact stored pairing check. */
class CredentialAuthorizedServer internal constructor(val server: NearbyPandaryServer)

/** An unauthenticated compatibility result that must remain informational. */
class CompatibleUntrustedServer internal constructor(val server: NearbyPandaryServer)

data class ServerDiscoveryState(
    val scanning: Boolean = false,
    /**
     * Nearby servers that may be selected for credential sign-in because this
     * device already holds an exact out-of-band private-CA pairing for their
     * origin and installation identity.
     */
    val credentialAuthorizedServers: List<CredentialAuthorizedServer> = emptyList(),
    /**
     * Servers that answered the unauthenticated compatibility probe.  Their
     * DNS-SD record, address, and HTTP response are not identity evidence, so
     * callers must never use this list to prefill or enable credential entry.
     */
    val compatibleUntrustedServers: List<CompatibleUntrustedServer> = emptyList(),
    /**
     * Origins where a nearby server answered but this device's saved pairing belongs to
     * another installation, so the server cannot be used until that pairing is removed.
     */
    val stalePairingOrigins: List<String> = emptyList(),
    val detail: String? = null,
)

internal fun ResolvedPandaryService.toCandidate(): PandaryDiscoveryCandidate? {
    if (port !in 1..65_535 || serviceName.isBlank() || serviceName.any(Char::isISOControl)) {
        return null
    }
    val normalizedAttributes = linkedMapOf<String, String>()
    for ((rawKey, rawValue) in attributes) {
        val key = rawKey.trim().lowercase()
        if (key.isEmpty() || key.length > 32 || key in normalizedAttributes) return null
        val value = rawValue.decodeTxtValue() ?: return null
        normalizedAttributes[key] = value
    }
    if (normalizedAttributes["txtvers"] != "1") return null
    val protocol =
        normalizedAttributes["protovers"]?.toIntOrNull()?.takeIf { it in 1..2 } ?: return null
    if (normalizedAttributes["path"] != PANDARY_API_PATH) return null
    val secure = when (normalizedAttributes["tls"]) {
        "1" -> true
        "0" -> false
        else -> return null
    }
    val instanceId = normalizedAttributes["id"]
        ?.takeIf { runCatching { UUID.fromString(it) }.isSuccess }
        ?: return null
    val version = normalizedAttributes["version"]?.takeIf { it.length <= 64 }
    val usableAddresses = addresses
        .asSequence()
        .filterNot(InetAddress::isAnyLocalAddress)
        .filterNot(InetAddress::isLoopbackAddress)
        .filterNot(InetAddress::isMulticastAddress)
        .filterNot { it is Inet6Address && it.isLinkLocalAddress }
        .distinctBy { requireNotNull(it.hostAddress).substringBefore('%') }
        .sortedWith(
            compareBy<InetAddress> {
                when (it) {
                    is Inet4Address -> 0
                    is Inet6Address -> 1
                    else -> 2
                }
            }.thenBy { requireNotNull(it.hostAddress) },
        )
        .take(MAX_ENDPOINTS)
        .toList()
    if (usableAddresses.isEmpty()) return null
    val urls = when (protocol) {
        1 -> {
            val scheme = if (secure) "https" else "http"
            usableAddresses.mapNotNull { address -> endpointUrl(scheme, address, port) }.distinct()
        }

        2 -> {
            if (!secure) return null
            val origin = normalizedAttributes["origin"]?.canonicalHttpsOrigin() ?: return null
            if (origin.toHttpUrl().port != port) return null
            listOf(origin)
        }

        else -> return null
    }
    if (urls.isEmpty()) return null
    return PandaryDiscoveryCandidate(
        serviceName = serviceName.trim(),
        instanceId = instanceId,
        serverUrls = urls,
        secure = secure,
        advertisedVersion = version,
        protocol = protocol,
        routingAddresses = usableAddresses,
    )
}

/**
 * Compatibility is intentionally distinct from trust. All metadata compared
 * here is obtained through the same unauthenticated discovery route.
 */
internal fun PandaryDiscoveryCandidate.compatibleWith(
    serverUrl: String,
    metadata: PandaryServiceMetadata,
): NearbyPandaryServer? {
    if (metadata.name != "Pandary") return null
    if (metadata.service != "pandary-api") return null
    if (metadata.apiVersion != "v1") return null
    if (metadata.discoveryProtocol != protocol) return null
    if (!metadata.instanceId.equals(instanceId, ignoreCase = true)) return null
    return NearbyPandaryServer(
        serviceName = serviceName,
        instanceId = metadata.instanceId,
        serverUrl = serverUrl,
        secure = secure,
        version = metadata.version,
        routingAddresses = routingAddresses.mapNotNull(InetAddress::getHostAddress),
    )
}

internal fun PandaryDiscoveryCandidate.probeEndpoints(
    debugBuild: Boolean,
): List<PandaryServerEndpoint> = serverUrls.mapNotNull { url ->
    runCatching {
        PandaryServerEndpoint(
            origin = url,
            routingAddresses = routingAddresses,
            // Protocol v1 HTTP is a temporary upgrade bridge for existing
            // developer installs. Release builds categorically reject it.
            allowDebugHttp = protocol == 1 && !secure && debugBuild,
            discoveryProtocol = protocol,
        )
    }.getOrNull()
}

private fun ByteArray.decodeTxtValue(): String? {
    if (size > MAX_TXT_VALUE_BYTES) return null
    return runCatching {
        Charsets.UTF_8.newDecoder()
            .onMalformedInput(CodingErrorAction.REPORT)
            .onUnmappableCharacter(CodingErrorAction.REPORT)
            .decode(ByteBuffer.wrap(this))
            .toString()
    }.getOrNull()?.takeIf { it.none(Char::isISOControl) }
}

private fun endpointUrl(scheme: String, address: InetAddress, port: Int): String? = runCatching {
    HttpUrl.Builder()
        .scheme(scheme)
        .host(requireNotNull(address.hostAddress).substringBefore('%'))
        .port(port)
        .build()
        .toString()
        .trimEnd('/')
}.getOrNull()

private fun String.canonicalHttpsOrigin(): String? = runCatching {
    val parsed = toHttpUrl()
    require(parsed.scheme == "https")
    require(parsed.username.isEmpty() && parsed.password.isEmpty())
    require(parsed.encodedPath in listOf("", "/"))
    require(parsed.query == null && parsed.fragment == null)
    parsed.toString().trimEnd('/')
}.getOrNull()
