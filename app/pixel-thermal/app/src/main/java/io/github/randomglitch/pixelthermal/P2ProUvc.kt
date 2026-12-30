package io.github.randomglitch.pixelthermal

import android.app.PendingIntent
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.graphics.Bitmap
import android.hardware.usb.UsbConstants
import android.hardware.usb.UsbDevice
import android.hardware.usb.UsbDeviceConnection
import android.hardware.usb.UsbManager
import android.os.Build
import java.nio.ByteBuffer
import java.nio.ByteOrder
import java.util.concurrent.atomic.AtomicInteger
import java.util.concurrent.atomic.AtomicLong
import kotlin.concurrent.thread

data class ThermalFrame(
    val width: Int,
    val height: Int,
    val hasRadiometry: Boolean,
    val timestampNs: Long,
    val bitmap: Bitmap,
    val tempU16: ShortArray?,
    val minC: Float,
    val centerC: Float,
    val maxC: Float,
)

class P2ProUvc(
    private val context: Context,
    private val onFrameReady: (ThermalFrame) -> Unit,
    private val onStatus: (String) -> Unit,
) {
    companion object {
        const val VENDOR_ID = 0x0bda
        const val PRODUCT_ID = 0x5830
        private const val ACTION_USB_PERM = "io.github.randomglitch.pixelthermal.USB_PERMISSION"

        init { System.loadLibrary("p2uvc") }

        @JvmStatic external fun nativeRun(
            fd: Int,
            rawDescriptors: ByteArray,
            frameBuf: ByteBuffer,
            callback: FrameCallback,
        ): Int

        @JvmStatic external fun nativeStop()
        @JvmStatic external fun nativeGetStatus(): String

        // 256-entry Inferno-inspired radiometric LUT (0xAARRGGBB)
        val INFERNO_LUT: IntArray = buildInfernoLut()

        private fun buildInfernoLut(): IntArray {
            val stops = arrayOf(
                floatArrayOf(0.00f, 0f, 0f, 4f),
                floatArrayOf(0.16f, 31f, 12f, 72f),
                floatArrayOf(0.33f, 85f, 15f, 109f),
                floatArrayOf(0.50f, 136f, 34f, 106f),
                floatArrayOf(0.66f, 186f, 54f, 85f),
                floatArrayOf(0.80f, 227f, 89f, 51f),
                floatArrayOf(0.92f, 249f, 140f, 10f),
                floatArrayOf(1.00f, 252f, 255f, 164f),
            )
            return IntArray(256) { i ->
                val t = i / 255f
                var k = 0
                while (k < stops.size - 2 && t > stops[k + 1][0]) k++
                val s0 = stops[k]
                val s1 = stops[k + 1]
                val f = ((t - s0[0]) / (s1[0] - s0[0])).coerceIn(0f, 1f)
                val r = (s0[1] + (s1[1] - s0[1]) * f).toInt().coerceIn(0, 255)
                val g = (s0[2] + (s1[2] - s0[2]) * f).toInt().coerceIn(0, 255)
                val b = (s0[3] + (s1[3] - s0[3]) * f).toInt().coerceIn(0, 255)
                (0xFF shl 24) or (r shl 16) or (g shl 8) or b
            }
        }
    }

    interface FrameCallback {
        fun onFrame(width: Int, height: Int, boottimeNs: Long)
    }

    private val usbManager = context.getSystemService(Context.USB_SERVICE) as UsbManager
    private val directBuf: ByteBuffer = ByteBuffer.allocateDirect(256 * 384 * 2).order(ByteOrder.LITTLE_ENDIAN)
    private var connection: UsbDeviceConnection? = null
    private var worker: Thread? = null
    private var receiverRegistered = false
    private val fpsCounter = AtomicInteger(0)
    private val lastFpsTimeNs = AtomicLong(0L)
    @Volatile var currentFps: Float = 0f
        private set

    private val permReceiver = object : BroadcastReceiver() {
        override fun onReceive(ctx: Context, intent: Intent) {
            if (intent.action != ACTION_USB_PERM) return
            val dev = if (Build.VERSION.SDK_INT >= 33) {
                intent.getParcelableExtra(UsbManager.EXTRA_DEVICE, UsbDevice::class.java)
            } else {
                @Suppress("DEPRECATION")
                intent.getParcelableExtra(UsbManager.EXTRA_DEVICE)
            }
            val granted = intent.getBooleanExtra(UsbManager.EXTRA_PERMISSION_GRANTED, false)
            if (granted && dev != null) {
                openAndStart(dev)
            } else {
                onStatus("USB permission denied")
            }
        }
    }

    fun start() {
        if (!receiverRegistered) {
            val f = IntentFilter(ACTION_USB_PERM)
            if (Build.VERSION.SDK_INT >= 33) {
                context.registerReceiver(permReceiver, f, Context.RECEIVER_NOT_EXPORTED)
            } else {
                context.registerReceiver(permReceiver, f)
            }
            receiverRegistered = true
        }
        val dev = findP2Pro()
        if (dev == null) {
            onStatus("P2 Pro (0bda:5830) not attached")
            return
        }
        if (usbManager.hasPermission(dev)) {
            openAndStart(dev)
        } else {
            onStatus("Requesting USB permission…")
            val pi = PendingIntent.getBroadcast(
                context, 0, Intent(ACTION_USB_PERM).setPackage(context.packageName),
                PendingIntent.FLAG_MUTABLE
            )
            usbManager.requestPermission(dev, pi)
        }
    }

    fun stop() {
        val w = worker
        if (w != null && w.isAlive) {
            nativeStop()
            w.join(1500)
        }
        worker = null
        connection?.close()
        connection = null
    }

    fun requestStop() {
        if (worker?.isAlive == true) nativeStop()
    }

    fun destroy() {
        stop()
        if (receiverRegistered) {
            try { context.unregisterReceiver(permReceiver) } catch (_: Exception) {}
            receiverRegistered = false
        }
    }

    private fun findP2Pro(): UsbDevice? =
        usbManager.deviceList.values.firstOrNull { it.vendorId == VENDOR_ID && it.productId == PRODUCT_ID }

    private fun openAndStart(dev: UsbDevice) {
        if (worker?.isAlive == true) return
        val conn = usbManager.openDevice(dev)
        if (conn == null) {
            onStatus("openDevice failed")
            return
        }
        // Claim UVC VideoControl and VideoStreaming interfaces (force detach kernel driver if any)
        for (i in 0 until dev.interfaceCount) {
            val intf = dev.getInterface(i)
            if (intf.interfaceClass == UsbConstants.USB_CLASS_VIDEO) {
                conn.claimInterface(intf, true)
            }
        }
        val rawDesc = conn.rawDescriptors
        if (rawDesc == null || rawDesc.isEmpty()) {
            onStatus("rawDescriptors empty")
            conn.close()
            return
        }
        connection = conn
        onStatus("Starting P2 Pro stream…")
        lastFpsTimeNs.set(System.nanoTime())
        fpsCounter.set(0)

        val pixels = IntArray(256 * 192)
        worker = thread(name = "p2uvc", isDaemon = true) {
            val rc = nativeRun(conn.fileDescriptor, rawDesc, directBuf, object : FrameCallback {
                override fun onFrame(width: Int, height: Int, boottimeNs: Long) {
                    val hasTemp = (width == 256 && height == 384)
                    val thH = if (hasTemp) 192 else height
                    val thW = width
                    var tempArr: ShortArray? = null
                    var minC = Float.NaN
                    var maxC = Float.NaN
                    var centerC = Float.NaN

                    val n = thW * thH
                    if (hasTemp) {
                        tempArr = ShortArray(n)
                        val offset = thW * 192 * 2
                        var mn = 65535
                        var mx = 0
                        for (i in 0 until n) {
                            val lo = directBuf.get(offset + i * 2).toInt() and 0xFF
                            val hi = directBuf.get(offset + i * 2 + 1).toInt() and 0xFF
                            val raw = lo or (hi shl 8)
                            tempArr[i] = raw.toShort()
                            if (raw in 10000..45000) {
                                if (raw < mn) mn = raw
                                if (raw > mx) mx = raw
                            }
                        }
                        if (mx > mn) {
                            minC = mn / 64f - 273.15f
                            maxC = mx / 64f - 273.15f
                            val cRaw = tempArr[(thH / 2) * thW + (thW / 2)].toInt() and 0xFFFF
                            centerC = cRaw / 64f - 273.15f
                            val span = (mx - mn).coerceAtLeast(1)
                            for (i in 0 until n) {
                                val raw = tempArr[i].toInt() and 0xFFFF
                                val idx = (((raw - mn) * 255) / span).coerceIn(0, 255)
                                pixels[i] = INFERNO_LUT[idx]
                            }
                        } else {
                            for (i in 0 until n) {
                                val y = directBuf.get(i * 2).toInt() and 0xFF
                                pixels[i] = INFERNO_LUT[y]
                            }
                        }
                    } else {
                        for (i in 0 until n) {
                            val y = directBuf.get(i * 2).toInt() and 0xFF
                            pixels[i] = INFERNO_LUT[y]
                        }
                    }

                    val bmp = Bitmap.createBitmap(thW, thH, Bitmap.Config.ARGB_8888)
                    bmp.setPixels(pixels, 0, thW, 0, 0, thW, thH)

                    val cnt = fpsCounter.incrementAndGet()
                    val now = System.nanoTime()
                    val prev = lastFpsTimeNs.get()
                    if (now - prev >= 1_000_000_000L) {
                        currentFps = cnt * 1e9f / (now - prev).toFloat()
                        fpsCounter.set(0)
                        lastFpsTimeNs.set(now)
                        onStatus(nativeGetStatus())
                    }

                    onFrameReady(
                        ThermalFrame(thW, thH, hasTemp, boottimeNs, bmp, tempArr, minC, centerC, maxC)
                    )
                }
            })
            onStatus("P2 exit rc=$rc: ${nativeGetStatus()}")
            try { conn.close() } catch (_: Exception) {}
            if (connection === conn) connection = null
        }
    }
}
