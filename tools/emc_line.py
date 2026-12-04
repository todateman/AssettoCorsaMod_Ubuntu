#!/usr/bin/env python3
"""燃費の良い走行ライン（AI ライン）を、コース幅の中で求める（numpy だけを使う）。

車載映像のライン取り（コーナーは内側の縁石に寄せ、コーナーの間はまっすぐつなぐ）を、次の量の最小化として表す。

    1 周の走行距離 ＋ 旋回抵抗を距離に換算したもの

旋回抵抗は広島コースの AC の実測（hiroshima/autodrive/data/ac_fit.json）と同じ形で、
横加速度 a のときの減速度 kc·a² を、直線の走行抵抗の減速度 c0 との比で距離に換算する。
旋回速度 v は一定（大会の平均速度 25 km/h）とみなすので、旋回抵抗の項は曲率 κ の 2 乗に比例する:

    J = Σ |p[i+1] − p[i]|  ＋  β Σ κ[i]² ds,   β = kc·v⁴ / c0

点 p[i] = c[i] + t[i]·n[i]（c は基準線、n は左向きの単位ベクトル、t は横位置）で、t には
「コースの端から車体の半分 ＋ 余裕」の範囲の制約がある。縁石など踏みたくない路面（avoid）があれば、
その内側の端からも車体の半分 ＋ 余裕だけ離す（縁石を踏むとパンクやスピンの危険がある）。J は t について凸なので、
重み付き最小 2 乗の繰り返し（距離の項を 2 次式で上から押さえる）で、出発点によらない解が求まる。
"""
import math

import numpy as np

# 広島コースの AC の実測（hiroshima/autodrive/data/ac_fit.json の kc）と、直線の走行抵抗の減速度（25 km/h）
KC = 0.00587
C0 = 0.0352
V_TURN = 25 / 3.6


def resample(pts, left, right, step):
    """閉じた折れ線を step [m] おきに取り直す。pts は (x, y, z) の列、left/right は点ごとの左右の幅。"""
    p = np.asarray(pts, float)
    seg = np.linalg.norm(np.roll(p[:, [0, 2]], -1, 0) - p[:, [0, 2]], axis=1)
    cum = np.concatenate([[0.0], np.cumsum(seg)])
    n = max(int(round(cum[-1] / step)), 8)
    s = np.arange(n) * cum[-1] / n
    xp = np.concatenate([p, p[:1]])
    out = np.stack([np.interp(s, cum, xp[:, k]) for k in range(3)], 1)
    lw = np.interp(s, cum, np.append(left, left[0]))
    rw = np.interp(s, cum, np.append(right, right[0]))
    return out, lw, rw


def normals(p):
    """点ごとの左向きの単位ベクトル (nx, nz)（AC 座標は X=東、Z=南。進行方向 (fx, fz) の左は (fz, −fx)）。"""
    f = np.roll(p, -1, 0) - np.roll(p, 1, 0)
    f = f[:, [0, 2]] / np.linalg.norm(f[:, [0, 2]], axis=1)[:, None]
    return np.stack([f[:, 1], -f[:, 0]], 1)


def sample_triangles(tris, step=0.3):
    """三角形 [((x, y, z), (x, y, z), (x, y, z)), ...] の面を step [m] 以下の間隔の点で埋める（numpy の配列 N×3）。"""
    out = []
    for a, b, c in tris:
        a, b, c = np.asarray(a, float), np.asarray(b, float), np.asarray(c, float)
        m = int(math.ceil(max(np.linalg.norm(b - a), np.linalg.norm(c - a), np.linalg.norm(c - b)) / step)) + 1
        i, j = np.meshgrid(np.arange(m + 1), np.arange(m + 1))
        keep = i + j <= m
        u, w = i[keep] / m, j[keep] / m
        out.append(a + u[:, None] * (b - a) + w[:, None] * (c - a))
    return np.concatenate(out) if out else np.zeros((0, 3))


def avoid_bounds(c, nv, lw, rw, points, reach=3.0, height=2.5):
    """踏みたくない路面の点から、断面ごとの横位置の上限（左）・下限（右）を求める。無い断面は ±inf。

    点は最も近い断面とその前後の断面に割り当てる。コースの端の外 reach [m] まで・高さの差 height [m] までの点だけを見る
    （立体交差や、離れた別の区間の縁石を拾わないように）。点がコースの中心より左なら左の縁石、右なら右の縁石とみなし、
    その内側の端（中心にいちばん近い点）を返す。
    """
    n = len(c)
    left_edge = np.full(n, np.inf)
    right_edge = np.full(n, -np.inf)
    pts = np.asarray(points, float)
    centre = (lw - rw) / 2
    for k in range(0, len(pts), 4000):
        q = pts[k:k + 4000]
        d2 = (q[:, None, 0] - c[None, :, 0]) ** 2 + (q[:, None, 2] - c[None, :, 2]) ** 2
        near = np.argmin(d2, 1)
        for off in (-1, 0, 1):
            i = (near + off) % n
            lat = (q[:, 0] - c[i, 0]) * nv[i, 0] + (q[:, 2] - c[i, 2]) * nv[i, 1]
            ok = (lat < lw[i] + reach) & (lat > -rw[i] - reach) & (np.abs(q[:, 1] - c[i, 1]) < height)
            lft = ok & (lat >= centre[i])
            rgt = ok & (lat < centre[i])
            np.minimum.at(left_edge, i[lft], lat[lft])
            np.maximum.at(right_edge, i[rgt], lat[rgt])
    return left_edge, right_edge


def optimize(pts, left, right, half_width, step=2.0, kc=KC, c0=C0, v=V_TURN, iters=300, log=None, avoid=None):
    """基準線 pts（閉じた折れ線、AC 座標）と左右の幅から、燃費の良いラインを求める。

    avoid は踏みたくない路面（縁石など）の点の配列（N×3、sample_triangles の結果）。
    戻り値: (点の列 (x, y, z), 左の余裕, 右の余裕)。余裕はラインからコースの端まで（車体の分は含めない）。
    縁石があれば、縁石の内側の端までの余裕にする。half_width は車体の半分 ＋ 端との余裕 [m]。
    """
    c, lw, rw = resample(pts, left, right, step)
    n = len(c)
    nv = normals(c)
    if avoid is not None and len(avoid):
        le, re = avoid_bounds(c, nv, lw, rw, avoid)
        lw = np.minimum(lw, le)
        rw = np.minimum(rw, -re)
        if log:
            log("  縁石など: 左 %d 断面・右 %d 断面で、コースの端より内側に制約" % (np.isfinite(le).sum(), np.isfinite(re).sum()))
    lo = -rw + half_width          # 右端（t が負）
    hi = lw - half_width           # 左端
    bad = lo > hi                  # 車体が入らないほど狭い所は中央に固定
    mid = (lo + hi) / 2
    lo[bad] = hi[bad] = mid[bad]
    beta = kc * v ** 4 / c0
    h = step
    idx = np.arange(n)
    nxt, prv = (idx + 1) % n, (idx - 1) % n
    I = np.eye(n)
    # e[i] = p[i+1] − p[i] = e0[i] + (成分ごとの行列) t
    ex0 = c[nxt, 0] - c[:, 0]
    ez0 = c[nxt, 2] - c[:, 2]
    Mx = I[nxt] * nv[nxt, 0][:, None] - I * nv[:, 0][:, None]
    Mz = I[nxt] * nv[nxt, 1][:, None] - I * nv[:, 1][:, None]
    # d[i] = p[i+1] − 2p[i] + p[i−1]（曲率 κ ≈ |d| / h²、Σκ²ds = Σ|d|²/h³）
    dx0 = c[nxt, 0] - 2 * c[:, 0] + c[prv, 0]
    dz0 = c[nxt, 2] - 2 * c[:, 2] + c[prv, 2]
    Kx = I[nxt] * nv[nxt, 0][:, None] - 2 * I * nv[:, 0][:, None] + I[prv] * nv[prv, 0][:, None]
    Kz = I[nxt] * nv[nxt, 1][:, None] - 2 * I * nv[:, 1][:, None] + I[prv] * nv[prv, 1][:, None]
    g = beta / h ** 3
    Q2 = g * (Kx.T @ Kx + Kz.T @ Kz)
    b2 = g * (Kx.T @ dx0 + Kz.T @ dz0)
    t = np.clip(np.zeros(n), lo, hi)
    mu = 1.0e4
    active_lo = np.zeros(n, bool)
    active_hi = np.zeros(n, bool)
    for it in range(iters):
        ex, ez = ex0 + Mx @ t, ez0 + Mz @ t
        w = 1.0 / (2 * np.maximum(np.hypot(ex, ez), 1e-3))
        Q = Mx.T @ (Mx * w[:, None]) + Mz.T @ (Mz * w[:, None]) + Q2
        b = Mx.T @ (w * ex0) + Mz.T @ (w * ez0) + b2
        act = active_lo | active_hi
        Q = Q + np.diag(mu * act)
        target = np.where(active_lo, lo, np.where(active_hi, hi, 0.0))
        t_new = np.linalg.solve(Q, -b + mu * act * target)
        # 範囲を越えた点は次の回から端に押さえる。押さえた点は、ばねに抗って内側へ動いた（内向きの力がかかっている）なら外す
        new_lo = (t_new < lo - 1e-6) | (active_lo & (t_new <= lo))
        new_hi = (t_new > hi + 1e-6) | (active_hi & (t_new >= hi))
        if it >= 100:
            # 押さえた点の出し入れが行き来して終わらないことがあるので、100 回目からは外さない（範囲は守られる）
            new_lo |= active_lo
            new_hi |= active_hi
        change = np.abs(np.clip(t_new, lo, hi) - np.clip(t, lo, hi)).max()
        same = (new_lo == active_lo).all() and (new_hi == active_hi).all()
        active_lo, active_hi = new_lo, new_hi
        t = t_new
        if log and (it % 10 == 0 or (change < 1e-4 and same)):
            log("  繰り返し %2d: 横位置の変化 %.4f m、端に押さえた点 %d" % (it, change, (active_lo | active_hi).sum()))
        if change < 1e-4 and same and it > 5:
            break
    t = np.clip(t, lo, hi)
    p = c.copy()
    p[:, 0] += nv[:, 0] * t
    p[:, 2] += nv[:, 1] * t
    return [tuple(q) for q in p], list(lw - t), list(rw + t)


def cost(pts, kc=KC, c0=C0, v=V_TURN):
    """(1 周の距離, 旋回抵抗を距離に換算したもの, 最小半径) を返す（比較用）。"""
    p = np.asarray(pts, float)[:, [0, 2]]
    a, b = np.roll(p, 1, 0), np.roll(p, -1, 0)
    u, w = p - a, b - p
    cross = u[:, 0] * w[:, 1] - u[:, 1] * w[:, 0]
    k = 2 * cross / (np.linalg.norm(u, axis=1) * np.linalg.norm(w, axis=1) * np.linalg.norm(b - a, axis=1))
    ds = np.linalg.norm(w, axis=1)
    # 点の間隔が細かいと曲率の値が揺れるので、前後 5 点でならしてから使う
    ks = sum(np.roll(k, j) for j in range(-5, 6)) / 11
    return float(ds.sum()), float((kc * (v ** 2 * ks) ** 2 / c0 * ds).sum()), float(1 / max(np.abs(ks).max(), 1e-9))


if __name__ == "__main__":
    # 動作確認: 半径 50 m の円の中で、幅 10 m のコース
    th = np.linspace(0, 2 * math.pi, 315, endpoint=False)
    pts = [(50 * math.cos(a), 0.0, 50 * math.sin(a)) for a in th]
    out, l, r = optimize(pts, [5.0] * len(pts), [5.0] * len(pts), 0.7, log=print)
    print("1 周 %.1f m（中心線 %.1f m）" % (cost(out)[0], cost(pts)[0]))
