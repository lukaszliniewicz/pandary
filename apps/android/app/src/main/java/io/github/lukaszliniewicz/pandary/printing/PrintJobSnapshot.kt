package io.github.lukaszliniewicz.pandary.printing

import io.github.lukaszliniewicz.pandary.data.local.PrintJobEntity
import io.github.lukaszliniewicz.pandary.data.local.PrinterProfileEntity
import io.github.lukaszliniewicz.pandary.domain.SyncState
import java.security.MessageDigest
import kotlinx.serialization.decodeFromString
import kotlinx.serialization.encodeToString
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put

internal const val MIN_PRINT_COPIES = 1
internal const val MAX_PRINT_COPIES = 100

/**
 * Resolves copies for a phone-created job. A count chosen by the user wins;
 * otherwise the synced printing policy applies, coerced to the driver range.
 */
internal fun resolveLocalPrintCopies(requested: Int?, policyValue: String?): Int {
    val policyCopies = policyValue
        ?.trim()
        ?.toIntOrNull()
        ?.coerceIn(MIN_PRINT_COPIES, MAX_PRINT_COPIES)
        ?: MIN_PRINT_COPIES
    return (requested ?: policyCopies).coerceIn(MIN_PRINT_COPIES, MAX_PRINT_COPIES)
}

/** Freezes the label content together with the profile, stock and template it will print on. */
@Suppress("LongParameterList")
internal fun composePrintJob(
    workspaceId: String,
    id: String,
    clientOperationId: String,
    labelId: String?,
    profile: PrinterProfileEntity,
    driverKey: String,
    media: PrinterMediaPreset,
    template: LabelTemplateSpecification,
    document: LabelDocument,
    kind: String,
    now: Long,
    copies: Int = MIN_PRINT_COPIES,
): PrintJobEntity {
    val documentJson = PrinterJson.format.encodeToString(document)
    val templateJson = PrinterJson.format.encodeToString(template)
    val mediaJson = PrinterJson.format.encodeToString(media)
    val profileJson = buildJsonObject {
        put("id", profile.id)
        put("version", profile.version)
        put("catalog_revision", profile.catalogRevision)
        put("catalog_model_key", profile.catalogModelKey)
        put("driver_key", driverKey)
        put("simulation_only", profile.simulationOnly)
    }.toString()
    return PrintJobEntity(
        id = id,
        workspaceId = workspaceId,
        serverId = null,
        labelId = labelId,
        printerProfileId = profile.id,
        clientOperationId = clientOperationId,
        kind = kind,
        copies = copies.coerceIn(MIN_PRINT_COPIES, MAX_PRINT_COPIES),
        state = "queued",
        documentSnapshotJson = documentJson,
        templateSnapshotJson = templateJson,
        mediaSnapshotJson = mediaJson,
        profileSnapshotJson = profileJson,
        contentSha256 = sha256Hex(documentJson + templateJson + mediaJson + profileJson),
        attemptCount = 0,
        leaseToken = null,
        leaseExpiresAt = null,
        printedAt = null,
        lastErrorCode = null,
        lastErrorDetail = null,
        syncState = SyncState.Pending.name,
        createdAt = now,
        updatedAt = now,
    )
}

/**
 * A fresh queued job for the label of a finished one. The content (code, name, place) comes
 * from the old document; the profile, stock and template are the current ones, exactly as for
 * a new job.
 */
@Suppress("LongParameterList")
internal fun composeReprintJob(
    previous: PrintJobEntity,
    newId: String,
    newClientOperationId: String,
    profile: PrinterProfileEntity,
    driverKey: String,
    media: PrinterMediaPreset,
    template: LabelTemplateSpecification,
    now: Long,
    copies: Int = previous.copies,
): PrintJobEntity = composePrintJob(
    workspaceId = previous.workspaceId,
    id = newId,
    clientOperationId = newClientOperationId,
    labelId = previous.labelId,
    profile = profile,
    driverKey = driverKey,
    media = media,
    template = template,
    document = PrinterJson.format.decodeFromString<LabelDocument>(previous.documentSnapshotJson),
    kind = previous.kind,
    now = now,
    copies = copies,
)

internal fun sha256Hex(value: String): String = MessageDigest.getInstance("SHA-256")
    .digest(value.encodeToByteArray())
    .joinToString(separator = "") { "%02x".format(it) }
