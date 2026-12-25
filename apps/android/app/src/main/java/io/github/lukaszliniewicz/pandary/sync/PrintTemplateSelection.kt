package io.github.lukaszliniewicz.pandary.sync

import io.github.lukaszliniewicz.pandary.data.local.PrinterProfileEntity

/** The exact label-template revision a printer profile pins. */
internal data class PrintTemplateSelection(val stableKey: String, val revision: Int)

internal const val PRINTING_POLICY_TEMPLATE_KEY = "printing_policy_template_key"
internal const val PRINTING_POLICY_TEMPLATE_REVISION = "printing_policy_template_revision"
internal const val PRINTING_POLICY_COPIES_KEY = "printing_policy_copies"

/** Parses the policy values retained from the last successful printing sync. */
internal fun storedPrintTemplateSelection(
    stableKey: String?,
    revision: String?,
): PrintTemplateSelection? {
    val key = stableKey?.trim()?.takeIf(String::isNotEmpty) ?: return null
    val parsedRevision = revision?.trim()?.toIntOrNull()?.takeIf { it >= 1 } ?: return null
    return PrintTemplateSelection(key, parsedRevision)
}

/** The standard template revision an earlier build invented; the server never had it. */
private const val LEGACY_INVENTED_TEMPLATE_REVISION = 2
private const val STANDARD_PRINT_TEMPLATE_KEY = "standard"

internal fun PrinterProfileEntity.pinnedTemplate() =
    PrintTemplateSelection(defaultTemplateKey, defaultTemplateRevision)

/** True for the `standard` revision an earlier build invented, which the server never had. */
internal fun PrintTemplateSelection.isLegacyInvented() =
    stableKey == STANDARD_PRINT_TEMPLATE_KEY && revision == LEGACY_INVENTED_TEMPLATE_REVISION

/**
 * Heals only what is broken. A profile's own pin is never overwritten while it is valid:
 * a pin counts as valid when it is in the active template list, or, when that list is
 * unknown, when it matches the remote profile. A remote pin wins over a different local
 * pin unless the local one is the invented legacy revision. The workspace policy covers
 * new profiles and profiles whose pin is the legacy revision or has no counterpart on the
 * server; the remote profile and the active catalogue cover servers that predate the policy
 * fields.
 */
internal fun resolvePrintTemplateSelection(
    profile: PrinterProfileEntity,
    policy: PrintTemplateSelection?,
    remoteProfile: PrintTemplateSelection?,
    activeTemplates: List<PrintTemplateSelection>,
): PrintTemplateSelection {
    val local = profile.pinnedTemplate()
    val listKnown = activeTemplates.isNotEmpty()
    val usableRemote = remoteProfile?.takeIf { !listKnown || it in activeTemplates }
    if (usableRemote != null && usableRemote != local && !local.isLegacyInvented()) {
        return usableRemote
    }
    val localValid = if (listKnown) local in activeTemplates else local == remoteProfile
    if (localValid) return local
    policy?.let { return it }
    usableRemote?.let { return it }
    activeTemplates.firstOrNull { it.stableKey == local.stableKey }?.let { return it }
    activeTemplates.firstOrNull()?.let { return it }
    return local
}

/**
 * Converges a locally pinned profile onto a revision the server actually has.
 * Other profile fields, including its pending sync state, stay untouched.
 */
internal fun PrinterProfileEntity.healedForTemplate(
    policy: PrintTemplateSelection?,
    remoteProfile: PrintTemplateSelection?,
    activeTemplates: List<PrintTemplateSelection>,
    now: Long,
): PrinterProfileEntity {
    val selection = resolvePrintTemplateSelection(this, policy, remoteProfile, activeTemplates)
    if (selection.stableKey == defaultTemplateKey &&
        selection.revision == defaultTemplateRevision
    ) {
        return this
    }
    return copy(
        defaultTemplateKey = selection.stableKey,
        defaultTemplateRevision = selection.revision,
        version = version + 1,
        updatedAt = now,
    )
}
