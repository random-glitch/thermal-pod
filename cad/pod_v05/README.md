# Pod v0.5.2: printed case for a full Pi 4 B + InfiRay P2 Pro + Cam Module 3 + TFS20-L + GPS

Built from `docs/pod-v0.5-case-spec.md` (v0.5.2 block at the top). `params.py` holds every dimension and
`pod.py` all the geometry. `checks.py` runs the §8 table and writes `out/report.json`, `coupons.py` exports
the print files and `render.py` the overview sheet. Run them with `../.venv/bin/python` from this directory.
A full `checks.py` run takes about 13 minutes.

## Layout (v0.5.2)

* **Raspberry Pi 4 B, all ports fitted**, parts up, 10 mm below the lid on 3 standoffs, **turned 180°**: the
  USB/RJ45 end is at the rear wall and the SD end at the front. The side jacks (USB-C, 2 × micro-HDMI, audio)
  face +y, hence the asymmetric width: interior y −28.8 … +30.5, outside 61.7 wide (E1 limit 65).
* The USB/RJ45 stack is 16 tall, so it stands 4.4 above the lid line. **The lid rises into a dome over it**
  (x −66.7 … −43, all behind the E2 line). The dome is open at the rear so the port mouths stick out of
  the rear wall 1.2. Ribs in the gaps between the port blocks keep the roof bridges ≤ 15.
* **GPS:** the AP.25E patch's ground plane lies on the dome roof inside an open-topped hood. Its rear half
  overhangs onto an open-bottomed frame behind the tub. A fixed lip holds its front edge and a lip on a
  flexible tab in the frame's rear wall snaps over its rear edge. The coax runs in a groove in the roof and
  down through the dome rib between the USB pairs to the HW-542 board, which sits under the lid over the RAM.
* **BME280** in a walled bay inside the rear frame, under the ground plane: shaded, cut off from tub air, with
  four vent slots into the open frame. The wire goes through the bay floor and into the tub through a Ø3
  hole in the rear wall. Seal both holes with hot glue.
* **Power:** the 603450 cell sits on floor ribs between side rails and a rear fence, under the Pi. The LiPo
  Rider Plus is foam-taped on the cell with its USB-C at the rear wall, below the port stack. The switch
  and LED go through the rear wall.
* **Cameras and lidar:** unchanged from v0.5.1. The P2 Pro is placed by its lens (lens end outboard) in a full
  sleeve that now surrounds the body. Cam3 sits on its 4 posts. The TFS20-L pocket is behind the cameras.
  The Cam3 ribbon climbs the front wall in front of the lid bosses, then runs back over the Pi at y 7–23 to
  the CSI connector.
* **QR shoe interface:** unchanged (tongue, tab, lock hole), so it fits the same tail mount.

## Using it

* **Leave the blue USB 3 ports empty in flight.** USB 3 radiates in the GPS L1 band, and the patch is right
  above them.
* Below the hood frame, the lower port row (USB 2, USB 3 and the RJ45's lower half) is reachable. The upper
  row is partly behind the frame and the BME bay. Take the lid off to use those ports on the bench.
* The microSD card is at the front end of the board, underneath. Change it with the lid and Pi out.
* The HW-542's edge SMA must come off (it would hit the lid). Use the IPEX connector for the patch.
* SoC heatsink ≤ 7 tall. No heatsink on the RAM, because the GPS board sits over it.
* Battery: 603450 (1200 mAh, ~23 g) is the default. The bay takes a cell up to 7.5 thick.

## Files

| file | role |
|---|---|
| `params.py` | every dimension, incl. the **measure** values; `require_measured()` stops the build if one is None |
| `geom.py` | manifold3d helpers (cube/cyl/extrude/prism, `^` = intersection) |
| `pod.py` | all geometry: `tub()`, `lid()` (plate + QR + `dome()` + `hood()` + `bmp_bay()`), `shoe()`, `frustum()`, `lidar_beams()`, `components()` |
| `checkkit.py` | shared envelope, sweep and self-test kit (§5, §8 primitives) |
| `retention.py` | the "held in place" must: wall coverage on each side face of the P2, lidar board, cell and GPS patch |
| `checks.py` | §8 table → `out/report.json`; exit code = all *must* rows pass |
| `coupons.py` | `out/tub.stl`, `out/lid.stl` + 4 print-test coupons |
| `render.py` | `out/pod_v05_sheet.png` overview drawing |

## Print settings (PETG)

* 0.4 mm nozzle, 3 walls, 0.2 mm layers; density modelled as 1.27 × 0.92 ≈ 1.17.
* **tub:** print open side up, standing on its floor. The floor windows print as openings, with chamfered
  lidar windows. No supports: the worst overhangs are 45° (boss wedges, cell fence).
* **lid:** print plate down. The dome, hood walls and BME bay all rise from it. The dome roof spans ≤ 15
  between ribs (the RJ45 side has a 45° corbel). The hood ledges under the ground plane are 45°. **One flat
  1.3 mm overhang** under the fixed front lip: it bridges fine, but check it on the first print.
* Print the coupons first:
  - `coupon_p2_cradle`: the full P2 sleeve with its floor window, front wall and side wall. The P2 must drop
    in with no force, sit still, and show the whole lens ring through the window.
  - `coupon_dovetail`: must slide onto the mount with finger force, and the lock screw must bite.
  - `coupon_lidar_patch`: the floor with both lidar windows and the plug notch.
  - `coupon_pi_plate`: the Pi 4 sits on its 3 posts; also a template for the boss and column holes.
* Dry-fit **cold**: PETG creeps when warm.

## Assembly order

1. Heat-set the M2.5 inserts: 2 rear columns + 2 front lid bosses.
2. TFS20-L into its pocket: barrels over the windows, cable plug over the +y wall notch.
3. USB-C breakout (wired to the Pi's lower USB 2.0 port pins) face-up on 1.3 mm foam tape on the back of the
   lidar board, receptacle facing forward. Plug the FPC ribbon's male end into it.
4. Push the ribbon's flanged female end onto the P2 plug (flange up), then drop the P2 into its sleeve, lens
   down into the window. The ribbon rises straight up in front of the lidar pocket; fold any spare length flat
   on top of the breakout (5 mm of height is kept free there, under the Pi). Kapton over the fold.
5. Cam3 onto its 4 posts, ribbon connected.
6. Cell onto the floor ribs (foam both faces). Rider foam-taped on top, USB-C into its rear-wall opening.
   Switch and LED into their holes.
7. Pi 4 onto the 3 standoffs on the lid (screws through the lid). HW-542 under the lid over the RAM,
   wires to the GPIO. Feed the patch coax down the dome rib hole and plug it into the IPEX.
8. Ground plane onto the dome roof: front edge under the fixed lip, then press the rear edge down until the
   tab snaps over it. A strip of VHB under it stops rattle.
9. BME280 into its bay, wire down through the floor hole and in through the rear wall.
10. Lower the lid and Pi into the tub (ports drop into the open-topped rear notches). 4 × M2.5 at the corners.

## Measure list (placeholders in `params.py`)

Measured 2026-12-08 (enforced by `require_measured()`): P2 body 18.05 × 27.01 × 8.70, lens offset 4.6 along
the 27 side, ring Ø15.01 standing 1.1 proud, plug centred, 8.1 long. LiPo Rider 40.88 × 25.60 by calipers.

Still to measure or weigh:

* **Pi 4 weight** with its ports: 46 g assumed (the official figure).
* **HW-542 height** (6 assumed) and weight; **BME280** long side (13 assumed).
* **FPC USB-C ribbon** (arrives 12 Dec): which end is male/female, ribbon length and width, and each end's
  shell + flange plate (placeholders: female shell 9.0 × 3.3 × 7.5 with a 15 × 0.8 flange plate, male housing
  3 long × 3.6 tall outside the breakout, ribbon 10 wide).
* **USB-C female breakout**: 11.5 × 14.2 with a 3.3 mid-mount receptacle assumed.
* **Rider USB-A overhang** (2.5 assumed) and the Rider's weight.
* **Cell** actual thickness and weight once you buy it (603450 assumed: 6 thick, 23 g).
* Any dimension that differs from `params.py` by > 0.3 mm: fix it, rebuild, rerun `checks.py`.

## Checks (out/report.json)

Run of 2026-12-10 (v0.5.3, FPC USB ribbon, `selftest_pass: True`). Every must passes **except the aircraft CoM shift**.

| row | value | limit | verdict |
|---|---|---|---|
| watertight tub / lid | 1 body each | 1 body, watertight | PASS |
| E1 / E2 / E3 / E4 / E6 violations | 0 each | 0 | PASS |
| hood top (x < −43 max z) | 11.4 | ≤ +12 | PASS |
| E5 sweep min gap (dx 0..28) | 1.852 at dx 28 | ≥ 1.0 | PASS |
| home gap to mount below z = 0 | 2.799 | ≥ 1.0 | PASS |
| mount material over the pod footprint | 0 | 0 | PASS |
| frustum p2 / cam3 / v2, lidar beams | 0 mm³ | 0 | PASS |
| lidar window margin rx / tx | 0.249 / 0.294 | ≥ 0.2 | PASS |
| component overlap with tub/lid | 0 mm³ | 0 | PASS |
| worst comp-comp clearance | 0.471 (gps_board–pi_parts) | ≥ 0.3 | PASS |
| keep-out Rider pcb / parts ↔ Pi | 10.9 / 3.9 | ≥ 2.0 | PASS |
| BME280 to cell / Rider pcb / Rider parts | 31.3 / 24.2 / 18.9 | ≥ 15 (should) | PASS |
| retention p2 / ld_pcb / battery / gps_patch | worst face 0.38 (exit) / 0.40 (exit) / 0.67 / 0.94 | per part | PASS |
| housing mass | 46.8 g (tub 27.6 + lid 19.2) | ≤ 45 (should) | MISS |
| pod all-up | 166.2 g | ≤ 150 (should) | MISS |
| pod CoM x (pod frame) | −23.3 | report | — |
| **aircraft aft CoM shift** | **13.82** (v0.4 flew at 9.0) | **≤ 12 (must)** | **FAIL** |
| battery bay max cell thickness | 7.5 (8.0 fails) | report | — |

## Known deviations

* **Aircraft CoM shift 13.8 mm misses the 12 mm must by 1.8 mm.** It's a weight problem, not a
  layout one: the Pi 4 (46 g with its ports), the cell (23 g) and the case (47 g) all sit aft of the shoe,
  and the envelope gives nowhere further forward to put them. Estimated fixes:

  | change | shift |
  |---|---|
  | as built | 13.8 |
  | ~10 g cell (e.g. 402540, ~500 mAh, ~20 min) | ~12.8 |
  | USB/RJ45 stack desoldered (also drops the dome) | ~12.7 |
  | both | ~11.6 |
  | 20 g ballast at the drone's nose (+120 mm) | ~12.1 |

  The 12 mm limit is this spec's own margin, not a DJI figure. Flying at 13.8 is a hover test away: watch
  for a nose-up tendency and the aircraft drifting backwards on release.
* The BME280 bay is under the ground plane, not beside the hood (§7.4): beside the hood it hit the RJ45's
  overhang. It is shaded and walled off from the tub, which is what §7.4 is for.
* The fixed front lip of the GPS hood has a flat 1.3 mm underside (no chamfer: one would hit the ground
  plane's edge).
