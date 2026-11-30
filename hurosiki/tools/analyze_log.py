#!/usr/bin/env python3
"""実走ログから車両パラメータを同定し、params.json の identified を更新する。

同定する項目:
  - 1周の長さと標高プロファイル（GNSS標高の周回平均）
  - タイヤ有効半径（クラッチ直結時の rpm と車速の比）
  - 走行抵抗（惰行区間のエネルギー収支。Crr は仮定値で固定し、空気抵抗係数を求める）
  - 駆動トルク（加速区間の力の釣り合い。車速＝直結rpm基準のエンジン軸トルク）
  - 燃料消費係数（AC の CONSUMPTION。全開時の燃料 ÷ 直結rpmの時間積分）

使い方: python3 analyze_log.py [ログCSV]
"""
import math
import statistics as st
import sys

from emc_common import (DEFAULT_LOG, G, Elevation, air_density, lap_position,
                        lap_starts, load_log, load_params, save_params,
                        synced_rpm)

ELEV_BIN_M = 20.0        # 標高プロファイルの区間幅
COAST_WINDOW_S = 15.0    # 惰行のエネルギー収支をとる時間窓
ACCEL_WINDOW_S = 1.5     # 加速度を求める時間窓
DRIVE_GAP_S = 0.5        # 噴射の途切れがこれ未満なら同じ駆動区間とみなす
CLUTCH_IN_RPM = 2300.0   # 始動後、遠心クラッチが駆動力を伝え始めたとみなす回転数
MIN_BIN_SAMPLES = 3      # トルク曲線に採用する車速ビンの最小点数
SPEED_BIN_KMH = 2.0      # トルク同定の車速ビン幅


def find_runs(flags, min_len=1):
    """True が連続する区間 (開始, 終了) の一覧。"""
    runs, i, n = [], 0, len(flags)
    while i < n:
        if flags[i]:
            j = i
            while j + 1 < n and flags[j + 1]:
                j += 1
            if j - i + 1 >= min_len:
                runs.append((i, j))
            i = j + 1
        else:
            i += 1
    return runs


def build_elevation(log, starts, full_laps, lap_length):
    """完走した周回の GNSS 標高を周回内距離で平均し、平滑化したプロファイルを作る。"""
    nb = int(lap_length / ELEV_BIN_M) + 1
    bins = [[] for _ in range(nb)]
    for i in range(log["n"]):
        lap = int(log["lap"][i])
        if lap in full_laps and log["alt"][i] > 1.0:
            s = log["dist"][i] - starts[lap]
            bins[min(int(s / ELEV_BIN_M), nb - 1)].append(log["alt"][i])
    raw = [st.mean(b) if b else float("nan") for b in bins]
    # 空ビンは前後で埋める
    for k in range(nb):
        if math.isnan(raw[k]):
            raw[k] = raw[k - 1]
    spread = st.mean(st.pstdev(b) for b in bins if len(b) > 1)
    smooth = [st.mean(raw[(k + j) % nb] for j in range(-3, 4)) for k in range(nb)]
    base = min(smooth)
    return Elevation(lap_length, ELEV_BIN_M, [h - base for h in smooth]), spread


def coast_windows(log, starts, lap_length, elev, full_laps):
    """惰行区間を時間窓に切り、(走行距離, ∫v^2 ds, 力学的エネルギー変化/質量) を返す。"""
    flags = [log["rpm"][i] == 0 and int(log["lap"][i]) in full_laps for i in range(log["n"])]
    windows = []
    for a, b in find_runs(flags):
        if log["t"][b] - log["t"][a] < 30:
            continue
        i = a
        # 駆動終了直後（クラッチ切れ・回転落ち）の数秒は除く
        while i < b and log["t"][i] - log["t"][a] < 3:
            i += 1
        while i < b:
            j = i
            while j < b and log["t"][j] - log["t"][i] < COAST_WINDOW_S:
                j += 1
            if log["t"][j] - log["t"][i] < COAST_WINDOW_S * 0.9:
                break
            s = v2 = 0.0
            for k in range(i, j):
                dt = log["t"][k + 1] - log["t"][k]
                vm = (log["v"][k] + log["v"][k + 1]) / 2
                s += vm * dt
                v2 += vm ** 3 * dt
            s0 = lap_position(log, starts, lap_length, i)
            de = (log["v"][j] ** 2 - log["v"][i] ** 2) / 2 + G * (elev.at(s0 + s) - elev.at(s0))
            windows.append((s, v2, de))
            i = j
    return windows


def fit_aero(windows, c0):
    """転がり抵抗の減速度 c0 を固定し、空気抵抗係数 k (= rho*CdA/2m) を最小二乗で求める。"""
    k = -sum(v2 * (de + c0 * s) for s, v2, de in windows) / sum(v2 * v2 for _, v2, _ in windows)
    rms = math.sqrt(st.mean((de + c0 * s + k * v2) ** 2 for s, v2, de in windows))
    return k, rms


def fit_free(windows):
    """c0 と k を両方とも自由にした最小二乗（参考値）。"""
    a = sum(s * s for s, _, _ in windows)
    b = sum(s * v2 for s, v2, _ in windows)
    c = sum(v2 * v2 for _, v2, _ in windows)
    p = sum(s * de for s, _, de in windows)
    q = sum(v2 * de for _, v2, de in windows)
    det = a * c - b * b
    return -(p * c - q * b) / det, -(a * q - b * p) / det


def main():
    path = sys.argv[1] if len(sys.argv) > 1 else DEFAULT_LOG
    params = load_params()
    spec, assumed = params["spec"], params["assumed"]
    mass = spec["car_mass"] + spec["driver_mass"]
    gear = spec["gear_ratio"]

    log = load_log(path)
    n = log["n"]
    print("ログ: %s" % path)
    print("  有効行 %d（時刻重複で除いた行 %d）" % (n, log["dropped_rows"]))

    # --- 周回 ---
    starts = lap_starts(log)
    laps = sorted(starts)
    full_laps = [lap for lap in laps[1:-1] if lap + 1 in starts]  # 最初と最後を除く完走周回
    lengths = [starts[lap + 1] - starts[lap] for lap in full_laps]
    lap_length = st.mean(lengths)
    print("  周回 %s のうち完走周回 %s、1周 %.0f m (%.0f〜%.0f)" % (
        laps, full_laps, lap_length, min(lengths), max(lengths)))

    # --- 全体の燃費 ---
    total_dist = log["dist"][-1]
    total_fuel = log["fuel_ml"][-1]
    kmpl = total_dist / total_fuel
    print("  総距離 %.0f m / 総燃料 %.3f ml → %.1f km/L" % (total_dist, total_fuel, kmpl))

    # --- 空気密度 ---
    rho = air_density(st.mean(log["air_temp"]), st.mean(log["press_kpa"]))

    # --- 標高 ---
    elev, alt_spread = build_elevation(log, starts, full_laps, lap_length)
    print("  標高: 高低差 %.2f m、周回間ばらつき σ=%.2f m" % (max(elev.h), alt_spread))

    # --- タイヤ有効半径（直結時: 高回転かつ加速中）---
    radius_samples = []
    for i in range(n):
        if log["rpm"][i] > 3000 and log["v"][i] > 5:
            radius_samples.append(log["v"][i] / (log["rpm"][i] / gear * 2 * math.pi / 60))
    radius = st.median(radius_samples)
    print("  タイヤ有効半径 %.4f m（ギヤ比 %.1f、%d点の中央値）" % (radius, gear, len(radius_samples)))

    # --- 走行抵抗 ---
    windows = coast_windows(log, starts, lap_length, elev, full_laps)
    c0 = assumed["crr"] * G
    k, rms = fit_aero(windows, c0)
    cda = 2 * k * mass / rho
    c0_free, k_free = fit_free(windows)
    print("  惰行窓 %d 個: Crr=%.4f 固定 → k=%.6f 1/m, CdA=%.4f m2 (残差 %.2f J/kg)" % (
        len(windows), assumed["crr"], k, cda, rms))
    print("    参考（Crrも自由）: Crr=%.5f, CdA=%.4f m2" % (c0_free / G, 2 * k_free * mass / rho))
    for kmh in (20, 25, 30, 35):
        v = kmh / 3.6
        print("    %d km/h の減速度 %.4f m/s2 (抵抗 %.2f N)" % (kmh, c0 + k * v * v, mass * (c0 + k * v * v)))

    # --- 駆動区間 ---
    # 燃料噴射中を「駆動中」とする（噴射停止後の回転落ちは含めない）
    bursts = []
    for a, b in find_runs([x > 0 for x in log["inj_ms"]]):
        if bursts and log["t"][a] - log["t"][bursts[-1][1]] < DRIVE_GAP_S:
            bursts[-1] = (bursts[-1][0], b)
        else:
            bursts.append((a, b))
    bursts = [(a, b) for a, b in bursts if log["t"][b] - log["t"][a] >= 3]
    # 始動遅れ: 噴射開始からクラッチが駆動力を伝え始めるまで。この間は駆動力ゼロとして扱う
    thrust_start = []
    for a, b in bursts:
        i = a
        while i < b and log["rpm"][i] < CLUTCH_IN_RPM:
            i += 1
        thrust_start.append(i)
    start_delay = st.median(log["t"][i] - log["t"][a] for (a, _), i in zip(bursts, thrust_start))
    print("  始動遅れ（噴射開始→%d rpm）中央値 %.1f s" % (CLUTCH_IN_RPM, start_delay))

    m_eff = mass * assumed["rotating_mass_factor"]
    by_speed = {}
    for (a, b), i in zip(bursts, thrust_start):
        while i < b:
            j = i
            while j < b and log["t"][j] - log["t"][i] < ACCEL_WINDOW_S:
                j += 1
            dt = log["t"][j] - log["t"][i]
            if dt < ACCEL_WINDOW_S * 0.8:
                break
            acc = (log["v"][j] - log["v"][i]) / dt
            vm = (log["v"][i] + log["v"][j]) / 2
            s0 = lap_position(log, starts, lap_length, i)
            slope = elev.slope(s0 + vm * dt / 2, span=vm * dt + 30)
            force = m_eff * (acc + c0 + k * vm * vm) + mass * G * slope
            by_speed.setdefault(int(vm * 3.6 // SPEED_BIN_KMH), []).append(force * radius / gear)
            i = j
    raw_curve = []  # (車速km/h, 直結rpm, エンジン軸トルクNm, 点数)
    for b_ in sorted(by_speed):
        vals = by_speed[b_]
        if len(vals) < MIN_BIN_SAMPLES:
            continue
        kmh = (b_ + 0.5) * SPEED_BIN_KMH
        raw_curve.append((kmh, synced_rpm(kmh / 3.6, radius, gear), st.median(vals), len(vals)))
    # 隣接ビンとの点数重み付き平均でならす（クラッチ接続時の過渡と速度計測の遅れによるばらつき対策）
    torque_curve = []  # (直結rpm, エンジン軸トルクNm)
    print("  駆動区間 %d 回。車速ビン別のエンジン軸換算トルク（生値 → 平滑後）:" % len(bursts))
    for idx, (kmh, rpm, tq, cnt) in enumerate(raw_curve):
        near = raw_curve[max(idx - 1, 0):idx + 2]
        wsum = sum(c * (2 if r == rpm else 1) for _, r, _, c in near)
        smooth = sum(t_ * c * (2 if r == rpm else 1) for _, r, t_, c in near) / wsum
        torque_curve.append((round(rpm), round(smooth, 3)))
        print("    %4.0f km/h (直結 %4.0f rpm): n=%2d  %.2f → %.2f Nm  後輪出力 %3.0f W" % (
            kmh, rpm, cnt, tq, smooth, smooth * gear / radius * kmh / 3.6))

    # --- 燃料消費係数（AC: L/s = rpm * gas * CONSUMPTION / 1000）---
    fuel_sum = rev_sum = work_sum = 0.0
    burst_table = []
    for (a, b), ts in zip(bursts, thrust_start):
        # 積算燃料は約0.144ml刻みで遅れて更新されるため、前後に余裕をとって差分をとる
        a0 = max(a - 5, 0)
        b1 = min(b + 20, n - 1)
        fuel = log["fuel_ml"][b1] - log["fuel_ml"][a0]
        rev = 0.0
        # AC では始動遅れがなく踏んだ瞬間から駆動するので、駆動力が出ている時間だけで割る
        for i in range(ts, b):
            rev += synced_rpm((log["v"][i] + log["v"][i + 1]) / 2, radius, gear) * (log["t"][i + 1] - log["t"][i])
        fuel_sum += fuel
        rev_sum += rev
        # この駆動で車両にした仕事（質量あたり）: 運動エネルギー増加＋登坂＋走行抵抗
        s_run = sum((log["v"][i] + log["v"][i + 1]) / 2 * (log["t"][i + 1] - log["t"][i]) for i in range(ts, b))
        loss = sum((c0 + k * ((log["v"][i] + log["v"][i + 1]) / 2) ** 2)
                   * (log["v"][i] + log["v"][i + 1]) / 2 * (log["t"][i + 1] - log["t"][i]) for i in range(ts, b))
        s0 = lap_position(log, starts, lap_length, ts)
        work_sum += (assumed["rotating_mass_factor"] * (log["v"][b] ** 2 - log["v"][ts] ** 2) / 2
                     + G * (elev.at(s0 + s_run) - elev.at(s0)) + loss)
        burst_table.append({
            "lap": int(log["lap"][a]),
            "t_start": round(log["t"][a], 1),
            "duration": round(log["t"][b] - log["t"][a], 1),
            "v0_kmh": round(log["v_kmh"][a], 1),
            "v1_kmh": round(max(log["v_kmh"][a:b1 + 1]), 1),
            "fuel_ml": round(fuel, 3),
        })
    consumption = fuel_sum / rev_sum  # (ml/1000) / (rpm*s) * 1000 = ml/(rpm*s)
    print("  燃料: 駆動中 %.2f ml / 直結rpm積分 %.0f rpm*s → CONSUMPTION=%.3e" % (fuel_sum, rev_sum, consumption))
    print("    駆動区間以外で計上された燃料 %.2f ml" % (total_fuel - fuel_sum))
    fuel_per_work = fuel_sum / work_sum
    print("    仕事あたり燃料 %.5f ml/(J/kg)（総合効率の指標。AC走行ログとの比較に使う）" % fuel_per_work)

    params["identified"] = {
        "_comment": "analyze_log.py が実走ログから求めた値（手で編集しない）",
        "source_log": path.split("/")[-1],
        "total_mass": round(mass, 1),
        "air_density": round(rho, 4),
        "lap_length": round(lap_length, 1),
        "total_distance_m": total_dist,
        "total_fuel_ml": total_fuel,
        "km_per_liter": round(kmpl, 1),
        "tyre_radius": round(radius, 4),
        "crr": assumed["crr"],
        "aero_k": round(k, 7),
        "cda": round(cda, 4),
        "torque_curve": torque_curve,
        "engine_start_delay_s": round(start_delay, 2),
        "consumption": float("%.4g" % consumption),
        "fuel_ml_per_jkg": float("%.4g" % fuel_per_work),
        "elevation_bin_m": ELEV_BIN_M,
        "elevation": [round(h, 3) for h in elev.h],
        "bursts": burst_table,
    }
    # 通し再生で走行抵抗の総量を補正する（周回全体では標高誤差が打ち消されるため）
    from simulate import calibrate_resistance
    scale, rms = calibrate_resistance(params, log)
    params["identified"]["replay_resistance_scale"] = scale
    print("  通し再生による走行抵抗の補正倍率 %.2f（速度RMS誤差 %.2f km/h）" % (scale, rms))
    for kmh in (25, 33):
        v = kmh / 3.6
        print("    補正後の減速度 %d km/h: %.4f m/s2" % (kmh, scale * (c0 + k * v * v)))

    save_params(params)
    print("params.json の identified を更新しました")


if __name__ == "__main__":
    main()
