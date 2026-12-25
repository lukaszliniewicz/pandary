package io.github.lukaszliniewicz.pandary.sync

import org.junit.Assert.assertEquals
import org.junit.Assert.assertSame
import org.junit.Test

class LocalSyncErrorTest {
    @Test
    fun authenticatedPrinterSettingsRecordTheLatestLocalError() {
        val signedIn = PrinterServerState(authenticated = true, status = "connected")

        val failed = signedIn.withLocalSyncError("Label template broken r2 was skipped")

        assertEquals("Label template broken r2 was skipped", failed.lastError)
        assertEquals("connected", failed.status)
        assertSame(failed, failed.withLocalSyncError("Label template broken r2 was skipped"))
    }

    @Test
    fun signedOutStateIsNotTurnedIntoASyncError() {
        val signedOut = PrinterServerState(status = "disconnected")

        assertSame(signedOut, signedOut.withLocalSyncError("Label template broken r2 was skipped"))
    }
}
