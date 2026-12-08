#!/usr/bin/env python3
"""実走の GPS の軌跡を AC の座標へ写す（build/registration.json、build/register.png）。

GPS の点（速度 min_kmh 以上）を、build_lane.py が作った走るラインに剛体変換（回転・平行移動）で当てはめる（ICP）。
ラインから outlier_m 以上離れた点（発進レーン・ゴールレーン）は当てはめに使わない。初めの回転は ±20° を 5° おきに試す。

ログの各行について、AC の座標・走るライン上の距離・横ずれも書き出す（build/track_real.npz）。

使い方: python3 register.py
"""
import json
import math
import os

import numpy as np
from PIL import Image, ImageDraw

import common as C


def rot(th):
    return np.array([[math.cos(th), math.sin(th)], [-math.sin(th), math.cos(th)]])


def icp(G, lane, th, T, out_m, iters=40):
    from scipy.spatial import cKDTree
    tree = cKDTree(lane.p)
    for _ in range(iters):
        X = G @ rot(th) + T
        d, i = tree.query(X)
        m = d < max(out_m, np.percentile(d, 50) * 3)
        A, B = G[m], lane.p[i[m]]
        # 線への距離で合わせるため、目標点を線分上の足に置き換える
        s, _ = lane.project(X[m], near=lane.cum[i[m]], window=8)
        B = lane.at(s)
        ma, mb = (A @ rot(th)).mean(0), B.mean(0)
        H = ((A @ rot(th)) - ma).T @ (B - mb)
        U, _, Vt = np.linalg.svd(H)
        R = U @ Vt
        if np.linalg.det(R) < 0:
            Vt[-1] *= -1
            R = U @ Vt
        th += math.atan2(R[0, 1], R[0, 0])
        T = mb - (A @ rot(th)).mean(0)
    X = G @ rot(th) + T
    d, _ = tree.query(X)
    return th, T, d


def main():
    p = C.load_params()
    rp = p["register"]
    log = C.Log(C.media(p, p["log"]))
    lane = C.load_lane()["loop"]
    use = log.gnss & (log.kmh >= rp["min_kmh"])
    G = C.gnss_local(p, log.lat[use], log.lng[use])
    best = None
    for th0 in np.radians(np.arange(-20, 21, 5)):
        T0 = lane.p.mean(0) - (G @ rot(th0)).mean(0)
        th, T, d = icp(G, lane, th0, T0, rp["outlier_m"], iters=15)
        if best is None or np.median(d) < best[0]:
            best = (float(np.median(d)), th, T)
    th, T, d = icp(G, lane, best[1], best[2], rp["outlier_m"], iters=40)
    inl = d < rp["outlier_m"]
    print("当てはめ: 回転 %.2f°、平行移動 (%.1f, %.1f) m、ラインまでの距離 中央値 %.2f m・95%% %.2f m（%d 点中 %d 点を使用）" % (
        math.degrees(th), T[0], T[1], np.median(d[inl]), np.percentile(d[inl], 95), len(d), inl.sum()))

    # ログの全行: AC の座標・ライン上の距離・横ずれ（GPS の無い行は NaN）
    xz = np.full((log.n, 2), np.nan)
    xz[log.gnss] = C.gnss_local(p, log.lat[log.gnss], log.lng[log.gnss]) @ rot(th) + T
    s = np.full(log.n, np.nan)
    e = np.full(log.n, np.nan)
    k = np.flatnonzero(log.gnss)
    ss, ee = lane.project(xz[k])
    s[k], e[k] = ss, ee
    # 走行方向がラインの向きと同じか（2 秒おきに見て、走行中に s が増えるか）
    mv = k[log.kmh[k] > 15][::20]
    ds = np.diff(s[mv])
    ds = (ds + lane.length / 2) % lane.length - lane.length / 2
    forward = float(np.median(ds)) > 0
    print("走行方向: ラインの向きと%s" % ("同じ" if forward else "逆"))
    if not forward:
        raise SystemExit("走行方向がラインの向きと逆です。MOD の AI ラインの向きを確かめてください")
    on = np.abs(e) < rp["outlier_m"]
    print("周回中の横ずれ（左 = 内側が正）: 中央値 %+.2f m、σ %.2f m" % (np.nanmedian(e[on]), np.nanstd(e[on])))
    line, cl = real_line(p, log, lane, s, e, on, xz)
    with open(os.path.join(C.BUILD, "registration.json"), "w", encoding="utf-8") as f:
        json.dump({"rotation_rad": th, "rotation_deg": math.degrees(th), "translation": [float(T[0]), float(T[1])],
                   "median_m": float(np.median(d[inl])), "p95_m": float(np.percentile(d[inl], 95)),
                   "points": int(inl.sum()), "forward": forward, "control_line_lane_s": cl,
                   "lateral_median_m": float(np.nanmedian(e[on])), "lateral_sigma_m": float(np.nanstd(e[on]))}, f, indent=1)
    # ログの各行の、実車のライン上の距離（0 = ロガーのコントロールライン）と横ずれ
    rs = np.full(log.n, np.nan)
    re_ = np.full(log.n, np.nan)
    rs[k], re_[k] = line.project(xz[k])
    np.savez(os.path.join(C.BUILD, "track_real.npz"), t=log.t, xz=xz, s=rs, e=re_)
    draw(line, xz, os.path.join(C.BUILD, "register.png"))


def real_line(p, log, lane, s, e, on, pos):
    """実車が走ったライン: 走るライン（コースウォークの値）に、周回中の横ずれの中央値（位置ごと、ならしたもの）を足す。

    はみ出す所は、路面の端から edge_margin_m 内側に収める。距離 0 はロガーのコントロールライン
    （ラップ数が増えた位置の中央値）。build/real_line.json に書き出し、Loop を返す。
    """
    rp = p["register"]
    nb = int(lane.length // rp["bin_m"])
    edges = np.linspace(0, lane.length, nb + 1)
    med = np.full(nb, np.nan)
    for b in range(nb):
        m = on & (s >= edges[b]) & (s < edges[b + 1])
        if m.sum() >= 5:
            med[b] = np.median(e[m])
    idx = np.arange(nb)
    med[np.isnan(med)] = np.interp(idx[np.isnan(med)], idx[~np.isnan(med)], med[~np.isnan(med)], period=nb)
    half = max(int(rp["smooth_m"] / rp["bin_m"]), 1)
    med = C.smooth_periodic(C.smooth_periodic(med, half), half)
    centers = (edges[:-1] + edges[1:]) / 2
    sl = np.arange(0, lane.length, 1.0)
    off = np.interp(sl, centers, med, period=lane.length)
    xz = lane.at(sl) + lane.left(sl) * off[:, None]
    # 路面に収める（横へ 0.25 m ずつ、ラインの方へ戻す）
    H = C.Height(p)
    fixed = 0
    for i in range(len(sl)):
        lf = lane.left(sl[i])
        for k in range(80):
            ok = all(H.at(*(xz[i] + lf * sgn * rp["edge_margin_m"])) for sgn in (-1, 1))
            if ok:
                break
            xz[i] -= lf * np.sign(off[i]) * 0.25
            fixed += k == 0
    if fixed:
        print("  路面の端からはみ出す %d 点をラインの方へ寄せました" % fixed)
    # 距離 0 をロガーのコントロールライン（ラップ数が増えた行の位置）にする
    rough = C.Loop(xz)
    ch = np.flatnonzero(np.diff(log.lap) > 0) + 1
    ch = [i for i in ch if log.gnss[i] and log.kmh[i] > 5]
    cs, _ = rough.project(pos[ch])
    cs = np.angle(np.mean(np.exp(1j * cs / rough.length * 2 * np.pi))) / (2 * np.pi) * rough.length % rough.length
    n = int(round(rough.length))
    s1 = (cs + np.arange(n) * rough.length / n) % rough.length
    xz1 = rough.at(s1)
    ys, keys = [], []
    for q in xz1:
        r = H.at(q[0], q[1])
        ys.append(r[0] if r else float("nan"))
        keys.append(r[1] if r else "-")
    ys = np.array(ys)
    bad = np.isnan(ys)
    if bad.any():
        ys[bad] = np.interp(np.flatnonzero(bad), np.flatnonzero(~bad), ys[~bad], period=n)
    line = C.Loop(xz1)
    from collections import Counter
    with open(os.path.join(C.BUILD, "real_line.json"), "w", encoding="utf-8") as f:
        json.dump({"xz": np.round(xz1, 3).tolist(), "y": np.round(ys, 3).tolist(), "surface": keys,
                   "length": line.length, "lane_s_of_zero": float(cs)}, f)
    print("実車のライン: 1 周 %.1f m（コースウォークの値の線 %.1f m、ロガーの 1 周 約 2,387 m）、高低差 %.2f m、路面 %s" % (
        line.length, lane.length, ys.max() - ys.min(), dict(Counter(keys))))
    print("  ロガーのコントロールライン: 走るラインの %.1f m（%d 回の通過）" % (cs, len(ch)))
    return line, float(cs)



def draw(lane, xz, path, sc=1.5, pad=30):
    """走るライン（黒）と GPS の軌跡（赤）の上面図。"""
    q = np.r_[lane.p, xz[~np.isnan(xz[:, 0])]]
    lo = q.min(0) - pad
    size = ((q.max(0) + pad - lo) * sc).astype(int)
    im = Image.new("RGB", tuple(size), "white")
    d = ImageDraw.Draw(im)
    f = lambda a: [tuple(((r - lo) * sc).tolist()) for r in a]
    d.line(f(np.r_[lane.p, lane.p[:1]]), fill=(0, 0, 0), width=3)
    ok = ~np.isnan(xz[:, 0])
    d.line(f(xz[ok]), fill=(230, 0, 0), width=1)
    im.save(path)


if __name__ == "__main__":
    main()
