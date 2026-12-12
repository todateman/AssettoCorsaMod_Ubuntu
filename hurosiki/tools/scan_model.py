#!/usr/bin/env python3
"""実車スキャン（PointCloudScanner の AC 向け書き出し）から、AC 用の滑らかな車体モデルを作る。

入力: スキャン結果の ac/（--sheets で ac_mirror/ も選べる。body.obj = 上カウル、cockpit.obj = 下側のシャシー・車内、
      それぞれのテクスチャ、layout.json）と driver_view_legs/driver_view.json（目の位置）。
出力: scan_model/ に部品ごとの頂点・法線・UV・三角形（.npz）とテクスチャ（.png）、meta.json。
      build_model.py がこれを読んで kn5 を作る（無ければ従来の仕様書寸法の簡易形状）。

スキャンのメッシュは三角形がギザギザで、撮り漏れの穴（上面中央・前輪ポッドの上など）が多く、
透明な窓・風防は写らない。そこで次のように作り直す。

  外板   左右対称の断面曲線を前後につないだロフト面を点群に当てはめる（scan_skin.py）。
         撮り漏れは前後・周囲の形からなめらかに補われる。色はスキャンから投影し、
         写っていない所は周りの色で埋める。
  窓     展開図で左右とも写っていない所のうち、側窓の帯・頭の横の窓の範囲にある大きな穴と、
         前輪ポッドの間の斜面の台形（WINDSHIELD）を風防として、外板の三角形を窓の形で切り分けてガラスにする。
  内張り 外板を 3 mm 内側にずらした裏面（CFRP の黒）。窓・車輪の開口の縁は外板とつなぐ。
  車内   シャシーのスキャンを距離場で厚み数 mm の殻に作り直し（小さな穴は閉じる）、
         外板より 1.2 cm 以上内側の物（床・シート・フレーム・エンジンなど）だけ残す。

座標は車両座標（原点 = 地面・左右中心・ホイールベース中点、+X 前、+Y 左、+Z 上）のまま出力する。

必要なもの: numpy, scipy, scikit-image, open3d, xatlas, opencv-python-headless
  （例: python3 -m venv ~/venv-scan && ~/venv-scan/bin/pip install numpy scipy scikit-image open3d xatlas opencv-python-headless）
使い方:
  ~/venv-scan/bin/python tools/scan_model.py ~/scans/hurosiki/result_v9
"""
import argparse
import json
import os
import time

import cv2
import numpy as np
import open3d as o3d
import xatlas
from scipy import ndimage
from skimage import measure

import scan_skin

HERE = os.path.dirname(os.path.abspath(__file__))
OUT_DIR = os.path.join(os.path.dirname(HERE), "scan_model")

SKIN_TEX = (4096, 2048)     # 外板のテクスチャ（横 = 前後、縦 = 断面の周）
SHELL_T = 0.003             # 外板の厚み（内張りまでの距離）[m]
# 窓を探す範囲（展開図の左側 = v>0.5 の座標。右側は鏡像）: (u0, u1, v0, v1)
SIDE_WINDOW_ZONE = (0.40, 0.88, 0.68, 0.815)  # 側窓の帯（下のカウルとシャシーの継ぎ目の撮り漏れは含めない）
ROOF_WINDOW_ZONE = (0.43, 0.62, 0.57, 0.70)   # 頭の横（上面寄り）の窓
# 風防: ポッドの間の斜面にある台形の窓（車両座標の x と半幅）。前の縁はロゴの後ろの穴の列、後ろの縁はカウルの前端。
# 前後の位置はスキャンの中心線の穴（x 0.62〜0.88）、幅は外観写真（ロゴの直径 0.20 m との比）と
# 車内写真（運転姿勢から見た風防の上の角）から決めた
WINDSHIELD = dict(front=(0.89, 0.15), rear=(0.61, 0.12), normal_z=0.3)
# 車輪の通る開口（車両座標）。前輪は操舵で振れる分の余裕を左右に取る
FRONT_WHEEL_OPENING = dict(margin_x=0.03, y=(0.19, 0.31), z_max=0.16)
REAR_WHEEL_OPENING = dict(margin_x=0.03, half_width=0.045, z_max=0.2)
INSIDE_MIN = 0.012          # 車内の物として残す、外板からの最小の深さ [m]

CHASSIS = dict(voxel=0.003, shell=0.0045, close=0.018, pre_smooth=40, blur=1.0, post_smooth=20,
               tris=90000, tex=4096, min_component=0.004)


def log(*a):
    print("[scan_model]", *a, flush=True)


# ---------------------------------------------------------------- 入力

def load_obj(path):
    """位置・UV と、三角形の位置/UV インデックスを別々に読む（UV の継ぎ目で位置を割らない）。"""
    v, vt, fv, ft = [], [], [], []
    with open(path) as f:
        for line in f:
            if line.startswith("v "):
                v.append([float(t) for t in line.split()[1:4]])
            elif line.startswith("vt "):
                vt.append([float(t) for t in line.split()[1:3]])
            elif line.startswith("f "):
                ids = [t.split("/") for t in line.split()[1:]]
                for k in range(1, len(ids) - 1):  # 多角形は扇形に三角形分割
                    tri = (ids[0], ids[k], ids[k + 1])
                    fv.append([int(t[0]) - 1 for t in tri])
                    ft.append([int(t[1]) - 1 if len(t) > 1 and t[1] else 0 for t in tri])
    return (np.array(v, np.float64), np.array(vt, np.float64),
            np.array(fv, np.int64), np.array(ft, np.int64))


def o3d_mesh(v, f):
    return o3d.geometry.TriangleMesh(o3d.utility.Vector3dVector(v), o3d.utility.Vector3iVector(f))


def keep_large_components(v, f, min_ratio):
    """三角形数が全体の min_ratio 未満のつながりを捨てる。戻り値は残す三角形のマスク。"""
    ids, counts, _ = o3d_mesh(v, f).cluster_connected_triangles()
    ids, counts = np.asarray(ids), np.asarray(counts)
    return counts[ids] >= max(min_ratio * len(f), 50)


def load_sheet(scan_dir, sheets, name, smooth, n_points=600000):
    """スキャンの面を読み、破片を捨てて平滑化する。

    戻り値: (頂点, 三角形, UV, UV 三角形, テクスチャ BGR), (n,6) の点と法線（当てはめ用）。
    """
    base = os.path.join(scan_dir, sheets, name)
    v, vt, fv, ft = load_obj(base + ".obj")
    keep = keep_large_components(v, fv, 0.004)
    fv, ft = fv[keep], ft[keep]
    m = o3d_mesh(v, fv).filter_smooth_taubin(number_of_iterations=smooth)
    m.compute_vertex_normals()
    pc = m.sample_points_uniformly(number_of_points=n_points)
    pts = np.c_[np.asarray(pc.points), np.asarray(pc.normals)]
    tex = cv2.imread(base + "_texture.png", cv2.IMREAD_COLOR)
    return (np.asarray(m.vertices), fv, vt, ft, tex), pts


# ---------------------------------------------------------------- 幾何の小道具

def face_normals(v, f):
    n = np.cross(v[f[:, 1]] - v[f[:, 0]], v[f[:, 2]] - v[f[:, 0]])
    return n / np.maximum(np.linalg.norm(n, axis=1, keepdims=True), 1e-12)


def weld_normals(v, f):
    """同じ位置の頂点（UV の継ぎ目で分かれたもの）は同じ法線にする（継ぎ目で陰影が割れないように）。"""
    key = np.round(v / 1e-6).astype(np.int64)
    _, inv = np.unique(key, axis=0, return_inverse=True)
    inv = inv.ravel()
    fn = np.cross(v[f[:, 1]] - v[f[:, 0]], v[f[:, 2]] - v[f[:, 0]])  # 面積で重み付け
    acc = np.zeros((inv.max() + 1, 3))
    for k in range(3):
        np.add.at(acc, inv[f[:, k]], fn)
    n = acc[inv]
    return n / np.maximum(np.linalg.norm(n, axis=1, keepdims=True), 1e-12)


def barycentric(p, a, b, c):
    v0, v1, v2 = b - a, c - a, p - a
    d00 = (v0 * v0).sum(-1); d01 = (v0 * v1).sum(-1); d11 = (v1 * v1).sum(-1)
    d20 = (v2 * v0).sum(-1); d21 = (v2 * v1).sum(-1)
    den = d00 * d11 - d01 * d01
    den = np.where(np.abs(den) < 1e-20, 1e-20, den)
    wb = (d11 * d20 - d01 * d21) / den
    wc = (d00 * d21 - d01 * d20) / den
    return np.stack([1 - wb - wc, wb, wc], -1)


def compact(v, f, *attrs):
    """使われていない頂点を除く。"""
    used = np.unique(f)
    remap = np.full(len(v), -1, np.int64)
    remap[used] = np.arange(len(used))
    return (v[used], remap[f]) + tuple(a[used] for a in attrs)


# ---------------------------------------------------------------- テクスチャの小道具

def rasterize_uv(uv, f, size):
    """UV 空間で三角形番号の画像を作る（-1 = どの三角形にも属さない）。size は (幅, 高さ) か正方形の辺。"""
    wid, hgt = (size, size) if np.isscalar(size) else size
    img = np.zeros((hgt, wid, 3), np.uint8)  # cv2 の塗りつぶしは 24bit 色までなので 3ch に番号を分ける
    px = np.empty_like(uv)
    px[:, 0] = uv[:, 0] * wid - 0.5
    px[:, 1] = (1 - uv[:, 1]) * hgt - 0.5  # v は下から上
    shift = 4
    pts = np.round(px[f] * (1 << shift)).astype(np.int32)
    for i, tri in enumerate(pts):
        c = i + 1
        cv2.fillConvexPoly(img, tri, (c & 255, (c >> 8) & 255, (c >> 16) & 255), lineType=cv2.LINE_8, shift=shift)
    code = img[..., 0].astype(np.int32) | (img[..., 1].astype(np.int32) << 8) | (img[..., 2].astype(np.int32) << 16)
    return code - 1


def texel_points(v, n, f, uv, size):
    """UV 画像の各画素に対応する 3D の点と法線。戻り値: 行, 列, 三角形番号, 点, 法線, 三角形番号の画像。"""
    wid, hgt = (size, size) if np.isscalar(size) else size
    tid = rasterize_uv(uv, f, (wid, hgt))
    ys, xs = np.nonzero(tid >= 0)
    t = tid[ys, xs]
    p_uv = np.stack([(xs + 0.5) / wid, 1 - (ys + 0.5) / hgt], -1)
    w = np.clip(barycentric(p_uv, uv[f[t, 0]], uv[f[t, 1]], uv[f[t, 2]]), 0, 1)
    w /= np.maximum(w.sum(1, keepdims=True), 1e-12)
    pos = (v[f[t]] * w[:, :, None]).sum(1)
    nrm = (n[f[t]] * w[:, :, None]).sum(1)
    nrm /= np.maximum(np.linalg.norm(nrm, axis=1, keepdims=True), 1e-12)
    return ys, xs, t, pos, nrm, tid


def sample_valid(tex, valid, uv):
    """黒い隙間（valid=False）を除いた双一次補間。戻り値: 色, 有効か。"""
    hgt, wid = valid.shape
    x = uv[:, 0] * wid - 0.5
    y = (1 - uv[:, 1]) * hgt - 0.5
    x0 = np.floor(x).astype(int); y0 = np.floor(y).astype(int)
    fx = x - x0; fy = y - y0
    acc = np.zeros((len(uv), 3)); wsum = np.zeros(len(uv))
    for dx, dy, w in ((0, 0, (1 - fx) * (1 - fy)), (1, 0, fx * (1 - fy)), (0, 1, (1 - fx) * fy), (1, 1, fx * fy)):
        xi = np.clip(x0 + dx, 0, wid - 1); yi = np.clip(y0 + dy, 0, hgt - 1)
        ww = w * valid[yi, xi]
        acc += tex[yi, xi] * ww[:, None]
        wsum += ww
    return acc / np.maximum(wsum, 1e-6)[:, None], wsum > 0.05


def project_scan(pos, nrm, sheets, above=0.02, below=0.025):
    """面の外側 above から法線の逆向きに光線を飛ばし、最初に当たったスキャン面の色を取る。

    最初に当たる＝いちばん外側の層なので、裏側の層や車内の物の色は拾わない。
    面から below より奥でしか当たらない所（撮り漏れ・透明部）は「色なし」。
    """
    scene = o3d.t.geometry.RaycastingScene()
    for sv, sf, _, _, _ in sheets:
        scene.add_triangles(o3d.t.geometry.TriangleMesh.from_legacy(o3d_mesh(sv, sf)))
    valid_tex = [s[4].sum(-1) > 0 for s in sheets]  # (0,0,0) はテクスチャの未使用画素
    rays = np.concatenate([pos + nrm * above, -nrm], 1).astype(np.float32)
    col = np.zeros((len(pos), 3))
    good = np.zeros(len(pos), bool)
    step = 2_000_000
    for s0 in range(0, len(rays), step):
        r = scene.cast_rays(o3d.core.Tensor(rays[s0:s0 + step]))
        th = r["t_hit"].numpy()
        gid = r["geometry_ids"].numpy().astype(np.int64)
        prim = r["primitive_ids"].numpy().astype(np.int64)
        puv = r["primitive_uvs"].numpy().astype(np.float64)
        hit = np.isfinite(th) & (th < above + below)
        for g, (_, _, svt, sft, stex) in enumerate(sheets):
            m = hit & (gid == g)
            if not m.any():
                continue
            bw = np.stack([1 - puv[m, 0] - puv[m, 1], puv[m, 0], puv[m, 1]], -1)
            suv = (svt[sft[prim[m]]] * bw[:, :, None]).sum(1)
            c, ok = sample_valid(stex.astype(np.float64), valid_tex[g], suv)
            idx = np.nonzero(m)[0] + s0
            col[idx[ok]] = c[ok]
            good[idx[ok]] = True
    return col, good


def fill_holes(img, mask):
    """mask=0 の画素を、まわりの有効な画素の色で埋める（ピラミッドの押し引き法）。"""
    img = img.astype(np.float32)
    m = (mask > 0).astype(np.float32)
    levels = []
    cur, cm = img * m[..., None], m
    while min(cur.shape[:2]) > 1:
        levels.append((cur, cm))
        cur = cv2.resize(cur, (cur.shape[1] // 2, cur.shape[0] // 2), interpolation=cv2.INTER_AREA)
        cm = cv2.resize(cm, (cm.shape[1] // 2, cm.shape[0] // 2), interpolation=cv2.INTER_AREA)
    filled = cur / np.maximum(cm, 1e-6)[..., None]
    for cur, cm in reversed(levels):
        up = cv2.resize(filled, (cur.shape[1], cur.shape[0]), interpolation=cv2.INTER_LINEAR)
        col = cur / np.maximum(cm, 1e-6)[..., None]
        a = np.clip(cm, 0, 1)[..., None]
        filled = col * a + up * (1 - a)
    res = np.where(m[..., None] > 0, img, filled)
    return np.clip(res, 0, 255).astype(np.uint8)


def finish_texture(img, valid, chart, saturation=1.0):
    """投影した色の仕上げ: 穴埋め → まだらを抑える（輪郭を残すぼかし）→ 彩度 → チャートの外へ色を広げる。"""
    out = fill_holes(img, valid)
    smooth = cv2.bilateralFilter(out, 9, 18, 5)
    smooth = cv2.edgePreservingFilter(smooth, flags=cv2.RECURS_FILTER, sigma_s=12, sigma_r=0.12)
    out = np.where(chart[..., None] > 0, smooth, out)
    if saturation != 1.0:
        # スキャンの色は実車（写真）よりくすんでいるので彩度を少し上げる
        hsv = cv2.cvtColor(out, cv2.COLOR_BGR2HSV).astype(np.float32)
        hsv[..., 1] = np.clip(hsv[..., 1] * saturation, 0, 255)
        out = cv2.cvtColor(hsv.astype(np.uint8), cv2.COLOR_HSV2BGR)
    return fill_holes(out, chart)


def carbon_texture(size=256):
    """CFRP の綾織り（2/2 ツイル）の繰り返し模様。暗いのでほぼ黒に見える。"""
    n = 8
    cell = size // n
    img = np.zeros((size, size), np.float32)
    yy, xx = np.mgrid[0:cell, 0:cell] / cell
    for i in range(n):
        for j in range(n):
            warp = ((i + j) // 2) % 2 == 0  # 2 本ずつずれる綾織り
            shade = np.sin(np.pi * (yy if warp else xx)) * 0.6 + 0.4
            img[i * cell:(i + 1) * cell, j * cell:(j + 1) * cell] = (0.10 if warp else 0.13) + 0.05 * shade
    img = cv2.GaussianBlur(img, (3, 3), 0.7)
    g = (img * 255).clip(0, 255).astype(np.uint8)
    return cv2.merge([g, g, (g * 1.02).clip(0, 255).astype(np.uint8)])


# ---------------------------------------------------------------- 窓

def _ccw(poly):
    p = np.asarray(poly, float)
    area = 0.5 * np.sum(p[:, 0] * np.roll(p[:, 1], -1) - np.roll(p[:, 0], -1) * p[:, 1])
    return p if area > 0 else p[::-1]


def _hull_uv(mask, size, eps=3.0):
    """マスクの凸包を、なめらかな多角形（UV 座標、反時計回り）にする。"""
    wid, hgt = size
    pts = cv2.findNonZero(mask)
    hull = cv2.convexHull(pts)
    hull = cv2.approxPolyDP(hull, eps, True)[:, 0, :].astype(float)
    uv = np.stack([(hull[:, 0] + 0.5) / wid, 1 - (hull[:, 1] + 0.5) / hgt], -1)
    return _ccw(uv)


def find_windows(cover, chart, ys, xs, pos, nrm, size):
    """窓・風防の多角形（UV）を求める。戻り値: [(種類, 多角形 (k,2))]。"""
    wid, hgt = size
    holes = ((chart > 0) & (cover == 0)).astype(np.uint8) * 255
    holes &= np.flipud(holes)  # 左右とも写っていない所（v → 1-v は上下反転）
    k = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (25, 25))
    holes = cv2.morphologyEx(holes, cv2.MORPH_OPEN, k)  # 未着色の三角形の小さな点を除く
    out = []
    for kind, (u0, u1, v0, v1), min_area in (("side", SIDE_WINDOW_ZONE, 4000), ("roof", ROOF_WINDOW_ZONE, 4000)):
        zone = np.zeros_like(holes)
        r0, r1 = int((1 - v1) * hgt), int((1 - v0) * hgt)
        c0, c1 = int(u0 * wid), int(u1 * wid)
        zone[r0:r1, c0:c1] = holes[r0:r1, c0:c1]
        n, lab, stats, _ = cv2.connectedComponentsWithStats(zone)
        for i in range(1, n):
            if stats[i, cv2.CC_STAT_AREA] < min_area:
                continue
            poly = _hull_uv((lab == i).astype(np.uint8), size)
            out.append((kind, poly))
            mirror = poly.copy()
            mirror[:, 1] = 1 - mirror[:, 1]
            out.append((kind, _ccw(mirror)))
    # 風防: 前輪ポッドの間の斜面の上向きの面のうち、台形の範囲
    ws = WINDSHIELD
    (x1, h1), (x0, h0) = ws["front"], ws["rear"]
    half = h0 + (h1 - h0) * np.clip((pos[:, 0] - x0) / (x1 - x0), 0, 1)
    m = ((pos[:, 0] > x0) & (pos[:, 0] < x1) & (np.abs(pos[:, 1]) < half) & (nrm[:, 2] > ws["normal_z"]))
    img = np.zeros((hgt, wid), np.uint8)
    img[ys[m], xs[m]] = 255
    img &= np.flipud(img)
    img = cv2.morphologyEx(img, cv2.MORPH_OPEN, k)
    n, lab, stats, _ = cv2.connectedComponentsWithStats(img)
    if n > 1:
        i = 1 + int(np.argmax(stats[1:, cv2.CC_STAT_AREA]))
        out.append(("windshield", _hull_uv((lab == i).astype(np.uint8), size)))
    return out


def _clip(poly, a, b, keep_left):
    """凸多角形 poly（各点 = (uv(2), 重心座標(3)) を連結した 5 要素）を直線 a→b の片側で切る。"""
    if not len(poly):
        return poly
    out = []
    ex, ey = b[0] - a[0], b[1] - a[1]
    s = ex * (poly[:, 1] - a[1]) - ey * (poly[:, 0] - a[0])
    if not keep_left:
        s = -s
    n = len(poly)
    for i in range(n):
        p, q = poly[i], poly[(i + 1) % n]
        sp, sq = s[i], s[(i + 1) % n]
        if sp >= 0:
            out.append(p)
        if (sp >= 0) != (sq >= 0):
            out.append(p + (sp / (sp - sq)) * (q - p))
    return np.array(out) if out else np.zeros((0, 5))


def _area(poly):
    if len(poly) < 3:
        return 0.0
    x, y = poly[:, 0], poly[:, 1]
    return 0.5 * abs(np.sum(x * np.roll(y, -1) - np.roll(x, -1) * y))


def split_by_windows(v, n, uv, f, windows):
    """三角形を窓の多角形（UV、凸）で正確に切り分ける。

    戻り値: (不透明部分, ガラス部分)。それぞれ (v, n, uv, f)。切った所の頂点は元の三角形の
    重心座標で位置・法線を補間するので、隣の三角形と切り口が一致して隙間ができない。
    """
    polys = [p for _, p in windows]
    lo = np.array([p.min(0) for p in polys])
    hi = np.array([p.max(0) for p in polys])
    tuv = uv[f]
    tlo, thi = tuv.min(1), tuv.max(1)
    touch = np.zeros(len(f), bool)
    for a, b in zip(lo, hi):
        touch |= np.all(thi >= a, 1) & np.all(tlo <= b, 1)
    keep_f = f[~touch]
    pieces_out, pieces_in = [], []  # (三角形番号, 多角形 (k,5))
    eye3 = np.eye(3)
    for ti in np.nonzero(touch)[0]:
        tri = np.c_[uv[f[ti]], eye3]
        rest = [tri]
        for poly in polys:
            if not rest:
                break
            if np.all(np.concatenate(rest)[:, :2].max(0) < poly.min(0)) or np.all(
                    np.concatenate(rest)[:, :2].min(0) > poly.max(0)):
                continue
            nxt = []
            for piece in rest:
                cur = piece
                for k in range(len(poly)):
                    a, b = poly[k], poly[(k + 1) % len(poly)]
                    outside = _clip(cur, a, b, keep_left=False)
                    if _area(outside) > 1e-12:
                        nxt.append(outside)
                    cur = _clip(cur, a, b, keep_left=True)
                    if _area(cur) <= 1e-12:
                        cur = None
                        break
                if cur is not None:
                    pieces_in.append((ti, cur))
            rest = nxt
        for piece in rest:
            pieces_out.append((ti, piece))

    def build(base_f, pieces):
        vs, ns, uvs, fs = [], [], [], []
        if len(base_f):
            vv, ff, nn, uu = compact(v, base_f, n, uv)
            vs.append(vv); ns.append(nn); uvs.append(uu); fs.append(ff)
        off = sum(len(a) for a in vs)
        for ti, poly in pieces:
            w = poly[:, 2:5]
            pv = w @ v[f[ti]]
            pn = w @ n[f[ti]]
            pn /= np.maximum(np.linalg.norm(pn, axis=1, keepdims=True), 1e-12)
            k = len(poly)
            vs.append(pv); ns.append(pn); uvs.append(poly[:, :2])
            fs.append(np.array([[off, off + j, off + j + 1] for j in range(1, k - 1)], np.int64).reshape(-1, 3))
            off += k
        if not vs:
            return np.zeros((0, 3)), np.zeros((0, 3)), np.zeros((0, 2)), np.zeros((0, 3), np.int64)
        return np.concatenate(vs), np.concatenate(ns), np.concatenate(uvs), np.concatenate(fs)

    return build(keep_f, pieces_out), build(np.zeros((0, 3), np.int64), pieces_in)


def remove_wheel_openings(v, f, wheels, radius):
    """車輪が通る所の三角形を外板（下面・ポッドの底）から除く。"""
    c = v[f].mean(1)
    drop = np.zeros(len(f), bool)
    fw, rw = FRONT_WHEEL_OPENING, REAR_WHEEL_OPENING
    for key, w in wheels.items():
        xw, yw = w["center"][0], w["center"][1]
        dz = c[:, 2] - radius
        half_len = np.sqrt(np.clip(radius ** 2 - dz ** 2, 0, None))
        if key in ("WHEEL_LF", "WHEEL_RF"):
            ay = np.abs(c[:, 1])
            m = (np.sign(c[:, 1]) == np.sign(yw)) & (ay > fw["y"][0]) & (ay < fw["y"][1]) & (c[:, 2] < fw["z_max"])
            m &= np.abs(c[:, 0] - xw) < half_len + fw["margin_x"]
        else:
            m = (np.abs(c[:, 1]) < rw["half_width"]) & (c[:, 2] < rw["z_max"])
            m &= np.abs(c[:, 0] - xw) < half_len + rw["margin_x"]
        drop |= m
    return f[~drop], int(drop.sum())


# ---------------------------------------------------------------- 内張りと縁

def boundary_edges(v, f):
    """位置で溶接したうえでの境界の辺（1 つの三角形にしか使われない辺）。三角形内の向きのまま返す。"""
    key = np.round(v / 1e-6).astype(np.int64)
    _, inv = np.unique(key, axis=0, return_inverse=True)
    inv = inv.ravel()
    e = np.concatenate([f[:, [0, 1]], f[:, [1, 2]], f[:, [2, 0]]])
    we = inv[e]
    und = np.sort(we, 1)
    _, idx, cnt = np.unique(und, axis=0, return_index=True, return_counts=True)
    return e[idx[cnt == 1]]


def rim_mesh(v, n, edges, thick):
    """外板の開口の縁（外板と内張りをつなぐ帯）。法線は開口の内側を向く。"""
    a, b = v[edges[:, 0]], v[edges[:, 1]]
    na, nb = n[edges[:, 0]], n[edges[:, 1]]
    a2, b2 = a - na * thick, b - nb * thick
    k = len(edges)
    rv = np.concatenate([a, b, b2, a2])
    idx = np.arange(k)
    f = np.concatenate([np.stack([idx, idx + k, idx + 2 * k], 1), np.stack([idx, idx + 2 * k, idx + 3 * k], 1)])
    # 縁の外向き = 辺の向き × 面の法線（三角形の内部は辺の左なので、開口は右側）
    want = np.cross(b - a, (na + nb) / 2)
    want = np.concatenate([want, want])
    got = np.cross(rv[f[:, 1]] - rv[f[:, 0]], rv[f[:, 2]] - rv[f[:, 0]])
    flip = (got * want).sum(1) < 0
    f[flip] = f[flip][:, ::-1]
    rn = want / np.maximum(np.linalg.norm(want, axis=1, keepdims=True), 1e-12)
    vn = np.zeros_like(rv)
    for kk in range(3):
        np.add.at(vn, f[:, kk], rn)
    vn /= np.maximum(np.linalg.norm(vn, axis=1, keepdims=True), 1e-12)
    uv = np.zeros((len(rv), 2))
    return rv, vn, uv, f


# ---------------------------------------------------------------- 車内（距離場で作り直す）

def rebuild_surface(v, f, cfg):
    """表面 (v, f) から、穴を閉じた厚み 2*shell の殻を作り直す。"""
    h = cfg["voxel"]
    pad = cfg["shell"] + cfg["close"] + 6 * h
    lo = v.min(0) - pad
    hi = v.max(0) + pad
    shape = np.ceil((hi - lo) / h).astype(int) + 1
    log("  距離場 %s（%.1f M 点）" % (tuple(int(s) for s in shape), np.prod(shape) / 1e6))
    scene = o3d.t.geometry.RaycastingScene()
    scene.add_triangles(o3d.t.geometry.TriangleMesh.from_legacy(o3d_mesh(v, f)))
    udf = np.empty(shape, np.float32)
    xs = lo[0] + h * np.arange(shape[0])
    ys = lo[1] + h * np.arange(shape[1])
    zs = lo[2] + h * np.arange(shape[2])
    yy, zz = np.meshgrid(ys, zs, indexing="ij")
    for i0 in range(0, shape[0], 8):
        i1 = min(i0 + 8, shape[0])
        pts = np.stack(np.broadcast_arrays(xs[i0:i1, None, None], yy[None], zz[None]), -1).reshape(-1, 3)
        udf[i0:i1] = scene.compute_distance(o3d.core.Tensor(pts.astype(np.float32))).numpy().reshape(
            i1 - i0, shape[1], shape[2])
    # クロージング: 殻を close だけ太らせてから同じだけ削る → 直径 2*close 未満の穴がふさがる
    fat = udf < (cfg["shell"] + cfg["close"])
    solid = ndimage.distance_transform_edt(fat) * h > cfg["close"]
    solid |= udf < cfg["shell"]
    del fat
    # 符号付き距離（内側が負）にしてからぼかすと、面が格子に引きずられず滑らかになる
    sdf = (ndimage.distance_transform_edt(~solid) - ndimage.distance_transform_edt(solid)).astype(np.float32)
    sdf = ndimage.gaussian_filter(np.clip(sdf, -8, 8), cfg["blur"])
    verts, faces, _, _ = measure.marching_cubes(sdf, 0.0, spacing=(h, h, h))
    verts += lo
    vol = np.einsum("ij,ij->i", verts[faces[:, 0]], np.cross(verts[faces[:, 1]], verts[faces[:, 2]])).sum()
    if vol < 0:  # 閉じた殻なので符号付き体積が正なら外向き
        faces = faces[:, ::-1].copy()
    return verts, faces


def clean_and_simplify(v, f, cfg):
    m = o3d_mesh(v, f)
    m.remove_duplicated_vertices()
    m.remove_degenerate_triangles()
    ids, counts, _ = m.cluster_connected_triangles()
    ids, counts = np.asarray(ids), np.asarray(counts)
    m.remove_triangles_by_mask(counts[ids] < 0.01 * len(ids))
    m.remove_unreferenced_vertices()
    m = m.filter_smooth_taubin(number_of_iterations=cfg["post_smooth"])
    m = m.simplify_quadric_decimation(cfg["tris"])
    m.remove_degenerate_triangles()
    m.remove_unreferenced_vertices()
    m = m.filter_smooth_taubin(number_of_iterations=5)
    return np.asarray(m.vertices), np.asarray(m.triangles)


def bake_closest(v, f, uv, size, sheet, max_dist):
    """新しいメッシュの UV に、いちばん近いスキャン面の色を写す（車内の物用）。"""
    sv, sf, svt, sft, stex = sheet
    n = weld_normals(v, f)
    ys, xs, _, pos, _, tid = texel_points(v, n, f, uv, size)
    scene = o3d.t.geometry.RaycastingScene()
    scene.add_triangles(o3d.t.geometry.TriangleMesh.from_legacy(o3d_mesh(sv, sf)))
    q = scene.compute_closest_points(o3d.core.Tensor(pos.astype(np.float32)))
    prim = q["primitive_ids"].numpy().astype(np.int64)
    puv = q["primitive_uvs"].numpy().astype(np.float64)
    dist = np.linalg.norm(q["points"].numpy() - pos, axis=1)
    bw = np.stack([1 - puv[:, 0] - puv[:, 1], puv[:, 0], puv[:, 1]], -1)
    suv = (svt[sft[prim]] * bw[:, :, None]).sum(1)
    col, good = sample_valid(stex.astype(np.float64), stex.sum(-1) > 0, suv)
    good &= dist < max_dist
    out = np.zeros((size, size, 3), np.uint8)
    mask = np.zeros((size, size), np.uint8)
    out[ys[good], xs[good]] = np.clip(col[good], 0, 255).astype(np.uint8)
    mask[ys[good], xs[good]] = 255
    return finish_texture(out, mask, (tid >= 0).astype(np.uint8) * 255)


def unwrap(v, f, size):
    atlas = xatlas.Atlas()
    atlas.add_mesh(v.astype(np.float32), f.astype(np.uint32))
    co = xatlas.ChartOptions()
    co.max_iterations = 2
    po = xatlas.PackOptions()
    po.resolution = size
    po.padding = 4
    po.bilinear = True
    atlas.generate(co, po)
    vmap, uf, uv = atlas[0]
    return v[vmap], uf.astype(np.int64), uv.astype(np.float64)


def build_cockpit(chassis_sheet, skin_v, skin_f):
    """シャシーのスキャンから、外板より内側にある車内の物を作る。"""
    cfg = CHASSIS
    sv, sf = chassis_sheet[0], chassis_sheet[1]
    rv, rf = rebuild_surface(sv, sf, cfg)
    rv, rf = clean_and_simplify(rv, rf, cfg)
    # 外板の内側に INSIDE_MIN 以上入っている三角形だけ残す（外壁・床の下面は外板と内張りが受け持つ）
    scene = o3d.t.geometry.RaycastingScene()
    scene.add_triangles(o3d.t.geometry.TriangleMesh.from_legacy(o3d_mesh(skin_v, skin_f)))
    sd = scene.compute_signed_distance(o3d.core.Tensor(rv.astype(np.float32))).numpy()
    keep = np.all(sd[rf] < -INSIDE_MIN, 1)
    rf = rf[keep]
    ids, counts, _ = o3d_mesh(rv, rf).cluster_connected_triangles()
    ids, counts = np.asarray(ids), np.asarray(counts)
    rf = rf[counts[ids] >= 200]
    rv, rf = compact(rv, rf)
    log("  車内の物: %d 三角形" % len(rf))
    uvv, uf, uv = unwrap(rv, rf, cfg["tex"])
    img = bake_closest(uvv, uf, uv, cfg["tex"], chassis_sheet, cfg["shell"] + 0.012)
    return uvv, uf, uv, img


# ---------------------------------------------------------------- 本体

def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("scan_dir", help="スキャン結果のフォルダ（ac/ と driver_view_legs/ を含む）")
    ap.add_argument("--sheets", default="ac",
                    help="使う AC 向け書き出しのフォルダ。ac = ミラーで補わない版（既定。片側だけの部品や文字を複製しない）、"
                         "ac_mirror = 片側だけ撮れていない所を左右に映して補った版")
    ap.add_argument("--out", default=OUT_DIR)
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)
    t0 = time.time()
    with open(os.path.join(a.scan_dir, a.sheets, "layout.json")) as fh:
        layout = json.load(fh)
    with open(os.path.join(a.scan_dir, "driver_view_legs", "driver_view.json")) as fh:
        view = json.load(fh)
    # layout.json は AC の座標 (X 左, Y 上, Z 前) → 車両座標 (+X 前, +Y 左, +Z 上)
    wheels = {k: {"center": [w["center"][2], w["center"][0], w["center"][1]], "width": w["width"]}
              for k, w in layout["wheels"].items()}
    radius = layout["tire_diameter"] / 2

    log("スキャンの読み込み")
    cowl_sheet, cowl_pts = load_sheet(a.scan_dir, a.sheets, "body", 30)
    chassis_sheet, chassis_pts = load_sheet(a.scan_dir, a.sheets, "cockpit", 20)
    sheets = [cowl_sheet, chassis_sheet]

    log("外板の当てはめ")
    xs, st, init = scan_skin.prepare_stations(cowl_pts, chassis_pts)
    sk = scan_skin.fit_skin(xs, st, init, log=log)
    v, f, uv, _ = scan_skin.skin_mesh(sk)
    n = weld_normals(v, f)
    log("  外板: %d 頂点, %d 三角形" % (len(v), len(f)))

    log("色の投影と窓")
    ys, xs_, _, pos, nrm, tid = texel_points(v, n, f, uv, SKIN_TEX)
    col, good = project_scan(pos, nrm, sheets)
    W, H = SKIN_TEX
    img = np.zeros((H, W, 3), np.uint8)
    img[ys[good], xs_[good]] = np.clip(col[good], 0, 255).astype(np.uint8)
    cover = np.zeros((H, W), np.uint8)
    cover[ys[good], xs_[good]] = 255
    chart = (tid >= 0).astype(np.uint8) * 255
    windows = find_windows(cover, chart, ys, xs_, pos, nrm, SKIN_TEX)
    log("  窓: " + ", ".join("%s %d" % (k, sum(1 for kk, _ in windows if kk == k))
                            for k in ("side", "roof", "windshield")))
    log("  色が取れた割合: %.0f%%" % (100 * good.mean()))
    skin_img = finish_texture(img, cover, chart, saturation=1.25)
    (ov, on, ouv, of), (gv, gn, guv, gf) = split_by_windows(v, n, uv, f, windows)
    of, dropped = remove_wheel_openings(ov, of, wheels, radius)
    ov, of, on, ouv = compact(ov, of, on, ouv)
    on = weld_normals(ov, of)
    log("  外板（不透明）: %d 三角形（車輪の開口で %d 除く）, ガラス: %d 三角形" % (len(of), dropped, len(gf)))

    # 内張り: 外板を内側にずらして裏返す。UV は CFRP の模様を 6 cm ごとに繰り返す
    length = v[:, 0].max() - v[:, 0].min()
    tile = np.array([length / 0.06, 1.8 / 0.06])
    iv, iuv = ov - on * SHELL_T, ouv * tile
    inner = (iv, -on, iuv, of[:, ::-1].copy())
    # ガラスは外側の面と内側の面の両方（どちらから見ても映る）
    glass_v = np.concatenate([gv, gv - gn * SHELL_T])
    glass_n = np.concatenate([gn, -gn])
    glass_uv = np.concatenate([guv, guv])
    glass_f = np.concatenate([gf, gf[:, ::-1] + len(gv)])
    rim = rim_mesh(ov, on, boundary_edges(ov, of), SHELL_T)
    log("  縁: %d 三角形" % len(rim[3]))

    log("車内")
    cv_, cf, cuv, cimg = build_cockpit(chassis_sheet, v, f)

    parts = {
        "skin": (ov, on, ouv, of, "paint"),
        "skin_inner": inner + ("carbon",),
        "skin_rim": rim + ("carbon",),
        "glass": (glass_v, glass_n, glass_uv, glass_f, "glass"),
        "cockpit": (cv_, weld_normals(cv_, cf), cuv, cf, "cockpit"),
    }
    for name in os.listdir(a.out):
        if name.endswith(".npz"):
            os.remove(os.path.join(a.out, name))
    for name, (pv, pn, puv, pf, mat) in parts.items():
        np.savez_compressed(os.path.join(a.out, name + ".npz"), v=pv.astype(np.float32), n=pn.astype(np.float32),
                            uv=puv.astype(np.float32), f=pf.astype(np.int32), mat=mat)
    cv2.imwrite(os.path.join(a.out, "paint.png"), skin_img)
    cv2.imwrite(os.path.join(a.out, "cockpit.png"), cimg)
    cv2.imwrite(os.path.join(a.out, "carbon.png"), carbon_texture())
    glass = np.zeros((16, 16, 4), np.uint8)
    glass[:] = (38, 30, 24, 110)  # BGRA: わずかに青みのある濃い色、不透明度 43%
    cv2.imwrite(os.path.join(a.out, "glass.png"), glass)

    meta = {
        "source": os.path.abspath(a.scan_dir),
        "sheets": a.sheets,
        "frame": "車両座標: 原点 = 地面・左右中心・ホイールベース中点、+X 前、+Y 左、+Z 上 (m)",
        "eye": view["eye"],
        "tire_diameter": layout["tire_diameter"],
        "wheels": wheels,
        "bounds": {"min": v.min(0).round(4).tolist(), "max": v.max(0).round(4).tolist()},
        "windows": [{"kind": k, "uv": p.round(5).tolist()} for k, p in windows],
        "parts": {name: {"material": p[4], "vertices": int(len(p[0])), "triangles": int(len(p[3]))}
                  for name, p in parts.items()},
    }
    with open(os.path.join(a.out, "meta.json"), "w") as fh:
        json.dump(meta, fh, ensure_ascii=False, indent=2)
    log("完了: %s（%.0f 秒）" % (a.out, time.time() - t0))


if __name__ == "__main__":
    main()
