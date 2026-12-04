#!/usr/bin/env python3
"""EMC Logger の合図（加速・停止の速度、頂上の目標速度）を、机上走行の総当たりで選ぶ。

目的: 基準の車両（HUROSIKI Motegi 2026 = AC での確認走行に使う車両）の「燃料 ＋ 始動コスト × 始動回数」を最小にする。
制約: 3 車両（走行抵抗違い）とも、規定周回を制限時間より --margin 秒以上早く走りきる（時間は params.json の desk_to_drive で補正）。
      加速を始める速度は --min-on 以上、頂上の目標速度は --min-crest 以上（実車の始動の遅れ・失敗と、登りで止まる危険を避ける）。

鈴鹿は高低差が大きく、下りで速度が出るので、規定時間（平均 25 km/h）はほとんど制約にならない。
燃料を決めるのは、加速を始める速度と頂上の目標速度（どちらも低いほど燃料が少ない）で、その下限は実車の安全の側から決める。

合図の形（どこで加速しないか、頂上の止め時の表の作り方）は make_strategy.py のまま変えず、値だけを選ぶ。
選んだ値は hurosiki/params.json の strategy.tracks（track = emc_suzuka_east）に手で書き写し、../install.sh で配置し直す。

使い方: python3 optimize_strategy.py [--margin 60] [--fstart 0.05] [--min-on 15] [--min-crest 10]
"""
import argparse
import copy
import multiprocessing
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(HERE)), "hurosiki", "tools"))
import make_strategy  # noqa: E402
from emc_common import load_params, variants  # noqa: E402
from build_layout import load_params as load_track  # noqa: E402

ON = range(6, 25)              # 加速を始める速度 [km/h]
SPAN = range(3, 13)             # 止める速度 − 加速を始める速度 [km/h]
CRESTS = {"S": (6, 8, 10, 12, 14, 16), "DUNLOP": (6, 8, 10, 12)}

P = load_params()
TRACK = load_track()
CFG = next(t for t in P["strategy"]["tracks"] if t["track"] == TRACK["track_id"])
VARS = variants(P)
RATIO = TRACK["event"].get("desk_to_drive", 1.0)


def run(args):
    """(on, off, {頂上: 目標速度}) の組で 3 車両を机上で走らせ、[(時間, 燃料, 始動, 完走), ...] を返す。"""
    on, off, targets = args
    cfg = copy.deepcopy(CFG)
    cfg["on_kmh"], cfg["off_kmh"] = on, off
    for c in cfg["crests"]:
        c["target_kmh"] = targets[c["name"]]
    out = []
    for var in VARS:
        strategy, tr, car = make_strategy.make(P, cfg, var)
        r = make_strategy.drive(strategy, tr, car)
        out.append((r["time"] / RATIO, r["fuel"], r["starts"], r["finished"], strategy["time_limit_s"]))
    return args, out


def score(res, margin, fstart):
    """基準の車両の燃料 ＋ 始動コスト。制約を満たさなければ None。"""
    for t, _, _, fin, limit in res:
        if not fin or t > limit - margin:
            return None
    t, fuel, starts, _, _ = res[0]
    return fuel + fstart * starts


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--margin", type=float, default=60.0, help="制限時間までに残す余裕 [秒]（3 車両とも）")
    ap.add_argument("--fstart", type=float, default=0.05, help="始動 1 回のコスト [ml]（広島コースと同じ値）")
    ap.add_argument("--min-on", type=int, default=15, help="加速を始める速度の下限 [km/h]")
    ap.add_argument("--min-crest", type=int, default=10, help="頂上の目標速度の下限 [km/h]")
    a = ap.parse_args()
    base = {c["name"]: max(c["target_kmh"], a.min_crest) for c in CFG["crests"]}
    ons = [v for v in ON if v >= a.min_on]
    crests = {k: [v for v in vs if v >= a.min_crest] for k, vs in CRESTS.items()}
    with multiprocessing.Pool() as pool:
        # 1 段目: 頂上の目標速度は今の値のまま、加速・停止の速度を総当たり
        jobs = [(on, on + d, base) for on in ons for d in SPAN]
        first = [(score(r, a.margin, a.fstart), args, r) for args, r in pool.map(run, jobs)]
        ok = sorted([x for x in first if x[0] is not None], key=lambda x: x[0])
        if not ok:
            sys.exit("制約を満たす組がありません（--margin を小さくしてください）")
        # 2 段目: 上位の加速・停止の組で、頂上の目標速度も変える
        top = [x[1][:2] for x in ok[:6]]
        jobs = [(on, off, {"S": s, "DUNLOP": d}) for on, off in top for s in crests["S"] for d in crests["DUNLOP"]]
        second = [(score(r, a.margin, a.fstart), args, r) for args, r in pool.map(run, jobs)]
    allres = sorted([x for x in first + second if x[0] is not None], key=lambda x: x[0])
    print("制約: 3 車両とも制限時間より %.0f 秒以上早い（時間は ×1/%.3f で補正）、加速 %d km/h 以上、頂上 %d km/h 以上" % (
        a.margin, RATIO, a.min_on, a.min_crest))
    print("目的: %s の燃料 ＋ %.2f ml × 始動回数" % (VARS[0]["name"], a.fstart))
    print("%4s %4s %4s %4s | %-30s | %s" % ("on", "off", "S", "DUN", "基準車両 時間 / 燃料 / 始動", "3 車両の余裕 [秒]"))
    seen = set()
    for sc, (on, off, tg), r in allres:
        key = (on, off, tg["S"], tg["DUNLOP"])
        if key in seen:
            continue
        seen.add(key)
        t, fuel, starts, _, limit = r[0]
        print("%4d %4d %4d %4d | %d:%04.1f / %5.2f ml / %2d 回 = %5.2f | %s" % (
            on, off, tg["S"], tg["DUNLOP"], t // 60, t % 60, fuel, starts, sc, " ".join("%4.0f" % (x[4] - x[0]) for x in r)))
        if len(seen) >= 15:
            break
    cur = run((CFG["on_kmh"], CFG["off_kmh"], {c["name"]: c["target_kmh"] for c in CFG["crests"]}))
    t, fuel, starts, _, limit = cur[1][0]
    print("今の設定 %d/%d km/h・頂上 %s: %d:%04.1f / %.2f ml / %d 回（余裕 %s 秒）" % (
        CFG["on_kmh"], CFG["off_kmh"], "/".join(str(c["target_kmh"]) for c in CFG["crests"]),
        t // 60, t % 60, fuel, starts, " ".join("%.0f" % (x[4] - x[0]) for x in cur[1])))


if __name__ == "__main__":
    main()
