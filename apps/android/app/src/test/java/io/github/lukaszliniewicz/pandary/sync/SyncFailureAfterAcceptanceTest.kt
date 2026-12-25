package io.github.lukaszliniewicz.pandary.sync

import java.io.IOException
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.runBlocking
import org.junit.Assert.assertNull
import org.junit.Assert.assertSame
import org.junit.Assert.assertThrows
import org.junit.Test

class SyncFailureAfterAcceptanceTest {
    @Test
    fun aFailedSyncIsReturnedSoTheAcceptedSignInStands() = runBlocking {
        val offline = IOException("offline")

        assertSame(offline, syncFailureAfterAcceptance { throw offline })
        assertNull(syncFailureAfterAcceptance {})
    }

    @Test
    fun cancellationIsNotReportedAsASyncFailure() {
        assertThrows(CancellationException::class.java) {
            runBlocking { syncFailureAfterAcceptance { throw CancellationException("closed") } }
        }
    }
}
