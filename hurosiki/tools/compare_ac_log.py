#!/usr/bin/env python3
"""AC 内ロガー（emc_logger）の CSV を実走ログの同定値と比較し、合わせ込み倍率を提案する。

比較する項目:
  - 惰行時の減速度（転がり抵抗・空気抵抗）
  - 加速時の駆動力（エンジントルク）
  - 仕事あたりの燃料と、走行全体の燃費

AC のコース標高はロガーが記録した車両の高さ（y）を使うので、勾配の影響は取り除かれる。

使い方: python3 compare_ac_log.py [emc_logger の CSV]   （省略時は最新のログ）
"""
import csv
import glob
import math
import os
import statistics as st
import sys

from emc_common import (G, find_variant, interp, load_params, resistance,
                        synced_rpm, torque_points, variants)

AC_LOG_GLOB = os.path.expanduser(
    "~/.local/share/Steam/steamapps/common/assettocorsa/apps/python/emc_logger/logs/*.csv")
COAST_WINDOW_S = 10.0
ACCEL_WINDOW_S = 1.0
MIN_SPEED = 8 / 3.6  # これ未満の低速は比較に使わない


def load_ac_log(path):
    with open(path, encoding="utf-8", newline="") as f:
        rows = list(csv.DictReader(f))
    cols = {k: [float(r[k]) for r in rows] for k in rows[0]}
    cols["v"] = [x / 3.6 for x in cols["speed_kmh"]]
    cols["n"] = len(rows)
    return cols


def runs(flags):
    out, i, n = [], 0, len(flags)
    while i < n:
        if flags[i]:
            j = i
            while j + 1 < n and flags[j + 1]:
                j += 1
            out.append((i, j))
            i = j + 1
        else:
            i += 1
    return out


def windows(log, a, b, span):
    """区間 [a, b] を span 秒ごとの窓 (i, j) に切る。"""
    out, i = [], a
    while i < b:
        j = i
        while j < b and log["time_s"][j] - log["time_s"][i] < span:
            j += 1
        if log["time_s"][j] - log["time_s"][i] < span * 0.9:
            break
        out.append((i, j))
        i = j
    return out


def integrals(log, i, j):
    """窓内の走行距離と ∫v^2 ds。"""
    s = v2 = 0.0
    for k in range(i, j):
        dt = log["time_s"][k + 1] - log["time_s"][k]
        vm = (log["v"][k] + log["v"][k + 1]) / 2
        s += vm * dt
        v2 += vm ** 3 * dt
    return s, v2


def main():
    if len(sys.argv) > 1:
        path = sys.argv[1]
    else:
        found = sorted(glob.glob(AC_LOG_GLOB), key=os.path.getmtime)
        if not found:
            sys.exit("AC のログが見つかりません: %s" % AC_LOG_GLOB)
        path = found[-1]
    params = load_params()
    idn, spec, assumed, tune = params["identified"], params["spec"], params["assumed"], params["ac_tuning"]
    log = load_ac_log(path)
    n = log["n"]
    print("AC ログ: %s (%d 行, %.0f 秒)" % (path, n, log["time_s"][-1]))

    # 比較相手は、ログのファイル名に含まれる車両（バリエーション）の狙いの走行抵抗
    car_id = next((v["car_id"] for v in sorted(variants(params), key=lambda v: -len(v["car_id"]))
                   if v["car_id"] in os.path.basename(path)), params["car_id"])
    target_c0, target_k = resistance(params, find_variant(params, car_id)["resistance"])
    print("比較対象の車両: %s" % car_id)
    suggest = {}

    # ---------------------------------------------------------------- 惰行
    coast = [log["gas"][i] < 0.02 and log["brake"][i] < 0.02 and log["v"][i] > MIN_SPEED for i in range(n)]
    samples = []
    for a, b in runs(coast):
        # アクセルを離した直後の1秒は除く
        a = next((k for k in range(a, b + 1) if log["time_s"][k] - log["time_s"][a] >= 1.0), b)
        for i, j in windows(log, a, b, COAST_WINDOW_S):
            s, v2 = integrals(log, i, j)
            de = (log["v"][j] ** 2 - log["v"][i] ** 2) / 2 + G * (log["y"][j] - log["y"][i])
            samples.append((s, v2, de))
    ac_c0, ac_k = target_c0, target_k
    if len(samples) >= 6:
        a_ = sum(s * s for s, _, _ in samples)
        b_ = sum(s * v2 for s, v2, _ in samples)
        c_ = sum(v2 * v2 for _, v2, _ in samples)
        p_ = sum(s * de for s, _, de in samples)
        q_ = sum(v2 * de for _, v2, de in samples)
        det = a_ * c_ - b_ * b_
        ac_c0, ac_k = -(p_ * c_ - q_ * b_) / det, -(a_ * q_ - b_ * p_) / det
        print("惰行（%d 窓）: 減速度 = c0 + k*v^2" % len(samples))
        print("              c0 [m/s2]    k [1/m]")
        print("  実走同定    %.5f      %.6f" % (target_c0, target_k))
        print("  AC          %.5f      %.6f" % (ac_c0, ac_k))
        print("  速度別の減速度 [m/s2]:  実走 / AC")
        for kmh in (15, 20, 25, 30, 35):
            v = kmh / 3.6
            t_, a_c = target_c0 + target_k * v * v, ac_c0 + ac_k * v * v
            print("    %2d km/h   %.4f / %.4f  (%+.0f%%)" % (kmh, t_, a_c, (a_c / t_ - 1) * 100))
        if ac_c0 > 0 and ac_k > 0:
            suggest["rolling_resistance_scale"] = tune["rolling_resistance_scale"] * target_c0 / ac_c0
            suggest["cda_scale"] = tune["cda_scale"] * target_k / ac_k
        else:
            print("  ※ 係数が負になりました。速度域の広い惰行（例 33→15km/h）を数回含めてください")
    else:
        print("惰行データが不足しています（アクセル・ブレーキを離した10秒以上の区間が6個以上必要）")

    # ---------------------------------------------------------------- 加速
    radius, gear = idn["tyre_radius"], spec["gear_ratio"]
    m_eff_ratio = assumed["rotating_mass_factor"]
    curve = torque_points(params)
    rpms = [p[0] for p in curve]
    tqs = [p[1] for p in curve]
    drive = [log["gas"][i] > 0.9 and log["v"][i] > MIN_SPEED for i in range(n)]
    ratios = []
    work_sum = fuel_sum = 0.0
    for a, b in runs(drive):
        if log["time_s"][b] - log["time_s"][a] < 2:
            continue
        for i, j in windows(log, a, b, ACCEL_WINDOW_S):
            dt = log["time_s"][j] - log["time_s"][i]
            vm = (log["v"][i] + log["v"][j]) / 2
            s, _ = integrals(log, i, j)
            slope = (log["y"][j] - log["y"][i]) / s if s > 0.5 else 0.0
            # 質量あたり駆動力（AC 側で測った抵抗を足し戻す）
            f_ac = (log["v"][j] - log["v"][i]) / dt + ac_c0 + ac_k * vm * vm + G * slope
            rpm = synced_rpm(vm, radius, gear)
            if rpms[0] <= rpm <= rpms[-1]:
                f_target = interp(rpms, tqs, rpm) * gear / radius / (idn["total_mass"] * m_eff_ratio)
                ratios.append(f_ac / f_target)
        s, v2 = integrals(log, a, b)
        work_sum += ((log["v"][b] ** 2 - log["v"][a] ** 2) / 2 * m_eff_ratio
                     + G * (log["y"][b] - log["y"][a]) + ac_c0 * s + ac_k * v2)
        fuel_sum += log["fuel_ml"][b] - log["fuel_ml"][a]
    if len(ratios) >= 5:
        r = st.median(ratios)
        print("加速（%d 窓）: 駆動力 AC/実走 = %.2f" % (len(ratios), r))
        suggest["torque_scale"] = tune["torque_scale"] / r
    else:
        print("加速データが不足しています（全開で %d〜%d km/h を通過する加速が必要）" % (
            rpms[0] / gear * 2 * math.pi / 60 * radius * 3.6, rpms[-1] / gear * 2 * math.pi / 60 * radius * 3.6))

    # ---------------------------------------------------------------- 燃料
    if work_sum > 0 and fuel_sum > 0:
        ac_fpw = fuel_sum / work_sum
        print("仕事あたり燃料 [ml/(J/kg)]: 実走 %.5f / AC %.5f (%+.0f%%)" % (
            idn["fuel_ml_per_jkg"], ac_fpw, (ac_fpw / idn["fuel_ml_per_jkg"] - 1) * 100))
        # トルクを変えると同じ仕事に要する時間も変わるので、トルク補正後の値で燃料係数を決める
        torque_change = suggest.get("torque_scale", tune["torque_scale"]) / tune["torque_scale"]
        suggest["consumption_scale"] = tune["consumption_scale"] * idn["fuel_ml_per_jkg"] / ac_fpw * torque_change
    dist, fuel = log["dist_m"][-1], log["fuel_ml"][-1]
    if fuel > 0:
        print("走行全体: %.0f m / %.2f ml → %.0f km/L（実走 %.0f km/L）" % (dist, fuel, dist / fuel, idn["km_per_liter"]))

    if suggest:
        print("params.json の ac_tuning の提案値（現在値 → 提案値）:")
        for key in ("rolling_resistance_scale", "cda_scale", "torque_scale", "consumption_scale"):
            if key in suggest:
                print('  "%s": %.3f → %.3f' % (key, tune[key], suggest[key]))
        print("値を書き換えたら build_car.py と install.sh を実行し、もう一度走って確認してください")


if __name__ == "__main__":
    main()
