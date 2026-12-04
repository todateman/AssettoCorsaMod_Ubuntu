#!/usr/bin/env python3
"""もてぎ 西コース・逆走（emc_motegi_west）のコース一式を build/emc_motegi_west/ に生成する。

元にするのは、導入済みのコース MOD tochigi_racing_ring の西コース（circuit_west、時計回り）。
MOD のファイルは読むだけで、変更も複製もしない（kn5 は install.sh がシンボリックリンクで参照する）。
ここで作るのは、逆回り用の次のものだけ。

- emc_motegi_west.kn5 : スタート位置・ピット・計時ラインなどのダミーノードだけの kn5。
                        models.ini の先頭に置き、MOD の同名のダミー（時計回り向き）より先に見つかるようにする
- ai/fast_lane.ai     : 逆回りの AI ライン（周回距離の基準。ゴール = 0 m）
- ai/pit_lane.ai      : ピットレーンを逆向きにしたもの
- data/*.ini          : カメラは逆回りに変換。路面などは MOD の設定をそのまま使う
                        （区間名 sections.ini は GP コースの位置のままで西コースと合わないので作らない）
- map.png・ui/        : このレイアウトの地図とプレビュー

使い方: python3 build_layout.py
必要  : python3 と Pillow、導入済みの tochigi_racing_ring
"""
import json
import math
import os
import re
import shutil
import struct
import sys

from PIL import Image, ImageDraw

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
REPO = os.path.dirname(ROOT)
sys.path.insert(0, os.path.join(REPO, "hurosiki", "tools"))
sys.path.insert(0, os.path.join(REPO, "hiroshima", "tools"))
from kn5_reader import Reader  # noqa: E402
from kn5_writer import Material, Node, write_kn5  # noqa: E402
from build_track import write_ai  # noqa: E402  （広島コースと同じ AI ラインの書き出し）

AC_DIR = os.environ.get("AC_DIR", os.path.expanduser("~/.local/share/Steam/steamapps/common/assettocorsa"))


def load_params():
    with open(os.path.join(ROOT, "params.json"), encoding="utf-8") as f:
        return json.load(f)


def source_dir(p):
    return os.path.join(AC_DIR, "content", "tracks", p["source"]["track"])


# ---------------------------------------------------------------- MOD の読み取り
def read_ai(path):
    """fast_lane.ai / pit_lane.ai の点（AC 座標）と、点ごとの左右のコース幅（記録した走行方向で見た左・右）。"""
    with open(path, "rb") as f:
        data = f.read()
    n = struct.unpack_from("<4i", data, 0)[1]
    pts = [struct.unpack_from("<3f", data, 16 + 20 * i) for i in range(n)]
    off = 16 + 20 * n + 4
    side = []
    if struct.unpack_from("<i", data, off - 4)[0] == n:
        side = [struct.unpack_from("<18f", data, off + 72 * i)[5:7] for i in range(n)]
    return pts, side


def read_dummies(path):
    """kn5 の変換ノード（ダミー）の名前 → 4x4 行列（16 個の float、行優先。12〜14 が位置）。"""
    r = Reader(open(path, "rb").read())
    r.p = 6
    version = r.take("i")
    if version > 5:
        r.take("i")
    for _ in range(r.take("i")):            # テクスチャ
        r.take("i")
        r.string()
        r.skip(r.take("i"))
    for _ in range(r.take("i")):            # マテリアル
        r.string()
        r.string()
        r.take("B")
        r.take("B")
        if version > 4:
            r.take("i")
        for _ in range(r.take("i")):
            r.string()
            r.skip(40)
        for _ in range(r.take("i")):
            r.string()
            r.take("i")
            r.string()
    out = {}

    def node():
        cls = r.take("i")
        name = r.string()
        nchild = r.take("i")
        r.take("B")
        if cls == 1:
            m = r.take("16f")
            out.setdefault(name, m)
        elif cls == 2:
            r.skip(3)
            r.skip(r.take("i") * 44)
            r.skip(r.take("i") * 2)
            r.skip(4 + 4 + 8 + 16 + 1)
        elif cls == 3:
            r.skip(3)
            for _ in range(r.take("i")):
                r.string()
                r.skip(64)
            r.skip(r.take("i") * 76)
            r.skip(r.take("i") * 2)
            r.skip(4 + 4 + 8)
        else:
            raise ValueError("未知のノード種別 %d" % cls)
        for _ in range(nchild):
            node()

    node()
    return out


def read_ini(path):
    """[(セクション名, [(キー, 値), ...]), ...]。コメントと空行は捨てる。"""
    secs = []
    with open(path, encoding="utf-8-sig", errors="replace") as f:
        for raw in f:
            line = raw.split(";")[0].strip()
            if not line:
                continue
            m = re.match(r"\[(.+)\]$", line)
            if m:
                secs.append((m.group(1), []))
            elif "=" in line and secs:
                k, v = line.split("=", 1)
                secs[-1][1].append((k.strip(), v.strip()))
    return secs


def write_ini(path, secs):
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join("[%s]\n%s\n" % (name, "".join("%s=%s\n" % kv for kv in rows)) for name, rows in secs))


# ---------------------------------------------------------------- 逆回りの AI ライン
class Line:
    """閉じた折れ線（AC 座標）。点ごとに左右の余裕（逆回りで見た左・右）を持つ。"""

    def __init__(self, pts, left, right):
        self.pts, self.left, self.right = pts, left, right
        self.n = len(pts)
        self.cum = [0.0]
        for i in range(self.n):
            a, b = pts[i], pts[(i + 1) % self.n]
            self.cum.append(self.cum[-1] + math.hypot(b[0] - a[0], b[2] - a[2]))
        self.length = self.cum[-1]

    def at(self, s):
        """距離 s の点 (x, y, z, 左, 右)。"""
        s %= self.length
        lo, hi = 0, self.n
        while hi - lo > 1:
            mid = (lo + hi) // 2
            if self.cum[mid] <= s:
                lo = mid
            else:
                hi = mid
        i, j = lo, (lo + 1) % self.n
        f = (s - self.cum[i]) / ((self.cum[i + 1] - self.cum[i]) or 1.0)
        p = tuple(self.pts[i][k] * (1 - f) + self.pts[j][k] * f for k in range(3))
        return p + (self.left[i] * (1 - f) + self.left[j] * f, self.right[i] * (1 - f) + self.right[j] * f)

    def heading(self, s, span=2.0):
        a, b = self.at(s - span), self.at(s + span)
        fx, fz = b[0] - a[0], b[2] - a[2]
        l = math.hypot(fx, fz)
        return fx / l, fz / l

    def project(self, x, z):
        """点 (x, z) に最も近い位置の距離 s。"""
        best = (1e18, 0.0)
        for i in range(self.n):
            a, b = self.pts[i], self.pts[(i + 1) % self.n]
            dx, dz = b[0] - a[0], b[2] - a[2]
            l2 = dx * dx + dz * dz or 1.0
            t = max(0.0, min(1.0, ((x - a[0]) * dx + (z - a[2]) * dz) / l2))
            e = (a[0] + t * dx - x) ** 2 + (a[2] + t * dz - z) ** 2
            if e < best[0]:
                best = (e, self.cum[i] + t * math.sqrt(l2))
        return best[1]

    def resample(self, start, step):
        count = max(int(round(self.length / step)), 3)
        rows = [self.at(start + k * self.length / count) for k in range(count)]
        return Line([r[:3] for r in rows], [r[3] for r in rows], [r[4] for r in rows])


def left_of(fx, fz):
    """進行方向 (fx, fz) の左向きの単位ベクトル（AC 座標は X=東、Z=南）。"""
    return fz, -fx


def reverse_line(pts, side, lap_m, smooth):
    """元の AI ラインと左右の幅から、逆回りで左へ寄せた線を作る。1 周が lap_m になる寄せ量を二分法で探す。"""
    n = len(pts)
    lefts = []
    for i in range(n):
        a, b = pts[(i - 1) % n], pts[(i + 1) % n]
        fx, fz = b[0] - a[0], b[2] - a[2]
        l = math.hypot(fx, fz)
        lefts.append(left_of(fx / l, fz / l))
    centre = [(side[i][0] - side[i][1]) / 2 for i in range(n)]   # 中心線の横位置（元の走行方向の左が正）
    half = [(side[i][0] + side[i][1]) / 2 for i in range(n)]

    def build(frac):
        # 逆回りの左 = 元の走行方向の右。中心線から半幅 × frac だけ寄せる
        off = [centre[i] - frac * half[i] for i in range(n)]
        raw = [(pts[i][0] + lefts[i][0] * off[i], pts[i][1], pts[i][2] + lefts[i][1] * off[i]) for i in range(n)]
        sm = []
        for i in range(n):
            ks = [raw[(i + k) % n] for k in range(-smooth, smooth + 1)]
            sm.append(tuple(sum(q[a] for q in ks) / len(ks) for a in range(3)))
        # 逆回りで見た左の余裕 = 元の右の幅 + 寄せ量、右の余裕 = 元の左の幅 − 寄せ量
        left = [side[i][1] + off[i] for i in range(n)]
        right = [side[i][0] - off[i] for i in range(n)]
        return Line(sm[::-1], left[::-1], right[::-1])

    lo, hi = -0.5, 0.9
    for _ in range(50):
        mid = (lo + hi) / 2
        if build(mid).length > lap_m:
            lo = mid
        else:
            hi = mid
    frac = (lo + hi) / 2
    return build(frac), frac


def gate_station(line, a, b):
    """線分 a-b（計時ラインの両端）と AI ラインが交わる位置の距離 s。"""
    best = None
    for i in range(line.n):
        p, q = line.pts[i], line.pts[(i + 1) % line.n]
        d1 = (q[0] - p[0], q[2] - p[2])
        d2 = (b[0] - a[0], b[1] - a[1])
        den = d1[0] * d2[1] - d1[1] * d2[0]
        if abs(den) < 1e-9:
            continue
        t = ((a[0] - p[0]) * d2[1] - (a[1] - p[2]) * d2[0]) / den
        u = ((a[0] - p[0]) * d1[1] - (a[1] - p[2]) * d1[0]) / den
        if 0 <= t <= 1 and 0 <= u <= 1:
            s = line.cum[i] + t * math.hypot(*d1)
            if best is None:
                best = s
    if best is None:
        raise SystemExit("計時ライン（AC_TIME_0）と AI ラインが交わりません")
    return best


# ---------------------------------------------------------------- ダミーノード
def dummy(name, pos, fwd):
    """AC のダミー。行列の 3 行目が前方、1 行目が左（広島コースの発進位置と同じ）。"""
    z = (fwd[0], 0.0, fwd[1])
    x = (z[2], 0.0, -z[0])
    return Node(name, pos, axes=(x, (0.0, 1.0, 0.0), z))


def markers(p, line, gates):
    sp, pos = p["spawn"], p["positions"]
    out = []
    for k in range(sp["count"]):
        s = pos["start_m"] - k * sp["spacing_m"]
        x, y, z, lw, rw = line.at(s)
        fx, fz = line.heading(s)
        lx, lz = left_of(fx, fz)
        lat = (lw - rw) / 2 + sp["left_frac"] * (lw + rw) / 2      # 中心線から左へ寄せた位置（線からの横位置）
        at = (x + lx * lat, y + 0.5, z + lz * lat)
        out.append(dummy("AC_START_%d" % k, at, (fx, fz)))
        out.append(dummy("AC_PIT_%d" % k, at, (fx, fz)))
    s = -pos["hotlap_before_m"]
    x, y, z, _, _ = line.at(s)
    out.append(dummy("AC_HOTLAP_START_0", (x, y + 0.5, z), line.heading(s)))
    # 計時ライン: 元の両端をそのまま使い、左右だけ入れ替える（逆回りでは元の右端が左になる）
    for k, (a, b, s) in enumerate(gates):
        f = line.heading(s)
        out.append(dummy("AC_TIME_%d_L" % k, b, f))
        out.append(dummy("AC_TIME_%d_R" % k, a, f))
    return out


# ---------------------------------------------------------------- カメラ
def remap(old_pts, line):
    """元のレイアウトの正規化位置 → このレイアウトの正規化位置。"""
    old = Line(old_pts, [0.0] * len(old_pts), [0.0] * len(old_pts))

    def f(v):
        x, _, z, _, _ = old.at(float(v) * old.length)
        return line.project(x, z) / line.length
    return f


def ranges(a, b):
    """逆回りの区間 [a, b]（0 をまたぐときは 2 つに分ける）。"""
    return [(a, b)] if a < b else [(a, 1.0), (0.0, b)]


def cameras(src, dst, f):
    secs = read_ini(src)
    head = [s for s in secs if s[0] == "HEADER"]
    cams = []
    for name, rows in secs:
        if not name.startswith("CAMERA_"):
            continue
        d = dict(rows)
        for a, b in ranges(f(d["OUT_POINT"]), f(d["IN_POINT"])):
            cams.append((a, [(k, ("%.4f" % a if k == "IN_POINT" else "%.4f" % b if k == "OUT_POINT" else v)) for k, v in rows]))
    cams.sort(key=lambda c: c[0])
    hrows = [(k, str(len(cams)) if k == "CAMERA_COUNT" else v) for k, v in head[0][1]] if head else [("VERSION", "3"), ("CAMERA_COUNT", str(len(cams)))]
    write_ini(dst, [("HEADER", hrows)] + [("CAMERA_%d" % i, rows) for i, (_, rows) in enumerate(cams)])
    return len(cams)


# ---------------------------------------------------------------- 地図・UI
def outline(line, size, margin, width, colour, marks=None, scale=None):
    xs, zs = [q[0] for q in line.pts], [q[2] for q in line.pts]
    scale = scale or min((size[0] - 2 * margin) / (max(xs) - min(xs)), (size[1] - 2 * margin) / (max(zs) - min(zs)))
    img = Image.new("RGBA", size, (0, 0, 0, 0))
    to = lambda x, z: ((x - min(xs)) * scale + margin, (z - min(zs)) * scale + margin)
    pts = [to(q[0], q[2]) for q in line.pts]
    d = ImageDraw.Draw(img)
    d.line(pts + [pts[0]], fill=colour, width=width, joint="curve")
    for s, rgb in (marks or []):
        x, _, z, lw, rw = line.at(s)
        fx, fz = line.heading(s)
        lx, lz = left_of(fx, fz)
        d.line([to(x + lx * (lw + 2), z + lz * (lw + 2)), to(x - lx * (rw + 2), z - lz * (rw + 2))], fill=rgb, width=max(width // 2, 2))
    return img


def arrows(img, line, size, margin, colour, count=4):
    """走行方向の矢印（outline と同じ縮尺で描く）。"""
    xs, zs = [q[0] for q in line.pts], [q[2] for q in line.pts]
    scale = min((size[0] - 2 * margin) / (max(xs) - min(xs)), (size[1] - 2 * margin) / (max(zs) - min(zs)))
    d = ImageDraw.Draw(img)
    for k in range(count):
        s = line.length * (k + 0.5) / count
        x, _, z, _, _ = line.at(s)
        fx, fz = line.heading(s)
        lx, lz = left_of(fx, fz)
        cx, cy = (x - min(xs)) * scale + margin, (z - min(zs)) * scale + margin
        a = 9.0
        d.polygon([(cx + fx * a, cy + fz * a), (cx - fx * a + lx * a * 0.7, cy - fz * a + lz * a * 0.7),
                   (cx - fx * a - lx * a * 0.7, cy - fz * a - lz * a * 0.7)], fill=colour)


def ui(p, line, out):
    pos = p["positions"]
    marks = [(0.0, (60, 120, 255, 255)), (pos["start_m"], (230, 40, 40, 255))]
    margin, scale = 20, 1.0
    xs, zs = [q[0] for q in line.pts], [q[2] for q in line.pts]
    w, h = int(max(xs) - min(xs) + 2 * margin), int(max(zs) - min(zs) + 2 * margin)
    with open(os.path.join(out, "data", "map.ini"), "w", encoding="utf-8") as f:
        f.write("[PARAMETERS]\nWIDTH=%d\nHEIGHT=%d\nMARGIN=%d\nSCALE_FACTOR=%s\nMAX_SIZE=1600\nX_OFFSET=%.3f\nZ_OFFSET=%.3f\n"
                "DRAWING_SIZE=10\n" % (w, h, margin, scale, margin - min(xs), margin - min(zs)))
    outline(line, (w, h), margin, 6, (255, 255, 255, 255), scale=scale).save(os.path.join(out, "map.png"))
    os.makedirs(os.path.join(out, "ui"), exist_ok=True)
    img = outline(line, (512, 512), 30, 6, (255, 255, 255, 255), marks)
    arrows(img, line, (512, 512), 30, (255, 255, 255, 255))
    img.save(os.path.join(out, "ui", "outline.png"))
    prev = Image.new("RGB", (355, 200), (48, 66, 52))
    o = outline(line, (355, 200), 16, 5, (235, 235, 235, 255), marks)
    prev.paste(o, (0, 0), o)
    prev.save(os.path.join(out, "ui", "preview.png"))
    ev = p["event"]
    with open(os.path.join(out, "ui", "ui_track.json"), "w", encoding="utf-8") as f:
        json.dump({
            "name": p["name"],
            "description": "Honda Eco Mileage Challenge layout: West Course of Mobility Resort Motegi driven counter-clockwise "
                           "(%d laps of %.3f km). Start %d m after the control line, goal on the control line. "
                           "Track model: Tochigi Racing Ring by Mitja Bonca (required, not included)." % (
                               ev["laps"], ev["official_lap_m"] / 1000, pos["start_m"]),
            "tags": ["circuit", "eco mileage", "japan", "reverse"], "geotags": ["36.5335", "140.2232"],
            "country": "Japan", "city": "Motegi", "length": "%d" % round(line.length), "width": "12-19",
            "pitboxes": str(p["spawn"]["count"]), "run": "counter-clockwise",
            "author": "Track model: Mitja Bonca, URD / reverse layout: generated"}, f, ensure_ascii=False, indent=1)


# ---------------------------------------------------------------- まとめ
def models(src, layout, tid):
    """models.ini（先頭はこのレイアウトのダミーの kn5）と、参照する MOD の kn5 の一覧。"""
    secs = read_ini(os.path.join(src, "models_%s.ini" % layout))
    files = [dict(rows)["FILE"] for name, rows in secs if name.startswith(("MODEL_", "DYNAMIC_OBJECT_"))]
    out = [("MODEL_0", [("FILE", tid + ".kn5"), ("POSITION", "0,0,0"), ("ROTATION", "0,0,0")])]
    k = 1
    for name, rows in secs:
        if name.startswith("MODEL_"):
            out.append(("MODEL_%d" % k, rows))
            k += 1
    out += [(name, rows) for name, rows in secs if name.startswith("DYNAMIC_OBJECT_")]
    return out, files


def main():
    p = load_params()
    tid = p["track_id"]
    src = source_dir(p)
    lay = os.path.join(src, p["source"]["layout"])
    if not os.path.isdir(lay):
        sys.exit("元のコース MOD が見つかりません: %s\n"
                 "tochigi_racing_ring（https://assettocorsamods.io/tracks/tochigi_racing_ring/）を導入してください" % lay)
    out = os.path.join(ROOT, "build", tid)
    shutil.rmtree(out, ignore_errors=True)
    for d in ("ai", "data", "ui"):
        os.makedirs(os.path.join(out, d))

    # AI ライン: 中心線を逆回りで左へ寄せ、1 周を公式の周長に合わせる。0 m はコントロールライン
    old_pts, side = read_ai(os.path.join(lay, "ai", "fast_lane.ai"))
    if not side:
        sys.exit("元の AI ラインにコース幅の記録がありません")
    rough, frac = reverse_line(old_pts, side, p["event"]["official_lap_m"], p["line"]["smooth_pts"])
    dm = read_dummies(os.path.join(src, p["source"]["layout_kn5"]))
    gate_xz = []
    for k in range(10):
        if "AC_TIME_%d_L" % k not in dm:
            break
        a, b = dm["AC_TIME_%d_L" % k], dm["AC_TIME_%d_R" % k]
        gate_xz.append(((a[12], a[13], a[14]), (b[12], b[13], b[14])))
    s0 = gate_station(rough, (gate_xz[0][0][0], gate_xz[0][0][2]), (gate_xz[0][1][0], gate_xz[0][1][2]))
    line = rough.resample(s0, p["line"]["step_m"])
    write_ai(os.path.join(out, "ai", "fast_lane.ai"), line.pts, [max(v, 0.5) for v in line.left],
             [max(v, 0.5) for v in line.right])
    shutil.copy(os.path.join(out, "ai", "fast_lane.ai"), os.path.join(out, "data", "ideal_line.ai"))
    pit_pts, _ = read_ai(os.path.join(lay, "ai", "pit_lane.ai"))
    pit = pit_pts[::-1]
    write_ai(os.path.join(out, "ai", "pit_lane.ai"), pit, [2.0] * len(pit), [2.0] * len(pit))

    # ダミー（発進位置・ピット・計時ライン）
    gates = []
    for a, b in gate_xz:
        s = gate_station(line, (a[0], a[2]), (b[0], b[2]))
        gates.append((a, b, s))
    root = Node(tid)
    for m in markers(p, line, gates):
        root.add(m)
    mat = Material("emc_dummy", "ksPerPixel", {"ksAmbient": 0.4, "ksDiffuse": 0.4, "ksSpecular": 0.0, "ksSpecularEXP": 1,
                                              "ksEmissive": 0, "ksAlphaRef": 0})
    write_kn5(os.path.join(out, tid + ".kn5"), root, [mat])

    # 設定ファイル
    sdata = os.path.join(lay, "data")
    for name in ("surfaces.ini", "lighting.ini", "groove.ini", "audio_sources.ini", "crew.ini", "cameras_start.ini"):
        if os.path.exists(os.path.join(sdata, name)):
            shutil.copy(os.path.join(sdata, name), os.path.join(out, "data", name))
    f = remap(old_pts, line)
    ncam = cameras(os.path.join(sdata, "cameras.ini"), os.path.join(out, "data", "cameras.ini"), f)
    mods, files = models(src, p["source"]["layout"], tid)
    write_ini(os.path.join(out, "models.ini"), mods)
    with open(os.path.join(out, "links.txt"), "w", encoding="utf-8") as fp:
        fp.write("".join(x + "\n" for x in files))
    ui(p, line, out)

    # 結果
    ys = [q[1] for q in line.pts]
    radius = []
    for i in range(line.n):
        a, b, c = line.pts[i - 3], line.pts[i], line.pts[(i + 3) % line.n]
        cross = (b[0] - a[0]) * (c[2] - b[2]) - (b[2] - a[2]) * (c[0] - b[0])
        la, lb, lc = math.dist(a, b), math.dist(b, c), math.dist(a, c)
        radius.append(la * lb * lc / (2 * abs(cross)) if abs(cross) > 1e-6 else 1e9)
    print("コースを生成しました: %s" % out)
    print("  AI ライン 1 周 %.1f m（公式 %.3f m）: 中心線から左へ半幅の %.0f%%（平均 %.2f m）寄せた線" % (
        line.length, p["event"]["official_lap_m"], frac * 100,
        sum(frac * (l + r) / 2 for l, r in zip(line.left, line.right)) / line.n))
    print("  ゴール 0 m（コントロールライン）/ スタート %d m / 計時ライン %s" % (
        p["positions"]["start_m"], ", ".join("%.0f m" % (g[2] - line.length if g[2] > line.length / 2 else g[2]) for g in gates)))
    print("  標高差 %.2f m / 最小半径 %.0f m / カメラ %d 台" % (max(ys) - min(ys), min(radius), ncam))


if __name__ == "__main__":
    main()
