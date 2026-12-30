package io.github.randomglitch.thermalpod

import android.content.Context
import android.content.Intent
import android.graphics.Color as AColor
import android.Manifest
import android.os.Bundle
import androidx.activity.result.contract.ActivityResultContracts
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.gestures.detectTapGestures
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clipToBounds
import androidx.compose.ui.unit.dp
import androidx.compose.ui.viewinterop.AndroidView
import androidx.core.content.FileProvider
import kotlinx.coroutines.launch
import org.osmdroid.config.Configuration
import org.osmdroid.events.MapEventsReceiver
import org.osmdroid.tileprovider.MapTileProviderBasic
import org.osmdroid.tileprovider.tilesource.OnlineTileSourceBase
import org.osmdroid.tileprovider.tilesource.TileSourceFactory
import org.osmdroid.util.MapTileIndex
import org.osmdroid.util.BoundingBox
import org.osmdroid.util.GeoPoint
import org.osmdroid.views.MapView
import org.osmdroid.views.overlay.TilesOverlay
import org.osmdroid.views.overlay.MapEventsOverlay
import org.osmdroid.views.overlay.Polygon
import org.osmdroid.views.overlay.Polyline
import java.io.File

/** Esri World Imagery: the satellite layer for seeing panels. Needs attribution; Check Esri's licensing terms before any commercial use. */
private val SATELLITE = object : OnlineTileSourceBase("EsriWorldImagery", 0, 19, 256, "",
    arrayOf("https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/")) {
    override fun getTileURLString(t: Long) = baseUrl + MapTileIndex.getZoom(t) + "/" + MapTileIndex.getY(t) + "/" + MapTileIndex.getX(t)
}

/** Transparent Esri reference tiles (road names, places) that sit on top of the imagery. Same terms question as [SATELLITE]. */
private fun esriLabels(name: String, service: String) = object : OnlineTileSourceBase(name, 0, 19, 256, ".png",
    arrayOf("https://server.arcgisonline.com/ArcGIS/rest/services/$service/MapServer/tile/")) {
    override fun getTileURLString(t: Long) = baseUrl + MapTileIndex.getZoom(t) + "/" + MapTileIndex.getY(t) + "/" + MapTileIndex.getX(t)
}

private const val MAX_ZOOM = 21.0       // Esri serves nothing finer than 19 (20+ often returns "no data" tiles in regional areas): 20-21 enlarge it, a blur but easier to tap corners on

private const val DEFAULT_SERVER = "http://192.0.2.1:8830"         // placeholder planner server; configure in the app
private val DEFAULT_CENTER = GeoPoint(0.0, 0.0)
private val PART_COLOURS = intArrayOf(0xFFE53935.toInt(), 0xFF43A047.toInt(), 0xFF8E24AA.toInt(), 0xFFFB8C00.toInt(), 0xFF00ACC1.toInt())

class MainActivity : ComponentActivity() {
    private lateinit var pod: PodLink
    private val blePermissions = registerForActivityResult(ActivityResultContracts.RequestMultiplePermissions()) { granted ->
        if (granted.values.all { it }) pod.connect()
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        Configuration.getInstance().apply {
            userAgentValue = packageName                      // OSM's tile policy wants an identifying agent
            osmdroidBasePath = File(cacheDir, "osmdroid"); osmdroidTileCache = File(cacheDir, "osmdroid/tiles")
        }
        pod = PodLink(applicationContext)
        setContent { MaterialTheme(colorScheme = lightColorScheme()) { Surface { Tabs() } } }
    }

    override fun onDestroy() { pod.disconnect(); super.onDestroy() }

    @Composable
    private fun Tabs() {
        var tab by remember { mutableStateOf(0) }
        Column(Modifier.fillMaxSize().windowInsetsPadding(WindowInsets.systemBars)) {      // edge-to-edge at targetSdk 35
            TabRow(tab) {
                Tab(tab == 0, { tab = 0 }, text = { Text("Plan") })
                Tab(tab == 1, { tab = 1 }, text = { Text("Pod") })
                Tab(tab == 2, { tab = 2 }, text = { Text("Flights") })
                Tab(tab == 3, { tab = 3 }, text = { Text("Live") })
            }
            Box(Modifier.weight(1f).fillMaxWidth()) {
                App()                    // stays composed under the Pod tab so the plan and map survive a tab switch
                if (tab == 1) Surface(Modifier.fillMaxSize().pointerInput(Unit) { detectTapGestures { } }) {
                    PodScreen(pod) { blePermissions.launch(arrayOf(Manifest.permission.BLUETOOTH_SCAN, Manifest.permission.BLUETOOTH_CONNECT)) }
                }
                if (tab == 2) Surface(Modifier.fillMaxSize().pointerInput(Unit) { detectTapGestures { } }) {
                    val prefs = remember { getSharedPreferences("thermalpod", Context.MODE_PRIVATE) }
                    FlightsScreen({ prefs.getString("server", DEFAULT_SERVER)!! }, prefs)      // the server the Plan tab last used
                }
                if (tab == 3) Surface(Modifier.fillMaxSize().pointerInput(Unit) { detectTapGestures { } }) {
                    LiveScreen(remember { getSharedPreferences("thermalpod", Context.MODE_PRIVATE) })
                }
            }
        }
    }

    private fun shareCsv(name: String, csv: String) {
        val dir = File(cacheDir, "missions").apply { mkdirs() }
        val f = File(dir, name).apply { writeText(csv) }
        val uri = FileProvider.getUriForFile(this, "io.github.randomglitch.thermalpod.files", f)
        startActivity(Intent.createChooser(Intent(Intent.ACTION_SEND).setType("text/csv").putExtra(Intent.EXTRA_STREAM, uri)
            .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION), "Send mission"))
    }

    @Composable
    private fun App() {
        val prefs = remember { getSharedPreferences("thermalpod", Context.MODE_PRIVATE) }
        val scope = rememberCoroutineScope()
        var server by remember { mutableStateOf(prefs.getString("server", DEFAULT_SERVER)!!) }
        var kind by remember { mutableStateOf("solar") }
        var preset by remember { mutableStateOf("screening") }
        var roof by remember { mutableStateOf("0") }
        var cm by remember { mutableStateOf("") }
        var radius by remember { mutableStateOf("100") }

        var point by remember { mutableStateOf<LatLon?>(null) }
        var polys by remember { mutableStateOf(listOf<List<LatLon>>()) }
        var result by remember { mutableStateOf<PlanResult?>(null) }
        var drawing by remember { mutableStateOf(false) }
        var draft by remember { mutableStateOf(listOf<LatLon>()) }
        var selected by remember { mutableStateOf(-1) }
        var busy by remember { mutableStateOf(false) }
        var error by remember { mutableStateOf<String?>(null) }
        var fit by remember { mutableStateOf(0) }
        var query by remember { mutableStateOf("") }
        var places by remember { mutableStateOf(listOf<Place>()) }
        var goTo by remember { mutableStateOf<Triple<Int, GeoPoint, Double>?>(null) }      // (counter, where, zoom): a new counter recentres the map
        val wentTo = remember { intArrayOf(0) }
        val ctx = androidx.compose.ui.platform.LocalContext.current
        // built once: a TilesOverlay owns a tile cache and a download queue, rebuilding it on every redraw would refetch every label
        val labelOverlays = remember {
            listOf("Reference/World_Boundaries_and_Places", "Reference/World_Transportation").map {
                TilesOverlay(MapTileProviderBasic(ctx, esriLabels(it.substringAfter("/"), it)), ctx).apply {
                    loadingBackgroundColor = AColor.TRANSPARENT; loadingLineColor = AColor.TRANSPARENT
                }
            }
        }
        var labels by remember { mutableStateOf(prefs.getBoolean("labels", true)) }
        var satellite by remember { mutableStateOf(prefs.getBoolean("satellite", true)) }      // panels are visible from above, a street map hides them

        fun search() {
            busy = true; error = null
            scope.launch {
                try {
                    places = Api(server).geocode(query)
                    if (places.isEmpty()) error = "Nothing found for \"$query\""
                    else places.first().let { goTo = Triple((goTo?.first ?: 0) + 1, GeoPoint(it.lat, it.lon), if (it.exact) 19.0 else 18.0) }
                } catch (e: ApiError) { error = e.message } finally { busy = false }
            }
        }

        fun settings() = Settings(kind, preset, roof.toDoubleOrNull() ?: 0.0, cm.toDoubleOrNull(), radius.toDoubleOrNull() ?: 100.0)

        fun run(at: LatLon?, outlines: List<List<LatLon>>?) {
            prefs.edit().putString("server", server).apply()
            busy = true; error = null
            scope.launch {
                try {
                    val r = Api(server).plan(at, settings(), outlines)
                    result = r
                    if (outlines == null) { polys = r.outlines; selected = -1; fit++ }
                } catch (e: ApiError) { error = e.message } finally { busy = false }
            }
        }

        Row(Modifier.fillMaxSize()) {
            Box(Modifier.weight(1f).fillMaxHeight().clipToBounds()) {      // osmdroid draws outside its bounds otherwise
                AndroidView(factory = { ctx ->
                    MapView(ctx).apply {
                        setTileSource(TileSourceFactory.MAPNIK); setMultiTouchControls(true)
                        minZoomLevel = 3.0; maxZoomLevel = MAX_ZOOM       // past 19 osmdroid only enlarges the last real tile: a blur, not detail
                        controller.setZoom(17.0); controller.setCenter(DEFAULT_CENTER)
                    }
                }, modifier = Modifier.fillMaxSize(), update = { map ->
                    val keepFit = map.tag as? Int
                    map.setTileSource(if (satellite) SATELLITE else TileSourceFactory.MAPNIK)
                    map.overlays.clear()
                    if (satellite && labels) map.overlays.addAll(labelOverlays)      // under the outlines and the flight path
                    map.overlays.add(MapEventsOverlay(object : MapEventsReceiver {
                        override fun singleTapConfirmedHelper(p: GeoPoint): Boolean {
                            val q = LatLon(p.latitude, p.longitude)
                            if (drawing) draft = draft + q else { point = q; selected = -1 }
                            return true
                        }
                        override fun longPressHelper(p: GeoPoint) = false
                    }))
                    polys.forEachIndexed { i, ring ->
                        map.overlays.add(Polygon(map).apply {
                            points = ring.map { GeoPoint(it.lat, it.lon) }
                            val sel = i == selected
                            fillPaint.color = if (sel) 0x66FFEB3B else 0x55FF9800
                            outlinePaint.color = if (sel) AColor.YELLOW else 0xFFEF6C00.toInt(); outlinePaint.strokeWidth = if (sel) 5f else 2f
                            setOnClickListener { _, _, _ -> if (!drawing) selected = i; true }
                        })
                    }
                    result?.parts?.forEachIndexed { i, part ->
                        map.overlays.add(Polyline(map).apply {
                            setPoints(part.path.map { GeoPoint(it.lat, it.lon) })
                            outlinePaint.color = PART_COLOURS[i % PART_COLOURS.size]; outlinePaint.strokeWidth = 4f
                        })
                    }
                    if (draft.isNotEmpty()) map.overlays.add(Polyline(map).apply {
                        setPoints((draft + (if (draft.size > 2) listOf(draft.first()) else emptyList())).map { GeoPoint(it.lat, it.lon) })
                        outlinePaint.color = AColor.BLUE; outlinePaint.strokeWidth = 4f
                    })
                    (draft + listOfNotNull(point.takeIf { !drawing })).forEach { q ->
                        map.overlays.add(Polygon(map).apply {
                            points = Polygon.pointsAsCircle(GeoPoint(q.lat, q.lon), 1.5)
                            fillPaint.color = AColor.BLUE; outlinePaint.color = AColor.WHITE
                        })
                    }
                    goTo?.let { (n, p, z) -> if (n != wentTo[0]) { wentTo[0] = n; map.controller.setZoom(z); map.controller.setCenter(p) } }
                    if (fit != keepFit) {
                        val all = polys.flatten()
                        if (all.isNotEmpty()) {
                            val box = BoundingBox.fromGeoPoints(all.map { GeoPoint(it.lat, it.lon) })
                            map.post { map.zoomToBoundingBox(box.increaseByScale(1.3f), true) }
                        }
                        map.tag = fit
                    }
                    map.invalidate()
                })
                Text(if (satellite) "Imagery © Esri, Maxar, Earthstar Geographics · outlines © OpenStreetMap contributors" else "© OpenStreetMap contributors",
                    Modifier.align(Alignment.BottomStart).padding(4.dp), style = MaterialTheme.typography.labelSmall,
                    color = if (satellite) androidx.compose.ui.graphics.Color.White else androidx.compose.ui.graphics.Color.Unspecified)
                if (satellite) OutlinedButton({ labels = !labels; prefs.edit().putBoolean("labels", labels).apply() },
                    Modifier.align(Alignment.TopEnd).padding(top = 56.dp, end = 8.dp), colors = ButtonDefaults.outlinedButtonColors(containerColor = androidx.compose.ui.graphics.Color.White)) {
                    Text(if (labels) "Hide names" else "Show names")
                }
                Button({ satellite = !satellite; prefs.edit().putBoolean("satellite", satellite).apply() }, Modifier.align(Alignment.TopEnd).padding(8.dp)) {
                    Text(if (satellite) "Map" else "Satellite")
                }
            }
            Column(Modifier.width(400.dp).fillMaxHeight().verticalScroll(rememberScrollState()).padding(12.dp),
                verticalArrangement = Arrangement.spacedBy(8.dp)) {
                Text("Survey planner", style = MaterialTheme.typography.titleLarge)
                OutlinedTextField(server, { server = it }, label = { Text("Planner server") }, singleLine = true, modifier = Modifier.fillMaxWidth())
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalAlignment = Alignment.CenterVertically) {
                    OutlinedTextField(query, { query = it }, label = { Text("Go to address") }, singleLine = true, modifier = Modifier.weight(1f))
                    Button({ search() }, enabled = query.isNotBlank() && !busy) { Text("Go") }
                }
                places.firstOrNull()?.let {
                    Text(if (it.exact) it.name else "Found the street only: ${it.name}. Tap the right roof on the map.", style = MaterialTheme.typography.bodySmall)
                }
                Choice("Site", listOf("solar" to "Solar rows", "building" to "Building"), kind) {
                    kind = it; preset = if (it == "building") "roof" else "screening"
                }
                Choice("Goal", listOf("screening" to "Screening 8 cm", "roof" to "Roof 2.5 cm"), preset) { preset = it }
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    OutlinedTextField(roof, { roof = it }, label = { Text("Roof m") }, singleLine = true, modifier = Modifier.weight(1f))
                    OutlinedTextField(cm, { cm = it }, label = { Text("cm/px") }, singleLine = true, modifier = Modifier.weight(1f))
                    OutlinedTextField(radius, { radius = it }, label = { Text("Radius m") }, singleLine = true, modifier = Modifier.weight(1f))
                }
                Text(if (drawing) "Drawing: tap the map to add corners" else point?.let { "Point %.5f, %.5f".format(it.lat, it.lon) }
                    ?: "Tap the map to choose a place", style = MaterialTheme.typography.bodyMedium)
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    Button({ run(point, null) }, enabled = point != null && !busy && !drawing) { Text("Find here") }
                    Button({ run(null, polys) }, enabled = polys.isNotEmpty() && !busy && !drawing) { Text("Re-plan") }
                }
                if (!drawing) OutlinedButton({ drawing = true; draft = emptyList() }) { Text("Draw an outline") }
                else Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    Button({ polys = polys + listOf(draft); draft = emptyList(); drawing = false }, enabled = draft.size >= 3) { Text("Close shape") }
                    OutlinedButton({ draft = draft.dropLast(1) }, enabled = draft.isNotEmpty()) { Text("Undo") }
                    OutlinedButton({ draft = emptyList(); drawing = false }) { Text("Cancel") }
                }
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    OutlinedButton({ polys = polys.filterIndexed { i, _ -> i != selected }; selected = -1 }, enabled = selected >= 0) { Text("Delete selected") }
                    OutlinedButton({ polys = emptyList(); result = null; selected = -1 }, enabled = polys.isNotEmpty()) { Text("Clear") }
                }
                if (busy) LinearProgressIndicator(Modifier.fillMaxWidth())
                error?.let { Text(it, color = MaterialTheme.colorScheme.error) }
                result?.let { r ->
                    HorizontalDivider()
                    Text("${polys.size} shapes (${if (r.source == "edited") "edited" else r.source})", style = MaterialTheme.typography.titleMedium)
                    r.facts.forEach { Text(it) }
                    r.notes.forEach { Text("• $it", style = MaterialTheme.typography.bodySmall) }
                    r.parts.forEachIndexed { i, part ->
                        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                            Text("Battery ${i + 1}: ${part.minutes} min, ${part.waypoints} wp", Modifier.weight(1f))
                            Button({ shareCsv("thermal-${i + 1}.csv", part.csv) }) { Text("Send CSV") }
                        }
                    }
                    if (r.parts.isNotEmpty()) Text("Import each CSV at hub.flylitchi.com, then open it in Litchi.", style = MaterialTheme.typography.bodySmall)
                }
            }
        }
    }

    @Composable
    private fun Choice(label: String, options: List<Pair<String, String>>, value: String, onPick: (String) -> Unit) {
        Column {
            Text(label, style = MaterialTheme.typography.labelMedium)
            SingleChoiceSegmentedButtonRow(Modifier.fillMaxWidth()) {
                options.forEachIndexed { i, (key, text) ->
                    SegmentedButton(value == key, { onPick(key) }, SegmentedButtonDefaults.itemShape(i, options.size)) { Text(text) }
                }
            }
        }
    }
}
