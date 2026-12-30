"""Pod v0.5.2 geometry: tub, lid, component stand-ins (full Raspberry Pi 4).

Grafts the v0.2_pi3 layout (QR tongue/tab, Pi hang, Cam3 posts, P2 cradle) with the
v0.4 lidar pocket/windows/collar; the lid QR features are copied verbatim from v0.2.
v0.5.2 changes for the full Pi 4 (USB/RJ45 stack kept, 16 mm tall):
  - the Pi is turned 180 deg: the port stack sits at the rear (x -66.4..-45.1), rising
    through the lid into a dome (x <= -43, E2). Side jacks face +y (wider +y cavity).
  - the GPS patch lies on the dome roof inside an open-topped hood; the hood's rear
    frame (behind the tub, x >= -81.8) carries the overhanging half of the ground plane
    and the BME280 bay underneath it.
  - the HW-542 GPS board is foam-taped under the lid, in front of the RJ45.
  - LiPo Rider Plus foam-taped on the cell, its USB-C flush with the rear wall.
  - the Cam3 ribbon folds up the front wall and runs over the Pi to its CSI connector.
  - P2 cradle: the full sleeve is kept (v0.5 clipped it to the lens window).
"""
import math
import numpy as np
from manifold3d import Manifold

from params import PARAMS, require_measured
from geom import (cube, cyl_z, cyl_x, union, extrude, rrect, prism_x, _centroid)
from shapely.geometry import Point
from shapely.ops import unary_union

P = PARAMS
require_measured()

# ------------------------------------------------------------------ derived layout
ZFT = P["z_floor_top"]                 # floor top face
ZFB = ZFT - P["floor"]                 # floor bottom
ZRIM = -P["lid_t"]                     # tub rim / lid underside
WALL = P["wall"]
CX0, CX1 = P["cav"]["x0"], P["cav"]["x1"]
CY, CYp = P["cav"]["CY"], P["cav"]["CYp"]  # -y and +y inner walls
xF = P["x_front_out"]                  # front wall outer face
xR = CX0 - WALL                        # rear wall outer face (-65.2)
QR, PI, P2, C3P, LD, CE, RD, SW, LED, COL = (P[k] for k in
                                             ("qr", "pi", "p2", "cam3", "ld", "cell", "rider", "sw", "led", "col"))
DM, HD, BB, GB, GP, BM, HT = (P[k] for k in ("dome", "hood", "bmp_bay", "gps_board", "gps_patch",
                                              "bmp_board", "hood_tab"))

# ---- Pi 4 (turned 180 deg, parts up, hanging 10 below the lid): pod x = x_front - dx, y = y_jack - dy
z_pi_top = ZRIM - PI["standoff"]
z_pi_bot = z_pi_top - PI["pcb"]
pix0, pix1 = PI["x_front"] - PI["L"], PI["x_front"]
piy0, piy1 = PI["y_jack"] - PI["W"], PI["y_jack"]


def pi_xy(dx, dy):
    return (PI["x_front"] - dx, PI["y_jack"] - dy)


def pi_box(dx0, dx1, dy0, dy1, z0, z1):
    return cube(PI["x_front"] - dx1, PI["x_front"] - dx0, PI["y_jack"] - dy1, PI["y_jack"] - dy0, z0, z1)


pi_holes = [pi_xy(*h) for h in PI["holes"]]
# no standoff on the front +y hole: the Cam3 ribbon runs over it
pi_mount = [pi_xy(*h) for h in PI["holes"] if tuple(h) != tuple(PI["no_standoff"])]
# the port stack (pod frame boxes, PCB top up)
ports = {k: (PI["x_front"] - v[1], PI["x_front"] - v[0], PI["y_jack"] - v[3], PI["y_jack"] - v[2],
             z_pi_top, z_pi_top + v[4]) for k, v in PI["ports"].items()}
stack_x0 = min(v[0] for v in ports.values())           # -66.4 (stands 1.2 out of the rear wall)
stack_x1 = max(v[1] for v in ports.values())           # -45.1 (RJ45 front)
stack_y0 = min(v[2] for v in ports.values())
stack_y1 = max(v[3] for v in ports.values())
stack_top = max(v[5] for v in ports.values())          # +4.4 (USB pairs)

# ---- lid dome over the stack (all at x <= -43)
d_c, d_w, d_r = DM["clr"], DM["wall"], DM["roof"]
dom_ix0, dom_ix1 = stack_x0 - 0.3, stack_x1 + d_c      # -66.7 (open rear), -44.6
dom_iy0, dom_iy1 = stack_y0 - d_c, stack_y1 + d_c      # -25.9, 26.25
dom_x0, dom_x1 = dom_ix0, dom_ix1 + d_w                # -66.7 .. -43.0
dom_y0, dom_y1 = dom_iy0 - d_w, dom_iy1 + d_w
z_roof_in = stack_top + d_c                            # 4.9
z_roof = z_roof_in + d_r                               # 6.5: ground plane seat
# ribs in the gaps between the port blocks (roof bridges <= 15)
_py = sorted((v[2], v[3]) for v in ports.values())
rib_y = [(_py[i][1] + DM["port_clr"], _py[i + 1][0] - DM["port_clr"]) for i in range(len(_py) - 1)]
coax_xy = (dom_ix1 - 2.4, HD["coax_y"])                # coax drop through the usb3/usb2 rib

# ---- GPS patch on the dome roof (ground plane bottom = roof top)
gp_x1 = HD["x"][1] - HD["wall"] - HD["clr"]            # front edge -44.9
gp_x0 = gp_x1 - GP["L"]                                # -79.9
gp_y = GP["W"] / 2
gp_t = GP["H"] - GP["patch_h"]                         # ground plane + stack under the ceramic, 2.5
gp_cx = (gp_x0 + gp_x1) / 2                            # -62.4
z_gp_top = z_roof + gp_t                               # 9.0
z_lip = z_gp_top + 0.3                                 # lip underside 9.3

# ---- power: cell on floor ribs, Rider foam-taped on it
Z_RIB = ZFT + CE["rib"]
z_sup = Z_RIB + 5.5                                    # Rider support / rear fence top: thinnest swept cell


def rider_z(t):
    """Rider PCB underside for cell thickness t (0.3 foam)."""
    return Z_RIB + t + 0.3


def rider_box(u0, u1, v0, v1, z0, z1):
    """Rider frame: u from the rear (x0) forward, v from y0 towards +y."""
    return cube(RD["x0"] + u0, RD["x0"] + u1, RD["y0"] + v0, RD["y0"] + v1, z0, z1)


# lidar deck (v0.4 style): receiver stands on the floor, PCB above it; the deck
# tops out at the PCB back so the cable route stays open (6.3)
z_pf = ZFT + LD["rx_h"]                # lidar PCB front face
z_pt = z_pf + LD["pcb"]                # PCB back
Z_DECK = z_pt + LD["top_gap"]          # wall/deck tops
x0l, x1l = LD["x_c"] - LD["L"] / 2, LD["x_c"] + LD["L"] / 2
y1l = LD["y_edge"]; y0l = y1l - LD["W"]
RXC = (LD["x_c"], y1l - LD["rx_a"])    # receiver axis (pod x, y)
TXC = (LD["x_c"], y1l - LD["tx_a"])    # emitter axis
z_tx = z_pf - LD["tx_h"]
px0, px1 = x0l - LD["clr"], x1l + LD["clr"]
py0, py1 = y0l - LD["clr"], y1l + LD["clr"]
W_ = LD["wall"]

# camera pair: v0.2 relative pose moved as one unit
a = math.radians(P2["pitch"])
U = np.array([-math.cos(a), 0, -math.sin(a)])     # along the 18 side, toward the plug (rear, slightly down)
V = np.array([0.0, -1.0, 0.0])                    # across the 27 side
Wd = np.array([-math.sin(a), 0, math.cos(a)])     # away from the lens; lens axis = -Wd
low_z = ZFT + P["cams"]["dz_over_floor"]
c_x = P["cams"]["front_x_cam3"] + 0.2 - (P2["L"] / 2) * math.cos(a)   # lens-face centre x
C = np.array([c_x, P2["y"], low_z + (P2["L"] / 2) * math.sin(a)])     # lens centre (placement anchor)
M = np.column_stack([U, V, Wd, C]).tolist()

c3_uf = -(C3P["H"] - C3P["lens_from_top"])        # connector edge (front), -14.5
c3_ur = C3P["lens_from_top"]                      # top edge (rear), +9.5
c3_wp = C3P["total"] - C3P["pcb"]                 # PCB front face (10.5)
C3 = np.array([P["cams"]["front_x_cam3"] + c3_uf * math.cos(a) + c3_wp * math.sin(a), C3P["y"],
               low_z + C3P["block"] / 2 * math.sin(a)])
M3 = np.column_stack([U, V, Wd, C3]).tolist()
c3_holes = [(c3_ur - h, s_ * C3P["hole_dx"] / 2) for h in C3P["holes_from_top"] for s_ in (1, -1)]


def p2f(m):
    return m.transform(M)


def c3f(m):
    return m.transform(M3)


def p2pt(u, v, w):
    return C + u * U + v * V + w * Wd


def box_uvw(u0, u1, v0, v1, w0, w1):
    return p2f(cube(u0, u1, v0, v1, w0, w1))


def box3(u0, u1, v0, v1, w0, w1):
    return c3f(cube(u0, u1, v0, v1, w0, w1))


# ---- P2 body position: placed BY THE LENS (7.2). Lens centre stays at C;
# the body's face centre is at lens - (du along u, dv towards +y). v = -y.
hl = P2["L"] / 2
u_fc = -P2["lens_du"]                             # face centre in u (lens frame)
v_fc = P2["lens_dv"]                              # face centre in v (V = -y, dv is +y)
u_lo, u_hi = u_fc - hl, u_fc + hl                 # body along the 18 side
v_lo, v_hi = v_fc - P2["W"] / 2, v_fc + P2["W"] / 2
lens_r = P2["lens_d"] / 2
plug_cw = P2["plug_collar"][2]                    # collar length along u
# plug / socket envelope in v (about the plug centre, which is on the face axis v_fc)
_exit_v = max(P2["fpc"]["plate"][0], P2["plug_collar"][0]) / 2 + P2["clr"]


def frustum(cam="p2", L=60.0):
    """view cone in the camera frame: apex disc on the lens face, fov + margin (8: 60 long)."""
    if cam == "p2":
        r, hf, vf, mg, f = lens_r + 0.4, P2["hfov"], P2["vfov"], P2["fov_margin"], p2f
    elif cam == "v2":     # Camera Module 2 on the same posts: 2.5 mm thinner, lens 2.5 mm higher
        r, hf, vf, mg = 2.9, 62.2, 48.8, C3P["margin"]
        f = lambda m: c3f(m.translate((0, 0, C3P["total"] - 9.0)))
    else:
        r, hf, vf, mg, f = C3P["barrel_r"] + 0.3, C3P["hfov"], C3P["vfov"], C3P["margin"], c3f
    hu = r + L * math.tan(math.radians(vf / 2 + mg))
    hv = r + L * math.tan(math.radians(hf / 2 + mg))
    d = Manifold.cylinder(0.6, r).translate((0, 0, 0.2))
    return f(Manifold.batch_hull([d, cube(-hu, hu, -hv, hv, -L, -L + 0.1)]))


def lidar_beams(L=60.0, margin=1.0):
    """v0.4 lid() copied: rx and tx cones down from the floor."""
    out = []
    for (xc, yc), r, fov, z in ((RXC, LD["rx_lens"] / 2, LD["fov_rx"], ZFT + 0.02),
                                (TXC, LD["tx_win"] / 2, LD["fov_tx"], z_tx)):
        R = r + L * math.tan(math.radians(fov / 2 + margin))
        out.append(Manifold.batch_hull([cyl_z(xc, yc, z - 0.02, z - 0.01, r),
                                        cyl_z(xc, yc, z - L, z - L + 0.01, R)]))
    return union(out)




# ------------------------------------------------------------------ outline
# rear corner columns: centres behind x -43 so only E6 (|y| <= 40) applies (6.6); each
# disc meets its own (asymmetric) inner wall
rear_cols = [(COL["rear_xy"][0], CYp + COL["r"]), (COL["rear_xy"][0], -(CY + COL["r"]))]
_outline_base = rrect(xR, -CY - WALL, xF, CYp + WALL, 2.0)
outline = unary_union([_outline_base] +
                      [Point(p).buffer(COL["r"], resolution=16) for p in rear_cols])
col_discs = unary_union([Point(p).buffer(COL["r"], resolution=16) for p in rear_cols])
cavity_poly = rrect(CX0, -CY, CX1, CYp, 0.8).difference(col_discs)

# front internal lid bosses (E1: hang under the rim, gusseted to the wall), in front of
# the Pi (x 22..28): the Cam3 ribbon folds up at x >= 28.3 and runs over the Pi at y <= 23.2
BOSS = COL["boss"]
boss_pos = [(BOSS["x"], BOSS["y"]), (BOSS["x"], -BOSS["y"])]


def _wall_y(by):
    return CYp if by > 0 else -CY


def _boss_gusset(by):
    # embedded 0.4 into the wall (coplanar contact alone would split the boss off)
    w = _wall_y(by)
    y0, y1 = (by - 1.0, w + 0.4) if by > 0 else (w - 0.4, by + 1.0)
    return cube(BOSS["x"] - BOSS["r"], BOSS["x"] + BOSS["r"], y0, y1, BOSS["z_bot"], BOSS["z_top"])


def _boss_wedge(by):
    # 45-deg wedge under the gusset keeps its underside printable (<= 45 deg)
    ya = _wall_y(by) + math.copysign(0.4, by)
    yb = ya - math.copysign(5.0, by)
    return prism_x([(ya, BOSS["z_bot"] + 0.3), (yb, BOSS["z_bot"] + 0.3),
                    (yb, BOSS["z_bot"] + 0.3 - abs(ya - yb))],
                   BOSS["x"] - BOSS["r"], BOSS["x"] + BOSS["r"])


bosses = [cyl_z(bx, by, BOSS["z_bot"], BOSS["z_top"], BOSS["r"]) for (bx, by) in boss_pos] + \
         [_boss_gusset(by) for (bx, by) in boss_pos] + \
         [_boss_wedge(by) for (bx, by) in boss_pos]


def p2_window():
    """floor window under the P2: the whole lens ring must show through (7.2)."""
    L = abs(ZFT - C[2]) / math.cos(a) + 3.0
    return p2f(Manifold.cylinder(L, P2["window_r"]).translate((0, 0, -(L - 1.0))))


def cradle():
    """tilted sleeve + wedge holding the P2 on the floor; drop-in from above (v0.2 cradle(),
    rebuilt around the LENS with the measured ring, 7.2). v0.5.2: the whole sleeve is kept;
    the window and the view cone are cut in tub() (v0.5 intersected them and lost the walls)."""
    s = P2["clr"] + P2["wall"]
    uo0, uo1 = u_lo - s, u_hi + s
    vo0, vo1 = v_lo - s, v_hi + s
    outer = box_uvw(uo0, uo1, vo0, vo1, -1.6, P2["sleeve_w"])
    pts = np.array([p2pt(u, 0, w) for u in (uo0, uo1) for w in (-1.6, P2["sleeve_w"])])
    slab = cube(pts[:, 0].min(), pts[:, 0].max(), C[1] - abs(vo1), C[1] + abs(vo0), ZFB, ZFB + 0.6)
    body = Manifold.batch_hull([outer, slab])
    body = body ^ cube(CX0, xF, -CY, CYp + 0.4, ZFB, 0)   # merge into the front + walls, not past xF (E3)
    c = P2["clr"]
    cuts = [box_uvw(u_lo - c, u_hi + c, v_lo - c, v_hi + c, -c, 30),          # pocket, open on top
            box_uvw(u_hi + c - 0.01, u_hi + P2["plug_len"] + 12,                 # plug/socket exit
                    v_fc - _exit_v, v_fc + _exit_v, P2["exit_w_bot"], 30),
            p2f(Manifold.cylinder(P2["lens_h"] + 0.4, lens_r + P2["relief_clr"])
                .translate((0, 0, -(P2["lens_h"] + 0.1)))),                    # lens-ring relief
            box_uvw(-3.0, 3.0, v_lo - c - 0.01, v_hi + c + 0.01, P2["sleeve_w"] - 1.6, 30)]  # finger notch
    return body - union(cuts)


def cam3_posts():
    # wall-side (v>0) posts bite 0.3 into the wall on purpose (tangent contact splits the export)
    def pr(v):
        return C3P["post_r"] + (0.3 if v > 0 else 0.0)
    posts = union([c3f(Manifold.cylinder(c3_wp + 15.0, pr(v)).translate((u, v, -15.0))) for (u, v) in c3_holes])
    webs = [box3(u - 3.0, u + 3.0, 10.5, 13.8, -6.0, -0.5) for (u, v) in c3_holes if v > 0]
    posts = (posts + union(webs)) ^ cube(CX0, CX1, -CY - WALL, CYp, ZFB, 0)
    # trim the P2-side posts at y = -4.8 (P2 body edge y -4.5 + 0.3)
    posts = posts - cube(CX0, CX1, -4.8, CYp, ZFB - 0.01, 0)
    pil = union([c3f(Manifold.cylinder(7.0, C3P["pilot_r"]).translate((u, v, c3_wp - 6.5))) for (u, v) in c3_holes])
    return posts - pil


def deck():
    """lidar pocket walls (low: the cable plugs out sideways over the wall top, 6.3), emitter
    collar, floor ribs under the cell, the cell's fence/rails and the Rider supports."""
    zd, z0 = Z_DECK, ZFT - 0.01
    walls = [cube(px0 - W_, px1 + W_, py0 - W_, py0, z0, zd),
             cube(px0 - W_, px0, py0 - W_, py1 + W_, z0, zd),
             cube(px1, px1 + W_, py0 - W_, py1 + W_, z0, zd)]
    pw = LD["plug_w"] / 2 + 0.6            # plug pass-through notch in the +y wall
    walls += [cube(px0 - W_, LD["x_c"] - pw, py1, py1 + W_, z0, zd),
              cube(LD["x_c"] + pw, px1 + W_, py1, py1 + W_, z0, zd)]
    xt, yt = TXC
    collar = cyl_z(xt, yt, z0, z_tx - LD["collar_gap"], LD["collar_od"] / 2)
    cx0, cx1 = CE["x"]
    cy0, cy1 = CE["y"]
    g, rt, zf = CE["gap"], CE["rail_t"], Z_RIB + CE["fence_h"]
    ribs = [cube(rx - 0.6, rx + 0.6, -CY - 0.2, CYp + 0.2, z0, Z_RIB)
            for rx in (cx0 + 1.2, (cx0 + cx1) / 2, cx1 - 1.2)]
    # side rails 0.3 off the cell; front bands beside the pocket's -x wall (which blocks the middle)
    held = [cube(cx0, cx1, cy0 - g - rt, cy0 - g, z0, zf),
            cube(cx0, cx1, cy1 + g, cy1 + g + rt, z0, zf),
            cube(px0 - W_, px0, cy0 - g - rt, py0 - W_ + 0.01, z0, zf),
            cube(px0 - W_, px0, py1 + W_ - 0.01, cy1 + g + rt, z0, zf)]
    # rear fence (also carries the Rider's overhang) + a rib under the Rider's rear end
    held += [cube(cx0 - g - rt, cx0 - g, cy0 - g - rt, cy1 + g + rt, z0, z_sup),
             cube(RD["x0"] + 1.6, RD["x0"] + 2.8, RD["y0"] + 0.8, RD["y0"] + RD["W"] - 0.8, z0, z_sup)]
    return union(walls + ribs + held + [collar])


def deck_cuts():
    out = []
    # v0.5.3: no USB-C channel through the floor any more (the FPC ribbon rises in front of the lidar)
    for (xc, yc), d in ((RXC, LD["rx_hole"]), (TXC, LD["tx_hole"])):
        c = LD["win_ch"]
        out.append(cyl_z(xc, yc, ZFB - 1.0, ZFT + 0.01 if d > 3 else z_tx, d / 2))
        out.append(Manifold.batch_hull([cyl_z(xc, yc, ZFB - 1.0, ZFB - 0.99, d / 2 + c + 1.0),
                                        cyl_z(xc, yc, ZFB + c - 0.01, ZFB + c, d / 2)]))
    return union(out)


def rear_openings():
    """rear wall: open-topped notches for the Pi 4 port stack (the lid + Pi lower in from
    above), Rider USB-C, switch lever, LED, BME280 wire."""
    xo, xi = xR - 1, CX0 + 0.5
    cuts = []
    pc = DM["port_clr"]
    for (x0, x1, y0, y1, z0, z1) in ports.values():
        cuts.append(cube(xo, xi, y0 - pc, y1 + pc, z0 - pc, ZRIM + 1))
    uc = RD["usb_c"]
    yc = RD["y0"] + uc["v"]
    zr = rider_z(CE["t"]) + RD["pcb"]
    cuts.append(cube(xo, xi, yc - 6.0, yc + 6.0, zr - 1.9, zr + uc["h"] + 1.9))
    z_io = SW["z"]
    cuts.append(cube(xo, xi, SW["y"] - 2.6, SW["y"] + 2.6, z_io - 1.2, z_io + 1.2))
    cuts.append(cyl_x(LED["y"], z_io, xo, xi, 1.55))
    by, bz = BB["tub_hole"]
    cuts.append(cyl_x(by, bz, xo, xi, BB["wire_d"] / 2))
    return cuts


def lid_seam():
    """1 mm rebate all round so light can't reach the lidar receiver through the seam (6.7)."""
    band = outline.buffer(-0.35).difference(outline.buffer(-0.85))
    return extrude(band, ZRIM - 1.0, ZRIM + 0.01)


def tub():
    body = extrude(outline, ZFB, ZRIM)
    body = body - extrude(cavity_poly, ZFT, ZRIM + 1)
    body = union([body, cradle(), cam3_posts(), deck()] + bosses)
    cuts = [frustum("p2"), frustum("cam3"), frustum("v2"), p2_window(), deck_cuts(), lid_seam()] + \
        rear_openings()
    for (x, y) in rear_cols:                                   # M2.5 heat-set inserts, rear columns
        cuts.append(cyl_z(x, y, ZRIM - COL["insert_depth"], ZRIM + 1, COL["insert_d"] / 2))
        cuts.append(cyl_z(x, y, ZRIM - COL["insert_depth"] - 2.5, ZRIM, COL["pilot_d"] / 2))
    for (bx, by) in boss_pos:                                  # blind insert bore, boss height
        cuts.append(cyl_z(bx, by, BOSS["z_bot"], ZRIM + 0.1, COL["insert_d"] / 2))
    # side vents at the Pi layer, above the board
    for x in (-36.0, -32.0, -28.0, -24.0, -20.0, -16.0, 8.0, 12.0, 16.0):
        cuts.append(cube(x - 0.8, x + 0.8, CYp - 0.5, CYp + WALL + 1, z_pi_top + 0.9, ZRIM - 1.2))
        cuts.append(cube(x - 0.8, x + 0.8, -CY - WALL - 1, -CY + 0.5, z_pi_top + 0.9, ZRIM - 1.2))
    return body - union(cuts)


def dt_half(z, off=0.0):
    return QR["dt_bot"] + (QR["dt_top"] - QR["dt_bot"]) * (z - QR["gap"]) / QR["chan"] - off


z_lock = QR["gap"] + (QR["web"] + QR["chan"]) / 2
z_shoe_top = QR["gap"] + QR["web"] + QR["chan"]


def lid_qr():
    """tongue + tab + gussets + lock hole, copied verbatim from v0.2 lid()."""
    x0, x1 = QR["shoe_x"]
    xt0, xt1 = x0 + QR["stop"] + QR["tongue_gap"], x1 + QR["tongue_gap"]
    zt0, zt1 = -0.5, QR["gap"] + QR["chan"] - QR["clr"]
    prof = [(-dt_half(zt0, QR["clr"]), zt0), (dt_half(zt0, QR["clr"]), zt0),
            (dt_half(zt1, QR["clr"]), zt1), (-dt_half(zt1, QR["clr"]), zt1)]
    tongue = prism_x(prof, xt0, xt1)
    tongue = tongue - Manifold.batch_hull([cube(xt0 - 1, xt0, -10, 10, zt1 - 1.2, zt1 + 1),
                                           cube(xt0 - 1, xt0 + 1.2, -10, 10, zt1 + 0.01, zt1 + 1)])
    xa, ty = x1 + QR["tongue_gap"], QR["tab_y"]
    tab = extrude(rrect(xa, -ty, xa + QR["tab_t"], ty, 1.2), -0.5, z_shoe_top)
    gus = [Manifold.batch_hull([cube(xa + QR["tab_t"] - 0.01, xa + QR["tab_t"], y0, y0 + 2.5, -0.5, z_shoe_top - 0.5),
                                cube(xa + QR["tab_t"], xa + QR["tab_t"] + 5.0, y0, y0 + 2.5, -0.5, 0.0)])
           for y0 in (ty - 2.5, -ty)]
    lock = cyl_x(QR["lock_y"], z_lock, xa - 1, xa + QR["tab_t"] + 1, QR["hole"] / 2)
    return union([tongue, tab] + gus) - lock



def dome():
    """lid dome over the Pi 4 port stack: open at the rear (the port mouths stand 1.2 out
    of the tub), ribs in the gaps between the port blocks keep the roof bridges <= 15,
    a 45-deg corbel on the RJ45 side takes the 16.3 span down to 15.0. The roof top is the
    GPS ground-plane seat; a groove and a hole down rib 2 carry the patch coax."""
    outer = cube(dom_x0, dom_x1, dom_y0, dom_y1, ZRIM, z_roof)
    inner = cube(dom_ix0 - 1.0, dom_ix1, dom_iy0, dom_iy1, ZRIM - 0.01, z_roof_in)
    body = outer - inner
    ribs = [cube(dom_ix0, dom_ix1 + 0.01, y0, y1, ZRIM, z_roof_in + 0.01) for (y0, y1) in rib_y]
    span0 = (rib_y[0][0] - dom_iy0) - 15.0           # RJ45-side span over 15
    ribs.append(prism_x([(dom_iy0 - 0.01, z_roof_in + 0.01), (dom_iy0 + span0, z_roof_in + 0.01),
                         (dom_iy0 - 0.01, z_roof_in - span0 - 0.01)], dom_ix0, dom_ix1 + 0.01))
    body = union([body] + ribs)
    g, gd = HD["groove_w"] / 2, HD["groove_d"]
    cx, cy = coax_xy
    body = body - union([cube(gp_cx - g, gp_cx + g, -0.5, cy + g, z_roof - gd, z_roof + 0.01),
                         cube(gp_cx - g, cx + g, cy - g, cy + g, z_roof - gd, z_roof + 0.01),
                         cyl_z(cx, cy, ZRIM - 0.5, z_roof + 0.01, HD["coax_hole"] / 2)])
    return body


def hood():
    """open-topped GPS hood (7.3): walls on the dome roof, and behind the dome a rear frame
    standing on the print bed (open-bottomed, the port mouths stay reachable below it).
    Ledges carry the ground plane's overhanging half; a fixed lip holds its front edge and
    a lip on a flexible tab in the frame's rear wall snaps over its rear edge."""
    (x0, x1), (y0, y1), t = HD["x"], HD["y"], HD["wall"]
    ix0, ix1, iy0, iy1 = x0 + t, x1 - t, y0 + t, y1 - t
    zt = HD["ztop"]
    xb = dom_ix0                                      # dome rear edge (-66.7)
    parts = [
        # on the roof: +-y walls and the front wall
        cube(xb - 0.1, x1, y0, iy0, z_roof - 0.01, zt), cube(xb - 0.1, x1, iy1, y1, z_roof - 0.01, zt),
        cube(ix1, x1, iy0, iy1, z_roof - 0.01, zt),
        # rear frame: +-y walls and the rear wall from the bed; joined to the roof edge above
        # z_roof_in only (below it the USB/RJ45 mouths stand out to x -66.4)
        cube(x0, xb, y0, iy0, ZRIM, zt), cube(x0, xb, iy1, y1, ZRIM, zt),
        cube(x0, ix0, iy0, iy1, ZRIM, zt),
        cube(xb - 0.01, xb + 0.1, y0, iy0, z_roof_in + 0.2, zt), cube(xb - 0.01, xb + 0.1, iy1, y1, z_roof_in + 0.2, zt),
    ]
    # ledges under the overhanging ground plane (45-deg undersides): +-y walls and rear wall
    lw = 1.5
    for s in (1, -1):
        yw = s * iy1
        parts.append(prism_x([(yw + s * 0.05, z_roof), (yw - s * lw, z_roof), (yw + s * 0.05, z_roof - lw - 0.05)],
                             ix0 - 0.01, xb + 0.01))
    ty0, ty1 = HT["y"]
    sl = HT["slit"]
    for (ya, yb) in ((iy0, ty0 - sl), (ty1 + sl, iy1)):
        parts.append(Manifold.batch_hull([cube(ix0 - 0.05, ix0 + lw, ya, yb, z_roof - 0.01, z_roof),
                                          cube(ix0 - 0.05, ix0 + 0.15, ya, yb, z_roof - lw - 0.3, z_roof)]))   # slope offset 0.15 from the side ledges' (coincident corners left slivers)
    # fixed front lip (1.3 flat overhang: a chamfer under it would hit the plane edge)
    parts.append(cube(gp_x1 - 1.0, ix1 + 0.05, -12.0, 12.0, z_lip, z_lip + HD["lip_t"]))
    # rear tab lip with a lead-in on top
    parts.append(Manifold.batch_hull([cube(ix0 - 0.05, gp_x0 + 1.0, ty0, ty1, z_lip, z_lip + 0.4),
                                      cube(ix0 - 0.05, ix0, ty0, ty1, z_lip, z_lip + 1.75)]))
    body = union(parts)
    # tab slits in the rear wall
    body = body - union([cube(x0 - 0.5, ix0 + 0.01, ty0 - sl, ty0, HT["z_root"], zt + 1),
                         cube(x0 - 0.5, ix0 + 0.01, ty1, ty1 + sl, HT["z_root"], zt + 1)])
    return body


def bmp_bay():
    """BME280 bay against the frame's rear wall, under the ground plane (7.4): shaded,
    walled off from tub air, vents in its -y wall into the open-bottomed frame."""
    (ix0, ix1), (iy0, iy1) = BB["ix"], BB["iy"]
    w, zf = BB["wall"], ZRIM + BB["floor_t"]
    zr = zf + BB["h"]
    outer = cube(ix0 - 0.05, ix1 + w, iy0 - w, iy1 + w, ZRIM, zr + BB["roof_t"])
    body = outer - cube(ix0, ix1, iy0, iy1, zf, zr)
    for i in range(BB["n_vent"]):
        xx = ix0 + (i + 0.5) * (ix1 - ix0) / BB["n_vent"] - BB["slot_w"] / 2
        body = body - cube(xx, xx + BB["slot_w"], iy0 - w - 0.5, iy0 + 0.01, zf + 1.4, zf + 2.6)
    wx, wy = BB["wire_xy"]
    return body - cyl_z(wx, wy, ZRIM - 0.5, zf + 0.01, BB["wire_d"] / 2)


def lid():
    plate = extrude(outline, ZRIM, 0.0)
    plate = plate - cube(dom_ix0 - 2.0, dom_ix1, dom_iy0, dom_iy1, ZRIM - 1, 1)   # stack passes through
    body = union([plate, lid_qr(), dome(), hood(), bmp_bay()])
    cuts = []
    for (x, y) in rear_cols + pi_mount + boss_pos:
        cuts.append(cyl_z(x, y, ZRIM - 1, 1, COL["screw_hole"] / 2))
    # lid vents just behind the QR shoe, over the SoC side of the board (7.1)
    for x in P["vent"]["xs"]:
        for (ya, yb) in P["vent"]["ybands"]:
            cuts.append(extrude(rrect(x - 0.9, ya, x + 0.9, yb, 0.9), ZRIM - 1, 1))
    return body - union(cuts)


def shoe():
    """reference-only: the shoe as built into the mount, for renders (from v0.2)."""
    x0, x1 = QR["shoe_x"]
    body = extrude(rrect(x0, -QR["shoe_y"], x1, QR["shoe_y"], QR["shoe_r"]), QR["gap"], z_shoe_top)
    zc0, zc1 = QR["gap"] - 1.0, QR["gap"] + QR["chan"]
    prof = [(-dt_half(zc0), zc0), (dt_half(zc0), zc0), (dt_half(zc1), zc1), (-dt_half(zc1), zc1)]
    cuts = [prism_x(prof, x0 + QR["stop"], x1 + 1),
            cyl_x(QR["lock_y"], z_lock, x1 - QR["insert_len"], x1 + 1, QR["insert_d"] / 2)]
    return body - union(cuts)



# ------------------------------------------------------------------ components
def components(t_batt=None):
    """name -> (manifold, mass g, checked?) - stand-ins per 4/8. t_batt overrides
    the cell thickness for the battery-bay sweep (8)."""
    t = CE["t"] if t_batt is None else t_batt
    C_ = {}
    # ---- Raspberry Pi 4 B, all ports fitted, turned 180 deg (v0.5.2)
    zp, zb = z_pi_top, z_pi_bot
    pm = PI["mass"]
    pcb = extrude(rrect(pix0, piy0, pix1, piy1, 3.0), zb, zp) - \
        union([cyl_z(x, y, zb - 1, zp + 1, 1.375) for (x, y) in pi_holes])
    C_["pi_pcb"] = (pcb, pm["pcb"], True)
    C_["pi_parts"] = (union([pi_box(d0, d1, e0, e1, zp, zp + h) for (d0, d1, e0, e1, h) in PI["parts"].values()]),
                      pm["parts"], True)
    d0, d1, e0, e1, h = PI["csi"]
    C_["pi_csi"] = (pi_box(d0, d1, e0, e1, zp, zp + h), 0.0, True)
    C_["pi_ports"] = (union([cube(*v) for v in ports.values()]), pm["ports"], True)
    jk = []
    for (dxc, w, dep, h, ov) in PI["jacks"].values():
        x = PI["x_front"] - dxc
        jk.append(cube(x - w / 2, x + w / 2, PI["y_jack"] - dep, PI["y_jack"] + ov, zp, zp + h))
    C_["pi_jacks"] = (union(jk), pm["jacks"], True)
    C_["pi_under"] = (union([pi_box(d0, d1, e0, e1, zb - PI["bot_keepout"], zb)
                             for (d0, d1, e0, e1) in PI["under"]]), 0.0, True)
    sd = PI["sd"]
    C_["sd_socket"] = (pi_box(sd["dx"][0], sd["dx"][1], sd["dy"][0], sd["dy"][1], zb - 1.4, zb), 0.0, True)
    yc = PI["y_jack"] - sum(sd["dy"]) / 2
    C_["sd_card"] = (cube(PI["x_front"] - 12.5, PI["x_front"] + sd["card_out"], yc - 5.5, yc + 5.5,
                          zb - 1.15, zb - 0.35), 0.3, True)
    C_["standoffs"] = (union([cyl_z(x, y, zp, ZRIM, 2.3) - cyl_z(x, y, zp - 1, ZRIM + 1, 1.25)
                              for (x, y) in pi_mount]), 1.2, True)
    # ---- P2 Pro placed by the lens (7.2)
    C_["p2"] = (box_uvw(u_lo, u_hi, v_lo, v_hi, 0, P2["T"]), P2["mass"] - 1.0, True)
    C_["p2_ring"] = (p2f(Manifold.cylinder(P2["lens_h"], lens_r).translate((0, 0, -P2["lens_h"]))), 1.0, False)
    wc = P2["T"] / 2
    ccw, ccwv = P2["plug_collar"][2], P2["plug_collar"][0] / 2
    C_["p2_plug"] = (union([box_uvw(u_hi, u_hi + ccw, v_fc - ccwv, v_fc + ccwv, wc - 3.5, wc + 3.5),
                            box_uvw(u_hi + ccw, u_hi + P2["plug_len"], v_fc - 4.15,
                                     v_fc + 4.15, wc - 1.25, wc + 1.25)]), 0.5, True)
    # ---- P2 USB (v0.5.3): flat FPC USB-C extension -> breakout on the lidar board's back
    F, BO = P2["fpc"], P2["breakout"]
    uf0, uf1 = u_hi + ccw, u_hi + ccw + F["f_len"]          # female shell from the plug collar
    fs_v, fs_w = F["f_shell"][0] / 2, F["f_shell"][1] / 2
    pl_v, pl_t = F["plate"][0] / 2, F["plate"][1]
    rw = F["ribbon_w"] / 2
    fem = union([box_uvw(uf0, uf1, v_fc - fs_v, v_fc + fs_v, wc - fs_w, wc + fs_w),
                 box_uvw(uf0, uf1, v_fc - pl_v, v_fc + pl_v, wc + fs_w, wc + fs_w + pl_t),
                 box_uvw(uf1, uf1 + 1.0, v_fc - rw, v_fc + rw, wc + fs_w, wc + fs_w + pl_t)])  # ribbon stub
    fb = fem.bounding_box()
    yc_ = C[1] - v_fc                                        # plug axis in world y
    zb_top = z_pt + BO["foam"] + BO["H"]                    # breakout top: on foam tape on the lidar PCB back
    zc_ = zb_top - BO["H"] / 2                               # receptacle axis
    xr1 = fb[0]                                              # riser just behind the female end
    xm1 = xr1 - F["bend"] - 0.2                              # male housing front
    xb1 = xm1 - F["m_len"]                                   # breakout receptacle mouth (front)
    z_run = (zc_ + F["m_h"] / 2 - F["ribbon_t"] - 0.5, zc_ + F["m_h"] / 2)
    riser = cube(xr1 - F["bend"], xr1, yc_ - rw, yc_ + rw, fb[2] + 0.3, z_run[1])
    run = cube(xm1 - 0.01, xr1 - F["bend"] + 0.01, yc_ - rw, yc_ + rw, z_run[0], z_run[1])
    male = cube(xb1, xm1, yc_ - pl_v, yc_ + pl_v, zc_ - F["m_h"] / 2, zc_ + F["m_h"] / 2)
    C_["usb_fpc"] = (union([fem, riser, run, male]), F["mass"], True)
    C_["usb_slack"] = (cube(xb1 - BO["L"], xm1, yc_ - rw, yc_ + rw, z_run[1], z_run[1] + F["slack_h"]), 0.0, True)
    C_["usbc_breakout"] = (cube(xb1 - BO["L"], xb1, yc_ - BO["W"] / 2, yc_ + BO["W"] / 2, zb_top - BO["H"], zb_top),
                           BO["mass"], True)
    # ---- Camera Module 3 (v0.2)
    u0, u1, hw3 = c3_uf, c3_ur, C3P["W"] / 2
    pcb3 = box3(u0, u1, -hw3, hw3, c3_wp, c3_wp + C3P["pcb"]) - \
        union([c3f(Manifold.cylinder(3, 1.1).translate((u, v, c3_wp - 1))) for (u, v) in c3_holes])
    C_["cam3_pcb"] = (pcb3, 3.0, True)
    b = C3P["block"] / 2
    C_["cam3_lens"] = (union([box3(-b, b, -b, b, 1.0, c3_wp), c3f(Manifold.cylinder(1.0, C3P["barrel_r"]))]),
                       1.0, True)
    C_["cam3_conn"] = (box3(u0, u0 + 5.0, -8.5, 8.5, c3_wp - 2.3, c3_wp), 0.2, True)
    C_["cam3_screws"] = (union([c3f(Manifold.cylinder(1.4, 1.9).translate((u, v, c3_wp + C3P["pcb"])))
                                for (u, v) in c3_holes]), 0.6, True)
    # ribbon: up the front wall in front of the bosses (x >= 28.3), across in y under the lid,
    # then rearward over the Pi (y 7.2..23.2: clear of the SoC, the bosses and the jacks)
    # down into the CSI connector (x -26.1..-23.6)
    zf0, zr0, zr1 = -19.7, -5.4, -5.1
    xc0, xc1 = BOSS["x"] + BOSS["r"] + 0.3, CX1 - 0.1
    yr0, yr1 = 7.2, 23.2
    C_["csi_fpc"] = (union([cube(xc0, xc1, C3P["y"] - 8.0, C3P["y"] + 8.0, zf0, zr1),
                            cube(xc0, xc1, C3P["y"] - 8.0, yr1, zr0, zr1),
                            cube(PI["x_front"] - PI["csi"][1], xc0 + 0.01, yr0, yr1, zr0, zr1)]), 2.0, True)
    # ---- power: cell on floor ribs, LiPo Rider Plus foam-taped on top
    C_["battery"] = (extrude(rrect(CE["x"][0], CE["y"][0], CE["x"][1], CE["y"][1], 1.5), Z_RIB, Z_RIB + t),
                     CE["mass"], True)
    zr = rider_z(t)
    zt = zr + RD["pcb"]
    C_["rider_pcb"] = (rider_box(0, RD["L"], 0, RD["W"], zr, zt) -
                       union([cyl_z(RD["x0"] + u, RD["y0"] + v, zr - 1, zt + 1, RD["hole_d"] / 2)
                              for (u, v) in RD["holes"]]), RD["mass"] - 2.0, True)
    uc, js, ua, sw = RD["usb_c"], RD["jst"], RD["usb_a"], RD["switch"]
    rp = [rider_box(-uc["over"], uc["depth"] - uc["over"], uc["v"] - uc["w"] / 2, uc["v"] + uc["w"] / 2,
                    zt, zt + uc["h"]),
          rider_box(0, js["u1"], js["v0"], js["v1"], zt, zt + js["h"]),
          rider_box(sw["u0"], sw["u1"], sw["v0"], sw["v1"], zt, zt + sw["h"]),
          rider_box(js["u1"] + 0.5, ua["u0"] - 0.5, 4.0, RD["W"] - 2.0, zt, zt + RD["parts_h"])]
    if ua["fitted"]:
        rp.append(rider_box(ua["u0"], RD["L"] + ua["over"], ua["v0"], ua["v1"], zt, zt + ua["h"]))
    C_["rider_parts"] = (union(rp), 2.0, True)
    bx, by, bz = SW["body"]
    z_io = SW["z"]
    C_["switch"] = (union([cube(CX0, CX0 + bx, SW["y"] - by / 2, SW["y"] + by / 2, z_io - bz / 2, z_io + bz / 2),
                           cube(xR - 1.6, CX0, SW["y"] - 1.8, SW["y"] + 0.2, z_io - 0.75, z_io + 0.75),
                           cube(CX0 + bx, CX0 + bx + 3.0, SW["y"] - 2.6, SW["y"] + 2.6, z_io - 0.6, z_io + 0.6)]),
                    0.6, True)
    C_["led"] = (union([cyl_x(LED["y"], z_io, xR - 0.3, CX0 + 4.0, LED["d"] / 2 - 0.05),
                        cyl_x(LED["y"], z_io, CX0 + 0.05, CX0 + 1.0, 1.9),
                        cube(CX0 + 4.0, CX0 + 8.0, LED["y"] - 1.6, LED["y"] + 1.6, z_io - 0.5, z_io + 0.5)]),
                 0.3, True)
    # ---- lidar (v0.4 lidar_parts copied, 6.3)
    C_["ld_pcb"] = (extrude(rrect(x0l, y0l, x1l, y1l, 0.8), z_pf, z_pt), 0.6, True)
    xc, yc = RXC
    bb, tt = LD["rx_base"] / 2, LD["rx_top"] / 2
    rx = Manifold.batch_hull([cube(xc - bb, xc + bb, yc - bb, yc + bb, z_pf - 0.5, z_pf),
                              cube(xc - tt, xc + tt, yc - tt, yc + tt, ZFT + 0.02, ZFT + 0.03)])
    C_["ld_rx"] = (rx, 0.4, True)
    xt, yt = TXC
    hh = LD["tx_w"] / 2
    C_["ld_tx"] = (cube(xt - hh, xt + hh, yt - hh, yt + hh, z_tx, z_pf), 0.2, True)
    a0, a1 = LD["conn_a"]; b0, b1 = LD["conn_b"]
    C_["ld_conn"] = (cube(LD["x_c"] + b0, LD["x_c"] + b1, y1l - a1, y1l - a0, z_pf - LD["conn_h"], z_pf), 0.05, True)
    pw = LD["plug_w"] / 2
    C_["ld_plug"] = (cube(LD["x_c"] - pw, LD["x_c"] + pw, y1l - a1 + 0.6, y1l + LD["plug_out"],
                          z_pf - LD["plug_h"], z_pf - 0.05), 0.15, True)
    # ---- GPS: HW-542 under the lid, AP.25E patch on the dome roof, BME280 in its bay
    gx0 = GB["x0"]
    gy0, gy1 = GB["y"]
    C_["gps_board"] = (cube(gx0, gx0 + GB["W"], gy0, gy1, GB["z_top"] - GB["H"], GB["z_top"]), GB["mass"], True)
    C_["gps_patch"] = (cube(gp_x0, gp_x1, -gp_y, gp_y, z_roof, z_gp_top), GP["mass"] - 3.0, True)
    hp = GP["patch"] / 2
    C_["gps_ceramic"] = (cube(gp_cx - hp, gp_cx + hp, -hp, hp, z_gp_top, z_gp_top + GP["patch_h"]), 3.0, True)
    (bix0, bix1), (biy0, biy1) = BB["ix"], BB["iy"]
    zf = ZRIM + BB["floor_t"]
    cxb, cyb = (bix0 + bix1) / 2, (biy0 + biy1) / 2
    C_["bmp_board"] = (cube(cxb - BM["W"] / 2, cxb + BM["W"] / 2, cyb - BM["L"] / 2, cyb + BM["L"] / 2,
                            zf, zf + BM["H"]), BM["mass"], True)
    return C_


def imu_spot():
    """reserved 16 x 16 x 4 floor spot (7.5): the free floor strip between the lidar
    pocket and the -y wall - the rest of the floor is windows/pocket/cell."""
    s = P["imu"]["size"]
    x, y = P["imu"]["x"], P["imu"]["y"]
    return cube(x - s[0] / 2, x + s[0] / 2, y - s[1] / 2, y + s[1] / 2, ZFT, ZFT + s[2])
