#!/usr/bin/env python3
"""EMC Logger の合図で走らせた確認走行（もてぎ・鈴鹿）の録画から、全周の動画と短縮版を作る。末尾に結果と出典を付ける。

短縮版は 3 つの場面をつなぐ:
  1. 発進から最初の頂上の登りまで（鈴鹿はピットレーンからの合流と 1 周目の第 1・第 2 コーナー）。
     スタートから 100 m 以内に登りが始まるとき（もてぎの南端）は、次の頂上の登りまで
  2. 2 周目のまるごと 1 周（前の周の下りの速度のまま入る周。1 周目と比べられる）
  3. 最終周の最後の頂上の登りからゴール

使い方: make_emc_videos.py runs/<名前> 出力フォルダ [--offset-ms -40] [--workers 8]
"""
import argparse
import json
import os

import numpy as np

import make_videos as mv
import render_emc as re_

TRACKS = {
    "emc_suzuka_east": {
        "file": "suzuka_east", "title": "Honda エコマイレッジチャレンジ 鈴鹿 東コース",
        "official": "8 周 17,616 m（2026 鈴鹿大会 CN グループ I〜IV）",
        "notes": ["・スタート位置（ピットレーンの中）は車載映像と走行戦略書からの推定で、±30 m 程度の誤差があり得ます",
                  "・走行ライン: 縁石を踏まず、距離と旋回の抵抗が最小になるように計算したもの（1 周 2,189 m）"],
        "sources": ["・コース: rt_suzuka（Reboot Team）の東コースに、スタート・ゴール・走行ラインを追加（MOD のファイルは変更していません）",
                    "・2026 年 Honda エコ マイレッジ チャレンジ 第 39 回 鈴鹿大会 大会規則書（周回数・距離・規定時間）"],
    },
    "emc_motegi_west": {
        "file": "motegi_west_reverse", "title": "Honda エコマイレッジチャレンジ もてぎ 西コース・逆走",
        "official": "10 周 14,741.61 m（2026 もてぎ大会）",
        "notes": ["・スタート位置は車載映像と規則書のコース図からの推定で、±15 m 程度の誤差があり得ます",
                  "・走行ライン: 縁石を踏まず、距離と旋回の抵抗が最小になるように計算したもの（1 周 1,452 m）"],
        "sources": ["・コース: Tochigi Racing Ring v1.2（Mitja Bonca, URD）の西コースを逆回りにして使用（MOD のファイルは変更していません）",
                    "・2026 年 Honda エコ マイレッジ チャレンジ もてぎ大会 大会規則書（周回数・周長・規定時間）"],
    },
}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("run")
    ap.add_argument("out")
    ap.add_argument("--offset-ms", type=float, default=-40)
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--digest-only", action="store_true", help="全編は作り直さず、短縮版だけ作る")
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)
    tmp = os.path.join(a.out, "tmp")
    os.makedirs(tmp, exist_ok=True)
    D = re_.Data(a.run)
    cfg = TRACKS[D.plan["track"]]
    off = a.offset_ms / 1000
    r = D.res
    end = D.end_t + 5
    dist = D.race_m
    kml = dist / 1000 / (r["fuel_ml"] / 1000)
    tot = r["fuel_ml"] + r["starts"] * re_.FSTART
    s = D.strat
    lines = [(cfg["title"], 44, True), ("走行結果（Assetto Corsa での自動運転）", 40, True),
             ("%d 周 %.0f m　時間 %s（制限 %s、余裕 %.1f 秒）" % (D.laps, dist, re_.clock(r["time"]), re_.clock(D.limit), D.limit - r["time"]), 34, True),
             ("燃料 %.2f ml（%.0f km/L）　始動 %d 回　始動コスト込み %.2f ml" % (r["fuel_ml"], kml, r["starts"], tot), 34, True),
             ("走行支援の合図: %d km/h で加速、%d km/h で停止。頂上: %s" % (
                 s["on_kmh"], s["off_kmh"], "、".join("%s %d km/h" % (re_.label(c), c["target_kmh"]) for c in D.crests)), 28, False),
             ("", 16, False), ("条件と注意", 34, True),
             ("・車両 MOD: HUROSIKI（Motegi 2026）。AC には始動の遅れと失敗がなく、燃費は実車より良く出ます", 26, False),
             ("・大会の距離: %s。時間は大会の規定時間（平均 25 km/h）と比べています" % cfg["official"], 26, False)]
    lines += [(x, 26, False) for x in cfg["notes"]]
    lines += [("・カウルの開口部は車載動画と写真から読み取った近似です。他車なし・無風。大会の公式な記録ではありません", 26, False),
              ("", 16, False), ("出典", 34, True)] + [(x, 26, False) for x in cfg["sources"]]
    credit = os.path.join(tmp, "credit.mp4")
    mv.card(lines, credit, 10)
    body = os.path.join(tmp, "full.mp4")
    if not a.digest_only:
        print("全編", flush=True)
        re_.build(a.run, body, -3, end, off, a.workers)
        mv.concat([body, credit], os.path.join(a.out, cfg["file"] + "_full.mp4"))
    # 短縮版
    at = lambda st: float(np.interp(st, D.st, D.t))
    t_of_u = lambda u: float(np.interp(u, D.u, D.t))
    L = D.L
    # 最初の頂上の登りまで。スタートのすぐ先が登りのとき（もてぎの南端）は、次の頂上の登りまで
    ahead0 = sorted(re_.ahead(s["start_m"], c["zone_start_m"], L) for c in D.crests)
    first = next((x for x in ahead0 if x >= 100), ahead0[-1]) + 30
    lap2 = (D.u0 + 1, D.u0 + 2)               # 2 周目: 1 回目のゴール通過から 2 回目まで
    last = min(D.crests, key=lambda c: re_.ahead(c["zone_start_m"], 0, L))      # ゴールの手前で最後の登り
    back = re_.ahead(last["zone_start_m"], 0, L) + 30
    cuts = [(-3, at(first), "発進から 1 周目"),
            (t_of_u(lap2[0]) - 3, t_of_u(lap2[1]) + 3, "2 周目（1 周まるごと）"),
            (at(D.race_m - back), end, "最後の頂上からゴール")]
    parts = []
    for i, (t0, t1, lab) in enumerate(cuts):
        c = os.path.join(tmp, "c%d.mp4" % i)
        mv.card([("", 220, False), (lab, 72, True), ("%s 〜 %s" % (re_.clock(max(t0, 0), False), re_.clock(min(t1, D.end_t), False)), 44, False)], c, 2)
        p = os.path.join(tmp, "s%d.mp4" % i)
        print(lab, round(t0, 1), round(t1, 1), flush=True)
        re_.build(a.run, p, round(t0, 1), round(t1, 1), off, a.workers)
        parts += [c, p]
    mv.concat(parts + [credit], os.path.join(a.out, cfg["file"] + "_digest.mp4"))
    json.dump({"cuts": cuts, "offset_ms": a.offset_ms}, open(os.path.join(a.out, cfg["file"] + "_cuts.json"), "w"), ensure_ascii=False)


if __name__ == "__main__":
    main()
