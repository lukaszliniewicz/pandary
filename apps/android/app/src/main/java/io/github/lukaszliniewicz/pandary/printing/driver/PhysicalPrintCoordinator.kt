package io.github.lukaszliniewicz.pandary.printing.driver

import io.github.lukaszliniewicz.pandary.printing.PrinterModel
import io.github.lukaszliniewicz.pandary.printing.PrinterTransportPolicy
import io.github.lukaszliniewicz.pandary.printing.bluetooth.PrinterBluetoothReport
import io.github.lukaszliniewicz.pandary.text.t
import kotlinx.coroutines.NonCancellable
import kotlinx.coroutines.withContext

data class PhysicalPrintResult(
    val driverKey: String,
    val driverVersion: String,
    val bytesSent: Int,
    val completionConfidence: String,
    val diagnostics: Map<String, String>,
)

class PhysicalPrintCoordinator(
    private val channelFactory: PrinterChannelFactory,
    private val driverRegistry: PrinterDriverRegistry = PrinterDriverRegistry(),
) {
    val supportedDriverKeys: List<String>
        get() = driverRegistry.supportedDriverKeys

    fun driverVersion(driverKey: String): String = driverRegistry.require(driverKey).version

    fun resolveSupport(
        model: PrinterModel,
        report: PrinterBluetoothReport,
        policy: PrinterTransportPolicy?,
        allowExperimental: Boolean = false,
    ): PrinterSupportConfiguration? = PrinterSupportResolver.resolve(
        model = model,
        report = report,
        policy = policy,
        supportedDriverKeys = supportedDriverKeys.toSet(),
        allowExperimental = allowExperimental,
    )

    suspend fun print(
        address: String,
        model: PrinterModel,
        report: PrinterBluetoothReport,
        policy: PrinterTransportPolicy?,
        allowExperimental: Boolean,
        raster: MonochromeRaster,
        copies: Int,
        density: Int?,
    ): PhysicalPrintResult {
        val configuration = requireNotNull(
            resolveSupport(model, report, policy, allowExperimental),
        ) {
            t("This printer has no verified or explicitly enabled experimental physical path.")
        }
        val driver = driverRegistry.require(configuration.driverKey)
        val channel = channelFactory.open(address, configuration.endpoint)
        var result: PhysicalPrintResult? = null
        var primaryError: Throwable? = null
        try {
            val driverResult = driver.print(
                channel,
                PrinterDriverRequest(
                    model = model,
                    raster = raster,
                    copies = copies,
                    density = density,
                ),
            )
            result = PhysicalPrintResult(
                driverKey = driver.key,
                driverVersion = driver.version,
                bytesSent = channel.bytesSent,
                completionConfidence = driverResult.completionConfidence,
                diagnostics = driverResult.diagnostics + mapOf(
                    "service_uuid" to configuration.endpoint.serviceUuid,
                    "write_characteristic_uuid" to configuration.endpoint.writeCharacteristicUuid,
                    "notify_characteristic_uuid" to
                        configuration.endpoint.notifyCharacteristicUuid.orEmpty(),
                    "fingerprint" to configuration.fingerprint,
                    "support_tier" to configuration.tier.wireValue,
                    "support_evidence" to configuration.evidence,
                    "catalog_model_key" to configuration.modelKey,
                ),
            )
        } catch (error: Throwable) {
            primaryError = error
        }
        var closeError: Throwable? = null
        try {
            withContext(NonCancellable) { channel.close() }
        } catch (error: Throwable) {
            closeError = error
        }
        val failure = primaryError ?: closeError
        if (failure != null) {
            val bytesSent = maxOf(
                result?.bytesSent ?: channel.labelBytesSent,
                (primaryError as? PrinterExecutionException)?.bytesSent ?: 0,
                (closeError as? PrinterExecutionException)?.bytesSent ?: 0,
            )
            val byteBearingFailure = failure.withChannelBytes(bytesSent)
            if (primaryError != null && closeError != null) {
                byteBearingFailure.addPhysicalPrintDiagnostic(closeError)
            }
            val interruption = byteBearingFailure.physicalPrintInterruptionIfNoBytes(bytesSent)
            throw interruption ?: byteBearingFailure
        }
        val completedResult = requireNotNull(result)
        return completedResult.copy(bytesSent = maxOf(completedResult.bytesSent, channel.bytesSent))
    }
}

private fun Throwable.withChannelBytes(channelBytesSent: Int): Throwable {
    val reportedBytes =
        maxOf((this as? PrinterExecutionException)?.bytesSent ?: 0, channelBytesSent)
    if (reportedBytes <= 0) return this
    if (this is PrinterExecutionException && bytesSent >= channelBytesSent && !retryable) {
        return this
    }
    return PrinterExecutionException(
        message = message ?: t("Physical printing failed."),
        cause = this,
        bytesSent = reportedBytes,
        retryable = false,
    )
}
