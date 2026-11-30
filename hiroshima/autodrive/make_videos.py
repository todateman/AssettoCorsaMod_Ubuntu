#!/usr/bin/env python3
"""録画から、全 8 周の動画と短縮版（発進・4 周目・ゴール）を作る。末尾に結果と出典を付ける。

使い方: make_videos.py runs/main 出力フォルダ --offset-ms -36
"""
import argparse
import json
import os
import subprocess

from PIL import Image

import render_overlay as ro
from plan_common import HERE

V = ["-c:v", "h264_nvenc", "-preset", "p5", "-rc", "vbr", "-cq", "25", "-b:v", "0", "-pix_fmt", "yuv420p", "-r", "60", "-g", "120"]
A = ["-c:a", "aac", "-b:a", "160k", "-ar", "48000", "-ac", "2"]


def card(lines, path, sec):
    png = path + ".png"
    bg = Image.new("RGBA", (1920, 1080), (8, 12, 18, 255))
    Image.alpha_composite(bg, ro.credit(lines)).convert("RGB").save(png)
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-loop", "1", "-t", str(sec), "-i", png, "-f", "lavfi", "-t", str(sec), "-i",
                    "anullsrc=r=48000:cl=stereo"] + V + A + ["-shortest", path], check=True)
    os.remove(png)


def concat(parts, out):
    lst = out + ".txt"
    open(lst, "w").writelines("file '%s'\n" % os.path.abspath(p) for p in parts)
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "concat", "-safe", "0", "-i", lst, "-c", "copy", "-movflags", "+faststart", out], check=True)
    os.remove(lst)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("run")
    ap.add_argument("out")
    ap.add_argument("--offset-ms", type=float, required=True)
    ap.add_argument("--workers", type=int, default=8)
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)
    tmp = os.path.join(a.out, "tmp")
    os.makedirs(tmp, exist_ok=True)
    D = ro.Data(a.run)
    frame = os.path.join(HERE, "assets/cowl.png")
    off = a.offset_ms / 1000
    res = json.load(open(os.path.join(HERE, "data/result.json")))
    m, b = res["main"], res.get("baseline")
    end = D.end_t + 5
    lines = [("走行結果（Assetto Corsa での自動運転）", 52, True),
             ("8 周 %.0f m　時間 %s（制限 %s、余裕 %.1f 秒）" % (m["dist_m"], ro.clock(m["time_s"]), ro.clock(D.limit), m["margin_to_limit_s"]), 36, True),
             ("燃料 %.2f ml（%.0f km/L）　始動 %d 回　始動コスト込み %.2f ml（%.0f km/L）" % (
                 m["fuel_ml"], m["km_per_l"], m["starts"], m["fuel_with_start_cost_ml"], m["km_per_l_with_start_cost"]), 36, True)]
    if b:
        lines.append(("比較: 現行の合図 %s　%.2f ml（%.0f km/L）　始動 %d 回　始動コスト込み %.2f ml" % (
            ro.clock(b["time_s"]), b["fuel_ml"], b["km_per_l"], b["starts"], b["fuel_with_start_cost_ml"]), 32, False))
    lines += [("", 20, False), ("条件と注意", 36, True),
              ("・車両 MOD: HUROSIKI（Motegi 2026）。AC の走行抵抗は実走同定値の約 0.81〜0.91 倍で、燃費は実車より良く出ます", 28, False),
              ("・始動コスト 0.05 ml/回 は実走ログからの推定値（精度は低い）。AC には始動の遅れと失敗がありません", 28, False),
              ("・カウルの開口部は車載動画と写真から読み取った近似です。目の高さは約 0.3 m（仕様書の三面図をもとにした推定）", 28, False),
              ("・他車なし・無風・気温 25℃。大会の公式な記録ではありません", 28, False), ("", 20, False), ("出典", 36, True),
              ("・国土地理院 地理院タイル（標高タイル DEM1A、全国最新写真（シームレス））を加工して作成", 28, False),
              ("・© OpenStreetMap contributors（ODbL 1.0）", 28, False)]
    credit = os.path.join(tmp, "credit.mp4")
    card(lines, credit, 10)
    body = os.path.join(tmp, "full.mp4")
    print("全編", flush=True)
    ro.build(a.run, body, -3, end, off, a.workers, frame)
    concat([body, credit], os.path.join(a.out, "hiroshima_full.mp4"))
    # 短縮版: 発進〜2 回目の加速のあと、4 周目、最後の惰行とゴール
    n, s0 = D.n, D.s0
    import numpy as np
    at = lambda st: float(np.interp(st, D.st, D.t))
    cuts = [(-3, at(D.bursts[1]["off_pos"] + 25), "発進と最初の折り返し"), (at(3 * n - s0 - 40), at(4 * n - s0 + 12), "4 周目（代表的な 1 周）"),
            (at(D.bursts[-1]["on"] - 20), end, "最後の加速からゴール")]
    parts = []
    for i, (t0, t1, label) in enumerate(cuts):
        c = os.path.join(tmp, "c%d.mp4" % i)
        card([("", 220, False), (label, 72, True), ("%s 〜 %s" % (ro.clock(max(t0, 0), False), ro.clock(min(t1, D.end_t), False)), 44, False)], c, 2)
        p = os.path.join(tmp, "s%d.mp4" % i)
        print(label, round(t0, 1), round(t1, 1), flush=True)
        ro.build(a.run, p, round(t0, 1), round(t1, 1), off, a.workers, frame)
        parts += [c, p]
    concat(parts + [credit], os.path.join(a.out, "hiroshima_digest.mp4"))


if __name__ == "__main__":
    main()
