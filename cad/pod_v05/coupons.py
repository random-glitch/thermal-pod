#!/usr/bin/env python3
"""Print coupons (§9/§10 phase 5) + the two main STLs, into out/.

    coupon_p2_cradle.stl  cradle + its floor window as one block - PRINT FIRST:
                          the P2 must drop in with no force and the whole lens
                          ring must show through the window with no lip in view.
    coupon_dovetail.stl   10 mm slice of QR shoe + lid tab: must slide in with
                          finger force; the lock screw must bite.
    coupon_lidar_patch.stl  25 x 30 block of the floor with both lidar windows.
    coupon_pi_plate.stl     Pi 4 standoff / boss / column hole pattern plate.
"""
import os
import geom
import pod
from geom import cube, union

OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "out")
os.makedirs(OUT, exist_ok=True)

ZFB, ZFT, ZRIM = pod.ZFB, pod.ZFT, pod.ZRIM


def save(name, m):
    tm = geom.to_trimesh(m)
    path = os.path.join(OUT, name)
    tm.export(path)
    wt = tm.is_watertight
    print(f"{name}: {m.volume()/1000:7.2f} cm3  watertight={wt}")
    return wt


def p2_cradle():
    """the tub around the P2: sleeve, floor window, front + side wall, up to z -14."""
    x0, y0, _, x1, y1, _ = pod.cradle().bounding_box()
    reg = cube(x0 - 1.0, pod.xF + 0.1, y0 - 1.0, pod.CYp + pod.WALL + 0.1, ZFB - 0.01, -14.0)
    return pod.tub() ^ reg


def dovetail():
    qr_lid = pod.lid_qr()
    shoe = pod.shoe()
    return (qr_lid + shoe) ^ cube(-5.0, 5.0, -18.5, 18.5, ZRIM - 0.01, 7.5)


def lidar_patch():
    # 25 (x) x 30 (y) block of floor with both windows + the pocket walls around them
    return pod.tub() ^ cube(-21.0, 4.0, -16.0, 14.0, ZFB - 0.01, pod.Z_DECK + 0.01)


def pi_plate():
    """drill template for the Pi 4 holes (with 3 mm posts to sit the board on), the front
    bosses and the rear columns."""
    from geom import cyl_z
    plate = cube(-61.0, 29.0, -36.0, 37.0, -3.0, -1.0)
    plate = union([plate] + [cyl_z(x, y, -1.01, 2.0, 2.3) for (x, y) in pod.pi_mount])
    holes = list(pod.pi_mount) + list(pod.boss_pos) + list(pod.rear_cols)
    for (x, y) in holes:
        plate = plate - cyl_z(x, y, -4.0, 3.0, 1.4)      # M2.5 clearance
    return plate


if __name__ == "__main__":
    ok = True
    ok &= save("tub.stl", pod.tub())
    ok &= save("lid.stl", pod.lid())
    ok &= save("coupon_p2_cradle.stl", p2_cradle())
    ok &= save("coupon_dovetail.stl", dovetail())
    ok &= save("coupon_lidar_patch.stl", lidar_patch())
    ok &= save("coupon_pi_plate.stl", pi_plate())
    raise SystemExit(0 if ok else 1)
