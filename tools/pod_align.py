#!/usr/bin/env python3
"""Align the pod's thermal frame onto the visible frame (first-pass, contactless).

Uses SIFT on gradient-enhanced images to find correspondences across the
spectral gap, then a RANSAC homography thermal->visible, then a blended
overlay. This is a scene-based alignment; a target-based calibration will
replace it for production.

Usage: pod_align.py VIS.png TH.png OUT_PREFIX [ROT]
  ROT: 90, 180, 270 (rotate both upright), default 90 (cw)
"""
import sys

import cv2
import numpy as np


def prep_gray(img, rot):
    if rot == 90:
        img = cv2.rotate(img, cv2.ROTATE_90_CLOCKWISE)
    elif rot == 180:
        img = cv2.rotate(img, cv2.ROTATE_180)
    elif rot == 270:
        img = cv2.rotate(img, cv2.ROTATE_90_COUNTERCLOCKWISE)
    g = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    g = cv2.GaussianBlur(g, (3, 3), 0)
    clahe = cv2.createCLAHE(clipLimit=3.0, tileGridSize=(8, 8))
    return clahe.apply(g)


def main():
    vis_path, th_path, out = sys.argv[1], sys.argv[2], sys.argv[3]
    rot = int(sys.argv[4]) if len(sys.argv) > 4 else 90

    vis = cv2.imread(vis_path)
    th = cv2.imread(th_path)
    assert vis is not None and th is not None, "read fail"

    # work at thermal-native scale vs downscaled visible: keep aspect honest
    v_img = cv2.rotate(vis, cv2.ROTATE_90_CLOCKWISE) if rot == 90 else vis
    t_img = cv2.rotate(th, cv2.ROTATE_90_CLOCKWISE) if rot == 90 else th
    vg, tg = prep_gray(vis, rot), prep_gray(th, rot)

    sift = cv2.SIFT_create(nfeatures=3000)
    k1, d1 = sift.detectAndCompute(tg, None)
    k2, d2 = sift.detectAndCompute(vg, None)
    print("keypoints th=%d vis=%d" % (len(k1), len(k2)))

    matches = cv2.BFMatcher(cv2.NORM_L2, crossCheck=False).knnMatch(d1, d2, k=2)
    good = [m for m, n in matches if m.distance < 0.75 * n.distance]
    print("good matches:", len(good))
    if len(good) < 8:
        print("NOT ENOUGH MATCHES — fall back to manual pairs")
        return

    src = np.float32([k1[m.queryIdx].pt for m in good]).reshape(-1, 1, 2)
    dst = np.float32([k2[m.trainIdx].pt for m in good]).reshape(-1, 1, 2)
    H, mask = cv2.findHomography(src, dst, cv2.RANSAC, 3.0)
    inliers = int(mask.sum())
    print("inliers %d/%d" % (inliers, len(good)))
    print(np.array2string(H, precision=3))

    # warp thermal (upscaled, colored) onto visible frame
    scale = v_img.shape[0] / t_img.shape[0]
    t_big = cv2.resize(t_img, None, fx=scale, fy=scale,
                       interpolation=cv2.INTER_LANCZOS4)
    # points found in native thermal px; after upscaling by `scale` the
    # homography must be conjugated by the resize: H @ diag(1/s, 1/s, 1)
    H_big = H @ np.diag([1.0 / scale, 1.0 / scale, 1.0])
    warped = cv2.warpPerspective(t_big, H_big, (v_img.shape[1], v_img.shape[0]))

    tn = cv2.normalize(t_img, None, 0, 255, cv2.NORM_MINMAX).astype(np.uint8)
    tc = cv2.applyColorMap(cv2.resize(tn, (t_big.shape[1], t_big.shape[0])),
                           cv2.COLORMAP_INFERNO)
    tw = cv2.warpPerspective(tc, H_big, (v_img.shape[1], v_img.shape[0]))
    wm = cv2.warpPerspective(np.full(tw.shape[:2], 255, np.uint8), H_big,
                             (v_img.shape[1], v_img.shape[0]))
    blend = v_img.copy()
    blend[wm > 0] = cv2.addWeighted(v_img, 0.5, tw, 0.5, 0)[wm > 0]

    # draw inlier correspondences for eyeballing
    dbg = v_img.copy()
    for i, m in enumerate(good):
        if mask[i]:
            p2 = np.array(dst[i][0])           # full-res visible px
            p1 = np.array(k1[m.queryIdx].pt)
            p1w = (H @ p1)                     # projected thermal keypoint
            p1w = p1w[:2] / p1w[2]
            cv2.line(dbg, tuple(p1w.astype(int)), tuple(p2.astype(int)),
                     (0, 255, 0), 2)
    cv2.imwrite(out + "_warp.png", warped)
    cv2.imwrite(out + "_overlay.png", blend)
    cv2.imwrite(out + "_corr.png", dbg)
    print("wrote", out + "_warp/_overlay/_corr.png")


if __name__ == "__main__":
    main()
