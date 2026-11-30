#!/usr/bin/env python3
"""走行パターンの最適化。data/line.json（ルート）と data/ac_fit.json（AC の実測）から、8 周の加速・惰行を決める。

出力（data/）: plan.json（自動運転用）、pattern_ac.csv / pattern_real.csv（加速の一覧）、route.csv / route.kml（ルート）
"""
import csv
import json
import math
import os

import numpy as np

from plan_common import HERE, LAPS, base_plan, course, cues_of, load_params, save  # 検索パスを通すので最初に読み込む
import make_strategy
import model
from emc_common import variants

# 大会のラップチャート（lap_chart.xls）の値
OFFICIAL = {"laps": 8, "distance_m": 18513.0, "limit_s": 2665.872, "min_average_kmh": 25.0, "lap_m": 2337.0, "gap_m": 183.0}
TARGET_S = 2648.0        # 目標 44:08（制限 44:25.87 に対して余裕 約 18 秒）
FSTART = 0.05            # 始動 1 回のコスト [ml 相当]（もてぎの実走ログから推定。精度は低い）
DATA = os.path.join(HERE, "data")


def polish(p, on, off, lam, fstart):
    """加速の開始・終了位置を少しずつ動かして、燃料 ＋ λ×時間 をさらに下げる（DP の 1 m の刻みの粗さを除く）。"""
    tr = p.tr
    idx = (tr.s0 + p.start + np.arange(p.N + 1)) % tr.n
    turn = tr.turn[idx]

    def cost(on, off):
        r = p.run(on, off, 2)
        over = np.maximum(r[3][turn] * 3.6 - model.TURN_CAP_KMH, 0).sum()
        bad = (r[5][turn] > 0)[60:].sum()
        return r[1] + lam * r[0] + 0.05 * over + 0.01 * bad

    on, off = np.array(on, float), np.array(off, float)
    best = cost(on, off)
    step = 4.0
    while step > 0.2:
        improved = False
        for k in range(len(on)):
            for arr, dirs in ((on, (1, -1)), (off, (1, -1))):
                if arr is on and k == 0:
                    continue
                for s in dirs:
                    arr[k] += s * step
                    v = cost(on, off)
                    if v < best - 1e-7:
                        best, improved = v, True
                        break
                    arr[k] -= s * step
        if not improved:
            step /= 2
    return on, off


def solve(tr, car, target, fstart=FSTART):
    p = model.Problem(tr, car)
    lam, r = p.solve(target - p.launch_time, fstart)
    b = model.bursts_of(r[5])
    # 仕上げのあとの時間が目標に合うように λ を微調整する
    lo, hi, best = lam * 0.97, lam * 1.06, None
    for _ in range(7):
        m = (lo + hi) / 2
        on, off = polish(p, [x for x, _ in b], [y for _, y in b], m, fstart)
        q = p.run(on, off, 8)
        if q[0] + p.launch_time <= target:
            hi, best = m, (on, off, q, m)
        else:
            lo = m
    return p, best


def rows_of(p, on, off, q):
    tr, out = p.tr, []
    cum = np.concatenate([[0], np.cumsum(tr.ds)])
    for k, (a, b) in enumerate(zip(on, off)):
        f = lambda arr, x: float(np.interp(x, np.arange(p.N + 1), arr))
        sa, sb = a + p.start, b + p.start
        lap = int((tr.s0 + sa) // tr.n) + 1
        pos = float(np.interp((tr.s0 + sa) % tr.n, np.arange(tr.n + 1), cum))
        pos2 = float(np.interp((tr.s0 + sb) % tr.n, np.arange(tr.n + 1), cum))
        out.append({"no": k + 1, "lap": lap, "on_m": round(pos, 1), "off_m": round(pos2, 1), "on_station": round(sa, 2), "off_station": round(sb, 2),
                    "v_on_kmh": round(f(q[3], a) * 3.6, 2), "v_off_kmh": round(f(q[3], b) * 3.6, 2),
                    "t_on_s": round(f(q[4], a) + (p.launch_time if k else 0), 1), "t_off_s": round(f(q[4], b) + p.launch_time, 1),
                    "fuel_ml": round(f(q[6], b) - f(q[6], a) + (p.launch_fuel if k == 0 else 0), 4)})
    return out


def report(label, p, on, off, q):
    fuel = q[1] + p.launch_fuel
    n = len(on)
    dist = p.N * p.tr.ds.sum() / p.tr.n
    v = q[3] * 3.6
    turn = p.tr.turn[(p.tr.s0 + p.start + np.arange(p.N + 1)) % p.tr.n]
    print("%s: 時間 %d:%04.1f 燃料 %.3f ml（始動コスト込み %.3f）始動 %d  距離 %.0f m  %.0f km/L（込み %.0f）速度 %.1f〜%.1f 折り返し最高 %.2f ゴール %.1f km/h" % (
        label, (q[0] + p.launch_time) // 60, (q[0] + p.launch_time) % 60, fuel, fuel + n * FSTART, n, dist, dist / fuel,
        dist / (fuel + n * FSTART), v[300:-900].min(), v.max(), v[turn].max(), v[-1]))


def write_csv(name, rows):
    with open(os.path.join(DATA, name), "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, rows[0].keys())
        w.writeheader()
        w.writerows(rows)


def write_route(c, tr, line, p, q):
    """1 周ぶんのルート。計画速度は 4 周目の値。"""
    cum = np.concatenate([[0], np.cumsum(tr.ds)])
    o = c.p["origin"]
    first = 3 * tr.n - tr.s0 - p.start        # 4 周目のゴールライン通過（発進からの断面数）
    rows = []
    for i in range(tr.n):
        e, n = c.at(i, line[i])
        k = first + i
        rows.append({"dist_m": round(cum[i], 2), "x": round(e, 3), "y": round(tr.h[i], 3), "z": round(-n, 3),
                     "lat": round(o["lat"] + n / o["m_per_deg_lat"], 7), "lon": round(o["lon"] + e / o["m_per_deg_lon"], 7),
                     "elevation_m": round(o["base_elevation"] + tr.h[i], 3), "offset_m": round(line[i], 3),
                     "from_ai_line_m": round(line[i] - c.offset[i], 3), "curvature_1pm": round(tr.kappa[i], 5),
                     "bank": round(tr.bank[i], 4), "turn": int(tr.turn[i]),
                     "lap4_speed_kmh": round(float(q[3][k]) * 3.6, 2), "lap4_engine": int(q[5][k])})
    write_csv("route.csv", rows)
    pts = " ".join("%.7f,%.7f,0" % (r["lon"], r["lat"]) for r in rows + rows[:1])
    with open(os.path.join(DATA, "route.kml"), "w", encoding="utf-8") as f:
        f.write('<?xml version="1.0" encoding="UTF-8"?>\n<kml xmlns="http://www.opengis.net/kml/2.2"><Document><name>emc_hiroshima 最適ルート</name>'
                '<Placemark><name>1 周</name><LineString><coordinates>%s</coordinates></LineString></Placemark></Document></kml>\n' % pts)


def write_strategy(c, rows):
    """EMC Logger の合図が最適パターンと一致する走行支援の設定（既存の形式のまま、値だけを変える）。

    加速: 折り返しの出口では加速を始める位置まで「折り返し」の区間を延ばし、ほかは速度 on_kmh で始める。
    停止: off_kmh（4 回の停止速度はほぼ同じなので平均）。
    """
    params = load_params()
    cfg = next(t for t in params["strategy"]["tracks"] if t["track"] == "emc_hiroshima")
    s, _, _ = make_strategy.make(params, cfg, variants(params)[0])
    mid = [r for r in rows if r["lap"] in (3, 4, 5)]
    ai = lambda st: float(np.interp((st + model.START_STATION_IDX(c)) % c.n, np.arange(c.n + 1), c.cum))
    s["off_kmh"] = round(float(np.mean([r["v_off_kmh"] for r in mid])), 1)
    s["on_kmh"] = round(float(np.mean([r["v_on_kmh"] for r in mid if not 400 < r["on_m"] < 700 and not 1500 < r["on_m"] < 1900])), 2)
    for t in s["turns"]:
        on = [ai(r["on_station"]) for r in mid if t["start_m"] < ai(r["on_station"]) < t["end_m"] + 120]
        t["end_m"] = round(float(np.mean(on)), 1)
        t["slow_m"], t["off_kmh"] = t["start_m"], s["off_kmh"]
        t["table"] = [[m, 0.0] for m, _ in t["table"]]          # 手前での先行加速はしない
    s["time_limit_s"] = OFFICIAL["limit_s"]
    json.dump(s, open(os.path.join(DATA, "strategy_emc_logger.json"), "w"), ensure_ascii=False, indent=1)
    print("EMC Logger の設定: 加速 %.2f km/h 停止 %.1f km/h 折り返し %s" % (s["on_kmh"], s["off_kmh"], [(t["start_m"], t["end_m"]) for t in s["turns"]]))


def main():
    c = course()
    line = json.load(open(os.path.join(DATA, "line.json")))["offset"]
    tr = model.Track(c, line)
    fit = model.load_fit()
    p, (on, off, q, lam) = solve(tr, model.Car(), TARGET_S)
    report("AC 用", p, on, off, q)
    rows = rows_of(p, on, off, q)
    write_csv("pattern_ac.csv", rows)
    write_route(c, tr, line, p, q)
    # 参考: 実車の同定値（もてぎ 2026 決勝）での最適パターン。旋回抵抗は AC の値を使う
    pr, (on2, off2, q2, _) = solve(tr, model.Car({"c0": None, "k": None, "kc": fit["kc"], "torque": 1.0}), TARGET_S)
    report("実車の同定値", pr, on2, off2, q2)
    write_csv("pattern_real.csv", rows_of(pr, on2, off2, q2))

    plan = base_plan(c, line)
    plan.update(mode="plan", offset=line, eye=[0.0, 0.21, 0.02], eye_pitch=-0.06, fov=75, lam=lam, target_s=TARGET_S,
                limit_s=OFFICIAL["limit_s"], official=OFFICIAL, predicted={"time": q[0] + p.launch_time, "fuel": q[1] + p.launch_fuel, "starts": len(on)},
                bursts=[{"on": r["on_station"], "off_pos": r["off_station"], "off": r["v_off_kmh"], "t_on": r["t_on_s"],
                         "t_off": r["t_off_s"], "cap": r["v_off_kmh"] + 1.0} for r in rows])
    plan["bursts"][0]["on"] = -10.0         # 発進は最初のフレームから
    # 計画の速度・時刻（オーバーレイ用。1 断面ごと）
    plan["plan_v"] = [round(float(v) * 3.6, 2) for v in q[3]]
    plan["plan_t"] = [round(float(v) + p.launch_time, 2) for v in q[4]]
    plan["plan_f"] = [round(float(v) + p.launch_fuel, 4) for v in q[6]]
    plan["max_time"] = 2900
    save(plan, os.path.join(DATA, "plan.json"))
    write_strategy(c, rows)
    # 比較用: 現行の合図どおりに AI ラインを走る
    params = load_params()
    cfg = next(t for t in params["strategy"]["tracks"] if t["track"] == "emc_hiroshima")
    s, _, _ = make_strategy.make(params, cfg, variants(params)[0])
    b = base_plan(c, c.offset)
    b.update(mode="cues", cues=cues_of(s), eye=plan["eye"], eye_pitch=plan["eye_pitch"], fov=75, max_time=2900)
    save(b, os.path.join(DATA, "plan_baseline.json"))


if __name__ == "__main__":
    main()
