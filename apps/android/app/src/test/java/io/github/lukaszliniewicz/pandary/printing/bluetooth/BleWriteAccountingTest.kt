package io.github.lukaszliniewicz.pandary.printing.bluetooth

import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.TimeoutCancellationException
import kotlinx.coroutines.runBlocking
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

class BleWriteAccountingTest {
    @Test
    fun timedOutAcknowledgedChunkIsCountedAsPossiblySent() = runBlocking {
        val result = CompletableDeferred<Int>()
        var possiblySent = 0

        val failure = runCatching {
            awaitInFlightCharacteristicWrite(
                result = result,
                chunkSize = 17,
                timeoutMillis = 10L,
                onPossiblySent = { possiblySent += it },
            )
        }.exceptionOrNull()

        assertTrue(failure is TimeoutCancellationException)
        assertEquals(17, possiblySent)
    }

    @Test
    fun completedAcknowledgedChunkDoesNotCountTheChunkTwice() = runBlocking {
        val result = CompletableDeferred(0)
        var possiblySent = 0

        val status = awaitInFlightCharacteristicWrite(
            result = result,
            chunkSize = 17,
            timeoutMillis = 1_000L,
            onPossiblySent = { possiblySent += it },
        )

        assertEquals(0, status)
        assertEquals(0, possiblySent)
    }

    @Test
    fun handshakeBytesNeverCountAsLabelBytes() {
        val counter = PrintDataByteCounter()

        counter.record(25)
        counter.beginPrintData()
        counter.record(7)

        assertEquals(32, counter.bytesSent)
        assertEquals(7, counter.labelBytesSent)
    }
}
