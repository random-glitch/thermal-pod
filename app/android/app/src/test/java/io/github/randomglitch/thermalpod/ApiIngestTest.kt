package io.github.randomglitch.thermalpod

import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test

class ApiIngestTest {
    @Test fun parsesWhatTheServerSendsForSessions() {
        val s = Api.parseSessions(JSONArray("""[
            {"name":"20261026T030222Z","bytes":4600000,"files":35,"ended_utc":"x","active":false,"pulled":true},
            {"name":"20261026T040000Z","bytes":10,"files":1,"ended":null,"active":true}]"""))
        assertEquals(listOf("20261026T030222Z", "20261026T040000Z"), s.map { it.name })
        assertEquals(listOf(true, false), s.map { it.pulled })       // a session the server has not seen is not pulled
        assertTrue(s[1].active)
        assertEquals(4_600_000L, s[0].bytes)
    }

    @Test fun parsesARunningJobAndAFinishedOne() {
        val run = Api.parseIngest(JSONObject("""{"running":true,"pod":"p","session":"A","file":3,"files":80,"done":[],"error":null}"""))
        assertTrue(run.running); assertEquals("A", run.session); assertEquals(3, run.file); assertNull(run.error)
        val end = Api.parseIngest(JSONObject("""{"running":false,"session":null,"file":80,"files":80,"done":["A"],"error":null}"""))
        assertFalse(end.running); assertNull(end.session); assertEquals(listOf("A"), end.done)
    }

    @Test fun anErrorStaysAnErrorAndAnIdleServerIsNotRunning() {
        assertEquals("OSError: cannot reach the pod", Api.parseIngest(JSONObject("""{"running":false,"error":"OSError: cannot reach the pod"}""")).error)
        val idle = Api.parseIngest(JSONObject("""{"running":false}"""))          // before any job has run the server sends only this
        assertFalse(idle.running); assertEquals(emptyList<String>(), idle.done); assertNull(idle.error)
    }

    @Test fun parsesQaAndPutsFailuresFirst() {
        val q = Api.parseQa(JSONObject("""{"sessions":[
            {"name":"A","verdict":"FAIL","findings":[["WARN","no fix"],["FAIL","thermal 1 Hz"]],"stats":{}},
            {"name":"B","verdict":"OK","findings":[],"stats":{}}]}"""))
        assertEquals(listOf("A", "B"), q.map { it.name })
        assertEquals(listOf("thermal 1 Hz", "no fix"), q[0].findings)
        assertEquals("OK", q[1].verdict); assertTrue(q[1].findings.isEmpty())
    }

    @Test
    fun parsesPlacesAndTreatsAStreetOnlyHitAsInexact() {
        val p = Api.parsePlaces(JSONArray("""[{"name":"Example Street, Testville","lat":10.123,"lon":20.456,"exact":false}]"""))
        assertEquals(1, p.size)
        assertEquals(10.123, p[0].lat, 1e-9)
        assertEquals(false, p[0].exact)
    }

    @Test
    fun liveHeadersAreReadAndAMissingOneIsNamed() {
        val h = mapOf("X-Min-C" to "20.0", "X-Max-C" to "50.0", "X-Centre-C" to "31.5", "X-Hot-X" to "5", "X-Hot-Y" to "3",
            "X-Lo-C" to "20.0", "X-Hi-C" to "50.0", "X-Age-S" to "0.4", "X-Source" to "idle")
        val n = parseLiveHeaders { h[it] }
        assertEquals(50.0, n.maxC, 1e-9)
        assertEquals(5, n.hotX)
        assertEquals("idle", n.source)
        val e = runCatching { parseLiveHeaders { (h - "X-Centre-C")[it] } }.exceptionOrNull()
        assertTrue(e is ApiError && e.message!!.contains("X-Centre-C"))
    }
}
