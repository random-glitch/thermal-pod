# thermal-pod

Multi-sensor radiometric thermal + RGB UAV payload stack, mission planner, stereo camera calibration suite, parametric CAD verification harness, and Android ground-station apps for a self-contained **InfiRay P2 Pro + Raspberry Pi Camera Module 3 (IMX708)** pod.

Built around a **Raspberry Pi + u-blox NEO-M8N (NMEA + 1 Hz PPS) + BLE GATT telemetry + stdlib MCAP logger**, paired with a mission planning server (`server/siteserver.py`), a Compose ground-control Android app (`app/android/`), and a direct-`usbdevfs` isochronous UVC Android companion (`app/pixel-thermal/`).

## Verification Status (Bench-Verified vs Untested in Flight)

| Subsystem | Status | Verified Result / Notes |
|---|---|---|
| **Offline unit test suite** (`tests/`) | **PASS** | **139 tests** covering DUML framing/CRCs, NMEA, GPS+PPS, BLE wire protocol, mission swath geometry, OSD/flightlog interpolation, MCAP writer, HTTP ingest, live preview, session QA |
| **Dual-camera live capture** (Pi 4 + P2 Pro + IMX708) | **Bench verified** | P2 Pro (`0bda:5830`) live over standard `uvcvideo` (`256x384` YUYV @ **25.0 fps**, 60-frame burst, **44.3 mK** median temporal NEDT, bottom half = `uint16 LE` `1/64 K`); IMX708 live at 12 MP (`4608x2592`) and `2304x1296` |
| **Stereo camera calibration** (`calib/`, `tools/calib_target.py`) | **Bench verified** | 3D-printed thermal/RGB asymmetric circle-grid over heated plate: visible intrinsics **0.36 px RMS** (30 views), thermal **0.49–0.99 px RMS**, full-room undistorted edge alignment verified |
| **GPS + 1 Hz GPIO PPS logging** (`podrec/gpslog.py`, `thermal_pod/nmea.py`) | **Outdoor bench verified** | NEO-M8N locked 12 sats (HDOP ~0.85), 1 Hz PPS gave **~1 ms Pi clock offset** without NTP; 466/471 frames geotagged during 90 s capture while holding 5.0 Hz thermal + 4.1 s colour |
| **BLE GATT control & status** (`podrec/blelink.py`, `thermal_pod/podproto.py`) | **Bench verified** | Pi ↔ Linux CLI & Android tablet: 1 Hz status, `start`/`stop`/`mark`/`wifi:0` commands; cross-language Python↔Kotlin binary frame test |
| **Resumable HTTP flight ingest & QA** (`podrec/podhttp.py`, `tools/ingest.py`, `sessionqa.py`) | **Bench verified** | 5 sessions (~60 MB) pulled over Wi-Fi to tablet/server **byte-identical** (SHA-256 verified); ~0.3 MB/s on Pi Zero W |
| **Multi-polygon mission planner** (`thermal_pod/survey.py`, `goal.py`, `server/siteserver.py`) | **Ground verified** | OSM outlines → GSD-constrained altitude/speed → per-battery Litchi CSV + SVG; imported into Litchi Hub and loaded on tablet Litchi (1,799 m vs 1,798 m planned) |
| **DJI DUML telemetry probe** (`thermal_pod/duml.py`, `tools/duml_probe.py`, `duml_ask.py`) | **Bench verified** | Phantom 4 Pro micro-USB CDC-ACM carries valid DUML (0 bad headers, 0 bad CRC16); flight controller answers `Get` inquiries (`0x00/0x01`, `0x03/0x0c`, `0x03/0x34`) but does not push `0x03/0x43` OSD unprompted |
| **Android UVC thermal app** (`app/pixel-thermal/`, pure-C `p2uvc.c`) | **Device verified** | Direct Linux `usbdevfs` isochronous UVC on Android (24 KB URB cap, 16 URBs, 16 KB ELF aligned) + Camera2 stereo calibration (`0.205 th px` best reprojection) |
| **Parametric 3D CAD + geometry checks** (`cad/pod_v05/`) | **Generated / checked** | Programmatic `manifold3d` + `trimesh` enclosure with automated wall-retention & clearance suite (`checks.py`) |
| **Live P2 Pro integrated into `podrec` recorder** | **Not yet wired** | `podrec.py` currently exercises a synthetic thermal source; P2 Pro raw `1/64 K` UVC capture verified separately (update `preview.RAW_PER_KELVIN` from `100` to `64` when wiring `uvc` source) |
| **Flight tests, airborne BLE range, real Litchi flight log** | **Not yet flown** | Nothing has been flown on an aircraft yet; `thermal_pod/flightlog.py` column mapping is untested against a real Litchi CSV; `podrec/rec_env.py` (BMP280/BME280 MCAP) is bench-ready but untested on hardware |

## Architecture

```text
  ┌─────────────────────────── Payload Pod (Raspberry Pi) ───────────────────────────┐
  │  InfiRay P2 Pro (UVC) + IMX708 (CSI) + NEO-M8N (UART+PPS) + BMP280/BME280 (I2C)  │
  │  podrec/podrec.py ──> frames.csv + session.json + gps.csv + gps_pps.csv + MCAP   │
  │  podrec/blelink.py (GATT: start/stop/mark/wifi, 20 B status)                     │
  │  podrec/podhttp.py (:8831 read-only session pull & /live.png, Wi-Fi off in air)  │
  └───────────────────▲─────────────────────────────────────────▲────────────────────┘
                      │ BLE (pre-flight / ground)               │ Wi-Fi (post-flight)
                      ▼                                         ▼
           Android Ground App (app/android/)  <──HTTP──>  Site Server (:8830)
           Compose + osmdroid + BLE + Flights             OSM/Overpass -> Swath Planner
                                                          Resumable Ingest + Session QA
```

### Key components
- **`thermal_pod/`:** Core stdlib-heavy library — DUML framing/CRC (`duml.py`), NMEA parser (`nmea.py`), 20-byte BLE wire protocol (`podproto.py`), GSD/overlap mission solver (`goal.py`, `survey.py`), OpenStreetMap Overpass client (`osm.py`), minimal zero-dependency MCAP writer (`mcaplite.py`), byte-verified ingest (`podpull.py`), session QA (`sessionqa.py`), and time-interpolated GeoJSON export (`sessiongeo.py`).
- **`podrec/`:** On-pod acquisition daemon, BlueZ D-Bus GATT server (`blelink.py`), GPS+PPS logger (`gpslog.py`), BMP280/BME280 MCAP recorder (`rec_env.py`, `reclib.py`), and HTTP session/live-preview server (`podhttp.py`).
- **`app/android/`:** Kotlin + Jetpack Compose ground-station tablet app (satellite map planning, BLE pre-flight checklist and trigger, live thermal view on the ground, one-tap flight pull & QA status).
- **`app/pixel-thermal/`:** Standalone Android C/JNI (`p2uvc.c`) + Camera2 stereo capture app for direct `usbdevfs` isochronous streaming from the InfiRay P2 Pro without root.
- **`cad/pod_v05/` & `calib/`:** Programmatic 3D enclosure (`manifold3d` + `trimesh`) with automated mechanical clearance/retention checks, plus OpenSCAD thermal/RGB calibration target and solved stereo JSON parameters.

## Quick Start

### 1. Run the offline unit test suite (no hardware required)

```sh
python3 -m unittest discover -s tests -v
```

### 2. Plan a survey mission (CLI)

```sh
# Fetch mapped solar-panel rows (or --buildings) from OpenStreetMap around a point
python3 tools/osm_solar.py 10.0 20.0 --radius 120 --out site.geojson

# Generate per-battery Litchi waypoint CSVs + SVG preview from a target GSD preset
python3 tools/plan_survey.py site.geojson --preset screening --out mission
python3 tools/plan_survey.py roof.geojson --preset roof --roof-height 6 --out roof_mission
```

### 3. Run the ground site server & post-flight tools

```sh
python3 server/siteserver.py                           # listens on :8830 (LAN, no auth)
python3 tools/ingest.py 192.0.2.18 ~/pod-sessions      # pull finished sessions over Wi-Fi
python3 tools/session_report.py ~/pod-sessions         # run automated QA checks
python3 tools/session_geo.py ~/pod-sessions/<stamp> --flightlog flight.csv
```

### 4. On-pod setup (Raspberry Pi OS)

```sh
# Enable UART + GPIO18 PPS and free /dev/serial0 from login console (reboot after)
sudo sh deploy/setup-gps.sh

# Allow non-root Wi-Fi radio toggle via BLE (Wi-Fi must stay off during 2.4 GHz flight)
sudo cp deploy/50-podrec-wifi.rules /etc/polkit-1/rules.d/

# Install lingering systemd user unit for headless boot-to-ready operation
sh deploy/install-podrec.sh
```

## Engineering Notes & Known Limits

- **Wi-Fi radio hygiene:** The pod shares 2.4 GHz with the aircraft RC link, so Wi-Fi is switched off via BLE pre-flight (and always restored on boot via `wifi_on_at_boot` so a unit is never stranded unreachable).
- **No BLE or HTTP authentication yet:** Both the BLE GATT control service and `:8831` HTTP pull endpoint are currently unauthenticated and intended for isolated local/bench networks only.
- **Thermal scaling note:** Real InfiRay P2 Pro `256x384` YUYV frames encode raw temperature in the bottom `256x192` half at `1/64 K` (`raw / 64 - 273.15 °C`); `thermal_pod/preview.py` still defaults to `RAW_PER_KELVIN = 100` from the earlier synthetic source until the live `uvc` recorder backend is wired in.
- **Camera mount rigidity:** Multi-session stereo calibration revealed ~1–2.8° rigid shift between handling cycles in the prototype mount; lock both cameras mechanically before final flight boresight calibration.
- **Android USB isochronous quirk (`p2uvc.c`):** On Android kernels, `USBDEVFS_SUBMITURB` returns `ENOMEM` at 32 packets/URB (98 KB); capping URB buffers at 24 KB (`ppu=8`, `NUM_URBS=16`) streams cleanly without tearing.

## License & Credits

- Original Python, Kotlin, C, and parametric CAD code: **MIT License** — see [LICENSE](LICENSE).
- Third-party references and Gradle wrapper: see [THIRD_PARTY_LICENSES.md](THIRD_PARTY_LICENSES.md).
