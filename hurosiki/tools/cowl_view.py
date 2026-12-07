#!/usr/bin/env python3
"""AC のダッシュカム（カウル上カメラ）の画像・動画を、実車のカメラの向きと画角に直す。

使い方: python3 tools/cowl_view.py <AC の画像か動画> <出力> [--fov 62]
  --fov は撮ったときの AC の FOV（縦）。hiroshima/autodrive/run_ac.py --camera cowl で撮ったものは 62。

AC のダッシュカムは位置だけを決められ、向きは車体と平行、画角は車内視点の FOV になる。実車のカメラは下へ 8.0° 向き、
画角は横 70.9°・縦 40.9°。そこで、実車のカメラが写す範囲がすべて入る広さ（縦 57° 以上）で撮っておき、
ffmpeg の v360 フィルタで実車のカメラの向き・画角へ写し直す。
"""
import argparse
import json
import math
import subprocess
import sys

import build_model


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("src")
    ap.add_argument("dst")
    ap.add_argument("--fov", type=float, default=62, help="撮ったときの AC の FOV（縦）[deg]")
    a = ap.parse_args()
    info = json.loads(subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height",
                                      "-of", "json", a.src], capture_output=True, text=True, check=True).stdout)["streams"][0]
    w, h = info["width"], info["height"]
    ih_fov = 2 * math.degrees(math.atan(w / h * math.tan(math.radians(a.fov) / 2)))
    yaw, pitch, roll = build_model.COWL_CAMERA_ANGLES
    hfov, vfov = build_model.COWL_CAMERA_FOV
    # 写す範囲が AC の画面からはみ出さないか（はみ出すと黒くなる）。きついのは下の端（下向きの角度 + 縦の画角の半分）
    need = vfov - 2 * pitch
    if a.fov < need:
        print("注意: FOV %.0f° では実車のカメラの写す範囲の下側が入りきりません（縦 %.1f° 以上で撮ってください）" % (a.fov, need))
    # v360 の yaw は右が正（ここの yaw は左が正）。pitch・roll は同じ向き
    vf = "v360=input=flat:ih_fov=%.3f:iv_fov=%.3f:output=flat:h_fov=%.2f:v_fov=%.2f:yaw=%.2f:pitch=%.2f:roll=%.2f:w=%d:h=%d" % (
        ih_fov, a.fov, hfov, vfov, -yaw, pitch, roll, w, h)
    cmd = ["ffmpeg", "-v", "error", "-y", "-i", a.src, "-vf", vf]
    if a.dst.lower().endswith((".mp4", ".mkv", ".mov")):
        cmd += ["-c:a", "copy", "-pix_fmt", "yuv420p"]
    subprocess.run(cmd + [a.dst], check=True)
    print("書き出しました:", a.dst)


if __name__ == "__main__":
    sys.exit(main())
