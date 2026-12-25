package io.github.lukaszliniewicz.pandary.printing.driver

import io.github.lukaszliniewicz.pandary.printing.PrinterModel
import io.github.lukaszliniewicz.pandary.printing.PrinterTransportPolicy
import io.github.lukaszliniewicz.pandary.printing.bluetooth.PrinterBluetoothCharacteristic
import io.github.lukaszliniewicz.pandary.printing.bluetooth.PrinterBluetoothReport
import io.github.lukaszliniewicz.pandary.printing.bluetooth.PrinterBluetoothService

enum class PrinterSupportTier(val wireValue: String) {
    EXPERIMENTAL("experimental"),
    VERIFIED("verified"),
}

data class PrinterSupportConfiguration(
    val modelKey: String,
    val fingerprint: String,
    val driverKey: String,
    val endpoint: PrinterEndpoint,
    val tier: PrinterSupportTier,
    val evidence: String,
)

object VerifiedPrinterSupport {
    private val signatures = listOf(
        PrinterSupportConfiguration(
            modelKey = "pd01_v5g",
            fingerprint = "03affa63282df8699c650bcaf82e481df86d5409d979124b3bbccd4a65d58796",
            driverKey = "v5g",
            endpoint = PrinterEndpoint(
                serviceUuid = "0000ae30-0000-1000-8000-00805f9b34fb",
                writeCharacteristicUuid = "0000ae01-0000-1000-8000-00805f9b34fb",
                notifyCharacteristicUuid = "0000ae02-0000-1000-8000-00805f9b34fb",
                writeWithoutResponse = true,
                chunkSize = 63,
                delayMillis = 6,
            ),
            tier = PrinterSupportTier.VERIFIED,
            evidence = "pandary_physical_test",
        ),
        PrinterSupportConfiguration(
            modelKey = "niimbot_d110",
            fingerprint = "990ec01c513995a04e99a7bc66800d9d2f723d2c71d4692ee2874cd8597259a9",
            driverKey = "niimbot",
            endpoint = PrinterEndpoint(
                serviceUuid = "e7810a71-73ae-499d-8c15-faa9aef0c3f2",
                writeCharacteristicUuid = "bef8d6c9-9c21-4c9e-b632-bd58c1009f9f",
                notifyCharacteristicUuid = "bef8d6c9-9c21-4c9e-b632-bd58c1009f9f",
                writeWithoutResponse = true,
                chunkSize = 20,
                delayMillis = 10,
            ),
            tier = PrinterSupportTier.VERIFIED,
            evidence = "pandary_physical_test_40x12_qr",
        ),
    )

    fun resolve(
        model: PrinterModel,
        report: PrinterBluetoothReport,
    ): PrinterSupportConfiguration? {
        val signature = signatures.firstOrNull {
            it.modelKey == model.key && it.fingerprint == report.fingerprint
        } ?: return null
        if (model.driverKey != signature.driverKey || report.transport != model.transport.kind) {
            return null
        }
        return signature.takeIf { report.supports(it.endpoint) }
    }
}

object ExperimentalPrinterSupport {
    private val preferredMiniPrinterServices = setOf(
        "0000ae30-0000-1000-8000-00805f9b34fb",
        "0000ae3a-0000-1000-8000-00805f9b34fb",
        "0000ae00-0000-1000-8000-00805f9b34fb",
        "0000ae80-0000-1000-8000-00805f9b34fb",
        "0000ff00-0000-1000-8000-00805f9b34fb",
        "0000ab00-0000-1000-8000-00805f9b34fb",
        "49535343-fe7d-4ae5-8fa9-9fafd205e455",
    )
    private val preferredWriteCharacteristics = setOf(
        "0000ae01-0000-1000-8000-00805f9b34fb",
        "0000ae3b-0000-1000-8000-00805f9b34fb",
        "0000ae81-0000-1000-8000-00805f9b34fb",
        "0000ff02-0000-1000-8000-00805f9b34fb",
        "0000ab01-0000-1000-8000-00805f9b34fb",
        "49535343-8841-43f4-a8d4-ecbe34729bb3",
    )
    private const val CLIENT_CONFIGURATION_DESCRIPTOR =
        "00002902-0000-1000-8000-00805f9b34fb"

    fun resolve(
        model: PrinterModel,
        report: PrinterBluetoothReport,
        policy: PrinterTransportPolicy?,
        supportedDriverKeys: Set<String>,
    ): PrinterSupportConfiguration? {
        if (model.androidSupport !in setOf("experimental", "verified")) return null
        if (model.driverKey !in supportedDriverKeys) return null
        if (model.transport.kind != "ble" || report.transport != "ble") return null
        if (model.driverKey !in setOf("niimbot", "v5g")) return null

        val preferredService = policy?.preferredServiceUuid?.normalizedUuid().orEmpty()
        val eligibleServices = when {
            preferredService.isNotBlank() -> report.services.filter {
                it.uuid.equals(preferredService, ignoreCase = true)
            }

            model.driverKey == "v5g" -> report.services.filter {
                it.uuid.normalizedUuid() in preferredMiniPrinterServices
            }

            else -> emptyList()
        }
        if (eligibleServices.isEmpty()) return null

        val preferredWrite = policy?.preferredWriteCharacteristicUuid
            ?.normalizedUuid()
            .orEmpty()
        val writeSelection = eligibleServices
            .flatMap { service ->
                service.characteristics.mapNotNull { characteristic ->
                    val hasWriteWithoutResponse =
                        "write_without_response" in characteristic.properties
                    val hasWrite = "write" in characteristic.properties
                    if (!hasWriteWithoutResponse && !hasWrite) return@mapNotNull null
                    WriteSelection(
                        service = service,
                        characteristic = characteristic,
                        score = buildWriteScore(
                            service = service,
                            characteristic = characteristic,
                            preferredService = preferredService,
                            preferredWrite = preferredWrite,
                        ),
                    )
                }
            }
            .sortedWith(
                compareByDescending<WriteSelection>(WriteSelection::score)
                    .thenBy { it.service.uuid }
                    .thenBy { it.characteristic.uuid },
            )
            .firstOrNull()
            ?: return null

        val notify = resolveNotifyCharacteristic(
            service = writeSelection.service,
            write = writeSelection.characteristic,
            policy = policy,
        )
        if (model.driverKey == "niimbot" && notify == null) return null

        val writeWithoutResponse =
            "write_without_response" in writeSelection.characteristic.properties
        val modelChunk = model.transport.chunkSize?.takeIf { it > 0 }
        val policyChunk = policy?.standardChunkCap?.takeIf { it > 0 }
        val modelDelay = model.transport.delayMs?.takeIf { it >= 0 }
        val policyDelay = policy?.standardWriteDelayMs?.takeIf { it >= 0 }
        val endpoint = PrinterEndpoint(
            serviceUuid = writeSelection.service.uuid.normalizedUuid(),
            writeCharacteristicUuid = writeSelection.characteristic.uuid.normalizedUuid(),
            notifyCharacteristicUuid = notify?.uuid?.normalizedUuid(),
            writeWithoutResponse = writeWithoutResponse,
            chunkSize = modelChunk ?: policyChunk ?: 20,
            delayMillis = (modelDelay ?: policyDelay ?: 0).toLong(),
        )
        return PrinterSupportConfiguration(
            modelKey = model.key,
            fingerprint = report.fingerprint,
            driverKey = model.driverKey,
            endpoint = endpoint,
            tier = PrinterSupportTier.EXPERIMENTAL,
            evidence = "catalog_family_and_inspected_endpoint",
        )
    }

    private fun buildWriteScore(
        service: PrinterBluetoothService,
        characteristic: PrinterBluetoothCharacteristic,
        preferredService: String,
        preferredWrite: String,
    ): Int {
        val serviceUuid = service.uuid.normalizedUuid()
        val characteristicUuid = characteristic.uuid.normalizedUuid()
        var score = 0
        if (preferredWrite.isNotBlank() && characteristicUuid == preferredWrite) score += 200
        if (characteristicUuid in preferredWriteCharacteristics) score += 100
        if (preferredService.isNotBlank() && serviceUuid == preferredService) score += 50
        if (serviceUuid in preferredMiniPrinterServices) score += 25
        if ("write_without_response" in characteristic.properties) score += 10
        if ("write" in characteristic.properties) score += 5
        if (characteristic.hasUsableNotifications()) score += 2
        return score
    }

    private fun resolveNotifyCharacteristic(
        service: PrinterBluetoothService,
        write: PrinterBluetoothCharacteristic,
        policy: PrinterTransportPolicy?,
    ): PrinterBluetoothCharacteristic? {
        val explicitUuid = policy?.notifyCharacteristicUuid?.normalizedUuid().orEmpty()
        if (explicitUuid.isNotBlank()) {
            return service.characteristics.firstOrNull {
                it.uuid.equals(explicitUuid, ignoreCase = true) && it.hasUsableNotifications()
            }
        }
        if (policy?.preferGenericNotify != true) return null
        if (write.hasUsableNotifications()) return write
        return service.characteristics
            .filter { it.hasUsableNotifications() }
            .sortedBy(PrinterBluetoothCharacteristic::uuid)
            .firstOrNull()
    }

    private fun PrinterBluetoothCharacteristic.hasUsableNotifications(): Boolean =
        properties.any { it == "notify" || it == "indicate" } &&
            descriptorUuids.any { it.equals(CLIENT_CONFIGURATION_DESCRIPTOR, ignoreCase = true) }

    private data class WriteSelection(
        val service: PrinterBluetoothService,
        val characteristic: PrinterBluetoothCharacteristic,
        val score: Int,
    )
}

object PrinterSupportResolver {
    fun resolve(
        model: PrinterModel,
        report: PrinterBluetoothReport,
        policy: PrinterTransportPolicy?,
        supportedDriverKeys: Set<String>,
        allowExperimental: Boolean,
    ): PrinterSupportConfiguration? = VerifiedPrinterSupport.resolve(model, report)
        ?: if (allowExperimental) {
            ExperimentalPrinterSupport.resolve(model, report, policy, supportedDriverKeys)
        } else {
            null
        }
}

private fun PrinterBluetoothReport.supports(endpoint: PrinterEndpoint): Boolean {
    val service = services.firstOrNull {
        it.uuid.equals(endpoint.serviceUuid, ignoreCase = true)
    } ?: return false
    val write = service.characteristics.firstOrNull {
        it.uuid.equals(endpoint.writeCharacteristicUuid, ignoreCase = true)
    } ?: return false
    if (endpoint.writeWithoutResponse && "write_without_response" !in write.properties) return false
    if (!endpoint.writeWithoutResponse && "write" !in write.properties) return false
    endpoint.notifyCharacteristicUuid?.let { notifyUuid ->
        val notify = service.characteristics.firstOrNull {
            it.uuid.equals(notifyUuid, ignoreCase = true)
        } ?: return false
        if (notify.properties.none { it == "notify" || it == "indicate" }) return false
    }
    return true
}

private fun String.normalizedUuid(): String = trim().lowercase()
