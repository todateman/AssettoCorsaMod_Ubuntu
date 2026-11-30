#!/usr/bin/env python3
"""走行ルート（断面ごとの横位置）の最適化。

目的は「1 周の走行距離 ＋ 旋回抵抗を距離に換算したもの」を最小にすること。
制約は公式案内に合わせる: 直線は右側の車線内、折り返しは内側の平坦車線内。白線との余裕は車幅の半分＋0.4 m。
出力: data/line.json（横位置）
"""
import json
import math
import os
import sys

import numpy as np

from plan_common import HERE, course, load_params

MARGIN = 0.40           # 車体の端から白線までの余裕 [m]


def bounds(c):
    """断面ごとの横位置の下限・上限。M 線が右端で、左（外側）が正。"""
    half = load_params()["spec"]["width"] / 2 + MARGIN
    st = c.p["straight"]
    lo, hi = np.zeros(c.n), np.zeros(c.n)
    # 内側の白線（折り返しでは平坦車線の左端 −wi、直線では M 線）からの余裕は全区間で守る
    for i in range(c.n):
        lo[i] = -c.wi[i] + half
        hi[i] = lane_hi(c, i, half)
    # 折り返しでは、バンク車線との区分線（M 線）も越えない。平坦車線へ移る出入り口（幅が車幅＋余裕に足りない所と
    # その奥 10 m）だけは、区分線をまたぐことを許す
    wi = np.array(c.wi)
    narrow = wi <= 2 * half
    reach = np.zeros(c.n, bool)
    for k in range(-10, 11):
        reach |= np.roll(narrow, k)
    hi[~reach] = -half
    return lo, hi


def lane_hi(c, i, half):
    st = c.p["straight"]
    north = c.tan[i][0] * c.ux + c.tan[i][1] * c.uy > 0
    s = st["north"] if north else st["south"]
    return abs(s["right"] - s["lane"]) - half


class Geometry:
    def __init__(self, c):
        self.c, self.m, self.l = c, np.array(c.m), np.array(c.left)

    def points(self, t):
        return self.m + self.l * t[:, None]

    def curvature(self, t):
        p = self.points(t)
        a, b = np.roll(p, 2, 0), np.roll(p, -2, 0)
        u, w = p - a, b - p
        cross = u[:, 0] * w[:, 1] - u[:, 1] * w[:, 0]
        return 2 * cross / (np.linalg.norm(u, axis=1) * np.linalg.norm(w, axis=1) * np.linalg.norm(b - a, axis=1))

    def length(self, t):
        p = self.points(t)
        return np.linalg.norm(np.roll(p, -1, 0) - p, axis=1)

    def bank(self, t):
        """進行方向の左（外側）が高いときに正の横断勾配。"""
        c = self.c
        return np.array([(c.height(i, t[i] + 0.25) - c.height(i, t[i] - 0.25)) / 0.5 for i in range(c.n)])


def optimize(c, kc, v_turn=6.9, iters=200):
    """kc: 横加速度 a [m/s2] のときの旋回抵抗の減速度 = kc * a^2。距離に換算して足す。"""
    from scipy.optimize import minimize
    g = Geometry(c)
    lo, hi = bounds(c)
    # 4 m ごとの値を 3 次スプラインでつなぐ（細かい振動を防ぐ）
    from scipy.interpolate import CubicSpline
    knots = np.arange(0, c.n, 4)
    n = len(knots)
    E = np.zeros((c.n, n))
    for k in range(n):
        y = np.zeros(n + 1)
        y[k] = 1
        if k == 0:
            y[n] = 1
        E[:, k] = CubicSpline(np.append(knots, c.n), y, bc_type="periodic")(np.arange(c.n))
    c0 = 0.0352           # 直線での走行抵抗の減速度（AC の実測、25 km/h）

    # 各断面の項は前後数断面の横位置だけで決まるので、断面を色分けして正確に数値微分し、スプラインの節点へ写す
    colors = 16

    def terms(t):
        ds = g.length(t)
        k = g.curvature(t)
        drag = kc * (v_turn ** 2 * k) ** 2
        over = np.maximum(lo - t, 0) ** 2 + np.maximum(t - hi, 0) ** 2
        dk = np.roll(k, -1) - k
        return ds + drag / c0 * ds + 400.0 * over + 2.0e4 * dk ** 2

    tail = c.n - c.n % colors
    groups = [np.arange(col, tail, colors) for col in range(colors)] + [np.array([k]) for k in range(tail, c.n)]

    def grad_t(t, h=1e-5):
        gt = np.zeros(c.n)
        for idx in groups:
            d = np.zeros(c.n)
            d[idx] = h
            diff = (terms(t + d) - terms(t - d)) / (2 * h)
            # 影響は ±5 断面以内。間隔 16 断面なので隣の断面とは重ならない
            gt[idx] = sum(diff[(idx + k) % c.n] for k in range(-5, 6))
        return gt

    def fun(q):
        t = E @ q
        return terms(t).sum()

    def jac(q):
        return E.T @ grad_t(E @ q)

    def hess(q):
        # 横位置のヘッセ行列は ±6 断面の帯行列。勾配の差分を 16 断面おきにまとめて求める
        t, h = E @ q, 1e-4
        H = np.zeros((c.n, c.n))
        for idx in groups:
            d = np.zeros(c.n)
            d[idx] = h
            diff = (grad_t(t + d) - grad_t(t - d)) / (2 * h)
            for k in range(-7, 8):
                H[(idx + k) % c.n, idx] = diff[(idx + k) % c.n]
        H = E.T @ ((H + H.T) / 2) @ E
        return (H + H.T) / 2

    # 局所解があるので、出発点を変えて解き、いちばん良いものを採る
    wide = np.array(c.wi) > 2.0
    starts = [np.clip(np.array(c.offset), lo, hi), np.clip((lo + hi) / 2, lo, hi), np.where(wide, lo + 0.1, lo + 0.2), np.where(wide, lo + 0.6, lo + 0.4)]
    best = None
    for x in starts:
        q = np.linalg.lstsq(E, x, rcond=None)[0]
        r = minimize(fun, q, jac=jac, hess=hess, method="trust-exact", options={"maxiter": iters, "gtol": 2e-3, "initial_trust_radius": 0.3, "max_trust_radius": 3.0})
        t = E @ r.x
        print("  出発点ごとの結果: 勾配 %.4f 目的 %.4f 長さ %.3f m 内側の白線までの余裕 %.3f m（%d 回）" % (
            np.abs(r.jac).max(), r.fun, g.length(t).sum(), (t - (load_params()["spec"]["width"] / 2) + np.array(c.wi)).min(), r.nit), flush=True)
        if best is None or r.fun < best.fun:
            best = r
    r = best
    t = np.clip(E @ r.x, lo - 0.02, hi + 0.02)
    return t, r


def describe(c, t, label, kc):
    g = Geometry(c)
    ds, k = g.length(t), np.abs(g.curvature(t))
    lo, hi = bounds(c)
    ai = np.array(c.offset)
    print("%-10s 1 周 %.2f m（AI ライン比 %+.2f m）最小半径 %.1f m 横位置の逸脱 %.3f m  旋回 ∫κ²ds=%.4f" % (
        label, ds.sum(), ds.sum() - g.length(ai).sum(), 1 / k.max(), max(0, (lo - t).max(), (t - hi).max()), (k ** 2 * ds).sum()))


def main():
    kc = float(sys.argv[1]) if len(sys.argv) > 1 else 0.012
    c = course()
    t, r = optimize(c, kc)
    describe(c, np.array(c.offset), "AI ライン", kc)
    describe(c, t, "最適化", kc)
    print(r.message, r.nit)
    with open(os.path.join(HERE, "data", "line.json"), "w") as f:
        json.dump({"kc": kc, "offset": [round(float(v), 4) for v in t]}, f)


if __name__ == "__main__":
    main()
