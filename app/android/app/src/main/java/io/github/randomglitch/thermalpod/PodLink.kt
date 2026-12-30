package io.github.randomglitch.thermalpod

import android.annotation.SuppressLint
import android.bluetooth.*
import android.bluetooth.le.*
import android.content.Context
import android.os.Handler
import android.os.Looper
import android.os.ParcelUuid
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow

enum class Phase { OFF, SCANNING, CONNECTING, LIVE }

data class LinkState(
    val phase: Phase = Phase.OFF,
    val status: PodStatus? = null,
    val updatedMs: Long = 0,          // when the newest status arrived (device clock), 0 = never
    val message: String = "",
)

/**
 * BLE central for the pod. The link is advisory: it only shows the pod and sends start/stop/mark/wifi, so every failure
 * ends in "OFF + a message" and the pilot presses Connect again; the recorder carries on regardless.
 * The caller must hold BLUETOOTH_SCAN and BLUETOOTH_CONNECT before connect().
 */
@SuppressLint("MissingPermission")
class PodLink(private val ctx: Context) {
    private val _state = MutableStateFlow(LinkState())
    val state: StateFlow<LinkState> = _state
    private val main = Handler(Looper.getMainLooper())
    private var gatt: BluetoothGatt? = null
    private var command: BluetoothGattCharacteristic? = null
    private var scanning: ScanCallback? = null
    private var timeout: Runnable? = null

    private fun set(f: (LinkState) -> LinkState) = main.post { _state.value = f(_state.value) }

    fun connect() {
        val adapter = (ctx.getSystemService(Context.BLUETOOTH_SERVICE) as BluetoothManager).adapter
        if (adapter == null || !adapter.isEnabled) { _state.value = LinkState(message = "Bluetooth is off"); return }
        disconnect(keepMessage = false)
        val cb = object : ScanCallback() {
            override fun onScanResult(type: Int, r: ScanResult) { stopScan(adapter); open(r.device) }
            override fun onScanFailed(code: Int) { stopScan(adapter); _state.value = LinkState(message = "Scan failed ($code)") }
        }
        scanning = cb
        _state.value = LinkState(Phase.SCANNING, message = "Looking for the pod")
        adapter.bluetoothLeScanner.startScan(
            listOf(ScanFilter.Builder().setServiceUuid(ParcelUuid(PodProto.SERVICE)).build()),
            ScanSettings.Builder().setScanMode(ScanSettings.SCAN_MODE_LOW_LATENCY).build(), cb)
        timeout = Runnable { if (scanning != null) { stopScan(adapter); _state.value = LinkState(message = "Pod not found: is it powered and podrec --serve running?") } }
        main.postDelayed(timeout!!, 20_000)
    }

    private fun stopScan(adapter: BluetoothAdapter) {
        timeout?.let { main.removeCallbacks(it) }
        scanning?.let { adapter.bluetoothLeScanner?.stopScan(it) }
        scanning = null
    }

    private fun open(dev: BluetoothDevice) {
        _state.value = LinkState(Phase.CONNECTING, message = "Connecting to ${dev.address}")
        gatt = dev.connectGatt(ctx, false, callback, BluetoothDevice.TRANSPORT_LE)
    }

    fun disconnect(keepMessage: Boolean = true) {
        val adapter = (ctx.getSystemService(Context.BLUETOOTH_SERVICE) as BluetoothManager).adapter
        if (scanning != null && adapter != null) stopScan(adapter)
        gatt?.close(); gatt = null; command = null
        if (!keepMessage) _state.value = LinkState() else _state.value = LinkState(message = "Disconnected")
    }

    /** False when not connected. The write is fire-and-forget; the next status shows whether it took effect. */
    fun send(op: Int, arg: Int = 0): Boolean {
        val g = gatt ?: return false
        val c = command ?: return false
        val bytes = PodProto.command(op, arg)
        return if (android.os.Build.VERSION.SDK_INT >= 33)
            g.writeCharacteristic(c, bytes, BluetoothGattCharacteristic.WRITE_TYPE_DEFAULT) == BluetoothStatusCodes.SUCCESS
        else legacyWrite(g, c, bytes)
    }

    @Suppress("DEPRECATION")
    private fun legacyWrite(g: BluetoothGatt, c: BluetoothGattCharacteristic, bytes: ByteArray): Boolean { c.value = bytes; return g.writeCharacteristic(c) }

    @Suppress("DEPRECATION")
    private fun legacyDescriptor(g: BluetoothGatt, d: BluetoothGattDescriptor) { d.value = BluetoothGattDescriptor.ENABLE_NOTIFICATION_VALUE; g.writeDescriptor(d) }

    private fun got(b: ByteArray) {
        val s = PodProto.parse(b)
        if (s == null) { set { it.copy(message = "Unrecognised status (${b.size} bytes): app and pod versions differ?") }; return }
        set { it.copy(phase = Phase.LIVE, status = s, updatedMs = System.currentTimeMillis(), message = "") }
    }

    private val callback = object : BluetoothGattCallback() {
        override fun onConnectionStateChange(g: BluetoothGatt, status: Int, newState: Int) {
            if (newState == BluetoothProfile.STATE_CONNECTED) g.discoverServices()
            else if (newState == BluetoothProfile.STATE_DISCONNECTED) {
                g.close(); if (gatt === g) gatt = null
                set { LinkState(message = "Link lost (status $status)") }
            }
        }

        override fun onServicesDiscovered(g: BluetoothGatt, status: Int) {
            val svc = g.getService(PodProto.SERVICE)
            val st = svc?.getCharacteristic(PodProto.STATUS)
            command = svc?.getCharacteristic(PodProto.COMMAND)
            if (st == null || command == null) { set { LinkState(message = "Connected, but it is not a pod") }; g.disconnect(); return }
            g.setCharacteristicNotification(st, true)
            val cccd = st.getDescriptor(java.util.UUID.fromString("00002902-0000-1000-8000-00805f9b34fb"))
            if (android.os.Build.VERSION.SDK_INT >= 33) g.writeDescriptor(cccd, BluetoothGattDescriptor.ENABLE_NOTIFICATION_VALUE)
            else legacyDescriptor(g, cccd)
        }

        override fun onDescriptorWrite(g: BluetoothGatt, d: BluetoothGattDescriptor, status: Int) {
            g.getService(PodProto.SERVICE)?.getCharacteristic(PodProto.STATUS)?.let { g.readCharacteristic(it) }
        }

        override fun onCharacteristicRead(g: BluetoothGatt, c: BluetoothGattCharacteristic, value: ByteArray, status: Int) { if (status == 0) got(value) }
        override fun onCharacteristicChanged(g: BluetoothGatt, c: BluetoothGattCharacteristic, value: ByteArray) = got(value)

        @Deprecated("pre-33 callbacks")
        override fun onCharacteristicRead(g: BluetoothGatt, c: BluetoothGattCharacteristic, status: Int) {
            if (android.os.Build.VERSION.SDK_INT < 33 && status == 0) got(c.value ?: return)
        }

        @Deprecated("pre-33 callbacks")
        override fun onCharacteristicChanged(g: BluetoothGatt, c: BluetoothGattCharacteristic) {
            if (android.os.Build.VERSION.SDK_INT < 33) got(c.value ?: return)
        }
    }
}
