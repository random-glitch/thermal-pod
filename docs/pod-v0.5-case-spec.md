# Pod v0.5 case: design spec (Pi 4 + P2 Pro + Cam3 + TFS20-L + GPS)

Build brief for a new pod housing. It is written so that a coding agent can build it end to end: every number it
needs is here or in a named reference file, and each phase ends in a check that either passes or fails.

Units are mm and grams. "Must" is a hard requirement that a check enforces. "Should" is a target to report against.

**v0.5.1 (2026-12-10)**, after reviewing the first build (commit 6c32874):
- §4: Measured bench parts, measured from caliper photos: LiPo Rider Plus (replaces the PowerBoost), AP.25E patch + HW-542
  NEO-M8N board, GY-BME280. The 455085 cell he has **does not fit** (see the cell row), so the bay stays 34 × 50.
- §8: new **retention** must. The first build passed every clearance check while its P2 cradle was clipped to the lens
  window and held nothing. Clearance proves parts don't collide; retention proves walls surround them.
- §8: the pod-frame CoM limit (|x| ≤ 10) is now report-only. It could not be met by any layout this spec allows (the
  tub's own centroid is at x −13 and the GPS hood must sit behind x −43), and it isn't what matters in flight. The
  **aircraft CoM shift ≤ 12** becomes the must instead.
- §4: the Pi's HDMI and audio jacks are **fitted**. The first build assumed they were desoldered; don't.
- §10 phase 7 lists the rework.

**v0.5.2 (2026-12-10): full Raspberry Pi 4 B replaces the Pi 3** (the Pi 3 stopped working). Design choice:
**keep every port fitted** (USB, RJ45, USB-C, 2 × micro-HDMI, audio). Built by hand from `cad/pod_v05/` (not
the delegate), so the sections below that still say "Pi 3" are history; `cad/pod_v05/params.py` and `README.md`
are the source of truth for v0.5.2. What changed:
- The Pi is **turned 180°**: USB/RJ45 end at the rear wall, SD end at the front. Parts up, 10 below the lid, on 3
  standoffs (pod x = 21.4 − dx, y = 28 − dy). The 16-tall port stack stands 4.4 above the lid, so **the lid rises
  into a dome over it**, all behind x −43 (E2 still holds). The port mouths face out of the rear wall.
- The **GPS hood stands on the dome roof** and on an open-bottomed rear frame behind the tub. The AP.25E ground
  plane lies on the roof, front edge under a fixed lip, rear edge under a snap tab. Coax runs in a roof groove and
  down a dome rib between the USB pairs. Hood top 11.4 (≤ 12).
- The **BME280 bay** sits inside the rear frame under the ground plane (§7.4 deviation: beside the hood it hit the
  RJ45). It is walled off from tub air and vents to the open frame.
- Cell + LiPo Rider stay on the floor under the Pi, Rider USB-C at the rear wall below the ports.
- Width is asymmetric: interior y −28.8 … +30.5 (the Pi's jack side needs 30.5), outside −30.0 … +31.7 (E1 ok).
- **v0.5.3:** the P2's USB goes through a flat FPC USB-C ribbon to a breakout on the lidar board's back, so the
  floor channel the rigid breakout needed is gone. The floor has only the camera and lidar windows.
- **The aircraft CoM-shift must (≤ 12) fails at ~13.8 (v0.5.3)**: the Pi 4 with its ports is 46 g, and it and the cell sit
  aft of the shoe. No layout inside the envelope fixes it; see the README for the options.

## 1. Why a new case

There are two earlier pods, and neither carries the hardware that will now fly:

| | pod v0.4 | pod v0.2_pi3 |
|---|---|---|
| Computer | Pi Zero 2 W / Radxa Zero 3W | **Pi 3** (USB + RJ45 jacks removed) |
| TFS20-L lidar | yes (floor windows) | **no** |
| GPS | not modelled | not modelled |
| Checked against | tail mount v0.3 | the old v0.2 **skid bridge** only |
| Fits tail mount v0.3? | yes | **no**: the front sits at x +45.4 (E3 allows about +36 at its depth) and the corner columns reach \|y\| 34.0, where the mount's struts start |

The recorder (see `docs/datalog-design.md`) now targets a **Pi 3** with all five sensors, so v0.5 = the v0.2_pi3
layout + the v0.4 lidar pocket + a GPS bay. It must fit the **existing tail mount v0.3** without changing the mount.

The last printed case also failed on the P2 Pro: its **lens is offset from the centre of the face**, but the CAD put the
lens in the middle, so the camera didn't fit. §7.2 handles that.

## 2. Reference files

External reference meshes placed in `cad-ref/` (not tracked in git):

| file | use |
|---|---|
| `tailmount_v0.3/p4_tailmount_v0.3_drone_frame.stl` | the mount, **drone frame**. Every fit check runs against it |
| `tailmount_v0.3/scene.json`, `fit_and_sensor_checks.json`, `README.md` | where the pod sits, VPS/sonar numbers, the old check results |
| `pod_v0.2_pi3/pod_v02.py` | **start here**: Pi 3 layout, QR tongue + tab, P2 cradle, Cam3 posts, ribbon route, helpers (manifold3d) |
| `pod_v0.2_pi3/README_pod_v02.md`, `pod_v02_sheet.png` | Pi 3 preparation, power notes, what the layout looks like |
| `pod_v0.4/pod_v04.py` | **graft from here**: `LD` (TFS20-L dims), `lidar_parts()`, the floor windows, collar and ledge, `lidar_beams()` |
| `pod_v0.4/README.md`, `Benewake_TFS20-L_datasheet.pdf`, `pod_v0.4_section.png` | lidar wiring, window sizes, section view |

The old scripts import paths like `/data/pod/...` that do not exist here. Copy the functions you need into the new
code. Do not try to run the old scripts.

## 3. Frames and placement

- **Pod frame**: +x forward, +y left, +z up. Origin = centre of the QR shoe interface. **z = 0 is the lid's top face**.
  The body hangs below z = 0.
- **Drone frame** (as in the mount STL): +x forward, +y left, +z up, z = 0 on the ground under the skids.
- Pod frame → drone frame: **translate by (-110.32, 0, +94.6)**. No rotation.
- The pod slides onto the shoe from the front: it starts **28 mm forward** (+x) of home and moves back to home.

## 4. Hardware

Dimensions marked **measure** are assumptions. Put every one in a single `PARAMS` dict at the top of the code, so
calipers can correct them without touching geometry code.

| part | size (mm) | mass (g) | notes |
|---|---|---|---|
| InfiRay / Thermal Master **P2 Pro** | 27.01 × 18.05 × 8.70 body, lens ring Ø15.01 standing 1.1 proud (9.8 overall). Measured 2026-12-08. **Lens is NOT centred**: it sits in the 18 × 18 square at one end of the 27 side (§7.2) | 9 | USB-C **male** on a 27×9.8 face. FOV 56 × 42.2°. v0.5.3: a flat FPC USB-C extension's flanged female end goes on the plug; the ribbon carries it to the breakout (`fpc` params) |
| USB-C female breakout for the P2 | **measure** the one you have; 11.5 × 14.2 with a 3.3 mid-mount receptacle assumed | 1 | v0.5.3: lies face-up on foam tape on the lidar board's back, receptacle forward, the FPC ribbon's male end in it. Wired to the Pi 4's lower USB 2.0 port pins |
| Raspberry Pi **Camera Module 3** (official drawing) | PCB 25 × 23.862 × 1.12, corner radius about 2. 4 × Ø2.2 holes (Ø4.75 keep-out pads) on 21 × 12.5: 2.0 from each side and **2.0 from the ribbon edge**, so the far pair is 9.36 from the opposite edge. Lens Ø5.75 on the centreline, **14.4 from the ribbon edge** (9.46 from the opposite edge). Sensor block 10.8 × 10.8 standing 3.875; lens tip 6.98 in front of the PCB; 11.3 overall including the parts on the back (connector 5.71 band along one edge). Cut-out 8.9 × 7.3 at the ribbon edge | 4 | FOV 66 × 41°. 15–15 pin ribbon, 100 mm |
| **Raspberry Pi 3** B/B+ (official drawing) | PCB 85 × 56 × 1.4, corner radius 3. 4 × M2.5 holes (Ø2.75) on 58 × 49, first at (3.5, 3.5); origin = the corner on the SD/HDMI side. Parts up, with heights: GPIO 2×20 header along the far long edge, from x 7.1 to 57.9 (centre 32.5), 8.5 tall. CSI connector at x 45, 5.5 tall. DSI at the SD edge, 5.5 tall. Along the near long edge: micro-USB power at x 10.6 (about 3 tall, unused: 5 V comes in on the GPIO), HDMI at x 32 (6.5 tall, 15 wide, sticks out about 1.5 past the edge), 3.5 mm audio at x 53.5 (6 tall, sticks out about 2.5). B+: 4-pin PoE header near (x 61, y 46), 3 tall, and the SoC under a 1.5 tall heat spreader. Underside: microSD socket on the short edge, card sticks out 2.5; RAM chip about 1.2 | 31 stripped (**weigh**) | **USB and RJ45 jacks removed** (they were 16 and 13.5 tall). **HDMI, audio and micro-USB are still fitted**: model all three as keep-outs (`pi_jacks`, `fitted=True`). Do not disable unless hardware is physically modified. The Pi may shift in y to clear the wall. SoC heatsink ≤ 7 tall |
| **Benewake TFS20-L** | 21 × 15 × 7.87 | 1.35 | optics **down**. Copy `LD` from pod_v04.py. 0.8 mm 6-pin side connector + 3 mm plug, 8.4 × 2.2 |
| **GPS antenna**: Taoglas **AP.25E.07.0054A** active patch (measured 34.89; datasheet 35 × 35 × 4.5) | 35 × 35 ground-plane PCB, 25 × 25 × 2 ceramic patch centred on top, 4.5 overall. 54 mm Ø1.13 coax to an IPEX MHF I plug. Where the coax leaves the antenna: **measure** (assume the underside centre) | 9 (**weigh**) | patch **up**, in the hood (§7.3) |
| **GPS receiver**: **HW-542** carrier with a u-blox **NEO-M8N-0-10**, already wired with PPS (required, datalog-design.md) | PCB 22.0 × 17.33 (calipers; the last digit of 22.0x was hidden). About 6 overall with the module and the backup coin cell (**measure**). One Ø3 hole. IPEX socket and an **edge SMA connector** on one 17.33 edge; 5 wires (PPS, RXD, TXD, GND, VCC) leave the opposite edge | 4 | goes **in the tub or the hood**, within the 54 mm coax of the patch. The SMA isn't used: keep out 10 long × Ø6.5 past the edge unless physically desoldered (`gps_board.sma.fitted`) |
| **GY-BME280** breakout ("GYBMEP" silkscreen) | PCB 10.46 (calipers) × 13.0 (from the photo, **measure**) × 2.6 with parts. 4 wires soldered, no header pins. One Ø2.5 hole | 0.5 | must sit in outside air (§7.4). Same I2C address as a BMP280 (0x76) |
| 1S LiPo, **34 × 50 footprint** | placeholder **603450, 1200 mAh, 6 thick**. The bay is a parameter: `batt_t` from 5 to 10 (503450 1000 mAh up to 103450 ~2000 mAh) must pass every check, or report the largest that does | 23 | **A TEMPERO 455085 (2100 mAh, 86.16 × 49.18 × 4.51, measured) does not fit.** Searched against the v0.5 stand-ins: the only 86 mm free run is x −98…−11 under the Pi, which means a pod 42 mm longer at the back. That adds ~30 g behind the mount, and the aircraft CoM shift goes to ~14 (limit 12). Runtime with a 1200 mAh cell at ~5 W: ~45 min, more than one P4P battery |
| **Seeed LiPo Rider Plus v1.1** (charger + 5 V boost, replaces the PowerBoost) | PCB **40.88 × 25.60** (calipers) × 1.6. Board frame: u along the 40.88 side from the **USB-C end**, v across from the slide-switch edge. **USB-C charge port** on the u = 0 edge at v 17.2, 8.94 × 3.26, overhangs 1.6. **JST 2-pin cell socket** beside it at v 1.5–9.5, 6 tall, cable leaves towards u = 0. **USB-A 5 V out** on the u = 40.88 edge at v 3.5–18.5, 7 tall, overhangs ~2.5 (unused: power goes to the Pi from the 5V/GND pads; `rider.usb_a.fitted`, **measure** the overhang). Onboard OFF/5V/ON slide switch at u 23.7–32.0 on the v = 0 edge, top-actuated (not reachable once built). 8 pads along the v = 25.6 edge, u 14.1–32.0 (USB GND BAT GND 5V GND EN 3V3). 4 × Ø2.5 holes at u 11.1 / 38.3, v 1.9 / 23.4 (from photos, ±0.5). Everything else ≤ 3 tall | 6 (**weigh**) | parts up on the cell, **USB-C end at the rear wall** with an opening for the plug (§6.4) |
| SS12D00G3 slide switch, 3 mm LED | Switch body about 8.7 × 3.7 × 3.5, 3.0 handle, 3 pins at 2.0 pitch (C&K SS series; clones vary, **measure**). LED: Ø3.0 body, Ø3.8 flange, 5.3 tall | 1 | rear wall. The Rider's own switch is buried, so this one stays: wired to the Rider's EN pad (check the EN logic on Seeed's wiki before wiring) |
| Fasteners | 4 × M2.5 heat-set inserts + M2.5×6 (lid); 3 × M2.5×10 F-F nylon standoffs (Pi) | 3 | |

Wiring, for cable routing only: GPS on UART pins 8/10, PPS on GPIO18 (pin 12). Lidar and BMP280 share I2C-1 (pins 3/5,
addresses 0x10 and 0x76). 3V3 from pin 1/17. 5 V in on pins 2/4, GND on pin 6. LED on a spare GPIO (the Rider has no low-battery pin; read the cell voltage another way or not at all).
Leave a ≥ 3 × 3 mm channel from each sensor to the header.

## 5. Hard envelope (from the mount as built)

These numbers were measured from the mount STL. Checks in §8 recompute them from the STL; the numbers below are
for design.

| id | rule (pod frame) | why |
|---|---|---|
| **E1** | every point of tub + lid with **x ≥ −43** has **\|y\| ≤ 32.5** (corner columns and screw bosses included) | the mount's struts run down the pod's sides at \|y\| ≥ 34 from x −15 to +46, as low as z −50. Anything at home x ≥ −43 passes through that zone during the 28 mm slide-in |
| **E2** | nothing above z = 0 for **x ≥ −43** except the QR tongue and tab, **copied unchanged** from v0.2_pi3 `lid()` (QR dict, `dt_half`, tongue, tab, gussets, Ø3.4 lock hole) | the shoe and thumb screw live there. Behind x −43 the GPS hood may rise to **z ≤ +12** (the aircraft belly is ~108 above ground, i.e. z +13.4) |
| **E3** | the front of the body, at every height z, stays behind **x_front(z) ≤ 63.1 + 0.839·z** (z ≤ 0, so it gets stricter lower down: 40.8 at z −26.6, 37.3 at z −30.8) | keeps the pod outside the downward Vision Positioning cameras' field: 35° + 5° margin from the lens rim at drone (−41.5, ±32.4, 100.2), plus 1 mm |
| **E4** | body bottom **z ≥ −34** | keeps ≥ 60 mm off the ground (v0.4: 68) |
| **E5** | sliding the pod from home + 28 mm back to home: gap to the mount **≥ 1.0 mm** throughout | slide-in path |
| **E6** | behind x −43: \|y\| ≤ 40 | margin to the rear legs (≈ \|y\| 81) and the zip-tie bands |

Consequence: the Pi 3 (85 long) cannot centre on the shoe the way the Zero pods did. **The body grows rearward.**
Expect roughly x −55 to +37. The Pi runs the full length, SD end at the rear wall.

## 6. Layout (start here; let the checks decide the final numbers)

Side section, front on the right:

```
 z=0  ═══════lid═══════[tongue+tab]═════════════      ┌GPS hood┐ (x ≤ −43, z ≤ +12)
      │  Pi 3 parts-up on 10 mm standoffs, SoC heatsink under lid vents │
      │──────────────── Pi PCB  (z ≈ −11.6 … −13) ──────────────────────│
      │ LiPo Rider       │  TFS20-L    │   P2 Pro (tilted 12°) │
      │ on 1S cell       │  optics ↓   │   Cam3   (tilted 12°) │  ← front wall follows E3
      └══floor══════════[rx][tx]══════════[windows]═══════════┘
     rear (SD, USB charge, switch, LED)                         front
```

1. **Lid + Pi**: as v0.2_pi3. Pi hangs parts-up on 3 standoffs. No standoff on the front HDMI-side hole, because
   the CSI ribbon runs over it. The lid keeps the vent slots over the Pi but **not** over the QR tongue.
2. **Cameras**: keep the v0.2_pi3 **relative** pose. Both tilted 12° forward, axes parallel, P2 at y +13.6, Cam3
   at y −16.0, same lens heights. Move the pair as one unit in x until the front wall passes E3. Keep
   `frustum("v2")` (Camera Module 2 on the same posts) as a check too.
3. **Lidar**: v0.4 pocket, windows, collar and cable slot, placed on the floor **behind the cameras, near y = 0**,
   PCB long side along y. The receiver/emitter axes must sit outside both camera frustums and ≥ 2 mm from any rib.
   Connector edge faces a side gap that leads up to the header.
4. **Cell + LiPo Rider**: the cell on floor ribs at the rear (not over the lidar), the Rider parts-up on the cell
   (foam tape, 0.3) with its **USB-C end at the rear wall**. The Rider is 40.88 long against a 34 cell, so its front
   end (plus the USB-A, if fitted) reaches the lidar unless the stack moves back. **Move the rear wall back** as far
   as it needs, ~3 mm without the USB-A or ~5 with it. Behind x −43 that costs nothing in E1. Don't shorten
   the Rider or move the lidar into a frustum to avoid it. The cell's sides must be walled or ribbed (retention, §8).
5. **Rear wall**: microSD slot (16 wide, centred on the Pi's SD), **USB-C opening for the Rider** (≥ 12 × 7, so a
   cable's overmould fits), switch (lever reachable), LED. All reachable with the pod on the drone: nothing from the
   GPS hood within 6 mm of them.
6. **Corner columns**: the v0.2_pi3 columns stick out past the walls and break E1. In the x ≥ −43 zone, use
   **internal** bosses or columns inset so that the outside stays inside \|y\| ≤ 32.5. Rear columns may stick out (E6).
7. **Walls 1.2, floor 1.2, lid 1.6** (as before). Tub-to-lid seam with a 1 mm lip or rebate, so light can't get to
   the lidar receiver through the seam.

## 7. Feature requirements

### 7.1 Thermal and light
- Pi SoC: lid vents above it, open area ≥ 150 mm². No vent within 10 mm of the lidar windows (stray light).
- Print in **black** ASA (sun) or PETG. A translucent tub is not allowed (lidar crosstalk).

### 7.2 P2 Pro (this is what broke the last print)
The earlier pods assumed the lens sits in the centre of the 27 × 18 face (`P2` dict, `lens_r` on the face centre). It
doesn't, so the printed P2 did not fit. In v0.5 the body and the lens are separate parameters:

| param | meaning | default |
|---|---|---|
| `p2_L`, `p2_W`, `p2_T` | body along the 18 side, across the 27 side, thickness **without** the lens ring | 18.05, 27.01, 8.70 (measured) |
| `p2_lens_du` | lens centre minus face centre, along the 18 side, + = towards the USB-C end | 0.0 (photos: within ±0.3) |
| `p2_lens_dv` | same, along the 27 side, + = towards pod +y when fitted | **+4.6**. Lens centre is 8.6–9.2 from the lens-end edge (photos 8.6, caliper 9.19), so 13.5 − 8.9 = 4.6 ± 0.3; the 0.5 allowance covers the whole spread. **Fit the lens end outboard (+y)**: the other way round puts the body edge at y +31.7, leaving 0.8 for the wall, which fails E1 |
| `p2_lens_d`, `p2_lens_h` | lens ring outer diameter, and how far it stands proud of the face | 15.01 (measured), 1.1 (from photo, = 9.8 − 8.70) |
| `p2_plug_dv`, `p2_plug_len` | USB-C plug centre offset along the 27 side, plug length past the body | 0.0 (centred through the thickness too); 8.1 past the body: a 1.4 black collar about 9 × 7, then 6.7 of metal plug. Relieve the collar, don't clamp on it |

How to measure: calipers from the lens ring's edge to the two nearest body edges, add the ring radius, and subtract
half the body size. Photograph the face square-on next to a ruler and put the photo in `cad/pod_v05/ref/` as a cross-check.

Rules:
- **Place by the lens, not the body.** The P2 lens centre and axis stay where v0.2_pi3 put them (relative to Cam3: same
  baseline, same 12° tilt, parallel axes). The body pocket and plug exit are built around the lens using the offsets,
  so the overlay geometry doesn't change. Recompute the body's position and re-run the clearances.
- Lens window, lens-ring relief and the P2 frustum are all centred on the **lens**, never on the body.
- Every P2 feature (pocket, relief, window, plug exit, breakout slot) is derived from these params. No hard-coded copy.
- The pocket fits the body with 0.3 clearance per side. The lens ring has ≥ 0.5 radial clearance to its relief.
- Report `p2_lens_window_margin` = window radius − (lens ring radius + offset error allowance 0.5). Must be ≥ 0.
- Drop-in cradle as v0.2_pi3 `cradle()`: pocket open on top, a finger notch, lens-ring relief, and a plug exit to the
  FPC ribbon. v0.5.3: **no opening in the floor for it.** A rigid breakout on the plug follows the 12° tilt down
  through the floor (v0.5–v0.5.2 cut a hole there, beside the lidar Rx window); the flat ribbon rises instead.
- The P2 must come out without opening anything except the lid.
- **The pocket is a sleeve**: walls on all four sides of the body, at 0.3 clearance, over at least 80% of the body's
  thickness. Cut the window, lens relief, frustum and plug exit **out of** the sleeve (difference), never intersect
  the sleeve with them. (The first build did `body ^ win ^ frustum`, which kept only the part inside the lens window,
  so nothing held the camera.) The retention check in §8 enforces this.
- **Hold-down**: the Pi PCB sits over the P2's back, so the lid can't reach it. Use a foam pad between the P2's back
  and the Pi's underside (state its uncompressed thickness in the README, which is the gap + 1.5) or a printed clip
  on the sleeve.

### 7.3 GPS hood
- A raised bay on the **lid**, fully at **x ≤ −43** (it may overhang the rear wall by up to **28 mm**: the AP.25E's
  35 × 35 ground plane needs 38.8 with walls). Top ≤ z +12. Patch antenna facing up under a ≤ 1.0 mm printed roof, or
  open-topped with a 45° chamfered retaining lip that covers ≤ 4 mm of the ground plane's edge (the ceramic is 5 in from
  each edge). **No metal above the patch.** Walls on all four sides of the ground plane (retention, §8).
- The receiver board (HW-542) goes in the tub or under the patch in the hood, wherever it fits. Route the coax
  ≤ 50 mm (it is 54) with no bend tighter than R 5. If it is in the tub, it sits in a walled pocket or on a pin through its Ø3 hole.
- Floor of the hood ≥ 1.6 thick, with a 0.2 mm recess on the underside for **copper tape** (a ground/shield plane
  between the patch and the Pi).
- Cable hole (Ø 5) down into the tub, at the hood's front edge.
- Printable on the lid in its print orientation (lid underside down) with no supports: overhangs ≤ 45°, bridges ≤ 15 mm.
- Sky view isn't checked in CAD (we don't have the aircraft scan in the drone frame). It is a field test, §9.

### 7.4 BMP280 bay
- **Beside** the GPS hood (to its ±y side, where E6 allows |y| ≤ 40), not behind it: the hood already takes the
  rear overhang. **Walled off from the tub air**, with ≥ 4 side vent slots (1.2 wide), shaded from above. ≥ 15 mm
  from the LiPo Rider and the cell. Sized for the GY-BME280 (13.0 × 10.46 × 2.6, 4 wires out of one short edge).

### 7.5 Spare
- Reserve a 16 × 16 × 4 floor spot near the pod's centre for an IMU breakout (`docs/datalog-design.md`), with 2 × M2
  pilot holes. Nothing else may use it.

## 8. Checks (`checks.py` writes `report.json`; every must has to pass)

| check | pass |
|---|---|
| tub, lid each watertight, single body | yes |
| E1–E4, E6 point-wise on the exported meshes | 0 violations |
| E5 sweep: pod at home + dx, dx = 0…28 step 1, min distance to the mount **below z = 0** (the GPS hood: to all of the mount) | ≥ 1.0 |
| pod at home vs mount below z = 0 | ≥ 1.0 (v0.4 was 1.06) |
| mount material above the pod footprint | none below z +0.3 (the shoe sits 0.3 over the lid by design: QR `gap`) |
| P2, Cam3, v2 frustums (FOV + 2°, 60 long) vs own tub/lid and vs mount | 0 hits |
| lidar beams (`lidar_beams()`) vs tub and mount | 0 hits; window radius − beam radius ≥ 0.2 |
| internal clearances between component stand-ins | ≥ 0.3 everywhere; cell ↔ Rider/Pi keep-outs ≥ 2 |
| **retention** (`retention.py`, written by the spec author, don't edit it): for each part in `PARAMS["retain"]`, tile its 4 side faces into 1 mm patches; a patch counts if housing lies within 0.05–0.6 mm outside it | its self-test passes, and every side face ≥ `min`; the face towards the part's exit (plug/connector) ≥ `exit_min`. **p2** 0.6 (plug face 0.3), **ld_pcb** 0.5, **battery** 0.3, **gps_patch** 0.5. Component names must stay `p2`, `p2_plug`, `ld_pcb`, `ld_conn`, `battery`, `gps_patch` |
| housing mass (PETG 1.27 g/cm³ × 0.92) | should ≤ 45 |
| pod all-up | should ≤ 150 |
| pod CoM, pod frame | report (v0.5.1: no longer a must, see the top) |
| aircraft CoM shift (P4 1380 g at the motor centre, motors ±123.7, mount 34 g at (−94.9, 0, 87.9)); wiring and fastener mass at the tub's centroid | **must ≤ 12 aft** (v0.4 setup: 9.0) |
| battery bay sweep `batt_t` 5.5 → 10 | report the largest that passes |

Measure distances mesh-to-mesh (sample both surfaces densely, e.g. `trimesh.sample.sample_surface_even` at ≤ 0.5 mm
spacing, plus `trimesh.proximity`), not vertex-to-vertex: mesh vertices can be far apart.

Self-test of the checker before trusting it: a box at x −38.8…+40.0, \|y\| ≤ 32.5, z −26.6…0 (about the v0.3 shell)
**must pass** E1–E5 (its gap to the mount below z = 0 is about 2.0). A box at x −45…+46, \|y\| ≤ 34, z −31…0
**must fail** E1, E3 and E5 (gap about 0.5). Commit both results.

## 9. Physical acceptance (after printing)

1. Print the coupons first (§10). **P2 coupon: the camera drops in with no force and the whole lens ring shows
   through the window with no lip in view.** Then the dovetail slice slides into the shoe with finger force, and the lock screw bites.
2. Dry-fit every part. Note any measured dimension that differs by > 0.3 mm in `PARAMS` and rebuild.
3. On the drone, outdoors, 10 min after power-on: GPS ≥ 8 sats, HDOP < 2 (the pod's own pre-flight check).
   Compare against the same module lying in the open. If it loses > 3 sats, the hood location is wrong: rethink it
   (e.g. a puck on the top shell, not over DJI's own GPS).
4. `vcgencmd get_throttled` = `0x0` after a 20 min recording with all sensors. If not, swap the boost converter.
5. DJI GO 4: no compass warning after recalibration, VPS works with the pod fitted, the pod is out of the DJI frame at −90°.

## 10. Deliverables and phases

Code in **`cad/pod_v05/`** in this repo. Python 3 + manifold3d, trimesh, shapely, numpy, scipy, matplotlib in
`cad/.venv` (gitignored). Generated STLs, PNGs and `report.json` go to `cad/pod_v05/out/` (gitignored). Commit the
code and a `README.md`.

| phase | output | done when |
|---|---|---|
| 0 | `checks.py` + mount loader + envelope functions | the §8 self-test gives the expected pass/fail |
| 1 | `PARAMS`, component stand-ins (boxes/cylinders), layout only | all component clearances ≥ 0.3, frustums clear of each other's parts, report written |
| 2 | tub + lid with the QR tongue/tab copied verbatim | all §8 musts pass |
| 3 | GPS hood + BMP280 bay + IMU spot | still all pass; hood printable (overhang report) |
| 4 | `render.py`: sheet like `pod_v02_sheet.png` (assembled, exploded, side section, front section, top with dims, on the mount) | PNG written, nothing clipped |
| 5 | coupons: **P2 cradle + its floor window cut out as one block (print this first)**, 10 mm dovetail slice, lidar floor window patch (25 × 30), Pi standoff pattern plate | 4 small STLs |
| 6 | `README.md`: changes from v0.4/v0.2_pi3, print settings, assembly order, every **measure** item, the `report.json` summary | written |
| 7 (v0.5.1) | rework for the real parts: switch `pod.py` to `pi_jacks`, `rider`, `cell`, `gps_patch`, `gps_board`, `bmp_board` and delete the superseded dicts (`pb`, the old `gps` sizes, `bmp`, `batt`). Fix the P2 sleeve (§7.2). Coupons: the P2 coupon holds the **whole sleeve height**, and the Pi plate gets its standoff posts. README updated: the HDMI/audio claim goes, and the foam pad goes in | `checks.py` exits 0 with every must passing, the retention rows included. Or it stops and reports which must fails, and by how much |

Must-nots: do not change the QR tongue/tab or anything about the mount. Do not move the cameras relative to each
other. Do not mark a check passed by loosening its threshold. If a must can't be met, stop and write down which
one and by how much.

Last printed-case problem: **the P2 Pro did not fit, because its lens is offset from the centre of its face** and the CAD
assumed it was centred. §7.2 and the P2 coupon exist to stop that happening again.
