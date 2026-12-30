package io.github.randomglitch.pixelthermal

import android.content.Context
import android.graphics.Bitmap
import org.json.JSONObject
import kotlin.math.floor

/**
 * Loads calib/pixel9pro_p2_stereo_v1.json from assets and precomputes an undistorted
 * thermal-to-visible remap LUT at preview resolution for any target depth Z.
 */
class StereoCalib private constructor(
    val physicalId: String,
    val calVisW: Int,
    val calVisH: Int,
    val thW: Int,
    val thH: Int,
    private val fxV: Double,
    private val fyV: Double,
    private val cxV: Double,
    private val cyV: Double,
    private val k1V: Double,
    private val k2V: Double,
    private val fxT: Double,
    private val fyT: Double,
    private val cxT: Double,
    private val cyT: Double,
    private val k1T: Double,
    private val k2T: Double,
    private val rt: DoubleArray,   // 3x3 row-major R_th_to_vis^T
    private val rtT: DoubleArray,  // 3-vec R_th_to_vis^T * T_th_to_vis_mm
) {
    companion object {
        fun load(context: Context, assetName: String = "pixel9pro_p2_stereo_v1.json"): StereoCalib {
            val txt = context.assets.open(assetName).bufferedReader().use { it.readText() }
            val j = JSONObject(txt)
            val vs = j.getJSONArray("visible_size")
            val ts = j.getJSONArray("thermal_size")
            val kv = j.getJSONArray("K_vis")
            val dv = j.getJSONArray("D_vis")
            val kt = j.getJSONArray("K_th")
            val dt = j.getJSONArray("D_th")
            val rArr = j.getJSONArray("R_th_to_vis")
            val tArr = j.getJSONArray("T_th_to_vis_mm")

            val r = DoubleArray(9)
            for (row in 0..2) {
                val rRow = rArr.getJSONArray(row)
                for (col in 0..2) r[row * 3 + col] = rRow.getDouble(col)
            }
            val rt = DoubleArray(9)
            for (row in 0..2) for (col in 0..2) rt[row * 3 + col] = r[col * 3 + row]

            val t = DoubleArray(3) { tArr.getDouble(it) }
            val rtT = DoubleArray(3) { row ->
                rt[row * 3] * t[0] + rt[row * 3 + 1] * t[1] + rt[row * 3 + 2] * t[2]
            }

            return StereoCalib(
                physicalId = j.optString("physical_id", "2"),
                calVisW = vs.getInt(0),
                calVisH = vs.getInt(1),
                thW = ts.getInt(0),
                thH = ts.getInt(1),
                fxV = kv.getJSONArray(0).getDouble(0),
                fyV = kv.getJSONArray(1).getDouble(1),
                cxV = kv.getJSONArray(0).getDouble(2),
                cyV = kv.getJSONArray(1).getDouble(2),
                k1V = dv.getDouble(0),
                k2V = if (dv.length() > 1) dv.getDouble(1) else 0.0,
                fxT = kt.getJSONArray(0).getDouble(0),
                fyT = kt.getJSONArray(1).getDouble(1),
                cxT = kt.getJSONArray(0).getDouble(2),
                cyT = kt.getJSONArray(1).getDouble(2),
                k1T = dt.getDouble(0),
                k2T = if (dt.length() > 1) dt.getDouble(1) else 0.0,
                rt = rt,
                rtT = rtT,
            )
        }
    }

    // Cached LUT for (outW, outH, invZMm)
    private var lutW = 0
    private var lutH = 0
    private var lutInvZM = -1f
    private var mapX = FloatArray(0)
    private var mapY = FloatArray(0)

    // Cached normalized undistorted visible rays (xu, yu) for live per-pixel depth warping
    private var rayW = 0
    private var rayH = 0
    private var rayFx = 0.0
    private var rayFy = 0.0
    private var rayCx = 0.0
    private var rayCy = 0.0
    private var rayUndist = false
    private var rayXu = FloatArray(0)
    private var rayYu = FloatArray(0)

    // Reusable buffers to avoid per-frame GC churn
    private var visPx = IntArray(0)
    private var thPx = IntArray(0)
    private var outPx = IntArray(0)
    private var luma = IntArray(0)
    private var depthPx = IntArray(0)
    private var outBmpIdx = 0
    private val outBmps = arrayOfNulls<Bitmap>(2)
    private var depthBmpIdx = 0
    private val depthBmps = arrayOfNulls<Bitmap>(2)

    @Synchronized
    private fun ensureLut(outW: Int, outH: Int, invZM: Float) {
        if (lutW == outW && lutH == outH && kotlin.math.abs(lutInvZM - invZM) < 1e-4f) return
        val n = outW * outH
        if (mapX.size != n) {
            mapX = FloatArray(n)
            mapY = FloatArray(n)
        }
        val sx = calVisW.toDouble() / outW.toDouble()
        val sy = calVisH.toDouble() / outH.toDouble()
        val invD = invZM.toDouble() / 1000.0 // 1 / Z_mm

        // H_norm = R_tv^T - (R_tv^T * T_tv) * [0, 0, 1] / d_mm
        val h00 = rt[0]; val h01 = rt[1]; val h02 = rt[2] - rtT[0] * invD
        val h10 = rt[3]; val h11 = rt[4]; val h12 = rt[5] - rtT[1] * invD
        val h20 = rt[6]; val h21 = rt[7]; val h22 = rt[8] - rtT[2] * invD

        var idx = 0
        for (py in 0 until outH) {
            val vy = (py + 0.5) * sy - 0.5
            val yd = (vy - cyV) / fyV
            for (px in 0 until outW) {
                val vx = (px + 0.5) * sx - 0.5
                val xd = (vx - cxV) / fxV

                // Invert visible radial distortion (k1, k2) via fixed-point iteration
                var xu = xd
                var yu = yd
                for (it in 0 until 5) {
                    val r2 = xu * xu + yu * yu
                    val rad = 1.0 + k1V * r2 + k2V * r2 * r2
                    xu = xd / rad
                    yu = yd / rad
                }

                // Map ray from visible frame to thermal frame at depth Z
                val tz = h20 * xu + h21 * yu + h22
                if (tz <= 1e-4) {
                    mapX[idx] = -1f
                    mapY[idx] = -1f
                    idx++
                    continue
                }
                val txn = (h00 * xu + h01 * yu + h02) / tz
                val tyn = (h10 * xu + h11 * yu + h12) / tz

                // Forward thermal radial distortion (k1, k2)
                val tr2 = txn * txn + tyn * tyn
                val trad = 1.0 + k1T * tr2 + k2T * tr2 * tr2
                val mx = fxT * (txn * trad) + cxT
                val my = fyT * (tyn * trad) + cyT
                if (mx >= 0.0 && mx <= thW - 1.001 && my >= 0.0 && my <= thH - 1.001) {
                    mapX[idx] = mx.toFloat()
                    mapY[idx] = my.toFloat()
                } else {
                    mapX[idx] = -1f
                    mapY[idx] = -1f
                }
                idx++
            }
        }
        lutW = outW
        lutH = outH
        lutInvZM = invZM
    }

    @Synchronized
    private fun ensureRays(outW: Int, outH: Int, fx: Double, fy: Double, cx: Double, cy: Double, useDist: Boolean) {
        if (rayW == outW && rayH == outH && rayFx == fx && rayFy == fy && rayCx == cx && rayCy == cy && rayUndist == useDist) return
        val n = outW * outH
        if (rayXu.size != n) {
            rayXu = FloatArray(n)
            rayYu = FloatArray(n)
        }
        var idx = 0
        for (py in 0 until outH) {
            val yd = (py - cy) / fy
            for (px in 0 until outW) {
                val xd = (px - cx) / fx
                if (useDist) {
                    var xu = xd
                    var yu = yd
                    for (it in 0 until 5) {
                        val r2 = xu * xu + yu * yu
                        val rad = 1.0 + k1V * r2 + k2V * r2 * r2
                        xu = xd / rad
                        yu = yd / rad
                    }
                    rayXu[idx] = xu.toFloat()
                    rayYu[idx] = yu.toFloat()
                } else {
                    rayXu[idx] = xd.toFloat()
                    rayYu[idx] = yd.toFloat()
                }
                idx++
            }
        }
        rayW = outW; rayH = outH
        rayFx = fx; rayFy = fy; rayCx = cx; rayCy = cy; rayUndist = useDist
    }

    /**
     * Per-pixel metric-depth-aware thermal overlay using ARCore DepthMap + live intrinsics.
     * Falls back per pixel to fallbackInvZM where ARCore depth is 0 / out of range.
     */
    @Synchronized
    fun renderWithDepth(
        vis: Bitmap,
        th: Bitmap,
        depth: DepthMap,
        intr: VisIntrinsics?,
        fallbackInvZM: Float,
        alpha: Float,
        msx: Boolean,
        edgeGain: Float,
    ): Bitmap {
        val w = vis.width
        val h = vis.height
        val n = w * h

        val fx: Double; val fy: Double; val cx: Double; val cy: Double; val useDist: Boolean
        if (intr != null && intr.width > 0 && intr.height > 0) {
            val sx = w.toDouble() / intr.width.toDouble()
            val sy = h.toDouble() / intr.height.toDouble()
            fx = intr.fx * sx
            fy = intr.fy * sy
            cx = intr.cx * sx
            cy = intr.cy * sy
            // ARCore imageIntrinsics approximates pinhole without distortion; only invert D_vis if focal length matches calibrated lens crop
            val calRatio = (fx / (fxV * w / calVisW))
            useDist = calRatio in 0.92..1.08 && !intr.isUndistorted
        } else {
            val sx = w.toDouble() / calVisW.toDouble()
            val sy = h.toDouble() / calVisH.toDouble()
            fx = fxV * sx; fy = fyV * sy; cx = cxV * sx; cy = cyV * sy
            useDist = true
        }
        ensureRays(w, h, fx, fy, cx, cy, useDist)

        if (visPx.size != n) {
            visPx = IntArray(n)
            outPx = IntArray(n)
            luma = IntArray(n)
        }
        val tw = th.width
        val thHeight = th.height
        if (thPx.size != tw * thHeight) thPx = IntArray(tw * thHeight)
        vis.getPixels(visPx, 0, w, 0, 0, w, h)
        th.getPixels(thPx, 0, tw, 0, 0, tw, thHeight)

        if (msx) {
            for (i in 0 until n) {
                val c = visPx[i]
                luma[i] = (((c ushr 16) and 0xFF) * 77 + ((c ushr 8) and 0xFF) * 150 + (c and 0xFF) * 29) ushr 8
            }
        }

        val r0 = rt[0].toFloat(); val r1 = rt[1].toFloat(); val r2 = rt[2].toFloat()
        val r3 = rt[3].toFloat(); val r4 = rt[4].toFloat(); val r5 = rt[5].toFloat()
        val r6 = rt[6].toFloat(); val r7 = rt[7].toFloat(); val r8 = rt[8].toFloat()
        val t0 = rtT[0].toFloat(); val t1 = rtT[1].toFloat(); val t2 = rtT[2].toFloat()
        val fxTf = fxT.toFloat(); val fyTf = fyT.toFloat(); val cxTf = cxT.toFloat(); val cyTf = cyT.toFloat()
        val k1Tf = k1T.toFloat(); val k2Tf = k2T.toFloat()

        val dw = depth.width
        val dh = depth.height
        val dArr = depth.depthMm
        val u0 = depth.u0; val v0 = depth.v0
        val duDx = depth.duDx; val dvDx = depth.dvDx
        val duDy = depth.duDy; val dvDy = depth.dvDy
        val invW = 1f / w.toFloat()
        val invH = 1f / h.toFloat()
        val fbInvD = fallbackInvZM / 1000f

        val a = (alpha * 256f).toInt().coerceIn(0, 256)
        val ia = 256 - a
        val gain = edgeGain * 1.4f
        val maxX = thW - 1.001f
        val maxY = thH - 1.001f

        for (py in 0 until h) {
            val rowOff = py * w
            val yUp = if (py > 0) rowOff - w else rowOff
            val yDn = if (py < h - 1) rowOff + w else rowOff
            val ny = (py + 0.5f) * invH
            val rowU = u0 + ny * duDy
            val rowV = v0 + ny * dvDy
            for (px in 0 until w) {
                val i = rowOff + px
                val nx = (px + 0.5f) * invW
                val u = rowU + nx * duDx
                val v = rowV + nx * dvDx
                val dx = (u * dw).toInt()
                val dy = (v * dh).toInt()
                val mm = if (dx in 0 until dw && dy in 0 until dh) dArr[dy * dw + dx] else 0
                val invD = if (mm in 250..25000) (1f / mm.toFloat()) else fbInvD

                val xu = rayXu[i]
                val yu = rayYu[i]
                val tz = r6 * xu + r7 * yu + (r8 - t2 * invD)
                val vc = visPx[i]
                var valid = false
                var mx = -1f
                var my = -1f
                if (tz > 1e-4f) {
                    val txn = (r0 * xu + r1 * yu + (r2 - t0 * invD)) / tz
                    val tyn = (r3 * xu + r4 * yu + (r5 - t1 * invD)) / tz
                    val tr2 = txn * txn + tyn * tyn
                    val trad = 1f + k1Tf * tr2 + k2Tf * tr2 * tr2
                    mx = fxTf * (txn * trad) + cxTf
                    my = fyTf * (tyn * trad) + cyTf
                    valid = mx >= 0f && mx <= maxX && my >= 0f && my <= maxY
                }
                if (!valid) {
                    outPx[i] = if (msx) {
                        val l = (((vc ushr 16) and 0xFF) * 77 + ((vc ushr 8) and 0xFF) * 150 + (vc and 0xFF) * 29) ushr 9
                        (0xFF shl 24) or (l shl 16) or (l shl 8) or l
                    } else vc
                    continue
                }
                val x0 = floor(mx).toInt()
                val y0 = floor(my).toInt()
                val ffx = mx - x0
                val ffy = my - y0
                val base = y0 * tw + x0
                val c00 = thPx[base]; val c10 = thPx[base + 1]
                val c01 = thPx[base + tw]; val c11 = thPx[base + tw + 1]
                val w00 = (1f - ffx) * (1f - ffy); val w10 = ffx * (1f - ffy)
                val w01 = (1f - ffx) * ffy; val w11 = ffx * ffy
                val tr = (((c00 ushr 16) and 0xFF) * w00 + ((c10 ushr 16) and 0xFF) * w10 +
                    ((c01 ushr 16) and 0xFF) * w01 + ((c11 ushr 16) and 0xFF) * w11).toInt()
                val tg = (((c00 ushr 8) and 0xFF) * w00 + ((c10 ushr 8) and 0xFF) * w10 +
                    ((c01 ushr 8) and 0xFF) * w01 + ((c11 ushr 8) and 0xFF) * w11).toInt()
                val tb = ((c00 and 0xFF) * w00 + (c10 and 0xFF) * w10 +
                    (c01 and 0xFF) * w01 + (c11 and 0xFF) * w11).toInt()
                if (msx) {
                    val xL = if (px > 0) px - 1 else px
                    val xR = if (px < w - 1) px + 1 else px
                    val avg = (luma[yUp + xL] + luma[yUp + px] + luma[yUp + xR] +
                        luma[rowOff + xL] + luma[rowOff + xR] +
                        luma[yDn + xL] + luma[yDn + px] + luma[yDn + xR]) ushr 3
                    val hp = ((luma[i] - avg) * gain).toInt()
                    outPx[i] = (0xFF shl 24) or
                        ((tr + hp).coerceIn(0, 255) shl 16) or
                        ((tg + hp).coerceIn(0, 255) shl 8) or
                        (tb + hp).coerceIn(0, 255)
                } else {
                    val vr = (vc ushr 16) and 0xFF; val vg = (vc ushr 8) and 0xFF; val vb = vc and 0xFF
                    outPx[i] = (0xFF shl 24) or
                        (((vr * ia + tr * a) ushr 8) shl 16) or
                        (((vg * ia + tg * a) ushr 8) shl 8) or
                        ((vb * ia + tb * a) ushr 8)
                }
            }
        }

        val cxi = w / 2; val cyi = h / 2
        val cyan = 0xFF00FFFF.toInt()
        for (d in -8..8) {
            if (cxi + d in 0 until w) outPx[cyi * w + cxi + d] = cyan
            if (cyi + d in 0 until h) outPx[(cyi + d) * w + cxi] = cyan
        }
        outBmpIdx = 1 - outBmpIdx
        val bmp = outBmps[outBmpIdx]?.takeIf { it.width == w && it.height == h }
            ?: Bitmap.createBitmap(w, h, Bitmap.Config.ARGB_8888).also { outBmps[outBmpIdx] = it }
        bmp.setPixels(outPx, 0, w, 0, 0, w, h)
        return bmp
    }

    /** Visualizes an ARCore DepthMap in Inferno colors mapped to the image frame (near = bright). */
    @Synchronized
    fun renderDepthBitmap(depth: DepthMap, outW: Int = 320, outH: Int = 240): Bitmap {
        val n = outW * outH
        if (depthPx.size != n) depthPx = IntArray(n)
        val dw = depth.width; val dh = depth.height; val dArr = depth.depthMm
        val u0 = depth.u0; val v0 = depth.v0
        val duDx = depth.duDx; val dvDx = depth.dvDx
        val duDy = depth.duDy; val dvDy = depth.dvDy
        val lut = P2ProUvc.INFERNO_LUT
        for (py in 0 until outH) {
            val ny = (py + 0.5f) / outH
            val rowU = u0 + ny * duDy; val rowV = v0 + ny * dvDy
            val off = py * outW
            for (px in 0 until outW) {
                val nx = (px + 0.5f) / outW
                val dx = ((rowU + nx * duDx) * dw).toInt()
                val dy = ((rowV + nx * dvDx) * dh).toInt()
                val mm = if (dx in 0 until dw && dy in 0 until dh) dArr[dy * dw + dx] else 0
                if (mm <= 0) {
                    depthPx[off + px] = 0xFF101020.toInt()
                } else {
                    // Map 0.3m..5.0m via inverse depth so near objects stand out cleanly
                    val inv = (1000f / mm.coerceAtLeast(300).toFloat() - 0.2f) / (3.33f - 0.2f)
                    val idx = (inv * 255f).toInt().coerceIn(0, 255)
                    depthPx[off + px] = lut[idx]
                }
            }
        }
        val cxi = outW / 2; val cyi = outH / 2
        val cyan = 0xFF00FFFF.toInt()
        for (d in -6..6) {
            depthPx[cyi * outW + cxi + d] = cyan
            depthPx[(cyi + d) * outW + cxi] = cyan
        }
        depthBmpIdx = 1 - depthBmpIdx
        val bmp = depthBmps[depthBmpIdx]?.takeIf { it.width == outW && it.height == outH }
            ?: Bitmap.createBitmap(outW, outH, Bitmap.Config.ARGB_8888).also { depthBmps[depthBmpIdx] = it }
        bmp.setPixels(depthPx, 0, outW, 0, 0, outW, outH)
        return bmp
    }

    /**
     * Renders an undistorted thermal blend or MSX high-pass edge overlay into a reusable Bitmap.
     * @param invZM  1 / depth_meters (0f = infinity, 1f = 1.0 m, 2.5f = 0.4 m)
     * @param alpha  thermal opacity in blend mode (0..1)
     * @param msx    true = thermal + visible high-pass MSX edges; false = alpha blend on visible
     * @param edgeGain  MSX edge strength multiplier (0..2.5)
     */
    @Synchronized
    fun render(
        vis: Bitmap,
        th: Bitmap,
        invZM: Float,
        alpha: Float,
        msx: Boolean,
        edgeGain: Float,
    ): Bitmap {
        val w = vis.width
        val h = vis.height
        val n = w * h
        ensureLut(w, h, invZM)

        if (visPx.size != n) {
            visPx = IntArray(n)
            outPx = IntArray(n)
            luma = IntArray(n)
        }
        val tw = th.width
        val thHeight = th.height
        if (thPx.size != tw * thHeight) thPx = IntArray(tw * thHeight)

        vis.getPixels(visPx, 0, w, 0, 0, w, h)
        th.getPixels(thPx, 0, tw, 0, 0, tw, thHeight)

        if (msx) {
            for (i in 0 until n) {
                val c = visPx[i]
                val r = (c ushr 16) and 0xFF
                val g = (c ushr 8) and 0xFF
                val b = c and 0xFF
                luma[i] = (r * 77 + g * 150 + b * 29) ushr 8
            }
        }

        val a = (alpha * 256f).toInt().coerceIn(0, 256)
        val ia = 256 - a
        val gain = (edgeGain * 1.4f)

        for (py in 0 until h) {
            val rowOff = py * w
            val yUp = if (py > 0) rowOff - w else rowOff
            val yDn = if (py < h - 1) rowOff + w else rowOff
            for (px in 0 until w) {
                val i = rowOff + px
                val mx = mapX[i]
                val vc = visPx[i]
                if (mx < 0f) {
                    // Outside P2 Pro FOV: show dimmed visible so the thermal window edge reads clearly
                    val vr = ((vc ushr 16) and 0xFF)
                    val vg = ((vc ushr 8) and 0xFF)
                    val vb = (vc and 0xFF)
                    outPx[i] = if (msx) {
                        val l = (vr * 77 + vg * 150 + vb * 29) ushr 9 // dark monochrome context
                        (0xFF shl 24) or (l shl 16) or (l shl 8) or l
                    } else {
                        vc
                    }
                    continue
                }
                val my = mapY[i]
                val x0 = floor(mx).toInt()
                val y0 = floor(my).toInt()
                val fx = mx - x0
                val fy = my - y0
                val base = y0 * tw + x0
                val c00 = thPx[base]
                val c10 = thPx[base + 1]
                val c01 = thPx[base + tw]
                val c11 = thPx[base + tw + 1]
                val w00 = (1f - fx) * (1f - fy)
                val w10 = fx * (1f - fy)
                val w01 = (1f - fx) * fy
                val w11 = fx * fy
                val tr = (((c00 ushr 16) and 0xFF) * w00 + ((c10 ushr 16) and 0xFF) * w10 +
                    ((c01 ushr 16) and 0xFF) * w01 + ((c11 ushr 16) and 0xFF) * w11).toInt()
                val tg = (((c00 ushr 8) and 0xFF) * w00 + ((c10 ushr 8) and 0xFF) * w10 +
                    ((c01 ushr 8) and 0xFF) * w01 + ((c11 ushr 8) and 0xFF) * w11).toInt()
                val tb = ((c00 and 0xFF) * w00 + (c10 and 0xFF) * w10 +
                    (c01 and 0xFF) * w01 + (c11 and 0xFF) * w11).toInt()

                if (msx) {
                    val xL = if (px > 0) px - 1 else px
                    val xR = if (px < w - 1) px + 1 else px
                    val avg = (luma[yUp + xL] + luma[yUp + px] + luma[yUp + xR] +
                        luma[rowOff + xL] + luma[rowOff + xR] +
                        luma[yDn + xL] + luma[yDn + px] + luma[yDn + xR]) ushr 3
                    val hp = ((luma[i] - avg) * gain).toInt()
                    val r = (tr + hp).coerceIn(0, 255)
                    val g = (tg + hp).coerceIn(0, 255)
                    val b = (tb + hp).coerceIn(0, 255)
                    outPx[i] = (0xFF shl 24) or (r shl 16) or (g shl 8) or b
                } else {
                    val vr = (vc ushr 16) and 0xFF
                    val vg = (vc ushr 8) and 0xFF
                    val vb = vc and 0xFF
                    val r = (vr * ia + tr * a) ushr 8
                    val g = (vg * ia + tg * a) ushr 8
                    val b = (vb * ia + tb * a) ushr 8
                    outPx[i] = (0xFF shl 24) or (r shl 16) or (g shl 8) or b
                }
            }
        }

        // Crosshair at image center
        val cx = w / 2
        val cy = h / 2
        val cyan = 0xFF00FFFF.toInt()
        for (d in -8..8) {
            if (cx + d in 0 until w) outPx[cy * w + cx + d] = cyan
            if (cy + d in 0 until h) outPx[(cy + d) * w + cx] = cyan
        }

        outBmpIdx = 1 - outBmpIdx
        val bmp = outBmps[outBmpIdx]?.takeIf { it.width == w && it.height == h }
            ?: Bitmap.createBitmap(w, h, Bitmap.Config.ARGB_8888).also { outBmps[outBmpIdx] = it }
        bmp.setPixels(outPx, 0, w, 0, 0, w, h)
        return bmp
    }
}
