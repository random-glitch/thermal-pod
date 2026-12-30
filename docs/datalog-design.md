# Pod data logger v2: record everything, decide on the ground

Status: **design, nothing built yet** (2026-11-06). Replaces the `podrec` recording path described in the README
once built; the BLE link, ingest, session QA and planner stay and are adapted.

## Principles

1. **The pod records raw and decides nothing.** No temperature conversion, no fusion, no compression that loses
   anything. Every number that a later algorithm might want is kept at the rate the sensor gives it.
2. **One clock.** Every sample carries `CLOCK_MONOTONIC` nanoseconds taken as close to acquisition as the driver
   allows (kernel/V4L2/libcamera timestamps over "when Python got it"). The GPS PPS edges, also in monotonic time,
   map that clock to GPS time on the ground. The wall clock is recorded but never trusted.
3. **One process per sensor.** A sensor that hangs or crashes cannot stop the others, and the Pi 3's four cores
   are actually used (Python's GIL makes threads share one). A supervisor starts, stops and watches them.
4. **Power can go at any moment.** Files are append-only, rotated into segments of about 60 s, and each closed
   segment is fsynced. A cut loses at most the open segment's last unsynced second, and the open segment is
   still readable (MCAP `recover`).
5. **Measure the real rates on the Pi 3 before trusting this table.** Rates below are targets, not facts.

## Hardware this assumes

| sensor | link | in hand | target rate |
|---|---|---|---|
| InfiRay P2 Pro | USB UVC (needs USB-C→A) | yes | native 25 Hz, raw half only |
| Camera Module 3 (IMX708) | CSI 15-pin | yes | 1 Hz full 12 MP stills (fallback 2-3 Hz at 2304×1296) |
| Benewake TFS20-L | I2C (bit-banged `i2c-gpio` bus if the hardware bus misbehaves) | yes | sensor max, start at 100 Hz |
| NEO-M8N **or** NEO-M9N, PPS required | UART `serial0` + GPIO18 | yes | UBX at 5 Hz (+ NMEA kept) |
| **IMU** ICM-42688-P or BMI088 breakout | SPI0 | **add** (~2 g) | 400–1000 Hz via the chip's FIFO |
| **Baro + air temp** BMP280 (no humidity) | I2C | yes | 25 Hz pressure + temperature |
| PowerBoost low-battery pin | GPIO | wire it | edge events |

Why the additions:
- **IMU.** The pod is rigid on the airframe, so every camera and the lidar beam point where the aircraft points.
  Without attitude, a 10° forward pitch at 15 m moves the lidar spot 2.6 m and every frame's footprint with it.
  The Litchi log has attitude at a low rate. A pod IMU gives it at hundreds of Hz, on our clock, and makes proper
  trajectory smoothing possible. Use SPI, not I2C: the BCM I2C clock-stretching bug, and SPI FIFO reads are cheap.
- **Air temperature (BMP280).** Radiometric correction needs air temperature and humidity (atmospheric
  transmission) along with the object distance, which the lidar gives per frame. Over 10–30 m the atmosphere's effect
  is small, so humidity can come from the nearest BOM station for the flight time instead of a pod sensor. The BMP280
  must sit in outside air (vented, away from the Pi and the cell), or it measures the pod, not the air.
  A BME280 is a drop-in: `podrec/bme280.py` tells the two apart by chip id and logs humidity only from a BME280,
  so no setting changes.
- **Baro (same BMP280).** Relative height over a flight to a few tens of cm (BMP390 would be better). A cheap
  constraint for the trajectory and the lidar heights. Prop wash and airspeed bias it a little.

GNSS: the M8N and the M9N log the same way (raw UBX bytes), so either can fly. The recorder reads `UBX-MON-VER` at
start into session.json so the ground side knows which one it was. Differences: the M9N tracks four constellations
at once (usually better HDOP), is configured with `CFG-VALSET` instead of the M8's legacy `CFG-*` messages, and its
board's default baud may be 38400. The pod must not depend on configuring the module: it logs whatever arrives.
Either board must break out PPS. Neither gives centimetre PPK (see below).

Optional, decide later:
- **GNSS for PPK.** The NEO-M8N does not officially output raw measurements (`UBX-RXM-RAWX`; the M8T does).
  Without raw observations there is no post-processed (PPK) trajectory, so positions stay at the metre level.
  A ZED-F9P (or M8T) plus free CORS RINEX from Geoscience Australia / CORSnet-NSW gives centimetre-level camera
  positions. That is the largest single accuracy gain available, and it suits a logger built for ground processing.
  The logger below stores raw UBX either way, so swapping the module changes no code.
- **GPS backup supply** (V_BCKP coin cell) for hot starts: TTFF drops from ~30 s to a few seconds.

## Processes

```
podrec (supervisor, BLE, HTTP, health)        one per pod, systemd user unit (exists, reworked)
 ├─ rec-thermal   V4L2 → raw half of each 256×384 frame → thermal/*.mcap
 ├─ rec-colour    picamera2 → colour/c_NNNNNN.jpg  + per-still metadata → colour/*.mcap
 ├─ rec-lidar     I2C poll → lidar/*.mcap
 ├─ rec-gnss      serial bytes → gnss/raw_NNN.ubx (verbatim) + parsed UBX/NMEA → gnss/*.mcap
 ├─ rec-pps       /sys/class/pps/pps0/assert → pps.csv (existing PpsReader)
 ├─ rec-imu       SPI FIFO → imu/*.mcap
 ├─ rec-env       BMP280/BME280 pressure + temperature (+ humidity), PowerBoost LBO → env/*.mcap   (built)
 └─ rec-health    1 Hz: CPU temp, throttled flags, load, free disk, write latency, per-recorder queue depth,
                  dmesg lines (USB resets!) → health/*.mcap
```

Each recorder is a small Python program sharing one library (`podrec/reclib.py`): segment rotation, MCAP writing,
monotonic timestamps, a heartbeat file the supervisor reads (`<session>/.hb/<name>`: last sample mono, count, error).
The supervisor turns heartbeats into the existing BLE status (fresh/stale per stream), restarts a dead recorder once
within the session (and logs it), and stops all of them cleanly on stop, low battery, or low disk.

Python is enough for these rates on a Pi 3: the heavy parts (JPEG encode, USB transfers, SPI) are in C libraries.
Rewrite a recorder in C only if the bench shows it cannot keep up.

## Files

One session directory, as today, named by UTC start:

```
<session>/
  session.json        config, versions (git hash of podrec, kernel, firmware), sensor serials and settings read back
                      from each device, clock state, wall-minus-mono at start, end reason, per-stream counts
  events.csv          mono_ns, wall_utc, source, kind, text: start/stop, pilot marks, recorder restarts, faults,
                      FFC (thermal shutter) events, low battery
  pps.csv             existing format (kernel assert time, mono, seq)
  thermal/000.mcap …  channel /thermal/raw: one message per frame, payload = 256×192 uint16 LE, log_time = V4L2 buffer
                      timestamp; channel /thermal/status: frame counter, FFC in progress, any vendor status readable
  colour/c_000001.jpg JPEG stills, untouched (ODM wants files)
  colour/000.mcap     channel /colour/meta per still: file name, SensorTimestamp, ExposureTime, AnalogueGain,
                      LensPosition, ColourGains, Lux, FocusFoM, sensor mode, and readout time (for rolling-shutter correction)
  lidar/000.mcap      distance_mm, signal strength, sensor temperature, status, per reading
  gnss/raw_000.ubx    every byte the receiver sent, verbatim: RTKLIB convbin reads this directly
  gnss/000.mcap       parsed NAV-PVT, NAV-SAT, NAV-DOP, NAV-TIMEUTC, TIM-TP (+ RXM-RAWX/SFRBX if the module has them)
  imu/000.mcap        batches of samples straight from the FIFO: chip timestamp, gyro xyz, accel xyz, chip temperature,
                      plus mono_ns of the read (pairs the chip clock to ours)
  env/000.mcap        /env/baro per sample: raw ADC words + Pa, °C (%RH on a BME280), log_time = forced-mode trigger;
                      chip model and calibration words in the channel metadata. /env/lbo edges, /env/error dropouts
  health/000.mcap     as above
  manifest.json       written last: every file, size, sha256 (ingest checks against it; exists in spirit already)
```

**Why MCAP.** It is an open, documented container with timestamps and channels built in, and Foxglove (and the
`mcap` CLI) can open a session for review without us writing a viewer. A custom binary format would need all of that
written and tested by us.

The pod writes it with `thermal_pod/mcaplite.py`, about 140 lines of standard library: unchunked, uncompressed, no
index. That is still valid MCAP (the official Python reader opens it; checked), and it is the shape that survives a
power cut best, since every record is whole on disk once written. `mcaplite.read` takes a torn file up to its last
whole record. The ground side can re-chunk and index with `mcap` tools if a viewer needs it. `reclib.Segments` fsyncs
every second and rotates every 60 s; a restarted recorder starts a new segment number and never overwrites one.

Thermal stores the **raw lower half only** (98 kB/frame). The upper half is the camera's own 8-bit rendering and can be
regenerated. Turn `thermal_keep_full_frame` on for the first sessions with the real camera, to confirm the split.

### Data volume (targets)

| stream | per second | 15 min flight |
|---|---|---|
| thermal raw 25 Hz | 2.5 MB | 2.2 GB |
| colour 12 MP at 1 Hz (~4 MB JPEG) | 4 MB | 3.6 GB |
| everything else | < 0.1 MB | < 0.1 GB |
| **total** | **~6.5 MB/s** | **~6 GB** |

A good A2 card writes far faster than this. Use a 128 GB high-endurance card: about 20 flights before a wipe.
**Ingest is the bottleneck:** 6 GB at the Zero W's 0.3 MB/s is over 5 h. On the 3B+, use Ethernet at the ground station
(roughly 25 MB/s, about 4 minutes) or swap the card. Wi-Fi at 5 GHz is the fallback. Measure before deciding.

## Camera settings for later processing

- **Colour.** Focus locked at infinity (as now). Fixed short exposure (start 1/1000 s: 4 mm of motion at 4 m/s), gain auto
  and logged; AWB locked after takeoff so frames match in the mosaic. Forward overlap for photogrammetry needs
  ~75 %: the planner must pick speed and interval together (it already reports colour overlap). Record the sensor
  mode's readout time so ODM's rolling-shutter correction can be used.
- **Thermal.** Record the settings the camera reports (gain mode, emissivity it assumes, if readable) into session.json
  and never change them in flight. Log every shutter/FFC event: frames during FFC are frozen or offset and the ground
  side drops them.
- **Lidar.** Native max rate. Log the signal strength: it is how the ground side rejects solar-glass dropouts and
  saturation.

## Calibration (once per pod build, kept in the repo as `calib/<pod>.json`)

Built from things already on the bench: a 3D printer, a TV, a saucepan, ice, and the pod's own BMP280. No PCB and no
reference thermometer. Every capture below is a normal pod session (the recorders log everything, including
pressure), started with a `calib` mark so the ground tool can find it.

**Targets** (`tools/calib_target.py`):
- *Printed hole mask.* An asymmetric circle grid (4×9 holes of 13.5 mm, spacing 18 mm, 164×182 mm) cut as holes
  in a white PETG plate. The plate stands 6 mm up on printed feet over a matte black surface on the printer's heated
  bed at 50–60 °C. The printer's bed is the heater pad and PID controller. The thermal camera sees each hole as a
  hot, high-emissivity disc on a cooler mask; the RGB camera sees a black disc on white. So one target serves
  both cameras and their alignment.
  - Holes are undercut from the back with a 0.6 mm land, so the visible edge is the same circle from any angle.
  - Print face-down. Then measure the first-to-last hole spans with calipers into `target.json`, because printers
    scale slightly.
  - Checked: OpenCV finds all 36 holes in a render of the model, matching the nominal layout to 0.05 px.
  - A hole spans 8–10 thermal pixels at 0.36–0.44 m, assuming the P2 Pro's ~3.8 mrad per pixel. Confirm that, and the
    P2's closest sharp distance, when it arrives; the generator takes the hole size as a parameter.
- *TV ChArUco.* A 16×9 ChArUco pattern shown full-screen on a TV, the square size measured on the screen with a ruler.
  For the RGB camera only (see 2).
- *Can blackbody.* A tin can, inside painted matte black with stove paint (rated past 100 °C), top removed. It is held
  upright in a water bath, the water just below the rim. An open cavity about twice as deep as it is wide has an
  effective emissivity of about 0.99 (Gouffé), so the result barely depends on the paint or on reflections from the room.
  Its two temperatures are physical fixed points, so no thermometer is needed:
  - **0.0 °C**: crushed ice with just enough water to fill the gaps, stirred. Frost or dew inside the can does not
    matter; both have emissivity near 1.
  - **Boiling**: a rolling boil, at the saturation temperature for the local pressure, which the pod's BMP280
    measures. About 98.2 °C at 950 hPa; ±1 hPa is ±0.03 °C. Blow the steam out of the camera's path with a small fan.

**Sequence:**
1. **Lever arms** from the CAD: RGB lens, thermal lens, lidar optics, IMU, GPS antenna, in the pod frame. The CAD
   already places the lidar 36 mm behind the RGB lens.
2. **RGB focus, then RGB intrinsics.**
   - Pick the lens position once, outdoors: stills of a detailed target 15–30 m away at `LensPosition` 0, 0.05 and 0.1
     dioptres. Keep the sharpest, and never autofocus in flight.
   - At that focus the image is sharp from about 4 m out, so the intrinsics come from the TV pattern at 4–6 m:
     30+ views with the pattern in every part of the frame, tilted up to ~40°.
3. **Thermal intrinsics + thermal↔RGB extrinsics** from the hole mask on the heated bed, the pod hand-held at
   0.3–0.6 m, both cameras recording. Need 30+ views where the thermal camera finds the grid, covering the frame and
   tilted. The RGB image is defocused at this range. Hole centres survive blur, and the RGB intrinsics from step 2 are
   held fixed while the extrinsics are solved.
4. **Radiometric check** with the can, P2 Pro at its flight settings. Wait for each point to settle.
   - *Warm-up:* power on from cold, looking at the ice can, for 30 min. This measures the drift after power-on
     (→ the pre-flight warm-up rule) and what each shutter (FFC) event does to the reading.
   - *Two points:* ice, then boiling, each with the can mouth at the centre, the four edges and the four corners of
     the image. This gives the offset and **scale** of raw counts→kelvin (the live view assumes 0.01 K/count,
     unconfirmed) and the edge-to-centre falloff. Fault grading uses temperature *differences*: an offset cancels out,
     but a scale error doesn't.
   - Optional third point for linearity: a can in a large pot of water left to reach room temperature overnight,
     compared with the BMP280's air temperature (±1 °C, so a weak check).
5. **Camera↔IMU** with Kalibr once the IMU is fitted. **Boresight** angles come from one calibration flight over a
   target with known geometry.

Software (in build order):
- `tools/calib_target.py` (done): writes the mask's OpenSCAD source + `target.json`, and the TV PNG + `tv.json`.
- `tools/calib_focus.py`: the three-focus stills, scored by sharpness, on the Pi.
- `tools/calib_solve.py`: reads calibration sessions and solves steps 2–4 into `calib/<pod>.json`, with the
  reprojection error and the radiometric fit residuals reported. Tested first against synthetic images with a known
  answer, then real data.

## Ground processing (workstation)

Each step reads the session and writes into `<session>/derived/`, never changing the raw data:

1. **Ingest + verify** against `manifest.json` (exists; update for MCAP).
2. **Time model.** Fit monotonic → GPS time from the PPS edges (piecewise linear; it also measures the Pi oscillator
   drift). Everything below works in GPS time.
3. **Trajectory.** GNSS (PPK via RTKLIB against CORS if raw obs exist, else NAV-PVT), IMU, baro and the Litchi/DJI log
   into one smoothed 6-DoF pose at IMU rate. A loosely coupled EKF + RTS smoother is enough.
4. **Lidar points.** Pose + lever arm + beam direction → georeferenced points; roof planes (pitch, azimuth) fitted per
   outline.
5. **Colour.** OpenDroneMap with the smoothed poses as geotags or priors, plus rolling-shutter correction → orthomosaic
   + DSM. Lidar heights check the DSM's scale.
6. **Thermal.** Raw → temperature per pixel with emissivity (a configured value for glass), reflected temperature
   (measured on site), air temperature (pod) and humidity (BOM), and the per-frame distance from lidar/DSM. Frames are projected onto the DSM
   with their own poses → a thermal orthomosaic and per-module statistics.
7. **Report.** Hotspots per module, with the site conditions recorded alongside, for the inspection survey report.
   **Irradiance on the panel plane is a ground measurement.** Log it with a ground sensor or record it by hand, or a
   result cannot be judged against the usual PV thermography conditions (IEC TS 62446-3).

## Pulling the aircraft's own records too

- The **Litchi flight log** from the tablet (adb, after each flight). `flightlog.py` still waits for a real one.
- The **aircraft's onboard `.DAT` flight records** carry high-rate IMU and GPS. They are reachable through the aircraft's
  USB (mass-storage LUNs seen in bench test 1) or DJI Assistant 2. Whether the open decoders (DatCon) read this
  firmware's files is **unverified**.

## Operating system

Stay on **Raspberry Pi OS Lite**, hardened:

- **Read-only root** via the overlay filesystem (`raspi-config` → Performance → Overlay File System), plus a separate
  ext4 `/data` partition (rw, `noatime`) for sessions. This is the main protection against power cuts, and it is the
  biggest real benefit Buildroot would have offered.
- Turn off what a pod never needs: apt timers, man-db, triggerhappy, ModemManager, avahi if unused. Make journald
  volatile. Keep `podrec` as the only real workload.
- Pin the kernel and firmware (no unattended upgrades). Record versions in session.json.
- If several pods get built, make the image reproducible with Raspberry Pi's `rpi-image-gen` (a minimal Pi OS image
  from a config) before reaching for Buildroot.

**Buildroot, not now.** Its gains are a faster boot (~5–8 s to userspace against ~20–30 s) and a small, reproducible,
read-only image. The pod's throughput is not limited by the OS: idle Pi OS Lite uses a few % CPU, and the recorders are
bound by USB, the SD card and JPEG encoding. Boot time is hidden behind the GPS fix (~30 s cold) and the aircraft's
own start-up. Against that, picamera2 and its Python dependencies, BlueZ D-Bus BLE and the camera tuning files would
all need porting and maintaining, and every change would be an image rebuild. Revisit it if the software freezes and
the pod becomes a product (several units, A/B updates like skw92-hub). By then the camera recorder can be moved to
libcamera C++ (rpicam-apps style), which Buildroot packages.

## Build order (each with its "done")

1. **Real thermal.** `rec-thermal` on the P2 Pro: V4L2, vendor init, raw half to MCAP at 25 Hz on the Pi 3.
   Done = a 15 min bench session with no gaps over 100 ms, FFC events logged, CPU < 50 % of one core.
2. **Recorder split + MCAP + health.** Supervisor, reclib, heartbeats, BLE status from heartbeats; session QA and ingest
   read MCAP. Done = killing any one recorder mid-session leaves the others' files intact and the restart is logged.
3. **Lidar + GNSS UBX.** Done = a walk outdoors with the pod gives lidar ranges and NAV-PVT at 5 Hz, raw `.ubx`
   converts with RTKLIB `convbin`, PPS lines up with TIM-TP.
4. **Colour via picamera2.** Done = the measured sustainable still rate on the Pi 3 at 12 MP, and with it the planner's
   overlap numbers. Every still has its SensorTimestamp metadata.
5. **IMU, baro, env hardware.** Done = a 15 min session with the IMU FIFO never overflowing (counter checked).
6. **Hardened OS image.** Done = 20 power pulls mid-session with no corrupt filesystem and every session readable.
7. **Ground pipeline** steps 2–7 above, in order. Each one is useful on its own.

Steps 1–4 need only the hardware already on the bench. Step 5 needs an IMU breakout; the BMP280 is already in hand.
