#!/usr/bin/env python3
"""生成した emc_suzuka_east を検査する（AC 不要）。

- AI ラインが閉じていて、元のレイアウトと同じ時計回りで、全周でコースの中（車体の半分 ＋ 余裕）にあり、縁石を踏まないこと
- 0 m がゴールの計時ライン（AC_TIME_0）上にあり、コントロールラインがスタートの control_to_start_m 手前にあること
- 発進位置・ピットのダミーがピットレーンの中で走行方向を向き、AC_START_0 がスタート位置にあること
- models.ini が参照する kn5 などが元のコース MOD にあり、先頭がこのレイアウトの kn5 であること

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


def area(pts):
    """北を上にした地図（東, 北）での符号付き面積。正なら反時計回り。"""
    n = len(pts)
    return sum(pts[i][0] * -pts[(i + 1) % n][2] - pts[(i + 1) % n][0] * -pts[i][2] for i in range(n)) / 2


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
    pos = p["positions"]
    print("AI ライン")
    gap = math.hypot(pts[-1][0] - pts[0][0], pts[-1][2] - pts[0][2])
    check(gap < 3.0, "閉じている（終点と始点の間 %.2f m）" % gap)
    steps = [math.hypot(pts[i + 1][0] - pts[i][0], pts[i + 1][2] - pts[i][2]) for i in range(len(pts) - 1)]
    check(max(steps) < 1.5 and min(steps) > 0.5, "点の間隔 %.2f〜%.2f m" % (min(steps), max(steps)))
    check(0.95 < line.length / old.length < 1.01, "1 周 %.1f m（元の AI ライン %.1f m、公式 %d m）" % (
        line.length, old.length, p["event"]["official_lap_m"]))
    check(area(pts) < 0 and area(old_pts) < 0, "時計回り（元のレイアウトと同じ）")
    # 元の AI ラインとコース幅の記録から、ラインがコースの中（端から車体の半分 ＋ 余裕）にあること
    half = p["line"]["half_width_m"]
    worst, same, n = 1e9, 0, 0
    for k in range(0, int(line.length), 5):
        x, _, z, _, _ = line.at(k)
        so = old.project(x, z)
        ox, _, oz, ol, orr = old.at(so)
        f, g = line.heading(k), old.heading(so)
        lx, lz = B.left_of(*g)
        lat = (x - ox) * lx + (z - oz) * lz
        worst = min(worst, ol - lat, orr + lat)
        same += f[0] * g[0] + f[1] * g[1] > 0.8
        n += 1
    check(worst > half - 0.05, "コースの端までの最小の余裕 %.2f m（車体の半分 ＋ 余裕 = %.2f m）" % (worst, half))
    check(same == n, "全周で元の走行方向と同じ向き（%d / %d 点）" % (same, n))
    # 縁石など（踏まない路面）までの距離。高さの差が 2.5 m 以内の点だけを見る
    kerb = B.avoid_points(p)
    near = 1e9
    for k in range(0, len(pts), 40):
        q = np.asarray(pts[k:k + 40])
        d2 = (q[:, None, 0] - kerb[None, :, 0]) ** 2 + (q[:, None, 2] - kerb[None, :, 2]) ** 2
        d2[np.abs(q[:, None, 1] - kerb[None, :, 1]) > 2.5] = np.inf
        near = min(near, float(np.sqrt(d2.min())))
    check(near > half - 0.15, "%s を踏まない（ラインから最も近い点まで %.2f m、車体の半分 0.32 m）" % (
        "・".join(p["line"]["avoid_surfaces"]), near))
    check(min(line.left) > 0.3 and min(line.right) > 0.3, "AI ラインの左右の幅（最小 左 %.1f m / 右 %.1f m）" % (min(line.left), min(line.right)))

    print("ダミー（%s.kn5）" % tid)
    dm = B.read_dummies(os.path.join(out, tid + ".kn5"))
    orig = B.read_dummies(os.path.join(src, p["source"]["layout_kn5"]))
    for kind in ("AC_START_", "AC_PIT_"):
        mine = sum(1 for k in dm if k.startswith(kind))
        theirs = sum(1 for k in orig if k.startswith(kind))
        check(mine >= theirs, "%s が %d 個（元の %d 個をすべて上書き）" % (kind + "n", mine, theirs))
    L, R = dm["AC_TIME_0_L"], dm["AC_TIME_0_R"]
    s0 = B.gate_station(line, (L[12], L[14]), (R[12], R[14]))
    s0 = min(s0, line.length - s0)
    check(s0 < 1.0, "0 m がゴールの計時ライン（AC_TIME_0）上（ずれ %.2f m）" % s0)
    fx, fz = line.heading(0.0)
    lx, lz = B.left_of(fx, fz)
    check((L[12] - R[12]) * lx + (L[14] - R[14]) * lz > 0, "AC_TIME_0 の L が走行方向の左")
    s_ctrl = B.gate_station(line, *B.control_gate(p))
    want = pos["start_m"] - pos["control_to_start_m"]
    check(abs(s_ctrl - want) < 1.0, "コントロールライン（元の AC_TIME_0）が %.1f m（スタートの %d m 手前）" % (s_ctrl, pos["control_to_start_m"]))
    m = dm["AC_START_0"]
    s = line.project(m[12], m[14])
    check(abs(s - pos["start_m"]) < 2.0, "AC_START_0 がスタート位置の横（%.1f m）" % s)
    pit = B.pit_line(p)
    bad = []
    for name, m in sorted(dm.items()):
        if not name.startswith(("AC_START_", "AC_PIT_")):
            continue
        k = pit.project(m[12], m[14])
        x, y, z, _, _ = pit.at(k)
        fx, fz = pit.heading(k)
        if math.hypot(m[12] - x, m[14] - z) > 0.5 or m[8] * fx + m[10] * fz < 0.98 or abs(m[13] - y - 0.5) > 0.3 \
                or B.beyond_edge(old, m[12], m[14]) < 1.0:
            bad.append(name)
    check(not bad, "発進位置・ピットがピットレーンの中（本コースの端より 1 m 以上外）で走行方向を向いている%s" % (
        "" if not bad else "（外れ: %s）" % ", ".join(bad)))
    m = dm["AC_HOTLAP_START_0"]
    check(abs(line.project(m[12], m[14]) - (line.length - pos["hotlap_before_m"])) < 2.0, "ホットラップの開始位置")

    print("設定")
    mods = B.read_ini(os.path.join(out, "models.ini"))
    files = [dict(rows)["FILE"] for name, rows in mods if name.startswith(("MODEL_", "DYNAMIC_OBJECT_"))]
    check(files[0] == tid + ".kn5", "models.ini の先頭がこのレイアウトの kn5")
    links = [x.strip() for x in open(os.path.join(out, "links.txt"), encoding="utf-8") if x.strip()]
    missing = [f for f in links if not os.path.exists(os.path.join(src, f))]
    check(not missing and len(links) == len(set(links)), "リンクする %d 個が元のコース MOD にある（重複なし）%s" % (
        len(links), "" if not missing else "（無い: %s）" % ", ".join(missing)))
    check(set(files[1:]) <= set(links), "models.ini の kn5 はすべてリンクする")
    cams = [dict(rows) for name, rows in B.read_ini(os.path.join(out, "data", "cameras.ini")) if name.startswith("CAMERA_")]
    check(all(0 <= float(c["IN_POINT"]) < float(c["OUT_POINT"]) <= 1 for c in cams), "カメラの区間（%d 台）" % len(cams))
    for name in ("surfaces.ini", "map.ini", "cameras.ini"):
        check(os.path.exists(os.path.join(out, "data", name)), "data/%s" % name)

    if len(sys.argv) > 1:
        top_view(p, line, old, pit, dm, sys.argv[1])
    if errors:
        sys.exit("検査で %d 件の問題が見つかりました" % len(errors))
    print("検査はすべて通りました")


def top_view(p, line, old, pit, dm, path, scale=1.6, margin=30):
    """上面図: 灰色 = 元の AI ライン、白 = 燃費の良いライン、水色 = ピットレーン、青 = ゴール、赤 = スタート、黄 = 発進位置。"""
    xs = [q[0] for q in old.pts + line.pts]
    zs = [q[2] for q in old.pts + line.pts]
    img = Image.new("RGB", (int((max(xs) - min(xs)) * scale + 2 * margin), int((max(zs) - min(zs)) * scale + 2 * margin)), (30, 40, 34))
    d = ImageDraw.Draw(img)
    to = lambda x, z: ((x - min(xs)) * scale + margin, (z - min(zs)) * scale + margin)
    for k in range(int(old.length)):
        x, _, z, l, r = old.at(k)
        fx, fz = old.heading(k)
        lx, lz = B.left_of(fx, fz)
        d.line([to(x + lx * l, z + lz * l), to(x - lx * r, z - lz * r)], fill=(70, 74, 78))
    d.line([to(q[0], q[2]) for q in pit.pts[:1100]], fill=(90, 160, 200), width=1)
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
    for s, rgb in ((0.0, (80, 140, 255)), (p["positions"]["start_m"], (255, 60, 60))):
        x, _, z, l, r = line.at(s)
        fx, fz = line.heading(s)
        lx, lz = B.left_of(fx, fz)
        d.line([to(x + lx * l, z + lz * l), to(x - lx * r, z - lz * r)], fill=rgb, width=3)
    img.save(path)
    print("上面図: %s" % path)


if __name__ == "__main__":
    main()
