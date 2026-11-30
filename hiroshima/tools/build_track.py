#!/usr/bin/env python3
"""Assetto Corsa のコース一式を build/<track_id>/ に生成する（Blender・ksEditor 不要）。

使い方: python3 build_track.py
必要   : python3 と Pillow（画像生成用）
"""
import io
import json
import math
import os
import random
import shutil
import struct
import sys

from PIL import Image, ImageDraw

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(HERE)), "hurosiki", "tools"))
from geometry import ROOT, Course, interp  # noqa: E402
from kn5_writer import Material, Mesh, Node, write_kn5  # noqa: E402

MAX_VERTS = 60000
MATERIALS = ["asphalt", "pit", "grass", "concrete", "line", "roof", "paint_red", "paint_blue"]


# ---------------------------------------------------------------- 形状の部品
def ac(e, h, n):
    """コース座標（東, 高さ, 北）→ AC の座標（X=東, Y=上, Z=南）。"""
    return (e, h, -n)


class Builder:
    """同じ名前の接頭辞のメッシュを、頂点数の上限で分割しながら貯める。"""

    def __init__(self, materials=None):
        self.materials = materials or MATERIALS
        self.meshes = []
        self.open = {}
        self.count = {}

    def mesh(self, prefix, material, need=0):
        m = self.open.get(prefix)
        if m is None or len(m.vertices) + need > MAX_VERTS:
            k = self.count.get(prefix, 0)
            self.count[prefix] = k + 1
            m = self.open[prefix] = Mesh("%s_%02d" % (prefix, k), self.materials.index(material))
            self.meshes.append(m)
        return m

    def tri(self, m, pts, uv, up=None):
        """3点の面。up=True なら必ず上向きにする。"""
        a, b, c = pts
        ab = [b[i] - a[i] for i in range(3)]
        acv = [c[i] - a[i] for i in range(3)]
        nrm = (ab[1] * acv[2] - ab[2] * acv[1], ab[2] * acv[0] - ab[0] * acv[2], ab[0] * acv[1] - ab[1] * acv[0])
        if math.sqrt(sum(v * v for v in nrm)) < 1e-6:
            return
        if up and nrm[1] < 0:
            b, c, uv = c, b, (uv[0], uv[2], uv[1])
            nrm = tuple(-v for v in nrm)
        m.add_tri(*[m.add_vertex(p, nrm, t) for p, t in zip((a, b, c), uv)])

    def quad(self, m, a, b, c, d, uv=((0, 0), (1, 0), (1, 1), (0, 1)), up=None):
        self.tri(m, (a, b, c), (uv[0], uv[1], uv[2]), up)
        self.tri(m, (a, c, d), (uv[0], uv[2], uv[3]), up)

    def sheet(self, prefix, material, grid, uv_scale, closed=True):
        """[断面][横] の点の格子を、頂点を共有した上向きの面にする（路面用）。法線は滑らか。"""
        n, k = len(grid), len(grid[0])
        rows = list(range(n)) + ([0] if closed else [])
        nrm = []
        for i in range(n):
            row = []
            for j in range(k):
                a = grid[(i + 1) % n if closed else min(i + 1, n - 1)][j]
                b = grid[(i - 1) % n if closed else max(i - 1, 0)][j]
                c, d = grid[i][min(j + 1, k - 1)], grid[i][max(j - 1, 0)]
                u, v = [a[x] - b[x] for x in range(3)], [c[x] - d[x] for x in range(3)]
                w = (u[1] * v[2] - u[2] * v[1], u[2] * v[0] - u[0] * v[2], u[0] * v[1] - u[1] * v[0])
                s = -1.0 if w[1] < 0 else 1.0
                w = tuple(s * x for x in w)
                row.append(w if sum(x * x for x in w) > 1e-12 else (0.0, 1.0, 0.0))
            nrm.append(row)
        block = MAX_VERTS // k - 1
        for start in range(0, len(rows) - 1, block):
            part = rows[start:start + block + 1]
            m = Mesh("%s_%02d" % (prefix, self.count.get(prefix, 0)), self.materials.index(material))
            self.count[prefix] = self.count.get(prefix, 0) + 1
            self.meshes.append(m)
            ids = [[m.add_vertex(grid[i][j], nrm[i][j], (grid[i][j][0] / uv_scale, grid[i][j][2] / uv_scale))
                    for j in range(k)] for i in part]
            for r in range(len(part) - 1):
                for j in range(k - 1):
                    for t in ((ids[r][j], ids[r][j + 1], ids[r + 1][j + 1]), (ids[r][j], ids[r + 1][j + 1], ids[r + 1][j])):
                        p = [m.vertices[x][0] for x in t]
                        ny = ((p[1][2] - p[0][2]) * (p[2][0] - p[0][0]) - (p[1][0] - p[0][0]) * (p[2][2] - p[0][2]))
                        if abs(ny) < 1e-7:
                            continue
                        m.add_tri(*(t if ny > 0 else (t[0], t[2], t[1])))

    def box(self, prefix, material, centre, axis, length, width, h0, h1):
        """水平な向き axis（東,北）に沿った直方体。"""
        m = self.mesh(prefix, material, 36)
        ex, ny = axis
        c = []
        for a, b in ((-1, -1), (1, -1), (1, 1), (-1, 1)):
            c.append((centre[0] + ex * a * length / 2 - ny * b * width / 2,
                      centre[1] + ny * a * length / 2 + ex * b * width / 2))
        lo = [ac(p[0], h0, p[1]) for p in c]
        hi = [ac(p[0], h1, p[1]) for p in c]
        faces = [(hi[0], hi[1], hi[2], hi[3]), (lo[3], lo[2], lo[1], lo[0])]
        faces += [(lo[i], lo[(i + 1) % 4], hi[(i + 1) % 4], hi[i]) for i in range(4)]
        uv = ((0, 1), (1, 1), (1, 0), (0, 0))
        for f in faces:
            self.quad(m, *f, uv=uv)


# ---------------------------------------------------------------- コース本体
def road(b, c):
    a = c.p["assumed"]
    main, pit, island = [], [], []
    for i in range(c.n):
        # 内側の路肩 → 内側の平坦車線 → 本線 → 外側の路肩
        ts = [-c.wi[i] - a["inner_shoulder"]] + [-c.wi[i] * f for f in (1, 0.75, 0.5, 0.25)]
        ts += [c.wo[i] * j / (c.LATERALS - 1) for j in range(c.LATERALS)]
        out = c.wo[i] + (a["outer_shoulder"] if c.rl[i] - c.wo[i] < 0.5 else 0.0)
        main.append([ac(*p) for p in points(c, i, ts + [out])])
        if c.rl[i] - c.wo[i] >= 0.5:
            pit.append((i, [ac(*p) for p in points(c, i, [c.rp[i] + (c.rl[i] - c.rp[i]) * f for f in (0, 0.25, 0.5, 0.75, 1)] + [c.rl[i] + a["outer_shoulder"]])]))
            if c.rp[i] - c.wo[i] > 0.05:
                island.append((i, [ac(*p) for p in points(c, i, [c.wo[i], c.rp[i]])]))
    b.sheet("1ROAD", "asphalt", main, 4.0)
    for prefix, mat, rows in (("1PIT", "pit", pit), ("1GRASS_ISLAND", "grass", island)):
        run = []
        for i, pts in rows + [(None, None)]:
            if run and (i is None or i != run[-1][0] + 1):
                if len(run) > 1:
                    b.sheet(prefix, mat, [p for _, p in run], 4.0, closed=False)
                run = []
            if i is not None:
                run.append((i, pts))


def points(c, i, ts):
    res = []
    for t in ts:
        e, n = c.at(i, t)
        res.append((e, c.height(i, t), n))
    return res


def markings(b, c):
    """白線（見た目だけ。路面の 8mm 上に置く）。"""
    north = c.p["straight"]["north"]

    def stripe(t_of, width, on):
        m = None
        for i in range(c.n):
            j = (i + 1) % c.n
            t0, t1 = t_of(i), t_of(j)
            if t0 is None or t1 is None or not on(i):
                continue
            m = b.mesh("line", "line", 6)
            q = []
            for k, t in ((i, t0), (j, t1)):
                for s in (-width / 2, width / 2):
                    e, n = c.at(k, t + s)
                    q.append(ac(e, c.height(k, t + s) + 0.008, n))
            b.quad(m, q[0], q[1], q[3], q[2], up=True)

    stripe(lambda i: 0.0, 0.2, lambda i: True)
    stripe(lambda i: c.wo[i] if c.rl[i] - c.wo[i] < 0.5 else None, 0.2, lambda i: True)
    stripe(lambda i: -c.wi[i] if c.wi[i] > 0.6 else None, 0.2, lambda i: True)
    lane = north["right"] - north["lane"]
    south = c.p["straight"]["south"]

    def dash(i):   # 車線境界の破線（8m 引いて 12m 空ける。位相は航空写真の実測）
        st = north if c.is_north(i) else south
        return (c.sd[i][0] - st["dash_start"]) % 20 < 8
    stripe(lambda i: lane if c.curvy[i] < 0.3 else None, 0.15, dash)
    stripe(lambda i: c.rl[i] if c.rl[i] - c.wo[i] >= 0.5 else None, 0.2, lambda i: True)
    stripe(lambda i: c.rr[i] if c.rr[i] - c.wo[i] >= 0.5 else None, 0.2, lambda i: True)
    # スタートライン（赤）・ゴールライン（青）
    for s, mat in ((c.p["positions"]["start_s"], "paint_red"), (c.p["positions"]["goal_s"], "paint_blue")):
        i = c.station(s)
        m = b.mesh("line_" + mat, mat, 60)
        for k in range(8):
            t0, t1 = c.wo[i] * k / 8, c.wo[i] * (k + 1) / 8
            q = [ac(e, h + 0.012, n) for t in (t0, t1) for e, h, n in [points(c, i, [t])[0], points(c, (i + 1) % c.n, [t])[0]]]
            b.quad(m, q[0], q[1], q[3], q[2], up=True)


def rail_t(c, i, side):
    """ガードレールの横位置（side: 1=外側、-1=内側）。直線の内側は中央分離帯の中央になる。"""
    a = c.p["assumed"]
    if side > 0:
        return c.rl[i] + a["outer_shoulder"] + a["wall_offset"]
    return -c.wi[i] - a["inner_rail_offset"]


def walls(b, c):
    """ガードレールの当たり判定（両面・見えない）。外側と、中央分離帯・折り返しの内側。見た目は景観の kn5 で描く。"""
    a = c.p["assumed"]
    for i, side in [(i, s) for s in (1, -1) for i in range(c.n)]:
        j = (i + 1) % c.n
        q = []
        for k in (i, j):
            t = rail_t(c, k, side)
            e, n = c.at(k, t)
            h = c.height(k, c.rl[k] if side > 0 else -c.wi[k])
            q.append((ac(e, h - 0.3, n), ac(e, h + a["wall_height"], n)))
        m = b.mesh("1WALL", "concrete", 12)
        uv = ((0, 1), (1, 1), (1, 0), (0, 0))
        b.quad(m, q[0][0], q[1][0], q[1][1], q[0][1], uv)
        b.quad(m, q[1][0], q[0][0], q[0][1], q[1][1], uv)


def terrain(b, c, grid_m=4.0):
    """周囲の地形。道路の近くは路面の少し下に下げて、路面と重ならないようにする。

    戻り値は (原点の東, 原点の北, 間隔, 高さの格子)。景観の地表も同じ格子で描く。
    """
    es, ns = [q[0] for q in c.m], [q[1] for q in c.m]
    e0, n0 = min(es) - 50, min(ns) - 50
    w, h = int((max(es) + 50 - e0) / grid_m) + 1, int((max(ns) + 50 - n0) / grid_m) + 1
    base = c.p["origin"]["base_elevation"]
    z = [[None] * w for _ in range(h)]
    for y in range(h):
        for x in range(w):
            v = c.dem(e0 + x * grid_m, n0 + y * grid_m)
            z[y][x] = v - base if v is not None else None
    limit = {}
    near = set()
    for i in range(c.n):
        lo, hi = -c.wi[i] - 5.0, c.rl[i] + 6.0
        t = lo
        while t <= hi:
            e, n = c.at(i, t)
            edge = min(max(t, -c.wi[i]), c.rl[i])
            top = c.height(i, edge) - (0.15 if edge == t else 0.15 + 0.02 * abs(t - edge))
            for dx in (0, 1):
                for dy in (0, 1):
                    k = (int((e - e0) // grid_m) + dx, int((n - n0) // grid_m) + dy)
                    limit[k] = min(limit.get(k, 1e9), top)
            t += 1.0
        for t in range(int(lo) - 60, int(hi) + 60, 3):
            e, n = c.at(i, t)
            near.add((int((e - e0) // grid_m), int((n - n0) // grid_m)))
    for (x, y), top in limit.items():
        if 0 <= x < w and 0 <= y < h:
            z[y][x] = min(z[y][x], top) if z[y][x] is not None else top
    pts = {}
    for y in range(h - 1):
        for x in range(w - 1):
            if (x, y) not in near or any(z[y + dy][x + dx] is None for dx in (0, 1) for dy in (0, 1)):
                continue
            m = b.mesh("1GRASS", "grass", 4)
            q = []
            for dx, dy in ((0, 0), (1, 0), (1, 1), (0, 1)):
                key = (m.name, x + dx, y + dy)
                if key not in pts:
                    e, n = e0 + (x + dx) * grid_m, n0 + (y + dy) * grid_m
                    zx = [z[y + dy][min(max(x + dx + s, 0), w - 1)] for s in (-1, 1)]
                    zy = [z[min(max(y + dy + s, 0), h - 1)][x + dx] for s in (-1, 1)]
                    here = z[y + dy][x + dx]
                    zx = [v if v is not None else here for v in zx]
                    zy = [v if v is not None else here for v in zy]
                    nrm = (-(zx[1] - zx[0]), 2 * grid_m, (zy[1] - zy[0]))
                    pts[key] = m.add_vertex(ac(e, here, n), nrm, (e / 12, -n / 12))
                q.append(pts[key])
            m.add_quad(q[0], q[1], q[2], q[3])
    return e0, n0, grid_m, z


def structures(b, c):
    """トンネルの外壁の当たり判定（見えない）。見た目は景観の kn5 で描く。"""
    tn, st = c.p["tunnel"], c.p["straight"]
    s0, s1 = tn["s_from"], tn["s_to"]
    h0 = 0.45
    for d in (st["north"]["left"] - 2.6, st["south"]["left"] + 2.6):
        b.box("1WALL_TUNNEL", "concrete", c.from_sd((s0 + s1) / 2, d), (c.ux, c.uy), s1 - s0, 0.6, h0 - 0.5, h0 + tn["height"])


# ---------------------------------------------------------------- 発進位置など
def marker(name, c, i, t, up=0.3, lateral_only=None):
    e, n = c.at(i, t)
    f = c.tan[i]
    z = (f[0], 0.0, -f[1])           # 前進方向（AC 座標）
    x = (z[2], 0.0, -z[0])           # 左 = 上 × 前
    return Node(name, ac(e, c.height(i, t) + up, n), axes=(x, (0.0, 1.0, 0.0), z))


def markers(c):
    pos, ln = c.p["positions"], c.p["line"]["straight_offset"]
    start, goal, pit = c.station(pos["start_s"]), c.station(pos["goal_s"]), c.station(pos["pit_s"])
    out = []
    for k in range(4):
        # 発進位置: スタートラインの手前。左右の車線に交互に並べる
        i = (start - 3 - 8 * k) % c.n
        out.append(marker("AC_START_%d" % k, c, i, ln if k % 2 == 0 else c.wo[i] - ln))
        j = (pit - 7 * k) % c.n
        out.append(marker("AC_PIT_%d" % k, c, j, (c.rr[j] + c.rl[j]) / 2))
    out.append(marker("AC_HOTLAP_START_0", c, (goal - 120) % c.n, ln))
    out.append(marker("AC_TIME_0_L", c, goal, c.rl[goal] + 2))
    out.append(marker("AC_TIME_0_R", c, goal, -1.5))
    return out


# ---------------------------------------------------------------- AI ライン
def write_ai(path, pts, left, right):
    """fast_lane.ai / pit_lane.ai（version 7、末尾の格子なし）。pts は AC 座標。"""
    n = len(pts)
    cum = [0.0]
    for a, b in zip(pts, pts[1:]):
        cum.append(cum[-1] + math.dist(a, b))
    closed = math.dist(pts[-1], pts[0]) < 3.0
    out = struct.pack("<4i", 7, n, 0, 0)
    for k, p in enumerate(pts):
        out += struct.pack("<4fi", *p, cum[k], k)
    out += struct.pack("<i", n)
    for k in range(n):
        a = pts[k - 1] if closed or k else pts[k]
        d = pts[(k + 1) % n] if closed or k + 1 < n else pts[k]
        f = [d[x] - a[x] for x in range(3)]
        l = math.sqrt(sum(v * v for v in f)) or 1.0
        f = [v / l for v in f]
        u = [pts[k][x] - a[x] for x in range(3)]
        v = [d[x] - pts[k][x] for x in range(3)]
        cross = u[0] * v[2] - u[2] * v[0]
        lu, lv = math.hypot(u[0], u[2]), math.hypot(v[0], v[2])
        curv = 2 * cross / (lu * lv * (lu + lv)) if lu * lv > 1e-9 else 0.0
        radius = min(1 / abs(curv), 9000.0) if abs(curv) > 1e-5 else 9000.0
        out += struct.pack("<18f", 12.0, 0.5, 0.0, 0.0, radius, left[k], right[k], 0.0,
                           1.0 if curv > 0 else -1.0, 0.0, 1.0, 0.0,
                           math.dist(pts[k], a), f[0], f[1], f[2], 0.0, f[1])
    out += struct.pack("<i", 0)
    with open(path, "wb") as fp:
        fp.write(out)


def ai_lines(c, folder):
    os.makedirs(folder, exist_ok=True)
    pts = [ac(*q) for q in c.line]
    write_ai(os.path.join(folder, "fast_lane.ai"), pts,
             [c.rl[i] - c.offset[i] for i in range(c.n)], [c.offset[i] + c.wi[i] for i in range(c.n)])
    # ピットレーン: ランプの中央。前後は本線のラインにつなぐ
    r = c.p["ramp"]["left"]
    rows = [i for i in range(c.n) if c.is_north(i) and r[0][0] - 5 <= c.sd[i][0] <= r[-1][0] + 5]
    rows.sort(key=lambda i: c.sd[i][0])
    pit, left, right = [], [], []
    for i in rows:
        w = c.rl[i] - c.wo[i]
        blend = min(w / 4.0, 1.0)
        t = c.offset[i] * (1 - blend) + (c.rr[i] + c.rl[i]) / 2 * blend
        e, h, n = points(c, i, [t])[0]
        pit.append(ac(e, h, n))
        left.append(max(c.rl[i] - t, 0.5))
        right.append(2.0)
    write_ai(os.path.join(folder, "pit_lane.ai"), pit, left, right)


# ---------------------------------------------------------------- テクスチャと設定ファイル
def png(img):
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


def noise(rgb, amount, size=256, seed=1):
    rnd = random.Random(seed)
    img = Image.new("RGB", (size, size))
    px = img.load()
    for y in range(size):
        for x in range(size):
            d = rnd.uniform(-amount, amount)
            px[x, y] = tuple(int(min(max(v + d, 0), 255)) for v in rgb)
    return img


def asphalt(rgb=(104, 99, 95), seed=1, size=512):
    """骨材の粒と、ゆるい色むらのある舗装（継ぎ目なく並ぶ）。"""
    rnd = random.Random(seed)
    n = 8
    low = [[rnd.uniform(-7, 7) for _ in range(n)] for _ in range(n)]
    img = Image.new("RGB", (size, size))
    px = img.load()
    for y in range(size):
        for x in range(size):
            fx, fy = x / size * n, y / size * n
            i, j = int(fx), int(fy)
            u, v = fx - i, fy - j
            a = (low[j][i] * (1 - u) + low[j][(i + 1) % n] * u) * (1 - v) + (low[(j + 1) % n][i] * (1 - u) + low[(j + 1) % n][(i + 1) % n] * u) * v
            g = rnd.random()
            d = a + rnd.uniform(-11, 11) + (26 if g > 0.975 else -24 if g < 0.03 else 0)
            px[x, y] = tuple(int(min(max(c + d, 0), 255)) for c in rgb)
    return img


def textures():
    return {"asphalt.png": png(asphalt()), "pit.png": png(asphalt((112, 108, 103), 2)),
            "grass.png": png(noise((74, 96, 52), 24, seed=3)), "concrete.png": png(noise((168, 166, 160), 12, seed=4)),
            "line.png": png(noise((232, 232, 228), 8, 64, 5)), "roof.png": png(noise((196, 190, 176), 10, 64, 6)),
            "paint_red.png": png(noise((200, 40, 40), 8, 32, 7)), "paint_blue.png": png(noise((40, 70, 200), 8, 32, 8))}


def materials():
    props = {"ksAmbient": 0.4, "ksDiffuse": 0.4, "ksSpecular": 0.05, "ksSpecularEXP": 10, "ksEmissive": 0, "ksAlphaRef": 0}
    return [Material(name, "ksPerPixel", dict(props), {"txDiffuse": name + ".png"}) for name in MATERIALS]


def outline(c, size, margin, width, colour, scale=None):
    xs, ys = [q[0] for q in c.line], [-q[2] for q in c.line]
    scale = scale or min((size[0] - 2 * margin) / (max(xs) - min(xs)), (size[1] - 2 * margin) / (max(ys) - min(ys)))
    img = Image.new("RGBA", size, (0, 0, 0, 0))
    pts = [((x - min(xs)) * scale + margin, (y - min(ys)) * scale + margin) for x, y in zip(xs, ys)]
    ImageDraw.Draw(img).line(pts + [pts[0]], fill=colour, width=width, joint="curve")
    return img


def surfaces(friction):
    rows = [("ROAD", friction, 1, 0, 0, ""), ("PIT", friction, 1, 1, 0, ""), ("GRASS", 0.6, 0, 0, 1, "grass.wav")]
    out = ""
    for k, (key, mu, valid, pit, dirt, wav) in enumerate(rows):
        out += ("[SURFACE_%d]\nKEY=%s\nFRICTION=%s\nDAMPING=0\nWAV=%s\nWAV_PITCH=0\nFF_EFFECT=NULL\nDIRT_ADDITIVE=%d\n"
                "BLACK_FLAG_TIME=0\nIS_VALID_TRACK=%d\nSIN_HEIGHT=0\nSIN_LENGTH=0\nIS_PITLANE=%d\nVIBRATION_GAIN=0\n"
                "VIBRATION_LENGTH=0\n\n" % (k, key, mu, wav, dirt, valid, pit))
    return out


def put(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


def config(c, out, tid):
    put(out + "/data/surfaces.ini", surfaces(c.p["assumed"]["friction"]))
    put(out + "/data/lighting.ini", "[LIGHTING]\nSUN_PITCH_ANGLE=45\nSUN_HEADING_ANGLE=30\n")
    put(out + "/data/groove.ini", "[HEADER]\nGROOVES_NUMBER=0\n")
    put(out + "/data/audio_sources.ini", "")
    put(out + "/data/crew.ini", "[HEADER]\nSIDE=-1\n")
    put(out + "/models.ini", "".join("[MODEL_%d]\nFILE=%s.kn5\nPOSITION=0,0,0\nROTATION=0,0,0\n\n" % (k, f)
                                     for k, f in enumerate((tid, tid + "_scenery"))))
    xs, zs = [q[0] for q in c.line], [-q[2] for q in c.line]
    margin, scale = 20, 1.0
    w, h = int((max(xs) - min(xs)) + 2 * margin), int((max(zs) - min(zs)) + 2 * margin)
    put(out + "/data/map.ini", "[PARAMETERS]\nWIDTH=%d\nHEIGHT=%d\nMARGIN=%d\nSCALE_FACTOR=%s\nMAX_SIZE=1600\nX_OFFSET=%.3f\n"
        "Z_OFFSET=%.3f\nDRAWING_SIZE=10\n" % (w, h, margin, scale, margin - min(xs), margin - min(zs)))
    outline(c, (w, h), margin, 6, (255, 255, 255, 255), scale).save(out + "/map.png")
    os.makedirs(out + "/ui", exist_ok=True)
    outline(c, (512, 512), 30, 6, (255, 255, 255, 255)).save(out + "/ui/outline.png")
    prev = Image.new("RGB", (355, 200), (52, 74, 48))
    prev.paste(outline(c, (355, 200), 20, 5, (235, 235, 235, 255)), (0, 0), outline(c, (355, 200), 20, 5, (235, 235, 235, 255)))
    prev.save(out + "/ui/preview.png")
    put(out + "/ui/ui_track.json", json.dumps({
        "name": c.p["name"],
        "description": "Expressway driving course of the Hiroshima prefectural driving licence center, venue of the Super Mileage Car "
                       "Challenge Hiroshima. Built from GSI elevation/aerial data and OpenStreetMap.",
        "tags": ["circuit", "eco mileage", "japan"], "geotags": ["34.4135", "132.3913"], "country": "Japan", "city": "Hiroshima",
        "length": "%d" % round(c.lap), "width": "7", "pitboxes": "4", "run": "clockwise"}, ensure_ascii=False, indent=1))


def main():
    c = Course()
    tid = c.p["track_id"]
    out = os.path.join(ROOT, "build", tid)
    shutil.rmtree(out, ignore_errors=True)
    os.makedirs(out)
    b = Builder()
    road(b, c)
    ground = terrain(b, c)
    walls(b, c)
    markings(b, c)
    structures(b, c)
    for m in b.meshes:
        if m.name.startswith(("1WALL", "1GRASS_0")):
            m.renderable = False   # 当たり判定だけ。見た目は景観の kn5
    root = Node("root")
    for m in b.meshes:
        root.add(m)
    for n in markers(c):
        root.add(n)
    write_kn5(os.path.join(out, tid + ".kn5"), root, materials(), textures())
    build_scenery.build(c, ground, os.path.join(out, tid + "_scenery.kn5"))
    ai_lines(c, os.path.join(out, "ai"))
    config(c, out, tid)
    print("コースを生成しました: %s" % out)
    print("  AI ライン 1 周 %.1f m / M 線 %d m / メッシュ %d 個（頂点 %d、三角形 %d）" % (
        c.lap, c.n, len(b.meshes), sum(len(m.vertices) for m in b.meshes), sum(len(m.indices) // 3 for m in b.meshes)))


if __name__ == "__main__":
    import build_scenery  # noqa: E402  （循環 import を避けるため、実行時にだけ読み込む）
    main()
