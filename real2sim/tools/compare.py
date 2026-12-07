#!/usr/bin/env python3
"""AC での再生の結果を実走と比べる（runs/<名前>/compare.json・compare.png・compare.txt）。

比べるもの（時刻は AC の走行開始からの秒。実走は同じ時刻表で操作したので、同じ時刻どうしを比べる）
- 速度の差（RMS）、走った距離の差の時間変化、燃料
- 周回の時間（ロガーのコントロールラインを通過した時刻）
- 加速ごとの、アクセルを踏んだ時の速度と最高速度
- 標高（実走は GPS の標高を周回位置ごとにならした値（build/real_elevation.json）、AC は走った車の高さを周回位置ごとに平均した値）
- 走行抵抗と駆動力の倍率の提案（hurosiki/tools/compare_ac_log.py。AC の車両の高さで勾配の影響を除く）

使い方: python3 compare.py ../runs/<名前>
"""
import csv
import json
import os
import subprocess
import sys

import numpy as np

import common as C

REAL, SIM = "#257de0", "#f47230"          # 実走（系列 1）、AC（系列 2）
INK, DIM, GRID = "#1a1a19", "#5f5e5a", "#e4e3df"


def load_run(d):
    plan = json.load(open(os.path.join(d, "plan.json"), encoding="utf-8"))
    dr = list(csv.DictReader(open(os.path.join(d, "driver.csv"))))
    lg = list(csv.DictReader(open(os.path.join(d, "log.csv"))))
    col = lambda rows, k: np.array([float(r[k]) for r in rows])
    t, sim0 = col(dr, "t"), float(dr[0]["sim_t"])
    lt = col(lg, "sim_t") - sim0
    keep = lt >= 0
    ac = {"t": lt[keep], "kmh": col(lg, "speed_kmh")[keep], "gas": col(lg, "gas")[keep], "brake": col(lg, "brake")[keep],
          "y": col(lg, "y")[keep], "x": col(lg, "x")[keep], "z": col(lg, "z")[keep], "fuel": col(lg, "fuel_ml")[keep], "dist": col(lg, "dist")[keep], "rpm": col(lg, "rpm")[keep]}
    ac["fuel"] -= ac["fuel"][0]
    ac["dist"] -= ac["dist"][0]
    ac["station"] = np.interp(ac["t"], t, col(dr, "station"))
    return plan, ac


def crossings(times, pos, marks):
    """pos（増えていく位置）が marks の各値を越えた時刻。"""
    return [float(np.interp(m, pos, times)) if pos[0] <= m <= pos[-1] else None for m in marks]


def main():
    d = os.path.abspath(sys.argv[1])
    p = C.load_params()
    plan, ac = load_run(d)
    log = C.Log(C.media(p, p["log"]))
    rl = json.load(open(os.path.join(C.BUILD, "real_line.json"), encoding="utf-8"))
    L = rl["length"]
    t_ref = plan["real"]["t_ref"]
    end = min(ac["t"][-1], plan["end_t"])
    tt = np.arange(0, end, 0.1)
    real_kmh = log.at("kmh", t_ref + tt)
    real_dist = log.at("dist", t_ref + tt) - log.at("dist", t_ref)
    real_fuel = log.at("fuel", t_ref + tt) - log.at("fuel", t_ref)
    ac_kmh = np.interp(tt, ac["t"], ac["kmh"])
    ac_dist = np.interp(tt, ac["t"], ac["dist"])
    ac_fuel = np.interp(tt, ac["t"], ac["fuel"])
    moving = (real_kmh > 3) | (ac_kmh > 3)
    rms = float(np.sqrt(np.mean((ac_kmh - real_kmh)[moving] ** 2)))
    gap = ac_dist - real_dist

    # 周回: ロガーのコントロールライン（ライン上の距離 0）。実走はラップ数が増えた時刻、AC はルートの断面から
    real_cross = [float(log.t[i] - t_ref) for i in np.flatnonzero(np.diff(log.lap) > 0) + 1 if log.t[i] > t_ref]
    s_start = plan["real"]["route_line_s"][0]
    marks = [k * L - s_start for k in range(1, 20) if 0 < k * L - s_start < plan["n"]]
    ac_cross = crossings(ac["t"], np.maximum.accumulate(ac["station"]), marks)
    laps = []
    for k in range(min(len(real_cross), len(ac_cross))):
        if ac_cross[k] is None:
            break
        laps.append({"lap": k + 1, "real_s": round(real_cross[k], 1), "ac_s": round(ac_cross[k], 1),
                     "diff_s": round(ac_cross[k] - real_cross[k], 1)})

    # 加速ごと: 踏んだ時の速度と、踏み終わってから 1 秒以内の最高速度
    bursts = []
    for a, b in plan["replay"]["gas"]:
        if a >= end:
            break
        w = (tt >= a) & (tt <= b + 1.0)
        bursts.append({"on_s": a, "dur_s": round(b - a, 1),
                       "real_v0": round(float(np.interp(a, tt, real_kmh)), 1), "real_v1": round(float(real_kmh[w].max()), 1),
                       "ac_v0": round(float(np.interp(a, tt, ac_kmh)), 1), "ac_v1": round(float(ac_kmh[w].max()), 1)})
    for b in bursts:
        b["real_dv"], b["ac_dv"] = round(b["real_v1"] - b["real_v0"], 1), round(b["ac_v1"] - b["ac_v0"], 1)

    # 標高（周回位置ごと。0 = コントロールライン）: 実走は fix_elevation.py が GPS から求めた値（5 m ごと）。
    # 無ければ hurosiki の同定値（20 m ごと）
    prof = os.path.join(C.BUILD, "real_elevation.json")
    if os.path.exists(prof):
        pe = json.load(open(prof, encoding="utf-8"))
        real_elev, real_elev_s = np.array(pe["elevation"]), np.array(pe["s"])
    else:
        hp = json.load(open(os.path.join(C.REPO, "hurosiki", "params.json"), encoding="utf-8"))["identified"]
        real_elev = np.array(hp["elevation"])
        real_elev_s = np.arange(len(real_elev)) * hp["elevation_bin_m"] * L / hp["lap_length"]
    # AC: 車の高さ（重心）を実車のライン上の位置ごとに平均（周回中・ラインの近くだけ）。重心の高さの分は平均合わせで消える
    line = C.Loop(np.array(rl["xz"]))
    k = slice(None, None, 10)
    s_ac, e_ac = line.project(np.c_[ac["x"][k], ac["z"][k]])
    use = (np.abs(e_ac) < 3) & (ac["kmh"][k] > 5)
    nb = int(L // 10)
    b = np.minimum((s_ac[use] / L * nb).astype(int), nb - 1)
    cnt = np.bincount(b, minlength=nb)
    ac_elev = np.bincount(b, ac["y"][k][use], minlength=nb) / np.maximum(cnt, 1)
    ac_elev[cnt == 0] = np.nan
    ok = ~np.isnan(ac_elev)
    ac_elev = np.interp(np.arange(nb), np.flatnonzero(ok), ac_elev[ok], period=nb)
    ac_elev = ac_elev - ac_elev.mean() + real_elev.mean()

    # 走行抵抗・駆動力（hurosiki/tools/compare_ac_log.py に、EMC Logger の形式にした AC のログを渡す）
    conv = os.path.join(d, "emc_%s_converted.csv" % plan["car"])
    with open(conv, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["time_s", "speed_kmh", "gas", "brake", "y", "fuel_ml", "dist_m"])
        for i in range(len(ac["t"])):
            w.writerow(["%.4f" % ac["t"][i], "%.3f" % ac["kmh"][i], "%.3f" % ac["gas"][i], "%.3f" % ac["brake"][i],
                        "%.4f" % ac["y"][i], "%.5f" % ac["fuel"][i], "%.2f" % ac["dist"][i]])
    tune = subprocess.run([sys.executable, "-E", os.path.join(C.REPO, "hurosiki", "tools", "compare_ac_log.py"), conv],
                          capture_output=True, text=True).stdout

    k_end = len(tt) - 1
    summary = {
        "run": os.path.basename(d), "duration_s": round(float(end), 1), "speed_rms_kmh": round(rms, 2),
        "distance_real_m": round(float(real_dist[k_end]), 1), "distance_ac_m": round(float(ac_dist[k_end]), 1),
        "distance_gap_m": round(float(gap[k_end]), 1), "distance_gap_pct": round(float(gap[k_end] / real_dist[k_end] * 100), 2),
        "fuel_real_ml": round(float(real_fuel[k_end]), 3), "fuel_ac_ml": round(float(ac_fuel[k_end]), 3),
        "failed_starts": plan["replay"]["failed_starts"],
        "max_speed_real_kmh": round(float(real_kmh.max()), 1), "max_speed_ac_kmh": round(float(ac_kmh.max()), 1),
        "laps": laps, "bursts": bursts,
        "elevation_range_real_m": round(float(real_elev.max() - real_elev.min()), 2),
        "elevation_range_ac_m": round(float(ac_elev.max() - ac_elev.min()), 2),
    }
    with open(os.path.join(d, "compare.json"), "w", encoding="utf-8") as f:
        json.dump(summary, f, ensure_ascii=False, indent=1)
    lines = ["実走と AC の比較: %s（%.0f 秒）" % (summary["run"], end),
             "  速度の差 RMS %.2f km/h、最高速度 実走 %.1f / AC %.1f km/h" % (rms, summary["max_speed_real_kmh"], summary["max_speed_ac_kmh"]),
             "  距離 実走 %.0f m / AC %.0f m（差 %+.0f m、%+.2f%%）" % (summary["distance_real_m"], summary["distance_ac_m"],
                                                               summary["distance_gap_m"], summary["distance_gap_pct"]),
             "  燃料 実走 %.2f ml / AC %.2f ml（AC は始動の失敗 %d 回の分を含まない）" % (
                 summary["fuel_real_ml"], summary["fuel_ac_ml"], len(summary["failed_starts"])),
             "  標高差 実走 %.2f m / AC %.2f m" % (summary["elevation_range_real_m"], summary["elevation_range_ac_m"]),
             "  コントロールラインの通過（走行開始からの秒）:"]
    lines += ["    %d 回目  実走 %7.1f  AC %7.1f  （%+.1f）" % (x["lap"], x["real_s"], x["ac_s"], x["diff_s"]) for x in laps]
    lines += ["  加速（踏んだ時刻 [s]: 実走 速度 → 最高 / AC 速度 → 最高 [km/h]）:"]
    lines += ["    %7.1f  %4.1f s  実走 %4.1f → %4.1f（+%4.1f） / AC %4.1f → %4.1f（+%4.1f）" % (
        b["on_s"], b["dur_s"], b["real_v0"], b["real_v1"], b["real_dv"], b["ac_v0"], b["ac_v1"], b["ac_dv"]) for b in bursts]
    lines += ["", "走行抵抗・駆動力（hurosiki/tools/compare_ac_log.py）:", tune,
              "注: この記録の燃料は、自動運転のアプリが「回転数 × アクセル × 実走の同定係数」で数えた値（AC の燃料計ではない）。",
              "    燃料の差は、同じ仕事に要したエンジンの回転 × 時間の差を表す。consumption_scale の提案は使わない"]
    text = "\n".join(lines)
    open(os.path.join(d, "compare.txt"), "w", encoding="utf-8").write(text)
    print(text)
    chart(d, tt, real_kmh, ac_kmh, gap, real_elev_s, real_elev, (np.arange(len(ac_elev)) + 0.5) * L / len(ac_elev), ac_elev,
          bursts, summary)


def chart(d, tt, real_kmh, ac_kmh, gap, rs, re_, as_, ae, bursts, sm):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib import font_manager
    for f in ("Regular", "Bold"):
        font_manager.fontManager.addfont("/usr/share/fonts/opentype/noto/NotoSansCJK-%s.ttc" % f)
    plt.rcParams.update({"font.family": "Noto Sans CJK JP", "text.color": INK, "axes.labelcolor": DIM,
                         "xtick.color": DIM, "ytick.color": DIM, "axes.edgecolor": GRID, "axes.grid": True,
                         "grid.color": GRID, "grid.linewidth": 0.6, "axes.spines.top": False, "axes.spines.right": False})
    fig, ax = plt.subplots(4, 1, figsize=(14, 15), gridspec_kw={"height_ratios": [3, 1.6, 1.6, 2]})
    m = tt / 60
    a = ax[0]
    a.plot(m, real_kmh, color=REAL, lw=1.2, label="実走（LOG0672）")
    a.plot(m, ac_kmh, color=SIM, lw=1.2, label="AC（同じ時刻表でアクセルを操作）")
    a.set_ylabel("速度 [km/h]")
    a.set_title("速度（走行開始からの時間）  RMS の差 %.2f km/h" % sm["speed_rms_kmh"], loc="left", fontsize=13)
    a.legend(loc="lower right", frameon=False, ncol=2)
    a.set_ylim(0, 45)
    a = ax[1]
    a.plot(m, gap, color=SIM, lw=2)
    a.axhline(0, color=DIM, lw=0.8)
    a.set_ylabel("AC − 実走 [m]")
    a.set_xlabel("走行開始からの時間 [分]")
    a.set_title("走った距離の差（最後 %+.0f m、%+.2f%%）" % (sm["distance_gap_m"], sm["distance_gap_pct"]), loc="left", fontsize=13)
    a = ax[2]
    a.plot(rs, re_, color=REAL, lw=2, label="実走（GPS の標高を周回位置ごとに平均）")
    a.plot(as_, ae, color=SIM, lw=2, label="AC（車の高さを周回位置ごとに平均。平均を実走に合わせた）")
    a.set_ylabel("標高 [m]")
    a.set_xlabel("周回位置 [m]（0 = ロガーのコントロールライン）")
    a.set_title("1 周の標高（高低差 実走 %.2f m / AC %.2f m）" % (sm["elevation_range_real_m"], sm["elevation_range_ac_m"]), loc="left", fontsize=13)
    a.legend(loc="upper right", frameon=False)
    a = ax[3]
    x = np.arange(len(bursts))
    a.bar(x - 0.2, [b["real_dv"] for b in bursts], 0.38, color=REAL, label="実走")
    a.bar(x + 0.2, [b["ac_dv"] for b in bursts], 0.38, color=SIM, label="AC")
    a.set_xticks(x, ["%d" % (i + 1) for i in x])
    a.set_xlabel("加速（何回目か）")
    a.set_ylabel("速度の伸び [km/h]")
    a.set_title("加速ごとの速度の伸び（同じ時間だけ全開）", loc="left", fontsize=13)
    a.legend(loc="upper right", frameon=False, ncol=2)
    fig.tight_layout()
    fig.savefig(os.path.join(d, "compare.png"), dpi=90)


if __name__ == "__main__":
    main()
