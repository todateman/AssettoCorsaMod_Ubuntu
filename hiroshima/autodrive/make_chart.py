#!/usr/bin/env python3
"""走行チャート（1 枚）: 代表的な 1 周の速度とコース図、加速の一覧。出力: data/chart.png"""
import csv
import json
import os

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
from matplotlib import font_manager

import fit_ac
import model
from plan_common import HERE, course

INK, DIM, GRID, BLUE, GREEN = "#1a1a19", "#5f5e5a", "#e4e3df", "#2a78d6", "#1baf7a"


def main():
    for f in ("Regular", "Bold"):
        font_manager.fontManager.addfont("/usr/share/fonts/opentype/noto/NotoSansCJK-%s.ttc" % f)
    plt.rcParams.update({"font.family": "Noto Sans CJK JP", "text.color": INK, "axes.labelcolor": DIM, "xtick.color": DIM, "ytick.color": DIM, "axes.edgecolor": GRID})
    plan = json.load(open(os.path.join(HERE, "data", "plan.json")))
    rows = list(csv.DictReader(open(os.path.join(HERE, "data", "pattern_ac.csv"), encoding="utf-8-sig")))
    c = course()
    tr = model.Track(c, plan["offset"])
    cum = np.concatenate([[0], np.cumsum(tr.ds)])
    lap = 3                                                  # 4 周目
    k0 = lap * tr.n - tr.s0 - int(model.START_OFFSET)
    v = np.array(plan["plan_v"])[k0:k0 + tr.n + 1]
    fig = plt.figure(figsize=(16, 11), facecolor="#fcfcfb")
    gs = fig.add_gridspec(3, 1, height_ratios=[4.2, 2.3, 4.0], hspace=0.42, left=0.05, right=0.97, top=0.92, bottom=0.04)
    fig.suptitle("スーパーマイレッジカーチャレンジ広島  HUROSIKI（Motegi 2026）  最良燃費の走行チャート", fontsize=19, fontweight="bold", x=0.05, ha="left")
    ax = fig.add_subplot(gs[0])
    ax.set_facecolor("#fcfcfb")
    for x in np.where(np.diff(tr.turn.astype(int)) == 1)[0]:
        e = x + np.argmax(~tr.turn[x + 1:]) + 1
        ax.axvspan(cum[x], cum[e], color="#f1efe8", lw=0)
        ax.text((cum[x] + cum[e]) / 2, 33.2, "折り返し\n（加速しない）", ha="center", va="top", fontsize=10, color=DIM)
    for r in rows:
        if int(r["lap"]) == lap + 1 or (int(r["lap"]) == lap and float(r["off_m"]) < 100):
            a, b = float(r["on_m"]), float(r["off_m"])
            wrap = b < a
            for p, q in (((a, cum[-1]), (0, b)) if wrap else ((a, b),)) if wrap else ((a, b),):
                ax.axvspan(p, q, color=GREEN, alpha=0.22, lw=0)
            if int(r["lap"]) == lap + 1:
                ax.annotate("加速 %.0f m\n%.1f→%.1f km/h" % (a, float(r["v_on_kmh"]), float(r["v_off_kmh"])), (a, float(r["v_on_kmh"])), xytext=(16, 4) if 400 < a < 700 or 1500 < a < 1900 else (-8, -6),
                            textcoords="offset points", ha="left" if 400 < a < 700 or 1500 < a < 1900 else "right", va="top", fontsize=10.5, color=INK)
    ax.plot(cum, v, color=BLUE, lw=2)
    p = os.path.join(HERE, "runs", "main", "driver.csv")
    if os.path.exists(p):
        L = fit_ac.load(os.path.dirname(p))
        s = np.interp(lap * tr.n - tr.s0 + np.arange(tr.n + 1), L["station"], L["kmh"])
        ax.plot(cum, s, color="#eb6834", lw=1.4, ls=(0, (4, 3)))
        ax.legend(["計画", "AC の実走（4 周目）"] if False else [plt.Line2D([], [], color=BLUE, lw=2), plt.Line2D([], [], color="#eb6834", lw=1.4, ls=(0, (4, 3)))],
                  ["計画", "AC の実走"], loc="lower right", frameon=False, fontsize=11, ncols=2)
    ax.set_xlim(0, cum[-1])
    ax.set_ylim(13, 34)
    ax.set_title("4 周目の速度 [km/h]（横軸はゴールラインからの距離 [m]。緑の帯が加速、それ以外は惰行）", loc="left", fontsize=12.5, color=DIM)
    ax.grid(axis="y", color=GRID, lw=0.8)
    ax.set_axisbelow(True)
    for sp in ("top", "right", "left"):
        ax.spines[sp].set_visible(False)
    ax = fig.add_subplot(gs[1])
    sd = np.array([c.to_sd(c.at(i, plan["offset"][i])) for i in list(range(c.n)) + [0]])
    ax.plot(sd[:, 0], -sd[:, 1], color="#b9b7b0", lw=3)
    ax.plot(sd[:, 0], -sd[:, 1], color=BLUE, lw=1)
    for r in rows:
        if int(r["lap"]) == lap + 1:
            a = int(float(r["on_station"]) + tr.s0)
            b = int(float(r["off_station"]) + tr.s0)
            q = np.arange(a, b + 1) % c.n
            ax.plot(sd[q, 0], -sd[q, 1], color=GREEN, lw=7, solid_capstyle="butt")
    for i, t, col in ((0, "ゴール", "#2a78d6"), (tr.s0, "スタート", "#e34948")):
        ax.plot([sd[i, 0]] * 2, [-sd[i, 1] - 8, -sd[i, 1] + 8], color=col, lw=3)
        ax.text(sd[i, 0], -sd[i, 1] + 11, t, ha="center", fontsize=11, color=INK)
    ax.set_title("コース図（緑 = 加速する区間。時計回り。南北方向は 3 倍に拡大）", loc="left", fontsize=12.5, color=DIM)
    ax.set_aspect(3)
    ax.axis("off")
    ax = fig.add_subplot(gs[2])
    ax.axis("off")
    ax.set_title("加速の一覧（全 %d 回）" % len(rows), loc="left", fontsize=12.5, color=DIM)
    head = ["回", "周", "開始 m", "停止 m", "開始 km/h", "停止 km/h", "時刻"]
    cells = [[r["no"], r["lap"], "%.0f" % float(r["on_m"]), "%.0f" % float(r["off_m"]), "%.1f" % float(r["v_on_kmh"]), "%.1f" % float(r["v_off_kmh"]),
              "%d:%02d" % (float(r["t_on_s"]) // 60, float(r["t_on_s"]) % 60)] for r in rows]
    half = (len(cells) + 1) // 2
    for k, part in enumerate((cells[:half], cells[half:])):
        t = ax.table(part, colLabels=head, bbox=(0.0 + 0.51 * k, 0, 0.49, 0.98 * len(part) / half), cellLoc="center")
        t.auto_set_font_size(False)
        t.set_fontsize(10)
        for (i, j), cell in t.get_celld().items():
            cell.set_edgecolor(GRID)
            cell.set_facecolor("#f1efe8" if i == 0 else "#fcfcfb")
    fig.savefig(os.path.join(HERE, "data", "chart.png"), dpi=110, facecolor=fig.get_facecolor())


if __name__ == "__main__":
    main()
