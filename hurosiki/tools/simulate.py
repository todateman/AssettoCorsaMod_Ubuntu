#!/usr/bin/env python3
"""同定パラメータによる1次元走行シミュレーション。

実走ログの「燃料噴射していた時間帯」をそのままスロットル操作として再生し、
速度・燃料がログとどれだけ合うかを確認する（同定値の妥当性チェック。AC は不要）。

使い方: python3 simulate.py [ログCSV] [--csv 出力.csv]
"""
import math
import statistics as st
import sys

from emc_common import (DEFAULT_LOG, G, Elevation, interp, lap_position,
                        lap_starts, load_log, load_params, synced_rpm)

DT = 0.02  # 積分刻み [s]


class CarModel:
    """params.json の値で作る縦方向の車両モデル（AC に入れる値と同じもの）。"""

    def __init__(self, params):
        idn, spec, assumed, tune = (params["identified"], params["spec"],
                                    params["assumed"], params["ac_tuning"])
        self.mass = idn["total_mass"]
        self.m_eff = self.mass * assumed["rotating_mass_factor"]
        self.radius = idn["tyre_radius"]
        self.gear = spec["gear_ratio"]
        # replay_resistance_scale: 通し再生で速度波形が最も合うように決めた走行抵抗の補正倍率
        scale = idn.get("replay_resistance_scale", 1.0)
        self.c0 = idn["crr"] * G * scale * tune["rolling_resistance_scale"]
        self.k = idn["aero_k"] * scale * tune["cda_scale"]
        self.rpms = [p[0] for p in idn["torque_curve"]]
        self.torques = [p[1] * tune["torque_scale"] for p in idn["torque_curve"]]
        self.consumption = idn["consumption"] * tune["consumption_scale"]
        self.start_delay = idn["engine_start_delay_s"]
        self.limiter = assumed["limiter_rpm"]

    def torque(self, rpm):
        """エンジン軸トルク [Nm]。同定範囲より低回転側は一定（遠心クラッチの滑り域）。"""
        if rpm >= self.limiter:
            return 0.0
        if rpm > self.rpms[-1]:
            # 同定範囲より上は最後の傾きで外挿する
            slope = (self.torques[-1] - self.torques[-2]) / (self.rpms[-1] - self.rpms[-2])
            return max(self.torques[-1] + slope * (rpm - self.rpms[-1]), 0.0)
        return interp(self.rpms, self.torques, rpm)

    def step(self, v, gas, slope, dt):
        """1ステップ進める。戻り値: (新しい速度, 消費燃料ml)。"""
        rpm = synced_rpm(v, self.radius, self.gear)
        drive = self.torque(rpm) * self.gear / self.radius if gas else 0.0
        # c0, k は惰行の減速度から求めた係数なので、等価質量（回転慣性込み）を掛けて力に直す
        resist = (self.m_eff * (self.c0 + self.k * v * v) + self.mass * G * slope) if v > 0 or drive > 0 else 0.0
        v = max(v + (drive - resist) / self.m_eff * dt, 0.0)
        fuel = rpm * self.consumption * dt if gas else 0.0  # AC: L/s = rpm*gas*K/1000 → ml/s = rpm*K
        return v, fuel


def replay(car, log, idn):
    """実走ログの噴射タイミングをスロットル操作として再生する。

    戻り値: (統計の辞書, 周回別の辞書, 比較用の行リスト)
    """
    elev = Elevation(idn["lap_length"], idn["elevation_bin_m"], idn["elevation"])
    starts = lap_starts(log)
    # 走行開始〜最終周（ピットへ戻る周）の手前までを対象にする
    i0 = next(i for i in range(log["n"]) if log["inj_ms"][i] > 0)
    last_lap = max(starts)
    i1 = next(i for i in range(log["n"]) if int(log["lap"][i]) == last_lap) - 1

    inj_on_since = None
    v = log["v"][i0]
    s = lap_position(log, starts, idn["lap_length"], i0)
    fuel = dist = 0.0
    rows, err2, laps = [], [], {}
    for i in range(i0, i1):
        t0, t1 = log["t"][i], log["t"][i + 1]
        if log["inj_ms"][i] > 0:
            if inj_on_since is None:
                inj_on_since = t0
        else:
            inj_on_since = None
        steps = max(int(round((t1 - t0) / DT)), 1)
        dt = (t1 - t0) / steps
        for j in range(steps):
            # 噴射開始から始動遅れを除いた時間帯を全開とする
            gas = inj_on_since is not None and (t0 + j * dt - inj_on_since) >= car.start_delay
            v, df = car.step(v, gas, elev.slope(s), dt)
            s += v * dt
            dist += v * dt
            fuel += df
        err2.append((v - log["v"][i + 1]) ** 2)
        d = laps.setdefault(int(log["lap"][i + 1]), {
            "sim_fuel0": fuel, "log_fuel0": log["fuel_ml"][i + 1], "sim_s0": dist, "log_s0": log["dist"][i + 1]})
        d.update(sim_fuel1=fuel, log_fuel1=log["fuel_ml"][i + 1], sim_s1=dist, log_s1=log["dist"][i + 1])
        rows.append((t1, log["v_kmh"][i + 1], v * 3.6, log["fuel_ml"][i + 1], fuel))
    stats = {
        "duration": log["t"][i1] - log["t"][i0],
        "rms_kmh": math.sqrt(st.mean(err2)) * 3.6,
        "sim_dist": dist, "log_dist": log["dist"][i1] - log["dist"][i0],
        "sim_fuel": fuel, "log_fuel": log["fuel_ml"][i1] - log["fuel_ml"][i0],
    }
    return stats, laps, rows


def calibrate_resistance(params, log):
    """走行抵抗の全体倍率を振り、通し再生の速度RMS誤差が最小になる値を返す。

    惰行窓ごとの同定は GNSS 標高の誤差を受けるが、周回全体では標高が元に戻るため、
    通し再生のほうが抵抗の総量をよく拘束できる。
    """
    idn = dict(params["identified"])
    best = (float("inf"), 1.0)
    for step in range(88, 109):
        idn["replay_resistance_scale"] = step / 100.0
        car = CarModel(dict(params, identified=idn))
        stats, _, _ = replay(car, log, idn)
        best = min(best, (stats["rms_kmh"], step / 100.0))
    return best[1], best[0]


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    out_csv = None
    if "--csv" in sys.argv:
        out_csv = sys.argv[sys.argv.index("--csv") + 1]
        args.remove(out_csv)
    path = args[0] if args else DEFAULT_LOG
    params = load_params()
    idn = params["identified"]
    if not idn:
        sys.exit("先に analyze_log.py を実行してください")
    car = CarModel(params)
    log = load_log(path)
    stats, laps, rows = replay(car, log, idn)

    print("実走ログのスロットル操作を再生（%.0f 秒間、抵抗補正倍率 %.2f）" % (
        stats["duration"], idn.get("replay_resistance_scale", 1.0)))
    print("  周回   距離[m] ログ/再生     燃料[ml] ログ/再生")
    for lap in sorted(laps):
        d = laps[lap]
        print("  %2d     %6.0f / %6.0f      %5.2f / %5.2f" % (
            lap, d["log_s1"] - d["log_s0"], d["sim_s1"] - d["sim_s0"],
            d["log_fuel1"] - d["log_fuel0"], d["sim_fuel1"] - d["sim_fuel0"]))
    print("  速度のRMS誤差 %.2f km/h" % stats["rms_kmh"])
    print("  距離   ログ %.0f m / 再生 %.0f m (%+.1f%%)" % (
        stats["log_dist"], stats["sim_dist"], (stats["sim_dist"] / stats["log_dist"] - 1) * 100))
    print("  燃料   ログ %.2f ml / 再生 %.2f ml (%+.1f%%)" % (
        stats["log_fuel"], stats["sim_fuel"], (stats["sim_fuel"] / stats["log_fuel"] - 1) * 100))
    print("  燃費   ログ %.0f km/L / 再生 %.0f km/L (%+.1f%%)" % (
        stats["log_dist"] / stats["log_fuel"], stats["sim_dist"] / stats["sim_fuel"],
        (stats["sim_dist"] / stats["sim_fuel"]) / (stats["log_dist"] / stats["log_fuel"]) * 100 - 100))

    # 平坦路での基準性能（AC 内テストとの比較用）
    print("平坦路での基準性能（AC内テストの目標値）")
    for v0, v1 in ((16, 33), (20, 33), (25, 35)):
        v, t, f = v0 / 3.6, 0.0, 0.0
        while v < v1 / 3.6 and t < 60:
            v, df = car.step(v, True, 0.0, DT)
            t += DT
            f += df
        print("  加速 %d→%d km/h: %.1f 秒, 燃料 %.3f ml" % (v0, v1, t, f))
    for v0, v1 in ((33, 25), (33, 16), (25, 16)):
        v, t, d = v0 / 3.6, 0.0, 0.0
        while v > v1 / 3.6 and t < 600:
            v, _ = car.step(v, False, 0.0, DT)
            t += DT
            d += v * DT
        print("  惰行 %d→%d km/h: %.1f 秒, %.0f m" % (v0, v1, t, d))

    if out_csv:
        with open(out_csv, "w", encoding="utf-8") as f:
            f.write("time_s,log_kmh,sim_kmh,log_fuel_ml,sim_fuel_ml\n")
            for r in rows[::5]:
                f.write("%.1f,%.1f,%.2f,%.3f,%.3f\n" % r)
        print("比較CSVを書き出しました: %s" % out_csv)


if __name__ == "__main__":
    main()
