#!/usr/bin/env python3
"""このコースの走行支援設定（EMC Logger）だけを作る（車両やほかのコースの設定には触れない）。

合図の設定は hurosiki/params.json の strategy.tracks（track = emc_motegi_west）にある。
作った設定で 10 周を机上で走らせ、見込みを表示する。

使い方: python3 make_strategies.py <出力フォルダ>
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(HERE)), "hurosiki", "tools"))
import make_strategy  # noqa: E402
from emc_common import load_params, variants  # noqa: E402
from build_layout import load_params as load_track  # noqa: E402


def main():
    p = load_params()
    track = load_track()
    cfg = next(t for t in p["strategy"]["tracks"] if t["track"] == track["track_id"])
    if cfg["start_m"] != track["positions"]["start_m"]:
        sys.exit("スタートの位置が hurosiki/params.json（%s m）と motegi/params.json（%s m）で違います" % (
            cfg["start_m"], track["positions"]["start_m"]))
    for var in variants(p):
        strategy, tr, car = make_strategy.make(p, cfg, var)
        with open(os.path.join(sys.argv[1], "%s_%s_%s.json" % (cfg["track"], cfg["layout"], var["car_id"])), "w", encoding="utf-8") as f:
            json.dump(strategy, f, ensure_ascii=False, indent=1)
        r = make_strategy.drive(strategy, tr, car)
        ratio = track["event"].get("desk_to_drive", 1.0)      # 実走との差の補正（未測定なら 1.0）
        total, limit = r["time"] / ratio, strategy["time_limit_s"]
        print("  %-24s 見込み %d:%02d / 制限 %d:%04.1f（余裕 %+.0f 秒）平均 %.1f km/h 燃料 %.1f ml（%.0f km/L）始動 %d 回%s" % (
            var["name"], total // 60, total % 60, limit // 60, limit % 60, limit - total, r["dist"] / total * 3.6,
            r["fuel"], r["dist"] / r["fuel"], r["starts"], "" if r["finished"] and total <= limit else "  ← 制限時間に間に合いません"))
        for c in strategy["crests"]:
            speeds = [lap.get(c["name"]) for lap in r["crests"] if c["name"] in lap]
            if speeds:
                print("    頂上 %-5s %4.0f m（%4.0f m から惰行、%4.0f m まで加速しない）通過 %.1f〜%.1f km/h" % (
                    c["name"], c["crest_m"], c["zone_start_m"], c["coast_end_m"], min(speeds), max(speeds)))


if __name__ == "__main__":
    main()
