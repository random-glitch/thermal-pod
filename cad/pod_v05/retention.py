"""Retention check (spec §8, added v0.5.1): is each part actually held by walls?

The v0.5 first pass passed every clearance check while the P2 cradle had been
clipped to the lens window, so nothing held the camera. Clearance checks only
prove parts don't collide; this proves the housing surrounds them.

For every component named in PARAMS["retain"]:
  * take its oriented bounding box (exact for the box stand-ins),
  * call the shortest axis its thickness; the 4 faces around it are the side faces,
  * tile each side face into ~1 mm patches, and probe a slab from 0.05 to
    `reach` mm outside the face (reach = pocket clearance 0.3 + 0.3 tolerance),
  * a patch is "walled" if the slab meets housing material (tub or lid).
The fraction of walled patches per face must be >= `min`. The one face that points
towards the part's exit (plug, connector, cable) only needs `exit_min`.

Thresholds match docs/pod-v0.5-case-spec.md: do not edit thresholds here,
change PARAMS["retain"] only if the spec changes.
"""
import math

import numpy as np
from manifold3d import Manifold

import geom


def _obb(m):
    tm = geom.to_trimesh(m)
    ob = tm.bounding_box_oriented.primitive
    T = np.array(ob.transform, dtype=float)
    return T[:3, :3], T[:3, 3], np.array(ob.extents, dtype=float)


def _probe_box(R, c, ax_n, ax_a, ax_b, a0, a1, b0, b1, d0, d1):
    """box in the frame (n = outward normal, a, b in-face), origin c on the face."""
    M = np.column_stack([R[:, ax_a], R[:, ax_b], R[:, ax_n]])  # local x=a, y=b, z=n
    t = c + M @ np.array([a0, b0, d0])
    aff = np.column_stack([M * np.array([a1 - a0, b1 - b0, d1 - d0]), t])
    return Manifold.cube((1.0, 1.0, 1.0)).transform(aff.tolist())


def face_coverage(m, housing, reach=0.6, patch=1.0, d0=0.05):
    """-> list of dict(normal, coverage, n) for the 4 side faces of component m."""
    R0, ctr, E = _obb(m)
    thin = int(np.argmin(E))
    out = []
    for i in range(3):
        if i == thin:
            continue
        j = [k for k in range(3) if k not in (i, thin)][0]
        for s in (1.0, -1.0):
            R = R0.copy()
            R[:, i] *= s
            # keep a right-handed frame (a=j, b=thin, n=i)
            if np.linalg.det(np.column_stack([R[:, j], R[:, thin], R[:, i]])) < 0:
                R[:, j] *= -1
            c = ctr + R[:, i] * E[i] / 2
            na, nb = max(1, math.ceil(E[j] / patch)), max(1, math.ceil(E[thin] / patch))
            ea, eb = E[j] / na, E[thin] / nb
            slab = _probe_box(R, c, i, j, thin, -E[j] / 2, E[j] / 2, -E[thin] / 2, E[thin] / 2, d0, reach)
            hit_slab = housing ^ slab
            hits = 0
            if hit_slab.volume() > 1e-6:
                for ia in range(na):
                    for ib in range(nb):
                        a0 = -E[j] / 2 + ia * ea
                        b0 = -E[thin] / 2 + ib * eb
                        pb = _probe_box(R, c, i, j, thin, a0, a0 + ea, b0, b0 + eb, d0, reach)
                        if (hit_slab ^ pb).volume() > 1e-4:
                            hits += 1
            out.append(dict(normal=R[:, i].copy(), coverage=hits / (na * nb), n=na * nb))
    return out


def run(components, housing, retain, reach=0.6):
    """components: name -> (manifold, mass, checked). Returns list of result dicts."""
    res = []
    for name, cfg in retain.items():
        if name not in components:
            res.append(dict(name=name, ok=False, note="component missing", faces=[]))
            continue
        m = components[name][0]
        faces = face_coverage(m, housing, reach=reach)
        exit_idx = None
        if cfg.get("exit"):
            ex = components.get(cfg["exit"])
            if ex is None:
                res.append(dict(name=name, ok=False, note=f"exit part {cfg['exit']} missing", faces=[]))
                continue
            d = geom._centroid(ex[0]) - geom._centroid(m)
            exit_idx = int(np.argmax([f["normal"] @ d for f in faces]))
        ok = True
        rows = []
        for k, f in enumerate(faces):
            lim = cfg["exit_min"] if k == exit_idx else cfg["min"]
            good = f["coverage"] >= lim
            ok &= good
            rows.append(dict(normal=[round(float(v), 2) for v in f["normal"]],
                             coverage=round(f["coverage"], 3), limit=lim, exit=k == exit_idx, ok=bool(good)))
        res.append(dict(name=name, ok=bool(ok), faces=rows,
                        worst=min(r["coverage"] - r["limit"] for r in rows)))
    return res


def selftest():
    """a tilted 20x10x5 box in a pocket with 0.3 clearance must read 1.0 on all 4 sides;
    the same box with 1.0 clearance must read 0.0; a pocket missing one wall reads 0 there."""
    def tilt(m):
        return m.rotate((0.0, 12.0, 0.0)).translate((3.0, -2.0, -10.0))
    part = tilt(geom.cube(-10, 10, -5, 5, 0, 5))
    def pocket(c, open_px=False):
        outer = geom.cube(-14, 14, -9, 9, -2, 4)
        inner = geom.cube(-10 - c, 10 + c + (10 if open_px else 0), -5 - c, 5 + c, 0, 9)
        return tilt(outer - inner)
    a = [f["coverage"] for f in face_coverage(part, pocket(0.3))]
    b = [f["coverage"] for f in face_coverage(part, pocket(1.0))]
    c = face_coverage(part, pocket(0.3, open_px=True))
    open_face = [f["coverage"] for f in c if f["normal"][0] > 0.9][0]
    ok = min(a) >= 0.75 and max(b) == 0.0 and open_face == 0.0
    # pocket walls stop at z=4 of a 5-thick part, so ~0.8 is the expected full coverage
    return ok, dict(tight=a, loose=b, open_face=open_face)


if __name__ == "__main__":
    print("selftest", selftest())
    import json
    import pod
    from params import PARAMS
    C = pod.components()
    H = pod.tub() + pod.lid()
    for r in run(C, H, PARAMS["retain"]):
        print(json.dumps(r))
