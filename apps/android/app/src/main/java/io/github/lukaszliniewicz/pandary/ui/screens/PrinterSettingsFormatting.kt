package io.github.lukaszliniewicz.pandary.ui.screens

import io.github.lukaszliniewicz.pandary.printing.PrintJobRecord
import io.github.lukaszliniewicz.pandary.printing.PrinterBindingRecord
import io.github.lukaszliniewicz.pandary.printing.PrinterMediaPreset
import io.github.lukaszliniewicz.pandary.printing.PrinterProfileRecord
import io.github.lukaszliniewicz.pandary.text.Translations
import io.github.lukaszliniewicz.pandary.text.t
import io.github.lukaszliniewicz.pandary.text.tc
import java.time.Instant
import java.time.ZoneId
import java.time.format.DateTimeFormatter

/** Merges each binding with its profile, then keeps profiles that have no device yet. */
internal fun printerEntries(
    bindings: List<PrinterBindingRecord>,
    profiles: List<PrinterProfileRecord>,
): List<PrinterEntry> {
    val profileById = profiles.associateBy(PrinterProfileRecord::id)
    val pairedProfileIds = bindings.mapNotNull(PrinterBindingRecord::profileId).toSet()
    return buildList {
        bindings.forEach { binding ->
            add(
                PrinterEntry(
                    key = binding.id,
                    profile = binding.profileId?.let(profileById::get),
                    binding = binding,
                ),
            )
        }
        profiles.filter { it.id !in pairedProfileIds }.forEach { profile ->
            add(PrinterEntry(key = "profile-${profile.id}", profile = profile, binding = null))
        }
    }
}

/** A short, human label for the loaded stock, such as "48 × 30 mm roll". */
internal fun mediaSummary(media: PrinterMediaPreset?): String? {
    media ?: return null
    val size = listOfNotNull(media.widthMm, media.heightMm).joinToString(" × ") { millimetres(it) }
    return if (media.mediaType == "continuous") {
        t("{size} mm roll", "size" to size)
    } else {
        t("{size} mm label", "size" to size)
    }
}

private fun millimetres(value: Double): String = if (value % 1.0 == 0.0) {
    value.toInt().toString()
} else {
    String.format(Translations.locale, "%.1f", value)
}

/** The one-line state shown on a printer card and in its settings sheet. */
internal fun printerStateLabel(
    profile: PrinterProfileRecord?,
    binding: PrinterBindingRecord?,
): String = when {
    binding == null && profile == null -> t("No setup")
    binding == null -> t("Not paired")
    binding.inspectionStatus == "inspecting" -> t("Inspecting")
    binding.inspectionStatus == "failed" -> t("Failed")
    profile == null -> t("No settings")
    binding.inspectionStatus != "inspected" -> t("Not inspected")
    profile.simulationOnly -> t("Not ready")
    else -> t("Ready")
}

/** The model, stock and transport line under a printer's name. */
internal fun printerSummaryLine(
    profile: PrinterProfileRecord?,
    binding: PrinterBindingRecord?,
): String {
    val parts = buildList {
        val modelName = profile?.model?.displayName
            ?: binding?.candidateModels?.firstOrNull()?.displayName
        modelName?.let(::add)
        mediaSummary(profile?.media)?.let(::add)
        if (profile == null && binding != null) {
            add(transportLabel(binding.transport))
        }
    }
    return parts.joinToString(" · ").ifBlank { t("No details yet") }
}

/** "Tested model" replaces the old shouted support banner. */
internal fun supportLabel(androidSupport: String): String = when (androidSupport) {
    "verified" -> t("Tested model")
    "experimental" -> t("Experimental driver")
    else -> t("Simulation only")
}

/** The title of a recent label: where or what it was for, never the bare job code. */
internal fun labelTitle(job: PrintJobRecord): String {
    val name = job.labelName
        ?.takeIf(String::isNotBlank)
        ?.takeUnless { it == "Unnamed item" }
    return name ?: if (job.kind == "test") t("Test label") else t("Not named yet")
}

private val printingStates = setOf("claimed", "connecting", "sending", "awaiting_completion")

/** A friendly state for a recent label, including how sure the printer was. */
internal fun jobStateLabel(job: PrintJobRecord): String {
    val latestAttempt = job.attempts.maxByOrNull { it.sequence }
    return when (job.state) {
        "printed" -> when {
            latestAttempt?.driverKey == "simulator" -> t("Simulated")
            latestAttempt?.completionConfidence == "assumed" -> t("Sent (unconfirmed)")
            else -> tc("print job", "Printed")
        }

        "queued" -> t("Waiting")

        "waiting_for_printer" -> t("Waiting for printer")

        "needs_attention" -> t("Needs attention")

        "outcome_unknown" -> t("Unconfirmed")

        "cancelled" -> t("Cancelled")

        in printingStates -> t("Printing")

        else -> job.state.replace('_', ' ')
    }
}

/** "assumed" means the bytes went out but the printer never said it printed them. */
internal fun confidenceLabel(value: String): String = when (value) {
    "assumed" -> t("Sent (unconfirmed)")
    "confirmed" -> t("Confirmed")
    "none" -> t("Nothing confirmed")
    else -> value.replace('_', ' ')
}

/** Correct singular and plural, because "1 attempts" reads like a machine wrote it. */
internal fun attemptsLabel(count: Int): String = t(
    "{count, plural, =0 {No attempts} one {# attempt} other {# attempts}}",
    "count" to count,
)

internal fun inspectionStatusLabel(status: String): String = when (status) {
    "not_inspected" -> t("not inspected")
    "inspecting" -> t("inspecting")
    "inspected" -> t("inspected")
    "failed" -> t("failed")
    else -> status.replace('_', ' ')
}

internal fun testStatusLabel(status: String): String = when (status) {
    "untested" -> t("untested")
    "passed" -> t("passed")
    "failed" -> t("failed")
    else -> status.replace('_', ' ')
}

internal fun attemptStateLabel(state: String): String = when (state) {
    "started" -> t("started")
    "remote_start_pending" -> t("remote start pending")
    "connecting" -> t("connecting")
    "sending" -> t("sending")
    "awaiting_completion" -> t("awaiting completion")
    "printed" -> t("printed")
    "failed" -> t("failed")
    "outcome_unknown" -> t("outcome unknown")
    else -> state.replace('_', ' ')
}

internal fun transportLabel(transport: String): String = when (transport) {
    "ble" -> "BLE"
    "bluetooth_classic" -> "Bluetooth Classic"
    else -> transport.replace('_', ' ')
}

internal fun supportStatusLabel(androidSupport: String): String = when (androidSupport) {
    "verified" -> t("verified")
    "experimental" -> t("experimental")
    "implemented" -> t("implemented")
    "catalogued" -> t("catalogued")
    else -> androidSupport.replace('_', ' ')
}

/** A compact local time for a label row: today and yesterday keep their words. */
internal fun formatLabelTime(
    createdAt: Long,
    now: Long = System.currentTimeMillis(),
    zone: ZoneId = ZoneId.systemDefault(),
): String {
    val moment = Instant.ofEpochMilli(createdAt).atZone(zone)
    val today = Instant.ofEpochMilli(now).atZone(zone).toLocalDate()
    val date = moment.toLocalDate()
    val time = moment.format(DateTimeFormatter.ofPattern("HH:mm", Translations.locale))
    return when {
        date == today -> t("Today, {time}", "time" to time)

        date == today.minusDays(1) -> t("Yesterday, {time}", "time" to time)

        date.year == today.year ->
            moment.format(DateTimeFormatter.ofPattern("d MMM, HH:mm", Translations.locale))

        else -> moment.format(DateTimeFormatter.ofPattern("d MMM yyyy", Translations.locale))
    }
}
