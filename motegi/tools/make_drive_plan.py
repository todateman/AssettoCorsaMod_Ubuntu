#!/usr/bin/env python3
"""AC での確認走行（hiroshima/autodrive/run_ac.py）用の計画を作る。

ルートはこのコースの AI ライン、加速・停止は EMC Logger と同じ合図（hurosiki/params.json の設定）に従う。
視点・操舵の設定は広島コースの計画（hiroshima/autodrive/data/plan.json）と同じ。

使い方: python3 make_drive_plan.py [--laps 10] [--car emc_hurosiki] [--out ../build/drive_plan.json]
走らせる: python3 ../../hiroshima/autodrive/run_ac.py ../build/drive_plan.json <出力フォルダ>
"""
import argparse
import json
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
    pts, _ = B.read_ai(os.path.join(B.AC_DIR, "content", "tracks", track["track_id"], "ai", "fast_lane.ai"))
    line = B.Line(pts, [0.0] * len(pts), [0.0] * len(pts))
    laps = a.laps or track["event"]["laps"]
    start = int(round(track["positions"]["start_m"] / line.length * line.n))
    base = json.load(open(os.path.join(REPO, "hiroshima", "autodrive", "data", "plan.json")))
    plan = {k: base[k] for k in KEEP}
    plan.update({
        "track": track["track_id"], "car": a.car, "mode": "strategy", "strategy": strategy,
        "n": line.n, "x": [round(q[0], 4) for q in line.pts], "z": [round(q[2], 4) for q in line.pts],
        "y": [round(q[1], 4) for q in line.pts], "cum": [round(c, 4) for c in line.cum],
        "start_station": start,
        # ゴール（0 m）はスタートの手前なので、最後の周はその分だけ短い
        "race_stations": laps * line.n - start, "laps": laps,
        "max_time": strategy["time_limit_s"] * laps / track["event"]["laps"] + 300,
    })
    os.makedirs(os.path.dirname(a.out), exist_ok=True)
    with open(a.out, "w", encoding="utf-8") as f:
        json.dump(plan, f, ensure_ascii=False)
    print("計画を書き出しました: %s（%d 周、%d m、合図 %d/%d km/h）" % (
        a.out, laps, plan["race_stations"], strategy["on_kmh"], strategy["off_kmh"]))


if __name__ == "__main__":
    main()
