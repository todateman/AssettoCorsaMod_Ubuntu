#!/usr/bin/env python3
"""実車の車載動画（カウル上カメラ）から、カメラの位置・向き・レンズを求める。

使い方: python3 tools/fit_cowl_camera.py <動画> [--out 結果.json] [--work 作業フォルダ]

もてぎの決勝（2026-10-25）の動画 REC_261025-123458-000120F.TS（ドライブレコーダー Vsysto F9、1920x1080）
に合わせてある。直線を拾うフレームの時刻と、その直線のおおよその位置（LINES_*）は、この動画のものなので、
別の動画で使うときは書き換える。必要なもの: ffmpeg、numpy、scipy、Pillow。数分かかる。

求め方:
  1. 0.5 秒ごとに 2 秒間隔で 150 枚を取り出し、画素ごとの中央値と変動を求める。車体はカメラと一緒に動くので
     変動が小さい。変動の小さい所と、青・黄色の所から、車体の上側の輪郭（前輪のポッドと、ポッドの間の縁）を取る
  2. 壁の上端・下端・フェンスの支柱など、実物が直線の物の縁を拾う（レンズの歪みを決める）
  3. 3D モデル（scan_model の外板と窓）を、カメラの位置・向き・レンズ（Kannala-Brandt の魚眼モデル）で写し、
     輪郭が合い、直線がまっすぐになり、ホームストレートの消失点が水平になるように最小二乗で合わせる。
     輪郭だけでは焦点距離と前後の位置が打ち消し合うので、消失点（壁と路面の線が集まる点）で下向きの角度を決める
"""
import argparse
import json
import math
import os
import subprocess
import sys
import tempfile
from multiprocessing import Pool

import numpy as np
from PIL import Image
from scipy.ndimage import (binary_fill_holes, binary_opening, gaussian_filter, label,
                           uniform_filter)
from scipy.optimize import least_squares

HERE = os.path.dirname(os.path.abspath(__file__))
SCAN = os.path.join(os.path.dirname(HERE), "scan_model")
CX, CY = 960.0, 540.0                     # 画像の中心（主点）[px]
FOCALS = (1150, 1250, 1325, 1400, 1475, 1550, 1650, 1800)   # 試す焦点距離 [px]

# 直線を拾うフレームの時刻 [s] と、直線のおおよその位置（1920x1080 の画素）
T_STRAIGHT = 60      # ホームストレート（右の白い壁と左のオレンジの壁。走る向きに平行）
T_FENCE = 280        # 左のフェンスの支柱と木の壁
LINES_STRAIGHT = {   # 名前: (列の範囲, 探す行の下限・上限の式, 縁の向き, 使う量)
    "wall_bottom": ((1010, 1915), lambda c: 330 + (c - 1000) * 0.05, lambda c: 345 + (c - 1000) * 0.09, -1, "gray"),
    "wall_top": ((1010, 1915), lambda c: 312 - (c - 1000) * 0.03, lambda c: 335 - (c - 1000) * 0.01, 1, "gray"),
    "orange_top": ((5, 900), lambda c: 340 + (900 - c) * 0.07, lambda c: 365 + (900 - c) * 0.13, 1, "red"),
}
PARALLEL = ("wall_bottom", "wall_top", "orange_top")   # 走る向きに平行な線（消失点に使う）
POSTS = [((216, 25), (183, 292)), ((390, 45), (361, 298)), ((503, 105), (483, 295)), ((577, 145), (564, 295))]
FENCE_WALL_TOP = ((10, 660), lambda x: 305 + x * 25 / 670)


# ---------------------------------------------------------------- 画像から

def frames(video, work):
    seq = os.path.join(work, "seq")
    os.makedirs(seq, exist_ok=True)
    if not os.listdir(seq):
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", video, "-vf", "fps=0.5,scale=960:540", "-q:v", "3",
                        os.path.join(seq, "s%03d.jpg")], check=True)
    out = {}
    for t in (T_STRAIGHT, T_FENCE):
        p = os.path.join(work, "f%d.png" % t)
        if not os.path.exists(p):
            subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", str(t), "-i", video, "-frames:v", "1", p], check=True)
        out[t] = np.asarray(Image.open(p).convert("RGB"), dtype=np.float32)
    a = np.stack([np.asarray(Image.open(os.path.join(seq, n)), dtype=np.float32) for n in sorted(os.listdir(seq))])
    med = np.median(a, 0)
    sd = np.sqrt(((a - med) ** 2).mean(0).sum(-1))
    return med, sd, out


def outline(med, sd):
    """車体の上側の輪郭（1920x1080 の画素）。ポッドは「変動が小さいか青い所」、ポッドの間は色で取る。"""
    r, g, b = med[..., 0], med[..., 1], med[..., 2]
    blue = (b > r + 25) & (b > g + 15)
    yellow = (r > 150) & (g > 150) & (b < 140)
    mask = blue | (yellow & (np.abs(r - g) < 50)) | (uniform_filter(sd, 5) < 30)
    mask = binary_opening(mask, iterations=2)
    lab, n = label(mask)
    keep = np.zeros(n + 1, bool)
    keep[np.unique(lab[-1])] = True       # 画面の下端につながる部分（車体）だけ
    keep[0] = False
    mask = binary_fill_holes(keep[lab])
    colour = blue | yellow
    pts = []
    for c in range(0, 960, 4):
        if 372 <= c <= 582:        # ポッドの間: 中央の面の奥の縁（路面も変動が小さいので色だけで取る）
            rr = np.nonzero(colour[240:310, c])[0]
            if len(rr):
                pts.append((c, 240 + rr[0]))
        elif c < 352 or c > 600:   # ポッドと左右の窓
            rr = np.nonzero(mask[:, c])[0]
            if len(rr):
                pts.append((c, rr[0]))
    return np.array(pts, float) * 2 + 1


def straight_lines(fr_s, fr_f):
    lines = {}
    gray = gaussian_filter(fr_s.mean(-1), 1.5)
    red = gaussian_filter(fr_s[..., 0] - fr_s[..., 2], 1.5)
    for name, ((c0, c1), lo, hi, sign, src) in LINES_STRAIGHT.items():
        g = np.diff(gray if src == "gray" else red, axis=0)
        pts = []
        for c in range(c0, c1, 15):
            a, b_ = int(lo(c)), int(hi(c))
            seg = sign * g[a:b_, c]
            k = int(np.argmax(seg))
            if seg[k] < 4 or k in (0, len(seg) - 1):
                continue
            p, q, s = seg[k - 1], seg[k], seg[k + 1]
            pts.append((c, a + k + 0.5 * (p - s) / (p - 2 * q + s) + 0.5))
        lines[name] = np.array(pts)
    gray = gaussian_filter(fr_f.mean(-1), 1.2)
    for i, (p0, p1) in enumerate(POSTS):      # 支柱（空を背にした暗い線）の中心
        pts = []
        for y in np.arange(p0[1], p1[1], 6):
            xg = p0[0] + (p1[0] - p0[0]) * (y - p0[1]) / (p1[1] - p0[1])
            c0 = int(xg) - 14
            prof = gray[int(y), c0:c0 + 29]
            dark = np.clip(np.median(prof) - prof, 0, None)
            dark[dark < 0.4 * dark.max()] = 0
            if dark.max() >= 15:
                pts.append((c0 + (dark * np.arange(len(prof))).sum() / dark.sum(), y + 0.5))
        lines["post%d" % i] = np.array(pts)
    gy = np.diff(gray, axis=0)
    (x0, x1), yfun = FENCE_WALL_TOP
    pts = []
    for x in range(x0, x1, 10):
        yg = int(yfun(x))
        seg = -gy[yg - 10:yg + 10, x]
        k = int(np.argmax(seg))
        if seg[k] < 4 or k in (0, len(seg) - 1):
            continue
        p, q, s = seg[k - 1], seg[k], seg[k + 1]
        pts.append((x, yg - 10 + k + 0.5 * (p - s) / (p - 2 * q + s) + 0.5))
    lines["fence_wall_top"] = np.array(pts)
    return lines


# ---------------------------------------------------------------- カメラのモデル

def rot(yaw, pitch, roll):
    """列 = カメラの前・左・上（車両座標 +X 前, +Y 左, +Z 上）。pitch > 0 で上向き、yaw > 0 で左向き。"""
    cy, sy, cp, sp, cr, sr = math.cos(yaw), math.sin(yaw), math.cos(pitch), math.sin(pitch), math.cos(roll), math.sin(roll)
    rz = np.array([[cy, -sy, 0], [sy, cy, 0], [0, 0, 1]])
    ry = np.array([[cp, 0, -sp], [0, 1, 0], [sp, 0, cp]])
    rx = np.array([[1, 0, 0], [0, cr, -sr], [0, sr, cr]])
    return rz @ ry @ rx


def project(p, q):
    """q = [x, y, z, yaw, pitch, roll, f, k1, k2]。Kannala-Brandt: 像の半径 = f·θ(1 + k1θ² + k2θ⁴)。"""
    c = (p - q[:3]) @ rot(*q[3:6])
    ok = c[:, 0] > 0.12
    a, b = -c[:, 1] / c[:, 0], -c[:, 2] / c[:, 0]
    r = np.hypot(a, b) + 1e-12
    th = np.arctan(r)
    td = th * (1 + q[7] * th ** 2 + q[8] * th ** 4)
    return CX + q[6] * td * a / r, CY + q[6] * td * b / r, ok


def unproject(u, v, lens):
    f, k1, k2 = lens
    a, b = (u - CX) / f, (v - CY) / f
    td = np.hypot(a, b) + 1e-12
    th = td.copy()
    for _ in range(20):
        th -= (th * (1 + k1 * th ** 2 + k2 * th ** 4) - td) / (1 + 3 * k1 * th ** 2 + 5 * k2 * th ** 4)
    s = np.tan(th) / td
    ray = np.stack([a * s, b * s, np.ones_like(a)], 1)
    return ray / np.linalg.norm(ray, axis=1, keepdims=True)


def line_px(p, lens):
    """直線上の点の光線が一平面に乗るか。平面からのずれを、その場所の像の倍率で画素に換算する。"""
    f, k1, k2 = lens
    ray = unproject(p[:, 0], p[:, 1], lens)
    n = np.linalg.svd(ray)[2][-1]
    ang = ray @ n
    t = n - ang[:, None] * ray
    t /= np.linalg.norm(t, axis=1, keepdims=True)
    th = np.arccos(np.clip(ray[:, 2], -1, 1))
    rad = np.stack([ray[:, 0], ray[:, 1], np.zeros(len(ray))], 1)
    rad /= np.linalg.norm(rad, axis=1, keepdims=True) + 1e-12
    e_th = np.stack([np.cos(th) * rad[:, 0], np.cos(th) * rad[:, 1], -np.sin(th)], 1)
    m_rad = f * (1 + 3 * k1 * th ** 2 + 5 * k2 * th ** 4)
    m_tan = f * th * (1 + k1 * th ** 2 + k2 * th ** 4) / np.maximum(np.sin(th), 1e-9)
    tr = (t * e_th).sum(1)
    return np.arcsin(np.clip(ang, -1, 1)) * np.sqrt((tr * m_rad) ** 2 + (1 - tr ** 2).clip(0) * m_tan ** 2)


def model_points():
    """外板と窓の、輪郭になりうる部分（前寄り・高い所）の三角形の中に点をばらまく。"""
    rng = np.random.default_rng(0)
    pts = []
    for name in ("skin", "glass"):
        d = np.load(os.path.join(SCAN, name + ".npz"))
        tri = d["v"].astype(np.float64)[d["f"]]
        tri = tri[(tri[:, :, 0].max(1) > -0.6) & (tri[:, :, 2].max(1) > 0.25)]
        w = rng.dirichlet([1, 1, 1], size=(len(tri), 3))
        pts.append(np.einsum("tnk,tkd->tnd", w, tri).reshape(-1, 3))
    return np.concatenate(pts)


# ---------------------------------------------------------------- 合わせ込み（Pool の子でも使うのでモジュールの値に置く）

G = {}


def sil_res(q):
    u, v, ok = project(G["P"], q)
    u, v = u[ok], v[ok]
    inside = (u >= 0) & (u < 1920)
    top = np.full(960, 1e4)
    np.minimum.at(top, (u[inside] / 2).astype(int), v[inside])
    top = np.minimum(np.minimum(top, np.r_[top[1:], 1e4]), np.r_[1e4, top[:-1]])
    obs = G["obs"]
    return np.clip(top[np.round(obs[:, 0] / 2).astype(int)] - obs[:, 1], -200, 200)


def lines_res(lens):
    return np.concatenate([line_px(p, lens) for p in G["lines"].values()])


def vp_elevation(q):
    """走る向きに平行な線の消失点の仰角 [deg]（車両座標で水平なら 0）。"""
    normals = [np.linalg.svd(unproject(G["lines"][k][:, 0], G["lines"][k][:, 1], q[6:9]))[2][-1] for k in PARALLEL]
    d = np.linalg.svd(np.array(normals))[2][-1]
    d = d if d[2] > 0 else -d
    r = rot(*q[3:6])
    vec = d[2] * r[:, 0] - d[0] * r[:, 1] - d[1] * r[:, 2]
    return math.degrees(math.asin(vec[2] / np.linalg.norm(vec)))


def fit_one(f):
    """焦点距離 f で: 直線から歪みを決め、輪郭から位置・向きを探し、最後に歪みも含めて消失点つきで合わせる。"""
    k = least_squares(lambda c: lines_res([f, *c]), [0.2, 0.0], x_scale=[0.05, 0.02], loss="soft_l1", f_scale=1.5).x
    best = None
    for x0 in (-0.5, -0.2, 0.1, 0.35):
        for z0 in (0.56, 0.64):
            r = least_squares(lambda c: sil_res(np.r_[c, f, k]), [x0, 0, z0, 0, -0.2, 0], loss="soft_l1", f_scale=4.0,
                              diff_step=2e-3, x_scale=[0.05, 0.02, 0.02, 0.02, 0.02, 0.02], max_nfev=150)
            if best is None or r.cost < best.cost:
                best = r

    def res(c):
        q = np.r_[c[:6], f, c[6:]]
        return np.concatenate([sil_res(q), 2.0 * lines_res(q[6:9]), [20.0 * vp_elevation(q)]])
    r = least_squares(res, np.r_[best.x, k], loss="soft_l1", f_scale=3.0, diff_step=2e-3,
                      x_scale=[0.05, 0.02, 0.02, 0.02, 0.02, 0.02, 0.05, 0.05], max_nfev=300)
    q = np.r_[r.x[:6], f, r.x[6:]]
    return f, q, r.cost


def init_worker(P, obs, lines):
    G.update(P=P, obs=obs, lines=lines)


def angle_of(px, lens):
    f, k1, k2 = lens
    td = th = px / f
    for _ in range(50):
        th -= (th * (1 + k1 * th ** 2 + k2 * th ** 4) - td) / (1 + 3 * k1 * th ** 2 + 5 * k2 * th ** 4)
    return math.degrees(th)


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("video")
    ap.add_argument("--out", default="cowl_camera.json")
    ap.add_argument("--work", default=None, help="取り出したフレームを置くフォルダ（既定: 一時フォルダ）")
    a = ap.parse_args()
    work = a.work or tempfile.mkdtemp(prefix="cowl_")
    os.makedirs(work, exist_ok=True)
    print("フレームを取り出しています:", work, flush=True)
    med, sd, fr = frames(a.video, work)
    obs = outline(med, sd)
    lines = straight_lines(fr[T_STRAIGHT], fr[T_FENCE])
    print("輪郭 %d 点、直線 %d 本（%d 点）" % (len(obs), len(lines), sum(len(p) for p in lines.values())), flush=True)
    P = model_points()
    init_worker(P, obs, lines)
    results = []
    with Pool(min(len(FOCALS), os.cpu_count() or 1), initializer=init_worker, initargs=(P, obs, lines)) as pool:
        for f, q, cost in pool.imap(fit_one, FOCALS):
            e = sil_res(q)
            print("f=%4d 残差 %6.0f 輪郭のずれ(中央値) %4.1f px 消失点の仰角 %+.2f° | 位置 %.3f %.3f %.3f 向き yaw %+.2f° pitch %+.2f° roll %+.2f°"
                  % (f, cost, np.median(abs(e)), vp_elevation(q), *q[:3], *np.degrees(q[3:6])), flush=True)
            results.append((cost, q))
    # 残差の小さい 3 つの平均（焦点距離と前後の位置は残差の谷に沿って動くので、谷の底の付近をならす）
    results.sort(key=lambda t: t[0])
    qs = np.array([q for _, q in results[:3]])
    q, spread = qs.mean(0), qs.std(0)
    lens = q[6:9]
    out = {
        "position": [round(v, 3) for v in q[:3]],
        "position_spread": [round(v, 3) for v in spread[:3]],
        "yaw_deg": round(math.degrees(q[3]), 2), "pitch_deg": round(math.degrees(q[4]), 2), "roll_deg": round(math.degrees(q[5]), 2),
        "focal_px": round(lens[0], 1), "k1": round(lens[1], 4), "k2": round(lens[2], 4),
        "hfov_deg": round(2 * angle_of(960, lens), 1), "vfov_deg": round(2 * angle_of(540, lens), 1),
        "frame": "車両座標: 原点 = 地面・左右中心・ホイールベース中点、+X 前、+Y 左、+Z 上 (m)。yaw > 0 で左、pitch > 0 で上、roll > 0 でカメラの上が右へ傾く",
    }
    json.dump(out, open(a.out, "w"), ensure_ascii=False, indent=1)
    print(json.dumps(out, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    sys.exit(main())
