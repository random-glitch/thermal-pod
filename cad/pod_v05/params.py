"""Pod v0.5 parameters.

Every dimension from docs/pod-v0.5-case-spec.md lives in PARAMS here. Values
marked **measure** in the spec are assumptions the README lists for calipers;
a measured value that is still None stops the build (see require_measured()).

Pod frame: +x forward, +y left, +z up, origin = centre of the QR shoe
interface, z = 0 is the lid's top face (body hangs below).
"""

POD_TO_DRONE = (-110.32, 0.0, +94.6)   # pod frame -> drone frame, no rotation (§3)
MOUNT_STL = __import__("os").environ.get("THERMALPOD_MOUNT_STL", "cad-ref/mount.stl")

PARAMS = dict(
    version="v0.5.2",
    # ---------------------------------------------------------------- hard envelope (§5)
    env=dict(E1_y=32.5, E1_x=-43.0, E3_a=63.1, E3_b=0.839, E4_zmin=-34.0,
             E5_gap=1.0, E5_sweep=28.0, E6_y=40.0, shoe_over_z=0.3),

    # ---------------------------------------------------------------- shell
    wall=1.2, floor=1.2, lid_t=1.6,
    # body placement, driven by the layout (see pod.py): outer faces
    x_front_out=34.5,      # E3 binding at floor bottom: 63.1 + 0.839*zfb = 34.65
    z_floor_top=-32.6,     # floor bottom -33.8 (E4 >= -34)
    # cavity is asymmetric: the Pi (85 long, x0 -54.2) grows the body rearward (5.1).
    # front inside = x_front_out - wall; CY: Cam3 PCB edge at y -28.5 needs >= 0.3 -> 28.8.
    # v0.5.2 (full Pi 4): the Pi is turned 180 deg so its USB/RJ45 stack is at the rear; the board's rear
    # edge is at -63.6 and the cavity ends 0.4 behind it. The ports stand 1.2 out of the rear wall.
    # CY is the -y inner wall; CYp the +y one, 1.7 wider so the side jacks (audio overhang to y 30.2) clear 0.3.
    cav=dict(x0=-64.0, x1=33.3, CY=28.8, CYp=30.5),

    # ---------------------------------------------------------------- v0.2 QR (copied unchanged, §6.1/E2)
    qr=dict(shoe_x=(-13.5, 13.5), shoe_y=17.5, shoe_r=4.0, web=2.5, chan=4.0, dt_bot=6.0, dt_top=8.0, stop=2.0,
            clr=0.2, gap=0.3, tongue_gap=0.5, tab_t=3.0, tab_y=17.5, lock_y=12.5, hole=3.4, insert_d=4.0,
            insert_len=5.7),

    # ---------------------------------------------------------------- columns / bosses
    # rear: external columns (x <= -43 so E6 |y|<=40 applies); front/mid: internal
    # bosses inset under the lid so the outside stays |y| <= 32.5 (E1).
    col=dict(r=3.2, insert_d=3.6, insert_depth=4.6, pilot_d=2.2, screw_hole=2.8,
             # y 32.0: the disc stops at the cavity wall (28.8). x -57.0: the screw head clears the
             # BME280 bay on the GPS shelf (x <= -59.8) and the disc clears the cell rails (x >= -51.3)
             rear_xy=(-57.0, 32.0),
             # front bosses in front of the Pi (front edge 21.4): x 22..28 leaves the Cam3 ribbon fold
             # x >= 28.3; y 26.5 leaves the ribbon run over the Pi (y <= 23.2) 0.3 clear
             boss=dict(x=25.0, y=26.5, r=3.0, z_top=-1.6, z_bot=-6.2, gus_y=28.8)),

    # ---------------------------------------------------------------- Raspberry Pi 4 B, all ports fitted (§4, v0.5.2)
    # Official mechanical drawing (raspberry-pi-4-mechanical-drawing.pdf). Board frame: dx along the 85 side
    # from the microSD end, dy across from the USB-C/HDMI/audio edge, parts up. Fitted turned 180 deg in plane,
    # component side up, hanging 10 below the lid: pod x = x_front - dx, pod y = y_jack - dy. So the USB/RJ45
    # stack is at the rear (under the lid dome), the side jacks face +y, the GPIO header runs along -y.
    pi=dict(L=85.0, W=56.0, pcb=1.4, x_front=21.4, y_jack=28.0,
            holes=((3.5, 3.5), (61.5, 3.5), (3.5, 52.5), (61.5, 52.5)),
            no_standoff=(3.5, 3.5),   # the Cam3 ribbon runs over this hole
            standoff=10.0, bot_keepout=1.3,
            # (dx0, dx1, dy0, dy1, height above the PCB top)
            parts=dict(header=(7.0, 57.7, 49.8, 55.0, 8.5),
                       soc_sink=(21.5, 37.0, 25.0, 40.5, 7.0),   # SoC + heatsink, <= 7 tall
                       ram=(39.0, 51.0, 26.0, 40.0, 1.2),        # no heatsink on the RAM (HW-542 above it)
                       vl805=(55.5, 63.3, 19.9, 28.0, 2.5),
                       wifi=(7.0, 17.5, 37.0, 48.0, 1.5),
                       dsi=(2.0, 5.3, 17.0, 39.0, 5.5)),
            csi=(45.0, 47.5, 2.0, 22.0, 5.5),
            ports=dict(eth=(66.5, 87.8, 37.9, 53.4, 13.5),
                       usb3=(70.2, 87.8, 20.3, 33.5, 16.0),     # blue pair: leave empty in flight (GPS L1 noise)
                       usb2=(70.2, 87.8, 2.25, 15.5, 16.0)),
            # side jacks on the dy = 0 edge: (dx centre, width, depth in from the edge, height, overhang)
            jacks=dict(usb_c=(11.2, 9.0, 7.4, 3.2, 1.1), hdmi0=(26.0, 7.5, 7.6, 3.5, 1.5),
                       hdmi1=(39.5, 7.5, 7.6, 3.5, 1.5), audio=(54.0, 7.0, 12.5, 6.0, 2.2)),
            sd=dict(dx=(0.5, 15.0), dy=(21.0, 35.0), card_out=2.5),   # underside, at the dx = 0 end
            under=((64.0, 85.0, 2.0, 54.0), (7.0, 57.7, 49.8, 55.0)),  # through-hole pins below the PCB
            mass=dict(pcb=28.0, parts=4.0, ports=12.0, jacks=2.0)),    # 46 g total **weigh**

    # ---------------------------------------------------------------- InfiRay P2 Pro (§7.2, measured 2026-12-08)
    p2=dict(L=18.05, W=27.01, T=8.70,            # body; lens ring stands 1.1 proud (9.8 overall)
            lens_du=0.0,      # lens centre minus face centre along the 18 side, + = USB-C end
            lens_dv=4.6,      # along the 27 side, + = pod +y when fitted (lens end outboard)
            lens_d=15.01, lens_h=1.1,
            plug_dv=0.0, plug_len=8.1,
            plug_collar=(9.0, 7.0, 1.4),          # collar size along (v, w) and its length along u
            exit_w_bot=-0.4,                      # plug-exit cut bottom w: below the collar underside (relief, don't clamp)
            pitch=12.0, y=13.6, clr=0.3, wall=1.6,
            sleeve_w=7.6,     # sleeve walls up to w 7.6 of the 8.7 body = 87% (spec 7.2: >= 80%)
            pad_extra=1.5,    # hold-down foam: uncompressed = gap to the Pi underside + 1.5
            hfov=56.0, vfov=42.2, fov_margin=2.0,
            window_r=8.4,     # floor window: >= lens r + 0.5 allowance + silhouette margin
            relief_clr=0.55,  # radial clearance of the ring to its relief (>= 0.5)
            offset_allow=0.5, # p2_lens_window_margin allowance for lens-centre error
            # v0.5.3: flat FPC USB-C extension (measure exact connector dimensions). Its flanged
            # female end goes on the P2 plug, the ribbon rises in front of the lidar pocket and its male end
            # plugs into the USB-C breakout lying on the lidar board's back. A rigid breakout on the plug
            # followed the 12 deg tilt down through the floor (v0.5-v0.5.2 cut a hole for it).
            fpc=dict(f_shell=(9.0, 3.3), f_len=7.5,       # female receptacle shell (v, w) and length along u
                     plate=(15.0, 0.8),                   # flange plate with ears (v width, thickness), on the +w side
                     ribbon_w=10.0, ribbon_t=0.3, bend=1.0, # ribbon width, thickness, riser depth incl. bend
                     m_len=3.0, m_h=3.6,                  # male housing outside the breakout (x length, z height)
                     slack_h=5.0,                         # folded spare ribbon on top of the breakout
                     mass=3.0),
            breakout=dict(L=11.5, W=14.2, H=3.3, foam=1.3, mass=1.0),  # USB-C female breakout incl. mid-mount receptacle
            mass=9.0),

    # ---------------------------------------------------------------- Camera Module 3 (§4)
    cam3=dict(W=25.0, H=24.0, pcb=1.0, total=11.5, lens_from_top=9.5, holes_from_top=(2.0, 14.5), hole_dx=21.0,
              block=8.5, barrel_r=3.4, y=-16.0, hfov=66.0, vfov=41.0, margin=2.0,
              post_r=2.3, pilot_r=0.8, mass=4.0),

    # camera pair placement (§6.2): keep the v0.2 relative pose, move as one unit.
    # front_x is the x of the Cam3 PCB connector edge; P2 sits 0.2 forward as in v0.2.
    cams=dict(front_x_cam3=32.5, dz_over_floor=0.4),   # low_z = z_floor_top + dz_over_floor (as v0.2)

    # ---------------------------------------------------------------- lidar TFS20-L (LD copied from pod_v04.py, §6.3)
    ld=dict(L=15.0, W=21.0, pcb=0.8, rx_h=7.07, tx_h=5.13,
            rx_base=9.2, rx_top=8.5, tx_w=5.45, rx_lens=6.9, tx_win=1.9,
            rx_a=8.51, tx_a=16.11,
            conn_a=(0.37, 3.35), conn_b=(-3.73, 3.70), conn_h=1.72,
            clr=0.3, wall=1.2, top_gap=0.3,
            rx_hole=7.4, tx_hole=2.6, collar_od=4.6, collar_gap=0.15, win_ch=0.4,
            plug_out=3.0, plug_w=8.4, plug_h=2.2, mass=1.35, fov_rx=3.49, fov_tx=1.31,
            # v0.5 placement: PCB long side along y, near y = 0, connector edge faces +y
            x_c=-8.0, y_edge=10.5),

    # ---------------------------------------------------------------- power (§4): see cell / rider below
    sw=dict(name="SS12D00 slide switch", y=-20.0, z=-20.5, body=(3.6, 3.5, 8.5), mass=0.5),   # v0.4 horizontal
    led=dict(y=20.0, z=-20.5, d=3.0, mass=0.5),
    hw_mass=dict(screws=3.5, inserts=0.8, wires=2.5),

    # ================================================================ v0.5.1: measured bench parts
    # Measured from caliper photos 2026-12-10 (spec §4). The superseded pb / batt / gps / bmp dicts are gone.
    # Board frames: u along the long side, v across, w up from the PCB's underside.
    rider=dict(name="Seeed LiPo Rider Plus v1.1", L=40.88, W=25.60, pcb=1.6, mass=6.0,   # mass **weigh**
               # u = 0 at the USB-C/JST end (faces the rear wall), v = 0 at the slide-switch edge
               holes=((11.1, 1.9), (11.1, 23.4), (38.3, 1.9), (38.3, 23.4)), hole_d=2.5,   # from photos, +-0.5
               usb_c=dict(v=17.2, w=8.94, h=3.26, depth=7.3, over=1.6),   # charge port: needs a rear-wall opening
               jst=dict(v0=1.5, v1=9.5, u1=6.0, h=6.0),                   # cell plug, cable leaves towards u=0
               usb_a=dict(fitted=True, v0=3.5, v1=18.5, u0=29.9, over=2.5, h=7.0),  # unused 5 V out; **measure** over
               switch=dict(u0=23.7, u1=32.0, v0=1.3, v1=3.0, h=1.5),      # onboard OFF/5V/ON, top-actuated
               header=dict(u0=14.1, u1=32.0, v=24.0),                     # 8 pads, wires soldered, no pins
               parts_h=3.0,                                               # everything else
               x0=-63.6,           # placement: u = 0 edge; the USB-C (1.6 over) ends flush with the rear wall
               y0=-12.8),          # v = 0 edge at pod y -12.8 (v runs +y), USB-C at y +4.4
    cell=dict(name="603450 1S 1200 mAh (placeholder: 34 x 50 footprint, t sweeps to 10)",
              L=34.0, W=50.0, t=6.0, t_max=10.0, mass=23.0,
              # on floor ribs (rib = their height), 0.3 behind the lidar pocket's -x wall (x -17.0),
              # held by a rear fence (up to the Rider) and side rails fence_h tall, all 0.3 off the cell (spec 8)
              x=(-51.3, -17.3), y=(-25.0, 25.0), rib=0.8, fence_h=4.0, rail_t=1.2, gap=0.3,
              not_fitting="TEMPERO 455085 2100 mAh, 86.16 x 49.18 x 4.51: no 86 mm free run in the tub (spec §4)"),
    gps_patch=dict(name="Taoglas AP.25E.07.0054A active patch", L=35.0, W=35.0, H=4.5,   # 34.89 measured
                   patch=25.0, patch_h=2.0, coax_len=54.0, coax_d=1.13, mass=9.0),      # mass **weigh**
    gps_board=dict(name="HW-542 NEO-M8N-0-10", L=22.0, W=17.33, H=6.0, mass=4.0,         # H, mass **measure**
                   # IPEX + edge SMA on one 17.33 edge, 5 wires (PPS RXD TXD GND VCC) leave the opposite edge
                   # v0.5.2: foam-taped under the lid, over the Pi's RAM, in the gap between the RJ45 front,
                   # the GPIO header and the CSI connector. The edge SMA must come off (it would hit the lid).
                   sma=dict(fitted=False, len=10.0, d=6.5), hole_d=3.0,
                   x0=-44.3, y=(-21.4, 0.6), z_top=-1.9),   # 22 along y, 17.33 along x; 0.3 foam to the lid
    bmp_board=dict(name="GY-BME280 'GYBMEP'", L=13.0, W=10.46, H=2.6, mass=0.5, hole_d=2.5),  # L **measure**

    # ---------------------------------------------------------------- lid dome over the Pi 4 port stack (v0.5.2)
    # The USB/RJ45 stack tops out at z +4.4, above the lid, so the lid rises into a dome over it, all at
    # x <= -43 (E2). Inside: 0.5 over the stack; walls and roof 1.6. The dome roof is the GPS hood floor.
    dome=dict(clr=0.5, wall=1.6, roof=1.6, port_clr=0.3),
    # ---------------------------------------------------------------- GPS hood (§7.3), v0.5.2
    # Open-topped walls on the dome roof + a shelf behind the rear wall, interior 35.6 square for the AP.25E
    # (0.3 per side), overhang past the rear wall (-65.2) = 16.6 <= 28. The ground plane lies on the roof
    # (gp_z = roof top): front edge under a fixed lip, rear edge snapped under a lip on a flexible tab in
    # the frame's rear wall (hood_tab). The coax leaves the patch underside centre, runs in a roof groove to
    # a hole down the dome rib between the two USB pairs.
    hood=dict(x=(-81.8, -43.0), y=(-19.4, 19.4), wall=1.6, ztop=11.4,
              lip_ov=1.0, lip_t=1.2, tab_w=14.0, slit=1.0, clr=0.3,
              coax_hole=3.0, coax_y=10.1, groove_w=1.6, groove_d=1.0),
    # BME280 bay inside the hood's rear frame, under the patch ground plane, against the frame's rear wall
    # (§7.4 deviation: beside the hood it hit the RJ45 overhang). Interior x/y/z; the frame is open-bottomed so
    # the vents in the bay's -y wall breathe outside air. The wire leaves through the bay floor and enters
    # the tub through the rear wall below the RJ45/USB3 finger. Seal both holes with hot glue.
    bmp_bay=dict(ix=(-80.2, -69.14), iy=(-12.8, 0.8), floor_t=1.2, h=4.0, wall=1.2, roof_t=1.2,
                 n_vent=4, slot_w=1.2, wire_xy=(-70.7, -6.0), wire_d=3.0, tub_hole=(-7.7, -15.5)),
    # rear tab of the hood (snap for the ground plane's rear edge): in the frame's rear wall, off-centre so it
    # does not carry the BME bay. Slits from the top down to z_root; the fixed front lip holds the front edge.
    hood_tab=dict(y=(4.5, 15.5), slit=1.0, z_root=1.0),

    # ---------------------------------------------------------------- spare IMU spot (§7.5)
    # the free floor strip between the lidar pocket wall and the -y wall (7.5);
    # the rest of the floor is camera windows, the plug channel or the cell.
    imu=dict(size=(16.0, 16.0, 4.0), x=-7.6, y=-20.4),

    # ---------------------------------------------------------------- thermal/light (§7.1)
    # v0.5.2: the Pi 4 SoC (x -15.6..-0.1) is under the QR shoe, so the lid slots sit just behind the shoe
    vent=dict(slot_w=1.8, slot_l=17.0, xs=(-25.5, -23.0, -20.5, -18.0, -15.5), ybands=((4.5, 21.5), (-21.5, -4.5)),
              area_min=150.0, lidar_min_dist=10.0),

    dens=1.27 * 0.92,          # PETG, near-solid thin walls (§8)
    mass_housing_max=45.0,     # should
    mass_allup_max=150.0,      # should
    com_x_max=10.0,            # must, pod frame |x|
    # retention (spec §8, v0.5.1): fraction of each side face with housing within 0.6 mm.
    # exit = the part the open face points at (plug/connector), which only needs exit_min.
    retain=dict(
        p2=dict(min=0.6, exit="p2_plug", exit_min=0.3),
        ld_pcb=dict(min=0.5, exit="ld_conn", exit_min=0.0),
        battery=dict(min=0.3, exit=None),
        gps_patch=dict(min=0.5, exit=None),     # the ground-plane PCB (the ceramic is gps_ceramic)
    ),
    com_shift_max=12.0,        # should, aircraft aft shift mm
    # aircraft (§8): P4 1380 g at the motor centre, motors +/-123.7, mount 34 g at (-94.9, 0, 87.9)
    ac=dict(p4_m=1380.0, mount_m=34.0, mount_com=(-94.9, 0.0, 87.9)),
)

# Params that have no default and must be measured (spec §7.2). None -> build refuses.
MEASURED = ["p2_lens_du", "p2_lens_dv", "p2_lens_d", "p2_lens_h", "p2_plug_dv", "p2_plug_len"]


def require_measured(p=PARAMS):
    """Stop with a clear message if a must-measure param is None."""
    missing = []
    for key in MEASURED:
        sub, name = key.split("_", 1)
        sub_d = p["p2"] if sub == "p2" else p[sub]
        lookup = name if sub == "p2" else key
        val = sub_d.get(lookup, sub_d)
        if val is None:
            missing.append(key)
    if missing:
        raise SystemExit("PARAMS: these **measure** values are still None - never invented, "
                         "please measure and set them: " + ", ".join(missing))
