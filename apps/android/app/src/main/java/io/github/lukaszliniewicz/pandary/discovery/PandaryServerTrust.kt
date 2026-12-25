package io.github.lukaszliniewicz.pandary.discovery

import android.content.Context
import io.github.lukaszliniewicz.pandary.BuildConfig
import io.github.lukaszliniewicz.pandary.text.Translations
import io.github.lukaszliniewicz.pandary.text.t
import java.io.InputStream
import java.net.InetAddress
import java.net.URI
import java.security.KeyStore
import java.security.MessageDigest
import java.security.cert.CertificateFactory
import java.security.cert.X509Certificate
import java.util.Base64
import java.util.Locale
import java.util.concurrent.TimeUnit
import javax.net.ssl.TrustManagerFactory
import okhttp3.ConnectionPool
import okhttp3.Dns
import okhttp3.OkHttpClient

/**
 * A pairing QR payload is an out-of-band trust decision made by the person who
 * can see the server.  It is intentionally not accepted from mDNS or HTTP.
 *
 * ``ca_der`` is a base64url DER X.509 trust anchor and ``ca_sha256`` is the
 * SHA-256 fingerprint of that exact DER certificate.  The latter catches QR
 * scanner/transcription corruption; the former is the app-scoped root used by
 * the TLS trust manager.  No global Android trust store is modified.
 */
data class PandaryPairingPayload(
    val origin: String,
    val instanceId: String,
    val caDer: ByteArray,
    val caSha256: ByteArray,
) {
    init {
        require(caDer.size <= MAX_CA_DER_BYTES) { t("The pairing CA certificate is too large") }
        requireCanonicalHttpsOrigin(origin)
        require(isUuid(instanceId)) { t("The pairing payload has an invalid instance ID") }
        require(caDer.isNotEmpty()) { t("The pairing payload has no CA certificate") }
        require(caSha256.size == SHA_256_BYTES) {
            t("The pairing payload has an invalid CA fingerprint")
        }
        require(MessageDigest.isEqual(sha256(caDer), caSha256)) {
            t("The pairing CA fingerprint does not match its certificate")
        }
        requireCaCertificate(caDer)
    }

    fun toUri(): String = "$PAIRING_SCHEME://$PAIRING_AUTHORITY$PAIRING_PATH" +
        "?v=$PAIRING_VERSION&origin=${encode(origin)}&id=${encode(instanceId)}" +
        "&ca_der=${encode(base64Url(caDer))}&ca_sha256=${encode(base64Url(caSha256))}"

    companion object {
        internal const val MAX_PAIRING_URI_BYTES = 16 * 1024
        private const val MAX_CA_DER_BYTES = 12 * 1024
        private const val PAIRING_SCHEME = "pandary"
        private const val PAIRING_AUTHORITY = "pair"
        private const val PAIRING_PATH = "/"
        private const val PAIRING_VERSION = "1"
        private const val SHA_256_BYTES = 32

        fun parse(value: String): PandaryPairingPayload {
            require(value.length <= MAX_PAIRING_URI_BYTES) { t("The pairing code is too large") }
            val uri = runCatching { URI(value.trim()) }.getOrElse {
                throw IllegalArgumentException(t("The pairing code is not a valid URI"), it)
            }
            require(uri.scheme.equals(PAIRING_SCHEME, ignoreCase = true)) {
                t("Not a Pandary pairing code")
            }
            require(uri.authority.equals(PAIRING_AUTHORITY, ignoreCase = true)) {
                t("Not a Pandary pairing code")
            }
            require(uri.path == PAIRING_PATH) { t("Not a Pandary pairing code") }
            val query = parseQuery(uri.rawQuery)
            require(query["v"] == PAIRING_VERSION) { t("Unsupported Pandary pairing code version") }
            val origin = query.required("origin")
            val instanceId = query.required("id")
            val caDer = decodeBase64Url(
                query.required("ca_der"),
                t("Invalid CA certificate in pairing code"),
            )
            val fingerprint = decodeBase64Url(
                query.required("ca_sha256"),
                t("Invalid CA fingerprint in pairing code"),
            )
            return PandaryPairingPayload(origin, instanceId, caDer, fingerprint)
        }

        private fun parseQuery(raw: String?): Map<String, String> {
            require(!raw.isNullOrBlank()) { t("The pairing code has no payload") }
            val entries = raw.split('&').map { component ->
                val pieces = component.split('=', limit = 2)
                require(pieces.size == 2 && pieces[0].isNotBlank()) {
                    t("Malformed Pandary pairing code")
                }
                require(pieces[0].all { it.isLetterOrDigit() || it == '_' }) {
                    t("Malformed Pandary pairing field")
                }
                runCatching { java.net.URLDecoder.decode(pieces[1], "UTF-8") }
                    .getOrElse {
                        throw IllegalArgumentException(t("Malformed Pandary pairing code"), it)
                    }
                    .let { pieces[0] to it }
            }
            require(
                entries.map {
                    it.first
                }.toSet().size == entries.size,
            ) { t("Duplicate pairing fields") }
            return entries.toMap()
        }

        private fun Map<String, String>.required(key: String): String =
            get(key)?.takeIf(String::isNotBlank)
                ?: throw IllegalArgumentException(t("Pairing code omits {key}", "key" to key))

        private fun encode(value: String): String = java.net.URLEncoder.encode(value, "UTF-8")
        private fun base64Url(value: ByteArray): String = Base64.getUrlEncoder().withoutPadding()
            .encodeToString(value)

        private fun decodeBase64Url(value: String, invalid: String): ByteArray = runCatching {
            Base64.getUrlDecoder().decode(value)
        }.getOrElse { throw IllegalArgumentException(invalid, it) }
    }
}

/**
 * A public-domain QR identifies a server but grants no trust exception and
 * carries no credential. The platform certificate chain plus a metadata probe
 * of this exact origin and installation still gate any later sign-in.
 */
data class PandaryConnectPayload(val origin: String, val instanceId: String) {
    init {
        requireCanonicalPublicDnsHttpsOrigin(origin)
        require(isCanonicalUuid(instanceId)) { t("The connection QR has an invalid instance ID") }
    }

    fun toUri(): String =
        "pandary://connect/?v=1&origin=${encode(origin)}&id=${encode(instanceId)}&trust=platform"

    companion object {
        private const val CONNECT_SCHEME = "pandary"
        private const val CONNECT_AUTHORITY = "connect"
        private const val CONNECT_PATH = "/"
        private const val CONNECT_VERSION = "1"
        private const val PLATFORM_TRUST = "platform"
        private val CONNECT_FIELDS = setOf("v", "origin", "id", "trust")

        fun parse(value: String): PandaryConnectPayload {
            require(
                value.toByteArray(Charsets.UTF_8).size <=
                    PandaryPairingPayload.MAX_PAIRING_URI_BYTES,
            ) {
                t("The connection QR is too large")
            }
            val uri = runCatching { URI(value) }.getOrElse {
                throw IllegalArgumentException(t("The connection QR is not a valid URI"), it)
            }
            require(uri.scheme == CONNECT_SCHEME) { t("Not a Pandary connection QR") }
            require(
                uri.rawAuthority == CONNECT_AUTHORITY && uri.userInfo == null && uri.port == -1,
            ) {
                t("Not a Pandary connection QR")
            }
            require(uri.rawPath == CONNECT_PATH && uri.rawFragment == null) {
                t("Not a Pandary connection QR")
            }
            val query = parseConnectQuery(uri.rawQuery)
            require(query.keys == CONNECT_FIELDS) { t("Connection QR has unsupported fields") }
            require(query["v"] == CONNECT_VERSION) {
                t("Unsupported Pandary connection QR version")
            }
            require(query["trust"] == PLATFORM_TRUST) { t("Connection QR must use platform trust") }
            return PandaryConnectPayload(query.required("origin"), query.required("id"))
        }

        private fun parseConnectQuery(raw: String?): Map<String, String> {
            require(!raw.isNullOrBlank()) { t("The connection QR has no payload") }
            val entries = raw.split('&').map { component ->
                val pieces = component.split('=', limit = 2)
                require(pieces.size == 2 && pieces[0].isNotBlank()) { t("Malformed connection QR") }
                require(pieces[0].all { it.isLetterOrDigit() || it == '_' }) {
                    t("Malformed connection QR field")
                }
                val decoded = runCatching { java.net.URLDecoder.decode(pieces[1], "UTF-8") }
                    .getOrElse { throw IllegalArgumentException(t("Malformed connection QR"), it) }
                pieces[0] to decoded
            }
            require(entries.map { it.first }.toSet().size == entries.size) {
                t("Duplicate connection QR fields")
            }
            return entries.toMap()
        }

        private fun Map<String, String>.required(key: String): String =
            get(key)?.takeIf(String::isNotBlank)
                ?: throw IllegalArgumentException(t("Connection QR omits {key}", "key" to key))

        private fun encode(value: String): String = java.net.URLEncoder.encode(value, "UTF-8")
    }
}

/**
 * A short-lived, one-use sign-in capability issued to an already authenticated
 * browser.  Unlike [PandaryConnectPayload], this carries a bearer grant, so it
 * is intentionally accepted only by the explicit phone-side confirmation
 * flow.  It never contains a password or a session token.
 *
 * Private-LAN servers include the exact same scoped trust material as a normal
 * [PandaryPairingPayload]; public servers retain the strict platform-PKI
 * admission rules of [PandaryConnectPayload].
 */
data class PandarySignInPayload(
    val origin: String,
    val instanceId: String,
    val trust: Trust,
    val grant: String,
    val accountDisplayName: String,
    val workspaceDisplayName: String,
    val privateCaPairing: PandaryPairingPayload?,
) {
    enum class Trust(val wireValue: String) {
        Platform("platform"),
        PrivateCa("private_ca"),
    }

    init {
        require(
            grant.length in MIN_GRANT_CHARS..MAX_GRANT_CHARS && grant.all {
                it in GRANT_CHARS
            },
        ) {
            t("The sign-in QR has an invalid grant")
        }
        requireDisplay(
            accountDisplayName,
            t("The sign-in QR has an invalid account display name"),
        )
        requireDisplay(
            workspaceDisplayName,
            t("The sign-in QR has an invalid workspace display name"),
        )
        when (trust) {
            Trust.Platform -> {
                require(privateCaPairing == null) {
                    t("A platform sign-in QR cannot include a private CA")
                }
                PandaryConnectPayload(origin, instanceId)
            }

            Trust.PrivateCa -> {
                val pairing =
                    requireNotNull(privateCaPairing) {
                        t("A private sign-in QR needs a CA pairing")
                    }
                require(pairing.origin == origin && pairing.instanceId == instanceId) {
                    t("The sign-in QR has mismatched private trust material")
                }
            }
        }
    }

    /** Do not let diagnostics accidentally disclose a redeemable QR grant. */
    override fun toString(): String =
        "PandarySignInPayload(origin=$origin, instanceId=$instanceId, trust=$trust, " +
            "accountDisplayName=$accountDisplayName, workspaceDisplayName=$workspaceDisplayName, " +
            "hasPrivateCa=${privateCaPairing != null})"

    fun toUri(): String = buildString {
        append("pandary://signin/?v=1&origin=")
        append(encode(origin))
        append("&id=")
        append(encode(instanceId))
        append("&trust=")
        append(trust.wireValue)
        append("&grant=")
        append(encode(grant))
        append("&account=")
        append(encode(accountDisplayName))
        append("&workspace=")
        append(encode(workspaceDisplayName))
        privateCaPairing?.let { pairing ->
            append("&ca_der=")
            append(encode(base64Url(pairing.caDer)))
            append("&ca_sha256=")
            append(encode(base64Url(pairing.caSha256)))
        }
    }

    companion object {
        private const val SIGN_IN_SCHEME = "pandary"
        private const val SIGN_IN_AUTHORITY = "signin"
        private const val SIGN_IN_PATH = "/"
        private const val SIGN_IN_VERSION = "1"
        private const val MIN_GRANT_CHARS = 24
        private const val MAX_GRANT_CHARS = 512
        private const val MAX_DISPLAY_CHARS = 160
        private val GRANT_CHARS = ('a'..'z') + ('A'..'Z') + ('0'..'9') + listOf('_', '-')
        private val COMMON_FIELDS =
            setOf("v", "origin", "id", "trust", "grant", "account", "workspace")
        private val PRIVATE_CA_FIELDS = COMMON_FIELDS + setOf("ca_der", "ca_sha256")

        fun platform(
            origin: String,
            instanceId: String,
            grant: String,
            accountDisplayName: String,
            workspaceDisplayName: String,
        ): PandarySignInPayload = PandarySignInPayload(
            origin = origin,
            instanceId = instanceId,
            trust = Trust.Platform,
            grant = grant,
            accountDisplayName = accountDisplayName,
            workspaceDisplayName = workspaceDisplayName,
            privateCaPairing = null,
        )

        fun privateCa(
            pairing: PandaryPairingPayload,
            grant: String,
            accountDisplayName: String,
            workspaceDisplayName: String,
        ): PandarySignInPayload = PandarySignInPayload(
            origin = pairing.origin,
            instanceId = pairing.instanceId,
            trust = Trust.PrivateCa,
            grant = grant,
            accountDisplayName = accountDisplayName,
            workspaceDisplayName = workspaceDisplayName,
            privateCaPairing = pairing,
        )

        fun parse(value: String): PandarySignInPayload {
            require(
                value.toByteArray(Charsets.UTF_8).size <=
                    PandaryPairingPayload.MAX_PAIRING_URI_BYTES,
            ) {
                t("The sign-in QR is too large")
            }
            val uri = runCatching { URI(value) }.getOrElse {
                throw IllegalArgumentException(t("The sign-in QR is not a valid URI"), it)
            }
            require(uri.scheme == SIGN_IN_SCHEME) { t("Not a Pandary sign-in QR") }
            require(
                uri.rawAuthority == SIGN_IN_AUTHORITY && uri.userInfo == null && uri.port == -1,
            ) {
                t("Not a Pandary sign-in QR")
            }
            require(uri.rawPath == SIGN_IN_PATH && uri.rawFragment == null) {
                t("Not a Pandary sign-in QR")
            }
            val query = parseSignInQuery(uri.rawQuery)
            require(query.required("v") == SIGN_IN_VERSION) {
                t("Unsupported Pandary sign-in QR version")
            }
            val trust = Trust.entries.firstOrNull { it.wireValue == query.required("trust") }
                ?: throw IllegalArgumentException(t("The sign-in QR has an unsupported trust mode"))
            require(
                query.keys == if (trust ==
                    Trust.PrivateCa
                ) {
                    PRIVATE_CA_FIELDS
                } else {
                    COMMON_FIELDS
                },
            ) {
                t("The sign-in QR has unsupported fields")
            }
            val origin = query.required("origin")
            val instanceId = query.required("id")
            val grant = query.required("grant")
            val account = query.required("account")
            val workspace = query.required("workspace")
            return when (trust) {
                Trust.Platform -> platform(origin, instanceId, grant, account, workspace)

                Trust.PrivateCa -> privateCa(
                    PandaryPairingPayload(
                        origin = origin,
                        instanceId = instanceId,
                        caDer = decodeBase64Url(
                            query.required("ca_der"),
                            t("Invalid CA certificate in sign-in QR"),
                        ),
                        caSha256 = decodeBase64Url(
                            query.required("ca_sha256"),
                            t("Invalid CA fingerprint in sign-in QR"),
                        ),
                    ),
                    grant,
                    account,
                    workspace,
                )
            }
        }

        private fun parseSignInQuery(raw: String?): Map<String, String> {
            require(!raw.isNullOrBlank()) { t("The sign-in QR has no payload") }
            val entries = raw.split('&').map { component ->
                val pieces = component.split('=', limit = 2)
                require(pieces.size == 2 && pieces[0].isNotBlank()) { t("Malformed sign-in QR") }
                require(
                    pieces[0].all {
                        it.isLetterOrDigit() || it == '_'
                    },
                ) { t("Malformed sign-in QR field") }
                val decoded = runCatching { java.net.URLDecoder.decode(pieces[1], "UTF-8") }
                    .getOrElse { throw IllegalArgumentException(t("Malformed sign-in QR"), it) }
                pieces[0] to decoded
            }
            require(
                entries.map {
                    it.first
                }.toSet().size == entries.size,
            ) { t("Duplicate sign-in QR fields") }
            return entries.toMap()
        }

        private fun Map<String, String>.required(key: String): String =
            get(key)?.takeIf(String::isNotBlank)
                ?: throw IllegalArgumentException(t("Sign-in QR omits {key}", "key" to key))

        private fun requireDisplay(value: String, invalid: String) {
            require(
                value.length <= MAX_DISPLAY_CHARS && value.isNotBlank() &&
                    value.none { it.isISOControl() },
            ) { invalid }
        }

        private fun encode(value: String): String = java.net.URLEncoder.encode(value, "UTF-8")
        private fun base64Url(value: ByteArray): String =
            Base64.getUrlEncoder().withoutPadding().encodeToString(value)
        private fun decodeBase64Url(value: String, invalid: String): ByteArray = runCatching {
            Base64.getUrlDecoder().decode(value)
        }.getOrElse { throw IllegalArgumentException(invalid, it) }
    }
}

/** Reads an imported pairing artifact without trusting InputStream short-read behaviour. */
internal fun readBoundedPairingText(input: InputStream): String {
    val bytes = ByteArray(PandaryPairingPayload.MAX_PAIRING_URI_BYTES + 1)
    var count = 0
    while (count < bytes.size) {
        val read = input.read(bytes, count, bytes.size - count)
        when {
            read < 0 -> break

            read > 0 -> count += read

            else -> {
                val next = input.read()
                if (next < 0) break
                bytes[count++] = next.toByte()
            }
        }
    }
    require(count <= PandaryPairingPayload.MAX_PAIRING_URI_BYTES) {
        t("Pairing file is too large")
    }
    return bytes.copyOf(count).toString(Charsets.UTF_8).trim()
}

/** A TLS origin plus mDNS IP routing hints.  The URL hostname is never replaced by an IP. */
data class PandaryServerEndpoint(
    val origin: String,
    val routingAddresses: List<InetAddress> = emptyList(),
    val allowDebugHttp: Boolean = false,
    val discoveryProtocol: Int = PANDARY_DISCOVERY_PROTOCOL,
) {
    init {
        val uri = URI(origin)
        val isHttps = uri.scheme.equals("https", ignoreCase = true)
        require(isHttps || (allowDebugHttp && uri.scheme.equals("http", ignoreCase = true))) {
            t("Pandary connections require HTTPS")
        }
        require(uri.rawPath.isNullOrEmpty() || uri.rawPath == "/") {
            t("Pandary server URL must be an origin")
        }
        require(uri.rawQuery == null && uri.rawFragment == null && uri.userInfo == null) {
            t("Pandary server URL cannot contain credentials, a query, or a fragment")
        }
        require(!uri.host.isNullOrBlank()) { t("Pandary server URL needs a hostname") }
        require(discoveryProtocol in 1..PANDARY_DISCOVERY_PROTOCOL) {
            t("Unsupported Pandary discovery protocol")
        }
    }

    val hostname: String get() = URI(origin).host.lowercase()
}

/**
 * Everything a strict client's connection pool and TLS trust depend on. Two
 * endpoints may only share a client when every field matches, so a re-pairing
 * or CA rotation can never reuse trust built for another identity.
 */
internal data class PandaryClientIdentity(
    val origin: String,
    val instanceId: String?,
    val caFingerprint: String?,
    val routingAddresses: List<String>,
    val allowsDebugHttp: Boolean,
)

/** Builds strict per-server clients without changing Android's global CA policy. */
object PandaryTlsClients {
    /** Enough for a few servers and paired installations without unbounded pools. */
    private const val MAX_CACHED_CLIENTS = 8

    private val clients = object : LinkedHashMap<PandaryClientIdentity, OkHttpClient>(
        16,
        0.75f,
        true,
    ) {
        override fun removeEldestEntry(
            eldest: MutableMap.MutableEntry<PandaryClientIdentity, OkHttpClient>,
        ): Boolean {
            if (size <= MAX_CACHED_CLIENTS) return false
            eldest.value.closeConnections()
            return true
        }
    }

    /**
     * Returns the shared strict client for this exact identity. Reusing one
     * client keeps OkHttp's connection pool and dispatcher alive across
     * requests; the identity is part of the cache key, so trust never leaks
     * between origins, installations or pairing fingerprints.
     */
    fun strictClient(
        endpoint: PandaryServerEndpoint,
        pairing: PandaryPairingPayload? = null,
        expectedInstanceId: String? = null,
    ): OkHttpClient {
        pairing?.let {
            require(it.origin.equals(endpoint.origin, ignoreCase = true)) {
                t("The pairing code belongs to a different server origin")
            }
            require(
                expectedInstanceId == null ||
                    it.instanceId.equals(expectedInstanceId, ignoreCase = true),
            ) { t("The pairing code belongs to a different Pandary installation") }
        }
        val identity = PandaryClientIdentity(
            origin = canonicalCacheOrigin(endpoint.origin),
            instanceId = (pairing?.instanceId ?: expectedInstanceId)?.lowercase(Locale.ROOT),
            caFingerprint = pairing?.caSha256?.joinToString("") { byte -> "%02x".format(byte) },
            routingAddresses = endpoint.routingAddresses.map { address ->
                address.hostAddress ?: address.toString()
            },
            allowsDebugHttp = endpoint.allowDebugHttp,
        )
        synchronized(clients) {
            clients[identity]?.let { return it }
        }
        val built = buildStrictClient(endpoint, pairing)
        // A concurrent builder may have won the race; sharing either client is
        // safe because both were built for exactly this identity.
        return synchronized(clients) { clients.getOrPut(identity) { built } }
    }

    /**
     * Drops every pooled client built for [origin]. Called when a pairing is
     * imported, removed or replaced, and on sign-out, so no connection or TLS
     * trust outlives the identity it was built for.
     */
    internal fun forgetClients(origin: String) {
        val normalized = canonicalCacheOrigin(origin)
        synchronized(clients) {
            val iterator = clients.entries.iterator()
            while (iterator.hasNext()) {
                val entry = iterator.next()
                if (entry.key.origin == normalized) {
                    entry.value.closeConnections()
                    iterator.remove()
                }
            }
        }
    }

    /**
     * Closing a TLS connection writes to it, and Android refuses that on the main thread,
     * where pairing, sign-in and sign-out run.
     */
    private fun OkHttpClient.closeConnections() {
        dispatcher.executorService.execute { connectionPool.evictAll() }
    }

    private fun canonicalCacheOrigin(origin: String): String =
        origin.trim().trimEnd('/').lowercase(Locale.ROOT)

    private fun buildStrictClient(
        endpoint: PandaryServerEndpoint,
        pairing: PandaryPairingPayload?,
    ): OkHttpClient {
        val builder = OkHttpClient.Builder()
            .callTimeout(20, TimeUnit.SECONDS)
            .connectTimeout(5, TimeUnit.SECONDS)
            .readTimeout(15, TimeUnit.SECONDS)
            .followRedirects(false)
            .followSslRedirects(false)
            .retryOnConnectionFailure(false)
            // A proxy closes an idle connection when it likes, some after five seconds. With no
            // retry, a request on one that it has closed would fail as an unreachable server.
            .connectionPool(ConnectionPool(5, 3, TimeUnit.SECONDS))
            // The server translates what it refuses, and why.
            .addInterceptor { chain ->
                val language = Translations.locale.toLanguageTag()
                chain.proceed(
                    chain.request().newBuilder().header("Accept-Language", language).build(),
                )
            }
        if (endpoint.routingAddresses.isNotEmpty()) {
            builder.dns(PinnedAddressDns(endpoint.hostname, endpoint.routingAddresses))
        }
        if (pairing != null) {
            val trustManager = trustManager(pairing.caDer)
            builder.sslSocketFactory(TlsSocketFactoryFactory.default(trustManager), trustManager)
        }
        // Deliberately retain OkHttp's default HostnameVerifier.  A custom trust
        // anchor does not relax hostname/SNI verification.
        return builder.build()
    }

    private fun trustManager(der: ByteArray): javax.net.ssl.X509TrustManager {
        val certificate = requireCaCertificate(der)
        val keyStore = KeyStore.getInstance(KeyStore.getDefaultType()).apply {
            load(null, null)
            setCertificateEntry("pandary-paired-ca", certificate)
        }
        return TrustManagerFactory.getInstance(TrustManagerFactory.getDefaultAlgorithm()).apply {
            init(keyStore)
        }.trustManagers.filterIsInstance<javax.net.ssl.X509TrustManager>().single()
    }

    private class PinnedAddressDns(
        private val hostname: String,
        private val addresses: List<InetAddress>,
    ) : Dns {
        override fun lookup(hostname: String): List<InetAddress> = if (hostname.equals(
                this.hostname,
                ignoreCase = true,
            )
        ) {
            addresses
        } else {
            Dns.SYSTEM.lookup(hostname)
        }
    }
}

/** The small storage surface needed to bind and clear app-private pairings. */
internal interface PandaryPairingStorage {
    fun save(payload: PandaryPairingPayload)
    fun load(origin: String, instanceId: String): PandaryPairingPayload?
    fun loadForOrigin(origin: String): PandaryPairingPayload?
    fun remove(origin: String, instanceId: String? = null)
}

/** Keystore-independent because a CA certificate is public; scoped to app-private prefs. */
internal class PandaryPairingStore(context: Context) : PandaryPairingStorage {
    private val preferences = context.applicationContext.getSharedPreferences(
        "pandary_paired_ca",
        Context.MODE_PRIVATE,
    )

    override fun save(payload: PandaryPairingPayload) {
        // An origin may only be bound to one installation. Re-pairing replaces
        // a stale/reinstalled server rather than allowing ambiguous trust.
        val previousId = preferences.getString(originKey(payload.origin), null)
        preferences.edit().apply {
            if (previousId != null &&
                previousId != payload.instanceId
            ) {
                remove(key(payload.origin, previousId))
            }
        }.putString(key(payload.origin, payload.instanceId), payload.toUri())
            .putString(originKey(payload.origin), payload.instanceId)
            .apply()
    }

    override fun load(origin: String, instanceId: String): PandaryPairingPayload? =
        preferences.getString(key(origin, instanceId), null)
            ?.let { encoded -> runCatching { PandaryPairingPayload.parse(encoded) }.getOrNull() }

    override fun loadForOrigin(origin: String): PandaryPairingPayload? = preferences
        .getString(originKey(origin), null)
        ?.let { load(origin, it) }

    override fun remove(origin: String, instanceId: String?) {
        val id = instanceId ?: preferences.getString(originKey(origin), null)
        preferences.edit().remove(originKey(origin)).apply {
            if (id != null) remove(key(origin, id))
        }.apply()
    }

    private fun key(origin: String, instanceId: String) = "pairing:$origin:$instanceId"
    private fun originKey(origin: String) = "origin:$origin"
}

/**
 * Process-wide factory used by every Pandary API surface. It chooses a
 * platform-validated public chain unless the user explicitly enrolled a
 * Pandary-private CA for this origin and installation.
 */
object PandaryNetworkClients {
    @Volatile private var store: PandaryPairingStorage? = null

    fun initialize(context: Context) {
        store = PandaryPairingStore(context)
    }

    internal fun usePairingStorageForTests(storage: PandaryPairingStorage?) {
        store = storage
    }

    fun importPairing(payload: PandaryPairingPayload) {
        val pairingStore = requireNotNull(store) { "Pandary networking has not been initialized" }
        // A rotation or re-pair must not keep connections built for older trust,
        // including one with the same CA fingerprint but another instance.
        PandaryTlsClients.forgetClients(payload.origin)
        pairingStore.save(payload)
    }

    fun pairingForOrigin(origin: String): PandaryPairingPayload? = store?.loadForOrigin(origin)

    /**
     * Discovery may select a server only when an earlier, out-of-band pairing
     * binds this exact HTTPS origin and installation identity. The payload
     * parser verifies the stored CA fingerprint before this predicate can pass.
     */
    fun hasExactStoredPairing(origin: String, instanceId: String): Boolean = store
        ?.load(origin, instanceId)
        ?.matchesDiscoveredServer(origin, instanceId)
        ?: false

    fun removePairing(origin: String, instanceId: String? = null) {
        store?.remove(origin, instanceId)
        PandaryTlsClients.forgetClients(origin)
    }

    /**
     * Drops pooled connections and TLS trust cached for [origin]. Sign-out uses
     * this so the next session starts from a fresh transport; the client itself
     * carries no credential, so this is about lifetime, not authorization.
     */
    fun forgetConnections(origin: String) {
        PandaryTlsClients.forgetClients(origin)
    }

    fun clientFor(endpoint: PandaryServerEndpoint, instanceId: String? = null): OkHttpClient {
        val pairing = store?.let { pairingStore ->
            instanceId?.let { id ->
                val bound = pairingStore.loadForOrigin(endpoint.origin)
                if (bound != null && !bound.instanceId.equals(id, ignoreCase = true)) {
                    throw PairedToAnotherInstallationException(endpoint.origin)
                }
                pairingStore.load(endpoint.origin, id)
            } ?: pairingStore.loadForOrigin(endpoint.origin)
        }
        return PandaryTlsClients.strictClient(endpoint, pairing, instanceId)
    }

    fun clientForOrigin(origin: String, instanceId: String? = null): OkHttpClient = clientFor(
        PandaryServerEndpoint(origin, allowDebugHttp = BuildConfig.DEBUG),
        instanceId,
    )
}

/**
 * The private-CA pairing saved for [origin] belongs to another Pandary installation,
 * typically the one this server replaced. It must be removed before this one is used.
 */
class PairedToAnotherInstallationException(val origin: String) :
    IllegalArgumentException(t("This Pandary origin is paired to a different installation"))

internal fun PandaryPairingPayload.matchesDiscoveredServer(
    origin: String,
    instanceId: String,
): Boolean = this.origin.equals(origin, ignoreCase = true) &&
    this.instanceId.equals(instanceId, ignoreCase = true) &&
    MessageDigest.isEqual(sha256(caDer), caSha256)

private fun requireCanonicalHttpsOrigin(origin: String) {
    val uri = URI(origin)
    require(uri.scheme.equals("https", ignoreCase = true) && !uri.host.isNullOrBlank()) {
        t("A pairing payload must use an HTTPS origin")
    }
    require(uri.rawPath.isNullOrEmpty() || uri.rawPath == "/") {
        t("Pairing origin must not contain a path")
    }
    require(uri.rawQuery == null && uri.rawFragment == null && uri.userInfo == null) {
        t("Pairing origin must not include credentials, a query, or a fragment")
    }
}

private fun requireCanonicalPublicDnsHttpsOrigin(origin: String) {
    val uri = URI(origin)
    val hostname = uri.host
    require(
        uri.scheme == "https" &&
            hostname != null &&
            uri.userInfo == null &&
            uri.port == -1 &&
            uri.rawPath.isNullOrEmpty() &&
            uri.rawQuery == null &&
            uri.rawFragment == null &&
            origin == "https://$hostname",
    ) { t("A connection QR must use one canonical HTTPS origin") }
    require(hostname == hostname.lowercase(Locale.ROOT)) {
        t("Connection QR DNS hostname must be canonical lowercase")
    }
    require(
        hostname.length <= 253 &&
            hostname.contains('.') &&
            !hostname.endsWith(".local") &&
            !hostname.split('.').all { label -> label.all(Char::isDigit) } &&
            hostname.split('.').all { label ->
                label.matches(Regex("[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"))
            },
    ) { t("Connection QR must use a public DNS hostname") }
}

private fun isUuid(value: String): Boolean = runCatching {
    java.util.UUID.fromString(value)
}.isSuccess
private fun isCanonicalUuid(value: String): Boolean =
    value.matches(Regex("[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"))
private fun sha256(value: ByteArray): ByteArray = MessageDigest.getInstance("SHA-256").digest(value)

private fun requireCaCertificate(der: ByteArray): X509Certificate {
    val certificate = runCatching {
        CertificateFactory.getInstance(
            "X.509",
        ).generateCertificate(der.inputStream()) as X509Certificate
    }.getOrElse {
        throw IllegalArgumentException(t("The pairing payload has an invalid CA certificate"), it)
    }
    require(certificate.basicConstraints >= 0) {
        t("The pairing certificate is not a CA trust anchor")
    }
    return certificate
}

/** Avoids a trust-all socket factory: it simply delegates to the platform default. */
private object TlsSocketFactoryFactory {
    fun default(trustManager: javax.net.ssl.X509TrustManager): javax.net.ssl.SSLSocketFactory {
        val context = javax.net.ssl.SSLContext.getInstance("TLS")
        context.init(null, arrayOf(trustManager), null)
        return context.socketFactory
    }
}
