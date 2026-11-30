#!/usr/bin/env python3
"""生成したコースを読み直して検査する（AC を起動せずに分かる範囲）。

使い方: python3 check_track.py [出力画像フォルダ]
"""
import math
import os
import struct
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(HERE)), "hurosiki", "tools"))
from geometry import ROOT, Course  # noqa: E402
from kn5_reader import Reader  # noqa: E402

CELL = 4.0
OSM_LAP = 2333.2


def read_meshes(path):
    """kn5 から {名前: (頂点, 三角形)} と {ダミー名: (位置, 前進方向)} を取り出す。"""
    r = Reader(open(path, "rb").read())
    r.p = 10
    for _ in range(r.take("i")):
        r.take("i"); r.string(); r.skip(r.take("i"))
    for _ in range(r.take("i")):
        r.string(); r.string(); r.skip(2 + 4)
        for _ in range(r.take("i")):
            r.string(); r.skip(40)
        for _ in range(r.take("i")):
            r.string(); r.take("i"); r.string()
    meshes, dummies = {}, {}

    def node():
        cls, name, nc, _ = r.take("i"), r.string(), r.take("i"), r.take("B")
        if cls == 1:
            m = r.take("16f")
            dummies[name] = (m[12:15], m[8:11], m[0:3])
        else:
            r.skip(3)
            nv = r.take("i")
            v = [struct.unpack_from("<3f", r.b, r.p + 44 * k) for k in range(nv)]
            r.skip(44 * nv)
            ni = r.take("i")
            idx = struct.unpack_from("<%dH" % ni, r.b, r.p)
            r.skip(2 * ni + 8 + 8 + 16 + 1)
            meshes[name] = (v, [idx[k:k + 3] for k in range(0, ni, 3)])
        for _ in range(nc):
            node()
    node()
    assert r.p == len(r.b), "kn5 の終端が一致しません"
    return meshes, dummies


class Ground:
    """上から見た三角形の索引。真下の高さを調べる。"""

    def __init__(self, meshes, prefixes):
        self.grid = {}
        for name, (v, tris) in meshes.items():
            if name.startswith(prefixes):
                for t in tris:
                    p = [v[k] for k in t]
                    for x in range(int(min(q[0] for q in p) // CELL), int(max(q[0] for q in p) // CELL) + 1):
                        for z in range(int(min(q[2] for q in p) // CELL), int(max(q[2] for q in p) // CELL) + 1):
                            self.grid.setdefault((x, z), []).append(p)

    def heights(self, x, z):
        out = []
        for a, b, c in self.grid.get((int(x // CELL), int(z // CELL)), ()):
            d = (b[2] - c[2]) * (a[0] - c[0]) + (c[0] - b[0]) * (a[2] - c[2])
            if abs(d) < 1e-9:
                continue
            u = ((b[2] - c[2]) * (x - c[0]) + (c[0] - b[0]) * (z - c[2])) / d
            w = ((c[2] - a[2]) * (x - c[0]) + (a[0] - c[0]) * (z - c[2])) / d
            if u >= -1e-4 and w >= -1e-4 and u + w <= 1 + 1e-4:
                out.append(u * a[1] + w * b[1] + (1 - u - w) * c[1])
        return out


def main():
    c = Course()
    out = os.path.join(ROOT, "build", c.p["track_id"])
    meshes, dummies = read_meshes(os.path.join(out, c.p["track_id"] + ".kn5"))
    fails = []

    def check(ok, text):
        print("  [%s] %s" % ("OK" if ok else "NG", text))
        if not ok:
            fails.append(text)

    need = ["AC_START_0", "AC_PIT_0", "AC_HOTLAP_START_0", "AC_TIME_0_L", "AC_TIME_0_R"]
    check(all(k in dummies for k in need), "必須の目印がそろっている")
    check(max(len(v) for v, _ in meshes.values()) < 65536, "頂点数が上限以内")
    for name, (v, tris) in meshes.items():
        if name.startswith(("1ROAD", "1PIT", "1GRASS")):
            down = 0
            for t in tris:
                a, b, d = (v[k] for k in t)
                down += ((b[2] - a[2]) * (d[0] - a[0]) - (b[0] - a[0]) * (d[2] - a[2])) < 0
            check(down == 0, "%s の面がすべて上向き（下向き %d / %d）" % (name, down, len(tris)))
    # 周長
    mid = [c.at(i, c.wo[i] / 2) for i in range(c.n)]
    lane = sum(math.dist(mid[k - 1], mid[k]) for k in range(c.n))
    check(abs(lane / OSM_LAP - 1) < 0.01, "本線中央の周長 %.1f m が OSM %.1f m と ±1%%" % (lane, OSM_LAP))
    check(math.dist(c.line[0], c.line[-1]) < 1.5, "AI ラインが閉じている（隙間 %.2f m）" % math.dist(c.line[0], c.line[-1]))
    # 路面の上に地形が出ていないか
    road, grass = Ground(meshes, ("1ROAD", "1PIT")), Ground(meshes, ("1GRASS_0",))
    miss = poke = 0
    gap = 9.0
    for i in range(0, c.n, 2):
        for f in (-0.9, -0.5, 0.02, 0.25, 0.5, 0.75, 0.98):
            t = c.wi[i] * f if f < 0 else c.wo[i] * f
            e, n = c.at(i, t)
            h = road.heights(e, -n)
            if not h:
                miss += 1
                continue
            for g in grass.heights(e, -n):
                gap = min(gap, min(h) - g)
                poke += g > min(h) - 0.02
    check(miss == 0, "車線のすべての点の下に路面がある（無い点 %d）" % miss)
    check(poke == 0, "地形が路面の上に出ていない（出ている点 %d、最小の隙間 %.3f m）" % (poke, gap))
    # 当たり判定の壁・景観が車線に食い込んでいないか
    cells = {}
    for i in range(c.n):
        cells.setdefault((int(c.m[i][0] // 10), int(c.m[i][1] // 10)), []).append(i)

    def lane_position(e, n):
        """(断面, 横位置, 車線の端からの距離)。正なら車線の内側。車線から遠ければ None。"""
        best = None
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for i in cells.get((int(e // 10) + dx, int(n // 10) + dy), ()):
                    x, y = e - c.m[i][0], n - c.m[i][1]
                    if abs(x * c.tan[i][0] + y * c.tan[i][1]) <= 0.6:
                        t = x * c.left[i][0] + y * c.left[i][1]
                        # ランプがある区間は、本線とランプの車線を別々に見る
                        for lo, hi in ((-c.wi[i], c.wo[i]), (c.rr[i], c.rl[i])):
                            d = min(t + lo * -1, hi - t)
                            if best is None or d > best[2]:
                                best = (i, t, d)
        return best

    walls = 9.0
    for name, (v, tris) in meshes.items():
        if name.startswith("1WALL"):
            for p in set((round(q[0], 2), round(q[2], 2)) for q in v):
                r = lane_position(p[0], -p[1])
                if r:
                    walls = min(walls, -r[2])
    check(walls > 0.4, "壁と車線の端の距離 最小 %.2f m" % walls)
    scene, _ = read_meshes(os.path.join(out, c.p["track_id"] + "_scenery.kn5"))
    bad = {}
    for name, (v, tris) in scene.items():
        if name.startswith(("terrain", "far", "hill", "road_text", "tree")):
            continue
        for t in tris:   # 三角形の辺の上も調べる（長い梁は頂点が車線の外にあるため）
            p = [v[k] for k in t]
            for a, b in ((0, 1), (1, 2), (2, 0)):
                m = max(int(math.dist(p[a], p[b]) / 1.0), 1)
                for k in range(m + 1):
                    q = [p[a][x] + (p[b][x] - p[a][x]) * k / m for x in range(3)]
                    r = lane_position(q[0], -q[2])
                    if r and r[2] > 0.0 and 0.1 < q[1] - c.height(r[0], r[1]) < 3.5:
                        bad[name] = bad.get(name, 0) + 1
    check(not bad, "車線の上（高さ 3.5m 以下）に景観が無い %s" % (bad or ""))
    near = {"tree_shrub": 9.0, "tree_0": 9.0}
    for name, (v, tris) in scene.items():
        for pref in near:
            if name.startswith(pref):
                for k in range(0, len(v), 4):
                    r = lane_position((v[k][0] + v[k + 1][0]) / 2, -(v[k][2] + v[k + 1][2]) / 2)
                    # 低木は葉の端まで、木は幹の位置で測る
                    half = math.hypot(v[k + 1][0] - v[k][0], v[k + 1][2] - v[k][2]) / 2 if pref == "tree_shrub" else 0.0
                    if r:
                        near[pref] = min(near[pref], -r[2] - half)
    check(near["tree_0"] > 3.0, "木の幹と車線の端の距離 最小 %.1f m（9 は 9m 以上）" % near["tree_0"])
    check(near["tree_shrub"] > 0.5, "低木の葉と車線の端の距離 最小 %.1f m" % near["tree_shrub"])
    poke = 0
    ground = Ground(scene, ("terrain",))
    for i in range(0, c.n, 2):
        for f in (0.02, 0.5, 0.98):
            e, n = c.at(i, c.wo[i] * f)
            poke += any(g > c.height(i, c.wo[i] * f) - 0.02 for g in ground.heights(e, -n))
    check(poke == 0, "描画用の地表が路面の上に出ていない（出ている点 %d）" % poke)
    # 発進位置
    for name in sorted(dummies):
        if name.startswith(("AC_START", "AC_PIT", "AC_HOTLAP")):
            (x, y, z), f, left = dummies[name]
            h = road.heights(x, z)
            i = min(range(c.n), key=lambda k: math.dist(c.m[k], (x, -z)))
            dot = f[0] * c.tan[i][0] - f[2] * c.tan[i][1]
            check(bool(h) and 0.05 < y - max(h) < 0.6 and dot > 0.99,
                  "%s は路面の %.2f m 上、走行方向との一致 %.3f" % (name, y - max(h) if h else float("nan"), dot))
    # AI ライン
    d = open(os.path.join(out, "ai", "fast_lane.ai"), "rb").read()
    ver, n = struct.unpack_from("<2i", d, 0)
    check(ver == 7 and n == c.n and len(d) == 16 + 20 * n + 4 + 72 * n + 4, "fast_lane.ai の形式（%d 点）" % n)
    pts = [struct.unpack_from("<4f", d, 16 + 20 * k) for k in range(n)]
    off = sum(1 for p in pts if not any(abs(h - p[1]) < 0.06 for h in road.heights(p[0], p[2])))
    check(off == 0, "AI ラインの全点が路面上（外れ %d 点）" % off)
    check(abs(pts[-1][3] - c.lap) < 2, "AI ラインの距離 %.1f m（周長 %.1f m）" % (pts[-1][3], c.lap))
    # 勾配・曲率・段差
    flat = [p[1] for k, p in enumerate(pts) if c.curvy[k] < 0.01]
    check(max(flat) - min(flat) < 0.25, "直線部の AI ラインの高低差 %.3f m" % (max(flat) - min(flat)))
    grade = max(abs(pts[k][1] - pts[k - 4][1]) / 4 for k in range(4, n))
    check(grade < 0.08, "AI ラインの最大勾配 %.2f %%" % (grade * 100))
    kink = 0.0
    radius = 9e9
    for k in range(n):
        a, b, e = pts[k - 8], pts[k], pts[(k + 8) % n]
        u, v = (b[0] - a[0], b[2] - a[2]), (e[0] - b[0], e[2] - b[2])
        ang = abs(math.remainder(math.atan2(v[1], v[0]) - math.atan2(u[1], u[0]), math.tau))
        radius = min(radius, 8 / max(ang, 1e-6))
        p, q, r = pts[k - 1], pts[k], pts[(k + 1) % n]
        kink = max(kink, abs(p[1] - 2 * q[1] + r[1]))
    check(radius > 10, "AI ラインの最小半径 %.1f m" % radius)
    check(kink < 0.02, "AI ラインの上下の折れ（1m 間隔の2階差分）最大 %.4f m" % kink)
    bank = [(c.height(i, c.wo[i]) - c.height(i, 0)) / c.wo[i] * 100 for i in range(c.n)]
    print("  横断勾配（外側が高いと正）: 最小 %.1f %% / 最大 %.1f %%" % (min(bank), max(bank)))
    print("  8 周の走行距離: AI ライン %.0f m、本線中央 %.0f m（いずれもスタート→ゴール）/ 公表値 %d m" % (
        8 * c.lap - 241, 8 * lane - 241, c.p["event"]["published_distance_m"]))
    if len(sys.argv) > 1:
        picture(c, meshes, dummies, sys.argv[1])
    print("結果: %s" % ("すべて合格" if not fails else "不合格 %d 件" % len(fails)))
    return 1 if fails else 0


def picture(c, meshes, dummies, folder):
    """上面図（高さを明るさで表示）と、折り返しの拡大図。"""
    from PIL import Image, ImageDraw
    cols = {"1GRASS": (80, 110, 60), "1ROAD": (110, 110, 115), "1PIT": (150, 130, 90), "1WALL": (220, 120, 60),
            "line": (255, 255, 255), "tunnel": (150, 150, 160), "shed": (190, 180, 150), "toll": (190, 180, 150)}
    views = {"top": ((-470, 470), (-370, 390), 1.6), "ne": ((330, 465), (285, 375), 9), "sw": ((-475, -320), (-370, -260), 9),
             "toll": ((20, 300), (20, 270), 4.5)}
    for nm, ((e0, e1), (n0, n1), k) in views.items():
        img = Image.new("RGB", (int((e1 - e0) * k), int((n1 - n0) * k)), (30, 40, 30))
        d = ImageDraw.Draw(img)
        for pref in ("1GRASS", "1ROAD", "1PIT", "line", "1WALL", "shed", "toll", "tunnel"):
            for name, (v, tris) in meshes.items():
                if name.startswith(pref):
                    for t in tris:
                        p = [v[x] for x in t]
                        shade = 0.75 + 0.12 * min(max(sum(q[1] for q in p) / 3, 0), 4) if pref in ("1ROAD", "1GRASS", "1PIT") else 1
                        d.polygon([((q[0] - e0) * k, (n1 + q[2]) * k) for q in p], fill=tuple(int(min(x * shade, 255)) for x in cols[pref]))
        d.line([((q[0] - e0) * k, (n1 - q[2]) * k) for q in c.line], fill=(255, 60, 60), width=2)
        for name, ((x, _, z), f, _) in dummies.items():
            if name.startswith("AC_"):
                a = ((x - e0) * k, (n1 + z) * k)
                d.line([a, (a[0] + f[0] * 5 * k, a[1] + f[2] * 5 * k)], fill=(80, 200, 255), width=3)
                d.ellipse((a[0] - 4, a[1] - 4, a[0] + 4, a[1] + 4), fill=(80, 200, 255))
        img.save(os.path.join(folder, "check_%s.png" % nm))


if __name__ == "__main__":
    sys.exit(main())
