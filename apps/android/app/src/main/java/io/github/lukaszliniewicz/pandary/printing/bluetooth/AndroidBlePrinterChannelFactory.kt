package io.github.lukaszliniewicz.pandary.printing.bluetooth

import android.Manifest
import android.annotation.SuppressLint
import android.bluetooth.BluetoothDevice
import android.bluetooth.BluetoothGatt
import android.bluetooth.BluetoothGattCallback
import android.bluetooth.BluetoothGattCharacteristic
import android.bluetooth.BluetoothGattDescriptor
import android.bluetooth.BluetoothManager
import android.bluetooth.BluetoothProfile
import android.bluetooth.BluetoothStatusCodes
import android.content.Context
import android.content.pm.PackageManager
import android.os.Build
import androidx.core.content.ContextCompat
import io.github.lukaszliniewicz.pandary.printing.driver.BluetoothDisabledException
import io.github.lukaszliniewicz.pandary.printing.driver.PrinterChannel
import io.github.lukaszliniewicz.pandary.printing.driver.PrinterChannelFactory
import io.github.lukaszliniewicz.pandary.printing.driver.PrinterEndpoint
import io.github.lukaszliniewicz.pandary.text.t
import java.io.IOException
import java.util.UUID
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.Deferred
import kotlinx.coroutines.TimeoutCancellationException
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.delay
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withTimeout
import kotlinx.coroutines.withTimeoutOrNull

class AndroidBlePrinterChannelFactory(context: Context) : PrinterChannelFactory {
    private val applicationContext = context.applicationContext

    @SuppressLint("MissingPermission")
    override suspend fun open(address: String, endpoint: PrinterEndpoint): PrinterChannel {
        requireConnectPermission()
        val manager = applicationContext.getSystemService(BluetoothManager::class.java)
            ?: error(t("Bluetooth is unavailable on this phone."))
        val adapter = manager.adapter ?: error(t("Bluetooth is unavailable on this phone."))
        if (!adapter.isEnabled) throw BluetoothDisabledException()
        val channel = AndroidBlePrinterChannel(
            context = applicationContext,
            device = adapter.getRemoteDevice(address),
            endpoint = endpoint,
        )
        channel.connect()
        return channel
    }

    private fun requireConnectPermission() {
        if (
            Build.VERSION.SDK_INT >= Build.VERSION_CODES.S &&
            ContextCompat.checkSelfPermission(
                applicationContext,
                Manifest.permission.BLUETOOTH_CONNECT,
            ) != PackageManager.PERMISSION_GRANTED
        ) {
            throw SecurityException(t("Nearby devices permission is required."))
        }
    }
}

private class AndroidBlePrinterChannel(
    private val context: Context,
    private val device: BluetoothDevice,
    private val endpoint: PrinterEndpoint,
) : PrinterChannel {
    private val servicesReady = CompletableDeferred<Unit>()
    private val notifications = Channel<ByteArray>(Channel.UNLIMITED)
    private val writeMutex = Mutex()
    private var descriptorWrite: CompletableDeferred<Int>? = null
    private var characteristicWrite: CompletableDeferred<Int>? = null
    private var mtuChange: CompletableDeferred<Pair<Int, Int>>? = null
    private var gatt: BluetoothGatt? = null
    private var writeCharacteristic: BluetoothGattCharacteristic? = null
    private var notifyCharacteristic: BluetoothGattCharacteristic? = null
    private var closing = false
    private val byteCounter = PrintDataByteCounter()
    private var mtu = DEFAULT_MTU

    override val bytesSent: Int
        get() = byteCounter.bytesSent

    override val labelBytesSent: Int
        get() = byteCounter.labelBytesSent

    override fun beginPrintData() {
        byteCounter.beginPrintData()
    }

    override val negotiatedMtu: Int
        get() = mtu

    private val callback = object : BluetoothGattCallback() {
        @SuppressLint("MissingPermission")
        override fun onConnectionStateChange(gatt: BluetoothGatt, status: Int, newState: Int) {
            if (status != BluetoothGatt.GATT_SUCCESS) {
                fail(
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
                BluetoothProfile.STATE_CONNECTED -> if (!gatt.discoverServices()) {
                    fail(IOException(t("The printer rejected GATT service discovery.")))
                }

                BluetoothProfile.STATE_DISCONNECTED -> if (!closing) {
                    fail(IOException(t("The printer disconnected.")))
                }
            }
        }

        override fun onServicesDiscovered(gatt: BluetoothGatt, status: Int) {
            if (status == BluetoothGatt.GATT_SUCCESS) {
                servicesReady.complete(Unit)
            } else {
                fail(
                    IOException(
                        t(
                            "GATT service discovery failed with status {status}.",
                            "status" to status,
                        ),
                    ),
                )
            }
        }

        override fun onMtuChanged(gatt: BluetoothGatt, mtu: Int, status: Int) {
            mtuChange?.complete(mtu to status)
        }

        override fun onDescriptorWrite(
            gatt: BluetoothGatt,
            descriptor: BluetoothGattDescriptor,
            status: Int,
        ) {
            descriptorWrite?.complete(status)
        }

        override fun onCharacteristicWrite(
            gatt: BluetoothGatt,
            characteristic: BluetoothGattCharacteristic,
            status: Int,
        ) {
            characteristicWrite?.complete(status)
        }

        @Deprecated("Deprecated in Android 13")
        override fun onCharacteristicChanged(
            gatt: BluetoothGatt,
            characteristic: BluetoothGattCharacteristic,
        ) {
            notifications.trySend(characteristic.value?.copyOf() ?: ByteArray(0))
        }

        override fun onCharacteristicChanged(
            gatt: BluetoothGatt,
            characteristic: BluetoothGattCharacteristic,
            value: ByteArray,
        ) {
            notifications.trySend(value.copyOf())
        }
    }

    @SuppressLint("MissingPermission")
    suspend fun connect() {
        val connection = device.connectGatt(context, false, callback, BluetoothDevice.TRANSPORT_LE)
            ?: throw IOException(t("Android could not create a GATT connection."))
        gatt = connection
        try {
            withTimeout(CONNECTION_TIMEOUT_MILLIS) { servicesReady.await() }
            bindEndpoints(connection)
            connection.requestConnectionPriority(BluetoothGatt.CONNECTION_PRIORITY_HIGH)
            negotiateMtu(connection)
            enableNotifications(connection)
        } catch (error: Throwable) {
            close()
            throw error
        }
    }

    @SuppressLint("MissingPermission")
    override suspend fun write(data: ByteArray) {
        require(data.isNotEmpty()) { t("Cannot send an empty printer payload.") }
        writeMutex.withLock {
            val connection = requireNotNull(gatt) { t("The BLE printer is not connected.") }
            val characteristic = requireNotNull(writeCharacteristic) {
                t("The BLE write characteristic is unavailable.")
            }
            val payloadLimit = minOf(endpoint.chunkSize, (mtu - ATT_HEADER_BYTES).coerceAtLeast(1))
            data.asList().chunked(payloadLimit).forEach { values ->
                val chunk = values.toByteArray()
                writeChunk(connection, characteristic, chunk)
                byteCounter.record(chunk.size)
                if (endpoint.delayMillis > 0) delay(endpoint.delayMillis)
            }
        }
    }

    override suspend fun receive(timeoutMillis: Long): ByteArray? =
        withTimeoutOrNull(timeoutMillis) {
            notifications.receiveCatching().getOrNull()
        }

    @SuppressLint("MissingPermission")
    override suspend fun close() {
        if (closing) return
        closing = true
        notifications.close()
        val connection = gatt
        gatt = null
        if (connection != null) {
            runCatching { connection.disconnect() }
            connection.close()
        }
    }

    private fun bindEndpoints(connection: BluetoothGatt) {
        val service = requireNotNull(connection.getService(UUID.fromString(endpoint.serviceUuid))) {
            t("Verified printer service is missing. Inspect the printer again.")
        }
        val write = requireNotNull(
            service.getCharacteristic(UUID.fromString(endpoint.writeCharacteristicUuid)),
        ) { t("Verified printer write characteristic is missing.") }
        if (endpoint.writeWithoutResponse) {
            require(
                write.properties and BluetoothGattCharacteristic.PROPERTY_WRITE_NO_RESPONSE != 0,
            ) {
                t("Verified printer endpoint no longer supports write without response.")
            }
        } else {
            require(write.properties and BluetoothGattCharacteristic.PROPERTY_WRITE != 0) {
                t("Verified printer endpoint no longer supports acknowledged writes.")
            }
        }
        writeCharacteristic = write
        notifyCharacteristic = endpoint.notifyCharacteristicUuid?.let { uuid ->
            requireNotNull(service.getCharacteristic(UUID.fromString(uuid))) {
                t("Verified printer notification characteristic is missing.")
            }
        }
    }

    @SuppressLint("MissingPermission")
    private suspend fun negotiateMtu(connection: BluetoothGatt) {
        if (endpoint.requestedMtu <= DEFAULT_MTU) return
        val result = CompletableDeferred<Pair<Int, Int>>()
        mtuChange = result
        try {
            if (!connection.requestMtu(endpoint.requestedMtu)) return
            val (value, status) = withTimeoutOrNull(MTU_TIMEOUT_MILLIS) { result.await() } ?: return
            if (status == BluetoothGatt.GATT_SUCCESS && value >= DEFAULT_MTU) mtu = value
        } finally {
            if (mtuChange === result) mtuChange = null
        }
    }

    @SuppressLint("MissingPermission")
    private suspend fun enableNotifications(connection: BluetoothGatt) {
        val characteristic = notifyCharacteristic ?: return
        require(connection.setCharacteristicNotification(characteristic, true)) {
            t("Android could not enable printer notifications.")
        }
        val descriptor = requireNotNull(characteristic.getDescriptor(CLIENT_CONFIGURATION_UUID)) {
            t("The printer notification endpoint has no client-configuration descriptor.")
        }
        val enableValue = if (
            characteristic.properties and BluetoothGattCharacteristic.PROPERTY_INDICATE != 0 &&
            characteristic.properties and BluetoothGattCharacteristic.PROPERTY_NOTIFY == 0
        ) {
            BluetoothGattDescriptor.ENABLE_INDICATION_VALUE
        } else {
            BluetoothGattDescriptor.ENABLE_NOTIFICATION_VALUE
        }
        val result = CompletableDeferred<Int>()
        descriptorWrite = result
        try {
            require(startDescriptorWrite(connection, descriptor, enableValue)) {
                t("Android rejected the notification subscription.")
            }
            val status = withTimeout(DESCRIPTOR_TIMEOUT_MILLIS) { result.await() }
            require(status == BluetoothGatt.GATT_SUCCESS) {
                t(
                    "Printer notification subscription failed with GATT status {status}.",
                    "status" to status,
                )
            }
        } finally {
            if (descriptorWrite === result) descriptorWrite = null
        }
    }

    @SuppressLint("MissingPermission")
    private suspend fun writeChunk(
        connection: BluetoothGatt,
        characteristic: BluetoothGattCharacteristic,
        value: ByteArray,
    ) {
        val writeType = if (endpoint.writeWithoutResponse) {
            BluetoothGattCharacteristic.WRITE_TYPE_NO_RESPONSE
        } else {
            BluetoothGattCharacteristic.WRITE_TYPE_DEFAULT
        }
        if (endpoint.writeWithoutResponse) {
            repeat(WRITE_START_ATTEMPTS) { attempt ->
                if (startCharacteristicWrite(connection, characteristic, value, writeType)) return
                if (attempt + 1 < WRITE_START_ATTEMPTS) delay(WRITE_RETRY_MILLIS)
            }
            throw IOException(t("Android could not queue a BLE printer write."))
        }

        val result = CompletableDeferred<Int>()
        characteristicWrite = result
        try {
            require(startCharacteristicWrite(connection, characteristic, value, writeType)) {
                t("Android rejected a BLE printer write.")
            }
            val status = awaitInFlightCharacteristicWrite(
                result = result,
                chunkSize = value.size,
                timeoutMillis = WRITE_TIMEOUT_MILLIS,
                onPossiblySent = byteCounter::record,
            )
            require(status == BluetoothGatt.GATT_SUCCESS) {
                t(
                    "BLE printer write failed with GATT status {status}.",
                    "status" to status,
                )
            }
        } finally {
            if (characteristicWrite === result) characteristicWrite = null
        }
    }

    @Suppress("DEPRECATION")
    @SuppressLint("MissingPermission")
    private fun startDescriptorWrite(
        connection: BluetoothGatt,
        descriptor: BluetoothGattDescriptor,
        value: ByteArray,
    ): Boolean = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
        connection.writeDescriptor(descriptor, value) == BluetoothStatusCodes.SUCCESS
    } else {
        descriptor.value = value
        connection.writeDescriptor(descriptor)
    }

    @Suppress("DEPRECATION")
    @SuppressLint("MissingPermission")
    private fun startCharacteristicWrite(
        connection: BluetoothGatt,
        characteristic: BluetoothGattCharacteristic,
        value: ByteArray,
        writeType: Int,
    ): Boolean = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
        connection.writeCharacteristic(characteristic, value, writeType) ==
            BluetoothStatusCodes.SUCCESS
    } else {
        characteristic.writeType = writeType
        characteristic.value = value
        connection.writeCharacteristic(characteristic)
    }

    private fun fail(error: Throwable) {
        if (!servicesReady.isCompleted) servicesReady.completeExceptionally(error)
        descriptorWrite?.takeUnless { it.isCompleted }?.completeExceptionally(error)
        characteristicWrite?.takeUnless { it.isCompleted }?.completeExceptionally(error)
        mtuChange?.takeUnless { it.isCompleted }?.completeExceptionally(error)
        notifications.close(error)
    }

    private companion object {
        val CLIENT_CONFIGURATION_UUID: UUID = UUID.fromString(
            "00002902-0000-1000-8000-00805f9b34fb",
        )
        const val DEFAULT_MTU = 23
        const val ATT_HEADER_BYTES = 3
        const val CONNECTION_TIMEOUT_MILLIS = 20_000L
        const val MTU_TIMEOUT_MILLIS = 5_000L
        const val DESCRIPTOR_TIMEOUT_MILLIS = 5_000L
        const val WRITE_TIMEOUT_MILLIS = 5_000L
        const val WRITE_RETRY_MILLIS = 20L
        const val WRITE_START_ATTEMPTS = 3
    }
}

/** Separates transport bytes from bytes that may have reached the physical label. */
internal class PrintDataByteCounter {
    var bytesSent: Int = 0
        private set
    var labelBytesSent: Int = 0
        private set
    private var printDataStarted = false

    fun beginPrintData() {
        printDataStarted = true
    }

    fun record(size: Int) {
        bytesSent += size
        if (printDataStarted) labelBytesSent += size
    }
}

/**
 * Awaits an accepted GATT write. If the timeout fires while the chunk is in
 * flight, the chunk may already have reached the printer, so callers count it
 * as possibly sent before propagating the timeout.
 */
internal suspend fun awaitInFlightCharacteristicWrite(
    result: Deferred<Int>,
    chunkSize: Int,
    timeoutMillis: Long,
    onPossiblySent: (Int) -> Unit,
): Int = try {
    withTimeout(timeoutMillis) { result.await() }
} catch (error: TimeoutCancellationException) {
    onPossiblySent(chunkSize)
    throw error
}
