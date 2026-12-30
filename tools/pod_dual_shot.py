#!/usr/bin/env python3
"""Grab one frame from each pod camera and write a rough overlay.

Runs on the pod Pi. Visible = CSI imx708 via picamera2, thermal = USB UVC
(/dev/video2, YUYV 256x192). Outputs into OUT_DIR:
  vis.png  th.png  side.png  blend.png

The blend is a naive full-frame resize of the thermal onto the visible —
just to see the field overlap before any calibration is fitted.
"""
import os
import sys
import time

import cv2
import numpy as np

VIS_SIZE = (2304, 1296)   # binned still from the imx708 (16:9)
TH_DEV = "/dev/video2"
TH_SIZE = (256, 192)      # thermal native
OUT_DIR = sys.argv[1] if len(sys.argv) > 1 else "/tmp/dualshot"


def grab_thermal():
    cap = cv2.VideoCapture(TH_DEV, cv2.CAP_V4L2)
    cap.set(cv2.CAP_PROP_FRAME_WIDTH, TH_SIZE[0])
    cap.set(cv2.CAP_PROP_FRAME_HEIGHT, TH_SIZE[1])
    for _ in range(5):          # let the core emit settled frames
        cap.read()
    ok, frame = cap.read()
    cap.release()
    if not ok:
        raise RuntimeError("thermal grab failed on " + TH_DEV)
    if frame.ndim == 3:
        frame = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    return frame


def grab_visible():
    from picamera2 import Picamera2
    pic = Picamera2()
    pic.configure(pic.create_still_configuration(
        main={"size": VIS_SIZE, "format": "RGB888"}))
    pic.start()
    time.sleep(1.0)             # AGC/AWB settle
    req = pic.capture_request()
    img = req.make_array("main")                # libcamera RGB888 is BGR in memory for OpenCV
    req.release()
    pic.stop()
    pic.close()
    return img


def main():
    os.makedirs(OUT_DIR, exist_ok=True)
    th = grab_thermal()
    vis = grab_visible()

    # naive overlay: stretch thermal onto the visible frame
    th_big = cv2.resize(th, VIS_SIZE, interpolation=cv2.INTER_LINEAR)
    th_n = cv2.normalize(th, None, 0, 255, cv2.NORM_MINMAX).astype(np.uint8)
    th_c = cv2.applyColorMap(th_n, cv2.COLORMAP_INFERNO)
    th_c = cv2.resize(th_c, VIS_SIZE, interpolation=cv2.INTER_LINEAR)
    blend = cv2.addWeighted(vis, 0.55, th_c, 0.45, 0)

    side = cv2.hconcat([vis,
                        cv2.resize(th_c, (VIS_SIZE[0] * TH_SIZE[0] // TH_SIZE[1] // 2,
                                          VIS_SIZE[1]))])
    cv2.imwrite(os.path.join(OUT_DIR, "vis.png"), vis)
    cv2.imwrite(os.path.join(OUT_DIR, "th.png"), th)
    cv2.imwrite(os.path.join(OUT_DIR, "blend.png"), blend)
    cv2.imwrite(os.path.join(OUT_DIR, "side.png"), side)
    print("vis", vis.shape, "th", th.shape, "->", OUT_DIR)


if __name__ == "__main__":
    main()
