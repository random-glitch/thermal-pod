"""Mount loader, mesh distance measurement and the E1-E6 envelope checks (§5, §8).

Distances are mesh-to-mesh: both surfaces are sampled densely (<= 0.5 mm) and
checked with trimesh.proximity, per the spec's note in §8.
"""
import math
import numpy as np
import trimesh
from trimesh.proximity import ProximityQuery
from scipy.spatial import cKDTree

from params import PARAMS, POD_TO_DRONE, MOUNT_STL


def load_mount():
    """mount STL in the POD frame (§3: pod -> drone translate (110.32 back, 94.6 up))."""
    m = trimesh.load(MOUNT_STL, process=True)
    m.apply_translation([-v for v in POD_TO_DRONE])
    return m


def surface_pts(mesh, spacing=0.5, maxn=25000, seed=7):
    """dense even surface samples, ~`spacing` mm apart."""
    n = int(min(maxn, max(200, mesh.area / (spacing * spacing))))
    rng = np.random.default_rng(seed)
    pts, _ = trimesh.sample.sample_surface_even(mesh, min(n, len(mesh.faces) * 3), seed=7)
    return np.asarray(pts)


def q_min(q, pts, chunk=2000):
    """ProximityQuery.min on_surface distance, chunked (trimesh's nearby_faces
    allocates points x candidate-faces and MemoryErrors beyond a few million)."""
    out = math.inf
    for i in range(0, len(pts), chunk):
        d = q.on_surface(pts[i:i + chunk])[1]
        if len(d):
            out = min(out, float(np.min(d)))
    return out


def min_gap(A, B, Bm=None, Am=None, spacing=0.5, maxn=25000):
    """min mesh-to-mesh distance between point sets A and B, refined with
    ProximityQuery against meshes Bm / Am (either side may be given)."""
    if len(A) == 0 or len(B) == 0:
        return math.inf
    tree = cKDTree(B)
    d, _ = tree.query(A)
    i = np.argmin(d)
    best = float(d[i])
    if Bm is not None:
        q = ProximityQuery(Bm)
        sel = A[d <= best + spacing * 3] if best < math.inf else A
        best = min(best, q_min(q, sel))
    if Am is not None:
        q = ProximityQuery(Am)
        db, _ = cKDTree(A).query(B)
        j = np.argmin(db)
        best = min(best, float(db[j]))
        sel = B[db <= float(db[j]) + spacing * 3]
        best = min(best, q_min(q, sel))
    return best


# ------------------------------------------------------------------ envelope (§5)

def env_violations(mesh, p=PARAMS):
    """point-wise E1-E4 + E6 on a pod-frame mesh. Returns dict name -> (count, worst)."""
    e = p["env"]
    pts = np.vstack([mesh.vertices, surface_pts(mesh, spacing=0.5)])
    x, y, z = pts[:, 0], pts[:, 1], pts[:, 2]
    out = {}
    m1 = x >= e["E1_x"]
    v = np.abs(y[m1]) - e["E1_y"]
    out["E1"] = (int((v > 0).sum()), float(np.max(v)) if len(v) else 0.0)
    m2 = (x >= e["E1_x"]) & (z > 1e-6)
    out["E2"] = (int(m2.sum()), float(np.max(z[m2])) if m2.any() else 0.0)
    m3 = z <= 0
    line = e["E3_a"] + e["E3_b"] * z[m3]
    v3 = x[m3] - line
    out["E3"] = (int((v3 > 0).sum()), float(np.max(v3)) if len(v3) else 0.0)
    out["E4"] = (int((z < e["E4_zmin"]).sum()), float(e["E4_zmin"] - z.min()))
    m6 = x < e["E1_x"]
    v6 = np.abs(y[m6]) - e["E6_y"]
    out["E6"] = (int((v6 > 0).sum()), float(np.max(v6)) if len(v6) else 0.0)
    return out


def qr_zone(p=PARAMS):
    """the box the E2 exception (QR tongue/tab/gussets copied from v0.2) occupies:
    tongue x -11..14.5, tab plate up to z_shoe_top = gap+web+chan, gusset wedges to
    x = tab rear + 5.0 (where the hull meets z = 0)."""
    q = p["qr"]
    xa1 = q["shoe_x"][1] + q["tongue_gap"] + q["tab_t"]
    z_top = q["gap"] + q["web"] + q["chan"]
    return (-11.2, xa1 + 5.0 + 0.2, q["tab_y"] + 0.2, z_top + 0.2)  # x0 x1 ymax zmax


def env2_qr_violations(mesh, p=PARAMS):
    """E2 with the copied QR features allowed: pod points with x >= -43, z > 0
    must lie inside the QR zone (tongue, tab, lock-hole region)."""
    e = p["env"]
    x0, x1, ymax, zmax = qr_zone(p)
    pts = np.vstack([mesh.vertices, surface_pts(mesh, spacing=0.5)])
    m = (pts[:, 0] >= e["E1_x"] + 1e-3) & (pts[:, 2] > 1e-6)   # the hood sits AT x = -43 (allowed)
    q = pts[m]
    inside = ((q[:, 0] >= x0) & (q[:, 0] <= x1) & (np.abs(q[:, 1]) <= ymax) & (q[:, 2] <= zmax))
    bad = q[~inside]
    return int(len(bad)), (float(np.max(bad[:, 2] - 0)) if len(bad) else 0.0)


def hood_zone(p=PARAMS):
    return p["hood"]


# ------------------------------------------------------------------ sweep (E5)

def sweep_gaps(pod_below_pts, mount_below, pod_below_mesh, mount_all, hood_pts=None,
               dxs=None, p=PARAMS):
    """slide-in check: pod at home + dx for dx = sweep..0.
    pod below z=0 vs mount below z=0; hood points (z > 0) vs the whole mount.
    Returns (min_gap, at_dx, per_dx_list)."""
    e = p["env"]
    if dxs is None:
        dxs = np.arange(0.0, e["E5_sweep"] + 0.5, 1.0)
    qm = ProximityQuery(mount_below)
    qfull = ProximityQuery(mount_all) if hood_pts is not None else None
    qpod = ProximityQuery(pod_below_mesh)
    mb_pts = surface_pts(mount_below, spacing=0.5)
    worst, at = math.inf, 0.0
    per = []
    for dx in dxs:
        a = pod_below_pts + np.array([dx, 0, 0])
        d = q_min(qm, a)
        # reverse direction: mount points vs the translated pod mesh
        d2 = q_min(qpod, mb_pts - np.array([dx, 0, 0]))
        if hood_pts is not None:
            h = hood_pts + np.array([dx, 0, 0])
            d = min(d, d2, q_min(qfull, h))
        else:
            d = min(d, d2)
        per.append((float(dx), round(d, 3)))
        if d < worst:
            worst, at = d, float(dx)
    return worst, at, per


def shoe_over_check(pod_xy, mount, p=PARAMS):
    """no mount material below z +0.3 above the pod footprint (the shoe sits 0.3
    over the lid by design). pod_xy = (x0, x1, y0, y1) footprint bounds."""
    zmin = p["env"]["shoe_over_z"]
    pts = mount.vertices
    x, y, z = pts[:, 0], pts[:, 1], pts[:, 2]
    m = (x >= pod_xy[0]) & (x <= pod_xy[1]) & (y >= pod_xy[2]) & (y <= pod_xy[3]) & (z > 0)
    bad = z[m & (z < zmin - 0.05)]
    return int(len(bad)), (float(np.min(bad)) if len(bad) else None)


# ------------------------------------------------------------------ §8 self-test

def _box(x0, x1, y, z0, z1):
    return trimesh.creation.box(extents=(x1 - x0, 2 * y, z1 - z0),
                                transform=trimesh.transformations.translation_matrix(
                                    [(x0 + x1) / 2, 0, (z0 + z1) / 2]))


def selftest(p=PARAMS, verbose=True):
    """the two boxes of §8: A must pass E1-E5 (~2.0 gap), B must fail E1, E3, E5 (~0.5)."""
    mount = load_mount()
    mb = mount.submesh([[i for i, c in enumerate(mount.triangles_center) if c[2] < 0]], append=True)
    res = {}
    for name, bx, expect in (
            ("A_x-38.8_+40.0_y32.5_z-26.6", _box(-38.8, 40.0, 32.5, -26.6, 1e-9),
             dict(pass_all=True, gap_about=2.0)),
            ("B_x-45_+46_y34_z-31", _box(-45.0, 46.0, 34.0, -31.0, 1e-9),
             dict(pass_all=False, must_fail=("E1", "E3", "E5"), gap_about=0.5))):
        v = env_violations(bx, p)
        gap, at, _ = sweep_gaps(surface_pts(bx), mb, bx, mount)
        home = min_gap(surface_pts(bx), surface_pts(mb), Bm=mb, Am=bx)
        fails = [k for k in ("E1", "E2", "E3", "E4", "E6") if v[k][0] > 0] + \
                (["E5"] if gap < p["env"]["E5_gap"] else [])
        res[name] = dict(violations={k: v[k] for k in v}, sweep_min=round(gap, 3),
                         sweep_at_dx=at, home=round(home, 3), fails=fails, expect=expect)
        if verbose:
            print(f"{name}: fails={fails} sweep_min={gap:.3f} home={home:.3f}")
    a = res["A_x-38.8_+40.0_y32.5_z-26.6"]
    b = res["B_x-45_+46_y34_z-31"]
    ok = (not a["fails"]) and all(f in b["fails"] for f in ("E1", "E3", "E5"))
    res["selftest_pass"] = ok
    return res


if __name__ == "__main__":
    import json
    r = selftest()
    print(json.dumps(r, indent=1))
