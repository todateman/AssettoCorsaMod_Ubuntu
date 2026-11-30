#!/usr/bin/env python3
"""ドライバーの目から見たカウルの内側（動画に重ねる透過画像）。

開口部は HUROSIKI の実車の写真（顔の前から南向きに撮影）と、顎の高さの車載カメラの映像から読み取った。
写真は画角 67 度、映像は正面の窓の幅が写真と合う画角とみなして、AC の画面（縦の画角 75 度）に直した近似。
実車の寸法を測ったものではない。

使い方: cockpit_frame.py 出力.png
"""
import sys

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

EYE, PITCH, FOV = (0.0, 0.31, 0.02), -0.06, 75.0      # AC の視点の設定値では高さ 0.21（実際の高さが 0.31 になる値）
W, H, SS = 1920, 1080, 2
HORIZON = 498                    # 画面上の地平線の行（FOV と PITCH から決まる）

EMC_BOX = (15, 175, 347, 600)    # 画面上の EMC Logger の範囲


def photo(p):
    """写真（1600 px 幅）の点 → 画面。地平線は写真の 648 行。"""
    return 960 + (p[0] - 838) * 0.584, HORIZON + (p[1] - 648) * 0.584


def video(p):
    """顎の高さのカメラの映像（1280 px 幅）の点 → 画面。正面の窓の上端が写真と合うように高さをそろえた。"""
    return p[0] * 1.5, p[1] * 1.5 + 130


def mirror(pts):
    return [(W - x, y) for x, y in pts]


FRONT = [photo(p) for p in ((385, 468), (520, 496), (660, 516), (840, 528), (1010, 520), (1150, 506), (1288, 488), (1200, 560), (1100, 630),
                            (1000, 690), (945, 722), (880, 736), (735, 732), (665, 715), (600, 690), (500, 585), (440, 530))]
ROOF_V = [photo(p) for p in ((440, -210), (560, 0), (700, 210), (760, 320), (800, 358), (840, 366), (885, 355), (930, 310), (1000, 215), (1140, 0), (1255, -210))]
STRIP_L = [photo(p) for p in ((350, -210), (440, -210), (490, 0), (605, 385), (555, 382), (405, 0))]
STRIP_R = [photo(p) for p in ((1330, -210), (1480, -210), (1330, 0), (1030, 420), (980, 420), (1230, 0))]
COVER = [photo(p) for p in ((0, 470), (200, 510), (330, 570), (372, 650), (380, 760), (355, 840), (190, 945), (0, 1010))]
SIDE = [video(p) for p in ((-20, 205), (182, 243), (188, 385), (-20, 398))]
SIDE2 = [video(p) for p in ((232, 258), (300, 290), (272, 386), (214, 382))]
PILLAR = [video(p) for p in ((184, 238), (210, 242), (212, 470), (186, 470))]


def render():
    s = SS
    z = lambda pts: [(x * s, y * s) for x, y in pts]
    yy, xx = np.mgrid[0:H * s, 0:W * s].astype(np.float32) / s
    # 炭素繊維の内張り: 暗い色に細かい織り目。窓の近くほど明るい
    weave = 0.5 + 0.5 * np.sign(np.sin(xx * 0.9) * np.sin(yy * 0.9))
    g = 22 + 5 * weave + 22 * np.exp(-((xx - 960) / 420) ** 2 - ((yy - 400) / 220) ** 2)
    im = Image.fromarray(np.stack([g, g, g * 1.06, np.full_like(g, 255)], -1).astype(np.uint8), "RGBA")
    d = ImageDraw.Draw(im)
    # 窓の枠（厚み）
    for pts in (FRONT, ROOF_V, SIDE, SIDE2, mirror(SIDE), mirror(SIDE2)):
        d.line(z(pts) + z(pts)[:1], fill=(70, 72, 62, 255), width=14 * s, joint="curve")
    for pts in (SIDE, SIDE2, mirror(SIDE), mirror(SIDE2)):          # 側面の窓の青い縁
        d.line(z(pts) + z(pts)[:1], fill=(28, 52, 150, 255), width=5 * s, joint="curve")
    for pts in (COVER, mirror(COVER)):                              # 前輪の透明カバー
        d.polygon(z(pts), fill=(205, 212, 222, 40))
        d.line(z(pts) + z(pts)[:1], fill=(210, 216, 224, 120), width=4 * s, joint="curve")
    for pts in (STRIP_L, STRIP_R):                                  # 天井の細い帯（青みのある半透明）
        d.polygon(z(pts), fill=(70, 110, 190, 90))
    for pts in (FRONT, ROOF_V, SIDE, SIDE2, mirror(SIDE), mirror(SIDE2)):
        d.polygon(z(pts), fill=(0, 0, 0, 0))
    for pts in (PILLAR, mirror(PILLAR)):                            # 窓を区切る柱
        d.polygon(z(pts), fill=(150, 148, 140, 255))
    im = im.resize((W, H), Image.LANCZOS).filter(ImageFilter.GaussianBlur(1.0))
    ImageDraw.Draw(im).rectangle(EMC_BOX, fill=(0, 0, 0, 0))        # EMC Logger の表示は暗くしない
    return im


if __name__ == "__main__":
    render().save(sys.argv[1])
