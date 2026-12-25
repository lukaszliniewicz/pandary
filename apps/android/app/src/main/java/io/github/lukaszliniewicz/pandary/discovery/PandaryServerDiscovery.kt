package io.github.lukaszliniewicz.pandary.discovery

import android.content.Context
import android.net.nsd.NsdManager
import android.net.nsd.NsdServiceInfo
import android.net.wifi.WifiManager
import android.os.Build
import android.os.ext.SdkExtensions
import io.github.lukaszliniewicz.pandary.BuildConfig
import io.github.lukaszliniewicz.pandary.text.t
import java.net.InetAddress
import java.util.ArrayDeque
import java.util.concurrent.ConcurrentHashMap
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.CoroutineStart
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch

class PandaryServerDiscovery internal constructor(
    private val browser: PandaryNsdBrowser,
    private val probe: PandaryServerProbe,
    private val scope: CoroutineScope,
    private val scanDurationMillis: Long = DEFAULT_SCAN_DURATION_MILLIS,
    private val hasExactStoredPairing: (String, String) -> Boolean = { origin, instanceId ->
        PandaryNetworkClients.hasExactStoredPairing(origin, instanceId)
    },
    // Test hook that deterministically interleaves a restart with StateFlow's CAS.
    internal val afterProbeGenerationCheck: () -> Unit = {},
) {
    constructor(context: Context, scope: CoroutineScope) : this(
        browser = AndroidPandaryNsdBrowser(context.applicationContext),
        probe = PandaryServerProbe(),
        scope = scope,
    )

    private val mutableState = MutableStateFlow(ServerDiscoveryState())
    val state = mutableState.asStateFlow()

    private val probeJobs = ConcurrentHashMap.newKeySet<Job>()
    private val probingInstanceIds = ConcurrentHashMap.newKeySet<String>()

    // Keeps StateFlow publication in the same linearization domain as generation invalidation.
    private val generationLock = Any()
    private var generation = 0L
    private var scanTimeout: Job? = null

    fun start() = synchronized(generationLock) {
        stopInternal(invalidate = true)
        val activeGeneration = ++generation
        mutableState.value = ServerDiscoveryState(
            scanning = true,
            detail = t("Looking for Pandary on this network…"),
        )
        val listener = object : PandaryNsdBrowser.Listener {
            override fun onResolved(service: ResolvedPandaryService) {
                val candidate = service.toCandidate() ?: return
                probeCompatibility(activeGeneration, candidate)
            }

            override fun onLost(serviceName: String) {
                updateForGeneration(activeGeneration) { current ->
                    val updated = current.copy(
                        credentialAuthorizedServers = current.credentialAuthorizedServers
                            .filterNot { it.server.serviceName == serviceName },
                        compatibleUntrustedServers = current.compatibleUntrustedServers
                            .filterNot { it.server.serviceName == serviceName },
                    )
                    updated.copy(detail = updated.discoveryDetail())
                }
            }

            override fun onFailure(message: String) {
                finishScan(
                    activeGeneration,
                    message.ifBlank { t("Android could not browse nearby Pandary servers") },
                )
            }
        }
        try {
            browser.start(listener)
        } catch (error: Throwable) {
            if (error is CancellationException) throw error
            finishScan(
                activeGeneration,
                error.message ?: t("Android could not start local server discovery"),
            )
            return@synchronized
        }
        scanTimeout = scope.launch {
            delay(scanDurationMillis)
            finishScan(activeGeneration)
        }
    }

    fun stop() = synchronized(generationLock) {
        stopInternal(invalidate = true)
        mutableState.update { it.copy(scanning = false) }
    }

    private fun stopInternal(invalidate: Boolean) {
        if (invalidate) generation += 1
        scanTimeout?.cancel()
        scanTimeout = null
        probeJobs.forEach(Job::cancel)
        probeJobs.clear()
        probingInstanceIds.clear()
        stopBrowserSafely()
    }

    private fun probeCompatibility(activeGeneration: Long, candidate: PandaryDiscoveryCandidate) {
        val job = synchronized(generationLock) {
            if (activeGeneration != generation || !probingInstanceIds.add(candidate.instanceId)) {
                return@synchronized null
            }
            val probeJob = scope.launch(start = CoroutineStart.LAZY) {
                var compatible: NearbyPandaryServer? = null
                var stalePairingOrigin: String? = null
                for (endpoint in candidate.probeEndpoints(BuildConfig.DEBUG)) {
                    val metadata = try {
                        probe.probe(endpoint, candidate.instanceId)
                    } catch (error: PairedToAnotherInstallationException) {
                        // Not this server's fault: say so, rather than hide it.
                        stalePairingOrigin = error.origin
                        null
                    } catch (error: Throwable) {
                        if (error is CancellationException) throw error
                        null
                    } ?: continue
                    compatible = candidate.compatibleWith(endpoint.origin, metadata)
                    if (compatible != null) break
                }
                val staleOrigin = stalePairingOrigin
                if (compatible == null && staleOrigin != null) {
                    updateForGeneration(activeGeneration) { current ->
                        val updated = current.copy(
                            stalePairingOrigins = (current.stalePairingOrigins + staleOrigin)
                                .distinct(),
                        )
                        updated.copy(detail = updated.discoveryDetail())
                    }
                }
                if (compatible != null && isActiveGeneration(activeGeneration)) {
                    val server = requireNotNull(compatible)
                    val credentialAuthorized =
                        hasExactStoredPairing(server.serverUrl, server.instanceId)
                    updateForGeneration(
                        activeGeneration = activeGeneration,
                        beforeStatePublication = afterProbeGenerationCheck,
                    ) { current ->
                        val authorizedWithoutInstance =
                            current.credentialAuthorizedServers.filterNot { authorized ->
                                authorized.server.instanceId.equals(
                                    server.instanceId,
                                    ignoreCase = true,
                                )
                            }
                        val untrustedWithoutInstance =
                            current.compatibleUntrustedServers.filterNot { untrusted ->
                                untrusted.server.instanceId.equals(
                                    server.instanceId,
                                    ignoreCase = true,
                                )
                            }
                        val updated = if (credentialAuthorized) {
                            current.copy(
                                credentialAuthorizedServers = (
                                    authorizedWithoutInstance + CredentialAuthorizedServer(server)
                                    ).sortedBy { it.server.serviceName.lowercase() },
                                compatibleUntrustedServers = untrustedWithoutInstance,
                            )
                        } else {
                            current.copy(
                                credentialAuthorizedServers = authorizedWithoutInstance,
                                compatibleUntrustedServers = (
                                    untrustedWithoutInstance + CompatibleUntrustedServer(server)
                                    ).sortedBy { it.server.serviceName.lowercase() },
                            )
                        }
                        updated.copy(detail = updated.discoveryDetail())
                    }
                }
            }
            probeJobs += probeJob
            probeJob.invokeOnCompletion {
                synchronized(generationLock) {
                    probeJobs -= probeJob
                    if (activeGeneration == generation) {
                        probingInstanceIds.remove(candidate.instanceId)
                    }
                }
            }
            probeJob
        }
        job?.start()
    }

    private fun finishScan(activeGeneration: Long, error: String? = null) =
        synchronized(generationLock) {
            if (activeGeneration != generation) return@synchronized
            scanTimeout?.cancel()
            scanTimeout = null
            stopBrowserSafely()
            mutableState.update { current ->
                current.copy(
                    scanning = false,
                    detail = when {
                        error != null -> error

                        else -> current.discoveryDetail()
                            ?: t(
                                "No compatible nearby Pandary server found. You can still enter an address.",
                            )
                    },
                )
            }
        }

    private fun isActiveGeneration(activeGeneration: Long): Boolean =
        synchronized(generationLock) { activeGeneration == generation }

    private fun updateForGeneration(
        activeGeneration: Long,
        beforeStatePublication: (() -> Unit)? = null,
        transform: (ServerDiscoveryState) -> ServerDiscoveryState,
    ) = synchronized(generationLock) {
        if (activeGeneration != generation) return@synchronized
        mutableState.update { current ->
            if (activeGeneration != generation) return@update current
            beforeStatePublication?.invoke()
            if (activeGeneration != generation) return@update current
            transform(current)
        }
    }

    private fun stopBrowserSafely() {
        try {
            browser.stop()
        } catch (error: Throwable) {
            if (error is CancellationException) throw error
        }
    }

    private fun ServerDiscoveryState.discoveryDetail(): String? {
        val authorized = credentialAuthorizedServers.size
        val untrusted = compatibleUntrustedServers.size
        return when {
            authorized > 0 && untrusted > 0 -> listOf(
                t(
                    "{count, plural, one {# previously paired nearby server} other {# previously paired nearby servers}}",
                    "count" to authorized,
                ),
                if (untrusted == 1) {
                    t(
                        "1 compatible server still needs a manually verified HTTPS address or pairing code before sign-in.",
                    )
                } else {
                    t(
                        "{count, plural, one {# compatible server still needs a manually verified HTTPS address or pairing code before sign-in.} other {# compatible servers still need manually verified HTTPS addresses or pairing codes before sign-in.}}",
                        "count" to untrusted,
                    )
                },
            ).joinToString("; ")

            authorized > 0 -> t(
                "{count, plural, one {# previously paired nearby server ready to sign in.} other {# previously paired nearby servers ready to sign in.}}",
                "count" to authorized,
            )

            untrusted > 0 -> if (untrusted == 1) {
                t(
                    "1 compatible nearby server needs a manually verified HTTPS address or pairing code before sign-in.",
                )
            } else {
                t(
                    "{count, plural, one {# compatible nearby server needs a manually verified HTTPS address or pairing code before sign-in.} other {# compatible nearby servers need manually verified HTTPS addresses or pairing codes before sign-in.}}",
                    "count" to untrusted,
                )
            }

            stalePairingOrigins.isNotEmpty() ->
                t(
                    "A nearby server was found, but this phone is paired with an earlier installation at that address.",
                )

            else -> null
        }
    }

    companion object {
        private const val DEFAULT_SCAN_DURATION_MILLIS = 10_000L
    }
}

internal interface PandaryNsdBrowser {
    interface Listener {
        fun onResolved(service: ResolvedPandaryService)
        fun onLost(serviceName: String)
        fun onFailure(message: String)
    }

    fun start(listener: Listener)
    fun stop()
}

private class AndroidPandaryNsdBrowser(context: Context) : PandaryNsdBrowser {
    private val nsdManager = requireNotNull(context.getSystemService(NsdManager::class.java)) {
        "Android Network Service Discovery is unavailable"
    }
    private val wifiManager = context.applicationContext.getSystemService(WifiManager::class.java)
    private val lock = Any()
    private val pendingResolutions = ArrayDeque<NsdServiceInfo>()
    private var callback: PandaryNsdBrowser.Listener? = null
    private var discoveryListener: NsdManager.DiscoveryListener? = null
    private var multicastLock: WifiManager.MulticastLock? = null
    private var active = false
    private var discoveryStarted = false
    private var resolving = false

    override fun start(listener: PandaryNsdBrowser.Listener) {
        synchronized(lock) {
            check(!active) { "Pandary server discovery is already running" }
            active = true
            callback = listener
            pendingResolutions.clear()
            acquireMulticastLockIfNeeded()
            val platformListener = discoveryCallbacks()
            discoveryListener = platformListener
            try {
                nsdManager.discoverServices(
                    PANDARY_DNS_SD_SERVICE_TYPE,
                    NsdManager.PROTOCOL_DNS_SD,
                    platformListener,
                )
            } catch (error: Throwable) {
                active = false
                callback = null
                discoveryListener = null
                releaseMulticastLock()
                throw error
            }
        }
    }

    override fun stop() {
        val listener: NsdManager.DiscoveryListener?
        synchronized(lock) {
            if (!active && discoveryListener == null) return
            active = false
            callback = null
            pendingResolutions.clear()
            resolving = false
            listener = discoveryListener
            discoveryListener = null
            discoveryStarted = false
            releaseMulticastLock()
        }
        listener?.let { runCatching { nsdManager.stopServiceDiscovery(it) } }
    }

    private fun discoveryCallbacks() = object : NsdManager.DiscoveryListener {
        override fun onDiscoveryStarted(serviceType: String) {
            val shouldStop = synchronized(lock) {
                discoveryStarted = active
                !active
            }
            if (shouldStop) runCatching { nsdManager.stopServiceDiscovery(this) }
        }

        override fun onServiceFound(serviceInfo: NsdServiceInfo) {
            if (!serviceInfo.serviceType.isPandaryServiceType()) return
            val shouldResolve = synchronized(lock) {
                if (!active) return@synchronized false
                pendingResolutions += serviceInfo
                if (resolving) {
                    false
                } else {
                    resolving = true
                    true
                }
            }
            if (shouldResolve) resolveNext()
        }

        override fun onServiceLost(serviceInfo: NsdServiceInfo) {
            synchronized(lock) { callback.takeIf { active } }
                ?.onLost(serviceInfo.serviceName.orEmpty())
        }

        override fun onDiscoveryStopped(serviceType: String) {
            synchronized(lock) { discoveryStarted = false }
        }

        override fun onStartDiscoveryFailed(serviceType: String, errorCode: Int) {
            fail(t("Android could not start local discovery (NSD {code})", "code" to errorCode))
        }

        override fun onStopDiscoveryFailed(serviceType: String, errorCode: Int) {
            synchronized(lock) { discoveryStarted = false }
        }
    }

    @Suppress("DEPRECATION")
    private fun resolveNext() {
        var service: NsdServiceInfo? = null
        synchronized(lock) {
            if (!active) {
                resolving = false
                return
            }
            service = pendingResolutions.pollFirst()
            if (service == null) resolving = false
        }
        val pendingService = service ?: return
        try {
            nsdManager.resolveService(
                pendingService,
                object : NsdManager.ResolveListener {
                    override fun onResolveFailed(serviceInfo: NsdServiceInfo, errorCode: Int) {
                        resolveNext()
                    }

                    override fun onServiceResolved(serviceInfo: NsdServiceInfo) {
                        val addresses = resolvedAddresses(serviceInfo)
                        val resolved = ResolvedPandaryService(
                            serviceName = serviceInfo.serviceName.orEmpty(),
                            port = serviceInfo.port,
                            attributes = serviceInfo.attributes.mapValues { it.value.copyOf() },
                            addresses = addresses,
                        )
                        synchronized(lock) { callback.takeIf { active } }?.onResolved(resolved)
                        resolveNext()
                    }
                },
            )
        } catch (_: Throwable) {
            resolveNext()
        }
    }

    @Suppress("DEPRECATION")
    private fun resolvedAddresses(serviceInfo: NsdServiceInfo): List<InetAddress> =
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.UPSIDE_DOWN_CAKE) {
            serviceInfo.hostAddresses
        } else {
            listOfNotNull(serviceInfo.host)
        }

    private fun fail(message: String) {
        val listener = synchronized(lock) {
            val current = callback
            active = false
            callback = null
            discoveryListener = null
            discoveryStarted = false
            pendingResolutions.clear()
            resolving = false
            releaseMulticastLock()
            current
        }
        listener?.onFailure(message)
    }

    private fun acquireMulticastLockIfNeeded() {
        if (!requiresApplicationMulticastLock()) return
        multicastLock = wifiManager?.createMulticastLock("pandary-lan-discovery")?.apply {
            setReferenceCounted(false)
            acquire()
        }
    }

    private fun releaseMulticastLock() {
        multicastLock?.let { held ->
            if (held.isHeld) runCatching(held::release)
        }
        multicastLock = null
    }

    private fun requiresApplicationMulticastLock(): Boolean {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.TIRAMISU) return true
        val extension = runCatching {
            SdkExtensions.getExtensionVersion(Build.VERSION_CODES.TIRAMISU)
        }.getOrDefault(0)
        return extension < 7
    }
}

private fun String?.isPandaryServiceType(): Boolean = this
    ?.trim()
    ?.trimEnd('.')
    ?.removeSuffix(".local")
    ?.equals(PANDARY_DNS_SD_SERVICE_TYPE.trimEnd('.'), ignoreCase = true)
    ?: false
