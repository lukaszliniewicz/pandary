package io.github.lukaszliniewicz.pandary.domain

import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class ContainmentGraphTest {
    @Test
    fun aDeeperDescendantIsFoundThroughEveryCachedLink() {
        val parents = mapOf("deep" to "middle", "middle" to "box")

        assertTrue(isDescendantIn("deep", "box") { parents[it] })
        assertFalse(isDescendantIn("box", "deep") { parents[it] })
        assertFalse(isDescendantIn("deep", "box") { null })
        assertFalse(isDescendantIn("deep", "somewhere-else") { parents[it] })
    }

    @Test
    fun aCachedCycleCannotLoopForever() {
        val parents = mapOf("a" to "b", "b" to "a")

        assertFalse(isDescendantIn("a", "unrelated") { parents[it] })
        assertTrue(isDescendantIn("a", "b") { parents[it] })
    }
}
