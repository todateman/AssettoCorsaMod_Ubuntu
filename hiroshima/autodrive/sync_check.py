#!/usr/bin/env python3
"""録画と記録の時刻のずれを測る。ゴールの青いラインが近づく動き（画面の行）を、記録上の位置から計算した行と比べる。

目の高さ・見下ろし角も未知数として同時に求める（サスペンションの沈みなどの影響を除く）。
使い方: sync_check.py runs/<名前> [何回目の通過か（既定 1）]
"""
import csv
import json
import math
import os
import re
import subprocess
import sys

import numpy as np

from plan_common import course
import cockpit_frame


def video_start(d):
    """録画の最初のコマの実時刻（ffmpeg の x11grab が記録した値）。"""
    text = open(os.path.join(d, "ffmpeg.log"), errors="replace").read()
    return float(re.search(r"x11grab.*?start: ([\d.]+)", text, re.S).group(1))


def measure(d, nth=1):
    from scipy.optimize import least_squares
    p = json.load(open(os.path.join(d, "plan.json")))
    c = course()
    edge = c.station(c.p["positions"]["goal_s"])          # ラインの手前の端の断面
    goal = nth * p["n"] - p["start_station"] + (edge if edge < p["n"] / 2 else edge - p["n"])
    r = list(csv.DictReader(open(os.path.join(d, "driver.csv"))))
    st, w = np.array([float(x["station"]) for x in r]), np.array([float(x["wall"]) for x in r])
    ds = p["cum"][1] - p["cum"][0]
    v0 = video_start(d)
    a = float(np.interp(goal - 9, st, w) - v0)
    n = int((np.interp(goal - 0.6, st, w) - v0 - a) * 60)
    W, H = 100, 1080                                      # 前輪の間の中央の列
    raw = subprocess.run(["ffmpeg", "-v", "error", "-ss", "%.4f" % a, "-i", os.path.join(d, "raw.mkv"), "-vf",
                          "fps=60:start_time=0,crop=%d:%d:%d:0" % (W, H, 960 - W // 2 - 40), "-frames:v", str(n),
                          "-pix_fmt", "rgb24", "-f", "rawvideo", "-"], capture_output=True).stdout
    f = np.frombuffer(raw, np.uint8).reshape(-1, H, W, 3).astype(float)
    blue = (f[..., 2] - f[..., 0]).mean(2)
    T, Y = [], []
    for k in range(len(f)):
        rows = np.where(blue[k, 540:] > 60)[0]            # 地平線より下の青
        if len(rows) >= 2 and rows[-1] < 530:
            T.append(a + k / 60.0)
            Y.append(540 + rows[-1] + 1)                  # ラインの手前側の縁（下端）の行
    T, Y = np.array(T), np.array(Y, float)
    foc = 540 / math.tan(math.radians(cockpit_frame.FOV) / 2)

    def row(q, dt):
        D = (goal - np.interp(T + dt + v0, w, st)) * ds - cockpit_frame.EYE[2]
        return 540 + foc * np.tan(np.arctan2(q[0], np.maximum(D, 0.05)) - q[1])

    # 記録は約 8 ms 間隔なので、ずれは微分せずに総当たりで探す。目の高さと見下ろし角はそのつど求める
    table = []
    for dt in np.arange(-0.120, 0.1201, 0.002):
        s = least_squares(lambda q: row(q, dt) - Y, [0.30, 0.05], x_scale=[0.1, 0.01])
        table.append((math.sqrt(2 * s.cost / len(Y)), dt, s.x))
    rms, dt, q = min(table, key=lambda x: x[0])
    good = [x[1] for x in table if x[0] < rms * 1.3 + 0.1]
    print("通過 %d 回目: %d コマ、行の残差 %.2f px、目の高さ %.3f m、見下ろし %.2f 度、ずれ %+.0f ms（%+.1f コマ、同程度に合う範囲 %+.0f〜%+.0f ms）" % (
        nth, len(T), rms, q[0], math.degrees(q[1]), dt * 1000, dt * 60, min(good) * 1000, max(good) * 1000))
    return dt          # 映像の時刻にこれを足すと、記録の時刻になる


if __name__ == "__main__":
    measure(sys.argv[1], int(sys.argv[2]) if len(sys.argv) > 2 else 1)
