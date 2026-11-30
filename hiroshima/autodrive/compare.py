#!/usr/bin/env python3
"""AC の実走の結果を集計し、計画・比較走行（現行の合図）と並べる。出力: data/result.json と画面"""
import csv
import json
import os

import numpy as np

import fit_ac
import model
from optimize_line import MARGIN, bounds
from plan_common import HERE, course, load_params

FSTART, LIMIT, OFFICIAL_M = 0.05, 2665.872, 18513.0      # 制限時間・走行距離は大会のラップチャートの値


def stats(name):
    d = os.path.join(HERE, "runs", name)
    if not os.path.exists(os.path.join(d, "result.json")):
        return None
    r = json.load(open(os.path.join(d, "result.json")))
    plan = json.load(open(os.path.join(d, "plan.json")))
    c = course()
    off = np.array(plan.get("offset") or c.offset)
    tr = model.Track(c, off)
    L = fit_ac.load(d)
    i = np.floor(tr.s0 + L["station"]).astype(int) % tr.n
    half = load_params()["spec"]["width"] / 2
    # 内側の白線（折り返しは平坦車線の左端、直線は M 線）と、車線の右の線・折り返しの区分線を分けて調べる。
    # 区分線は、平坦車線へ移る出入り口では必ずまたぐので、余裕を求めない（optimize_line.bounds と同じ扱い）
    lo, hi_plan = bounds(c)
    clear = half + MARGIN
    inner, outer = lo - clear, np.where(hi_plan > 0, hi_plan + clear, 0.0)
    car = off[i] + L["lateral"]
    m_in, m_out = car - half - inner[i], outer[i] - car - half
    ok = L["t"] > 10                              # 発進位置からルートへ移る最初の 10 秒は除く
    turn = tr.turn[i]
    entry = np.where(turn[1:] & ~turn[:-1])[0] + 1
    out = {"finished": r["finished"], "time_s": round(r["time"], 2), "fuel_ml": round(r["fuel_ml"], 4), "starts": r["starts"],
           "fuel_with_start_cost_ml": round(r["fuel_ml"] + r["starts"] * FSTART, 4), "dist_m": round(r["dist"], 1),
           "km_per_l": round(r["dist"] / r["fuel_ml"], 1), "km_per_l_with_start_cost": round(r["dist"] / (r["fuel_ml"] + r["starts"] * FSTART), 1),
           "average_kmh_official": round(OFFICIAL_M / r["time"] * 3.6, 3), "km_per_l_official": round(OFFICIAL_M / r["fuel_ml"], 1),
           "km_per_l_official_with_start_cost": round(OFFICIAL_M / (r["fuel_ml"] + r["starts"] * FSTART), 1), "margin_to_limit_s": round(LIMIT - r["time"], 2), "turn_entry_max_kmh": round(float(L["kmh"][entry].max()), 2),
           "turn_max_kmh": round(float(L["kmh"][turn].max()), 2), "v_max_kmh": round(float(L["kmh"].max()), 2),
           "lateral_max_m": round(float(np.abs(L["lateral"][L["t"] > 10]).max()), 3), "inner_line_margin_min_m": round(float(m_in[ok].min()), 3),
           "outer_line_margin_min_m": round(float(m_out[ok].min()), 3),
           "inner_line_crossed_s": round(float(np.gradient(L["t"])[(m_in < 0) & ok].sum()), 2),
           "outer_line_crossed_s": round(float(np.gradient(L["t"])[(m_out < 0) & ok].sum()), 2)}
    if "predicted" in plan:
        out["predicted"] = plan["predicted"]
    return out


def main():
    res = {n: stats(n) for n in ("main", "baseline")}
    for n, label in (("main", "最適化（本番）"), ("baseline", "現行の合図（比較走行）")):
        s = res[n]
        if not s:
            print(label, "記録なし")
            continue
        print("■ %s" % label)
        for k, v in s.items():
            print("   %-26s %s" % (k, v))
    if res["main"] and res["baseline"]:
        a, b = res["main"], res["baseline"]
        print("燃料の差: %+.2f%%（始動コスト込み %+.2f%%）" % ((a["fuel_ml"] / b["fuel_ml"] - 1) * 100, (a["fuel_with_start_cost_ml"] / b["fuel_with_start_cost_ml"] - 1) * 100))
    json.dump(res, open(os.path.join(HERE, "data", "result.json"), "w"), ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
