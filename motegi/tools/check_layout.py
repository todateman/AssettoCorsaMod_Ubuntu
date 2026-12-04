#!/usr/bin/env python3
"""生成した emc_motegi_west を検査する（AC 不要）。

- AI ラインが閉じていて、反時計回りで、1 周が元の AI ラインの長さに近いこと（公式の周長には合わせない）
- AI ラインがコースの中にあり、縁石（params.json の avoid_surfaces）を踏まないこと
- 0 m がコントロールライン（元のレイアウトの AC_TIME_0）上にあること
- 発進位置・ピット・計時ラインのダミーが、逆向き（元の発進位置と反対向き）でコースの中にあること
- models.ini が参照する kn5 が元のコース MOD にあり、先頭がこのレイアウトの kn5 であること

使い方: python3 check_layout.py [上面図の出力先.png]
"""
import math
import os
import sys

import numpy as np

from PIL import Image, ImageDraw

import build_layout as B

errors = []


def check(ok, msg):
    print(("  OK  " if ok else "  NG  ") + msg)
    if not ok:
        errors.append(msg)


def main():
    p = B.load_params()
    tid = p["track_id"]
    out = os.path.join(B.ROOT, "build", tid)
    src = B.source_dir(p)
    lay = os.path.join(src, p["source"]["layout"])
    pts, side = B.read_ai(os.path.join(out, "ai", "fast_lane.ai"))
    line = B.Line(pts, [s[0] for s in side], [s[1] for s in side])
    old_pts, old_side = B.read_ai(os.path.join(lay, "ai", "fast_lane.ai"))
    old = B.Line(old_pts, [s[0] for s in old_side], [s[1] for s in old_side])
    ev, pos = p["event"], p["positions"]
    print("AI ライン")
    gap = math.hypot(pts[-1][0] - pts[0][0], pts[-1][2] - pts[0][2])
    check(gap < 3.0, "閉じている（終点と始点の間 %.2f m）" % gap)
    steps = [math.hypot(pts[i + 1][0] - pts[i][0], pts[i + 1][2] - pts[i][2]) for i in range(len(pts) - 1)]
    check(max(steps) < 1.5 and min(steps) > 0.5, "点の間隔 %.2f〜%.2f m" % (min(steps), max(steps)))
    check(0.95 < line.length / old.length < 1.01, "1 周 %.1f m（元の AI ライン %.1f m、公式 %.1f m）" % (
        line.length, old.length, ev["official_lap_m"]))
    # 北を上にした地図（東, 北）で面積が正なら反時計回り
    area = sum(pts[i][0] * -pts[(i + 1) % len(pts)][2] - pts[(i + 1) % len(pts)][0] * -pts[i][2] for i in range(len(pts))) / 2
    oarea = sum(old_pts[i][0] * -old_pts[(i + 1) % len(old_pts)][2] - old_pts[(i + 1) % len(old_pts)][0] * -old_pts[i][2]
                for i in range(len(old_pts))) / 2
    check(area > 0 > oarea, "反時計回り（元のレイアウトは時計回り）")
    # 元の AI ラインとコース幅の記録から、ラインがコースの中（端から車体の半分 ＋ 余裕）にあり、逆向きに走っていること
    half = p["line"]["half_width_m"]
    worst, against = 1e9, 0
    for k in range(0, line.n, 10):
        x, _, z, _, _ = line.at(k)
        so = old.project(x, z)
        ox, _, oz, ol, orr = old.at(so)
        f, g = line.heading(k), old.heading(so)
        lx, lz = B.left_of(*g)
        lat = (x - ox) * lx + (z - oz) * lz
        worst = min(worst, ol - lat, orr + lat)
        against += f[0] * g[0] + f[1] * g[1] < -0.8
    check(worst > half - 0.05, "コースの端までの最小の余裕 %.2f m（車体の半分 ＋ 余裕 = %.2f m）" % (worst, half))
    check(against == len(range(0, line.n, 10)), "全周で元の走行方向と逆向き（%d / %d 点）" % (against, len(range(0, line.n, 10))))
    # 縁石（踏まない路面）までの距離。高さの差が 2.5 m 以内の点だけを見る
    kerb = B.avoid_points(p)
    near = 1e9
    for k in range(0, len(pts), 40):
        q = np.asarray(pts[k:k + 40])
        d2 = (q[:, None, 0] - kerb[None, :, 0]) ** 2 + (q[:, None, 2] - kerb[None, :, 2]) ** 2
        d2[np.abs(q[:, None, 1] - kerb[None, :, 1]) > 2.5] = np.inf
        near = min(near, float(np.sqrt(d2.min())))
    check(near > half - 0.15, "%s を踏まない（ラインから最も近い点まで %.2f m、車体の半分 0.32 m）" % (
        "・".join(p["line"]["avoid_surfaces"]), near))
    lw, rw = min(line.left), min(line.right)
    check(lw > 0.3 and rw > 0.3, "左右の余裕（最小 左 %.1f m / 右 %.1f m）" % (lw, rw))

    print("ダミー（%s.kn5）" % tid)
    dm = B.read_dummies(os.path.join(out, tid + ".kn5"))
    orig = B.read_dummies(os.path.join(src, p["source"]["layout_kn5"]))
    for kind in ("AC_START_", "AC_PIT_"):
        mine = sum(1 for k in dm if k.startswith(kind))
        theirs = sum(1 for k in orig if k.startswith(kind))
        check(mine >= theirs, "%s が %d 個（元の %d 個をすべて上書き）" % (kind + "n", mine, theirs))
    a, b = orig["AC_TIME_0_L"], orig["AC_TIME_0_R"]
    s0 = B.gate_station(line, (a[12], a[14]), (b[12], b[14]))
    s0 = min(s0, line.length - s0)
    check(s0 < 1.0, "0 m がコントロールライン上（ずれ %.2f m）" % s0)
    m = dm["AC_START_0"]
    s = line.project(m[12], m[14])
    check(abs(s - pos["start_m"]) < 2.0, "AC_START_0 がスタートライン（%.1f m）" % s)
    o = orig["AC_START_0"]
    dot = m[8] * o[8] + m[10] * o[10]
    check(dot < -0.95, "AC_START_0 の向きが元の発進位置と逆（内積 %.2f）" % dot)
    bad = []
    for name, m in sorted(dm.items()):
        if not name.startswith(("AC_START_", "AC_PIT_", "AC_HOTLAP_")):
            continue
        s = line.project(m[12], m[14])
        x, y, z, l, r = line.at(s)
        fx, fz = line.heading(s)
        lx, lz = B.left_of(fx, fz)
        lat = (m[12] - x) * lx + (m[14] - z) * lz
        if not (-r + 1.0 < lat < l - 1.0) or m[8] * fx + m[10] * fz < 0.98 or abs(m[13] - y - 0.5) > 1.0:
            bad.append(name)
    check(not bad, "発進位置・ピット・ホットラップがコースの中で走行方向を向いている%s" % (
        "" if not bad else "（外れ: %s）" % ", ".join(bad)))
    for k in range(10):
        if "AC_TIME_%d_L" % k not in dm:
            break
        L, R = dm["AC_TIME_%d_L" % k], dm["AC_TIME_%d_R" % k]
        s = line.project((L[12] + R[12]) / 2, (L[14] + R[14]) / 2)
        fx, fz = line.heading(s)
        lx, lz = B.left_of(fx, fz)
        side_l = (L[12] - R[12]) * lx + (L[14] - R[14]) * lz
        check(side_l > 0, "AC_TIME_%d の L が走行方向の左（%.0f m 地点）" % (k, s))

    print("設定")
    mods = B.read_ini(os.path.join(out, "models.ini"))
    files = [dict(rows)["FILE"] for name, rows in mods if name.startswith(("MODEL_", "DYNAMIC_OBJECT_"))]
    check(files[0] == tid + ".kn5", "models.ini の先頭がこのレイアウトの kn5")
    missing = [f for f in files[1:] if not os.path.exists(os.path.join(src, f))]
    check(not missing, "参照する kn5 が元のコース MOD にある%s" % ("" if not missing else "（無い: %s）" % ", ".join(missing)))
    cams = [dict(rows) for name, rows in B.read_ini(os.path.join(out, "data", "cameras.ini")) if name.startswith("CAMERA_")]
    check(all(0 <= float(c["IN_POINT"]) < float(c["OUT_POINT"]) <= 1 for c in cams), "カメラの区間（%d 台）" % len(cams))
    for name in ("surfaces.ini", "map.ini", "cameras.ini"):
        check(os.path.exists(os.path.join(out, "data", name)), "data/%s" % name)

    if len(sys.argv) > 1:
        top_view(line, old, dm, sys.argv[1])
    if errors:
        sys.exit("検査で %d 件の問題が見つかりました" % len(errors))
    print("検査はすべて通りました")


def top_view(line, old, dm, path, scale=1.6, margin=30):
    """上面図: 灰色 = 元の AI ライン、白 = 逆回りの AI ライン、青 = ゴール、赤 = スタート、黄 = 発進位置。"""
    xs = [q[0] for q in old.pts + line.pts]
    zs = [q[2] for q in old.pts + line.pts]
    img = Image.new("RGB", (int((max(xs) - min(xs)) * scale + 2 * margin), int((max(zs) - min(zs)) * scale + 2 * margin)), (30, 40, 34))
    d = ImageDraw.Draw(img)
    to = lambda x, z: ((x - min(xs)) * scale + margin, (z - min(zs)) * scale + margin)
    for k in range(line.n):
        x, _, z, l, r = line.at(k)
        fx, fz = line.heading(k)
        lx, lz = B.left_of(fx, fz)
        d.line([to(x + lx * l, z + lz * l), to(x - lx * r, z - lz * r)], fill=(70, 74, 78))
    d.line([to(q[0], q[2]) for q in old.pts], fill=(150, 150, 150), width=1)
    d.line([to(q[0], q[2]) for q in line.pts] + [to(line.pts[0][0], line.pts[0][2])], fill=(255, 255, 255), width=2)
    for s in range(0, int(line.length), 100):
        x, _, z, _, _ = line.at(s)
        d.text(to(x, z), "%d" % s, fill=(255, 220, 120))
    for name, m in dm.items():
        c = to(m[12], m[14])
        if name.startswith("AC_TIME_"):
            d.ellipse([c[0] - 3, c[1] - 3, c[0] + 3, c[1] + 3], fill=(80, 140, 255))
        elif name.startswith("AC_START_"):
            d.line([c, (c[0] + m[8] * 8, c[1] + m[10] * 8)], fill=(255, 230, 0), width=2)
        elif name.startswith("AC_HOTLAP"):
            d.line([c, (c[0] + m[8] * 12, c[1] + m[10] * 12)], fill=(255, 120, 255), width=3)
    for s, rgb in ((0.0, (80, 140, 255)), (B.load_params()["positions"]["start_m"], (255, 60, 60))):
        x, _, z, l, r = line.at(s)
        fx, fz = line.heading(s)
        lx, lz = B.left_of(fx, fz)
        d.line([to(x + lx * l, z + lz * l), to(x - lx * r, z - lz * r)], fill=rgb, width=3)
    img.save(path)
    print("上面図: %s" % path)


if __name__ == "__main__":
    main()
