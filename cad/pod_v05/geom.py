"""manifold3d helpers, copied/adapted from pod_v02.py (cad-ref, read-only)."""
import math
import numpy as np
import manifold3d as m3d
from manifold3d import Manifold, CrossSection
from shapely.geometry import box
from shapely.ops import unary_union

m3d.set_circular_segments(48)


def cube(x0, x1, y0, y1, z0, z1):
    return Manifold.cube((x1 - x0, y1 - y0, z1 - z0)).translate((x0, y0, z0))


def cyl_z(x, y, z0, z1, r):
    return Manifold.cylinder(z1 - z0, r).translate((x, y, z0))


def cyl_x(y, z, x0, x1, r):
    return Manifold.cylinder(x1 - x0, r).rotate((0, 90, 0)).translate((x0, y, z))


def union(ms):
    ms = [m for m in ms if m is not None]
    if not ms:
        return Manifold()
    return Manifold.batch_boolean(ms, m3d.OpType.Add) if len(ms) > 1 else ms[0]


def poly_to_cs(p):
    loops = []
    for g in (p.geoms if hasattr(p, "geoms") else [p]):
        loops.append(np.array(g.exterior.coords)[:-1])
        loops += [np.array(i.coords)[:-1] for i in g.interiors]
    return CrossSection(loops, m3d.FillRule.EvenOdd)


def extrude(poly, z0, z1):
    return poly_to_cs(poly).extrude(z1 - z0).translate((0, 0, z0))


def rrect(x0, y0, x1, y1, r):
    return box(x0 + r, y0 + r, x1 - r, y1 - r).buffer(r, resolution=12)


def prism_x(prof, x0, x1):
    """extrude a (y, z) profile along +x"""
    return Manifold.extrude(CrossSection([np.array(prof)], m3d.FillRule.EvenOdd), x1 - x0) \
        .transform([[0, 0, 1, 0], [1, 0, 0, 0], [0, 1, 0, 0]]).translate((x0, 0, 0))


def to_trimesh(m, flip=False):
    """manifold -> trimesh; flip=True rotates about x (print orientation: underside down)."""
    import trimesh
    mm = m.to_mesh()
    tm = trimesh.Trimesh(np.asarray(mm.vert_properties)[:, :3], np.asarray(mm.tri_verts))
    if flip:
        tm.apply_transform(trimesh.transformations.rotation_matrix(math.pi, [1, 0, 0]))
    return tm


def _centroid(m):
    """volume centroid of a manifold (from pod_v02.py)."""
    mm = m.to_mesh()
    V = np.asarray(mm.vert_properties)[:, :3]
    F = np.asarray(mm.tri_verts)
    t = V[F]
    v6 = np.einsum("ij,ij->i", t[:, 0], np.cross(t[:, 1], t[:, 2]))
    return (v6[:, None] * t.sum(1)).sum(0) / (4 * v6.sum())
