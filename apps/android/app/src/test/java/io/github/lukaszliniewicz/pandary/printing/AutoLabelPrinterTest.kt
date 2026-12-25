package io.github.lukaszliniewicz.pandary.printing

import io.github.lukaszliniewicz.pandary.printing.AutoPrintOutcome.Reason
import io.github.lukaszliniewicz.pandary.printing.driver.BluetoothDisabledException
import io.github.lukaszliniewicz.pandary.printing.driver.PrinterExecutionException
import java.io.IOException
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.TimeoutCancellationException
import kotlinx.coroutines.async
import kotlinx.coroutines.awaitCancellation
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.withTimeout
import kotlinx.coroutines.yield
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class AutoLabelPrinterTest {
    private val last = AutoPrintProfile("last", "Niimbot D110", ready = true)
    private val default = AutoPrintProfile("default", "PD01", ready = true)

    @Test
    fun lastUsedProfileBeatsTheDefaultWhenItIsReady() {
        assertEquals(last, chooseAutoPrintProfile(last, default))
    }

    @Test
    fun defaultIsUsedWhenTheLastUsedProfileIsGoneOrNotBound() {
        assertEquals(default, chooseAutoPrintProfile(null, default))
        assertEquals(default, chooseAutoPrintProfile(last.copy(ready = false), default))
    }

    @Test
    fun noReadyProfileMeansNoChoice() {
        assertNull(chooseAutoPrintProfile(null, null))
        assertNull(chooseAutoPrintProfile(last.copy(ready = false), default.copy(ready = false)))
    }

    @Test
    fun printsWithTheLastUsedProfileAndReassignsTheJob() {
        val backend = FakeBackend(job = job("queued", profile = "default"))

        val outcome = print(backend)

        assertEquals(AutoPrintOutcome.Printed("Niimbot D110"), outcome)
        assertEquals(listOf("assign:last", "print"), backend.calls)
    }

    @Test
    fun doesNotReassignWhenTheJobAlreadyUsesTheChosenProfile() {
        val backend = FakeBackend(job = job("queued", profile = "last"))

        print(backend)

        assertEquals(listOf("print"), backend.calls)
    }

    @Test
    fun fallsBackToTheDefaultProfile() {
        val backend = FakeBackend(job = job("waiting_for_printer", profile = null), last = null)

        val outcome = print(backend)

        assertEquals(AutoPrintOutcome.Printed("PD01"), outcome)
        assertEquals(listOf("assign:default", "print"), backend.calls)
    }

    @Test
    fun noPrinterLeavesTheJobUntouched() {
        val backend =
            FakeBackend(job = job("waiting_for_printer", null), last = null, default = null)

        val outcome = print(backend) as AutoPrintOutcome.NeedsAttention

        assertEquals(Reason.NoPrinterSetUp, outcome.reason)
        assertEquals(emptyList<String>(), backend.calls)
    }

    @Test
    fun neverPrintsTwice() {
        listOf(
            "printed",
            "outcome_unknown",
            "connecting",
            "sending",
            "awaiting_completion",
            "claimed",
        )
            .forEach { state ->
                val backend = FakeBackend(job = job(state, "last"))

                print(backend)

                assertEquals("state $state", emptyList<String>(), backend.calls)
            }
        assertEquals(
            AutoPrintOutcome.Printed("Niimbot D110"),
            print(FakeBackend(job = job("printed", "last"))),
        )
        assertEquals(
            Reason.OutcomeUnknown,
            (
                print(
                    FakeBackend(job = job("outcome_unknown", "last")),
                ) as AutoPrintOutcome.NeedsAttention
                ).reason,
        )
        assertEquals(
            Reason.InProgress,
            (
                print(
                    FakeBackend(job = job("connecting", "last")),
                ) as AutoPrintOutcome.NeedsAttention
                ).reason,
        )
    }

    @Test
    fun jobsOwnedByTheServerQueueAreNotPrinted() {
        val backend = FakeBackend(job = job("queued", "last", serverId = "srv"))

        assertTrue(print(backend) is AutoPrintOutcome.NeedsAttention)
        assertEquals(emptyList<String>(), backend.calls)
    }

    @Test
    fun missingJobFails() {
        val outcome = print(FakeBackend(job = null)) as AutoPrintOutcome.NeedsAttention

        assertEquals(Reason.Failed, outcome.reason)
    }

    @Test
    fun overlappingCallsPrintOnce() {
        val backend = FakeBackend(job = job("queued", "last"), printBecomesPrinted = true)
        val printer = AutoLabelPrinter(backend)

        val outcomes = runBlocking {
            listOf(
                async { printer.printLabelJobNow("job") },
                async { printer.printLabelJobNow("job") },
            ).map { it.await() }
        }

        assertEquals(1, backend.calls.count { it == "print" })
        assertTrue(outcomes.all { it is AutoPrintOutcome.Printed })
    }

    @Test
    fun connectionTimeoutBecomesUnavailableAndIsSettledForRetry() {
        val timeout = runBlocking {
            try {
                withTimeout(1) { awaitCancellation() }
                error("unreachable")
            } catch (error: TimeoutCancellationException) {
                error
            }
        }
        val backend = FakeBackend(job = job("queued", "last"), printError = timeout)

        val outcome = print(backend) as AutoPrintOutcome.NeedsAttention

        assertEquals(Reason.PrinterUnavailable, outcome.reason)
        assertEquals(listOf("print", "settle"), backend.calls)
    }

    @Test
    fun realCancellationIsRethrown() {
        val backend =
            FakeBackend(job = job("queued", "last"), printError = CancellationException("stop"))

        val thrown = runCatching { print(backend) }.exceptionOrNull()

        assertTrue(thrown is CancellationException)
    }

    @Test
    fun failuresAreMappedToShortReasons() {
        fun reason(error: Throwable) = mapAutoPrintFailure(error).first

        assertEquals(
            Reason.PermissionMissing,
            reason(SecurityException("Nearby devices permission is required.")),
        )
        assertEquals(Reason.BluetoothOff, reason(BluetoothDisabledException()))
        assertEquals(
            Reason.BluetoothOff,
            reason(PrinterExecutionException("x", BluetoothDisabledException(), bytesSent = 0)),
        )
        assertEquals(Reason.PrinterUnavailable, reason(IOException("The printer disconnected.")))
        assertEquals(
            Reason.PrinterUnavailable,
            reason(PrinterExecutionException("failed", IOException("GATT"), bytesSent = 0)),
        )
        assertEquals(
            Reason.OutcomeUnknown,
            reason(
                PrinterExecutionException(
                    "failed",
                    IOException("GATT"),
                    bytesSent = 12,
                    retryable = false,
                ),
            ),
        )
        assertEquals(
            Reason.NoPrinterSetUp,
            reason(IllegalArgumentException("Inspect the paired printer before printing.")),
        )
        assertEquals(Reason.Failed, reason(IllegalStateException("The printer profile changed.")))
        assertEquals(AutoLabelPrinter.GENERIC, mapAutoPrintFailure(RuntimeException()).second)
        assertEquals(
            AutoLabelPrinter.BLUETOOTH_OFF,
            mapAutoPrintFailure(BluetoothDisabledException()).second,
        )
    }

    @Test
    fun printFailureMapsThroughTheOutcome() {
        val backend = FakeBackend(
            job = job("queued", "last"),
            printError = PrinterExecutionException("write", IOException("x"), bytesSent = 0),
        )

        val outcome = print(backend) as AutoPrintOutcome.NeedsAttention

        assertEquals(Reason.PrinterUnavailable, outcome.reason)
        assertEquals("job", outcome.jobId)
        assertEquals(listOf("print"), backend.calls)
    }

    private fun print(backend: FakeBackend) =
        runBlocking { AutoLabelPrinter(backend).printLabelJobNow("job") }

    private fun job(state: String, profile: String?, serverId: String? = null) =
        AutoPrintJob("job", state, serverId, profile)

    private inner class FakeBackend(
        var job: AutoPrintJob?,
        private val last: AutoPrintProfile? = this@AutoLabelPrinterTest.last,
        private val default: AutoPrintProfile? = this@AutoLabelPrinterTest.default,
        private val printError: Throwable? = null,
        private val printBecomesPrinted: Boolean = false,
    ) : AutoPrintBackend {
        val calls = mutableListOf<String>()

        override suspend fun job(jobId: String) = job

        override suspend fun lastUsedProfile() = last

        override suspend fun defaultProfile() = default

        override suspend fun profile(profileId: String) =
            listOfNotNull(last, default).firstOrNull { it.id == profileId }

        override suspend fun assignProfile(jobId: String, profileId: String) {
            calls += "assign:$profileId"
            job = job?.copy(profileId = profileId)
        }

        override suspend fun print(jobId: String) {
            calls += "print"
            yield()
            printError?.let { throw it }
            if (printBecomesPrinted) job = job?.copy(state = "printed")
        }

        override suspend fun settleInterrupted(jobId: String, detail: String) {
            calls += "settle"
        }
    }
}
