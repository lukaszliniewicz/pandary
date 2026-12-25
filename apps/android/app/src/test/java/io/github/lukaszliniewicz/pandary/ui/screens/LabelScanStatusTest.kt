package io.github.lukaszliniewicz.pandary.ui.screens

import io.github.lukaszliniewicz.pandary.domain.LabelScanResult
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class LabelScanStatusTest {
    @Test
    fun recordsAndProblemsStayOnScreenWhilePlacesAreHandledByTheCaller() {
        assertEquals(
            LabelScanStatus.Record("node", "Kettle"),
            LabelScanResult.Record("node", "Kettle").toScanStatus(),
        )
        assertEquals(
            LabelScanStatus.Problem("Not synced yet"),
            LabelScanResult.NotOnPhone("Not synced yet").toScanStatus(),
        )
        assertEquals(
            LabelScanStatus.Problem("Not a Pandary label"),
            LabelScanResult.NotPandary("Not a Pandary label").toScanStatus(),
        )
    }

    @Test
    fun anotherLabelIsReadOnlyWhileWaitingOrAfterAProblem() {
        assertTrue(LabelScanStatus.Waiting.acceptsNewCode())
        assertTrue(LabelScanStatus.Problem("Try again").acceptsNewCode())
        assertFalse(LabelScanStatus.Checking.acceptsNewCode())
        assertFalse(LabelScanStatus.Record("node", "Kettle").acceptsNewCode())
    }
}
