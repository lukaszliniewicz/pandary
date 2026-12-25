package io.github.lukaszliniewicz.pandary

import android.app.Application
import android.content.res.Configuration
import android.net.ConnectivityManager
import android.net.Network
import io.github.lukaszliniewicz.pandary.data.CaptureFiles
import io.github.lukaszliniewicz.pandary.data.CollectionRepository
import io.github.lukaszliniewicz.pandary.data.PandaryRepository
import io.github.lukaszliniewicz.pandary.data.category.CategoryRepository
import io.github.lukaszliniewicz.pandary.data.local.PandaryDatabase
import io.github.lukaszliniewicz.pandary.data.search.CatalogueSearchRepository
import io.github.lukaszliniewicz.pandary.discovery.PandaryNetworkClients
import io.github.lukaszliniewicz.pandary.discovery.PandaryServerDiscovery
import io.github.lukaszliniewicz.pandary.printing.PrinterCatalogueStore
import io.github.lukaszliniewicz.pandary.printing.PrintingRepository
import io.github.lukaszliniewicz.pandary.printing.bluetooth.AndroidBlePrinterChannelFactory
import io.github.lukaszliniewicz.pandary.printing.bluetooth.AndroidPrinterBluetoothInspector
import io.github.lukaszliniewicz.pandary.printing.driver.PhysicalPrintCoordinator
import io.github.lukaszliniewicz.pandary.sync.AttributeDefinitionAdminRepository
import io.github.lukaszliniewicz.pandary.sync.AttributeDefinitionCacheCoordinator
import io.github.lukaszliniewicz.pandary.sync.CaptureRecoveryDrainer
import io.github.lukaszliniewicz.pandary.sync.CatalogueSyncDrainer
import io.github.lukaszliniewicz.pandary.sync.CatalogueSyncWork
import io.github.lukaszliniewicz.pandary.sync.MobileSessionManager
import io.github.lukaszliniewicz.pandary.sync.PrinterQueueDrainer
import io.github.lukaszliniewicz.pandary.sync.PrinterQueueWork
import io.github.lukaszliniewicz.pandary.sync.PrinterSyncRepository
import io.github.lukaszliniewicz.pandary.sync.RequestRepository
import io.github.lukaszliniewicz.pandary.sync.ReviewRepository
import io.github.lukaszliniewicz.pandary.sync.SecureSessionStore
import io.github.lukaszliniewicz.pandary.sync.ShareRepository
import io.github.lukaszliniewicz.pandary.sync.SignedInServer
import io.github.lukaszliniewicz.pandary.sync.SyncAttentionNotifier
import io.github.lukaszliniewicz.pandary.text.Translations
import io.github.lukaszliniewicz.pandary.text.t
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.launch
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock

class PandaryApplication : Application() {
    private val applicationScope = CoroutineScope(SupervisorJob() + Dispatchers.Default)
    private val initializationMutex = Mutex()

    @Volatile
    private var initialized = false

    val database: PandaryDatabase by lazy { PandaryDatabase.getInstance(this) }
    val repository: PandaryRepository by lazy { PandaryRepository(database, filesDir) }
    val printerCatalogue: PrinterCatalogueStore by lazy { PrinterCatalogueStore(this) }
    val physicalPrintCoordinator: PhysicalPrintCoordinator by lazy {
        PhysicalPrintCoordinator(AndroidBlePrinterChannelFactory(this))
    }
    val printingRepository: PrintingRepository by lazy {
        PrintingRepository(
            database = database,
            catalogueStore = printerCatalogue,
            bluetoothInspector = AndroidPrinterBluetoothInspector(this),
            physicalPrintCoordinator = physicalPrintCoordinator,
            sessionStore = secureSessionStore,
            onTemplateDecodeError = { template, _ ->
                printerSyncRepository.reportLocalSyncError(
                    t(
                        "Label template {template} could not be read and was skipped. Check the template on the server.",
                        "template" to "${template.stableKey} r${template.revision}",
                    ),
                )
            },
        )
    }
    val secureSessionStore: SecureSessionStore by lazy { SecureSessionStore(this) }
    val mobileSessionManager: MobileSessionManager by lazy {
        MobileSessionManager(
            store = secureSessionStore,
            applicationScope = applicationScope,
        )
    }
    val catalogueSearchRepository: CatalogueSearchRepository by lazy {
        CatalogueSearchRepository(mobileSessionManager)
    }

    /** Read-only server category choices cached for offline filter display. */
    val categoryRepository: CategoryRepository by lazy {
        CategoryRepository(mobileSessionManager, database)
    }

    /** Accepted memberships and queued desired sets are kept separately in Room. */
    val collectionRepository: CollectionRepository by lazy {
        CollectionRepository(database, mobileSessionManager)
    }
    val serverDiscovery: PandaryServerDiscovery by lazy {
        PandaryServerDiscovery(this, applicationScope)
    }
    val printerSyncRepository: PrinterSyncRepository by lazy {
        PrinterSyncRepository(
            context = this,
            database = database,
            catalogueRepository = repository,
            catalogueStore = printerCatalogue,
            sessionStore = secureSessionStore,
            sessionManager = mobileSessionManager,
            supportedDriverKeys = physicalPrintCoordinator.supportedDriverKeys,
        )
    }
    val printerQueueDrainer: PrinterQueueDrainer by lazy {
        PrinterQueueDrainer(
            database = database,
            printExecutor = printingRepository,
            sessionStore = secureSessionStore,
            sessionManager = mobileSessionManager,
        )
    }
    private val attributeDefinitionCacheCoordinator: AttributeDefinitionCacheCoordinator by lazy {
        AttributeDefinitionCacheCoordinator(database)
    }
    val catalogueSyncDrainer: CatalogueSyncDrainer by lazy {
        CatalogueSyncDrainer(
            database = database,
            repository = repository,
            sessionStore = secureSessionStore,
            sessionManager = mobileSessionManager,
            attributeDefinitionCacheCoordinator = attributeDefinitionCacheCoordinator,
        )
    }

    /** Shared online-only schema administration; ordinary value edits stay local-first. */
    val attributeDefinitionAdminRepository: AttributeDefinitionAdminRepository by lazy {
        AttributeDefinitionAdminRepository(
            database = database,
            repository = repository,
            sessionManager = mobileSessionManager,
            attributeDefinitionCacheCoordinator = attributeDefinitionCacheCoordinator,
        )
    }

    val syncAttentionNotifier: SyncAttentionNotifier by lazy {
        SyncAttentionNotifier(
            context = this,
            dao = database.pandaryDao(),
            isSignedIn = { secureSessionStore.load() != null },
        )
    }

    /** Ephemeral online Review inbox; it deliberately owns no Room tables. */
    val reviewRepository: ReviewRepository by lazy {
        ReviewRepository(mobileSessionManager)
    }
    internal val signedInServer by lazy { SignedInServer(mobileSessionManager) }
    val shareRepository: ShareRepository by lazy { ShareRepository(signedInServer) }
    val requestRepository: RequestRepository by lazy { RequestRepository(signedInServer) }
    val captureFiles: CaptureFiles by lazy { CaptureFiles(this) }

    /** Explicit, caller-driven recovery transport; never scheduled as ordinary sync work. */
    val captureRecoveryDrainer: CaptureRecoveryDrainer by lazy {
        CaptureRecoveryDrainer(
            repository = repository,
            sessionManager = mobileSessionManager,
        )
    }
    private val networkCallback = object : ConnectivityManager.NetworkCallback() {
        override fun onAvailable(network: Network) {
            CatalogueSyncWork.enqueueImmediate(this@PandaryApplication)
            PrinterQueueWork.enqueueImmediate(this@PandaryApplication)
            applicationScope.launch {
                runCatching {
                    ensureInitialized()
                    catalogueSyncDrainer.drainAvailable()
                }
            }
        }
    }

    override fun onConfigurationChanged(newConfig: Configuration) {
        super.onConfigurationChanged(newConfig)
        // Work in the background goes on without an activity that would notice.
        Translations.load(this)
    }

    override fun onCreate() {
        super.onCreate()
        Translations.load(this)
        PandaryNetworkClients.initialize(this)
        CatalogueSyncWork.schedulePeriodic(this)
        PrinterQueueWork.schedulePeriodic(this)
        getSystemService(ConnectivityManager::class.java)
            ?.registerDefaultNetworkCallback(networkCallback)
    }

    suspend fun ensureInitialized() = initializationMutex.withLock {
        if (initialized) return@withLock
        repository.ensureInitialized()
        try {
            val protectedPaths = repository.referencedCaptureMediaPaths() +
                captureFiles.draftAudioRecoveryPaths(repository.captureDraftIds())
            captureFiles.deleteOrphans(protectedPaths)
        } catch (cancellation: CancellationException) {
            throw cancellation
        } catch (_: Exception) {
            // Cleanup is best-effort; a filesystem anomaly must not block access to durable captures.
        }
        printingRepository.ensureInitialized()
        initialized = true
    }
}
