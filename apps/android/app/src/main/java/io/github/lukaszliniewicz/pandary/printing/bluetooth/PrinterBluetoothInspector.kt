package io.github.lukaszliniewicz.pandary.printing.bluetooth

import android.Manifest
import android.annotation.SuppressLint
import android.bluetooth.BluetoothDevice
import android.bluetooth.BluetoothGatt
import android.bluetooth.BluetoothGattCallback
import android.bluetooth.BluetoothGattCharacteristic
import android.bluetooth.BluetoothManager
import android.bluetooth.BluetoothProfile
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.content.pm.PackageManager
import android.os.Build
import android.os.ParcelUuid
import androidx.core.content.ContextCompat
import io.github.lukaszliniewicz.pandary.text.t
import java.io.IOException
import java.security.MessageDigest
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.withTimeout
import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable

@Serializable
data class PrinterBluetoothReport(
    @SerialName("schema_version") val schemaVersion: Int = 1,
    val transport: String,
    @SerialName("device_name") val deviceName: String?,
    @SerialName("device_address") val deviceAddress: String,
    @SerialName("bond_state") val bondState: Int,
    @SerialName("device_type") val deviceType: Int,
    val services: List<PrinterBluetoothService> = emptyList(),
    @SerialName("classic_service_uuids") val classicServiceUuids: List<String> = emptyList(),
    val fingerprint: String,
    @SerialName("inspected_at") val inspectedAt: Long,
) {
    val serviceUuids: Set<String>
        get() = (services.map(PrinterBluetoothService::uuid) + classicServiceUuids)
            .mapTo(mutableSetOf()) { it.lowercase() }
}

@Serializable
data class PrinterBluetoothService(
    val uuid: String,
    val type: Int,
    val characteristics: List<PrinterBluetoothCharacteristic>,
)

@Serializable
data class PrinterBluetoothCharacteristic(
    val uuid: String,
    val properties: List<String>,
    @SerialName("descriptor_uuids") val descriptorUuids: List<String>,
)

interface PrinterBluetoothInspector {
    suspend fun inspect(transport: String, address: String): PrinterBluetoothReport
}

class AndroidPrinterBluetoothInspector(
    context: Context,
    private val timeoutMillis: Long = 20_000,
) : PrinterBluetoothInspector {
    private val applicationContext = context.applicationContext

    override suspend fun inspect(transport: String, address: String): PrinterBluetoothReport {
        requireConnectPermission()
        return when (transport) {
            "ble" -> inspectBle(address)

            "bluetooth_classic" -> inspectClassic(address)

            else -> error(
                t("Unsupported Bluetooth transport: {transport}", "transport" to transport),
            )
        }
    }

    private fun requireConnectPermission() {
        if (
            Build.VERSION.SDK_INT >= Build.VERSION_CODES.S &&
            ContextCompat.checkSelfPermission(
                applicationContext,
                Manifest.permission.BLUETOOTH_CONNECT,
            ) != PackageManager.PERMISSION_GRANTED
        ) {
            throw SecurityException(t("Nearby devices permission is required"))
        }
    }

    @SuppressLint("MissingPermission")
    private suspend fun inspectBle(address: String): PrinterBluetoothReport {
        val device = bluetoothDevice(address)
        val outcome = CompletableDeferred<PrinterBluetoothReport>()
        val callback = object : BluetoothGattCallback() {
            override fun onConnectionStateChange(gatt: BluetoothGatt, status: Int, newState: Int) {
                if (status != BluetoothGatt.GATT_SUCCESS) {
                    outcome.completeExceptionally(
                        IOException(
                            t(
                                "BLE connection failed with GATT status {status}.",
                                "status" to status,
                            ),
                        ),
                    )
                    return
                }
                when (newState) {
                    BluetoothProfile.STATE_CONNECTED -> {
                        if (!gatt.discoverServices()) {
                            outcome.completeExceptionally(
                                IOException(t("The printer rejected GATT service discovery")),
                            )
                        }
                    }

                    BluetoothProfile.STATE_DISCONNECTED -> if (!outcome.isCompleted) {
                        outcome.completeExceptionally(
                            IOException(t("The printer disconnected during service discovery")),
                        )
                    }
                }
            }

            override fun onServicesDiscovered(gatt: BluetoothGatt, status: Int) {
                if (status != BluetoothGatt.GATT_SUCCESS) {
                    outcome.completeExceptionally(
                        IOException(
                            t(
                                "GATT service discovery failed with status {status}.",
                                "status" to status,
                            ),
                        ),
                    )
                    return
                }
                val services = gatt.services.map { service ->
                    PrinterBluetoothService(
                        uuid = service.uuid.toString().lowercase(),
                        type = service.type,
                        characteristics = service.characteristics.map { characteristic ->
                            PrinterBluetoothCharacteristic(
                                uuid = characteristic.uuid.toString().lowercase(),
                                properties = characteristicProperties(characteristic.properties),
                                descriptorUuids = characteristic.descriptors
                                    .map { it.uuid.toString().lowercase() }
                                    .sorted(),
                            )
                        }.sortedBy(PrinterBluetoothCharacteristic::uuid),
                    )
                }.sortedBy(PrinterBluetoothService::uuid)
                outcome.complete(report(device, "ble", services = services))
            }
        }
        val gatt = device.connectGatt(
            applicationContext,
            false,
            callback,
            BluetoothDevice.TRANSPORT_LE,
        ) ?: throw IOException(t("Android could not create a GATT connection"))
        return try {
            withTimeout(timeoutMillis) { outcome.await() }
        } finally {
            runCatching { gatt.disconnect() }
            gatt.close()
        }
    }

    @Suppress("DEPRECATION")
    @SuppressLint("MissingPermission")
    private suspend fun inspectClassic(address: String): PrinterBluetoothReport {
        val device = bluetoothDevice(address)
        val outcome = CompletableDeferred<List<String>>()
        val receiver = object : BroadcastReceiver() {
            override fun onReceive(context: Context?, intent: Intent?) {
                if (intent?.action != BluetoothDevice.ACTION_UUID) return
                val discovered = intent.getParcelableExtra<BluetoothDevice>(
                    BluetoothDevice.EXTRA_DEVICE,
                ) ?: return
                if (discovered.address != address) return
                val uuids = intent.getParcelableArrayExtra(BluetoothDevice.EXTRA_UUID)
                    ?.mapNotNull { (it as? ParcelUuid)?.uuid?.toString()?.lowercase() }
                    ?.sorted()
                    .orEmpty()
                outcome.complete(uuids)
            }
        }
        ContextCompat.registerReceiver(
            applicationContext,
            receiver,
            IntentFilter(BluetoothDevice.ACTION_UUID),
            ContextCompat.RECEIVER_NOT_EXPORTED,
        )
        return try {
            val started = device.fetchUuidsWithSdp()
            val cached = device.uuids?.map { it.uuid.toString().lowercase() }?.sorted().orEmpty()
            val serviceUuids = if (started) {
                withTimeout(timeoutMillis) { outcome.await() }
            } else if (cached.isNotEmpty()) {
                cached
            } else {
                throw IOException(t("Android could not start Bluetooth Classic service discovery"))
            }
            report(device, "bluetooth_classic", classicServiceUuids = serviceUuids)
        } finally {
            runCatching { applicationContext.unregisterReceiver(receiver) }
        }
    }

    @SuppressLint("MissingPermission")
    private fun report(
        device: BluetoothDevice,
        transport: String,
        services: List<PrinterBluetoothService> = emptyList(),
        classicServiceUuids: List<String> = emptyList(),
    ): PrinterBluetoothReport {
        val fingerprintInput = buildString {
            append(transport)
            services.forEach { service ->
                append('|').append(service.uuid)
                service.characteristics.forEach { characteristic ->
                    append('/').append(characteristic.uuid)
                    append('[').append(characteristic.properties.joinToString(",")).append(']')
                }
            }
            classicServiceUuids.sorted().forEach { append('|').append(it) }
        }
        return PrinterBluetoothReport(
            transport = transport,
            deviceName = device.name,
            deviceAddress = device.address,
            bondState = device.bondState,
            deviceType = device.type,
            services = services,
            classicServiceUuids = classicServiceUuids,
            fingerprint = sha256(fingerprintInput),
            inspectedAt = System.currentTimeMillis(),
        )
    }

    @SuppressLint("MissingPermission")
    private fun bluetoothDevice(address: String): BluetoothDevice {
        val manager = applicationContext.getSystemService(BluetoothManager::class.java)
            ?: error(t("Bluetooth is unavailable on this phone"))
        val adapter = manager.adapter ?: error(t("Bluetooth is unavailable on this phone"))
        check(adapter.isEnabled) { t("Turn on Bluetooth and try again") }
        return adapter.getRemoteDevice(address)
    }

    private fun characteristicProperties(value: Int): List<String> = buildList {
        if (value and BluetoothGattCharacteristic.PROPERTY_READ != 0) add("read")
        if (value and BluetoothGattCharacteristic.PROPERTY_WRITE != 0) add("write")
        if (value and BluetoothGattCharacteristic.PROPERTY_WRITE_NO_RESPONSE != 0) {
            add("write_without_response")
        }
        if (value and BluetoothGattCharacteristic.PROPERTY_NOTIFY != 0) add("notify")
        if (value and BluetoothGattCharacteristic.PROPERTY_INDICATE != 0) add("indicate")
        if (value and BluetoothGattCharacteristic.PROPERTY_SIGNED_WRITE != 0) add("signed_write")
    }

    private fun sha256(value: String): String = MessageDigest.getInstance("SHA-256")
        .digest(value.encodeToByteArray())
        .joinToString(separator = "") { "%02x".format(it) }
}
