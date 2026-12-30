#!/usr/bin/env python3
"""Record both pod cameras at 30 fps while a hot glue stick is moved around.

Run on the pod Pi:  python3 pod_wand_capture.py [OUT_DIR] [SECONDS]

Calibration wand trick: a hot melt glue stick (~120-150 C) is the hottest
thing in view, so it is trivial to find in the thermal frames; the scene
otherwise stays still. Frames are time-stamped; pairing happens offline.

Instructions for the operator: after the 3-second settle, move the stick
slowly (~2 s to cross the frame) through the shared field — a big X and a
figure-eight. Keep your body as still as you can; you are the background.
"""
import json
import os
import sys
import time

import cv2
import numpy as np
from picamera2 import Picamera2

VIS_SIZE = (2304, 1296)
FPS = 30
TH_DEV = "/dev/video2"


def main():
    out = sys.argv[1] if len(sys.argv) > 1 else "/tmp/wand"
    secs = float(sys.argv[2]) if len(sys.argv) > 2 else 12.0
    os.makedirs(out, exist_ok=True)

    cap = cv2.VideoCapture(TH_DEV, cv2.CAP_V4L2)
    cap.set(cv2.CAP_PROP_FRAME_WIDTH, 256)
    cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 192)
    cap.set(cv2.CAP_PROP_FPS, FPS)

    pic = Picamera2()
    pic.configure(pic.create_video_configuration(
        main={"size": VIS_SIZE, "format": "XRGB8888"},
        controls={"FrameRate": FPS}))
    pic.start()

    stamps = []
    t0 = time.monotonic()
    n = 0
    try:
        while time.monotonic() - t0 < secs:
            ok, th = cap.read()
            tth = time.monotonic() - t0
            img = pic.capture_array("main")[:, :, :3]
            tvis = time.monotonic() - t0
            if ok:
                if th.ndim == 3:
                    th = cv2.cvtColor(th, cv2.COLOR_BGR2GRAY)
                cv2.imwrite("%s/th_%05d.png" % (out, n), th)
                img = cv2.resize(img, None, fx=0.5, fy=0.5)  # saved scale
                cv2.imwrite("%s/vis_%05d.jpg" % (out, n),
                            cv2.cvtColor(img, cv2.COLOR_RGB2BGR),
                            [cv2.IMWRITE_JPEG_QUALITY, 85])
                stamps.append({"i": n, "th_t": tth, "vis_t": tvis})
                n += 1
    finally:
        pic.stop()
        pic.close()
        cap.release()

    with open(os.path.join(out, "timestamps.json"), "w") as f:
        json.dump({"fps": FPS, "frames": stamps}, f)
    print("captured", n, "pairs ->", out)


if __name__ == "__main__":
    main()
