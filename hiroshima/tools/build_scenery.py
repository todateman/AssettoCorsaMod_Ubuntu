"""景観（見た目だけ。当たり判定なし）の kn5 を作る。build_track.py から呼ばれる。

地表は航空写真、木は航空写真の森の画素、建物は OSM から置く。ガードレール・標識・照明柱・
トンネルなどは、公式コース写真と大会の映像を見て作った簡易形状（写真そのものは使っていない）。
"""
import json
import math
import os
import random

from PIL import Image, ImageDraw, ImageFilter, ImageFont

from build_track import Builder, ac, noise, png, points, rail_t
from fetch_scenery import CACHE, FAR, NEAR
from geometry import load
from kn5_writer import Material, Node, write_kn5

MATERIALS = ["ortho", "far", "concrete", "steel", "white", "blue_steel", "dark", "wall", "gov", "signs", "cutout", "trees", "shrubs",
             "roadtext", "toll", "paint", "redline", "ribbed", "hazard"]
ALPHA = {"trees", "shrubs", "roadtext", "cutout"}
FONT = "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc"
H0 = 0.45          # 直線部の路面の高さ（トンネルなどの基準）
# 標識画像の中の位置 (左, 上, 右, 下)。画像は 1024 x 1024
SIGNS = {"chevron": (0, 0, 256, 256), "blue_high": (256, 0, 640, 256), "blue_low": (640, 0, 1024, 256),
         "green": (0, 256, 512, 512), "vms": (512, 256, 1024, 512), "warn": (0, 512, 512, 704),
         "toll": (512, 512, 1024, 640), "speed50": (0, 768, 128, 896), "speed30": (128, 768, 256, 896),
         "rules": (256, 704, 512, 1024), "back": (900, 900, 1000, 1000),
         "gap_head": (512, 640, 1024, 768), "gap_200m先": (512, 768, 768, 896), "gap_0m": (768, 768, 1024, 896),
         "gap_40m": (512, 896, 704, 1024), "gap_80m": (704, 896, 896, 1024)}
# 路面文字の画像の中の位置（1024 x 1024）
ROADTEXT = {"50": (0, 0, 256, 512), "30": (256, 0, 512, 512), "高速": (0, 512, 512, 1024), "低速": (512, 512, 1024, 1024)}


def font(size):
    try:
        return ImageFont.truetype(FONT, size)
    except OSError:
        return None   # 日本語フォントが無い環境では文字を省く


def text(d, box, s, size, fill):
    f = font(size)
    if f:
        d.text(((box[0] + box[2]) / 2, (box[1] + box[3]) / 2), s, font=f, fill=fill, anchor="mm")


def sign_texture():
    img = Image.new("RGB", (1024, 1024), (150, 152, 154))
    d = ImageDraw.Draw(img)

    def board(key, fill, edge=(240, 240, 240)):
        x0, y0, x1, y1 = SIGNS[key]
        d.rectangle((x0, y0, x1 - 1, y1 - 1), fill=edge)
        d.rectangle((x0 + 6, y0 + 6, x1 - 7, y1 - 7), fill=fill)
        return SIGNS[key]

    for key, s in (("blue_high", "高速車"), ("blue_low", "低速車")):
        b = board(key, (20, 70, 170))
        text(d, (b[0], b[1], b[2], b[1] + 150), s, 96, (255, 255, 255))
        cx = (b[0] + b[2]) // 2
        d.polygon([(cx - 14, b[1] + 160), (cx + 14, b[1] + 160), (cx + 14, b[1] + 200), (cx + 34, b[1] + 200), (cx, b[1] + 240), (cx - 34, b[1] + 200), (cx - 14, b[1] + 200)], fill=(255, 255, 255))
    b = board("green", (0, 110, 70))
    text(d, (b[0], b[1], b[2], b[1] + 130), "料金所", 92, (255, 255, 255))
    text(d, (b[0], b[1] + 120, b[2], b[3]), "出口", 92, (255, 255, 255))
    b = board("vms", (16, 16, 18), (70, 72, 74))
    b = board("warn", (235, 130, 0), (40, 40, 40))
    text(d, b, "走行注意", 100, (20, 20, 20))
    b = board("toll", (0, 120, 80))
    text(d, b, "免許センター", 76, (255, 255, 255))
    for key, s in (("speed50", "50"), ("speed30", "30")):
        x0, y0, x1, y1 = SIGNS[key]
        d.ellipse((x0 + 2, y0 + 2, x1 - 3, y1 - 3), fill=(210, 20, 30))
        d.ellipse((x0 + 20, y0 + 20, x1 - 21, y1 - 21), fill=(255, 255, 255))
        text(d, (x0, y0 - 4, x1, y1 - 4), s, 60, (20, 50, 150))
    b = board("rules", (0, 130, 85))
    for k in range(7):
        d.rectangle((b[0] + 30, b[1] + 40 + k * 38, b[2] - 30, b[1] + 54 + k * 38), fill=(235, 240, 235))
    b = board("gap_head", (0, 110, 70))
    text(d, b, "車間確認", 104, (255, 255, 255))
    for key in ("200m先", "0m", "40m", "80m"):
        b = board("gap_" + key, (0, 110, 70))
        text(d, b, key, 74 if len(key) > 3 else 84, (255, 255, 255))
    return img


def cutout_texture():
    """矢印板（黄色い矢羽根だけの板）。右向き。"""
    img = Image.new("RGBA", (256, 128), (245, 178, 0, 0))
    d = ImageDraw.Draw(img)
    for ox in (6, 118):
        d.polygon([(ox, 6), (ox + 52, 6), (ox + 124, 64), (ox + 52, 122), (ox, 122), (ox + 70, 64)], fill=(250, 182, 0, 255))
    return img


def hazard_texture():
    """黄と黒の斜めじま。"""
    img = Image.new("RGB", (128, 128), (240, 190, 0))
    d = ImageDraw.Draw(img)
    for k in range(-1, 3):
        d.polygon([(k * 64, 0), (k * 64 + 32, 0), (k * 64 + 160, 128), (k * 64 + 128, 128)], fill=(24, 24, 24))
    return img


def ribbed_texture():
    """縦の継ぎ目と雨だれのあるコンクリート（覆道の側壁）。"""
    rnd = random.Random(51)
    img = noise((158, 146, 130), 8, 256, 52)
    d = ImageDraw.Draw(img, "RGBA")
    for _ in range(70):
        x = rnd.randrange(256)
        y = rnd.randrange(0, 90)
        d.line((x, y, x + rnd.randint(-2, 2), y + rnd.randint(60, 200)), fill=(96, 82, 68, rnd.randint(30, 90)), width=rnd.randint(1, 5))
    for x in range(0, 256, 32):
        d.rectangle((x, 0, x + 5, 256), fill=(112, 102, 92, 160))
        d.rectangle((x + 6, 0, x + 8, 256), fill=(190, 180, 164, 120))
    return img


def gov_texture():
    """庁舎の壁（クリーム色に横長の窓）。1 コマ 6m x 4m。"""
    img = noise((222, 214, 200), 5, 128, 61)
    d = ImageDraw.Draw(img)
    d.rectangle((6, 34, 122, 78), fill=(74, 86, 100))
    for x in range(6, 123, 23):
        d.line((x, 34, x, 78), fill=(206, 204, 198), width=2)
    d.line((0, 100, 128, 100), fill=(198, 190, 176), width=2)
    return img


def shrub_texture():
    """低木・草むら（2 種類）。"""
    rnd = random.Random(71)
    img = Image.new("RGBA", (512, 256), (84, 112, 52, 0))
    for k in range(2):
        cell = Image.new("RGBA", (256, 256), (84, 112, 52, 0))
        d = ImageDraw.Draw(cell)
        for _ in range(260):
            v = rnd.random()
            x, y = 128 + rnd.uniform(-1, 1) * (118 - 50 * (1 - v)), 60 + 190 * v
            r = rnd.uniform(5, 15)
            g = rnd.uniform(0.65, 1.1) * (1.15 - 0.4 * v)
            base = ((82, 116, 48), (104, 118, 56))[k]
            d.ellipse((x - r, y - r, x + r, y + r), fill=tuple(int(min(c * g, 255)) for c in base) + (255,))
        img.paste(cell, (256 * k, 0))
    return img


def road_text_texture():
    """路面の数字（50・30）と文字（高速・低速）。"""
    img = Image.new("RGBA", (1024, 1024), (225, 225, 222, 0))
    d = ImageDraw.Draw(img)
    for key, (x0, y0, x1, y1) in ROADTEXT.items():
        f = font(400 if key.isdigit() else 250)
        if f:
            cell = Image.new("RGBA", (600, 600), (225, 225, 222, 0))
            ImageDraw.Draw(cell).text((300, 300), key, font=f, fill=(225, 225, 222, 255), anchor="mm")
            box = cell.getbbox()
            if box:
                img.paste(cell.crop(box).resize((x1 - x0 - 24, y1 - y0 - 24), Image.LANCZOS), (x0 + 12, y0 + 12))
    return img


def tree_texture():
    """木の板ポリゴン用の画像（4 種類）。"""
    rnd = random.Random(11)
    img = Image.new("RGBA", (1024, 512), (52, 84, 36, 0))
    for k in range(4):
        cell = Image.new("RGBA", (256, 512), (52, 84, 36, 0))
        d = ImageDraw.Draw(cell)
        d.rectangle((122, 330, 134, 511), fill=(70, 56, 40, 255))
        tall = k % 2
        blobs = []
        for _ in range(760):
            v = rnd.random()
            y = (40 + 430 * v) if tall else (110 + 360 * v)
            spread = (30 + 70 * v) if tall else 105 * math.sqrt(max(1 - ((v - 0.5) / 0.55) ** 2, 0.02))
            blobs.append((128 + rnd.gauss(0, 0.45) * spread, y, rnd.uniform(5, 15), v))
        for x, y, r, v in sorted(blobs, key=lambda q: -q[1]):
            g = rnd.uniform(0.6, 1.05) * (1.18 - 0.42 * v)
            base = ((62, 98, 40), (44, 78, 44), (74, 108, 44), (54, 88, 48))[k]
            d.ellipse((x - r, y - r, x + r, y + r), fill=tuple(int(min(c * g, 255)) for c in base) + (255,))
        img.paste(cell, (256 * k, 0))
    return img


def wall_texture():
    """建物の壁（1 コマ 6m x 3m に窓 2 つ）。"""
    img = noise((206, 200, 188), 6, 128, 21)
    d = ImageDraw.Draw(img)
    for x in (18, 76):
        d.rectangle((x, 34, x + 34, 88), fill=(70, 82, 96))
        d.line((x + 17, 34, x + 17, 88), fill=(190, 190, 188), width=2)
    return img


class Scene:
    def __init__(self, c, ground):
        self.c, self.g = c, ground
        self.sc = c.p["scenery"]
        self.b = Builder(MATERIALS)
        self.axis = (c.ux, c.uy)
        self.right = (c.uy, -c.ux)

    # --- 部品 ---
    def box(self, name, mat, s, d, ls, ld, h0, h1):
        self.b.box(name, mat, self.c.from_sd(s, d), self.axis, ls, ld, h0, h1)

    def quad2(self, name, mat, a, b, c, d, uv):
        """表裏両面の四角形。"""
        m = self.b.mesh(name, mat, 12)
        self.b.quad(m, a, b, c, d, uv)
        self.b.quad(m, d, c, b, a, (uv[3], uv[2], uv[1], uv[0]))

    def board(self, key, e, n, h, right, width, height):
        """標識。right は見る人から見て右の向き（東, 北）。h は板の中心の高さ。"""
        x0, y0, x1, y1 = (v / 1024 for v in SIGNS[key])
        l = (e - right[0] * width / 2, n - right[1] * width / 2)
        r = (e + right[0] * width / 2, n + right[1] * width / 2)
        lo, hi = h - height / 2, h + height / 2
        q = (ac(l[0], lo, l[1]), ac(r[0], lo, r[1]), ac(r[0], hi, r[1]), ac(l[0], hi, l[1]))
        self.b.quad(self.b.mesh("sign", "signs", 6), *q, uv=((x0, y1), (x1, y1), (x1, y0), (x0, y0)))
        bx = SIGNS["back"][0] / 1024 + 0.02
        self.b.quad(self.b.mesh("sign", "signs", 6), q[1], q[0], q[3], q[2], uv=((bx, bx),) * 4)

    def post(self, e, n, h0, h1, size=0.14, mat="steel", axis=None):
        self.b.box("post_" + mat, mat, (e, n), axis or self.axis, size, size, h0, h1)

    def dem(self, e, n):
        v = self.c.dem(e, n)
        return None if v is None else v - self.c.p["origin"]["base_elevation"]

    # --- 地表 ---
    def ortho_uv(self, e, n):
        return ((e - NEAR[0]) / (NEAR[1] - NEAR[0]), (NEAR[3] - n) / (NEAR[3] - NEAR[2]))

    def terrain(self):
        e0, n0, st, z = self.g
        pts = {}
        for y in range(len(z) - 1):
            for x in range(len(z[0]) - 1):
                if any(z[y + dy][x + dx] is None for dx in (0, 1) for dy in (0, 1)):
                    continue
                m = self.b.mesh("terrain", "ortho", 4)
                q = []
                for dx, dy in ((0, 0), (1, 0), (1, 1), (0, 1)):
                    k = (m.name, x + dx, y + dy)
                    if k not in pts:
                        e, n = e0 + (x + dx) * st, n0 + (y + dy) * st
                        h = z[y + dy][x + dx]
                        g = lambda yy, xx: z[yy][xx] if 0 <= yy < len(z) and 0 <= xx < len(z[0]) and z[yy][xx] is not None else h
                        nrm = (g(y + dy, x + dx - 1) - g(y + dy, x + dx + 1), 2 * st, g(y + dy + 1, x + dx) - g(y + dy - 1, x + dx))
                        pts[k] = m.add_vertex(ac(e, h, n), nrm, self.ortho_uv(e, n))
                    q.append(pts[k])
                m.add_quad(*q)
        self.rect = (e0, e0 + (len(z[0]) - 1) * st, n0, n0 + (len(z) - 1) * st)

    def far(self):
        with open(os.path.join(CACHE, "far_dem.json"), encoding="utf-8") as f:
            d = json.load(f)
        st, rows, base = d["step"], d["rows"], self.c.p["origin"]["base_elevation"]
        e0, e1, n0, n1 = self.rect
        ids = {}
        m = self.b.mesh("far", "far", 4)

        def vert(i, j):
            if (i, j) not in ids:
                e, n = -FAR + i * st, -FAR + j * st
                v = rows[j][i]
                h = (v if v is not None else base) - base
                if e0 - 1 <= e <= e1 + 1 and n0 - 1 <= n <= n1 + 1:
                    h -= 25.0   # 近景の下に隠す
                gx = (rows[j][min(i + 1, len(rows) - 1)] or base) - (rows[j][max(i - 1, 0)] or base)
                gy = (rows[min(j + 1, len(rows) - 1)][i] or base) - (rows[max(j - 1, 0)][i] or base)
                ids[i, j] = m.add_vertex(ac(e, h, n), (-gx, 2 * st, gy), ((e + FAR) / (2 * FAR), (FAR - n) / (2 * FAR)))
            return ids[i, j]
        for j in range(len(rows) - 1):
            for i in range(len(rows) - 1):
                if not (e0 <= -FAR + i * st and -FAR + (i + 1) * st <= e1 and n0 <= -FAR + j * st and -FAR + (j + 1) * st <= n1):
                    m.add_quad(vert(i, j), vert(i + 1, j), vert(i + 1, j + 1), vert(i, j + 1))

    # --- ガードレール ---
    def in_tunnel(self, i):
        s, d = self.c.sd[i]
        t, sh = self.sc["tunnel"], self.sc["shed"]
        return self.c.curvy[i] < 0.02 and t[0] <= s <= (sh[1] if d < 2.2 else t[1])

    def rails(self):
        """防護柵。折り返し=白いビーム、中央分離帯=パイプ＋視線誘導標、南側=ケーブル、北側=白いパイプ。"""
        c, sc = self.c, self.sc
        for side in (1, -1):
            for i in range(0, c.n - 1, 2):
                j = min(i + 2, c.n) % c.n
                straight = c.curvy[i] < 0.1 and c.wi[i] < 0.1 and abs(c.sd[i][1] - (1.25 if c.is_north(i) else 3.0)) < 0.3
                north = c.is_north(i)
                if self.in_tunnel(i) or (side < 0 and straight and not north):
                    continue   # 中央分離帯は北側の車線からだけ描く
                kind = "beam" if not straight else "median" if side < 0 else "pipe" if north else "cable"
                p = []
                for k in (i, j):
                    t = rail_t(c, k, side)
                    e, n = c.at(k, t)
                    p.append((e, n, c.height(k, c.rl[k] if side > 0 else -c.wi[k])))
                tan = c.tan[i]
                bars, mat, every, size, top = {
                    "beam": (((0.48, 0.58), (0.60, 0.64), (0.66, 0.76)), "white", 2, 0.12, 0.8),
                    "median": (((0.50, 0.58), (0.86, 0.95)), "steel", sc["median_post_m"], 0.11, 0.95),
                    "pipe": (((0.36, 0.42), (0.64, 0.70), (0.92, 0.99)), "white", sc["pipe_post_m"], 0.09, 1.0),
                    "cable": (((0.36, 0.39), (0.50, 0.53), (0.64, 0.67), (0.78, 0.81), (0.92, 0.95)), "steel", sc["cable_post_m"], 0.13, 1.02)}[kind]
                if i % 2 == 0:
                    for q, (lo, hi) in enumerate(bars):
                        # ビームは波形に見えるように、中央の段を少し奥にする
                        off = 0.05 * side if kind == "beam" and q == 1 else 0.0
                        l = c.left[i]
                        a = [(x + l[0] * off, y + l[1] * off, h) for x, y, h in p]
                        self.quad2("rail_" + mat, mat, ac(a[0][0], a[0][2] + lo, a[0][1]), ac(a[1][0], a[1][2] + lo, a[1][1]),
                                   ac(a[1][0], a[1][2] + hi, a[1][1]), ac(a[0][0], a[0][2] + hi, a[0][1]), ((0, 1), (1, 1), (1, 0), (0, 0)))
                if i % (every + every % 2 if kind != "median" else every * 2 // 2 + every % 2) == 0:
                    self.post(p[0][0], p[0][1], p[0][2] - 0.5, p[0][2] + top, size, mat, tan)
                    if kind == "median":   # 支柱ごとの視線誘導標（灰色の箱）
                        self.b.box("delineator", "steel", p[0][:2], tan, 0.12, 0.27, p[0][2] + 0.45, p[0][2] + 1.1)
                    elif kind == "cable":  # 支柱の反射材
                        self.b.box("reflector", "white", p[0][:2], tan, 0.15, 0.15, p[0][2] + 0.86, p[0][2] + 0.98)

    def median(self):
        """直線の中央分離帯（コンクリートの帯）。"""
        c, st = self.c, self.c.p["straight"]
        a, b = st["north"]["right"] + 0.35, st["south"]["right"] - 0.35
        north = [i for i in range(c.n) if c.is_north(i) and c.curvy[i] < 0.02 and c.sd[i][0] < 790 and abs(c.sd[i][1] - 1.25) < 0.1]
        for i in north:
            j = (i + 1) % c.n
            h = [c.height(k, 0) + 0.03 for k in (i, j)]
            s = [c.sd[k][0] for k in (i, j)]
            q = []
            for k, d in ((0, a), (1, a), (1, b), (0, b)):
                e, n = c.from_sd(s[k], d)
                q.append(ac(e, h[k], n))
            self.b.quad(self.b.mesh("median", "concrete", 6), *q, uv=((s[0] / 2, 0), (s[1] / 2, 0), (s[1] / 2, 0.5), (s[0] / 2, 0.5)), up=True)

    # --- 標識・照明など ---
    def lamp(self, i, t=None):
        c = self.c
        t = rail_t(c, i, 1) + 0.8 if t is None else t
        e, n = c.at(i, t)
        h, l = c.height(i, min(t, c.rl[i])), c.left[i]
        self.post(e, n, h - 0.8, h + 7.6, 0.17, "steel", c.tan[i])
        # 先端が弧を描いて道路側へ曲がる灯柱
        pts = [(0.0, 7.6), (0.15, 8.5), (0.55, 9.25), (1.2, 9.65), (2.3, 9.8)]
        for (x0, y0), (x1, y1) in zip(pts, pts[1:]):
            a, b = (e - l[0] * x0, n - l[1] * x0), (e - l[0] * x1, n - l[1] * x1)
            for dx, dy, dh in ((0.05 * c.tan[i][0], 0.05 * c.tan[i][1], 0.0), (0.0, 0.0, 0.05)):
                self.quad2("lamp_arm", "steel", ac(a[0] - dx, h + y0 - dh, a[1] - dy), ac(b[0] - dx, h + y1 - dh, b[1] - dy),
                           ac(b[0] + dx, h + y1 + dh, b[1] + dy), ac(a[0] + dx, h + y0 + dh, a[1] + dy), ((0, 1), (1, 1), (1, 0), (0, 0)))
        self.b.box("lamp_head", "white", (e - l[0] * 2.6, n - l[1] * 2.6), l, 0.75, 0.28, h + 9.74, h + 9.88)

    def lamps(self):
        c = self.c
        for s in self.sc["lamps_north"]:
            self.lamp(c.station(s, True))
        for s in self.sc["lamps_south"]:
            self.lamp(c.station(s, False))
        # 折り返し（外側に 1 本ずつ）と、南西の直線の両側
        for i in [max((k for k in range(c.n) if c.wi[k] > 1 and (c.sd[k][0] > 400) == ne), key=lambda k: c.wi[k]) for ne in (True, False)]:
            self.lamp(i)
        self.lamp(c.station(-85, True))
        self.lamp(c.station(-85, False))

    def chevrons(self):
        """折り返しの外側の矢印板（黄色い矢羽根の形に抜いた板）。"""
        c = self.c
        k = 0
        for i in range(c.n):
            if c.wi[i] > 0.6:
                k += 1
                if k % 13 == 1:
                    t = rail_t(c, i, 1) + 0.9
                    e, n = c.at(i, t)
                    h = c.height(i, c.rl[i])
                    a, l = c.tan[i], c.left[i]
                    f = (a[0] * 0.6 + l[0] * 0.8, a[1] * 0.6 + l[1] * 0.8)
                    r = (f[1], -f[0])          # 走ってくる人から見た右
                    for q in (-0.45, 0.45):
                        self.post(e + r[0] * q, n + r[1] * q, h - 0.8, h + 1.25, 0.06, "steel", c.tan[i])
                    w, lo, hi = 0.85, h + 1.05, h + 1.85
                    x0, x1 = (e - f[0] * 0.06 - r[0] * w, n - f[1] * 0.06 - r[1] * w), (e - f[0] * 0.06 + r[0] * w, n - f[1] * 0.06 + r[1] * w)
                    self.quad2("chevron", "cutout", ac(x0[0], lo, x0[1]), ac(x1[0], lo, x1[1]), ac(x1[0], hi, x1[1]), ac(x0[0], hi, x0[1]),
                               ((0, 1), (1, 1), (1, 0), (0, 0)))

    # --- 路面標示 ---
    def patch(self, name, mat, i, t0, t1, length, uv, sub=4):
        """断面 i から前方へ length m、横位置 t0（左）〜t1（右）の路面に貼る。uv = (左, 上, 右, 下)。上が前方。"""
        c = self.c
        m = self.b.mesh(name, mat, 6 * sub * int(length + 1))
        rows = max(int(round(length)), 1)
        for k in range(rows):
            for q in range(sub):
                p = []
                for kk, qq in ((k, q), (k, q + 1), (k + 1, q + 1), (k + 1, q)):
                    e, h, n = points(c, (i + kk) % c.n, [t0 + (t1 - t0) * qq / sub])[0]
                    u = uv[0] + (uv[2] - uv[0]) * qq / sub
                    v = uv[3] + (uv[1] - uv[3]) * kk / rows
                    p.append((ac(e, h + 0.013, n), (u, v)))
                self.b.quad(m, *[x[0] for x in p], uv=[x[1] for x in p], up=True)

    def markings(self):
        c, sc = self.c, self.sc
        rt = {k: tuple(v / 1024 for v in b) for k, b in ROADTEXT.items()}
        left, right = 5.45, 1.75        # 左車線・右車線の中央の横位置
        for north, nums, word in ((True, sc["road_numbers_north"], sc["road_text_north"]), (False, sc["road_numbers_south"], sc["road_text_south"])):
            for s in nums:
                i = self.station(s, north)
                for t, key in ((left, "50"), (right, "30")):
                    self.patch("road_text", "roadtext", i, t + 0.75, t - 0.75, 5, rt[key])
            i = self.station(word, north)
            for t, key in ((left, "高速"), (right, "低速")):
                self.patch("road_text", "roadtext", i, t + 1.5, t - 1.5, 4, rt[key])
        for s in sc["gap_bars"]:         # 車間確認の横線（短い破線を横に並べたもの）
            i = c.station(s, False)
            for k in range(9):
                self.patch("paint", "paint", i, 0.45 + k * 0.75, 0.45 + k * 0.75 + 0.42, 1, (0, 0, 1, 1), 1)
        for a, b in sc["thick_dash_north"]:   # 加速車線・減速車線の境の太い破線（3m 引いて 3m 空ける）
            s = a
            while s < b:
                self.patch("paint", "paint", c.station(s, True), 7.45, 7.0, 3, (0, 0, 1, 1), 1)
                s += 6
        for a, b in c.p["ramp"]["gore"]:      # ゼブラ
            s = a + 3
            while s < b - 2:
                i = c.station(s, True)
                w0, w1 = c.wo[i] + 0.1, c.rr[i] - 0.1
                if w1 - w0 > 0.5:
                    m = self.b.mesh("paint", "paint", 12)
                    mid = (w0 + w1) / 2
                    back = min((w1 - w0) / 2, 2.0)
                    sign = 1 if a < 500 else -1
                    for x0, x1, y0, y1 in ((w0, mid, back, 0.0), (mid, w1, 0.0, back)):
                        q = []
                        for x, y in ((x0, y0), (x1, y1), (x1, y1 - 0.9), (x0, y0 - 0.9)):
                            k = int(round(sign * y * 1.0))
                            ii = (i + k) % c.n
                            e, h, n = points(c, ii, [x])[0]
                            off = sign * y - k
                            q.append(ac(e + c.tan[ii][0] * off, h + 0.013, n + c.tan[ii][1] * off))
                        self.b.quad(m, *q, up=True)
                s += 2.2
        # 折り返しの車線境界の赤い線
        for i in range(c.n):
            if c.curvy[i] > 0.3:
                self.patch("redline", "redline", i, 3.72, 3.58, 1, (0, 0, 1, 1), 1)

    def station(self, s, north):
        """直線座標 s に近い断面（折り返しの入口まで含む）。"""
        c = self.c
        cand = [k for k in range(c.n) if (c.tan[k][0] * c.ux + c.tan[k][1] * c.uy) * (1 if north else -1) > 0.9
                and (c.sd[k][1] < 4 if north else c.sd[k][1] > 2)]
        return min(cand, key=lambda k: abs(c.sd[k][0] - s))

    def gantry(self, i):
        """折り返し手前の門型標識。"""
        c = self.c
        l, a = c.left[i], c.tan[i]
        tl, tr = rail_t(c, i, 1) + 0.6, rail_t(c, i, -1) - 0.5
        h = c.height(i, 0)
        for t in (tl, tr):
            e, n = c.at(i, t)
            self.post(e, n, h - 0.6, h + 5.9, 0.25, "steel", a)
        e, n = c.at(i, (tl + tr) / 2)
        self.b.box("gantry", "steel", (e, n), l, tl - tr, 0.2, h + 5.7, h + 5.95)
        for t, key, w, ht in ((5.4, "blue_high", 2.1, 1.4), (1.8, "blue_low", 2.1, 1.4), (7.3, "speed50", 1.0, 1.0), (0.0, "speed30", 1.0, 1.0)):
            e, n = c.at(i, t)
            self.board(key, e - a[0] * 0.15, n - a[1] * 0.15, h + 5.5, (-l[0], -l[1]), w, ht)

    def pole_sign(self, i, keys, t, w, heights, bottom):
        """路側の柱に付けた標識。keys は上から順。走ってくる人に正対する。"""
        c = self.c
        l, a = c.left[i], c.tan[i]
        e, n = c.at(i, t)
        base = self.dem(e, n)
        h = c.height(i, min(t, c.rl[i]))
        total = sum(heights)
        self.post(e, n, min(h, base if base is not None else h) - 0.5, h + bottom + total, 0.1, "steel", a)
        y = h + bottom + total
        for key, ht in zip(keys, heights):
            self.board(key, e - a[0] * 0.1, n - a[1] * 0.1, y - ht / 2, (-l[0], -l[1]), w, ht)
            y -= ht

    def roadside(self):
        c, sc, st = self.c, self.sc, self.c.p["straight"]
        left = st["north"]["left"] - 2.3
        fwd = self.right                                   # 北東へ走る人から見た右
        s0, s1, step = sc["device"]
        for s in range(s0, s1 + 1, step):                  # T 形の支柱（装置）
            e, n = c.from_sd(s, left)
            self.post(e, n, H0 - 0.5, H0 + 7.4, 0.16, "blue_steel")
            self.box("device_arm", "blue_steel", s, left + 2.7, 0.09, 5.8, H0 + 6.5, H0 + 6.6)
            self.box("device_head", "white", s, left + 5.5, 0.18, 0.3, H0 + 6.38, H0 + 6.52)
        for s in (80, 150, 220):                           # 装置の制御箱
            self.box("cabinet", "toll", s, left - 0.6, 0.8, 0.5, H0 - 0.3, H0 + 1.3)
        for s, key, w, h, top in ((sc["vms_north_s"], "vms", 3.6, 1.8, 6.6), (sc["vms_tunnel_s"], "vms", 3.6, 1.8, 6.6),
                                  (sc["warning_tunnel_s"], "warn", 2.6, 1.0, 3.4), (sc["green_sign_s"], "green", 3.4, 2.0, 6.6)):
            e, n = c.from_sd(s, left - 0.2)
            self.post(e, n, H0 - 0.6, H0 + top, 0.24)
            off = 0.0 if key == "warn" else 1.6
            self.box("sign_arm", "steel", s + 0.2, left - 0.2 + off / 2, 0.12, off + 0.2, H0 + top - h / 2 - 0.06, H0 + top - h / 2 + 0.06)
            e, n = c.from_sd(s - 0.12, left - 0.2 + off)
            self.board(key, e, n, H0 + top - h / 2, fwd, w, h)
        for s in sc["orange_s"]:
            i = c.station(s, True)
            self.pole_sign(i, ["warn"], rail_t(c, i, 1) + 2.6, 3.4, [1.3], 1.4)
        # 料金所の手前の緑の標識（ランプの島）
        i = c.station(sc["ramp_green_s"], True)
        t = c.wo[i] + 2.6
        e, n = c.at(i, t)
        self.post(e, n, H0 - 2.0, H0 + 6.2, 0.2)
        self.board("toll", e - c.ux * 0.15, n - c.uy * 0.15, H0 + 5.6, fwd, 4.0, 1.1)
        # 島の先端の黄黒のクッション
        for s, dd in ((c.p["ramp"]["gore"][0][1] + 2, 0.9), (c.p["ramp"]["gore"][1][0] - 2, 0.9)):
            i = c.station(s, True)
            e, n = c.at(i, (c.wo[i] + c.rr[i]) / 2)
            self.b.box("hazard", "hazard", (e, n), c.tan[i], 1.2, dd * 1.4, c.height(i, c.wo[i]) - 0.2, c.height(i, c.wo[i]) + 1.0)
        # 車間確認の標識（南側の左脇）
        for s, word in sc["gap_signs"]:
            i = c.station(s, False)
            first = word == "200m先"
            self.pole_sign(i, (["gap_head"] if first else []) + ["gap_" + word], rail_t(c, i, 1) + 1.0,
                           2.4 if first else 1.5, [0.6, 1.0] if first else [0.85], 1.5)
        self.gantry(self.station(sc["gantry_north_s"], True))
        self.gantry(self.station(sc["gantry_south_s"], False))
        for north, s in ((True, 805), (False, -118)):      # 速度標識（折り返しの手前）
            i = self.station(s, north)
            self.pole_sign(i, ["speed50"], rail_t(c, i, 1) + 1.0, 0.9, [0.9], 1.9)

    # --- トンネルと料金所 ---
    def tunnel(self):
        c, st = self.c, self.c.p["straight"]
        (s0, s1), (a0, a1) = self.sc["tunnel"], self.sc["shed"]
        lo, hi, mid = st["north"]["left"] - 2.3, st["south"]["left"] + 2.3, (st["north"]["right"] + st["south"]["right"]) / 2
        top = H0 + c.p["tunnel"]["height"]
        for d in (lo, mid, hi):
            self.box("tunnel", "concrete", (s0 + s1) / 2, d, s1 - s0, 0.6, H0 - 0.5, top)
        self.box("tunnel", "concrete", (s0 + s1) / 2, (lo + hi) / 2, s1 - s0, hi - lo + 0.6, top, top + 0.8)
        # 坑口の隅切り
        for a, b in ((lo + 0.3, mid - 0.3), (mid + 0.3, hi - 0.3)):
            for s in (s0, s1):
                for x, sx in ((a, 1), (b, -1)):
                    p = [c.from_sd(s, x), c.from_sd(s, x + sx * 1.0)]
                    tri = [ac(p[0][0], top - 1.0, p[0][1]), ac(p[1][0], top, p[1][1]), ac(p[0][0], top, p[0][1])]
                    m = self.b.mesh("portal", "concrete", 6)
                    self.b.tri(m, tri, ((0, 1), (1, 0), (0, 0)))
                    self.b.tri(m, (tri[0], tri[2], tri[1]), ((0, 1), (0, 0), (1, 0)))
        # 上の山（航空写真を貼る）と坑口の壁
        ds = [lo - 14 + k * 2.0 for k in range(int((hi - lo + 28) / 2) + 1)]
        ss = [s0 + (s1 - s0) * k / 14 for k in range(15)]

        def hill(s, d):
            e, n = c.from_sd(s, d)
            v = self.dem(e, n)
            over = lo - 1 <= d <= hi + 1
            return (e, max(v if v is not None else 0.0, top + 1.0 if over else -5.0), n)
        for a, b in zip(ss, ss[1:]):
            for x, y in zip(ds, ds[1:]):
                q = [hill(a, x), hill(a, y), hill(b, y), hill(b, x)]
                self.b.quad(self.b.mesh("hill", "ortho", 6), *[ac(*p) for p in q], uv=[self.ortho_uv(p[0], p[2]) for p in q], up=True)
        for s in (s0, s1):
            for x, y in zip(ds, ds[1:]):
                over = lo - 1 < (x + y) / 2 < hi + 1
                p, q = hill(s, x), hill(s, y)
                b0 = top if over else -1.0
                self.quad2("portal", "ribbed", ac(p[0], b0, p[2]), ac(q[0], b0, q[2]), ac(*q), ac(*p), ((0, 1), (0.5, 1), (0.5, 0), (0, 0)))
        # 北側車線の覆道（垂直な側壁の上にアーチ。外面と内面の間に厚みを付ける）
        cd, r = (lo + mid) / 2, (mid - lo) / 2
        seg, side, thick = 18, 2.6, 0.45

        def section(k, grow):
            """断面の k 番目の点（横位置, 高さ）。両端は側壁の下端。grow は外側への厚み。"""
            if k in (0, seg):
                return ((-r - grow) if k == 0 else (r + grow), -0.3)
            t = math.pi * (k - 1) / (seg - 2)
            return (-(r + grow) * math.cos(t), side + (top + 0.7 - H0 - side + grow) * math.sin(t))

        def pt(s, k, grow):
            x, y = section(k, grow)
            e, n = c.from_sd(s, cd + x)
            return ac(e, H0 + y, n)
        steps = int((a1 - a0) / 6)
        for q in range(steps):
            a, b = a0 + (a1 - a0) * q / steps, a0 + (a1 - a0) * (q + 1) / steps
            for k in range(seg):
                v0, v1 = (0.0, 1.0) if k in (0, seg - 1) else ((k - 1) / 6, k / 6)
                m = self.b.mesh("arch", "ribbed", 12)
                uv = ((0, 1 - v0), (1, 1 - v0), (1, 1 - v1), (0, 1 - v1))
                inner = [pt(a, k, 0), pt(b, k, 0), pt(b, k + 1, 0), pt(a, k + 1, 0)]
                # 南側の車線に近い側の外壁は、南側の車線から見える大きな壁になる（厚みは中央分離帯の中に収める）
                outer = [pt(a, k, thick), pt(b, k, thick), pt(b, k + 1, thick), pt(a, k + 1, thick)]
                self.quad2("arch", "ribbed", *inner, uv=uv)
                self.b.quad(m, *outer, uv=uv)
                self.b.quad(m, outer[3], outer[2], outer[1], outer[0], (uv[3], uv[2], uv[1], uv[0]))
        for s in (a0, a1):
            for k in range(seg):
                self.quad2("arch_ring", "concrete", pt(s, k, 0), pt(s, k, thick), pt(s, k + 1, thick), pt(s, k + 1, 0), ((0, 0), (0.3, 0), (0.3, 0.6), (0, 0.6)))
        # 坑口の両脇の黄黒の板
        for s, d, north in ((s0 - 0.5, lo + 0.1, True), (s0 - 0.5, mid, True), (s1 + 0.5, mid, False), (s1 + 0.5, hi - 0.1, False), (a1 + 0.4, lo + 0.1, False)):
            self.box("hazard", "hazard", s, d, 0.1, 0.5, H0 - 0.2, H0 + 1.1)

    def toll(self):
        c, st = self.c, self.c.p["straight"]
        for k, (a, b) in enumerate(c.p["ramp"]["toll"]):
            s = (a + b) / 2
            i = c.station(s)
            d = st["north"]["right"] - (c.rr[i] + c.rl[i]) / 2          # 車線の中央
            lo, hi = -20.6, -12.8                                        # 屋根の範囲（航空写真）
            H0 = c.height(i, (c.rr[i] + c.rl[i]) / 2)                    # 料金所は本線より約 3m 低い
            self.box("toll_roof", "toll", s, (lo + hi) / 2, b - a, hi - lo, H0 + 5.0, H0 + 5.75)
            self.box("toll_fascia", "white", s, (lo + hi) / 2, b - a + 0.3, hi - lo + 0.3, H0 + 5.35, H0 + 5.5)
            for ds in (-(b - a) / 2 + 1.2, (b - a) / 2 - 1.2):
                for dd in (hi - 0.3, d - 2.3):
                    e, n = c.from_sd(s + ds, dd)
                    self.post(e, n, H0 - 0.6, H0 + 5.0, 0.35, "white")
            # ブースと島（車線の左側）
            self.box("toll_island", "concrete", s, d - 2.6, b - a - 1.0, 1.2, H0 - 0.6, H0 + 0.05)
            self.box("toll_booth", "toll", s, d - 2.65, 3.0, 1.1, H0 - 0.2, H0 + 2.5)
            self.box("toll_booth_win", "dark", s, d - 2.65, 2.4, 1.14, H0 + 1.1, H0 + 2.0)
            if k == 0:
                e, n = c.from_sd(a - 0.1, (lo + hi) / 2)
                self.board("toll", e, n, H0 + 6.4, self.right, 5.2, 1.3)
                e, n = c.from_sd(a - 6, d - 3.6)
                self.post(e, n, H0 - 0.8, H0 + 4.4, 0.16)
                self.board("rules", *c.from_sd(a - 6.15, d - 3.6), H0 + 3.2, self.right, 1.9, 2.4)

    # --- 建物 ---
    def buildings(self):
        rnd = random.Random(5)
        data = load(os.path.join("data", "osm_scenery.json"))["buildings"]
        used = 0
        for bd in data:
            ring = [tuple(p) for p in bd["ring"]]
            hs = [self.dem(*p) for p in ring]
            cx, cy = sum(p[0] for p in ring) / len(ring), sum(p[1] for p in ring) / len(ring)
            if None in hs or len(ring) < 3 or self.near_road(cx, cy, 3):
                continue
            t = bd["tags"]
            try:
                height = float(t.get("height", "").split()[0])
            except (ValueError, IndexError):
                lv = t.get("building:levels", "")
                kind = {"house": 6.5 + rnd.random(), "government": 19, "roof": 5, "commercial": 8, "retail": 8, "industrial": 10}
                height = float(lv) * 3.2 + 1 if lv.replace(".", "").isdigit() else kind.get(t["building"], 6)
            # 免許センター本館: OSM に高さが無いので、映像で数えた 5 階建てとする
            area = abs(sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(ring, ring[1:] + ring[:1]))) / 2
            s, d = self.c.to_sd((cx, cy))
            big = area > 3000 and 600 < s < 700 and -160 < d < -100
            if big:
                height = 21.0
            base, top = min(hs) - 0.5, sum(hs) / len(hs) + height
            if sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(ring, ring[1:] + ring[:1])) < 0:
                ring.reverse()
            for a, b in zip(ring, ring[1:] + ring[:1]):
                w = math.dist(a, b) / 6
                gov = t["building"] in ("government", "public") or height > 18 and big
                self.b.quad(self.b.mesh("building_gov" if gov else "building", "gov" if gov else "wall", 6), ac(a[0], base, a[1]), ac(b[0], base, b[1]), ac(b[0], top, b[1]), ac(a[0], top, a[1]),
                            ((0, (top - base) / (4 if gov else 3)), (w, (top - base) / (4 if gov else 3)), (w, 0), (0, 0)))
            for tri in ear_clip(ring):
                self.b.tri(self.b.mesh("roof", "ortho", 3), [ac(p[0], top, p[1]) for p in tri], [self.ortho_uv(*p) for p in tri], up=True)
            used += 1
        self.n_buildings = used

    # --- 木 ---
    def road_mask(self):
        self.mask = {}
        for i in range(self.c.n):
            t = -self.c.wi[i] - 1
            while t <= self.c.rl[i] + 1.5:
                e, n = self.c.at(i, t)
                self.mask[int(e // 2), int(n // 2)] = True
                t += 1.0

    def near_road(self, e, n, m):
        k = int(math.ceil(m / 2))
        x, y = int(e // 2), int(n // 2)
        return any((x + a, y + b) in self.mask for a in range(-k, k + 1) for b in range(-k, k + 1) if math.hypot(a, b) * 2 <= m)

    def trees(self, photo):
        rnd = random.Random(7)
        small = photo.filter(ImageFilter.BoxBlur(3)).resize((512, 408), Image.BOX)
        px = small.load()
        st = self.c.p["straight"]
        lo, hi = st["north"]["left"] - 4, st["south"]["left"] + 4
        t0, t1 = self.sc["tunnel"][0], self.sc["shed"][1]

        def forest(e, n):
            u, v = self.ortho_uv(e, n)
            x, y = int(u * 512), int(v * 408)
            if not (0 <= x < 512 and 0 <= y < 408):
                return False
            r, g, b = px[x, y]
            lum = 0.3 * r + 0.59 * g + 0.11 * b
            return lum < 96 and g > r + 5 and (g > b + 2 or lum < 78)
        count = 0
        e0, e1, n0, n1 = self.rect
        for step, is_near in ((self.sc["tree_near_m"], True), (self.sc["tree_far_m"], False)):
            y = n0 + 6
            while y < n1 - 6:
                x = e0 + 6
                while x < e1 - 6:
                    e, n = x + rnd.uniform(-0.45, 0.45) * step, y + rnd.uniform(-0.45, 0.45) * step
                    x += step
                    s, d = self.c.to_sd((e, n))
                    close = self.close45(e, n)
                    if close != is_near or not forest(e, n) or self.near_road(e, n, self.sc["tree_clear_m"]):
                        continue
                    if t0 - 1 <= s <= t1 + 1 and lo <= d <= (hi if s < self.sc["tunnel"][1] + 1 else 2.5):
                        continue   # トンネル・覆道の上には植えない
                    h = self.dem(e, n)
                    if h is None:
                        continue
                    size = rnd.uniform(7.0, 12.5) if is_near else rnd.uniform(6.5, 11.0)
                    self.tree(e, n, h - 0.3, size * 0.62, size, rnd.randrange(4), rnd.uniform(0, math.pi))
                    count += 1
                y += step
        self.n_trees = count
        # 低木: 防護柵のすぐ外側の、草や森に見える場所
        self.n_shrubs = 0
        step = self.sc["shrub_m"]
        for i in range(0, self.c.n, max(int(step), 1)):
            if self.in_tunnel(i):
                continue
            for base in (1.6, 3.2):
                t = rail_t(self.c, i, 1) + base + rnd.uniform(-0.5, 0.9)
                e, n = self.c.at(i, t)
                u, v = self.ortho_uv(e, n)
                x, y = int(u * 512), int(v * 408)
                if not (0 <= x < 512 and 0 <= y < 408) or self.near_road(e, n, 1.0):
                    continue
                r, g, b = px[x, y]
                h = self.dem(e, n)
                if h is None or not (g >= r and g > b + 2) or rnd.random() < 0.25:
                    continue
                top = self.c.height(i, self.c.rl[i])
                size = rnd.uniform(0.7, 1.8)
                a = rnd.uniform(0, math.pi)
                k = rnd.randrange(2)
                h = min(h, top + 4) - 0.15
                for ang in (a, a + math.pi / 2):
                    m = self.b.mesh("tree_shrub", "shrubs", 8)
                    dx, dy = math.cos(ang) * size * 0.85, math.sin(ang) * size * 0.85
                    u0, u1 = k / 2 + 0.006, (k + 1) / 2 - 0.006
                    ids = [m.add_vertex(ac(*p), (0, 1, 0), uv) for p, uv in (
                        ((e - dx, h, n - dy), (u0, 0.99)), ((e + dx, h, n + dy), (u1, 0.99)),
                        ((e + dx, h + size, n + dy), (u1, 0.01)), ((e - dx, h + size, n - dy), (u0, 0.01)))]
                    m.add_quad(*ids)
                    m.add_quad(ids[3], ids[2], ids[1], ids[0])
                self.n_shrubs += 1

    def close45(self, e, n):
        if not hasattr(self, "coarse"):
            self.coarse = set()
            for q in self.c.m[::4]:
                for a in range(-5, 6):
                    for b in range(-5, 6):
                        if math.hypot(a, b) <= 5:
                            self.coarse.add((int(q[0] // 9) + a, int(q[1] // 9) + b))
        return (int(e // 9), int(n // 9)) in self.coarse

    def tree(self, e, n, h, w, size, kind, ang):
        for a in (ang, ang + math.pi / 2):
            m = self.b.mesh("tree", "trees", 8)
            dx, dy = math.cos(a) * w / 2, math.sin(a) * w / 2
            u0, u1 = kind / 4 + 0.004, (kind + 1) / 4 - 0.004
            ids = [m.add_vertex(ac(*p), (0, 1, 0), uv) for p, uv in (
                ((e - dx, h, n - dy), (u0, 0.998)), ((e + dx, h, n + dy), (u1, 0.998)),
                ((e + dx, h + size, n + dy), (u1, 0.002)), ((e - dx, h + size, n - dy), (u0, 0.002)))]
            m.add_quad(*ids)
            m.add_quad(ids[3], ids[2], ids[1], ids[0])


def ear_clip(ring):
    """多角形（反時計回り）を三角形に分ける。"""
    pts = list(ring)
    out = []

    def cross(o, a, b):
        return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])
    guard = 0
    while len(pts) > 3 and guard < 2000:
        guard += 1
        for i in range(len(pts)):
            a, b, c = pts[i - 1], pts[i], pts[(i + 1) % len(pts)]
            if cross(a, b, c) <= 1e-9:
                continue
            if any(p not in (a, b, c) and cross(a, b, p) >= 0 and cross(b, c, p) >= 0 and cross(c, a, p) >= 0 for p in pts):
                continue
            out.append((a, b, c))
            pts.pop(i)
            break
        else:
            break
    if len(pts) == 3:
        out.append(tuple(pts))
    return out


def clean_photo(photo, s):
    """地表の写真から道路の部分を草の色で塗りつぶす（路肩に写真の白線や舗装がにじまないように）。"""
    img = photo.copy()
    mask = Image.new("L", img.size, 0)
    d = ImageDraw.Draw(mask)
    c = s.c
    for i in range(c.n):
        q = []
        for k, t in ((i, -c.wi[i] - 2.4), (i, c.rl[i] + 2.4), ((i + 1) % c.n, c.rl[(i + 1) % c.n] + 2.4), ((i + 1) % c.n, -c.wi[(i + 1) % c.n] - 2.4)):
            u, v = s.ortho_uv(*c.at(k, t))
            q.append((u * img.size[0], v * img.size[1]))
        d.polygon(q, fill=255)
    grass = noise((92, 100, 66), 14, 256, 41)
    tile = Image.new("RGB", img.size)
    for x in range(0, img.size[0], 256):
        for y in range(0, img.size[1], 256):
            tile.paste(grass, (x, y))
    img.paste(tile, (0, 0), mask.filter(ImageFilter.GaussianBlur(2)))
    return img


def build(c, ground, path):
    photo = Image.open(os.path.join(CACHE, "ortho.png")).convert("RGB")
    far = Image.open(os.path.join(CACHE, "far.png")).convert("RGB")
    s = Scene(c, ground)
    s.road_mask()
    s.terrain()
    s.far()
    s.median()
    s.rails()
    s.lamps()
    s.chevrons()
    s.markings()
    s.roadside()
    s.tunnel()
    s.toll()
    s.buildings()
    s.trees(photo)
    tex = {"ortho": clean_photo(photo, s), "far": far, "concrete": noise((150, 148, 142), 10, 128, 31), "steel": noise((158, 162, 166), 6, 32, 32),
           "white": noise((226, 228, 228), 5, 32, 33), "blue_steel": noise((112, 132, 150), 6, 32, 34), "dark": noise((40, 46, 52), 4, 32, 35),
           "wall": wall_texture(), "gov": gov_texture(), "cutout": cutout_texture(), "shrubs": shrub_texture(),
           "paint": noise((222, 222, 216), 8, 64, 37), "redline": noise((146, 84, 76), 10, 32, 38), "ribbed": ribbed_texture(),
           "hazard": hazard_texture(), "signs": sign_texture(), "trees": tree_texture(), "roadtext": road_text_texture(),
           "toll": noise((214, 212, 206), 6, 32, 36)}
    mats = []
    for name in MATERIALS:
        at = name in ALPHA
        mats.append(Material(name, "ksPerPixelAT" if at else "ksPerPixel",
                             {"ksAmbient": 0.6 if name in ("white", "toll", "signs", "cutout") else 0.4, "ksDiffuse": 0.35 if name not in ("trees", "shrubs") else 0.25, "ksSpecular": 0.03, "ksSpecularEXP": 10,
                              "ksEmissive": 0, "ksAlphaRef": 0.5 if at else 0}, {"txDiffuse": name + ".png"}, alpha_test=at))
    root = Node("root")
    for m in s.b.meshes:
        root.add(m)
    write_kn5(path, root, mats, {k + ".png": png(v) for k, v in tex.items()})
    print("  景観: 木 %d 本 / 低木 %d 株 / 建物 %d 棟 / メッシュ %d 個（頂点 %d、三角形 %d）/ %.1f MB" % (
        s.n_trees, s.n_shrubs, s.n_buildings, len(s.b.meshes), sum(len(m.vertices) for m in s.b.meshes),
        sum(len(m.indices) // 3 for m in s.b.meshes), os.path.getsize(path) / 1e6))
