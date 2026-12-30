package io.github.randomglitch.thermalpod

import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import org.json.JSONArray
import org.json.JSONObject
import java.util.concurrent.TimeUnit

data class LatLon(val lat: Double, val lon: Double)

/** One battery's worth of flying: the path in flying order plus the Litchi CSV for it. */
data class Part(val minutes: Double, val waypoints: Int, val path: List<LatLon>, val csv: String)

data class PlanResult(
    val outlines: List<List<LatLon>>,
    val parts: List<Part>,
    val notes: List<String>,
    val facts: List<String>,
    val source: String,
)

/** What the person chose; the server does all the planning, the app only sends this and the outlines. */
data class Settings(
    val kind: String = "solar",          // solar | building
    val preset: String = "screening",    // screening | roof
    val roofHeightM: Double = 0.0,
    val cmPerPixel: Double? = null,
    val radiusM: Double = 100.0,
)

class ApiError(message: String) : Exception(message)

/** One session held by the pod; [pulled] = already copied to the server and verified. */
data class PodSession(val name: String, val files: Int, val bytes: Long, val active: Boolean, val pulled: Boolean)

/** The server's QA verdict on one pulled session: [verdict] is OK, WARN or FAIL; [findings] are the reasons, worst first. */
data class SessionQa(val name: String, val verdict: String, val findings: List<String>)

/** The server's pull job: what it is on now and what it has finished. [error] is set when the last pull stopped early. */
data class Place(val name: String, val lat: Double, val lon: Double, val exact: Boolean)
data class IngestState(val running: Boolean, val session: String?, val file: Int, val files: Int, val done: List<String>, val error: String?)

class Api(private val baseUrl: String) {
    private val http = OkHttpClient.Builder()
        .connectTimeout(8, TimeUnit.SECONDS)
        .readTimeout(240, TimeUnit.SECONDS)      // the server may wait on Overpass (2 tries x 3 mirrors x 30 s)
        .build()

    /** [at] with no [outlines] = look up what is mapped there; with outlines = re-plan exactly those. */
    suspend fun plan(at: LatLon?, s: Settings, outlines: List<List<LatLon>>?): PlanResult = withContext(Dispatchers.IO) {
        val req = JSONObject()
            .put("kind", s.kind).put("preset", s.preset).put("roof_height_m", s.roofHeightM)
            .put("radius_m", s.radiusM)
        s.cmPerPixel?.let { req.put("cm_per_pixel", it) }
        if (outlines != null) req.put("outlines", toGeoJson(outlines))
        else if (at != null) req.put("lat", at.lat).put("lon", at.lon)
        parse(JSONObject(call("/plan", req)))
    }

    /** Places matching [q]. [Place.exact] is false when only the street was found (the house number is not in the map data). */
    suspend fun geocode(q: String): List<Place> = withContext(Dispatchers.IO) {
        parsePlaces(JSONObject(call("/geocode?q=" + java.net.URLEncoder.encode(q, "UTF-8"), null)).getJSONArray("results"))
    }

    suspend fun podSessions(pod: String): List<PodSession> = withContext(Dispatchers.IO) {
        parseSessions(JSONArray(call("/ingest/sessions?pod=" + java.net.URLEncoder.encode(pod, "UTF-8"), null)))
    }

    /** QA verdicts of the sessions already on the server, by session name. */
    suspend fun sessionQa(): Map<String, SessionQa> = withContext(Dispatchers.IO) {
        parseQa(JSONObject(call("/sessions/qa", null))).associateBy { it.name }
    }

    /** Starts a pull of every finished session not yet on the server. 409 (one already running) is not an error: the state comes back. */
    suspend fun ingestStart(pod: String): IngestState = withContext(Dispatchers.IO) {
        parseIngest(JSONObject(call("/ingest", JSONObject().put("pod", pod), okCodes = setOf(409))))
    }

    suspend fun ingestStatus(): IngestState = withContext(Dispatchers.IO) { parseIngest(JSONObject(call("/ingest", null))) }

    /** GET when [body] is null, else POST of it as JSON. -> the response text; throws [ApiError] with the server's own message. */
    private fun call(path: String, body: JSONObject?, okCodes: Set<Int> = emptySet()): String {
        val b = Request.Builder().url(baseUrl.trimEnd('/') + path)
        val r = (if (body == null) b.get() else b.post(body.toString().toRequestBody("application/json".toMediaType()))).build()
        try {
            http.newCall(r).execute().use { resp ->
                val text = resp.body?.string().orEmpty()
                if (!resp.isSuccessful && resp.code !in okCodes) {
                    throw ApiError(runCatching { JSONObject(text).getString("error") }.getOrDefault("server said ${resp.code}"))
                }
                return text
            }
        } catch (e: java.io.IOException) {
            throw ApiError("cannot reach $baseUrl (${e.message})")
        }
    }

    companion object {
        fun parsePlaces(a: JSONArray) = (0 until a.length()).map {
            val o = a.getJSONObject(it)
            Place(o.getString("name"), o.getDouble("lat"), o.getDouble("lon"), o.optBoolean("exact", true))
        }

        fun parseSessions(a: JSONArray) = (0 until a.length()).map {
            val o = a.getJSONObject(it)
            PodSession(o.getString("name"), o.getInt("files"), o.getLong("bytes"), o.getBoolean("active"), o.optBoolean("pulled"))
        }

        fun parseQa(o: JSONObject): List<SessionQa> {
            val a = o.getJSONArray("sessions")
            return (0 until a.length()).map {
                val r = a.getJSONObject(it)
                val f = r.getJSONArray("findings")          // each finding is [level, text]
                val order = listOf("FAIL", "WARN")
                val items = (0 until f.length()).map { i -> f.getJSONArray(i).let { x -> x.getString(0) to x.getString(1) } }
                SessionQa(r.getString("name"), r.getString("verdict"), items.sortedBy { (l, _) -> order.indexOf(l).let { n -> if (n < 0) 9 else n } }.map { (_, t) -> t })
            }
        }

        fun parseIngest(o: JSONObject) = IngestState(
            o.optBoolean("running"), o.optString("session").ifEmpty { null }, o.optInt("file"), o.optInt("files"),
            o.optJSONArray("done")?.let { a -> (0 until a.length()).map { a.getString(it) } }.orEmpty(),
            if (o.isNull("error")) null else o.optString("error").ifEmpty { null })

        fun toGeoJson(polys: List<List<LatLon>>): JSONObject {
            val feats = JSONArray()
            for (p in polys) {
                val ring = JSONArray()
                for (q in p + p.first()) ring.put(JSONArray().put(q.lon).put(q.lat))   // GeoJSON is lon,lat and closed
                feats.put(JSONObject().put("type", "Feature").put("properties", JSONObject())
                    .put("geometry", JSONObject().put("type", "Polygon").put("coordinates", JSONArray().put(ring))))
            }
            return JSONObject().put("type", "FeatureCollection").put("features", feats)
        }

        fun parse(j: JSONObject): PlanResult {
            val outlines = ArrayList<List<LatLon>>()
            val feats = j.getJSONObject("outlines").getJSONArray("features")
            for (i in 0 until feats.length()) {
                val ring = feats.getJSONObject(i).getJSONObject("geometry").getJSONArray("coordinates").getJSONArray(0)
                val pts = (0 until ring.length()).map { ring.getJSONArray(it).let { c -> LatLon(c.getDouble(1), c.getDouble(0)) } }
                outlines += if (pts.size > 1 && pts.first() == pts.last()) pts.dropLast(1) else pts
            }
            val notes = j.optJSONArray("notes")?.let { a -> (0 until a.length()).map { a.getString(it) } }.orEmpty()
            val plan = j.optJSONObject("plan")
            val parts = plan?.getJSONArray("parts")?.let { a ->
                (0 until a.length()).map { i ->
                    val o = a.getJSONObject(i)
                    val path = o.getJSONArray("path")
                    Part(o.getDouble("minutes"), o.getInt("waypoints"),
                        (0 until path.length()).map { path.getJSONArray(it).let { c -> LatLon(c.getDouble(0), c.getDouble(1)) } },
                        o.getString("csv"))
                }
            }.orEmpty()
            val facts = ArrayList<String>()
            if (plan != null) {
                val s = plan.getJSONObject("summary")
                facts += "${s.getDouble("thermal_cm_per_pixel")} cm/pixel at ${plan.getDouble("height_above_surface_m")} m above the surface"
                facts += "${plan.getDouble("speed_mps")} m/s, ${s.getInt("lines")} lines, ${s.getDouble("path_km")} km"
                facts += "${plan.getInt("batteries")} batteries, ${s.getDouble("minutes_total")} min in the air"
            }
            return PlanResult(outlines, parts, notes, facts, j.optString("source"))
        }
    }
}
