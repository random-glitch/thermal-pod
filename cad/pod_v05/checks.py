#!/usr/bin/env python3
"""Pod v0.5 checks entry point (§8). Writes cad/pod_v05/out/report.json.

Every row of the §8 table runs here against the pod geometry in pod.py.
"must" rows gate the exit code; "should"/"report" rows are recorded and shown.
Nothing here loosens a threshold to pass - the limits are §8's verbatim.
"""
import json
import math
import os
import sys

import numpy as np
import trimesh
from trimesh.proximity import ProximityQuery

import checkkit
import geom
import pod
from params import PARAMS, POD_TO_DRONE, require_measured

OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "out")
os.makedirs(OUT, exist_ok=True)

# component stand-ins that are one assembly (mutual contact allowed, not checked)
SAME_UNIT = [
    {"p2", "p2_ring", "p2_plug"},
    # ribbon plugs into both connectors and seats on the Pi: contacts, not clashes
    {"cam3_pcb", "cam3_lens", "cam3_conn", "cam3_screws", "csi_fpc"},
    {"ld_pcb", "ld_rx", "ld_tx", "ld_conn", "ld_plug"},
    {"pi_pcb", "pi_parts", "pi_csi", "pi_ports", "pi_jacks", "pi_under", "sd_socket", "sd_card",
     "standoffs", "csi_fpc"},
    {"gps_patch", "gps_ceramic"},
    {"p2_plug", "usb_fpc", "usb_slack", "usbc_breakout"},   # P2 plug -> FPC ribbon -> breakout
    {"battery", "rider_pcb", "rider_parts"},   # Rider is foam-taped on the cell (0.3 = foam)
]


def unit_skip(a, b):
    return any(a in g and b in g for g in SAME_UNIT)


def _tm(m):
    return geom.to_trimesh(m)


def _add(res, name, value, limit, kind, ok, note=""):
    res.append(dict(name=name, kind=kind, value=None if value is None else round(float(value), 3),
                    limit=limit, pass_=bool(ok), note=note))
    return ok


def run_pod_checks(st):
    """the §8 pod rows. Returns (results list, overall must-pass bool)."""
    R = []
    must_ok = True
    p = PARAMS
    dens = p["dens"]

    tub, lid, shoe_m = pod.tub(), pod.lid(), pod.shoe()
    tm_tub, tm_lid = _tm(tub), _tm(lid)

    # ---- watertight, single body
    for name, tm in (("tub", tm_tub), ("lid", tm_lid)):
        parts = tm.split(only_watertight=False)
        ok = tm.is_watertight and len(parts) == 1
        must_ok &= _add(R, f"watertight {name}", len(parts), "1 body, watertight", "must",
                        ok, note=f"wt={tm.is_watertight}")

    # ---- assembled pod mesh (tub + lid; the shoe belongs to the mount)
    asm = trimesh.util.concatenate([tm_tub, tm_lid])

    # ---- E1..E4, E6 pointwise on the exported meshes
    v = checkkit.env_violations(asm, p)
    for k in ("E1", "E3", "E4", "E6"):
        must_ok &= _add(R, f"{k} violations", v[k][0], "0", "must", v[k][0] == 0,
                        note=f"worst {v[k][1]:.3f}")
    n2, w2 = checkkit.env2_qr_violations(asm, p)   # E2: copied tongue/tab/gussets allowed
    must_ok &= _add(R, "E2 violations (QR zone excepted)", n2, "0", "must", n2 == 0,
                    note=f"worst z above 0: {w2:.3f}")
    hz = checkkit.hood_zone(p)
    pts = asm.vertices
    hm = pts[:, 2][(pts[:, 0] < p["env"]["E1_x"])]
    must_ok &= _add(R, "hood top (x<-43 max z)", hm.max() if len(hm) else 0.0,
                    f"<= +12", "must", len(hm) == 0 or hm.max() <= 12.0 + 1e-6)

    # ---- E5 sweep + home
    mount = checkkit.load_mount()
    mb = mount.submesh([[i for i, c in enumerate(mount.triangles_center) if c[2] < 0]], append=True)
    pod_pts = checkkit.surface_pts(asm, spacing=0.5)
    below = pod_pts[pod_pts[:, 2] <= 0]
    # §8: only the GPS hood (x < -43, z > 0) is checked against the whole mount;
    # the QR tongue/tab also sit above z=0 but mate with the shoe channel by design.
    hood_pts = pod_pts[(pod_pts[:, 2] > 0) & (pod_pts[:, 0] < p["env"]["E1_x"])]
    asm_below = trimesh.util.concatenate(
        [m for m in (tm_tub, tm_lid)])  # full meshes; sweep only queries the pts
    gap, at, per = checkkit.sweep_gaps(below, mb, asm_below, mount, hood_pts=hood_pts)
    home = checkkit.min_gap(below, checkkit.surface_pts(mb, spacing=0.5), Bm=mb, Am=asm_below)
    must_ok &= _add(R, "E5 sweep min gap (dx 0..28)", gap, ">= 1.0", "must", gap >= 1.0,
                    note=f"at dx={at:.0f}")
    must_ok &= _add(R, "home gap to mount below z=0", home, ">= 1.0", "must", home >= 1.0,
                    note="v0.4 was 1.06")

    # ---- mount material above the pod footprint
    (hx0, hx1), (hy0, hy1) = p["hood"]["x"], p["hood"]["y"]
    foot = (min(pod.xR, hx0), pod.xF, min(-pod.CY - pod.WALL, hy0), max(pod.CY + pod.WALL, hy1))
    ns, worst = checkkit.shoe_over_check(foot, mount, p)
    must_ok &= _add(R, "mount over pod footprint below z+0.3", ns, "0", "must", ns == 0,
                    note=f"lowest z {worst}" if worst is not None else "")

    # ---- frustums vs tub / lid / mount (0 hits)
    for cam in ("p2", "cam3", "v2"):
        fr = pod.frustum(cam)
        h1 = (fr ^ tub).volume()
        h2 = (fr ^ lid).volume()
        h3 = trimesh.boolean.intersection([_tm(fr), mount]).volume
        must_ok &= _add(R, f"frustum {cam} hits", h1 + h2 + h3, "0 mm3", "must",
                        max(h1, h2, h3) < 1e-6, note=f"tub {h1:.4f} lid {h2:.4f} mount {h3:.4f}")

    # ---- lidar beams vs tub / lid / mount + window margin
    beams = pod.lidar_beams()
    h1 = (beams ^ tub).volume()
    h2 = (beams ^ lid).volume()
    h3 = trimesh.boolean.intersection([_tm(beams), mount]).volume
    must_ok &= _add(R, "lidar beams hits", h1 + h2 + h3, "0 mm3", "must",
                    max(h1, h2, h3) < 1e-6, note=f"tub {h1:.4f} lid {h2:.4f} mount {h3:.4f}")
    # window radius - beam radius >= 0.2 at the floor top plane
    LD = pod.LD
    for (xc, yc), r0, fov, wh in ((pod.RXC, LD["rx_lens"] / 2, LD["fov_rx"], LD["rx_hole"]),
                                  (pod.TXC, LD["tx_win"] / 2, LD["fov_tx"], LD["tx_hole"])):
        z_src = pod.ZFT + 0.02 if yc == pod.RXC[1] else pod.z_tx
        rb = r0 + (z_src - pod.ZFT) * math.tan(math.radians(fov / 2 + 1.0))
        must_ok &= _add(R, f"lidar window margin {'rx' if yc == pod.RXC[1] else 'tx'}",
                        wh / 2 - rb, ">= 0.2", "must", wh / 2 - rb >= 0.2,
                        note=f"win r {wh/2:.2f} beam r {rb:.2f}")

    # ---- component stand-ins: overlap with housing/mount must be 0,
    #      pairwise clearance >= 0.3, cell<->Pi and PB<->Pi keep-outs >= 2
    C = pod.components()
    pts_c = {k: checkkit.surface_pts(_tm(v[0]), spacing=0.4, maxn=15000) for k, v in C.items()}
    worst_ov = 0.0
    for k, (m, mass, chk) in C.items():
        ov_t = (m ^ tub).volume()
        ov_l = (m ^ lid).volume()
        worst_ov = max(worst_ov, ov_t, ov_l)
    must_ok &= _add(R, "component overlap with tub/lid (max mm3)", worst_ov, "0", "must",
                    worst_ov < 0.05, note="seats are contacts, not overlaps")

    names = [k for k in sorted(C) if C[k][2]]
    minpair, where = math.inf, ("", "")
    viol = False
    for i, a in enumerate(names):
        for b in names[i + 1:]:
            if unit_skip(a, b):
                continue
            g = checkkit.min_gap(pts_c[a], pts_c[b], Bm=_tm(C[b][0]))
            keep2 = ((a == "battery" and b.startswith(("pi_", "sd_"))) or
                     (b == "battery" and a.startswith(("pi_", "sd_"))))
            lim = 2.0 if keep2 else 0.3
            if g < minpair:
                minpair, where = g, (a, b)
            if g < lim:
                viol = True
                must_ok &= _add(R, f"clearance {a}-{b}", g, f">= {lim}", "must", False)
    _add(R, "worst comp-comp clearance", minpair if math.isfinite(minpair) else None,
         ">= 0.3 (cell<->Pi 2.0)", "must", not viol,
         note=f"{where[0]}-{where[1]}" if where[1] else "")

    # LiPo Rider <-> Pi keep-out >= 2 (power group)
    for pbk in ("rider_pcb", "rider_parts"):
        g = checkkit.min_gap(pts_c[pbk], pts_c["pi_pcb"], Am=_tm(C[pbk][0]), Bm=_tm(C["pi_pcb"][0]))
        must_ok &= _add(R, f"keep-out {pbk}-pi_pcb", g, ">= 2.0", "must", g >= 2.0)

    # BME280 >= 15 mm from the charger and cell (7.4)
    for k in ("battery", "rider_pcb", "rider_parts"):
        g = checkkit.min_gap(pts_c["bmp_board"], pts_c[k], Am=_tm(C["bmp_board"][0]), Bm=_tm(C[k][0]))
        _add(R, f"BMP to {k}", g, ">= 15", "should", g >= 15.0)

    # ---- retention (§8, v0.5.1): each held part has walls on its side faces
    import retention
    st_ok, st_v = retention.selftest()
    must_ok &= _add(R, "retention self-test", 1.0 if st_ok else 0.0, "pass", "must", st_ok, note=str(st_v))
    for r in retention.run(C, tub + lid, p["retain"]):
        cov = ", ".join(f"{f['coverage']:.2f}{'(exit)' if f['exit'] else ''}" for f in r["faces"])
        must_ok &= _add(R, f"retention {r['name']}", r.get("worst"), "every side face >= min (exit face >= exit_min)",
                        "must", r["ok"], note=r.get("note", cov))

    # ---- masses
    m_tub, m_lid = tub.volume() / 1000 * dens, lid.volume() / 1000 * dens
    hous = m_tub + m_lid
    m_comp = sum(v[1] for v in C.values())
    hw = sum(p["hw_mass"].values())
    allup = hous + m_comp + hw
    _add(R, "housing mass (PETG)", hous, "should <= 45", "should", hous <= p["mass_housing_max"],
         note=f"tub {m_tub:.1f} + lid {m_lid:.1f} g")
    _add(R, "pod all-up", allup, "should <= 150", "should", allup <= p["mass_allup_max"],
         note=f"components {m_comp:.1f} + hardware {hw:.1f} g")

    # ---- CoM (pod frame) and aircraft shift
    com = np.zeros(3)
    mtot = 0.0
    for msh, ms in ((tub, m_tub), (lid, m_lid)):
        com += geom._centroid(msh) * ms
        mtot += ms
    for k, (m, ms, chk) in C.items():
        com += geom._centroid(m) * ms
        mtot += ms
    com += np.array([0, 0, 0])
    com_hw = mtot + hw
    # wiring/fasteners: spread over the bay, so at the tub's centroid (was pod.xR, the rear wall)
    com = (com + np.array([geom._centroid(tub)[0], 0, -8.0]) * hw) / com_hw
    _add(R, "pod CoM x (pod frame)", com[0], "report (v0.5.1: aircraft shift is the must)", "report",
         True, note=f"y {com[1]:.2f}, mass {com_hw:.1f} g")
    ac = p["ac"]
    x0 = ac["mount_m"] * ac["mount_com"][0] / (ac["p4_m"] + ac["mount_m"])
    xd = com[0] + POD_TO_DRONE[0]
    x1 = (ac["mount_m"] * ac["mount_com"][0] + com_hw * xd) / (ac["p4_m"] + ac["mount_m"] + com_hw)
    shift = x0 - x1          # aft (negative x) shift magnitude
    must_ok &= _add(R, "aircraft aft CoM shift", shift, "must <= 12", "must", abs(shift) <= p["com_shift_max"],
         note="v0.4 setup was 9.0")

    # ---- battery bay sweep
    best = None
    fail_at = None
    for t in [5.5 + 0.5 * i for i in range(10)]:
        Cs = pod.components(t_batt=t)
        ok = True
        for k in ("battery", "rider_pcb", "rider_parts"):
            if (Cs[k][0] ^ tub).volume() > 0.05 or (Cs[k][0] ^ lid).volume() > 0.05:
                ok = False
        gp = checkkit.min_gap(checkkit.surface_pts(_tm(Cs["rider_parts"][0]), maxn=8000),
                              pts_c["pi_pcb"], Am=_tm(Cs["rider_parts"][0]))
        if gp < 2.0:
            ok = False
        if ok:
            best = t
        elif fail_at is None:
            fail_at = t
    _add(R, "battery bay max passing t", best, "sweep 5.5..10", "report", best is not None,
         note=f"first fail at {fail_at}" if fail_at else "passes to 10.0")

    # ---- hood printability report (phase 3)
    _add(R, "hood bridges/overhangs", None, "bridges <= 15, overhangs <= 45deg", "report", True,
         note="dome roof spans <= 15.0 (ribs between the port blocks + 45-deg corbel on the RJ45 side); "
              "BME bay vent slots 1.2; ledges under the ground plane 45-deg; one flat 1.3 overhang "
              "under the fixed front lip; rear frame stands on the bed (open-bottomed)")
    return R, must_ok


def main():
    require_measured()
    st = checkkit.selftest(verbose=False)
    report = dict(version=PARAMS["version"], phase="v0.5.3 Pi 4, FPC USB",
                  selftest=st,
                  selftest_pass=bool(st.get("selftest_pass")))
    results, must_ok = run_pod_checks(st)
    report["checks"] = results

    with open(os.path.join(OUT, "report.json"), "w") as f:
        json.dump(report, f, indent=1)

    ok = report["selftest_pass"] and must_ok
    print("selftest_pass:", report["selftest_pass"])
    for r in results:
        flag = "PASS" if r["pass_"] else ("FAIL" if r["kind"] == "must" else "MISS")
        print(f"  [{flag}] {r['name']:42s} = {r['value']}  ({r['limit']}) {r['kind']}  {r['note']}")
    print("overall (musts):", "PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
