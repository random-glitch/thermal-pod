#!/usr/bin/env python3
"""Render sheet for pod v0.5 -> out/pod_v05_sheet.png (phase 4).

Panels: assembled (iso), exploded, on the tail mount (side), side section (y=0),
front section (x=13.5), plan with key dims.
All views are exact orthographic projections of the CAD meshes (matplotlib,
no OpenGL); triangles are painter-sorted by view depth so nothing shows
through a face that should occlude it.
"""
import os
import numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.collections import PolyCollection
from matplotlib.patches import FancyArrowPatch

import geom
import pod
from params import PARAMS

OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "out")
os.makedirs(OUT, exist_ok=True)

LIGHT = np.array([0.4, 0.8, 0.45])          # in view space: x right, y up


class Painter:
    """collect triangles from several meshes, then draw far-to-near."""

    def __init__(self, ax):
        self.ax = ax
        self.tris, self.z, self.cols = [], [], []

    def add(self, tm, R, color="#8fb4c9", ec="#33424c", lw=0.05, alpha=1.0, shade=True):
        v = tm.vertices @ R.T
        f = tm.faces
        n = np.cross(v[f[:, 1]] - v[f[:, 0]], v[f[:, 2]] - v[f[:, 0]])
        n /= (np.linalg.norm(n, axis=1) + 1e-12)[:, None]
        keep = n[:, 2] > 0.02
        if not keep.any():
            return
        tri = v[f[keep]][:, :, :2]
        rgb = np.array(matplotlib.colors.to_rgb(color))
        if shade:
            b = np.clip(0.55 + 0.45 * (n[keep] @ LIGHT), 0, 1)
            cols = np.clip(rgb[None, :] * b[:, None], 0, 1)
        else:
            cols = np.repeat(rgb[None, :], len(tri), axis=0)
        self.tris.append(tri)
        self.z.append(v[f[keep], 2].mean(axis=1))
        self.cols.append(np.column_stack([cols, np.full(len(tri), alpha)]))
        self._ec, self._lw = ec, lw

    def draw(self):
        tris = np.concatenate(self.tris)
        z = np.concatenate(self.z)
        cols = np.concatenate(self.cols)
        order = np.argsort(z)                      # far first, near last
        self.ax.add_collection(PolyCollection(tris[order], facecolors=cols[order],
                                              edgecolors=self._ec, linewidths=self._lw))


def view_R(yaw, pitch):
    cy, sy = np.cos(yaw), np.sin(yaw)
    cp, sp = np.cos(pitch), np.sin(pitch)
    Rz = np.array([[cy, -sy, 0], [sy, cy, 0], [0, 0, 1]])
    Rx = np.array([[1, 0, 0], [0, cp, -sp], [0, sp, cp]])
    return Rx @ Rz


def set_lim(ax, meshes, R, pad=2.0):
    lo, hi = np.inf, -np.inf
    for tm in meshes:
        v = tm.vertices @ R.T
        lo = np.minimum(lo, v[:, :2].min(0))
        hi = np.maximum(hi, v[:, :2].max(0))
    ax.set_xlim(lo[0] - pad, hi[0] + pad)
    ax.set_ylim(lo[1] - pad, hi[1] + pad)
    ax.set_aspect("equal")
    ax.axis("off")


def section_polys(meshes, origin, normal, to_uv):
    """section each mesh, map each polygon's 2D coords back through the plane's
    3D transform and then through to_uv (world -> plot coords). Returns list of
    (exterior_uv, [hole_uv, ...])."""
    out = []
    for tm in meshes:
        sec = tm.section(plane_origin=origin, plane_normal=normal)
        if sec is None:
            continue
        p2d, T = sec.to_2D()
        for poly in p2d.polygons_full:
            def m(c):
                h = np.column_stack([np.asarray(c), np.zeros(len(c)), np.ones(len(c))])
                w = (T @ h.T).T[:, :3]
                return to_uv(w)
            out.append((m(poly.exterior.coords), [m(i.coords) for i in poly.interiors]))
    return out


def add_hatch(ax, polys):
    from matplotlib.path import Path
    from matplotlib.patches import PathPatch
    for ext, holes in polys:
        p = Path.make_compound_path(Path(ext), *[Path(h) for h in holes])
        ax.add_patch(PathPatch(p, facecolor="#5b7f95", edgecolor="#1d2a33",
                               linewidth=0.5, hatch="///", alpha=0.95))


def main():
    tub = geom.to_trimesh(pod.tub())
    lid = geom.to_trimesh(pod.lid())
    shoe = geom.to_trimesh(pod.shoe())
    import trimesh
    from checkkit import load_mount
    mount = load_mount()

    fig = plt.figure(figsize=(16.5, 10.5), dpi=130)
    fig.patch.set_facecolor("white")

    # ---- 1 assembled iso (camera above, pod right side)
    ax = fig.add_axes([0.015, 0.50, 0.30, 0.40])
    R = view_R(np.radians(30), np.radians(-58))
    p = Painter(ax)
    for tm in (tub, lid, shoe):
        p.add(tm, R)
    p.draw()
    set_lim(ax, [tub, lid, shoe], R)
    ax.set_title("assembled (iso, +x fwd, +z up)", fontsize=9)

    # ---- 2 exploded
    ax = fig.add_axes([0.335, 0.50, 0.30, 0.40])
    lid_e = lid.copy()
    lid_e.apply_translation([0, 0, 26])
    shoe_e = shoe.copy()
    shoe_e.apply_translation([0, 0, 44])
    p = Painter(ax)
    p.add(tub, R, color="#8fb4c9")
    p.add(lid_e, R, color="#c9b48f")
    p.add(shoe_e, R, color="#a3c9a0")
    p.draw()
    set_lim(ax, [tub, lid_e, shoe_e], R)
    ax.set_title("exploded: tub / lid+GPS hood (+26) / QR shoe (+44)", fontsize=9)

    # ---- 3 on the mount (side view: x' = x, y' = z, viewer from pod right).
    # the mount wraps over the pod's front (x -13.5..45.8 in pod frame, up to
    # z +9.9), so it is ghosted to show the pod inside it
    ax = fig.add_axes([0.655, 0.50, 0.33, 0.40])
    Rs = view_R(0, np.radians(-90))               # (x, z), +z up
    p = Painter(ax)
    p.add(tub, Rs)
    p.add(lid, Rs)
    p.add(shoe, Rs, color="#a3c9a0")
    p.add(mount, Rs, color="#b8b8b8", ec="#8f8f8f", lw=0.02, alpha=0.35)
    p.draw()
    set_lim(ax, [mount, tub, lid, shoe], Rs)
    ax.set_title("on tail mount v0.3 (side, +x fwd, +z up)", fontsize=9)

    # ---- 4 side section y=0
    ax = fig.add_axes([0.015, 0.045, 0.30, 0.42])
    p = Painter(ax)
    p.add(mount, Rs, color="#dfe3e6", ec="#a5adb3", lw=0.03)
    p.add(tub, Rs, color="#dfe8ee", ec="#a5adb3", lw=0.03)
    p.add(lid, Rs, color="#dfe8ee", ec="#a5adb3", lw=0.03)
    p.add(shoe, Rs, color="#dfe8ee", ec="#a5adb3", lw=0.03)
    p.draw()
    add_hatch(ax, section_polys([tub, lid, shoe], [0, 0, 0], [0, -1, 0],
                                lambda w: np.column_stack([w[:, 0], w[:, 2]])))
    v0 = np.vstack([t.vertices for t in (tub, lid, shoe)])
    ax.set_xlim(v0[:, 0].min() - 2, v0[:, 0].max() + 2)
    ax.set_ylim(-36, 14)
    ax.set_aspect("equal")
    ax.axis("off")
    ax.set_title("section at y = 0 (hatched), +x fwd", fontsize=9)

    # ---- 5 front section x = 13.5 (through the lid bosses), seen from the front
    ax = fig.add_axes([0.345, 0.045, 0.30, 0.42])
    Rf = np.array([[0, 1, 0], [0, 0, 1], [-1, 0, 0]])   # x' = y (right), y' = z (up)
    p = Painter(ax)
    p.add(mount, Rf, color="#dfe3e6", ec="#a5adb3", lw=0.03)
    p.add(tub, Rf, color="#dfe8ee", ec="#a5adb3", lw=0.03)
    p.add(lid, Rf, color="#dfe8ee", ec="#a5adb3", lw=0.03)
    p.add(shoe, Rf, color="#dfe8ee", ec="#a5adb3", lw=0.03)
    p.draw()
    xs = 13.5
    add_hatch(ax, section_polys([tub, lid, shoe], [xs, 0, 0], [1, 0, 0],
                                lambda w: np.column_stack([w[:, 1], w[:, 2]])))
    ax.set_xlim(-34, 34)
    ax.set_ylim(-36, 14)
    ax.set_aspect("equal")
    ax.axis("off")
    ax.set_title(f"section at x = {xs} (+y right), through lid bosses", fontsize=9)

    # ---- 6 plan from above with dims (x right, y up, camera at +z looking down:
    # identity rotation keeps top-facing faces, which is what a plan shows)
    ax = fig.add_axes([0.665, 0.045, 0.32, 0.42])
    Rt = np.eye(3)
    p = Painter(ax)
    p.add(tub, Rt, color="#c3d5e0", ec="#7c8b95", lw=0.05)
    p.add(lid, Rt, color="#b0c8d8", ec="#7c8b95", lw=0.05)
    p.add(shoe, Rt, color="#a3c9a0", ec="#5c7a5a", lw=0.05)
    p.draw()
    prm = PARAMS
    h = prm["hood"]

    def dim(x0, y0, x1, y1, label, vertical=False):
        a = FancyArrowPatch((x0, y0), (x1, y1), arrowstyle="<|-|>", mutation_scale=8,
                            color="#333", lw=0.6)
        ax.add_patch(a)
        ax.text((x0 + x1) / 2, (y0 + y1) / 2, label, fontsize=7.5, ha="center",
                va="bottom" if not vertical else "center",
                rotation=90 if vertical else 0, color="#222")

    yb = -pod.CY - pod.WALL - 2.5
    dim(pod.xR, yb, pod.xF, yb, f"body {pod.xF - pod.xR:.1f}")
    dim(h["x"][0], yb - 4.0, h["x"][1], yb - 4.0, f"GPS hood {h['x'][1] - h['x'][0]:.0f}")
    dim(-pod.CY - pod.WALL, pod.CYp + pod.WALL + 2.5, pod.CYp + pod.WALL,
        pod.CYp + pod.WALL + 2.5, f"width {pod.CY + pod.CYp + 2 * pod.WALL:.1f}")
    ax.plot([-43, -43], [-33, 33], color="#b33", lw=0.7, ls="--")
    ax.text(-42.3, 28.0, "x = -43  (E1/E2 line)", fontsize=6.5, color="#b33")
    ax.text(-8.0, 25.0, "E1 |y|<=32.5 forward of x=-43", fontsize=6.5, color="#555")
    ax.text(18.0, -24.0, "E3 cone at floor", fontsize=6.5, color="#555")
    ax.set_xlim(-86, 42)
    ax.set_ylim(-42, 40)
    ax.set_aspect("equal")
    ax.axis("off")
    ax.set_title("plan from above, key dims", fontsize=9)

    fig.suptitle("pod v0.5 — orthographic render sheet (all views from the CAD meshes)",
                 fontsize=11, y=0.98)
    out = os.path.join(OUT, "pod_v05_sheet.png")
    fig.savefig(out, bbox_inches="tight")
    print("wrote", out)


if __name__ == "__main__":
    main()
