package io.github.lukaszliniewicz.pandary.printing

import kotlinx.serialization.decodeFromString

data class PrinterProfileRecord(
    val id: String,
    val displayName: String,
    val model: PrinterModel,
    val media: PrinterMediaPreset?,
    val template: LabelTemplateSpecification,
    val simulationOnly: Boolean,
    val resolvedSupportTier: String?,
    val experimentalPhysicalPrintingEnabled: Boolean,
    val canEnableExperimentalPhysicalPrinting: Boolean,
    val isDefault: Boolean,
    val lastTestStatus: String,
    val lastTestedAt: Long?,
    val templateKey: String = "standard",
    val templateRevision: Int = 1,
)

/** Identifies one rendered preview by its printer and pinned template revision. */
data class LabelPreviewKey(
    val profileId: String,
    val templateKey: String,
    val templateRevision: Int,
)

data class PrintAttemptRecord(
    val id: String,
    val sequence: Int,
    val state: String,
    val driverKey: String,
    val bytesSent: Int,
    val completionConfidence: String,
    val errorDetail: String?,
    val diagnosticsJson: String,
) {
    private val diagnostics: Map<String, String> by lazy {
        runCatching {
            PrinterJson.format.decodeFromString<Map<String, String>>(diagnosticsJson)
        }.getOrDefault(emptyMap())
    }

    val userReportedOutcome: String? get() = diagnostics["user_reported_outcome"]
    val qrReadable: Boolean? get() = diagnostics["qr_readable"]?.toBooleanStrictOrNull()
}

data class PrintJobRecord(
    val id: String,
    val kind: String,
    val state: String,
    /** Decoded on demand so idle history rows do not pay for JSON parsing on each emission. */
    val documentSnapshotJson: String,
    val profileName: String?,
    val attemptCount: Int,
    val lastErrorDetail: String?,
    val createdAt: Long,
    val physicalReady: Boolean,
    val physicalSupportTier: String?,
    val attempts: List<PrintAttemptRecord>,
) {
    private val document: LabelDocument? by lazy {
        runCatching {
            PrinterJson.format.decodeFromString<LabelDocument>(documentSnapshotJson)
        }.getOrNull()
    }

    val humanCode: String get() = document?.humanCode.orEmpty()

    /** The item or place the label was made for, taken from the job's document snapshot. */
    val labelName: String? get() = document?.name?.takeIf(String::isNotBlank)
}

data class PrinterBindingRecord(
    val id: String,
    val profileId: String?,
    val transport: String,
    val deviceAddress: String,
    val displayName: String?,
    val associationId: Int?,
    val bondState: Int,
    val inspectionStatus: String,
    val candidateModels: List<PrinterModel>,
    val serviceCount: Int?,
    val fingerprint: String?,
    val lastError: String?,
    val lastSeenAt: Long?,
)

data class PrintingSnapshot(
    val catalogueRevision: String,
    val catalogueModels: List<PrinterModel>,
    val catalogueMediaPresets: List<PrinterMediaPreset>,
    val profiles: List<PrinterProfileRecord>,
    val bindings: List<PrinterBindingRecord>,
    val jobs: List<PrintJobRecord>,
) {
    val defaultProfile: PrinterProfileRecord?
        get() = profiles.firstOrNull(PrinterProfileRecord::isDefault)
}
