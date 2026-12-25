package io.github.lukaszliniewicz.pandary.media

import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class QrDeliveryThrottleTest {
    private var now = 10_000L
    private val throttle = QrDeliveryThrottle(clock = { now })

    @Test
    fun sameTextIsHeldBackForTheInterval() {
        assertTrue(throttle.shouldDeliver("P1:A"))
        now += 1_499
        assertFalse(throttle.shouldDeliver("P1:A"))
        now += 1
        assertTrue(throttle.shouldDeliver("P1:A"))
    }

    @Test
    fun differentTextsAreIndependent() {
        assertTrue(throttle.shouldDeliver("P1:A"))
        assertTrue(throttle.shouldDeliver("P1:B"))
        assertFalse(throttle.shouldDeliver("P1:A"))
        assertFalse(throttle.shouldDeliver("P1:B"))
    }

    @Test
    fun clockGoingBackwardsDoesNotSuppressForever() {
        assertTrue(throttle.shouldDeliver("P1:A"))
        now -= 5_000
        assertTrue(throttle.shouldDeliver("P1:A"))
    }
}
