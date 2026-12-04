#!/usr/bin/env python3
"""AC での確認走行（hiroshima/autodrive/run_ac.py）用の計画を作る。

大会と同じく、ピットレーンのスタート位置から出て、ピットレーンを走って本コースへ合流し、
規定周回のゴールまで走る。経路は周回の繰り返しではなく、スタートからゴール（とその先の 200 m）までの一続きの線にする
（自動運転ツールはそのまま使える）。

加速・停止は EMC Logger と同じ合図（hurosiki/params.json の設定）に従う。視点・操舵の設定は広島コースの計画と同じ。

使い方: python3 make_drive_plan.py [--laps 8] [--car emc_hurosiki] [--out ../build/drive_plan.json]
走らせる: python3 ../../hiroshima/autodrive/run_ac.py ../build/drive_plan.json <出力フォルダ>
"""
import argparse
import bisect
import json
import math
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, os.path.join(REPO, "hurosiki", "tools"))
import make_strategy  # noqa: E402
from emc_common import load_params, variants  # noqa: E402
import build_layout as B  # noqa: E402

KEEP = ("wheelbase", "max_wheel_deg", "limiter", "consumption", "look_min", "look_t", "steer_gain", "steer_rate",
        "wait_s", "coast_after_s", "quit_after_s", "log_dt", "eye", "eye_pitch", "fov")
MERGE_GAP_M = 0.6      # ピットレーンと AI ラインの間がこれより狭くなったら合流とみなす
BLEND_M = 40.0         # 合流してから AI ラインへ移りきるまで
TAIL_M = 200.0         # ゴールの先（ゴール後の惰行用）


def pit_offsets(track, line):
    """スタート位置からピットレーンを進んだときの、AI ライン上の位置 s と、AI ラインからの横位置（左が正）の表。"""
    pit = B.pit_line(track)
    k = B.pit_station(pit, line, track["positions"]["start_m"], B.old_line(track))
    rows = []
    while k < pit.length:
        x, _, z, _, _ = pit.at(k)
        s = line.project(x, z)
        q = line.at(s)
        lx, lz = B.left_of(*line.heading(s))
        d = (x - q[0]) * lx + (z - q[2]) * lz
        if rows and s < rows[-1][0] - 1.0:
            s += line.length        # 周回をまたいだ
        rows.append((s, d))
        if abs(d) < MERGE_GAP_M:
            return rows
        k += 0.5
    sys.exit("ピットレーンが AI ラインに合流しません")


def race_path(track, line, laps):
    """スタート（ピットレーン）から、規定周回のゴールの TAIL_M 先までの点の列と、ゴールの点の番号。"""
    start = float(track["positions"]["start_m"])
    rows = pit_offsets(track, line)
    ss, ds = [r[0] for r in rows], [r[1] for r in rows]
    merge = ss[-1]
    race_m = laps * line.length - track["positions"]["gap_m"]
    pts, goal_idx = [], None
    for i in range(int(race_m + TAIL_M) + 1):
        s = start + i
        if s <= merge:
            j = min(max(bisect.bisect(ss, s), 1), len(ss) - 1)
            f = (s - ss[j - 1]) / ((ss[j] - ss[j - 1]) or 1.0)
            d = ds[j - 1] * (1 - f) + ds[j] * f
        elif s < merge + BLEND_M:
            u = (s - merge) / BLEND_M
            d = ds[-1] * (1 - u * u * (3 - 2 * u))
        else:
            d = 0.0
        x, y, z, _, _ = line.at(s)
        lx, lz = B.left_of(*line.heading(s))
        pts.append((x + lx * d, y, z + lz * d))
        if goal_idx is None and i >= race_m:
            goal_idx = i
    return pts, goal_idx, merge - start


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--laps", type=int, default=None, help="周回数（既定は大会の周回数）")
    ap.add_argument("--car", default="emc_hurosiki")
    ap.add_argument("--out", default=os.path.join(B.ROOT, "build", "drive_plan.json"))
    a = ap.parse_args()
    track = B.load_params()
    p = load_params()
    cfg = next(t for t in p["strategy"]["tracks"] if t["track"] == track["track_id"])
    var = next(v for v in variants(p) if v["car_id"] == a.car)
    strategy, _, _ = make_strategy.make(p, cfg, var)
    pts, side = B.read_ai(os.path.join(B.AC_DIR, "content", "tracks", track["track_id"], "ai", "fast_lane.ai"))
    line = B.Line(pts, [s[0] for s in side], [s[1] for s in side])
    laps = a.laps or track["event"]["laps"]
    path, goal, pit_m = race_path(track, line, laps)
    cum = [0.0]
    for q, r in zip(path, path[1:]):
        cum.append(cum[-1] + math.hypot(r[0] - q[0], r[2] - q[2]))
    cum.append(cum[-1] + 1.0)        # 最後の点の先（使わないが、配列の長さを点の数 + 1 にそろえる）
    base = json.load(open(os.path.join(REPO, "hiroshima", "autodrive", "data", "plan.json")))
    plan = {k: base[k] for k in KEEP}
    plan.update({
        "track": track["track_id"], "car": a.car, "mode": "strategy", "strategy": strategy,
        "n": len(path), "x": [round(q[0], 4) for q in path], "z": [round(q[2], 4) for q in path],
        "y": [round(q[1], 4) for q in path], "cum": [round(c, 4) for c in cum],
        "start_station": 0, "race_stations": goal, "laps": laps,
        "max_time": strategy["time_limit_s"] * laps / track["event"]["laps"] + 300,
    })
    os.makedirs(os.path.dirname(a.out), exist_ok=True)
    with open(a.out, "w", encoding="utf-8") as f:
        json.dump(plan, f, ensure_ascii=False)
    print("計画を書き出しました: %s（%d 周、%d m、ピットレーン %.0f m、合図 %s/%s km/h）" % (
        a.out, laps, goal, pit_m, strategy["on_kmh"], strategy["off_kmh"]))


if __name__ == "__main__":
    main()
