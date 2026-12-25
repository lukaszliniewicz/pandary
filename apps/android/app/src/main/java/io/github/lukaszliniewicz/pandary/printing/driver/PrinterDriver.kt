package io.github.lukaszliniewicz.pandary.printing.driver

import io.github.lukaszliniewicz.pandary.printing.PrinterModel
import io.github.lukaszliniewicz.pandary.text.t
import java.util.ArrayDeque
import java.util.Collections
import java.util.IdentityHashMap
import kotlinx.coroutines.CancellationException

data class MonochromeRaster(
    val width: Int,
    val height: Int,
    val bytesPerRow: Int,
    val data: ByteArray,
) {
    init {
        require(width > 0 && height > 0) { "Raster dimensions must be positive." }
        require(bytesPerRow >= (width + 7) / 8) { "Raster row stride is too small." }
        require(data.size == bytesPerRow * height) {
            "Raster byte count does not match its dimensions."
        }
    }
}

data class PrinterEndpoint(
    val serviceUuid: String,
    val writeCharacteristicUuid: String,
    val notifyCharacteristicUuid: String?,
    val writeWithoutResponse: Boolean,
    val chunkSize: Int,
    val delayMillis: Long,
    val requestedMtu: Int = 185,
)

interface PrinterChannel {
    /** Total bytes accepted by the transport, including handshake and setup. */
    val bytesSent: Int

    /** Bytes written since print data began that could affect the physical label. */
    val labelBytesSent: Int
        get() = bytesSent

    val negotiatedMtu: Int

    /** Marks the point after which written bytes are label-producing print data. */
    fun beginPrintData() {}

    suspend fun write(data: ByteArray)

    suspend fun receive(timeoutMillis: Long): ByteArray?

    suspend fun close()
}

fun interface PrinterChannelFactory {
    suspend fun open(address: String, endpoint: PrinterEndpoint): PrinterChannel
}

data class PrinterDriverRequest(
    val model: PrinterModel,
    val raster: MonochromeRaster,
    val copies: Int,
    val density: Int?,
)

data class PrinterDriverResult(
    val completionConfidence: String,
    val diagnostics: Map<String, String> = emptyMap(),
)

class PrinterExecutionException(
    message: String,
    cause: Throwable? = null,
    val bytesSent: Int = 0,
    val retryable: Boolean = true,
) : Exception(message, cause)

/** Bluetooth is present but switched off, so no printer connection can be opened. */
class BluetoothDisabledException : IllegalStateException(t("Turn on Bluetooth and try again."))

private const val MAX_PHYSICAL_PRINT_CAUSE_DEPTH = 32
private const val MAX_PHYSICAL_PRINT_DIAGNOSTIC_GRAPH_NODES = 128

/** Finds the original physical-print interruption only when no bytes may have been sent. */
internal fun Throwable.physicalPrintInterruptionIfNoBytes(bytesSent: Int): Throwable? {
    if (bytesSent > 0) return null

    val visited = identityThrowableSet()
    val causeChain = mutableListOf<Throwable>()
    var current: Throwable? = this
    while (
        current != null &&
        causeChain.size < MAX_PHYSICAL_PRINT_CAUSE_DEPTH &&
        visited.add(current)
    ) {
        causeChain += current
        current = current.cause
    }
    val interruption = causeChain.firstOrNull { error ->
        error is CancellationException || error is Error
    } ?: return null

    causeChain.forEach { wrapper ->
        if (wrapper !== interruption) {
            wrapper.suppressed.forEach(interruption::addPhysicalPrintDiagnostic)
        }
    }
    return interruption
}

/** Adds a cleanup/publication diagnostic without introducing a throwable graph cycle. */
internal fun Throwable.addPhysicalPrintDiagnostic(diagnostic: Throwable) {
    if (this === diagnostic || suppressed.any { existing -> existing === diagnostic }) return

    val visited = identityThrowableSet()
    val pending = ArrayDeque<Throwable>()
    pending.addLast(diagnostic)
    while (pending.isNotEmpty()) {
        if (visited.size >= MAX_PHYSICAL_PRINT_DIAGNOSTIC_GRAPH_NODES) return
        val current = pending.removeLast()
        if (!visited.add(current)) continue
        if (current === this) return
        current.cause?.let(pending::addLast)
        current.suppressed.forEach(pending::addLast)
    }
    addSuppressed(diagnostic)
}

private fun identityThrowableSet(): MutableSet<Throwable> =
    Collections.newSetFromMap(IdentityHashMap<Throwable, Boolean>())

interface PrinterDriver {
    val key: String
    val version: String

    suspend fun print(channel: PrinterChannel, request: PrinterDriverRequest): PrinterDriverResult
}

class PrinterDriverRegistry(
    drivers: List<PrinterDriver> = listOf(V5gPrinterDriver(), NiimbotPrinterDriver()),
) {
    private val byKey = drivers.associateBy(PrinterDriver::key)

    val supportedDriverKeys: List<String>
        get() = byKey.keys.sorted()

    fun require(key: String): PrinterDriver = requireNotNull(byKey[key]) {
        t("This build does not implement printer driver {driver}.", "driver" to key)
    }
}
