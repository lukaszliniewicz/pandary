package io.github.lukaszliniewicz.pandary.ui

import androidx.compose.ui.unit.dp
import io.github.lukaszliniewicz.pandary.ui.components.WindowLayout
import io.github.lukaszliniewicz.pandary.ui.components.windowLayout
import org.junit.Assert.assertEquals
import org.junit.Test

class WindowLayoutTest {
    @Test
    fun `a phone keeps its layout however it is held`() {
        val phone = WindowLayout(sideNavigation = false, twoPanes = false)
        assertEquals(phone, windowLayout(411.dp, 914.dp))
        assertEquals(phone, windowLayout(914.dp, 411.dp))
    }

    @Test
    fun `a tablet gets a side bar upright and two panes on its side`() {
        assertEquals(
            WindowLayout(sideNavigation = true, twoPanes = false),
            windowLayout(800.dp, 1280.dp),
        )
        assertEquals(
            WindowLayout(sideNavigation = true, twoPanes = true),
            windowLayout(1280.dp, 800.dp),
        )
    }

    @Test
    fun `half a tablet's screen is treated as a phone`() {
        assertEquals(
            WindowLayout(sideNavigation = false, twoPanes = false),
            windowLayout(560.dp, 800.dp),
        )
    }
}
