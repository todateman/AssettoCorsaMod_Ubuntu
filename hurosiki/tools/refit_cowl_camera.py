#!/usr/bin/env python3
"""カウル上カメラの位置・向きを、レンズを決めたまま車載動画で合わせ直す（外板を作り直したとき用）。

使い方: python3 -s tools/refit_cowl_camera.py <動画> --straight 160 215 [--skip 40] [--work 作業フォルダ] [--out 結果.json]

tools/fit_cowl_camera.py はレンズ（焦点距離と歪み）まで含めて求めるが、直線を拾うフレームとその位置を動画ごとに
手で決める必要がある。レンズは同じカメラなら変わらないので、ここでは build_model.py の COWL_CAMERA_LENS を使い、
  1. 下向きの角度（pitch）: --straight の区間（長い直線を走っている所）のフレームの歪みを取り、線分（壁の上端・
     路面の端など）を拾って消失点を求める。消失点の方向が水平になる pitch の中央値を使う
  2. 位置と左右の向き・傾き（yaw・roll）: 動画の画素中央値と変動から取った車体の上側の輪郭に、scan_model の
     外板と窓を写した輪郭が合うように最小二乗で求める（pitch は 1 の値に固定）
の順に求める。--skip は動画の始めの止まっている時間（背景が動かないと車体と区別できない）。
必要なもの: ffmpeg、numpy、scipy、opencv-python-headless、Pillow。
"""
import argparse
import json
import math
import os
import subprocess
import sys
import tempfile

import cv2
import numpy as np
from PIL import Image, ImageDraw
from scipy.optimize import brentq, least_squares

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import build_model  # noqa: E402
import fit_cowl_camera as fc  # noqa: E402

UNDIST_F = 1100.0   # 歪みを取った画像の焦点距離 [px]


def median_frames(video, work, skip):
    """0.5 秒ごと（2 秒間隔）のフレームの画素中央値と変動（960x540）。"""
    seq = os.path.join(work, "seq")
    os.makedirs(seq, exist_ok=True)
    if not os.listdir(seq):
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", str(skip), "-i", video, "-vf", "fps=0.5,scale=960:540",
                        "-q:v", "3", os.path.join(seq, "s%03d.jpg")], check=True)
    a = np.stack([np.asarray(Image.open(os.path.join(seq, n)), dtype=np.float32) for n in sorted(os.listdir(seq))])
    med = np.median(a, 0)
    return med, np.sqrt(((a - med) ** 2).mean(0).sum(-1)), len(a)


def vanishing_point(img, maps):
    """歪みを取った画像で、斜めの長い線分が集まる点（RANSAC）。返り値は歪みを取った画像の画素。"""
    und = cv2.remap(img, *maps, cv2.INTER_LINEAR)
    lines = cv2.createLineSegmentDetector().detect(cv2.cvtColor(und, cv2.COLOR_BGR2GRAY))[0]
    if lines is None:
        return None
    L = lines.reshape(-1, 4)
    dx, dy = L[:, 2] - L[:, 0], L[:, 3] - L[:, 1]
    ln = np.hypot(dx, dy)
    ang = np.degrees(np.arctan2(np.abs(dy), np.abs(dx)))
    ymid = (L[:, 1] + L[:, 3]) / 2
    keep = (ln > 70) & (ang > 2) & (ang < 70) & (ymid > 250) & (ymid < 560)   # 車体より上、水平・垂直の線は除く
    L, ln = L[keep], ln[keep]
    if len(L) < 4:
        return None
    h = np.cross(np.c_[L[:, :2], np.ones(len(L))], np.c_[L[:, 2:], np.ones(len(L))])
    h /= np.linalg.norm(h[:, :2], axis=1, keepdims=True)
    rng = np.random.default_rng(0)
    best, inl = 0, None
    for _ in range(3000):
        i, j = rng.choice(len(L), 2, replace=False)
        p = np.cross(h[i], h[j])
        if abs(p[2]) < 1e-9:
            continue
        p = p / p[2]
        if not (0 < p[0] < 1920 and 250 < p[1] < 650):
            continue
        k = np.abs(h @ p) < 3.0
        if ln[k].sum() > best:
            best, inl = ln[k].sum(), k
    if inl is None or inl.sum() < 4:
        return None
    p = np.linalg.svd(h[inl] * ln[inl, None])[2][-1]
    return p[:2] / p[2]


def pitch_from_vp(vp, yaw, roll):
    """消失点の方向が車両座標で水平になる pitch [rad]。"""
    ray = np.array([1.0, -(vp[0] - 960) / UNDIST_F, -(vp[1] - 540) / UNDIST_F])   # カメラの前・左・上
    return brentq(lambda p: (fc.rot(yaw, p, roll) @ ray)[2], math.radians(-25), math.radians(15))


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("video")
    ap.add_argument("--straight", nargs=2, type=float, required=True, metavar=("T0", "T1"),
                    help="長い直線を走っている区間 [s]（消失点を取る）")
    ap.add_argument("--skip", type=float, default=0.0, help="始めの止まっている時間 [s]（輪郭に使わない）")
    ap.add_argument("--work", default=None, help="フレームを置くフォルダ（既定: 一時フォルダ）")
    ap.add_argument("--out", default="cowl_camera_refit.json")
    a = ap.parse_args()
    work = a.work or tempfile.mkdtemp(prefix="cowl_refit_")
    os.makedirs(work, exist_ok=True)
    lens = np.array(build_model.COWL_CAMERA_LENS)
    yaw0, pitch0, roll0 = (math.radians(v) for v in build_model.COWL_CAMERA_ANGLES)

    # 1. 消失点から下向きの角度
    K = np.array([[lens[0], 0, 960], [0, lens[0], 540], [0, 0, 1.0]])
    KP = np.array([[UNDIST_F, 0, 960], [0, UNDIST_F, 540], [0, 0, 1.0]])
    maps = cv2.fisheye.initUndistortRectifyMap(K, np.array([lens[1], lens[2], 0, 0]), np.eye(3), KP, (1920, 1080),
                                               cv2.CV_32FC1)
    pitches = []
    for t in np.arange(a.straight[0], a.straight[1] + 1e-6, 2.5):
        p = os.path.join(work, "vp_%06.1f.png" % t)
        if not os.path.exists(p):
            subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", str(t), "-i", a.video, "-frames:v", "1", p], check=True)
        vp = vanishing_point(cv2.imread(p), maps)
        if vp is not None:
            pitches.append(pitch_from_vp(vp, yaw0, roll0))
    if len(pitches) < 3:
        sys.exit("消失点が取れたフレームが少なすぎます（%d 枚）。--straight の区間を見直してください" % len(pitches))
    pitch = float(np.median(pitches))
    q25, q75 = np.degrees(np.percentile(pitches, [25, 75]))
    print("消失点: %d 枚、pitch %.2f°（四分位 %.2f〜%.2f°）" % (len(pitches), math.degrees(pitch), q25, q75))

    # 2. 輪郭から位置と yaw・roll
    med, sd, n = median_frames(a.video, work, a.skip)
    obs = fc.outline(med, sd)
    fc.G.update(P=fc.model_points(), obs=obs)
    print("輪郭: %d 枚のフレームから %d 点" % (n, len(obs)))

    def q_of(c):
        return np.r_[c[:3], c[3], pitch, c[4], lens]
    q_old = np.r_[build_model.COWL_CAMERA, yaw0, pitch0, roll0, lens]
    r = least_squares(lambda c: fc.sil_res(q_of(c)), np.r_[build_model.COWL_CAMERA, yaw0, roll0], loss="soft_l1",
                      f_scale=4.0, diff_step=2e-3, x_scale=[0.05, 0.02, 0.02, 0.02, 0.02])
    q = q_of(r.x)
    for name, qq in (("今の値", q_old), ("合わせ直した値", q)):
        e = fc.sil_res(qq)
        print("%s: 位置 %.3f %.3f %.3f、yaw %+.2f° pitch %+.2f° roll %+.2f° | 輪郭のずれ 中央値 %.1f px、平均 %+.1f px（正 = モデルが下）"
              % (name, *qq[:3], *np.degrees(qq[3:6]), np.median(abs(e)), e.mean()))

    # 確認用: 動画の中央値に、動画の輪郭（赤）・今の値（緑）・合わせ直した値（水色）を重ねる
    img = Image.fromarray(med.astype(np.uint8)).resize((1920, 1080))
    dr = ImageDraw.Draw(img)
    for x, y in obs:
        dr.ellipse([x - 4, y - 4, x + 4, y + 4], fill=(255, 0, 0))
    for qq, col in ((q_old, (0, 255, 0)), (q, (0, 255, 255))):
        u, v, ok = fc.project(fc.G["P"], qq)
        u, v = u[ok], v[ok]
        ins = (u >= 0) & (u < 1920)
        top = np.full(960, 1e4)
        np.minimum.at(top, (u[ins] / 2).astype(int), v[ins])
        dr.line([(c * 2 + 1, t) for c, t in enumerate(top) if t < 1e4], fill=col, width=3)
    over = os.path.splitext(a.out)[0] + "_overlay.jpg"
    img.save(over, quality=90)
    out = {
        "position": [round(v, 3) for v in q[:3]],
        "yaw_deg": round(math.degrees(q[3]), 2), "pitch_deg": round(math.degrees(q[4]), 2),
        "roll_deg": round(math.degrees(q[5]), 2),
        "pitch_quartiles_deg": [round(q25, 2), round(q75, 2)],
        "outline_median_px": round(float(np.median(abs(fc.sil_res(q)))), 1),
        "frame": "車両座標: 原点 = 地面・左右中心・ホイールベース中点、+X 前、+Y 左、+Z 上 (m)。yaw > 0 で左、pitch > 0 で上、roll > 0 でカメラの上が右へ傾く",
    }
    json.dump(out, open(a.out, "w"), ensure_ascii=False, indent=1)
    print(json.dumps(out, ensure_ascii=False, indent=1))
    print("重ねた画像:", over)


if __name__ == "__main__":
    sys.exit(main())
