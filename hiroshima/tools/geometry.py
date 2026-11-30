"""コースの形（平面線形・断面・標高）を data/ と params.json から組み立てる。標準ライブラリのみ。

基準線は M（直線では各車線の右端の白線、折り返しではバンク車線と内側平坦車線の区分線）。
走行方向（時計回り）に 1m 間隔の断面を並べ、横位置 t は M から左（外側）が正。
"""
import bisect
import gzip
import json
import math
import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STEP = 1.0
DEM_ZOOM = 17


def load(name):
    with open(os.path.join(ROOT, name), encoding="utf-8") as f:
        return json.load(f)


def interp(table, x):
    if x <= table[0][0]:
        return table[0][1]
    for (x0, y0), (x1, y1) in zip(table, table[1:]):
        if x <= x1:
            return y0 + (y1 - y0) * (x - x0) / (x1 - x0)
    return table[-1][1]


def kernel(sigma):
    n = max(int(3 * sigma + 0.5), 1)
    w = [math.exp(-0.5 * (i / sigma) ** 2) for i in range(-n, n + 1)]
    total = sum(w)
    return n, [v / total for v in w]


def smooth_closed(vals, sigma):
    """周回する数列のガウス平滑化。None は無視する。"""
    n, w = kernel(sigma)
    size = len(vals)
    out = []
    for i in range(size):
        acc = tot = 0.0
        for k, c in enumerate(w):
            v = vals[(i + k - n) % size]
            if v is not None:
                acc += v * c
                tot += c
        out.append(acc / tot if tot > 1e-9 else None)
    return out


def resample_closed(pts, step):
    """閉じた折れ線を等間隔に取り直す。"""
    loop = pts + [pts[0]]
    cum = [0.0]
    for a, b in zip(loop, loop[1:]):
        cum.append(cum[-1] + math.dist(a, b))
    n = int(round(cum[-1] / step))
    out = []
    for i in range(n):
        x = cum[-1] * i / n
        k = min(bisect.bisect_right(cum, x), len(loop) - 1)
        f = (x - cum[k - 1]) / ((cum[k] - cum[k - 1]) or 1.0)
        out.append((loop[k - 1][0] + (loop[k][0] - loop[k - 1][0]) * f,
                    loop[k - 1][1] + (loop[k][1] - loop[k - 1][1]) * f))
    return out


def ray_distance(p, d, polyline, limit):
    """点 p から方向 d へ進み、折れ線と交わるまでの距離（なければ None）。"""
    best = None
    for a, b in zip(polyline, polyline[1:]):
        if min(abs(a[0] - p[0]), abs(b[0] - p[0])) > limit + 60 or min(abs(a[1] - p[1]), abs(b[1] - p[1])) > limit + 60:
            if math.dist(a, b) < 50:
                continue
        ex, ey = b[0] - a[0], b[1] - a[1]
        den = d[0] * ey - d[1] * ex
        if abs(den) < 1e-12:
            continue
        rx, ry = a[0] - p[0], a[1] - p[1]
        t = (rx * ey - ry * ex) / den
        u = (rx * d[1] - ry * d[0]) / den
        if -1e-9 <= u <= 1 + 1e-9 and 0 <= t <= limit and (best is None or t < best):
            best = t
    return best


class Dem:
    """国土地理院 DEM1A。双線形補間で標高 [m] を返す。"""

    def __init__(self, origin):
        with gzip.open(os.path.join(ROOT, "data", "dem1a.json.gz"), "rt", encoding="utf-8") as f:
            d = json.load(f)
        self.x0, self.y0, self.rows, self.o = d["x0"], d["y0"], d["rows"], origin

    def pixel(self, e, n):
        lat = self.o["lat"] + n / self.o["m_per_deg_lat"]
        lon = self.o["lon"] + e / self.o["m_per_deg_lon"]
        size = 2 ** DEM_ZOOM * 256
        x = (lon + 180) / 360 * size
        y = (1 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2 * size
        return x - self.x0 - 0.5, y - self.y0 - 0.5   # 画素の中心が標高の位置

    def __call__(self, e, n):
        x, y = self.pixel(e, n)
        i, j = int(math.floor(x)), int(math.floor(y))
        fx, fy = x - i, y - j
        acc = tot = 0.0
        for di, dj, w in ((0, 0, (1 - fx) * (1 - fy)), (1, 0, fx * (1 - fy)), (0, 1, (1 - fx) * fy), (1, 1, fx * fy)):
            if 0 <= j + dj < len(self.rows) and 0 <= i + di < len(self.rows[0]):
                v = self.rows[j + dj][i + di]
                if v is not None:
                    acc += v * 0.01 * w
                    tot += w
        return acc / tot if tot > 0.2 else None


class Course:
    LATERALS = 9   # 本線（M→O）の断面の分割点数

    def __init__(self):
        self.p = load("params.json")
        edges = load(os.path.join("data", "edges.json"))
        st = self.p["straight"]
        az = math.radians(st["azimuth_deg"])
        self.ux, self.uy = math.sin(az), math.cos(az)          # 直線の方向（北東）
        self.dem = Dem(self.p["origin"])

        def line(d, s0, s1):
            n = max(int(abs(s1 - s0)), 2)
            return [self.from_sd(s0 + (s1 - s0) * i / n, d) for i in range(n + 1)]

        def ring(kind, dn, ds):
            ne, sw = edges[kind + "_ne"], edges[kind + "_sw"]
            a, b = self.to_sd(sw[-1])[0], self.to_sd(ne[0])[0]
            c, d = self.to_sd(ne[-1])[0], self.to_sd(sw[0])[0]
            return (line(dn, a + 4, b - 4) + [tuple(q) for q in ne] + line(ds, c - 4, d + 4) + [tuple(q) for q in sw])

        m = resample_closed(ring("M", st["north"]["right"], st["south"]["right"]), STEP)
        m = list(zip(smooth_closed([q[0] for q in m], 4), smooth_closed([q[1] for q in m], 4)))
        m = resample_closed(m, STEP)
        self.n = len(m)
        o = ring("O", st["north"]["left"], st["south"]["left"])
        o = o + [o[0]]
        # 周回位置 0 をゴールに合わせる
        goal = self.p["positions"]["goal_s"]
        k = min(range(self.n), key=lambda i: math.dist(m[i], self.from_sd(goal, st["north"]["right"])))
        m = m[k:] + m[:k]
        self.m = m
        self.tan, self.left = [], []
        for i in range(self.n):
            a, b = m[i - 1], m[(i + 1) % self.n]
            l = math.dist(a, b)
            t = ((b[0] - a[0]) / l, (b[1] - a[1]) / l)
            self.tan.append(t)
            self.left.append((-t[1], t[0]))
        wo = [ray_distance(m[i], self.left[i], o, 14) for i in range(self.n)]
        self.wo = smooth_closed(wo, 3)
        wi = []
        for i in range(self.n):
            r = (-self.left[i][0], -self.left[i][1])
            v = [ray_distance(m[i], r, [tuple(q) for q in edges[k2]], 8) for k2 in ("I_ne", "I_sw")]
            v = [x for x in v if x is not None]
            wi.append(min(v) if v else 0.0)
        self.wi = [v if v > 0.15 else 0.0 for v in smooth_closed(wi, 4)]
        head = [math.atan2(t[1], t[0]) for t in self.tan]
        turn = [abs(math.remainder(head[(i + 6) % self.n] - head[i - 6], math.tau)) for i in range(self.n)]
        # 1 = 折り返し、0 = 直線（標高の平滑化の強さを切り替える）
        self.curvy = [min(1.0, v) for v in smooth_closed([1.0 if t > 0.06 else 0.0 for t in turn], 8)]
        self.sd = [self.to_sd(q) for q in m]
        self._ramp()
        self._heights()
        self._line()

    # --- 座標変換 ---
    def from_sd(self, s, d):
        st = self.p["straight"]
        return (st["s0_east"] + self.ux * s + self.uy * d, st["s0_north"] + self.uy * s - self.ux * d)

    def to_sd(self, q):
        st = self.p["straight"]
        dx, dy = q[0] - st["s0_east"], q[1] - st["s0_north"]
        return (dx * self.ux + dy * self.uy, dx * self.uy - dy * self.ux)

    def is_north(self, i):
        return self.tan[i][0] * self.ux + self.tan[i][1] * self.uy > 0.97 and self.sd[i][1] < 2.2

    def at(self, i, t):
        return (self.m[i][0] + self.left[i][0] * t, self.m[i][1] + self.left[i][1] * t)

    def _ramp(self):
        """料金所ランプの右端・左端の横位置（ランプが無い断面は本線の左端と同じ）。"""
        r = self.p["ramp"]
        right = self.p["straight"]["north"]["right"]
        self.rr, self.rl = [], []   # 車線としての右端・左端
        self.rp = []                # 舗装の右端（ゼブラの区間は本線の左端まで舗装されている）
        for i in range(self.n):
            rl = self.wo[i]
            if self.is_north(i) and r["left"][0][0] <= self.sd[i][0] <= r["left"][-1][0]:
                rl = max(rl, right - interp(r["left"], self.sd[i][0]))
            self.rl.append(rl)
            rr = self.wo[i]
            s = self.sd[i][0]
            if rl > self.wo[i] and r["right"][0][0] <= s <= r["right"][-1][0]:
                rr = min(max(rr, right - interp(r["right"], s)), rl)
            self.rr.append(rr)
            self.rp.append(self.wo[i] if any(a <= s <= b for a, b in r["gore"]) else rr)

    def _heights(self):
        """断面ごとの標高。t の節点は [-wi, ..., 0, ..., wo] と、その外側のランプの右端・左端。"""
        tn = self.p["tunnel"]
        cols = []
        for j in range(-1, self.LATERALS):
            col = []
            for i in range(self.n):
                if j < 0:
                    t = -self.wi[i]
                else:
                    t = self.wo[i] * j / (self.LATERALS - 1)
                s = self.sd[i][0]
                in_tunnel = tn["s_from"] - 25 <= s <= tn["s_to"] + 10 and self.curvy[i] < 0.02
                col.append(None if in_tunnel else self.dem(*self.at(i, t)))
            # 直線で周囲から 0.4m 以上外れる点（構造物・擁壁）は使わない
            flat = [v for v, c in zip(col, self.curvy) if v is not None and c < 0.02]
            base = sorted(flat)[len(flat) // 2]
            col = [None if v is not None and self.curvy[i] < 0.02 and abs(v - base) > 0.4 else v
                   for i, v in enumerate(col)]
            fine, coarse = smooth_closed(col, 4), smooth_closed(col, 35)
            cols.append([(fine[i] if fine[i] is not None else coarse[i]) * self.curvy[i] + coarse[i] * (1 - self.curvy[i])
                         if self.curvy[i] > 0.001 else coarse[i] for i in range(self.n)])
        # 重み curvy で切り替えた継ぎ目をならす
        base_el = self.p["origin"]["base_elevation"]
        cols = [[v - base_el for v in smooth_closed(c, 3)] for c in cols]
        self.h_in, self.h_main = cols[0], cols[1:]
        # ランプは料金所で本線より約3m低い。本線のような外れ値の除去はせず、標高データをそのままなめらかにする
        self.h_rr, self.h_rl = [], []
        for edge, out in ((self.rr, self.h_rr), (self.rl, self.h_rl)):
            raw = [(self.dem(*self.at(i, edge[i])) - base_el) if self.rl[i] - self.wo[i] > 0.05 else self.h_main[-1][i]
                   for i in range(self.n)]
            fine = smooth_closed(raw, 5)
            # 本線の左端につながる所は本線の高さに合わせる
            out += [fine[i] * min((edge[i] - self.wo[i]) / 2.0, 1.0) + self.h_main[-1][i] * (1 - min((edge[i] - self.wo[i]) / 2.0, 1.0))
                    for i in range(self.n)]

    def height(self, i, t):
        """断面 i の横位置 t の路面高 [m]（base_elevation からの高さ）。"""
        i %= self.n
        if t < 0:
            if self.wi[i] <= 0:
                return self.h_main[0][i]
            f = min(-t / self.wi[i], 1.0)
            return self.h_main[0][i] * (1 - f) + self.h_in[i] * f
        wo = self.wo[i]
        if t <= wo:
            x = t / wo * (self.LATERALS - 1)
            k = min(int(x), self.LATERALS - 2)
            return self.h_main[k][i] * (1 - x + k) + self.h_main[k + 1][i] * (x - k)
        edge = self.h_main[-1][i]
        if self.rl[i] - wo < 0.05:
            return edge
        rr, rl = self.rr[i], self.rl[i]
        if rr - wo > 0.05 and t < rr:
            f = (t - wo) / (rr - wo)
            return edge * (1 - f) + self.h_rr[i] * f
        f = min((t - rr) / max(rl - rr, 0.05), 1.0)
        return (self.h_rr[i] if rr - wo > 0.05 else edge) * (1 - f) + self.h_rl[i] * f

    def _line(self):
        """AI ライン: 横位置と 3D 座標。"""
        ln = self.p["line"]
        raw = [(-self.wi[i] / 2 if self.wi[i] > 0.8 else ln["straight_offset"]) for i in range(self.n)]
        self.offset = smooth_closed(raw, ln["blend_m"])
        # 平坦車線・本線からはみ出さないように制限する
        self.offset = [max(-self.wi[i] + 0.6 if self.wi[i] > 1.2 else -self.wi[i] / 2, v) for i, v in enumerate(self.offset)]
        self.offset = smooth_closed(self.offset, 4)
        self.line = []
        for i in range(self.n):
            e, n = self.at(i, self.offset[i])
            self.line.append((e, self.height(i, self.offset[i]), n))
        self.cum = [0.0]
        for i in range(self.n):
            a, b = self.line[i], self.line[(i + 1) % self.n]
            self.cum.append(self.cum[-1] + math.dist(a, b))
        self.lap = self.cum[-1]

    def station(self, s, north=True):
        """直線座標 s に最も近い断面番号。"""
        cand = [i for i in range(self.n) if self.curvy[i] < 0.5 and
                (self.tan[i][0] * self.ux + self.tan[i][1] * self.uy > 0) == north]
        return min(cand, key=lambda i: abs(self.sd[i][0] - s))


if __name__ == "__main__":
    c = Course()
    print("M 線 %d 断面、AI ライン %.1f m" % (c.n, c.lap))
    print("バンク車線の幅 %.2f〜%.2f m、内側平坦車線の最大幅 %.2f m" % (min(c.wo), max(c.wo), max(c.wi)))
    for i in range(0, c.n, 40):
        slope = (c.height(i, c.wo[i]) - c.height(i, 0)) / c.wo[i]
        print("%5d  s=%7.1f d=%6.2f wo=%.2f wi=%.2f 曲%.2f  高さ M=%.3f O=%.3f  横断勾配 %5.1f%%  AI t=%.2f h=%.3f" % (
            i, c.sd[i][0], c.sd[i][1], c.wo[i], c.wi[i], c.curvy[i], c.height(i, 0), c.height(i, c.wo[i]), slope * 100,
            c.offset[i], c.line[i][1]))
