package io.github.lukaszliniewicz.pandary.printing

import io.github.lukaszliniewicz.pandary.printing.driver.BluetoothDisabledException
import io.github.lukaszliniewicz.pandary.printing.driver.PrinterExecutionException
import io.github.lukaszliniewicz.pandary.text.t
import java.io.IOException
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.TimeoutCancellationException
import kotlinx.coroutines.currentCoroutineContext
import kotlinx.coroutines.isActive
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock

/** How an unattended label print ended. The job is always left in the queue on a failure. */
sealed interface AutoPrintOutcome {
    data class Printed(val printerName: String) : AutoPrintOutcome

    data class NeedsAttention(val jobId: String, val reason: Reason, val message: String) :
        AutoPrintOutcome

    enum class Reason {
        NoPrinterSetUp,
        BluetoothOff,
        PermissionMissing,
        PrinterUnavailable,
        Failed,
        OutcomeUnknown,

        /** Another print of this job is running or was interrupted; check the queue. */
        InProgress,
    }
}

internal data class AutoPrintJob(
    val id: String,
    val state: String,
    val serverId: String?,
    val profileId: String?,
)

/** A printer profile as seen from this phone; [ready] means active, bound and inspected. */
internal data class AutoPrintProfile(val id: String, val printerName: String, val ready: Boolean)

internal interface AutoPrintBackend {
    suspend fun job(jobId: String): AutoPrintJob?

    suspend fun lastUsedProfile(): AutoPrintProfile?

    suspend fun defaultProfile(): AutoPrintProfile?

    suspend fun profile(profileId: String): AutoPrintProfile?

    /** Re-snapshots a not-yet-printed job against another profile. */
    suspend fun assignProfile(jobId: String, profileId: String)

    /** The ordinary guarded physical print; throws on any failure. */
    suspend fun print(jobId: String)

    /** Moves a no-byte interrupted attempt back to needs_attention so it can be retried. */
    suspend fun settleInterrupted(jobId: String, detail: String)
}

/** The last printer that worked, else the default, and only if it can print on this phone now. */
internal fun chooseAutoPrintProfile(
    lastUsed: AutoPrintProfile?,
    default: AutoPrintProfile?,
): AutoPrintProfile? = listOfNotNull(lastUsed, default).firstOrNull(AutoPrintProfile::ready)

internal class AutoLabelPrinter(private val backend: AutoPrintBackend) {
    private val mutex = Mutex()

    @Suppress("TooGenericExceptionCaught")
    suspend fun printLabelJobNow(jobId: String): AutoPrintOutcome = mutex.withLock {
        val job = backend.job(jobId)
            ?: return attention(jobId, AutoPrintOutcome.Reason.Failed, MISSING_JOB)
        when (job.state) {
            "printed" -> return AutoPrintOutcome.Printed(
                job.profileId?.let { backend.profile(it)?.printerName } ?: t("your printer"),
            )

            "outcome_unknown" -> return attention(
                jobId,
                AutoPrintOutcome.Reason.OutcomeUnknown,
                OUTCOME_UNKNOWN,
            )

            "connecting", "sending", "awaiting_completion", "claimed" -> return attention(
                jobId,
                AutoPrintOutcome.Reason.InProgress,
                IN_PROGRESS,
            )

            "queued", "waiting_for_printer", "needs_attention" -> Unit

            else -> return attention(jobId, AutoPrintOutcome.Reason.Failed, NOT_PRINTABLE)
        }
        if (job.serverId != null) {
            return attention(jobId, AutoPrintOutcome.Reason.Failed, SERVER_JOB)
        }
        val profile = chooseAutoPrintProfile(backend.lastUsedProfile(), backend.defaultProfile())
            ?: return attention(jobId, AutoPrintOutcome.Reason.NoPrinterSetUp, NO_PRINTER)
        try {
            if (job.profileId != profile.id) backend.assignProfile(jobId, profile.id)
            backend.print(jobId)
            AutoPrintOutcome.Printed(profile.printerName)
        } catch (error: TimeoutCancellationException) {
            if (!currentCoroutineContext().isActive) throw error
            // A connection timeout surfaces as a cancellation; the caller is still alive.
            backend.settleInterrupted(jobId, UNREACHABLE)
            attention(jobId, AutoPrintOutcome.Reason.PrinterUnavailable, UNREACHABLE)
        } catch (error: CancellationException) {
            throw error
        } catch (error: Exception) {
            val (reason, message) = mapAutoPrintFailure(error)
            attention(jobId, reason, message)
        }
    }

    private fun attention(jobId: String, reason: AutoPrintOutcome.Reason, message: String) =
        AutoPrintOutcome.NeedsAttention(jobId, reason, message)

    companion object {
        val MISSING_JOB: String
            get() = t("This label is no longer in the print queue.")

        val NOT_PRINTABLE: String
            get() = t("This label cannot be printed from its current state. Check the queue.")

        val SERVER_JOB: String
            get() = t("This label is waiting in the server's print queue.")

        val IN_PROGRESS: String
            get() = t(
                "This label is being printed, or a print was interrupted. Check the queue.",
            )

        val OUTCOME_UNKNOWN: String
            get() = t(
                "This label may already have printed. Check the printer before printing it again.",
            )

        val NO_PRINTER: String
            get() = t(
                "No printer is ready on this phone. Set one up under Setup, Printers & labels.",
            )

        val UNREACHABLE: String
            get() = t("Could not reach the printer. Check that it is on and close by.")

        val BLUETOOTH_OFF: String
            get() = t("Turn on Bluetooth to print this label.")

        val PERMISSION: String
            get() = t("Allow Nearby devices for Pandary to print labels.")

        val SETUP_INCOMPLETE: String
            get() = t("The printer is not ready yet. Check it under Setup, Printers & labels.")

        val GENERIC: String
            get() = t("The label could not be printed. It stays queued.")
        private const val MAX_MESSAGE_LENGTH = 160
        private const val MAX_CAUSE_DEPTH = 16

        /** Short, user-facing reasons for what the guarded print path can throw. */
        internal fun mapFailure(error: Throwable): Pair<AutoPrintOutcome.Reason, String> {
            val chain = generateSequence(error) { it.cause }.take(MAX_CAUSE_DEPTH).toList()
            return when {
                chain.any { it is SecurityException } ->
                    AutoPrintOutcome.Reason.PermissionMissing to PERMISSION

                chain.any { it is BluetoothDisabledException } ->
                    AutoPrintOutcome.Reason.BluetoothOff to BLUETOOTH_OFF

                chain.any {
                    (it as? PrinterExecutionException)?.let { e -> e.bytesSent > 0 } == true
                } ->
                    AutoPrintOutcome.Reason.OutcomeUnknown to
                        t("Part of this label may have printed. Check the printer first.")

                chain.any { it is TimeoutCancellationException || it is IOException } ->
                    AutoPrintOutcome.Reason.PrinterUnavailable to UNREACHABLE

                error is IllegalArgumentException ->
                    AutoPrintOutcome.Reason.NoPrinterSetUp to SETUP_INCOMPLETE

                else ->
                    AutoPrintOutcome.Reason.Failed to
                        (
                            error.message
                                ?.trim()
                                ?.takeIf { it.isNotEmpty() && it.length <= MAX_MESSAGE_LENGTH }
                                ?: GENERIC
                            )
            }
        }
    }
}

internal fun mapAutoPrintFailure(error: Throwable) = AutoLabelPrinter.mapFailure(error)
