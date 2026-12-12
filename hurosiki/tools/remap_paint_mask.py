#!/usr/bin/env python3
"""塗装のマスク（scan_model/paint_video.png）を、作り直した外板の UV へ写し替える。

paint_from_video.py は車載動画から、そのときの外板の UV でマスクを作る。スキャンを撮り直して外板を
作り直すと UV の位置が変わるので、動画が無くてもマスクを使えるように写し替える。

外板の UV は u = 前後位置（尾端 0 → 車首 1）、v = 断面の周の割合（0 = 下面中央 → 0.5 = 上面中央 → 1）
（scan_skin.skin_mesh）。そこで次のように写す。

  1. 新しい外板のテクスチャの画素ごとに、外板上の 3D の位置を求める
  2. その位置を、カウルの位置の変わり分（古い車両座標 → 新しい車両座標の 4x4）の逆で古い座標へ戻し、
     その x から古い外板の u を求める
  3. v（周の割合）はそのまま使い、古いマスクを (u, v) で読む

3D でいちばん近い古い外板の点を探す写し方は、外板の形の違い（中央値 1 cm）で周方向の位置がずれ、
ポッドの肩の細い線が波打って欠けたので使わない。

カウルの変わり分は、PointCloudScanner の統合結果 merged/transforms.json の parts.cowl.transform
（元のカウルの記録 → 車両座標）から T_新 · T_旧⁻¹ で求める（--transform で直接与えてもよい）。

必要なもの: numpy, scipy, open3d, opencv-python-headless（scan_model.py と同じ環境）
使い方（scan_model.py で外板を作り直す前に、古い skin.npz と paint_video.png を写しておく）:
  git show HEAD:hurosiki/scan_model/skin.npz > /tmp/old_skin.npz
  git show HEAD:hurosiki/scan_model/paint_video.png > /tmp/old_paint_video.png
  ~/venv-scan/bin/python tools/remap_paint_mask.py /tmp/old_skin.npz /tmp/old_paint_video.png \\
      --from-transforms ~/scans/hurosiki/result_v8/merged/transforms.json ~/scans/hurosiki/result_v9/merged/transforms.json
"""
import argparse
import json
import os

import cv2
import numpy as np

import scan_model

HERE = os.path.dirname(os.path.abspath(__file__))
SCAN = os.path.join(os.path.dirname(HERE), "scan_model")


def cowl_delta(old_json, new_json):
    """カウルの、古い車両座標 → 新しい車両座標の変換（4x4）。"""
    t = [np.array(json.load(open(p))["parts"]["cowl"]["transform"], float) for p in (old_json, new_json)]
    return t[1] @ np.linalg.inv(t[0])


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("old_skin", help="マスクを作ったときの外板（skin.npz）")
    ap.add_argument("old_mask", help="古いマスク（paint_video.png）")
    ap.add_argument("--new-skin", default=os.path.join(SCAN, "skin.npz"))
    ap.add_argument("--out", default=os.path.join(SCAN, "paint_video.png"))
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--transform", help="古い車両座標 → 新しい車両座標の 4x4（テキスト）")
    g.add_argument("--from-transforms", nargs=2, metavar=("OLD_JSON", "NEW_JSON"),
                   help="古い・新しい統合結果の merged/transforms.json（カウルの変換から求める）")
    a = ap.parse_args()

    delta = np.loadtxt(a.transform) if a.transform else cowl_delta(*a.from_transforms)
    print("[remap] カウルの変わり分: 並進 %s mm" % np.round(delta[:3, 3] * 1000, 1))

    old = np.load(a.old_skin)
    ox0, ox1 = float(old["v"][:, 0].min()), float(old["v"][:, 0].max())   # u = 0 と 1 の x
    mask = cv2.imread(a.old_mask, cv2.IMREAD_COLOR)
    hgt, wid = mask.shape[:2]

    new = np.load(a.new_skin)
    nv, nf, nuv = new["v"].astype(np.float64), new["f"].astype(np.int64), new["uv"].astype(np.float64)
    nn = scan_model.weld_normals(nv, nf)
    ys, xs, _, pos, _, _ = scan_model.texel_points(nv, nn, nf, nuv, (wid, hgt))

    inv = np.linalg.inv(delta)
    x_old = pos @ inv[0, :3] + inv[0, 3]
    suv = np.stack([(x_old - ox0) / (ox1 - ox0), 1 - (ys + 0.5) / hgt], -1)
    col, ok = scan_model.sample_valid(mask.astype(np.float64), np.ones((hgt, wid), bool), suv)
    ok &= (suv[:, 0] >= 0) & (suv[:, 0] <= 1)

    out = np.zeros_like(mask)
    out[ys[ok], xs[ok]] = np.clip(col[ok] + 0.5, 0, 255).astype(np.uint8)
    # 外板の UV の島の外へ 2 画素広げる（縮めて読むときに縁が欠けないように）
    grown = cv2.dilate(out, np.ones((5, 5), np.uint8))
    covered = np.zeros((hgt, wid), bool)
    covered[ys, xs] = True
    out = np.where(covered[..., None], out, grown)
    cv2.imwrite(a.out, out)
    print("[remap] 古い外板の前後の範囲に入った画素: %.1f%%、書き出し: %s" % (100 * ok.mean(), a.out))
    for ch, name in ((2, "黄色"), (0, "青")):  # cv2 は BGR（R = 黄色、B = 青）
        print("[remap]   %s: %d → %d 画素" % (name, int((mask[..., ch] > 127).sum()), int((out[..., ch] > 127).sum())))


if __name__ == "__main__":
    main()
