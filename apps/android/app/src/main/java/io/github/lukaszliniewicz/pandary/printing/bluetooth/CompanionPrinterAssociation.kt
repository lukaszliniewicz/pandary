package io.github.lukaszliniewicz.pandary.printing.bluetooth

import android.Manifest
import android.annotation.SuppressLint
import android.bluetooth.BluetoothDevice
import android.bluetooth.BluetoothManager
import android.bluetooth.le.ScanResult
import android.companion.AssociationInfo
import android.companion.AssociationRequest
import android.companion.BluetoothDeviceFilter
import android.companion.BluetoothLeDeviceFilter
import android.companion.CompanionDeviceManager
import android.content.Context
import android.content.Intent
import android.content.IntentSender
import android.content.pm.PackageManager
import android.os.Build
import android.os.Handler
import android.os.Looper
import androidx.annotation.RequiresApi
import androidx.core.content.ContextCompat
import io.github.lukaszliniewicz.pandary.text.t

data class PrinterAssociationCandidate(
    val transport: String,
    val deviceAddress: String,
    val displayName: String?,
    val associationId: Int?,
    val bondState: Int,
)

class CompanionPrinterAssociation(context: Context) {
    // CompanionDeviceManager's chooser flow needs the Activity-owned service on
    // Android 11. A manager obtained from applicationContext reaches framework code
    // that casts its Context to Activity when association starts.
    private val associationContext = context
    private val applicationContext = context.applicationContext
    private val deviceManager = associationContext.getSystemService(
        CompanionDeviceManager::class.java,
    )
    private val bluetoothManager = applicationContext.getSystemService(BluetoothManager::class.java)

    fun isAvailable(): Boolean = deviceManager != null &&
        applicationContext.packageManager.hasSystemFeature(
            PackageManager.FEATURE_COMPANION_DEVICE_SETUP,
        ) && bluetoothManager?.adapter != null

    fun hasConnectPermission(): Boolean = Build.VERSION.SDK_INT < Build.VERSION_CODES.S ||
        ContextCompat.checkSelfPermission(
            applicationContext,
            Manifest.permission.BLUETOOTH_CONNECT,
        ) == PackageManager.PERMISSION_GRANTED

    @SuppressLint("MissingPermission")
    fun associate(
        transport: String,
        onLaunchChooser: (IntentSender) -> Unit,
        onAssociatedWithoutChooser: (PrinterAssociationCandidate) -> Unit,
        onFailure: (String) -> Unit,
    ) {
        check(isAvailable()) { t("Companion-device setup is unavailable on this phone") }
        check(hasConnectPermission()) { t("Nearby devices permission is required") }
        val adapter = requireNotNull(bluetoothManager?.adapter)
        check(adapter.isEnabled) { t("Turn on Bluetooth and try again") }
        val request = when (transport) {
            "ble" -> AssociationRequest.Builder()
                .addDeviceFilter(BluetoothLeDeviceFilter.Builder().build())
                .setSingleDevice(false)
                .build()

            "bluetooth_classic" -> AssociationRequest.Builder()
                .addDeviceFilter(BluetoothDeviceFilter.Builder().build())
                .setSingleDevice(false)
                .build()

            else -> error(
                t("Unsupported Bluetooth transport: {transport}", "transport" to transport),
            )
        }
        val callback = object : CompanionDeviceManager.Callback() {
            override fun onAssociationPending(intentSender: IntentSender) {
                onLaunchChooser(intentSender)
            }

            @Suppress("DEPRECATION", "OVERRIDE_DEPRECATION")
            override fun onDeviceFound(chooserLauncher: IntentSender) {
                onLaunchChooser(chooserLauncher)
            }

            @RequiresApi(Build.VERSION_CODES.TIRAMISU)
            override fun onAssociationCreated(associationInfo: AssociationInfo) {
                candidateFromAssociation(
                    associationInfo,
                    transport,
                )?.let(onAssociatedWithoutChooser)
            }

            override fun onFailure(error: CharSequence?) {
                onFailure(
                    error?.toString()?.takeIf(String::isNotBlank) ?: t("No printer was selected"),
                )
            }
        }
        val manager = requireNotNull(deviceManager)
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            manager.associate(request, applicationContext.mainExecutor, callback)
        } else {
            @Suppress("DEPRECATION")
            manager.associate(request, callback, Handler(Looper.getMainLooper()))
        }
    }

    @Suppress("DEPRECATION")
    fun disassociate(associationId: Int?, deviceAddress: String) {
        val manager = requireNotNull(deviceManager) {
            t("Companion-device setup is unavailable on this phone")
        }
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            requireNotNull(associationId) {
                t("Android did not preserve this association ID; pair the printer again first")
            }
            manager.disassociate(associationId)
        } else {
            manager.disassociate(deviceAddress)
        }
    }

    @Suppress("DEPRECATION")
    @SuppressLint("MissingPermission")
    fun candidateFromResult(data: Intent?, transport: String): PrinterAssociationCandidate? {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            val association = data?.getParcelableExtra(
                CompanionDeviceManager.EXTRA_ASSOCIATION,
                AssociationInfo::class.java,
            )
            candidateFromAssociation(association, transport)?.let { return it }
        }
        val value = data?.getParcelableExtra<android.os.Parcelable>(
            CompanionDeviceManager.EXTRA_DEVICE,
        )
        return when (value) {
            is BluetoothDevice -> candidate(value, transport, associationId = null)

            is ScanResult -> candidate(
                device = value.device,
                transport = transport,
                associationId = null,
                // Android 11 commonly leaves BluetoothDevice.name null even though
                // the companion picker displayed a scan-record name.
                fallbackName = value.scanRecord?.deviceName,
            )

            else -> null
        }
    }

    @SuppressLint("MissingPermission")
    @RequiresApi(Build.VERSION_CODES.TIRAMISU)
    private fun candidateFromAssociation(
        associationInfo: AssociationInfo?,
        transport: String,
    ): PrinterAssociationCandidate? {
        if (associationInfo == null) return null
        val address = associationInfo.deviceMacAddress?.toString() ?: return null
        val adapter = bluetoothManager?.adapter ?: return null
        val device = runCatching { adapter.getRemoteDevice(address) }.getOrNull() ?: return null
        return candidate(
            device = device,
            transport = transport,
            associationId = associationInfo.id,
            fallbackName = associationInfo.displayName?.toString(),
        )
    }

    @SuppressLint("MissingPermission")
    private fun candidate(
        device: BluetoothDevice,
        transport: String,
        associationId: Int?,
        fallbackName: String? = null,
    ) = PrinterAssociationCandidate(
        transport = transport,
        deviceAddress = device.address,
        displayName = runCatching { device.name }.getOrNull() ?: fallbackName,
        associationId = associationId,
        bondState = runCatching { device.bondState }.getOrDefault(BluetoothDevice.BOND_NONE),
    )
}
