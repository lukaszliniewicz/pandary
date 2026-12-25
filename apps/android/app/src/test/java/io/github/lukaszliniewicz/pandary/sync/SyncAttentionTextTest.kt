package io.github.lukaszliniewicz.pandary.sync

import org.junit.Assert.assertEquals
import org.junit.Test

class SyncAttentionTextTest {
    @Test
    fun saysHowManyChangesWereRefusedAndHowManyWaitForADecision() {
        assertEquals("1 change could not be saved on the server", syncAttentionText(1, 0))
        assertEquals("2 changes need your decision", syncAttentionText(0, 2))
        assertEquals(
            "3 changes could not be saved on the server, 1 change needs your decision",
            syncAttentionText(3, 1),
        )
    }
}
