#!/usr/bin/env python3
"""実車の車載動画（カウル上カメラ）から、外板の黄色い帯と青い所を拾ってテクスチャのマスクにする。

使い方: python3 -s tools/paint_from_video.py <動画> [--work 作業フォルダ]
  scan_model/paint_video.png（4096x2048、R = 黄色、B = 青 の重み）を書き出す。build_model.py がビルドのときに、
  スキャンのテクスチャ（scan_model/paint.png）の青を実車の濃い青に置き換えた上に、このマスクの所を
  PAINT_YELLOW・PAINT_BLUE で塗る。スキャンでは上面の黄色い帯が映り込みで白く飛んでいるため。

テクスチャの画素ごとに外板の 3D の位置を求め、較正したカウル上カメラ（tools/fit_cowl_camera.py、build_model.py の
COWL_CAMERA*）で動画の画素中央値の画像へ写す。カメラから見えていて（奥行きの比較）、画面の下の暗くぼけた所
（レンズのすぐ前のカウル。浅い角度で空が映り、色が分からない）より上で、黄色・青に写る所をマスクにする。
色は、フル解像度の 15 枚のフレームの画素中央値から取る（ポッドの縁の細い黄色い線を拾うため）。
"""
import argparse
import math
import os
import subprocess
import sys
import tempfile

import numpy as np
from PIL import Image, ImageDraw, ImageFilter
from scipy.interpolate import LinearNDInterpolator
from scipy.ndimage import binary_closing, binary_dilation, binary_opening

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import build_model  # noqa: E402
import fit_cowl_camera as fc  # noqa: E402  （カメラのモデルと scan_model の場所を使う）

SIZE = (2048, 1024)        # マスクを求める大きさ（書き出すときに 2 倍にする。動画の細かさにはこれで足りる）
OUT_SIZE = (4096, 2048)
DARK_ROW = 740             # 1920x1080 の画像で、これより下はレンズのすぐ前のカウル（ぼけて、浅い角度で空が映り、色が分からない）
MIN_DEPTH = 0.05           # [m] カメラの真下（これより近い所）は使わない
# カメラから見えない所へ続く黄色い帯（映像で見えた所と、スキャンのテクスチャに残っている黄色と、実車から決めた）
CENTER_STRIPE = (-1.44, 0.61, 0.019)     # 上面の中心の帯: x の範囲 [m]（後端から正面の開口部の縁まで通っている）と半分の幅 [m]
POD_LINE = (0.30, 1.15, 0.145, 0.004)    # ポッドの外側の肩の線: x の範囲 [m]、UV の v の中心からの距離、v の半分の幅


def camera():
    """build_model.py の値と、fit_cowl_camera.py の結果のレンズで、project() に渡す q を作る。"""
    x, y, z = build_model.COWL_CAMERA
    yaw, pitch, roll = (math.radians(a) for a in build_model.COWL_CAMERA_ANGLES)
    return np.array([x, y, z, yaw, pitch, roll, *build_model.COWL_CAMERA_LENS])


def texel_points(v, uv, n=None):
    """テクスチャの各画素（画素の中心）の 3D の位置（n を渡すと法線も）。外板の外は NaN。"""
    w, h = SIZE
    vals = v if n is None else np.concatenate([v, n], 1)
    interp = LinearNDInterpolator(uv.astype(np.float64), vals.astype(np.float64))
    uu, vv = np.meshgrid((np.arange(w) + 0.5) / w, 1 - (np.arange(h) + 0.5) / h)
    out = interp(np.stack([uu.ravel(), vv.ravel()], 1)).reshape(h, w, -1)
    return out if n is None else (out[..., :3], out[..., 3:])


def covered(uv, f):
    """UV の三角形で覆われている画素（窓や車輪の穴は覆われない。そこは補間の偽の位置なので使わない）。"""
    w, h = SIZE
    img = Image.new("L", SIZE, 0)
    draw = ImageDraw.Draw(img)
    for t in uv[f] * [w, h]:
        draw.polygon([(a, h - b) for a, b in t], fill=255)
    return np.asarray(img) > 0


def depth_buffer(v, f, q):
    """外板の三角形を 960x540 の画面に描いて、画素ごとの一番近い奥行き（カメラからの距離）を求める。"""
    u, vv, ok = fc.project(v, q)
    u, vv = u / 2, vv / 2
    dist = np.linalg.norm(v - q[:3], axis=1)
    zbuf = np.full((540, 960), np.inf)
    tri = f[ok[f].all(1)]
    tu, tv, tz = u[tri], vv[tri], dist[tri]
    x0 = np.clip(np.floor(tu.min(1)), 0, 960).astype(int)
    x1 = np.clip(np.ceil(tu.max(1)), 0, 960).astype(int)
    y0 = np.clip(np.floor(tv.min(1)), 0, 540).astype(int)
    y1 = np.clip(np.ceil(tv.max(1)), 0, 540).astype(int)
    for i in np.nonzero((x1 > x0) & (y1 > y0))[0]:
        gx, gy = np.meshgrid(np.arange(x0[i], x1[i]) + 0.5, np.arange(y0[i], y1[i]) + 0.5)
        (ax, bx, cx), (ay, by, cy) = tu[i], tv[i]
        den = (by - cy) * (ax - cx) + (cx - bx) * (ay - cy)
        if abs(den) < 1e-12:
            continue
        l1 = ((by - cy) * (gx - cx) + (cx - bx) * (gy - cy)) / den
        l2 = ((cy - ay) * (gx - cx) + (ax - cx) * (gy - cy)) / den
        l3 = 1 - l1 - l2
        m = (l1 >= -1e-6) & (l2 >= -1e-6) & (l3 >= -1e-6)
        if not m.any():
            continue
        z = l1 * tz[i, 0] + l2 * tz[i, 1] + l3 * tz[i, 2]
        sub = zbuf[y0[i]:y1[i], x0[i]:x1[i]]
        sub[m] = np.minimum(sub[m], z[m])
    return zbuf


def hsv(rgb):
    r, g, b = rgb[..., 0], rgb[..., 1], rgb[..., 2]
    mx, mn = rgb.max(-1), rgb.min(-1)
    d = mx - mn + 1e-9
    h = np.where(mx == r, ((g - b) / d) % 6, np.where(mx == g, (b - r) / d + 2, (r - g) / d + 4)) / 6
    return h, np.where(mx > 0, d / (mx + 1e-9), 0), mx / 255


def full_median(video, work, times=range(10, 300, 19)):
    """フル解像度のフレームの画素中央値（細い黄色い線を拾うため。映り込みは中央値でならす）。"""
    frames = []
    for t in times:
        p = os.path.join(work, "full_%03d.png" % t)
        if not os.path.exists(p):
            subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", str(t), "-i", video, "-frames:v", "1", p], check=True)
        frames.append(np.asarray(Image.open(p).convert("RGB"), dtype=np.uint8))
    return np.median(np.stack(frames), 0).astype(np.float32)


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("video")
    ap.add_argument("--work", default=None, help="フレームを置くフォルダ")
    a = ap.parse_args()
    work = a.work or tempfile.mkdtemp(prefix="cowl_")
    os.makedirs(work, exist_ok=True)
    med = full_median(a.video, work)
    hh, ss, vl = hsv(med)
    # 映像で黄色・青の画素。黄色は数画素ふくらませる（ポッドの縁の細い線が、較正の数画素のずれで外れないように）
    yellow_px = binary_dilation((hh > 0.11) & (hh < 0.23) & (ss > 0.25) & (vl > 0.45), iterations=3)
    blue_px = (hh > 0.58) & (hh < 0.75) & (ss > 0.25)

    d = np.load(os.path.join(fc.SCAN, "skin.npz"))
    pts, nrm = texel_points(d["v"], d["uv"], d["n"])
    h, w = pts.shape[:2]
    valid = ~np.isnan(pts[..., 0]) & covered(d["uv"], d["f"])
    p = pts[valid]
    q = camera()
    u, vv, ok = fc.project(p, q)
    depth = np.linalg.norm(p - q[:3], axis=1)
    # カメラの方を向いた面だけ（窓の穴越しに、裏を向いた面が見えていると判定されるのを防ぐ）
    ok &= (nrm[valid] * (q[:3] - p)).sum(1) > 0
    inside = ok & (u >= 0) & (u < 1919) & (vv >= 0) & (vv < 1079)
    # 奥行きの比較（外板の三角形を描いた奥行きより手前か同じなら見えている）。窓の穴の所の画素は、
    # 補間で穴をまたいだ偽の位置になるが、描かれないので害はない
    zbuf = depth_buffer(d["v"].astype(np.float64), d["f"], q)
    iu, iv = (u[inside] / 2).astype(int), (vv[inside] / 2).astype(int)
    seen = np.zeros(len(p), bool)
    seen[inside] = depth[inside] <= zbuf[iv, iu] + 0.005 + 0.01 * depth[inside]
    seen &= depth > MIN_DEPTH
    pu, pv_ = np.round(u[seen]).astype(int), np.round(vv[seen]).astype(int)
    upper = pv_ < DARK_ROW
    masks = []
    for px in (yellow_px, blue_px):
        m = np.zeros(len(p), bool)
        m[np.nonzero(seen)[0][px[pv_, pu] & upper]] = True
        img = np.zeros((h, w), bool)
        img[valid] = m
        masks.append(binary_closing(img, iterations=2))
    # 見えない所へ続く帯を足す
    tv = np.broadcast_to(1 - (np.arange(h)[:, None] + 0.5) / h, (h, w))
    x, y = np.nan_to_num(pts[..., 0], nan=-9), np.nan_to_num(pts[..., 1], nan=9)
    x0, x1, half = CENTER_STRIPE
    masks[0] |= valid & (x >= x0) & (x <= x1) & (np.abs(y) < half) & (np.abs(tv - 0.5) < 0.05)
    x0, x1, dv, hv = POD_LINE
    masks[0] |= valid & (x >= x0) & (x <= x1) & (np.abs(np.abs(tv - 0.5) - dv) < hv)
    masks[1] = binary_opening(masks[1] & ~masks[0], iterations=1)
    rgb = np.zeros((h, w, 3), np.uint8)
    rgb[..., 0] = masks[0] * 255
    rgb[..., 2] = masks[1] * 255
    out = Image.fromarray(rgb).resize(OUT_SIZE, Image.BILINEAR).filter(ImageFilter.GaussianBlur(1.5))
    path = os.path.join(fc.SCAN, "paint_video.png")
    out.save(path, optimize=True)
    print("見えている画素 %d、黄 %d、青 %d → %s" % (seen.sum(), masks[0].sum(), masks[1].sum(), path))


if __name__ == "__main__":
    sys.exit(main())
