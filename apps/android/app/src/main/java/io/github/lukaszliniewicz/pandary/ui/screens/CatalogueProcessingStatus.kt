package io.github.lukaszliniewicz.pandary.ui.screens

import androidx.compose.runtime.getValue
import androidx.compose.runtime.setValue
import io.github.lukaszliniewicz.pandary.domain.CatalogueEntry
import io.github.lukaszliniewicz.pandary.domain.CatalogueEntrySource
import io.github.lukaszliniewicz.pandary.domain.CatalogueProcessingSummary
import io.github.lukaszliniewicz.pandary.domain.NodeReclassificationRecord
import io.github.lukaszliniewicz.pandary.domain.ProcessingRunRecord
import io.github.lukaszliniewicz.pandary.domain.RecordState
import io.github.lukaszliniewicz.pandary.domain.SyncState
import io.github.lukaszliniewicz.pandary.text.Translations
import io.github.lukaszliniewicz.pandary.text.t
import io.github.lukaszliniewicz.pandary.ui.components.StatusTone

internal fun reclassificationStatusCopy(
    entry: CatalogueEntry,
    cachedOnDevice: Boolean,
    correction: NodeReclassificationRecord?,
    pendingOperation: SyncState?,
): String = when {
    pendingOperation != null -> when (pendingOperation) {
        SyncState.Pending, SyncState.Retrying ->
            t("Your request is saved on this phone and not yet sent.")

        SyncState.Syncing -> t("Sending your request to Pandary.")

        SyncState.Conflict ->
            t("Pandary could not take this request. Open Queue for what to do next.")

        SyncState.Failed ->
            t("This phone could not send the request. Open Queue to try again.")

        SyncState.Synced, SyncState.Superseded ->
            t("Pandary has the request. Refresh to see how it is going.")
    }

    correction != null -> when (correction.state) {
        "generating" -> t("Pandary is working on a new answer. The item is unchanged.")

        "proposed" -> t("A new answer is ready. Compare and decide in Review on the web.")

        "accepted" -> t("The new answer was accepted. Refresh to see it.")

        "rejected" -> t("The new answer was rejected. The item was not changed.")

        "stale" -> t("The item changed before this could be decided. Ask again.")

        "failed" -> correction.failureDetail?.takeIf(String::isNotBlank)
            ?: t("Pandary could not prepare a new answer.")

        else -> t(
            "Pandary reports {state}.",
            "state" to reclassificationStateLabel(correction.state).lowercase(Translations.locale),
        )
    }

    !cachedOnDevice || entry.source != CatalogueEntrySource.Canonical ->
        t("Asking again needs the item and its photo on this phone.")

    entry.isArchived || entry.isDeleted -> t("Archived or deleted items can't be asked again.")

    entry.state != RecordState.Ready ->
        t("Confirm or review the first answer before asking again.")

    entry.evidenceImages.isEmpty() ->
        t("No photo is stored for this item yet. Refresh and try again.")

    else -> t("Pick a photo and add a note if you like. Pandary prepares a new answer to review.")
}

internal fun reclassificationStateLabel(state: String): String = when (state.trim().lowercase()) {
    "generating" -> t("Working")

    "proposed" -> t("Ready for web review")

    "accepted" -> t("Accepted")

    "rejected" -> t("Rejected")

    "stale" -> t("Out of date")

    "failed" -> t("Failed")

    else -> state.trim().ifBlank { t("Unknown state") }.replace('_', ' ')
        .replaceFirstChar { character -> character.titlecase() }
}

internal fun processingStatusCopy(
    entry: CatalogueEntry,
    cachedOnDevice: Boolean,
    run: ProcessingRunRecord?,
    summary: CatalogueProcessingSummary?,
    pendingOperation: SyncState?,
    pendingRetry: SyncState?,
): String = when {
    pendingOperation != null -> when (pendingOperation) {
        SyncState.Conflict ->
            t("Pandary needs a fresh copy of this item first. Open Queue for what to do.")

        SyncState.Failed ->
            t("This phone could not send the request. Open Queue to try again.")

        SyncState.Syncing -> t("Sending the request to Pandary. This only queues it.")

        SyncState.Pending, SyncState.Retrying ->
            t("Your request is saved on this phone and not yet sent.")

        SyncState.Synced, SyncState.Superseded ->
            t("Pandary has the request. Refresh to see how it is going.")
    }

    pendingRetry != null -> when (pendingRetry) {
        SyncState.Conflict -> t("Pandary changed this run. Refresh, then check Queue.")

        SyncState.Failed ->
            t("This phone could not send the retry. The earlier result is unchanged.")

        SyncState.Syncing -> t("Sending the retry to Pandary.")

        SyncState.Pending, SyncState.Retrying ->
            t("The retry is saved on this phone. The earlier result stays until Pandary answers.")

        SyncState.Synced, SyncState.Superseded ->
            t("Pandary has the retry. Refresh to see how it is going.")
    }

    summary == null && entry.source == CatalogueEntrySource.Canonical && cachedOnDevice ->
        t("This copy doesn't say whether Pandary is identifying the item. Refresh it first.")

    summary?.activeRun != null ->
        t(
            "Pandary is identifying this item ({state}).",
            "state" to
                processingRunStateLabel(summary.activeRun.state).lowercase(Translations.locale),
        )

    summary?.hasUnrepresentedActiveRun == true ->
        t("Pandary is identifying this item. Refresh to see how far it has got.")

    cachedOnDevice && entry.source == CatalogueEntrySource.Canonical &&
        !entry.isArchived && !entry.isDeleted &&
        entry.state in setOf(RecordState.Ready, RecordState.NeedsReview) &&
        entry.processingObservationIds.isNotEmpty() && entry.canOfferEvidenceProcessing() ->
        t("New photos or notes are ready to identify. You can add a hint.")

    summary?.latestRun != null && summary.latestRun.retryAllowed ->
        t("Identification stopped in a way that can be retried. Refresh before trying again.")

    summary?.latestRun?.state == "succeeded" ->
        t("Pandary has identified this item. Check the details below.")

    summary?.latestRun != null ->
        t(
            "Pandary reports {state} for this item.",
            "state" to
                processingRunStateLabel(summary.latestRun.state).lowercase(Translations.locale),
        )

    run != null -> when {
        run.isActive -> t(
            "Pandary reports {state}. It is not finished yet.",
            "state" to processingRunStateLabel(run.state).lowercase(Translations.locale),
        )

        run.isRetryEligible -> run.failureDetail?.takeIf(String::isNotBlank)
            ?: t("Identification stopped in a way that can be retried.")

        run.state == "succeeded" -> t("Pandary has identified this item.")

        else -> run.failureDetail?.takeIf(String::isNotBlank)
            ?: t(
                "Pandary reports {state}.",
                "state" to processingRunStateLabel(run.state).lowercase(Translations.locale),
            )
    }

    !cachedOnDevice || entry.source != CatalogueEntrySource.Canonical ->
        t("Identifying needs the item and its photo on this phone.")

    entry.isArchived || entry.isDeleted ->
        t("Archived or deleted items can't be identified from this phone.")

    entry.state !in
        setOf(RecordState.Captured, RecordState.Ready, RecordState.NeedsReview) ->
        t("This item can't be identified right now.")

    entry.processingObservationIds.isEmpty() ->
        t("No photo or note on this phone is ready to identify. Add one or refresh.")

    else -> t("Pick what Pandary should use, and add a hint if you like.")
}

private val FRESH_PROCESS_TERMINAL_STATES = setOf("cancelled", "canceled", "noop", "no_op")

internal fun CatalogueEntry.canOfferEvidenceProcessing(): Boolean {
    val summary = processingSummary ?: return false
    if (summary.canOfferFreshProcess()) return true
    val latest = summary.latestRun ?: return false
    return state in setOf(RecordState.Ready, RecordState.NeedsReview) &&
        summary.activeRun == null && !summary.hasUnrepresentedActiveRun &&
        latest.state in setOf("succeeded", "failed") &&
        processingObservationIds.any { it != latest.observationId }
}

internal fun CatalogueProcessingSummary?.canOfferFreshProcess(): Boolean =
    this != null && activeRun == null && !hasUnrepresentedActiveRun && when (latestRun?.state) {
        null -> true
        in FRESH_PROCESS_TERMINAL_STATES -> true
        else -> false
    }

internal fun CatalogueProcessingSummary?.retryRunId(): String? =
    this?.latestRun?.takeIf { it.retryAllowed }?.id

internal fun processingRunStateLabel(state: String): String = when (state.trim().lowercase()) {
    "pending" -> t("Queued")

    "runnable" -> t("Ready to run")

    "running" -> t("Running")

    "retry_wait" -> t("Waiting to retry")

    "succeeded" -> t("Completed")

    "failed_permanent" -> t("Failed")

    "partially_succeeded" -> t("Partially completed")

    else -> state.trim().ifBlank { t("Unknown state") }.replace('_', ' ')
        .replaceFirstChar { character -> character.titlecase() }
}

internal fun processingRunStateTone(run: ProcessingRunRecord): StatusTone = when {
    run.isActive -> StatusTone.Accent
    run.state == "succeeded" -> StatusTone.Positive
    run.isRetryEligible -> StatusTone.Warning
    else -> StatusTone.Neutral
}

internal fun processingDeliveryLabel(state: SyncState): String = when (state) {
    SyncState.Pending -> t("Waiting to send")
    SyncState.Syncing -> t("Sending")
    SyncState.Retrying -> t("Retrying delivery")
    SyncState.Synced -> t("Delivered")
    SyncState.Failed -> t("Delivery failed")
    SyncState.Conflict -> t("Needs refresh")
    SyncState.Superseded -> t("Resolved")
}

internal fun processingDeliveryTone(state: SyncState): StatusTone = when (state) {
    SyncState.Syncing -> StatusTone.Accent
    SyncState.Synced -> StatusTone.Positive
    SyncState.Failed, SyncState.Conflict -> StatusTone.Warning
    else -> StatusTone.Neutral
}
