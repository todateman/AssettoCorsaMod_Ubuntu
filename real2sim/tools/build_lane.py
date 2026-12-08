#!/usr/bin/env python3
"""AC のオーバル（tochigi_racing_ring / circuit_oval）の上に、実走の走るラインを作る（build/lane.json）。

1. MOD の AI ラインに沿って 4 m ごとに横断面をとり、物理メッシュの高さから「バンクの始まり」
   （外から内へ見て、横断勾配が bank_slope 未満の平らな所が始まる位置）を求める
2. そこから区間ごとに決めた距離（params.json の lane.points）だけ内側を走るラインとする
3. 横位置をならし（±smooth_m）、1 m 間隔に取り直して、各点の高さと路面の種別を付ける

使い方: python3 build_lane.py      （1〜2 分。物理メッシュの三角形は build/physics_tris.npz に控える）
"""
import json
import math
import os

import numpy as np

import common as C


def bank_profile(p, H, ai, step=4.0):
    """AI ラインの距離 s ごとの、バンクの始まり（AI ラインから左 = 内側への距離）。見つからない所は NaN。"""
    lp = p["lane"]
    ds = np.arange(lp["scan_m"][0], lp["scan_m"][1], 0.25)
    S = np.arange(0, ai.length, step)
    bank = np.full(len(S), np.nan)
    for k, s in enumerate(S):
        q, lf = ai.at(s), ai.left(s)
        h = np.array([(lambda r: r[0] if r else np.nan)(H.at(q[0] + lf[0] * d, q[1] + lf[1] * d)) for d in ds])
        slope = np.gradient(h, ds)
        i0 = int(np.argmin(np.abs(ds)))
        for i in range(i0, len(ds) - 4):
            w = slope[i:i + 4]
            if not np.isnan(h[i:i + 4]).any() and np.all(np.abs(w) < lp["bank_slope"]):
                bank[k] = ds[i]
                break
    return S, bank


def main():
    p = C.load_params()
    B = C.motegi_layout()
    pts, _ = B.read_ai(os.path.join(C.source_dir(p), p["source"]["layout"], "ai", "fast_lane.ai"))
    ai = C.Loop([(q[0], q[2]) for q in pts])
    print("MOD の AI ライン: %d 点、1 周 %.1f m" % (ai.n, ai.length))
    H = C.Height(p)
    S, bank = bank_profile(p, H, ai)
    miss = np.isnan(bank)
    print("バンクの始まり: %d 断面のうち %d 断面で見つからず（前後から補間）" % (len(S), miss.sum()))
    idx = np.arange(len(S))
    bank[miss] = np.interp(idx[miss], idx[~miss], bank[~miss], period=len(S))
    pts_ = np.array(p["lane"]["points"], float)
    inside = np.interp(S, np.r_[pts_[:, 0], pts_[0, 0] + ai.length], np.r_[pts_[:, 1], pts_[0, 1]], period=ai.length)
    half = max(int(p["lane"]["smooth_m"] / (S[1] - S[0])), 1)
    lat = C.smooth_periodic(C.smooth_periodic(bank + inside, half), half)
    xz = ai.at(S) + ai.left(S) * lat[:, None]
    rough = C.Loop(xz)
    n = int(round(rough.length / p["lane"]["step_m"]))
    s1 = np.arange(n) * rough.length / n
    xz1 = rough.at(s1)
    ys, keys = [], []
    for q in xz1:
        r = H.at(q[0], q[1])
        ys.append(r[0] if r else float("nan"))
        keys.append(r[1] if r else "-")
    ys = np.array(ys)
    bad = np.isnan(ys)
    if bad.any():
        print("  路面の無い点が %d 個あります（高さは前後から補間）" % bad.sum())
        ys[bad] = np.interp(np.flatnonzero(bad), np.flatnonzero(~bad), ys[~bad], period=n)
    # どの点が MOD の AI ラインのどこに当たるか（区間の確認用）
    ai_s, _ = ai.project(xz1[::10])
    lane = C.Loop(xz1)
    # 曲率（最小半径の確認用）
    f = np.gradient(xz1, axis=0)
    ang = np.unwrap(np.arctan2(f[:, 1], f[:, 0]))
    curv = np.gradient(ang) / (lane.length / n)
    from collections import Counter
    os.makedirs(C.BUILD, exist_ok=True)
    with open(os.path.join(C.BUILD, "lane.json"), "w", encoding="utf-8") as fp:
        json.dump({"xz": np.round(xz1, 3).tolist(), "y": np.round(ys, 3).tolist(), "surface": keys,
                   "length": lane.length, "ai_s_every10": np.round(ai_s, 1).tolist(),
                   "bank_s": S.tolist(), "bank_m": np.round(bank, 2).tolist()}, fp)
    print("走るライン: 1 周 %.1f m（%d 点）、高低差 %.2f m、最小半径 %.0f m、路面 %s" % (
        lane.length, n, ys.max() - ys.min(), 1 / max(abs(curv).max(), 1e-6), dict(Counter(keys))))


if __name__ == "__main__":
    main()
