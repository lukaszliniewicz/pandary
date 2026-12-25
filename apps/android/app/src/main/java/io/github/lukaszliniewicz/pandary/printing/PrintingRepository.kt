package io.github.lukaszliniewicz.pandary.printing

import androidx.room.withTransaction
import io.github.lukaszliniewicz.pandary.data.ACTIVE_WORKSPACE_KEY
import io.github.lukaszliniewicz.pandary.data.local.LabelEntity
import io.github.lukaszliniewicz.pandary.data.local.LabelTemplateEntity
import io.github.lukaszliniewicz.pandary.data.local.LocationEntity
import io.github.lukaszliniewicz.pandary.data.local.OutboxEntity
import io.github.lukaszliniewicz.pandary.data.local.PandaryDatabase
import io.github.lukaszliniewicz.pandary.data.local.PrintAgentEntity
import io.github.lukaszliniewicz.pandary.data.local.PrintAttemptEntity
import io.github.lukaszliniewicz.pandary.data.local.PrintJobEntity
import io.github.lukaszliniewicz.pandary.data.local.PrinterBindingEntity
import io.github.lukaszliniewicz.pandary.data.local.PrinterProfileEntity
import io.github.lukaszliniewicz.pandary.domain.OutboxOperation
import io.github.lukaszliniewicz.pandary.domain.PandaryIdentity
import io.github.lukaszliniewicz.pandary.domain.SyncState
import io.github.lukaszliniewicz.pandary.printing.bluetooth.PrinterAssociationCandidate
import io.github.lukaszliniewicz.pandary.printing.bluetooth.PrinterBluetoothInspector
import io.github.lukaszliniewicz.pandary.printing.bluetooth.PrinterBluetoothReport
import io.github.lukaszliniewicz.pandary.printing.bluetooth.PrinterDetectionMatcher
import io.github.lukaszliniewicz.pandary.printing.driver.MonochromeRaster
import io.github.lukaszliniewicz.pandary.printing.driver.PhysicalPrintCoordinator
import io.github.lukaszliniewicz.pandary.printing.driver.PhysicalPrintResult
import io.github.lukaszliniewicz.pandary.printing.driver.PrinterExecutionException
import io.github.lukaszliniewicz.pandary.printing.driver.PrinterSupportTier
import io.github.lukaszliniewicz.pandary.printing.driver.addPhysicalPrintDiagnostic
import io.github.lukaszliniewicz.pandary.printing.driver.physicalPrintInterruptionIfNoBytes
import io.github.lukaszliniewicz.pandary.sync.LEGACY_PRINT_AGENT_SETTING_KEY
import io.github.lukaszliniewicz.pandary.sync.LOCAL_OPERATION_SCHEMA_VERSION
import io.github.lukaszliniewicz.pandary.sync.PRINTING_POLICY_COPIES_KEY
import io.github.lukaszliniewicz.pandary.sync.PRINTING_POLICY_TEMPLATE_KEY
import io.github.lukaszliniewicz.pandary.sync.PRINTING_POLICY_TEMPLATE_REVISION
import io.github.lukaszliniewicz.pandary.sync.PrintAgentAuthority
import io.github.lukaszliniewicz.pandary.sync.PrintTemplateSelection
import io.github.lukaszliniewicz.pandary.sync.RemoteNodeDetail
import io.github.lukaszliniewicz.pandary.sync.SecureSessionStore
import io.github.lukaszliniewicz.pandary.sync.healedForTemplate
import io.github.lukaszliniewicz.pandary.sync.isLegacyInvented
import io.github.lukaszliniewicz.pandary.sync.pinnedTemplate
import io.github.lukaszliniewicz.pandary.sync.printAgentAuthority
import io.github.lukaszliniewicz.pandary.sync.storedPrintTemplateSelection
import io.github.lukaszliniewicz.pandary.text.t
import java.util.UUID
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.NonCancellable
import kotlinx.coroutines.TimeoutCancellationException
import kotlinx.coroutines.currentCoroutineContext
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.combine
import kotlinx.coroutines.flow.distinctUntilChanged
import kotlinx.coroutines.flow.flatMapLatest
import kotlinx.coroutines.flow.flowOf
import kotlinx.coroutines.flow.map
import kotlinx.coroutines.isActive
import kotlinx.coroutines.withContext
import kotlinx.coroutines.withTimeout
import kotlinx.serialization.decodeFromString
import kotlinx.serialization.encodeToString
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.booleanOrNull
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.intOrNull
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import kotlinx.serialization.json.put

private const val DEFAULT_PROFILE_KEY = "printing_default_profile_id"

/** Phone-local: the profile of the most recent successful physical print. */
private const val LAST_USED_PROFILE_KEY = "printing_last_used_profile_id"

/** Mirrored workspace policy (`ask`, `queue` or `never`); absent until the first sync. */
private const val POLICY_MODE_KEY = "printing_policy_mode"
private const val QUARANTINED_LEGACY_PRINTING_WORKSPACE =
    "__pandary_quarantined_legacy_printing__"
private const val STANDARD_TEMPLATE_KEY = "standard"

/** Local fallback only; the server policy owns the real revision. */
private const val STANDARD_TEMPLATE_REVISION = 1

private const val EXPERIMENTAL_PRINTING_ENABLED_KEY =
    "_pandary_experimental_physical_printing"
private const val EXPERIMENTAL_PRINTING_MODEL_KEY = "_pandary_experimental_model_key"
private const val EXPERIMENTAL_PRINTING_FINGERPRINT_KEY =
    "_pandary_experimental_fingerprint"
private const val EXPERIMENTAL_PRINTING_CATALOG_REVISION_KEY =
    "_pandary_experimental_catalog_revision"
private const val EXPERIMENTAL_PRINTING_DRIVER_VERSION_KEY =
    "_pandary_experimental_driver_version"
private const val EXPERIMENTAL_PRINTING_ACKNOWLEDGED_AT_KEY =
    "_pandary_experimental_acknowledged_at"
private const val PRINT_FAILURE_PUBLICATION_TIMEOUT_MILLIS = 5_000L

private data class PrintingConfiguration(
    val profiles: List<PrinterProfileEntity>,
    val templates: List<LabelTemplateEntity>,
    val agents: List<PrintAgentEntity>,
    val bindings: List<PrinterBindingEntity>,
    val defaultProfileId: String?,
)

interface RemotePrintExecutor {
    fun driverVersion(driverKey: String): String

    suspend fun printRemote(
        jobId: String,
        attemptId: String,
        beforeSend: suspend () -> Unit,
    ): RenderedLabel
}

data class CanonicalLabelQueueResult(
    val labelId: String,
    val jobId: String,
    val humanCode: String,
    val bindingQueued: Boolean,
)

private fun JsonObject.toLocalLabel(workspaceId: String, nodeId: String, now: Long): LabelEntity? =
    runCatching {
        val id = UUID.fromString(getValue("id").jsonPrimitive.content).toString()
        val token = UUID.fromString(getValue("token").jsonPrimitive.content)
        val expectedHumanCode = PandaryIdentity.humanLabelCode(token)
        require(getValue("human_code").jsonPrimitive.content == expectedHumanCode)
        val templateRevision = getValue("template_revision").jsonPrimitive.content.trim()
        require(templateRevision.isNotEmpty())
        LabelEntity(
            id = id,
            workspaceId = workspaceId,
            nodeId = nodeId,
            token = token.toString(),
            humanCode = expectedHumanCode,
            payload = PandaryIdentity.compactLabelPayload(token),
            payloadVersion = 2,
            templateRevision = templateRevision,
            status = "active",
            syncState = SyncState.Synced.name,
            createdAt = now,
            revokedAt = null,
        )
    }.getOrNull()

class PrintingRepository(
    private val database: PandaryDatabase,
    private val catalogueStore: PrinterCatalogueStore,
    private val bluetoothInspector: PrinterBluetoothInspector? = null,
    private val physicalPrintCoordinator: PhysicalPrintCoordinator? = null,
    private val sessionStore: SecureSessionStore? = null,
    private val onTemplateDecodeError: ((LabelTemplateEntity, Throwable) -> Unit)? = null,
    private val activePrints: ActivePrintRegistry = ActivePrintRegistry.shared,
) : RemotePrintExecutor {
    private val dao = database.printingDao()
    private val catalogueDao = database.pandaryDao()
    val catalogue: PrinterCatalogue
        get() = catalogueStore.catalogue

    @OptIn(ExperimentalCoroutinesApi::class)
    fun observeSnapshot(): Flow<PrintingSnapshot> =
        catalogueDao.observeSetting(ACTIVE_WORKSPACE_KEY)
            .map { setting -> setting?.value?.trim()?.takeIf(String::isNotEmpty) }
            .distinctUntilChanged()
            .flatMapLatest { workspaceId ->
                workspaceId?.let(::observeWorkspaceSnapshot) ?: flowOf(emptySnapshot())
            }

    private fun observeWorkspaceSnapshot(workspaceId: String): Flow<PrintingSnapshot> {
        val configuration = combine(
            dao.observePrinterProfiles(workspaceId),
            dao.observeLabelTemplates(workspaceId),
            dao.observePrintAgents(workspaceId),
            dao.observePrinterBindings(workspaceId),
            dao.observePrintSetting(workspaceId, DEFAULT_PROFILE_KEY),
        ) { profiles, templates, agents, bindings, defaultProfile ->
            PrintingConfiguration(profiles, templates, agents, bindings, defaultProfile?.value)
        }
        return combine(
            configuration,
            dao.observePrintJobs(workspaceId),
            dao.observePrintAttempts(workspaceId),
        ) { config, jobs, attempts ->
            val templateByKey = buildMap {
                config.templates.forEach { template ->
                    decodeTemplateOrNull(template)?.let { specification ->
                        put(template.stableKey to template.revision, specification)
                    }
                }
            }
            val bindingByProfileId = config.bindings
                .filter { it.profileId != null }
                .associateBy { requireNotNull(it.profileId) }
            val profileRecords = config.profiles.mapNotNull { profile ->
                val model = catalogue.models.firstOrNull { it.key == profile.catalogModelKey }
                    ?: return@mapNotNull null
                val media = profile.catalogMediaKey?.let { key ->
                    catalogue.mediaPresets.firstOrNull { it.key == key }
                }
                val template = templateByKey[
                    profile.defaultTemplateKey to profile.defaultTemplateRevision,
                ] ?: standardTemplate()
                val binding = bindingByProfileId[profile.id]
                val report = binding?.diagnosticJson?.let(::decodeBluetoothReport)
                val candidateKeys = binding?.let(::decodeCandidateKeys).orEmpty()
                val potentialSupport = report?.takeIf { model.key in candidateKeys }?.let {
                    physicalPrintCoordinator?.resolveSupport(
                        model = model,
                        report = it,
                        policy = catalogue.transportPolicies[model.protocol.family],
                        allowExperimental = true,
                    )
                }
                val experimentalEnabled = report != null &&
                    isExperimentalPrintingAcknowledged(profile, model, report)
                val physicalReady = potentialSupport?.tier == PrinterSupportTier.VERIFIED ||
                    (
                        potentialSupport?.tier == PrinterSupportTier.EXPERIMENTAL &&
                            experimentalEnabled
                        )
                PrinterProfileRecord(
                    id = profile.id,
                    displayName = profile.displayName,
                    model = model,
                    media = media,
                    template = template,
                    simulationOnly = !physicalReady,
                    resolvedSupportTier = potentialSupport?.tier?.wireValue,
                    experimentalPhysicalPrintingEnabled = experimentalEnabled,
                    canEnableExperimentalPhysicalPrinting =
                        potentialSupport?.tier == PrinterSupportTier.EXPERIMENTAL,
                    isDefault = profile.id == config.defaultProfileId,
                    lastTestStatus = profile.lastTestStatus,
                    lastTestedAt = profile.lastTestedAt,
                    templateKey = profile.defaultTemplateKey,
                    templateRevision = profile.defaultTemplateRevision,
                )
            }
            val profileNameById = profileRecords.associate { it.id to it.displayName }
            val attemptsByJob = attempts.groupBy(PrintAttemptEntity::jobId)
            PrintingSnapshot(
                catalogueRevision = catalogue.catalogRevision,
                catalogueModels = catalogue.models,
                catalogueMediaPresets = catalogue.mediaPresets,
                profiles = profileRecords,
                bindings = config.bindings.map { binding ->
                    val report = binding.diagnosticJson?.let { value ->
                        runCatching {
                            PrinterJson.format.decodeFromString<PrinterBluetoothReport>(value)
                        }.getOrNull()
                    }
                    val candidateKeys = runCatching {
                        PrinterJson.format.decodeFromString<List<String>>(
                            binding.candidateModelKeysJson,
                        )
                    }.getOrDefault(emptyList())
                    PrinterBindingRecord(
                        id = binding.id,
                        profileId = binding.profileId,
                        transport = binding.transport,
                        deviceAddress = binding.deviceAddress,
                        displayName = binding.displayName,
                        associationId = binding.associationId,
                        bondState = binding.bondState,
                        inspectionStatus = binding.inspectionStatus,
                        candidateModels = candidateKeys.mapNotNull { key ->
                            catalogue.models.firstOrNull { it.key == key }
                        },
                        serviceCount = report?.let {
                            it.services.size + it.classicServiceUuids.size
                        },
                        fingerprint = report?.fingerprint,
                        lastError = binding.lastError,
                        lastSeenAt = binding.lastSeenAt,
                    )
                },
                jobs = jobs.map { job ->
                    PrintJobRecord(
                        id = job.id,
                        kind = job.kind,
                        state = job.state,
                        documentSnapshotJson = job.documentSnapshotJson,
                        profileName = job.printerProfileId?.let(profileNameById::get),
                        attemptCount = job.attemptCount,
                        lastErrorDetail = job.lastErrorDetail,
                        createdAt = job.createdAt,
                        physicalReady = job.printerProfileId?.let { profileId ->
                            profileRecords.firstOrNull { it.id == profileId }?.simulationOnly ==
                                false
                        } ?: false,
                        physicalSupportTier = job.printerProfileId?.let { profileId ->
                            profileRecords.firstOrNull { it.id == profileId }?.resolvedSupportTier
                        },
                        attempts = attemptsByJob[job.id].orEmpty().map { attempt ->
                            PrintAttemptRecord(
                                id = attempt.id,
                                sequence = attempt.sequence,
                                state = attempt.state,
                                driverKey = attempt.driverKey,
                                bytesSent = attempt.bytesSent,
                                completionConfidence = attempt.completionConfidence,
                                errorDetail = attempt.errorDetail,
                                diagnosticsJson = attempt.diagnosticsJson,
                            )
                        },
                    )
                },
            )
        }
    }

    suspend fun ensureInitialized() {
        val initializedWorkspace = database.withTransaction {
            // The device identity belongs to the physical installation, not a user
            // workspace. It is only used during authentication/device registration.
            dao.getInstallationPrintDeviceId()
                ?: PandaryIdentity.newUuidV7().toString().also { value ->
                    dao.upsertInstallationPrintDeviceId(value)
                }
            val workspaceId = activeWorkspaceIdOrNull() ?: return@withTransaction null
            val now = System.currentTimeMillis()
            dao.markInterruptedPrintAttemptsUnknown(workspaceId, now)
            dao.markInterruptedPrintJobsUnknown(
                workspaceId,
                now,
                t("Printing was interrupted; confirm the physical label before retrying."),
            )
            if (dao.getLabelTemplate(
                    workspaceId,
                    STANDARD_TEMPLATE_KEY,
                    STANDARD_TEMPLATE_REVISION,
                ) == null
            ) {
                dao.upsertLabelTemplate(
                    LabelTemplateEntity(
                        id = standardTemplateId(workspaceId),
                        workspaceId = workspaceId,
                        stableKey = STANDARD_TEMPLATE_KEY,
                        revision = STANDARD_TEMPLATE_REVISION,
                        displayName = "Standard identity label",
                        layoutFamily = "adaptive",
                        specificationJson = PrinterJson.format.encodeToString(standardTemplate()),
                        lifecycleState = "active",
                        syncState = "LocalSeed",
                        createdAt = System.currentTimeMillis(),
                    ),
                )
            }
            val policySelection = storedPrintTemplateSelection(
                dao.getPrintSetting(workspaceId, PRINTING_POLICY_TEMPLATE_KEY)?.value,
                dao.getPrintSetting(workspaceId, PRINTING_POLICY_TEMPLATE_REVISION)?.value,
            )
            if (policySelection != null) {
                dao.getPrinterProfiles(workspaceId)
                    .filter {
                        it.syncState != SyncState.Synced.name &&
                            it.pinnedTemplate().isLegacyInvented()
                    }
                    .forEach { profile ->
                        val healed = profile.healedForTemplate(
                            policy = policySelection,
                            remoteProfile = null,
                            activeTemplates = emptyList(),
                            now = now,
                        )
                        if (healed != profile) dao.upsertPrinterProfile(healed)
                    }
            }
            val authority = printAgentAuthority(workspaceId)
            val deviceId = authority.canonicalDeviceId
            val printAgentKey = authority.settingKey
            val agentId = dao.getPrintSetting(workspaceId, printAgentKey)?.value
                ?: PandaryIdentity.newUuidV7().toString().also { value ->
                    dao.upsertPrintSetting(workspaceId, printAgentKey, value)
                }
            val existingAgent = dao.getPrintAgent(workspaceId, agentId)
            val physicalDrivers = physicalPrintCoordinator?.supportedDriverKeys.orEmpty()
            val supportedDrivers = (physicalDrivers + "simulator").distinct().sorted()
            dao.upsertPrintAgent(
                PrintAgentEntity(
                    id = agentId,
                    workspaceId = workspaceId,
                    deviceId = deviceId,
                    displayName = "This Android phone",
                    catalogRevision = catalogue.catalogRevision,
                    supportedDriverKeysJson = PrinterJson.format.encodeToString(supportedDrivers),
                    capabilitiesJson = buildJsonObject {
                        put("simulation", true)
                        put("companion_pairing", true)
                        put("read_only_service_inspection", true)
                        put("protocol_writes", physicalDrivers.isNotEmpty())
                        put("endpoint_inspection_required", true)
                        put("experimental_physical_opt_in", true)
                        put("verified_signature_required", false)
                    }.toString(),
                    status = "online",
                    lastSeenAt = now,
                    syncState = existingAgent?.syncState ?: "LocalOnly",
                ),
            )
            workspaceId
        }
        initializedWorkspace?.let { workspaceId ->
            dao.getLocationsNeedingLabels(workspaceId).forEach { location ->
                if (activeWorkspaceIdOrNull() == workspaceId) ensureLabelForLocation(location.id)
            }
        }
    }

    suspend fun saveSimulatedProfile(
        displayName: String,
        modelKey: String,
        mediaKey: String,
        existingId: String? = null,
    ): String = database.withTransaction {
        val workspaceId = requireActiveWorkspaceId()
        val model = requireNotNull(catalogue.models.firstOrNull { it.key == modelKey }) {
            t("Choose a model from the bundled catalogue.")
        }
        require(mediaKey in model.mediaPresetKeys) { t("Choose stock listed for this printer.") }
        require(
            catalogue.mediaPresets.any {
                it.key == mediaKey
            },
        ) { t("Label stock is unavailable.") }
        val existing = existingId?.let { dao.getPrinterProfile(workspaceId, it) }
        val now = System.currentTimeMillis()
        val id = existing?.id ?: PandaryIdentity.newUuidV7().toString()
        val agentId = dao.getPrintSetting(
            workspaceId,
            printAgentAuthority(workspaceId).settingKey,
        )?.value
        val existingSettings = existing
            ?.takeIf { it.catalogModelKey == model.key }
            ?.settingOverridesJson
            ?.let(::decodeSettings)
            .orEmpty()
            .toMutableMap()
        model.capabilities.forEach { (key, capability) ->
            val value = capability.defaultValue
            if (capability.available && value != null) existingSettings.putIfAbsent(key, value)
        }
        val settings = JsonObject(existingSettings)
        val policySelection = storedPrintTemplateSelection(
            dao.getPrintSetting(workspaceId, PRINTING_POLICY_TEMPLATE_KEY)?.value,
            dao.getPrintSetting(workspaceId, PRINTING_POLICY_TEMPLATE_REVISION)?.value,
        )
        // The policy only seeds a new profile or replaces the invented legacy revision; an
        // existing pin, such as one the web app set for this printer, is kept.
        val templateSelection = existing?.pinnedTemplate()?.takeUnless { it.isLegacyInvented() }
            ?: policySelection
            ?: existing?.pinnedTemplate()
            ?: PrintTemplateSelection(STANDARD_TEMPLATE_KEY, STANDARD_TEMPLATE_REVISION)
        dao.upsertPrinterProfile(
            PrinterProfileEntity(
                id = id,
                workspaceId = workspaceId,
                displayName = displayName.trim().ifEmpty { model.displayName },
                catalogModelKey = model.key,
                catalogRevision = catalogue.catalogRevision,
                mediaProfileId = null,
                catalogMediaKey = mediaKey,
                assignedAgentId = agentId,
                defaultTemplateKey = templateSelection.stableKey,
                defaultTemplateRevision = templateSelection.revision,
                settingOverridesJson = settings.toString(),
                version = (existing?.version ?: 0) + 1,
                lifecycleState = "active",
                lastTestStatus = existing?.lastTestStatus ?: "untested",
                lastTestedAt = existing?.lastTestedAt,
                simulationOnly = if (existing?.catalogModelKey == model.key) {
                    existing.simulationOnly
                } else {
                    true
                },
                syncState = SyncState.Pending.name,
                createdAt = existing?.createdAt ?: now,
                updatedAt = now,
            ),
        )
        dao.upsertPrintSetting(workspaceId, DEFAULT_PROFILE_KEY, id)
        routeWaitingJobs(workspaceId, id)
        id
    }

    suspend fun rememberPrinterAssociation(
        profileId: String?,
        candidate: PrinterAssociationCandidate,
    ): String = database.withTransaction {
        val workspaceId = requireActiveWorkspaceId()
        val profile = profileId?.let { id ->
            requireNotNull(dao.getPrinterProfile(workspaceId, id)) {
                t("Printer profile not found.")
            }
        }
        if (profile != null) {
            val model = requireNotNull(
                catalogue.models.firstOrNull { it.key == profile.catalogModelKey },
            ) { t("The selected profile model is missing from the bundled catalogue.") }
            require(model.transport.kind == candidate.transport) {
                t(
                    "{name} expects {transport}.",
                    "name" to model.displayName,
                    "transport" to model.transport.kind.replace('_', ' '),
                )
            }
        }
        val existing = dao.getPrinterBindingByAddress(workspaceId, candidate.deviceAddress)
        val now = System.currentTimeMillis()
        val candidateKeys = PrinterDetectionMatcher.candidateModelKeys(
            models = catalogue.models,
            transport = candidate.transport,
            name = candidate.displayName,
            address = candidate.deviceAddress,
        )
        val binding = PrinterBindingEntity(
            id = existing?.id ?: PandaryIdentity.newUuidV7().toString(),
            workspaceId = workspaceId,
            profileId = profileId ?: existing?.profileId,
            transport = candidate.transport,
            deviceAddress = candidate.deviceAddress,
            displayName = candidate.displayName ?: existing?.displayName,
            associationId = candidate.associationId ?: existing?.associationId,
            bondState = candidate.bondState,
            lifecycleState = "active",
            inspectionStatus = existing?.inspectionStatus ?: "not_inspected",
            diagnosticJson = existing?.diagnosticJson,
            candidateModelKeysJson = PrinterJson.format.encodeToString(candidateKeys),
            lastError = null,
            lastSeenAt = now,
            createdAt = existing?.createdAt ?: now,
            updatedAt = now,
        )
        dao.upsertPrinterBinding(binding)
        binding.id
    }

    suspend fun inspectPrinterBinding(bindingId: String): PrinterBluetoothReport {
        val inspector = requireNotNull(bluetoothInspector) {
            t("Bluetooth inspection is unavailable in this build.")
        }
        val workspaceId = requireActiveWorkspaceId()
        val binding = requireNotNull(dao.getPrinterBinding(workspaceId, bindingId)) {
            t("Printer association not found.")
        }
        val startedAt = System.currentTimeMillis()
        dao.upsertPrinterBinding(
            binding.copy(
                inspectionStatus = "inspecting",
                lastError = null,
                updatedAt = startedAt,
            ),
        )
        return try {
            val report = inspector.inspect(binding.transport, binding.deviceAddress)
            val candidateKeys = PrinterDetectionMatcher.candidateModelKeys(
                models = catalogue.models,
                transport = binding.transport,
                name = report.deviceName ?: binding.displayName,
                address = binding.deviceAddress,
                serviceUuids = report.serviceUuids,
            )
            dao.upsertPrinterBinding(
                binding.copy(
                    displayName = report.deviceName ?: binding.displayName,
                    bondState = report.bondState,
                    inspectionStatus = "inspected",
                    diagnosticJson = PrinterJson.format.encodeToString(report),
                    candidateModelKeysJson = PrinterJson.format.encodeToString(candidateKeys),
                    lastError = null,
                    lastSeenAt = report.inspectedAt,
                    updatedAt = report.inspectedAt,
                ),
            )
            refreshPhysicalProfileState(workspaceId, binding.profileId, report, candidateKeys)
            report
        } catch (error: Throwable) {
            val finishedAt = System.currentTimeMillis()
            dao.upsertPrinterBinding(
                binding.copy(
                    inspectionStatus = "failed",
                    lastError = error.message ?: t("Bluetooth inspection failed"),
                    updatedAt = finishedAt,
                ),
            )
            throw error
        }
    }

    suspend fun assignPrinterBinding(bindingId: String, profileId: String) =
        database.withTransaction {
            val workspaceId = requireActiveWorkspaceId()
            val binding = requireNotNull(dao.getPrinterBinding(workspaceId, bindingId)) {
                t("Printer association not found.")
            }
            val profile = requireNotNull(dao.getPrinterProfile(workspaceId, profileId)) {
                t("Printer profile not found.")
            }
            val model = requireNotNull(
                catalogue.models.firstOrNull { it.key == profile.catalogModelKey },
            ) { t("The selected profile model is missing from the bundled catalogue.") }
            require(model.transport.kind == binding.transport) {
                t(
                    "{name} expects {transport}.",
                    "name" to model.displayName,
                    "transport" to model.transport.kind.replace('_', ' '),
                )
            }
            val now = System.currentTimeMillis()
            val report = binding.diagnosticJson?.let { value ->
                runCatching {
                    PrinterJson.format.decodeFromString<PrinterBluetoothReport>(value)
                }.getOrNull()
            }
            val candidateKeys = runCatching {
                PrinterJson.format.decodeFromString<List<String>>(binding.candidateModelKeysJson)
            }.getOrDefault(emptyList())
            val physicalReady = report != null && model.key in candidateKeys &&
                physicalPrintCoordinator?.resolveSupport(
                    model = model,
                    report = report,
                    policy = catalogue.transportPolicies[model.protocol.family],
                    allowExperimental = isExperimentalPrintingAcknowledged(profile, model, report),
                ) != null
            dao.clearPrinterBindingForProfile(workspaceId, profileId, now)
            dao.upsertPrinterBinding(binding.copy(profileId = profileId, updatedAt = now))
            dao.upsertPrinterProfile(
                profile.copy(
                    simulationOnly = !physicalReady,
                    updatedAt = now,
                ),
            )
        }

    suspend fun setExperimentalPhysicalPrinting(profileId: String, enabled: Boolean) =
        database.withTransaction {
            val workspaceId = requireActiveWorkspaceId()
            val profile = requireNotNull(dao.getPrinterProfile(workspaceId, profileId)) {
                t("Printer profile not found.")
            }
            val model = requireNotNull(
                catalogue.models.firstOrNull { it.key == profile.catalogModelKey },
            ) { t("The exact printer model is missing from this catalogue.") }
            val binding = requireNotNull(dao.getPrinterBindingForProfile(workspaceId, profile.id)) {
                t("Pair and assign this printer before enabling physical printing.")
            }
            require(binding.inspectionStatus == "inspected") {
                t("Inspect the paired printer before enabling physical printing.")
            }
            val report = requireNotNull(binding.diagnosticJson?.let(::decodeBluetoothReport)) {
                t("The printer inspection report is missing or invalid.")
            }
            val candidateKeys = decodeCandidateKeys(binding)
            require(model.key in candidateKeys) {
                t(
                    "The inspected hardware does not match {model}.",
                    "model" to model.displayName,
                )
            }
            val potentialSupport = requireNotNull(
                physicalPrintCoordinator?.resolveSupport(
                    model = model,
                    report = report,
                    policy = catalogue.transportPolicies[model.protocol.family],
                    allowExperimental = true,
                ),
            ) { t("This build has no compatible physical driver and endpoint for this model.") }
            require(potentialSupport.tier == PrinterSupportTier.EXPERIMENTAL) {
                t("This inspected printer is already on the verified physical path.")
            }

            val values = decodeSettings(profile.settingOverridesJson).toMutableMap()
            if (enabled) {
                values[EXPERIMENTAL_PRINTING_ENABLED_KEY] = JsonPrimitive(true)
                values[EXPERIMENTAL_PRINTING_MODEL_KEY] = JsonPrimitive(model.key)
                values[EXPERIMENTAL_PRINTING_FINGERPRINT_KEY] = JsonPrimitive(report.fingerprint)
                values[EXPERIMENTAL_PRINTING_CATALOG_REVISION_KEY] =
                    JsonPrimitive(catalogue.catalogRevision)
                values[EXPERIMENTAL_PRINTING_DRIVER_VERSION_KEY] = JsonPrimitive(
                    requireNotNull(
                        physicalPrintCoordinator,
                    ).driverVersion(potentialSupport.driverKey),
                )
                values[EXPERIMENTAL_PRINTING_ACKNOWLEDGED_AT_KEY] =
                    JsonPrimitive(System.currentTimeMillis())
            } else {
                values.keys.removeAll {
                    it in setOf(
                        EXPERIMENTAL_PRINTING_ENABLED_KEY,
                        EXPERIMENTAL_PRINTING_MODEL_KEY,
                        EXPERIMENTAL_PRINTING_FINGERPRINT_KEY,
                        EXPERIMENTAL_PRINTING_CATALOG_REVISION_KEY,
                        EXPERIMENTAL_PRINTING_DRIVER_VERSION_KEY,
                        EXPERIMENTAL_PRINTING_ACKNOWLEDGED_AT_KEY,
                    )
                }
            }
            val now = System.currentTimeMillis()
            dao.upsertPrinterProfile(
                profile.copy(
                    settingOverridesJson = JsonObject(values).toString(),
                    version = profile.version + 1,
                    simulationOnly = !enabled,
                    syncState = SyncState.Pending.name,
                    updatedAt = now,
                ),
            )
        }

    suspend fun forgetPrinterBinding(bindingId: String) = database.withTransaction {
        val workspaceId = requireActiveWorkspaceId()
        requireNotNull(dao.getPrinterBinding(workspaceId, bindingId)) {
            t("Printer association not found.")
        }
        dao.deletePrinterBinding(workspaceId, bindingId)
    }

    suspend fun ensureLabelForLocation(locationId: String): String = database.withTransaction {
        val workspaceId = requireActiveWorkspaceId()
        dao.getActiveLabel(workspaceId, locationId)?.id ?: run {
            val location =
                requireNotNull(catalogueDao.getLocationInWorkspace(workspaceId, locationId)) {
                    t("Location not found.")
                }
            val labelUuid = PandaryIdentity.newUuidV7()
            val token = PandaryIdentity.newUuidV7()
            val now = System.currentTimeMillis()
            val label = LabelEntity(
                id = labelUuid.toString(),
                workspaceId = workspaceId,
                nodeId = location.id,
                token = token.toString(),
                humanCode = PandaryIdentity.humanLabelCode(token),
                payload = PandaryIdentity.compactLabelPayload(token),
                payloadVersion = 2,
                templateRevision = "standard-v2",
                status = "active",
                syncState = SyncState.Pending.name,
                createdAt = now,
                revokedAt = null,
            )
            dao.upsertLabel(label)
            val profileId = dao.getPrintSetting(workspaceId, DEFAULT_PROFILE_KEY)?.value
            dao.upsertPrintJob(buildLocationJob(workspaceId, location, label, profileId, now))
            label.id
        }
    }

    /**
     * Allocates or adopts the active logical label for an exact cached server node,
     * then snapshots one local print job. It never invents a server node or replaces
     * an existing active label merely because the phone was offline.
     */
    suspend fun queueLabelForCanonicalNode(nodeId: String): CanonicalLabelQueueResult =
        database.withTransaction {
            val workspaceId = requireActiveWorkspaceId()
            val cached = catalogueDao.getSyncedNode(workspaceId, nodeId)
                ?: throw IllegalStateException(t("This record is not stored on this phone yet."))
            require(cached.archivedAt == null && cached.deletedAt == null) {
                t("Archived or deleted records cannot receive a new label.")
            }
            val remote = runCatching {
                PrinterJson.format.decodeFromString<RemoteNodeDetail>(cached.detailJson)
            }.getOrElse {
                throw IllegalStateException(
                    t("This cached record is incomplete. Refresh before labelling it."),
                )
            }
            require(
                remote.id == cached.id && remote.version == cached.version &&
                    remote.archivedAt == null,
            ) {
                t("This cached record changed. Refresh before labelling it.")
            }
            val now = System.currentTimeMillis()
            val remoteActiveLabels = remote.labels.filter { value ->
                value["status"]?.jsonPrimitive?.contentOrNull == "active"
            }
            require(remoteActiveLabels.size <= 1) {
                t(
                    "This cached record has conflicting active labels. Refresh before labelling it.",
                )
            }
            val authoritative = remoteActiveLabels.singleOrNull()?.let { value ->
                value.toLocalLabel(workspaceId, nodeId, now)
                    ?: throw IllegalStateException(
                        t("This cached label is incomplete. Refresh before labelling it."),
                    )
            }
            val local = authoritative?.also { label ->
                dao.revokeOtherActiveLabels(workspaceId, nodeId, label.id, now)
                dao.upsertLabel(label)
            } ?: dao.getActiveLabel(workspaceId, nodeId)
            val bindingQueued = local == null
            val label = local ?: newLocalLabel(workspaceId, nodeId, now).also { created ->
                dao.upsertLabel(created)
                catalogueDao.insertOutbox(
                    OutboxEntity(
                        id = PandaryIdentity.newUuidV7().toString(),
                        workspaceId = workspaceId,
                        aggregateType = "label",
                        aggregateId = nodeId,
                        operation = OutboxOperation.BindLabel.name,
                        schemaVersion = LOCAL_OPERATION_SCHEMA_VERSION,
                        createdAt = now,
                        state = SyncState.Pending.name,
                    ),
                )
            }
            val profileId = dao.getPrintSetting(workspaceId, DEFAULT_PROFILE_KEY)?.value
            val job = buildCanonicalNodeJob(workspaceId, remote, label, profileId, now)
            dao.upsertPrintJob(job)
            CanonicalLabelQueueResult(
                labelId = label.id,
                jobId = job.id,
                humanCode = label.humanCode,
                bindingQueued = bindingQueued,
            )
        }

    suspend fun queueTest(profileId: String): String = database.withTransaction {
        val workspaceId = requireActiveWorkspaceId()
        val profile = requireNotNull(dao.getPrinterProfile(workspaceId, profileId)) {
            t("Printer profile not found.")
        }
        val now = System.currentTimeMillis()
        val document = sampleDocument()
        val job = buildJob(
            workspaceId = workspaceId,
            id = PandaryIdentity.newUuidV7().toString(),
            labelId = null,
            profile = profile,
            document = document,
            kind = "test",
            now = now,
            copies = 1,
        )
        dao.upsertPrintJob(job)
        job.id
    }

    suspend fun renderPreview(profileId: String): RenderedLabel {
        val workspaceId = requireActiveWorkspaceId()
        val profile = requireNotNull(dao.getPrinterProfile(workspaceId, profileId)) {
            t("Printer profile not found.")
        }
        return render(workspaceId, profile, sampleDocument())
    }

    suspend fun simulate(jobId: String): RenderedLabel {
        val workspaceId = requireActiveWorkspaceId()
        val job = requireNotNull(dao.getPrintJob(workspaceId, jobId)) {
            t("Print job not found.")
        }
        require(job.state in setOf("queued", "waiting_for_printer", "needs_attention")) {
            t("This print job cannot be simulated from {state}.", "state" to job.state)
        }
        val profile = requireNotNull(
            job.printerProfileId?.let {
                dao.getPrinterProfile(workspaceId, it)
            },
        ) {
            t("Choose a printer profile before running the simulator.")
        }
        val document = PrinterJson.format.decodeFromString<LabelDocument>(job.documentSnapshotJson)
        val attemptId = PandaryIdentity.newUuidV7().toString()
        val startedAt = System.currentTimeMillis()
        return runCatching { render(workspaceId, profile, document) }
            .onSuccess { rendered ->
                database.withTransaction {
                    val finishedAt = System.currentTimeMillis()
                    dao.upsertPrintAttempt(
                        PrintAttemptEntity(
                            id = attemptId,
                            workspaceId = workspaceId,
                            jobId = job.id,
                            sequence = job.attemptCount + 1,
                            state = "printed",
                            driverKey = "simulator",
                            driverVersion = "1",
                            startedAt = startedAt,
                            finishedAt = finishedAt,
                            bytesSent = rendered.monochromeBytes.size,
                            completionConfidence = "assumed",
                            errorCode = null,
                            errorDetail = null,
                            diagnosticsJson = (
                                "{\"width_dots\":${rendered.bitmap.width}," +
                                    "\"height_dots\":${rendered.bitmap.height}," +
                                    "\"bytes_per_row\":${rendered.bytesPerRow}}"
                                ),
                        ),
                    )
                    dao.upsertPrintJob(
                        job.copy(
                            state = "printed",
                            attemptCount = job.attemptCount + 1,
                            printedAt = finishedAt,
                            lastErrorCode = null,
                            lastErrorDetail = null,
                            updatedAt = finishedAt,
                        ),
                    )
                    dao.upsertPrinterProfile(
                        profile.copy(
                            lastTestStatus = if (job.kind ==
                                "test"
                            ) {
                                "passed"
                            } else {
                                profile.lastTestStatus
                            },
                            lastTestedAt = if (job.kind ==
                                "test"
                            ) {
                                finishedAt
                            } else {
                                profile.lastTestedAt
                            },
                            updatedAt = finishedAt,
                        ),
                    )
                }
            }
            .getOrElse { error ->
                database.withTransaction {
                    val finishedAt = System.currentTimeMillis()
                    dao.upsertPrintAttempt(
                        PrintAttemptEntity(
                            id = attemptId,
                            workspaceId = workspaceId,
                            jobId = job.id,
                            sequence = job.attemptCount + 1,
                            state = "failed",
                            driverKey = "simulator",
                            driverVersion = "1",
                            startedAt = startedAt,
                            finishedAt = finishedAt,
                            bytesSent = 0,
                            completionConfidence = "none",
                            errorCode = "render_failed",
                            errorDetail = error.message,
                            diagnosticsJson = "{}",
                        ),
                    )
                    dao.upsertPrintJob(
                        job.copy(
                            state = "needs_attention",
                            attemptCount = job.attemptCount + 1,
                            lastErrorCode = "render_failed",
                            lastErrorDetail = error.message,
                            updatedAt = finishedAt,
                        ),
                    )
                }
                throw error
            }
    }

    private val autoLabelPrinter = AutoLabelPrinter(AutoPrintBackendAdapter())

    /**
     * Prints a queued local label job without asking: with the last printer that worked, else
     * the default, through exactly the checks of [print]. A job that is printing, printed or
     * of unknown outcome is never printed again. Failures leave the job queued.
     */
    suspend fun printLabelJobNow(jobId: String): AutoPrintOutcome =
        autoLabelPrinter.printLabelJobNow(jobId)

    /** False only when the mirrored workspace policy says labels must not print on creation. */
    suspend fun labelPrintOnCreateAllowed(): Boolean {
        val workspaceId = activeWorkspaceIdOrNull() ?: return false
        return dao.getPrintSetting(workspaceId, POLICY_MODE_KEY)?.value != "never"
    }

    /** The newest print job for a label, if any. */
    suspend fun latestLabelJobId(labelId: String): String? {
        val workspaceId = activeWorkspaceIdOrNull() ?: return null
        return dao.getLatestPrintJobIdForLabel(workspaceId, labelId)
    }

    /**
     * Queues a fresh job for the label of a past one and returns its id, so a finished label
     * can be printed again without rewriting its history. The label content is kept; the
     * profile, stock and template are the current ones, as for a new job. When the printer
     * profile is gone the copy waits for a printer, with its content intact. The caller prints
     * it through the ordinary guarded path.
     */
    suspend fun requeueForReprint(jobId: String): String = database.withTransaction {
        val workspaceId = requireActiveWorkspaceId()
        val job = requireNotNull(dao.getPrintJob(workspaceId, jobId)) {
            t("Print job not found.")
        }
        val now = System.currentTimeMillis()
        val profile = job.printerProfileId
            ?.let { dao.getPrinterProfile(workspaceId, it) }
            ?.takeIf { it.lifecycleState == "active" }
        val copies = job.copies
        val copy = if (profile == null) {
            emptyWaitingJob(
                workspaceId = workspaceId,
                labelId = job.labelId,
                document = PrinterJson.format.decodeFromString<LabelDocument>(
                    job.documentSnapshotJson,
                ),
                kind = job.kind,
                now = now,
                copies = copies,
            )
        } else {
            val resolved = resolveJobInputs(workspaceId, profile)
            composeReprintJob(
                previous = job,
                newId = PandaryIdentity.newUuidV7().toString(),
                newClientOperationId = PandaryIdentity.newUuidV7().toString(),
                profile = profile,
                driverKey = resolved.driverKey,
                media = resolved.media,
                template = resolved.template,
                now = now,
                copies = copies,
            )
        }
        dao.upsertPrintJob(copy)
        copy.id
    }

    private inner class AutoPrintBackendAdapter : AutoPrintBackend {
        override suspend fun job(jobId: String): AutoPrintJob? {
            val workspaceId = activeWorkspaceIdOrNull() ?: return null
            return dao.getPrintJob(workspaceId, jobId)?.let {
                AutoPrintJob(it.id, it.state, it.serverId, it.printerProfileId)
            }
        }

        override suspend fun lastUsedProfile(): AutoPrintProfile? =
            settingProfile(LAST_USED_PROFILE_KEY)

        override suspend fun defaultProfile(): AutoPrintProfile? =
            settingProfile(DEFAULT_PROFILE_KEY)

        override suspend fun profile(profileId: String): AutoPrintProfile? {
            val workspaceId = activeWorkspaceIdOrNull() ?: return null
            val profile = dao.getPrinterProfile(workspaceId, profileId) ?: return null
            val binding = dao.getPrinterBindingForProfile(workspaceId, profile.id)
            return AutoPrintProfile(
                id = profile.id,
                printerName = binding?.displayName?.takeIf(String::isNotBlank)
                    ?: profile.displayName,
                ready = profile.lifecycleState == "active" &&
                    binding != null &&
                    binding.lifecycleState == "active" &&
                    binding.inspectionStatus == "inspected",
            )
        }

        private suspend fun settingProfile(key: String): AutoPrintProfile? {
            val workspaceId = activeWorkspaceIdOrNull() ?: return null
            return dao.getPrintSetting(workspaceId, key)?.value?.let { profile(it) }
        }

        override suspend fun assignProfile(jobId: String, profileId: String) {
            database.withTransaction {
                val workspaceId = requireActiveWorkspaceId()
                val job = requireNotNull(dao.getPrintJob(workspaceId, jobId)) {
                    t("Print job not found.")
                }
                check(job.state in setOf("queued", "waiting_for_printer", "needs_attention")) {
                    t("This print job can no longer change printer.")
                }
                val profile = requireNotNull(dao.getPrinterProfile(workspaceId, profileId)) {
                    t("Printer profile not found.")
                }
                val document = PrinterJson.format.decodeFromString<LabelDocument>(
                    job.documentSnapshotJson,
                )
                dao.upsertPrintJob(
                    buildJob(
                        workspaceId = workspaceId,
                        id = job.id,
                        labelId = job.labelId,
                        profile = profile,
                        document = document,
                        kind = job.kind,
                        now = job.createdAt,
                    ).copy(
                        clientOperationId = job.clientOperationId,
                        copies = job.copies,
                        attemptCount = job.attemptCount,
                        updatedAt = System.currentTimeMillis(),
                    ),
                )
            }
        }

        override suspend fun print(jobId: String) {
            this@PrintingRepository.print(jobId)
        }

        override suspend fun settleInterrupted(jobId: String, detail: String) {
            withContext(NonCancellable) {
                database.withTransaction {
                    val workspaceId = activeWorkspaceIdOrNull() ?: return@withTransaction
                    val job = dao.getPrintJob(workspaceId, jobId) ?: return@withTransaction
                    val attempt = dao.getPrintAttemptsForJob(workspaceId, jobId)
                        .maxByOrNull(PrintAttemptEntity::sequence)
                    // Only a connection that never sent a byte may be reopened for retry.
                    if (job.state != "connecting" || attempt?.state != "started") {
                        return@withTransaction
                    }
                    val now = System.currentTimeMillis()
                    dao.upsertPrintAttempt(
                        attempt.copy(
                            state = "failed",
                            finishedAt = now,
                            bytesSent = 0,
                            completionConfidence = "none",
                            errorCode = "print_failed",
                            errorDetail = detail,
                        ),
                    )
                    dao.upsertPrintJob(
                        job.copy(
                            state = "needs_attention",
                            lastErrorCode = "print_failed",
                            lastErrorDetail = detail,
                            syncState = SyncState.Pending.name,
                            updatedAt = now,
                        ),
                    )
                }
            }
        }
    }

    suspend fun print(jobId: String): RenderedLabel = printPhysical(
        jobId = jobId,
        attemptId = PandaryIdentity.newUuidV7().toString(),
        beforeSend = {},
    )

    override fun driverVersion(driverKey: String): String =
        requireNotNull(physicalPrintCoordinator) {
            t("Physical printing is unavailable in this build.")
        }.driverVersion(driverKey)

    override suspend fun printRemote(
        jobId: String,
        attemptId: String,
        beforeSend: suspend () -> Unit,
    ): RenderedLabel = printPhysical(jobId, attemptId, beforeSend)

    private suspend fun printPhysical(
        jobId: String,
        attemptId: String,
        beforeSend: suspend () -> Unit,
    ): RenderedLabel {
        val coordinator = requireNotNull(physicalPrintCoordinator) {
            t("Physical printing is unavailable in this build.")
        }
        val workspaceId = requireActiveWorkspaceId()
        val ownershipToken = activePrints.begin(workspaceId, jobId)
        return try {
            printPhysicalOwned(workspaceId, jobId, attemptId, beforeSend, coordinator)
        } finally {
            activePrints.end(workspaceId, jobId, ownershipToken)
        }
    }

    private suspend fun printPhysicalOwned(
        workspaceId: String,
        jobId: String,
        attemptId: String,
        beforeSend: suspend () -> Unit,
        coordinator: PhysicalPrintCoordinator,
    ): RenderedLabel {
        val job = requireNotNull(dao.getPrintJob(workspaceId, jobId)) {
            t("Print job not found.")
        }
        require(
            job.state in setOf(
                "queued",
                "waiting_for_printer",
                "needs_attention",
                "claimed",
                "connecting",
            ),
        ) {
            t("This print job cannot start from {state}.", "state" to job.state)
        }
        val profile = requireNotNull(
            job.printerProfileId?.let {
                dao.getPrinterProfile(workspaceId, it)
            },
        ) {
            t("Choose a printer profile before printing.")
        }
        val binding = requireNotNull(dao.getPrinterBindingForProfile(workspaceId, profile.id)) {
            t("Pair and assign this printer before printing.")
        }
        require(binding.inspectionStatus == "inspected") {
            t("Inspect the paired printer before printing.")
        }
        val report = requireNotNull(
            binding.diagnosticJson?.let { value ->
                runCatching {
                    PrinterJson.format.decodeFromString<PrinterBluetoothReport>(value)
                }.getOrNull()
            },
        ) { t("The printer inspection report is missing or invalid.") }
        val model =
            requireNotNull(catalogue.models.firstOrNull { it.key == profile.catalogModelKey }) {
                t("The exact printer model is missing from this catalogue.")
            }
        val candidateKeys = runCatching {
            PrinterJson.format.decodeFromString<List<String>>(binding.candidateModelKeysJson)
        }.getOrDefault(emptyList())
        require(model.key in candidateKeys) {
            t(
                "The paired hardware does not match {model}.",
                "model" to model.displayName,
            )
        }
        val experimentalEnabled = isExperimentalPrintingAcknowledged(profile, model, report)
        val policy = catalogue.transportPolicies[model.protocol.family]
        val support = requireNotNull(
            coordinator.resolveSupport(
                model = model,
                report = report,
                policy = policy,
                allowExperimental = experimentalEnabled,
            ),
        ) {
            t(
                "This printer is inspection-only until a verified path or explicit experimental opt-in is available.",
            )
        }
        val existingAttempt = dao.getPrintAttempt(workspaceId, attemptId)
        require(existingAttempt == null || existingAttempt.jobId == job.id) {
            "The print attempt identity belongs to another job."
        }
        val sequence = existingAttempt?.sequence ?: job.attemptCount + 1
        require(sequence >= job.attemptCount) { "The remote print attempt sequence is stale." }
        val startedAt = existingAttempt?.startedAt ?: System.currentTimeMillis()
        val driverVersion = coordinator.driverVersion(support.driverKey)
        database.withTransaction {
            dao.upsertPrintAttempt(
                PrintAttemptEntity(
                    id = attemptId,
                    workspaceId = workspaceId,
                    jobId = job.id,
                    sequence = sequence,
                    state = "started",
                    driverKey = support.driverKey,
                    driverVersion = driverVersion,
                    startedAt = startedAt,
                    finishedAt = null,
                    bytesSent = 0,
                    completionConfidence = "none",
                    errorCode = null,
                    errorDetail = null,
                    diagnosticsJson = "{}",
                ),
            )
            dao.upsertPrintJob(
                job.copy(
                    state = "connecting",
                    attemptCount = sequence,
                    lastErrorCode = null,
                    lastErrorDetail = null,
                    syncState = SyncState.Pending.name,
                    updatedAt = startedAt,
                ),
            )
        }

        var result: PhysicalPrintResult? = null
        return try {
            requireCurrentPhysicalWorkspace(workspaceId)
            try {
                validateFrozenPrinterSnapshot(job.profileSnapshotJson, model.key, support.driverKey)
            } catch (error: IllegalStateException) {
                throw admissionFailure(error)
            }
            val rendered = renderJobSnapshot(job, model)
            val density = runCatching {
                PrinterJson.format.parseToJsonElement(profile.settingOverridesJson)
                    .jsonObject["density"]
                    ?.jsonPrimitive
                    ?.intOrNull
            }.getOrNull()
            beforeSend()
            requireCurrentPhysicalWorkspace(workspaceId)
            if (dao.getPrinterProfile(workspaceId, profile.id) != profile) {
                throw admissionFailure(
                    IllegalStateException(
                        t("The printer profile changed before this print could start."),
                    ),
                )
            }
            if (dao.getPrinterBindingForProfile(workspaceId, profile.id) != binding) {
                throw admissionFailure(
                    IllegalStateException(
                        t("The printer binding changed before this print could start."),
                    ),
                )
            }
            val printResult = coordinator.print(
                address = binding.deviceAddress,
                model = model,
                report = report,
                policy = policy,
                allowExperimental = experimentalEnabled,
                raster = MonochromeRaster(
                    width = rendered.bitmap.width,
                    height = rendered.bitmap.height,
                    bytesPerRow = rendered.bytesPerRow,
                    data = rendered.monochromeBytes,
                ),
                copies = job.copies,
                density = density,
            )
            result = printResult
            val finishedAt = System.currentTimeMillis()
            database.withTransaction {
                dao.upsertPrintAttempt(
                    PrintAttemptEntity(
                        id = attemptId,
                        workspaceId = workspaceId,
                        jobId = job.id,
                        sequence = sequence,
                        state = "printed",
                        driverKey = printResult.driverKey,
                        driverVersion = printResult.driverVersion,
                        startedAt = startedAt,
                        finishedAt = finishedAt,
                        bytesSent = printResult.bytesSent,
                        completionConfidence = printResult.completionConfidence,
                        errorCode = null,
                        errorDetail = null,
                        diagnosticsJson = PrinterJson.format.encodeToString(
                            printResult.diagnostics,
                        ),
                    ),
                )
                dao.upsertPrintJob(
                    job.copy(
                        state = "printed",
                        attemptCount = sequence,
                        printedAt = finishedAt,
                        lastErrorCode = null,
                        lastErrorDetail = null,
                        syncState = SyncState.Pending.name,
                        updatedAt = finishedAt,
                    ),
                )
                dao.upsertPrintSetting(workspaceId, LAST_USED_PROFILE_KEY, profile.id)
                dao.getPrinterProfile(workspaceId, profile.id)?.let { currentProfile ->
                    dao.upsertPrinterProfile(
                        currentProfile.copy(
                            simulationOnly = false,
                            lastTestStatus = if (job.kind == "test") {
                                "awaiting_confirmation"
                            } else {
                                currentProfile.lastTestStatus
                            },
                            lastTestedAt = if (job.kind == "test") {
                                finishedAt
                            } else {
                                currentProfile.lastTestedAt
                            },
                            syncState = SyncState.Pending.name,
                            updatedAt = finishedAt,
                        ),
                    )
                }
            }
            rendered
        } catch (error: Throwable) {
            val bytesSent = maxOf(
                result?.bytesSent ?: 0,
                (error as? PrinterExecutionException)?.bytesSent ?: 0,
            )
            val interruption = error.physicalPrintInterruptionIfNoBytes(bytesSent)
            var timeoutFailure: Throwable? = null
            if (interruption != null) {
                if (interruption is TimeoutCancellationException &&
                    currentCoroutineContext().isActive
                ) {
                    // A connect timeout is a recoverable printer failure while this
                    // caller is still alive; a real cancellation still propagates.
                    timeoutFailure = PrinterExecutionException(
                        message = AutoLabelPrinter.UNREACHABLE,
                        cause = interruption,
                        bytesSent = 0,
                        retryable = true,
                    )
                } else {
                    throw interruption
                }
            }
            val primaryError = timeoutFailure ?: error.withPhysicalPrintBytes(bytesSent)
            val outcomeUnknown = bytesSent > 0
            val finishedAt = System.currentTimeMillis()
            val detail = primaryError.message ?: t("Physical printing failed.")
            val errorCode = if (outcomeUnknown) "print_outcome_unknown" else "print_failed"
            val publishFailure = suspend {
                database.withTransaction {
                    dao.upsertPrintAttempt(
                        PrintAttemptEntity(
                            id = attemptId,
                            workspaceId = workspaceId,
                            jobId = job.id,
                            sequence = sequence,
                            state = if (outcomeUnknown) "outcome_unknown" else "failed",
                            driverKey = support.driverKey,
                            driverVersion = driverVersion,
                            startedAt = startedAt,
                            finishedAt = finishedAt,
                            bytesSent = bytesSent,
                            completionConfidence = if (outcomeUnknown) "unknown" else "none",
                            errorCode = errorCode,
                            errorDetail = detail,
                            diagnosticsJson = "{}",
                        ),
                    )
                    dao.upsertPrintJob(
                        job.copy(
                            state = if (outcomeUnknown) "outcome_unknown" else "needs_attention",
                            attemptCount = sequence,
                            lastErrorCode = errorCode,
                            lastErrorDetail = if (outcomeUnknown) {
                                listOf(
                                    detail,
                                    t("Confirm the physical label before reprinting."),
                                ).joinToString(" ")
                            } else {
                                detail
                            },
                            syncState = SyncState.Pending.name,
                            updatedAt = finishedAt,
                        ),
                    )
                }
            }
            try {
                if (outcomeUnknown) {
                    withContext(NonCancellable) {
                        withTimeout(PRINT_FAILURE_PUBLICATION_TIMEOUT_MILLIS) {
                            publishFailure()
                        }
                    }
                } else {
                    publishFailure()
                }
            } catch (publicationError: Throwable) {
                if (outcomeUnknown) {
                    primaryError.addPhysicalPrintDiagnostic(publicationError)
                } else {
                    val publicationInterruption =
                        publicationError.physicalPrintInterruptionIfNoBytes(bytesSent)
                    if (publicationInterruption != null) {
                        publicationInterruption.addPhysicalPrintDiagnostic(primaryError)
                        throw publicationInterruption
                    }
                    primaryError.addPhysicalPrintDiagnostic(publicationError)
                }
            }
            throw primaryError
        }
    }

    private fun Throwable.withPhysicalPrintBytes(bytesSent: Int): Throwable {
        val reportedBytes = maxOf((this as? PrinterExecutionException)?.bytesSent ?: 0, bytesSent)
        if (reportedBytes <= 0) return this
        if (this is PrinterExecutionException && this.bytesSent >= reportedBytes && !retryable) {
            return this
        }
        return PrinterExecutionException(
            message = message ?: t("Physical printing failed."),
            cause = this,
            bytesSent = reportedBytes,
            retryable = false,
        )
    }

    private fun validateFrozenPrinterSnapshot(
        snapshotJson: String,
        modelKey: String,
        driverKey: String,
    ) {
        val snapshot = runCatching {
            PrinterJson.format.decodeFromString<JsonObject>(snapshotJson)
        }.getOrElse { error ->
            throw IllegalStateException("The frozen printer profile snapshot is invalid.", error)
        }
        fun frozenKey(key: String): String? {
            if (key !in snapshot) return null
            val primitive = snapshot[key] as? JsonPrimitive
            check(primitive?.isString == true) {
                "The frozen printer profile $key is invalid."
            }
            val value = requireNotNull(primitive).content
            check(value.isNotBlank()) { "The frozen printer profile $key is blank." }
            return value
        }

        val frozenModelKey = frozenKey("catalog_model_key")
        check(frozenModelKey == null || frozenModelKey == modelKey) {
            "The current printer model does not match the print job's frozen model."
        }
        val frozenDriverKey = frozenKey("driver_key")
        check(frozenDriverKey == null || frozenDriverKey == driverKey) {
            "The current printer driver does not match the print job's frozen driver."
        }
    }

    private suspend fun requireCurrentPhysicalWorkspace(workspaceId: String) {
        if (activeWorkspaceIdOrNull() != workspaceId) {
            throw admissionFailure(
                IllegalStateException(
                    t("The active workspace changed before this print could start."),
                ),
            )
        }
    }

    private fun admissionFailure(cause: IllegalStateException) = PrinterExecutionException(
        message = cause.message ?: t("The print configuration changed before printing began."),
        cause = cause,
        bytesSent = 0,
        retryable = false,
    )

    suspend fun recordPhysicalPrintOutcome(jobId: String, outcome: String, qrReadable: Boolean?) =
        database.withTransaction {
            require(
                outcome in setOf("success", "qr_unreadable", "blank", "garbled", "no_feed"),
            ) { t("Unknown physical print result.") }
            val workspaceId = requireActiveWorkspaceId()
            val job = requireNotNull(dao.getPrintJob(workspaceId, jobId)) {
                t("Print job not found.")
            }
            val attempt = requireNotNull(
                dao.getPrintAttemptsForJob(
                    workspaceId,
                    jobId,
                ).maxByOrNull(PrintAttemptEntity::sequence),
            ) { t("This job has no print attempt to report.") }
            require(attempt.driverKey != "simulator") {
                t("Simulation results are not hardware compatibility reports.")
            }
            require(attempt.state in setOf("printed", "outcome_unknown")) {
                t("Wait for the physical attempt to finish before reporting its output.")
            }
            val now = System.currentTimeMillis()
            val diagnostics = decodeAttemptDiagnostics(
                attempt.diagnosticsJson,
            ).toMutableMap().apply {
                put("user_reported_outcome", outcome)
                put("user_reported_at", now.toString())
                if (qrReadable ==
                    null
                ) {
                    remove("qr_readable")
                } else {
                    put("qr_readable", qrReadable.toString())
                }
            }
            dao.upsertPrintAttempt(
                attempt.copy(diagnosticsJson = PrinterJson.format.encodeToString(diagnostics)),
            )
            job.printerProfileId?.let { profileId ->
                dao.getPrinterProfile(workspaceId, profileId)?.let { profile ->
                    val status = when {
                        outcome == "success" && qrReadable == true -> "passed"
                        outcome == "success" -> "printed"
                        else -> "failed:$outcome"
                    }
                    dao.upsertPrinterProfile(
                        profile.copy(
                            lastTestStatus = status,
                            lastTestedAt = now,
                            syncState = SyncState.Pending.name,
                            updatedAt = now,
                        ),
                    )
                }
            }
        }

    private suspend fun routeWaitingJobs(workspaceId: String, profileId: String) {
        val profile = requireNotNull(dao.getPrinterProfile(workspaceId, profileId))
        dao.getWaitingPrintJobs(workspaceId).forEach { job ->
            val document = PrinterJson.format.decodeFromString<LabelDocument>(
                job.documentSnapshotJson,
            )
            dao.upsertPrintJob(
                buildJob(
                    workspaceId = workspaceId,
                    id = job.id,
                    labelId = job.labelId,
                    profile = profile,
                    document = document,
                    kind = job.kind,
                    now = job.createdAt,
                    copies = job.copies,
                ).copy(
                    clientOperationId = job.clientOperationId,
                    updatedAt = System.currentTimeMillis(),
                ),
            )
        }
    }

    private suspend fun buildLocationJob(
        workspaceId: String,
        location: LocationEntity,
        label: LabelEntity,
        profileId: String?,
        now: Long,
    ): PrintJobEntity {
        val document = LabelDocument(
            labelId = label.id,
            payload = label.payload,
            humanCode = label.humanCode,
            name = location.name,
            kind = location.kind,
            breadcrumb = emptyList(),
        )
        val profile = profileId?.let { dao.getPrinterProfile(workspaceId, it) }
        return if (profile == null) {
            emptyWaitingJob(
                workspaceId = workspaceId,
                labelId = label.id,
                document = document,
                kind = "label",
                now = now,
                copies = localPolicyCopies(workspaceId),
            )
        } else {
            buildJob(
                workspaceId = workspaceId,
                id = PandaryIdentity.newUuidV7().toString(),
                labelId = label.id,
                profile = profile,
                document = document,
                kind = "label",
                now = now,
            )
        }
    }

    private fun newLocalLabel(workspaceId: String, nodeId: String, now: Long): LabelEntity {
        val labelId = PandaryIdentity.newUuidV7()
        val token = PandaryIdentity.newUuidV7()
        return LabelEntity(
            id = labelId.toString(),
            workspaceId = workspaceId,
            nodeId = nodeId,
            token = token.toString(),
            humanCode = PandaryIdentity.humanLabelCode(token),
            payload = PandaryIdentity.compactLabelPayload(token),
            payloadVersion = 2,
            templateRevision = "standard-v2",
            status = "active",
            syncState = SyncState.Pending.name,
            createdAt = now,
            revokedAt = null,
        )
    }

    private suspend fun buildCanonicalNodeJob(
        workspaceId: String,
        node: RemoteNodeDetail,
        label: LabelEntity,
        profileId: String?,
        now: Long,
    ): PrintJobEntity {
        val document = LabelDocument(
            labelId = label.id,
            payload = label.payload,
            humanCode = label.humanCode,
            code = node.code?.trim()?.takeIf(String::isNotEmpty),
            name = node.provisionalName?.trim()?.takeIf(String::isNotEmpty) ?: "Unnamed item",
            kind = node.kind.displayName,
            breadcrumb = node.breadcrumb.mapNotNull { part ->
                part["name"]?.jsonPrimitive?.contentOrNull
                    ?: part["provisional_name"]?.jsonPrimitive?.contentOrNull
            }.takeLast(4),
        )
        val profile = profileId?.let { dao.getPrinterProfile(workspaceId, it) }
        return if (profile == null) {
            emptyWaitingJob(
                workspaceId = workspaceId,
                labelId = label.id,
                document = document,
                kind = "label",
                now = now,
                copies = localPolicyCopies(workspaceId),
            )
        } else {
            buildJob(
                workspaceId = workspaceId,
                id = PandaryIdentity.newUuidV7().toString(),
                labelId = label.id,
                profile = profile,
                document = document,
                kind = "label",
                now = now,
            )
        }
    }

    private suspend fun buildJob(
        workspaceId: String,
        id: String,
        labelId: String?,
        profile: PrinterProfileEntity,
        document: LabelDocument,
        kind: String,
        now: Long,
        copies: Int? = null,
    ): PrintJobEntity {
        val resolved = resolveJobInputs(workspaceId, profile)
        return composePrintJob(
            workspaceId = workspaceId,
            id = id,
            clientOperationId = PandaryIdentity.newUuidV7().toString(),
            labelId = labelId,
            profile = profile,
            driverKey = resolved.driverKey,
            media = resolved.media,
            template = resolved.template,
            document = document,
            kind = kind,
            now = now,
            copies = copies ?: localPolicyCopies(workspaceId),
        )
    }

    private suspend fun localPolicyCopies(workspaceId: String): Int = resolveLocalPrintCopies(
        requested = null,
        policyValue = dao.getPrintSetting(workspaceId, PRINTING_POLICY_COPIES_KEY)?.value,
    )

    private class JobInputs(
        val driverKey: String,
        val media: PrinterMediaPreset,
        val template: LabelTemplateSpecification,
    )

    private suspend fun resolveJobInputs(
        workspaceId: String,
        profile: PrinterProfileEntity,
    ): JobInputs {
        val model =
            requireNotNull(catalogue.models.firstOrNull { it.key == profile.catalogModelKey })
        val media = requireNotNull(
            profile.catalogMediaKey?.let { key ->
                catalogue.mediaPresets.firstOrNull { it.key == key }
            },
        ) { t("This Android slice currently requires built-in label stock.") }
        val template = dao.getLabelTemplate(
            workspaceId,
            profile.defaultTemplateKey,
            profile.defaultTemplateRevision,
        )?.let(::decodeTemplateOrStandard) ?: standardTemplate()
        return JobInputs(model.driverKey, media, template)
    }

    private fun emptyWaitingJob(
        workspaceId: String,
        labelId: String?,
        document: LabelDocument,
        kind: String,
        now: Long,
        copies: Int,
    ): PrintJobEntity {
        val documentJson = PrinterJson.format.encodeToString(document)
        return PrintJobEntity(
            id = PandaryIdentity.newUuidV7().toString(),
            workspaceId = workspaceId,
            serverId = null,
            labelId = labelId,
            printerProfileId = null,
            clientOperationId = PandaryIdentity.newUuidV7().toString(),
            kind = kind,
            copies = copies.coerceIn(MIN_PRINT_COPIES, MAX_PRINT_COPIES),
            state = "waiting_for_printer",
            documentSnapshotJson = documentJson,
            templateSnapshotJson = PrinterJson.format.encodeToString(standardTemplate()),
            mediaSnapshotJson = "{}",
            profileSnapshotJson = "{}",
            contentSha256 = sha256Hex(documentJson),
            attemptCount = 0,
            leaseToken = null,
            leaseExpiresAt = null,
            printedAt = null,
            lastErrorCode = "printer_configuration_incomplete",
            lastErrorDetail = t("Choose a printer profile; the label remains safely queued."),
            syncState = SyncState.Pending.name,
            createdAt = now,
            updatedAt = now,
        )
    }

    private suspend fun render(
        workspaceId: String,
        profile: PrinterProfileEntity,
        document: LabelDocument,
    ): RenderedLabel {
        val model =
            requireNotNull(catalogue.models.firstOrNull { it.key == profile.catalogModelKey })
        val media = requireNotNull(
            profile.catalogMediaKey?.let { key ->
                catalogue.mediaPresets.firstOrNull { it.key == key }
            },
        )
        val template = dao.getLabelTemplate(
            workspaceId,
            profile.defaultTemplateKey,
            profile.defaultTemplateRevision,
        )?.let(::decodeTemplateOrStandard) ?: standardTemplate()
        return withContext(Dispatchers.Default) {
            LabelRenderer.render(document, template, media, model)
        }
    }

    private suspend fun renderJobSnapshot(job: PrintJobEntity, model: PrinterModel): RenderedLabel =
        withContext(Dispatchers.Default) {
            val document = PrinterJson.format.decodeFromString<LabelDocument>(
                job.documentSnapshotJson,
            )
            val template = PrinterJson.format.decodeFromString<LabelTemplateSpecification>(
                job.templateSnapshotJson,
            )
            val media = PrinterJson.format.decodeFromString<PrinterMediaPreset>(
                job.mediaSnapshotJson,
            )
            LabelRenderer.render(document, template, media, model)
        }

    private suspend fun refreshPhysicalProfileState(
        workspaceId: String,
        profileId: String?,
        report: PrinterBluetoothReport,
        candidateKeys: List<String>,
    ) {
        val profile = profileId?.let { dao.getPrinterProfile(workspaceId, it) } ?: return
        val model = catalogue.models.firstOrNull { it.key == profile.catalogModelKey } ?: return
        val physicalReady = model.key in candidateKeys &&
            physicalPrintCoordinator?.resolveSupport(
                model = model,
                report = report,
                policy = catalogue.transportPolicies[model.protocol.family],
                allowExperimental = isExperimentalPrintingAcknowledged(profile, model, report),
            ) != null
        dao.upsertPrinterProfile(
            profile.copy(
                simulationOnly = !physicalReady,
                updatedAt = System.currentTimeMillis(),
            ),
        )
    }

    private fun sampleDocument(): LabelDocument = LabelDocument(
        labelId = null,
        payload = "P1:01HXTDH368FPVB378J12MW0NMJ",
        humanCode = "067Q9-P4CS1-=",
        name = t("Pandary test label"),
        kind = t("Printer setup"),
        breadcrumb = listOf("Home", "Garage"),
    )

    private fun decodeTemplateOrNull(template: LabelTemplateEntity): LabelTemplateSpecification? =
        runCatching {
            PrinterJson.format.decodeFromString<LabelTemplateSpecification>(
                template.specificationJson,
            )
        }.onFailure { error ->
            onTemplateDecodeError?.invoke(template, error)
        }.getOrNull()

    private fun decodeTemplateOrStandard(
        template: LabelTemplateEntity,
    ): LabelTemplateSpecification = decodeTemplateOrNull(template) ?: standardTemplate()

    private fun decodeBluetoothReport(value: String): PrinterBluetoothReport? = runCatching {
        PrinterJson.format.decodeFromString<PrinterBluetoothReport>(value)
    }.getOrNull()

    private fun decodeCandidateKeys(binding: PrinterBindingEntity): List<String> = runCatching {
        PrinterJson.format.decodeFromString<List<String>>(binding.candidateModelKeysJson)
    }.getOrDefault(emptyList())

    private fun decodeSettings(value: String): JsonObject = runCatching {
        PrinterJson.format.parseToJsonElement(value).jsonObject
    }.getOrDefault(JsonObject(emptyMap()))

    private fun decodeAttemptDiagnostics(value: String): Map<String, String> = runCatching {
        PrinterJson.format.decodeFromString<Map<String, String>>(value)
    }.getOrDefault(emptyMap())

    private fun isExperimentalPrintingAcknowledged(
        profile: PrinterProfileEntity,
        model: PrinterModel,
        report: PrinterBluetoothReport,
    ): Boolean {
        val settings = decodeSettings(profile.settingOverridesJson)
        val enabled = settings[EXPERIMENTAL_PRINTING_ENABLED_KEY]
            ?.jsonPrimitive
            ?.booleanOrNull == true
        val modelMatches = settings[EXPERIMENTAL_PRINTING_MODEL_KEY]
            ?.jsonPrimitive
            ?.contentOrNull == model.key
        val fingerprintMatches = settings[EXPERIMENTAL_PRINTING_FINGERPRINT_KEY]
            ?.jsonPrimitive
            ?.contentOrNull == report.fingerprint
        val catalogueMatches = settings[EXPERIMENTAL_PRINTING_CATALOG_REVISION_KEY]
            ?.jsonPrimitive
            ?.contentOrNull == catalogue.catalogRevision
        val currentDriverVersion = physicalPrintCoordinator?.let { coordinator ->
            runCatching { coordinator.driverVersion(model.driverKey) }.getOrNull()
        }
        val driverVersionMatches = settings[EXPERIMENTAL_PRINTING_DRIVER_VERSION_KEY]
            ?.jsonPrimitive
            ?.contentOrNull == currentDriverVersion
        return enabled && modelMatches && fingerprintMatches && catalogueMatches &&
            driverVersionMatches
    }

    private fun standardTemplate(): LabelTemplateSpecification = LabelTemplateSpecification()

    private fun standardTemplateId(workspaceId: String): String =
        "local:label-template:$workspaceId:standard:$STANDARD_TEMPLATE_REVISION"

    private fun emptySnapshot(): PrintingSnapshot = PrintingSnapshot(
        catalogueRevision = catalogue.catalogRevision,
        catalogueModels = catalogue.models,
        catalogueMediaPresets = catalogue.mediaPresets,
        profiles = emptyList(),
        bindings = emptyList(),
        jobs = emptyList(),
    )

    private suspend fun activeWorkspaceIdOrNull(): String? = catalogueDao
        .getSetting(ACTIVE_WORKSPACE_KEY)
        ?.value
        ?.trim()
        ?.takeIf { it.isNotEmpty() && it != QUARANTINED_LEGACY_PRINTING_WORKSPACE }

    private suspend fun requireActiveWorkspaceId(): String = activeWorkspaceIdOrNull()
        ?: throw IllegalStateException(t("Sign in before using printers or labels."))

    /**
     * Authenticated sessions must never reuse the old workspace-only identity.
     * Before sign-in there is no server/account authority to qualify, so keep
     * the old local-only behavior for startup UI compatibility; sync and queue
     * workers always resolve their key from an authenticated session.
     */
    private suspend fun printAgentAuthority(workspaceId: String): PrintAgentAuthority {
        val session = sessionStore?.load()
        if (session != null) return session.printAgentAuthority(workspaceId)
        return PrintAgentAuthority(
            settingKey = LEGACY_PRINT_AGENT_SETTING_KEY,
            canonicalDeviceId = requireNotNull(dao.getInstallationPrintDeviceId()),
        )
    }

    private suspend fun requireCurrentWorkspace(workspaceId: String) {
        require(activeWorkspaceIdOrNull() == workspaceId) {
            t("The active workspace changed before this print could start.")
        }
    }
}
