"""自動運転の計画（plan.json）の共通部分。"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
HIRO = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(HIRO, "tools"))
sys.path.insert(0, os.path.join(os.path.dirname(HIRO), "hurosiki", "tools"))
import geometry  # noqa: E402
from emc_common import load_params  # noqa: E402

LAPS = 8
START_STATION = 241      # スタートライン。M 線の断面番号はゴールを 0 とするので、AI ライン距離 241 m の断面を使う


def course():
    return geometry.Course()


def station_of(c, ai_s):
    """AI ラインの距離 [m] → 断面番号。"""
    return min(range(c.n), key=lambda i: abs(c.cum[i] - ai_s))


def base_plan(c, offset, car="emc_hurosiki"):
    """ルート（断面ごとの横位置）から plan.json の共通部分を作る。"""
    p = load_params()
    import math
    pts = [c.at(i, offset[i]) + (c.height(i, offset[i]),) for i in range(c.n)]
    cum = [0.0]
    for i in range(c.n):
        a, b = pts[i], pts[(i + 1) % c.n]
        cum.append(cum[-1] + math.hypot(b[0] - a[0], b[1] - a[1]))
    s0 = station_of(c, 241)
    return {
        "car": car, "n": c.n, "x": [round(q[0], 4) for q in pts], "z": [round(-q[1], 4) for q in pts],
        "y": [round(q[2], 4) for q in pts], "cum": [round(v, 4) for v in cum],
        "start_station": s0, "race_stations": LAPS * c.n - s0, "laps": LAPS,
        "wheelbase": p["spec"]["wheelbase"], "max_wheel_deg": p["assumed"]["max_wheel_angle_deg"],
        "limiter": p["assumed"]["limiter_rpm"], "consumption": p["identified"]["consumption"],
        "look_min": 4.0, "look_t": 0.8, "steer_gain": 1.0, "steer_rate": 3.0,
        "wait_s": 4, "max_time": 3000, "coast_after_s": 4, "quit_after_s": 10, "log_dt": 0.05,
        "eye": [0.0, 0.40, -0.30], "eye_pitch": 0.0, "fov": 56,
        "sync_strip": True, "strip_w": 12, "strip_h": 12,
        "adj_gain": 0.05, "adj_max": 1.0, "off_slack_m": 60,
        "mode": "cues",
    }


def cues_of(strategy):
    return {k: strategy[k] for k in ("lap_m", "on_kmh", "off_kmh", "restart_kmh", "cut_lag_s", "accel_lag_s", "turns")}


def save(plan, path):
    with open(path, "w") as f:
        json.dump(plan, f)
