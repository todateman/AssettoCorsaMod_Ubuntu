#!/usr/bin/env python3
"""HUROSIKI の簡易3Dモデル（kn5）とテクスチャ・影画像を仕様書の寸法から生成する。

モデル原点: 地面上、ホイールベースの中点。X=左, Y=上, Z=前。
build_car.py から呼ばれる（単体実行も可）。
"""
import io
import math
import os

from PIL import Image, ImageDraw, ImageFilter, ImageFont

from kn5_writer import Material, Mesh, Node, write_kn5

BODY_STATIONS = 56   # 前後方向の分割数
BODY_SEGMENTS = 32   # 断面の分割数
WHEEL_SEGMENTS = 36
SECTION_EXP = 2.6    # 断面の超楕円指数（2=楕円、大きいほど角ばる）
NOSE_FROM_FRONT_AXLE = 0.71  # 前車軸からノーズ先端までの距離（仕様書の図面から読み取り）[m]


class Shape:
    """車体外形。u=0 がノーズ先端、u=1 がテール末端。"""

    def __init__(self, spec):
        self.length = spec["length"]
        self.half_width = spec["width"] / 2
        self.top = spec["height"]
        self.bottom = spec["ground_clearance"]
        self.z_nose = spec["wheelbase"] / 2 + NOSE_FROM_FRONT_AXLE
        self.nose_y = 0.18  # ノーズ先端の高さ

    def z(self, u):
        return self.z_nose - u * self.length

    def width(self, u):
        """半幅。前輪付近（u=0.3）で最大、テールへ向けて絞る。"""
        if u < 0.3:
            return self.half_width * math.sqrt(max(1 - ((0.3 - u) / 0.3) ** 2, 0.0))
        return self.half_width * (1 - 0.85 * ((u - 0.3) / 0.7) ** 1.8)

    def y_top(self, u):
        if u < 0.3:
            return self.nose_y + (self.top - self.nose_y) * math.sin(math.pi / 2 * u / 0.3) ** 0.8
        if u < 0.82:
            return self.top
        f = (u - 0.82) / 0.18
        return self.top - (self.top - 0.30) * f * f

    def y_bottom(self, u):
        if u < 0.12:
            return self.nose_y - (self.nose_y - self.bottom) * math.sin(math.pi / 2 * u / 0.12)
        if u < 0.85:
            return self.bottom
        f = (u - 0.85) / 0.15
        return self.bottom + (0.22 - self.bottom) * f * f

    def section_point(self, u, phi):
        """断面上の点。phi=0/1 が下面中央、0.5 が上面中央、phi>0.5 が左側。"""
        a = max(self.width(u), 0.004)
        yt, yb = self.y_top(u), self.y_bottom(u)
        b = max((yt - yb) / 2, 0.004)
        theta = 2 * math.pi * (phi - 0.5)
        s, c = math.sin(theta), math.cos(theta)
        e = 2.0 / SECTION_EXP
        x = a * math.copysign(abs(s) ** e, s)
        y = (yt + yb) / 2 + b * math.copysign(abs(c) ** e, c)
        return (x, y, self.z(u))


def _sub(a, b):
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _cross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def _dot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def finish_mesh(name, material_id, points, uvs, tris, outward):
    """点・UV・三角形から Mesh を作る。

    outward(重心) が外向き方向を返す。三角形の向きを外向きにそろえ、
    同じ位置の頂点（UVの継ぎ目）をまとめて滑らかな法線を計算する。
    """
    fixed = []
    for a, b, c in tris:
        n = _cross(_sub(points[b], points[a]), _sub(points[c], points[a]))
        if _dot(n, n) < 1e-18:
            continue  # つぶれた三角形は捨てる
        centroid = tuple((points[a][k] + points[b][k] + points[c][k]) / 3 for k in range(3))
        if _dot(n, outward(centroid)) < 0:
            b, c = c, b
        fixed.append((a, b, c))
    normals = {}
    for a, b, c in fixed:
        n = _cross(_sub(points[b], points[a]), _sub(points[c], points[a]))
        for idx in (a, b, c):
            key = tuple(round(v, 5) for v in points[idx])
            acc = normals.setdefault(key, [0.0, 0.0, 0.0])
            for k in range(3):
                acc[k] += n[k]
    mesh = Mesh(name, material_id)
    for p, uv in zip(points, uvs):
        mesh.add_vertex(p, normals.get(tuple(round(v, 5) for v in p), (0, 1, 0)), uv)
    for a, b, c in fixed:
        mesh.add_tri(a, b, c)
    return mesh


def body_mesh(shape, material_id):
    points, uvs, tris = [], [], []
    us = [(i / BODY_STATIONS) ** 1.5 for i in range(BODY_STATIONS + 1)]  # ノーズ側を細かく
    ring = BODY_SEGMENTS + 1  # 継ぎ目の分だけ1点多い
    for u in us:
        for j in range(ring):
            phi = j / BODY_SEGMENTS
            points.append(shape.section_point(u, phi))
            uvs.append((u, phi))
    for i in range(BODY_STATIONS):
        for j in range(BODY_SEGMENTS):
            a, b = i * ring + j, i * ring + j + 1
            c, d = (i + 1) * ring + j + 1, (i + 1) * ring + j
            tris += [(a, b, c), (a, c, d)]
    # 前後端のふた
    for i, u in ((0, us[0]), (BODY_STATIONS, us[-1])):
        centre = len(points)
        points.append((0.0, (shape.y_top(u) + shape.y_bottom(u)) / 2, shape.z(u)))
        uvs.append((u, 0.5))
        for j in range(BODY_SEGMENTS):
            tris.append((centre, i * ring + j, i * ring + j + 1))

    def outward(c):
        u = min(max((shape.z_nose - c[2]) / shape.length, 0.0), 1.0)
        yc = (shape.y_top(u) + shape.y_bottom(u)) / 2
        out = (c[0], c[1] - yc, 0.0)
        if _dot(out, out) < 1e-10:  # ふたの中心付近は前後方向
            return (0.0, 0.0, 1.0 if u < 0.5 else -1.0)
        return out

    return finish_mesh("body", material_id, points, uvs, tris, outward)


def wheel_mesh(name, radius, width, material_id, x_offset=0.0):
    """車軸が X 方向の車輪。側面は円盤、接地面は円筒。"""
    points, uvs, tris = [], [], []
    half = width / 2
    for side in (-1, 1):
        centre = len(points)
        points.append((x_offset + side * half * 1.3, 0.0, 0.0))  # ハブ部を少し膨らませる
        uvs.append((0.5, 0.5))
        first = len(points)
        for j in range(WHEEL_SEGMENTS + 1):
            a = 2 * math.pi * j / WHEEL_SEGMENTS
            points.append((x_offset + side * half, radius * math.sin(a), radius * math.cos(a)))
            uvs.append((0.5 + 0.47 * math.cos(a) * side, 0.5 - 0.47 * math.sin(a)))
        for j in range(WHEEL_SEGMENTS):
            tris.append((centre, first + j, first + j + 1))
    # 接地面（テクスチャ外周の黒い帯を使う）
    first = len(points)
    for j in range(WHEEL_SEGMENTS + 1):
        a = 2 * math.pi * j / WHEEL_SEGMENTS
        for side in (-1, 1):
            # 側面と法線を分けるため頂点を重複させ、わずかに内側へずらして位置キーを別にする
            points.append((x_offset + side * half * 0.999, radius * math.sin(a), radius * math.cos(a)))
            uvs.append((0.5 + 0.495 * math.cos(a), 0.5 - 0.495 * math.sin(a)))
    for j in range(WHEEL_SEGMENTS):
        a, b = first + 2 * j, first + 2 * j + 1
        c, d = first + 2 * j + 3, first + 2 * j + 2
        tris += [(a, b, c), (a, c, d)]

    def outward(c):
        dx = c[0] - x_offset
        if abs(dx) > half * 0.9995:
            return (dx, 0.0, 0.0)
        return (0.0, c[1], c[2])

    return finish_mesh(name, material_id, points, uvs, tris, outward)


def box_mesh(name, material_id, lo, hi):
    """直方体（コライダー用）。"""
    points, uvs, tris = [], [], []
    corners = [(x, y, z) for x in (lo[0], hi[0]) for y in (lo[1], hi[1]) for z in (lo[2], hi[2])]
    faces = [(0, 1, 3, 2), (4, 6, 7, 5), (0, 4, 5, 1), (2, 3, 7, 6), (0, 2, 6, 4), (1, 5, 7, 3)]
    for face in faces:
        base = len(points)
        for idx in face:
            # 面ごとに頂点を分ける（わずかにずらして法線の平均化を避ける）
            points.append(corners[idx])
            uvs.append((0.0, 0.0))
        tris += [(base, base + 1, base + 2), (base, base + 2, base + 3)]
    centre = tuple((lo[k] + hi[k]) / 2 for k in range(3))
    mesh = Mesh(name, material_id)
    for a, b, c in tris:
        n = _cross(_sub(points[b], points[a]), _sub(points[c], points[a]))
        cen = tuple((points[a][k] + points[b][k] + points[c][k]) / 3 for k in range(3))
        if _dot(n, _sub(cen, centre)) < 0:
            b, c = c, b
            n = tuple(-v for v in n)
        ia = mesh.add_vertex(points[a], n, (0, 0))
        ib = mesh.add_vertex(points[b], n, (0, 0))
        ic = mesh.add_vertex(points[c], n, (0, 0))
        mesh.add_tri(ia, ib, ic)
    return mesh


# ---------------------------------------------------------------- 画像

def _font(size):
    for path in ("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
                 "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf"):
        if os.path.exists(path):
            return ImageFont.truetype(path, size)
    return ImageFont.load_default()


def body_texture(colour=(245, 245, 245), stripe=(0, 90, 200)):
    """車体テクスチャ。横=前後（左がノーズ）、縦=断面の周方向（上端・下端が下面、中央が上面）。"""
    w, h = 1024, 512
    img = Image.new("RGB", (w, h), colour)
    d = ImageDraw.Draw(img)
    carbon = (38, 38, 42)
    d.rectangle([0, 0, w, int(h * 0.14)], fill=carbon)          # 下面（右側）
    d.rectangle([0, int(h * 0.86), w, h], fill=carbon)          # 下面（左側）
    for lo, hi in ((0.29, 0.325), (0.675, 0.71)):               # 側面のライン
        d.rectangle([0, int(h * lo), w, int(h * hi)], fill=stripe)
    # キャノピー（上面の濃色部）
    d.rounded_rectangle([int(w * 0.36), int(h * 0.41), int(w * 0.60), int(h * 0.59)], radius=40, fill=(18, 28, 48))
    # 車名（左側面はそのまま、右側面は180度回した向きで正しく読める）
    font = _font(40)
    label = Image.new("RGBA", (300, 50), (0, 0, 0, 0))
    ImageDraw.Draw(label).text((0, 0), "HUROSIKI", font=font, fill=(20, 20, 20, 255))
    img.paste(label, (int(w * 0.42), int(h * 0.735)), label)
    flipped = label.rotate(180)
    img.paste(flipped, (int(w * 0.42), int(h * 0.265) - 50), flipped)
    return img


def wheel_texture():
    """車輪テクスチャ。外周がタイヤ、内側がディスクカバー。"""
    size = 256
    img = Image.new("RGB", (size, size), (22, 22, 22))
    d = ImageDraw.Draw(img)
    c = size / 2
    r_rim = size * 0.47 * 0.86
    d.ellipse([c - r_rim, c - r_rim, c + r_rim, c + r_rim], fill=(225, 225, 228))
    for k in range(3):  # 回転が分かるように目印の線を入れる
        a = 2 * math.pi * k / 3
        d.line([c, c, c + r_rim * math.cos(a), c + r_rim * math.sin(a)], fill=(200, 40, 40), width=5)
    d.ellipse([c - 14, c - 14, c + 14, c + 14], fill=(90, 90, 95))
    return img


def png_bytes(img):
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


def shadow_image(size, soft):
    """中央が濃く外周へ薄くなる影画像（黒＋アルファ）。"""
    img = Image.new("L", size, 0)
    d = ImageDraw.Draw(img)
    mx, my = size[0] * 0.22, size[1] * 0.12
    d.rounded_rectangle([mx, my, size[0] - mx, size[1] - my], radius=min(size) * 0.2, fill=255)
    img = img.filter(ImageFilter.GaussianBlur(soft))
    out = Image.new("RGBA", size, (0, 0, 0, 0))
    out.putalpha(img)
    return out


def side_view(spec, radius, size=(1022, 575), colour=(245, 245, 245), stripe=(0, 90, 200)):
    """プレビュー用の側面図。"""
    shape = Shape(spec)
    img = Image.new("RGB", size, (70, 80, 90))
    d = ImageDraw.Draw(img)
    scale = size[0] * 0.86 / shape.length
    x0, ground = size[0] * 0.07, size[1] * 0.68
    d.rectangle([0, ground, size[0], size[1]], fill=(50, 52, 55))

    def px(u, y):
        return (x0 + u * shape.length * scale, ground - y * scale)

    for z in (spec["wheelbase"] / 2, -spec["wheelbase"] / 2):
        cx = x0 + (shape.z_nose - z) * scale
        r = radius * scale
        d.ellipse([cx - r, ground - 2 * r, cx + r, ground], fill=(22, 22, 22))
    n = 80
    outline = [px(i / n, shape.y_top(i / n)) for i in range(n + 1)]
    outline += [px(i / n, shape.y_bottom(i / n)) for i in range(n, -1, -1)]
    d.polygon(outline, fill=colour, outline=(30, 30, 30))
    mid = [px(i / n, (shape.y_top(i / n) + shape.y_bottom(i / n)) / 2) for i in range(2, n - 1)]
    d.line(mid, fill=stripe, width=6)
    d.text((size[0] * 0.05, size[1] * 0.80), "HUROSIKI  -  Honda Eco Mileage Challenge", font=_font(30), fill=(235, 235, 235))
    return img


# ---------------------------------------------------------------- 共通の付属ファイル

def write_collider(car_dir, lo, hi):
    """車体を包む箱のコライダー。戻り値: (中心, 大きさ)。"""
    # Kunos 製と同じ「ルート → ノード → メッシュ」の階層にする（メッシュをルート直下に置くと AC が落ちる）
    col_root = Node("FBX: collider.fbx", children=[
        Node("collider", children=[box_mesh("collider", 0, lo, hi)])])
    write_kn5(os.path.join(car_dir, "collider.kn5"), col_root, [Material("GL", "GL")])
    return (tuple((lo[k] + hi[k]) / 2 for k in range(3)), tuple(hi[k] - lo[k] for k in range(3)))


LOGO_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "logo.png")


def write_skin_and_ui(car_dir, skin_name, preview, colour, stripe):
    """影画像・スキンフォルダ（プレビューとリバリー色）・バッジを書き出す。戻り値: スキンフォルダ。"""
    shadow_image((512, 512), 28).save(os.path.join(car_dir, "body_shadow.png"))
    for i in range(4):
        shadow_image((64, 64), 6).save(os.path.join(car_dir, "tyre_%d_shadow.png" % i))

    skin_dir = os.path.join(car_dir, "skins", skin_name)
    os.makedirs(skin_dir, exist_ok=True)
    preview.convert("RGB").save(os.path.join(skin_dir, "preview.jpg"), quality=90)
    livery = Image.new("RGBA", (64, 64), colour + (255,))
    ImageDraw.Draw(livery).rectangle([0, 26, 64, 38], fill=stripe + (255,))
    livery.save(os.path.join(skin_dir, "livery.png"))

    # ブランドのバッジ（ui/badge.png。AC の車選択に出る）と車フォルダ直下の logo.png。
    # hurosiki/logo.png があればそれを使い、無ければ文字入りの青いバッジで代用する
    if os.path.exists(LOGO_PATH):
        badge = Image.open(LOGO_PATH).convert("RGB")
    else:
        badge = Image.new("RGB", (128, 128), (0, 90, 200))
        bd = ImageDraw.Draw(badge)
        bd.text((14, 34), "EMC", font=_font(44), fill=(255, 255, 255))
        bd.text((12, 86), "HUROSIKI", font=_font(18), fill=(255, 255, 255))
    os.makedirs(os.path.join(car_dir, "ui"), exist_ok=True)
    badge.save(os.path.join(car_dir, "ui", "badge.png"))
    badge.save(os.path.join(car_dir, "logo.png"))
    return skin_dir


# ---------------------------------------------------------------- スキャンモデル

SCAN_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scan_model")

# スポーク車輪（20 インチの自転車用リム。寸法は実車写真からの目安）[m]
RIM_RADIUS = 0.203       # ビード座の半径（tyres.ini の RIM_RADIUS と同じ）
HUB_FLANGE = 0.024       # ハブのフランジ半径
HUB_HALF_WIDTH = 0.028   # 車軸中心からフランジまで
SPOKES = 32
SPOKE_THICK = 0.0011     # スポークの半分の太さ
# 運転者の目の位置（車両座標: +X 前, +Y 左, +Z 上）。2026-12-12 にヘルメットを着けて乗った状態のスキャン
# （result_v9 の chassis2）の顔から決めた値（scan_model/meta.json の eye と同じ）: 顔の肌色の上端（z 0.40）から
# 1.5 cm 下、顔の前面（x 0.152）から 1.5 cm 内側、ヘルメットの左右の中心（y 0）。前輪軸の 0.663 m 後ろ。
# 以前の値 (0.131, 0, 0.373) は車内写真から合わせたもの
DRIVER_EYE = (0.137, 0.0, 0.385)
# カウル上カメラ（ダッシュカムの視点）。位置はレンズの中心（車両座標）で、頭の上のカウルの表面から約 3.2 cm 上。
# AC のダッシュカムは位置しか決められず、向きは車体と平行、画角は車内視点の FOV になる。
# 向きと画角は tools/cowl_view.py が録画を実車の見え方に直すときに使う。
# レンズ（COWL_CAMERA_LENS・COWL_CAMERA_FOV）は、もてぎの決勝（2026-10-25）の動画 REC_261025-123458-000120F.TS の
# 壁や支柱の直線と前輪のポッドの輪郭から求めた（tools/fit_cowl_camera.py）。
# 位置と向きは、12/12 の再スキャン（result_v9）の外板に、その 1 つ前の動画 REC_261025-122957-000119F.TS で合わせ直した
# （tools/refit_cowl_camera.py）: 下向きの角度は直線（12:32:40〜12:33:35）の消失点 23 枚の中央値（四分位 7.66〜7.79°）、
# 位置と yaw・roll は 130 枚から取った車体の輪郭（ずれの中央値 13 px）。以前の値（120F と result_v8 の外板から求めた
# (-0.208, 0.004, 0.553)、下へ 8.03°）を、カウルの v8→v9 の動きで移した (-0.228, 0.004, 0.570) は、輪郭が 25 px 上にずれていた
COWL_CAMERA = (-0.207, 0.005, 0.575)
COWL_CAMERA_ANGLES = (-0.77, -7.75, 0.96)   # yaw（左が正）・pitch（上が正）・roll（カメラの上が右へ傾くのが正）[deg]
COWL_CAMERA_FOV = (70.9, 40.9)              # 横・縦の画角 [deg]（樽型の歪みは軽いので、透視投影の画角として扱う）
COWL_CAMERA_LENS = (1475.0, 0.2219, -0.2295)  # 1920x1080 での焦点距離 [px] と歪み k1・k2（Kannala-Brandt）


def _ring_mesh(mesh, centre_r, half_r, half_w, nu, nv, ex=1.0):
    """車軸 = X の回転体（断面は超楕円）。ex>1 で断面が角ばる。"""
    base = len(mesh.vertices)
    for i in range(nu + 1):
        a = 2 * math.pi * i / nu
        ca, sa = math.cos(a), math.sin(a)
        for j in range(nv + 1):
            b = 2 * math.pi * j / nv
            cb, sb = math.cos(b), math.sin(b)
            e = 2.0 / (2.0 * ex)
            sx = math.copysign(abs(sb) ** e, sb)
            sr = math.copysign(abs(cb) ** e, cb)
            r = centre_r + half_r * sr
            mesh.add_vertex((half_w * sx, r * ca, r * sa),
                            (sb / half_w, cb * ca / half_r, cb * sa / half_r), (i / nu, j / nv))
    row = nv + 1
    for i in range(nu):
        for j in range(nv):
            a, b = base + i * row + j, base + (i + 1) * row + j
            mesh.add_quad(a, b, b + 1, a + 1)


def _disc_mesh(mesh, radius, x0, x1, n):
    """車軸 = X の円柱（両端に蓋）。"""
    for x, side in ((x0, -1.0), (x1, 1.0)):
        c = mesh.add_vertex((x, 0.0, 0.0), (side, 0.0, 0.0), (0.5, 0.5))
        ring = [mesh.add_vertex((x, radius * math.cos(2 * math.pi * i / n), radius * math.sin(2 * math.pi * i / n)),
                                (side, 0.0, 0.0), (0.5, 0.5)) for i in range(n)]
        for i in range(n):
            a, b = ring[i], ring[(i + 1) % n]
            mesh.add_tri(c, a, b) if side > 0 else mesh.add_tri(c, b, a)
    for i in range(n):
        a0, a1 = 2 * math.pi * i / n, 2 * math.pi * (i + 1) / n
        quad = []
        for a in (a0, a1):
            for x in (x0, x1):
                quad.append(mesh.add_vertex((x, radius * math.cos(a), radius * math.sin(a)),
                                            (0.0, math.cos(a), math.sin(a)), (0.5, 0.5)))
        mesh.add_quad(quad[0], quad[2], quad[3], quad[1])


def _spoke_mesh(mesh, p0, p1, t):
    """p0→p1 の細い四角柱。"""
    d = _sub(p1, p0)
    length = math.sqrt(_dot(d, d))
    d = tuple(c / length for c in d)
    ref = (1.0, 0.0, 0.0) if abs(d[0]) < 0.9 else (0.0, 1.0, 0.0)
    u = _cross(d, ref)
    lu = math.sqrt(_dot(u, u))
    u = tuple(c / lu for c in u)
    w = _cross(d, u)
    sides = [u, w, tuple(-c for c in u), tuple(-c for c in w)]
    for k in range(4):
        n0, n1 = sides[k], sides[(k + 1) % 4]
        corner = [tuple(p[i] + t * (n0[i] + n1[i]) for i in range(3)) for p in (p0, p1)]
        prev = sides[(k + 3) % 4]
        corner0 = [tuple(p[i] + t * (prev[i] + n0[i]) for i in range(3)) for p in (p0, p1)]
        a = mesh.add_vertex(corner0[0], n0, (0, 0))
        b = mesh.add_vertex(corner[0], n0, (1, 0))
        c = mesh.add_vertex(corner[1], n0, (1, 1))
        e = mesh.add_vertex(corner0[1], n0, (0, 1))
        mesh.add_quad(a, b, c, e)


def spoked_wheel(prefix, radius, width, mats, x_offset=0.0):
    """スポーク車輪のメッシュ（タイヤ・リム・ハブとスポーク）。車軸 = X、原点 = 車輪の中心。"""
    tyre = Mesh(prefix + "_tyre", mats["tyre"])
    section = (radius - RIM_RADIUS) / 2
    _ring_mesh(tyre, RIM_RADIUS + section, section, width / 2, 96, 16)
    rim = Mesh(prefix + "_rim", mats["metal"])
    _ring_mesh(rim, RIM_RADIUS - 0.006, 0.009, width * 0.32, 96, 12, ex=2.0)
    hub = Mesh(prefix + "_hub", mats["metal"])
    _disc_mesh(hub, 0.012, -HUB_HALF_WIDTH - 0.012, HUB_HALF_WIDTH + 0.012, 20)
    for side in (-1, 1):
        x = side * HUB_HALF_WIDTH
        _disc_mesh(hub, HUB_FLANGE + 0.004, x - 0.0015, x + 0.0015, 24)
    spokes = Mesh(prefix + "_spokes", mats["spoke"])
    rim_r = RIM_RADIUS - 0.012
    for i in range(SPOKES):
        side = 1 if i % 2 else -1
        a = 2 * math.pi * i / SPOKES
        # 交差組み（タンジェント組み）: ハブ側の角度をずらす
        lead = (1 if (i // 2) % 2 else -1) * 2 * math.pi * 3 / SPOKES
        h = a + lead
        p0 = (side * HUB_HALF_WIDTH, HUB_FLANGE * math.cos(h), HUB_FLANGE * math.sin(h))
        p1 = (side * width * 0.12, rim_r * math.cos(a), rim_r * math.sin(a))
        _spoke_mesh(spokes, p0, p1, SPOKE_THICK)
    parts = [tyre, rim, hub, spokes]
    if x_offset:
        for m in parts:
            m.vertices = [((p[0] + x_offset, p[1], p[2]), n, uv) for p, n, uv in m.vertices]
    for m in parts:
        m.cast_shadows = m is tyre
    return parts


# ドライバーの脚（車両座標: +X 前, +Y 左, +Z 上）。2026-12-12 にヘルメットを着けて乗った状態のスキャン
# （result_v9/merged/chassis2.ply から、車台 chassis.ply の面から 2 cm 以上離れた点）では、膝は x 0.90 で上端 0.34、
# すねは x 1.05 で 0.29、x 1.20 で 0.20、足先は x 1.25〜1.30 で 0.16〜0.17、脚の中心は左右 ±0.08〜0.10。
# ただしこのスキャンはカウルを外して撮ったので、脚がカウルを付けたときより高い（膝の上端が外板の内側に届く）。
# そこで前後の位置はスキャンのまま、高さは外板の内側から 2 cm 以上下げ、膝の頂部は車内写真の見え方に合わせた。
# 太ももの付け根側は腕と胴に隠れて測れないので、膝から座面へ向けて下ろした仮の形
LEG_HALF_SPACING = 0.09
LEG_PATH = [  # (x, 中心の高さ z, 横の半径, 縦の半径)
    (0.35, 0.165, 0.075, 0.070),   # 付け根（座面の上）
    (0.65, 0.220, 0.066, 0.060),
    (0.88, 0.255, 0.058, 0.055),   # 膝（頂部 = 0.31）
    (1.05, 0.215, 0.050, 0.050),
    (1.20, 0.150, 0.040, 0.040),   # 足首
]
FOOT = dict(x=1.26, z=0.115, rx=0.055, ry=0.048, rz=0.058)  # 靴（つま先は上向き）
LEG_COLOUR = (22, 29, 48)      # 濃い紺色のジーンズ
SHOE_COLOUR = (30, 30, 32)


def _spline(points, n):
    """Catmull-Rom で点列をなめらかにつなぐ。"""
    pts = [points[0]] + list(points) + [points[-1]]
    out = []
    for i in range(1, len(pts) - 2):
        p0, p1, p2, p3 = pts[i - 1], pts[i], pts[i + 1], pts[i + 2]
        for k in range(n):
            t = k / n
            out.append(tuple(0.5 * (2 * p1[j] + (-p0[j] + p2[j]) * t + (2 * p0[j] - 5 * p1[j] + 4 * p2[j] - p3[j]) * t * t
                                    + (-p0[j] + 3 * p1[j] - 3 * p2[j] + p3[j]) * t ** 3) for j in range(len(p1))))
    out.append(tuple(points[-1]))
    return out


def _to_ac(p):
    return (p[1], p[2], p[0])


def leg_meshes(mats, offset):
    """左右の脚（太もも・すね）と靴のメッシュ。offset: 置くノードの位置（AC 座標）。"""
    legs = Mesh("driver_legs", mats["legs"])
    shoes = Mesh("driver_shoes", mats["shoes"])
    seg = 24
    path = _spline(LEG_PATH, 12)
    for side in (1, -1):
        y0 = side * LEG_HALF_SPACING
        rings = []
        for i, (x, z, ry, rz) in enumerate(path):
            a = path[max(i - 1, 0)]
            b = path[min(i + 1, len(path) - 1)]
            dx, dz = b[0] - a[0], b[1] - a[1]
            ln = math.hypot(dx, dz)
            tx, tz = dx / ln, dz / ln          # 脚の向き（x-z 面内）
            nx, nz = -tz, tx                   # 断面の上方向
            ring = []
            for k in range(seg + 1):
                t = 2 * math.pi * k / seg
                c, s_ = math.cos(t), math.sin(t)
                p = (x + nx * rz * c, y0 + ry * s_, z + nz * rz * c)
                n = (nx * c / rz, s_ / ry, nz * c / rz)
                # 織り目は約 5 cm ごとに繰り返す（周方向 8 回、長さ方向 20 回）
                ring.append(legs.add_vertex(p, n, (8 * k / seg, 20 * i / len(path))))
            rings.append(ring)
        for i in range(len(rings) - 1):
            for k in range(seg):
                a, b = rings[i][k], rings[i][k + 1]
                c, d = rings[i + 1][k + 1], rings[i + 1][k]
                legs.add_quad(a, d, c, b)
        # 靴（楕円体）
        f = FOOT
        base = len(shoes.vertices)
        nu, nv = 20, 12
        for i in range(nv + 1):
            th = math.pi * i / nv
            for k in range(nu + 1):
                ph = 2 * math.pi * k / nu
                d = (math.sin(th) * math.cos(ph), math.sin(th) * math.sin(ph), math.cos(th))
                shoes.add_vertex((f["x"] + f["rx"] * d[0], y0 + f["ry"] * d[1], f["z"] + f["rz"] * d[2]),
                                 (d[0] / f["rx"], d[1] / f["ry"], d[2] / f["rz"]), (k / nu, i / nv))
        for i in range(nv):
            for k in range(nu):
                a = base + i * (nu + 1) + k
                shoes.add_quad(a, a + nu + 1, a + nu + 2, a + 1)
    # 車両座標 → AC 座標、ノードの位置を引く
    for m in (legs, shoes):
        m.vertices = [(tuple(q - o for q, o in zip(_to_ac(p), offset)), _to_ac(n), uv) for p, n, uv in m.vertices]
        m.cast_shadows = False
    return [legs, shoes]


def _denim_png(size=64):
    """ジーンズの綾織りの細かい斜めの筋（濃い紺色）。"""
    img = Image.new("RGB", (size, size))
    px = img.load()
    for y in range(size):
        for x in range(size):
            k = 1.0 + (0.06 if (x + y) % 4 < 2 else -0.04) + 0.03 * math.sin(x * 1.7 + y * 0.9)
            px[x, y] = tuple(min(255, int(c * k)) for c in LEG_COLOUR)
    return png_bytes(img)


def _solid_png(rgb, size=8):
    return png_bytes(Image.new("RGB", (size, size), rgb))


def _load_part(name):
    """scan_model の部品を AC の座標（X=左, Y=上, Z=前）に直して読む。"""
    import numpy as np
    d = np.load(os.path.join(SCAN_DIR, name + ".npz"))
    v, n = d["v"], d["n"]
    pos = np.stack([v[:, 1], v[:, 2], v[:, 0]], 1)   # 車両座標 (+X 前, +Y 左, +Z 上) → AC
    nrm = np.stack([n[:, 1], n[:, 2], n[:, 0]], 1)
    uv = d["uv"].copy()
    uv[:, 1] = 1 - uv[:, 1]                          # kn5 の v は上から下
    return pos, nrm, uv, d["f"], str(d["mat"])


WINDSCREEN_MIN_AHEAD = 0.32  # 視点よりこれだけ前（m）にあるガラスをフロントガラスとみなす


def _windscreen_tris(glass, eyes):
    """キャノピーのうち、フロントガラスにする三角形（車内側を向いた前の面）の真偽配列。

    ガラスは外向きと内向きの面が重なった 2 層。CSP は ksWindscreen のメッシュに雨の水滴を描くので、
    車内から見える内向きの面だけを選ぶ（外向きの面まで含めると水滴が 2 重に描かれる）。
    """
    import numpy as np
    pos, _, _, tri, _ = glass
    ahead = pos[np.asarray(tri)].mean(1)[:, 2] > eyes[2] + WINDSCREEN_MIN_AHEAD
    return _inward_tris(glass, eyes) & ahead


RAIN_FILM_OFFSET = 0.004  # 水膜の層をガラスの内側の面から車内側へずらす距離（m）。重なって表示がちらつかないように
RAIN_FILM_TILE = 0.15     # 水滴の法線マップ 1 枚が覆う大きさ（m）
CAR_EXTENSION_DIR = os.path.join(os.path.dirname(SCAN_DIR), "car_extension")


def _raindrop_normal_png(size=1024, seed=7, flatness=0.35):
    """ガラス一面に付いた細かい水滴の法線マップ（継ぎ目なく並べられる）。CSP のガラスのシェーダーがこれで景色を屈折させる。

    1 枚 RAIN_FILM_TILE（0.15 m）四方で、水滴の半径は 0.2〜0.9 mm。約 26% の面積を覆う。
    細かい水滴は走行風でも振動でも動かないので、ここに描いておく。動く大きめの水滴は、rain_film.lua が
    これを下地にして描き足す（CSP が無いときや雨の降り始めは、この模様だけが見える）。
    flatness: 水滴の高さ（半径に対する比）。ガラスの水滴は半球より平たい。
    """
    import numpy as np
    rng = np.random.default_rng(seed)
    h = np.zeros((size, size), np.float32)
    for count, rmin, rmax in ((9000, 1.5, 3.5), (1500, 3.5, 6)):  # (個数, 半径の範囲 px)
        for _ in range(count):
            r = rng.uniform(rmin, rmax)
            ax, ay = r * rng.uniform(0.8, 1.25, 2)  # 少し楕円にする
            cx, cy = rng.uniform(0, size, 2)
            xs = np.arange(int(cx - ax) - 1, int(cx + ax) + 2)
            ys = np.arange(int(cy - ay) - 1, int(cy + ay) + 2)
            d2 = ((xs - cx) / ax)[None, :] ** 2 + ((ys - cy) / ay)[:, None] ** 2
            dome = (np.sqrt(np.maximum(1 - d2, 0)) * r * flatness).astype(np.float32)
            area = np.ix_(ys % size, xs % size)  # 端を越えた分は反対側に回す（継ぎ目をなくす）
            h[area] = np.maximum(h[area], dome)
    gx = (np.roll(h, -1, 1) - np.roll(h, 1, 1)) / 2
    gy = (np.roll(h, -1, 0) - np.roll(h, 1, 0)) / 2
    n = np.dstack([-gx, -gy, np.ones_like(h)])
    n /= np.linalg.norm(n, axis=2, keepdims=True)
    # アルファは 0。CSP の無い AC の ksPerPixelNM は、この法線マップのアルファで層の不透明さを決めるらしく、
    # 255 のままだと水膜の層が白い板になって窓の外が見えなくなる（CSP では rain_film.lua が描き直すので関係しない）
    rgba = np.dstack([(n * 0.5 + 0.5) * 255, np.zeros_like(h)]).astype(np.uint8)
    return png_bytes(Image.fromarray(rgba, "RGBA"))


def _inward_tris(glass, eyes):
    """ガラスのうち車内側を向いた三角形の真偽配列（車内から見える面）。"""
    import numpy as np
    pos, nrm, _, tri, _ = glass
    tri = np.asarray(tri)
    to_face = pos[tri].mean(1) - np.asarray(eyes)
    return (to_face * nrm[tri].mean(1)).sum(1) < 0


def _rain_film_part(glass, eyes):
    """水膜の層: キャノピーの車内側の面を、法線の向き（車内側）へ少しずらした複製。

    UV はスキャンのものを使わず、位置から作り直す（水滴の大きさがどこでも同じになるように）。
    頂点ごとに法線がいちばん向いている軸を選び、残りの 2 軸の座標を RAIN_FILM_TILE で割って UV にする。
    """
    import numpy as np
    pos, nrm, _, tri, _ = glass
    tri = np.asarray(tri)[_inward_tris(glass, eyes)]
    moved = pos.copy()
    used = np.unique(tri)
    moved[used] += nrm[used] * RAIN_FILM_OFFSET
    axis = np.abs(nrm).argmax(1)
    plane = np.array([[2, 1], [0, 2], [0, 1]])[axis]  # X 向き → (Z, Y)、Y 向き → (X, Z)、Z 向き → (X, Y)
    rows = np.arange(len(pos))[:, None]
    uv = (moved[rows, plane] / RAIN_FILM_TILE).astype(np.float32)
    return moved, nrm, uv, tri, "rain_film"


def _raindrop_sprite_png(size=128, flatness=0.35):
    """水滴 1 粒の法線マップ（RGBA）。rain_film.lua がこれを並べてキャノピーの法線マップを描き直す。

    色は法線（_raindrop_normal_png と同じ符号化）、アルファは水滴の形（縁は 1 px ほどぼかす）。
    """
    import numpy as np
    c = (np.arange(size) + 0.5) / size * 2 - 1
    x, y = np.meshgrid(c, c)
    d2 = x * x + y * y
    h = np.sqrt(np.maximum(1 - d2, 0)) * flatness
    # 高さの勾配（半径 1 あたり）から法線を作る
    with np.errstate(divide="ignore", invalid="ignore"):
        k = np.where(d2 < 1, -flatness / np.sqrt(np.maximum(1 - d2, 1e-4)), 0) * (h > 0)
    n = np.dstack([-(k * x), -(k * y), np.ones_like(h)])
    n /= np.linalg.norm(n, axis=2, keepdims=True)
    alpha = np.clip((1 - np.sqrt(d2)) * size / 2, 0, 1)
    rgba = np.dstack([(n * 0.5 + 0.5) * 255, alpha * 255]).astype(np.uint8)
    return png_bytes(Image.fromarray(rgba, "RGBA"))


def _copy_car_extension(car_dir):
    """CSP 用の設定とスクリプト（car_extension/）を車両フォルダの extension/ に複製し、水滴の画像を書き出す。"""
    dst = os.path.join(car_dir, "extension")
    os.makedirs(dst, exist_ok=True)
    for name in sorted(os.listdir(CAR_EXTENSION_DIR)):
        with open(os.path.join(CAR_EXTENSION_DIR, name), "rb") as src, open(os.path.join(dst, name), "wb") as out:
            out.write(src.read())
    with open(os.path.join(dst, "raindrop_nm.png"), "wb") as out:
        out.write(_raindrop_sprite_png())


# 外板の色。スキャンのテクスチャは青が水色寄り（色相 208°）で、上面の黄色い帯は映り込みで白く飛んでいる。
# そこで、スキャンの青を実車の青に置き換え、動画から拾った所（scan_model/paint_video.png、tools/paint_from_video.py）を塗る。
# 青は、ピットで真横から撮った写真（Pixel 7a、蛍光灯の下。灰色の床が無彩色に写っている）の、光の当たった側面の色
# （色相 220°、彩度 0.89、明度 0.60）。車載動画（ドライブレコーダー）では色相 234° の紫寄りに写るが、写真の方を正とした。
# 黄色は車載動画の色（色相 65° の蛍光ぎみの黄色）
PAINT_BLUE = (18, 61, 153)       # 塗装の青（AC の下地の色）
PAINT_YELLOW = (199, 209, 84)    # 黄色い帯
SCAN_BLUE_HUE = (0.47, 0.75)     # スキャンのテクスチャで「青」とみなす色相の範囲（水色・青緑の埋め色を含む。緑の唐草は含まない）
# 上面の中心の帯（UV の u の範囲 = 頭の後ろ x≈-1.0 m から風防 x≈0.6 m、v は 0.5 からの幅）。スキャンでは
# 映り込みが白いすじになっている。車載動画で見える範囲は青と黄色だけなので、ここの白っぽい画素は青にする
TOP_CLEAN = ((0.15, 0.68), 0.07)


def _rgb_to_hsv(a):
    import numpy as np
    mx, mn = a.max(-1), a.min(-1)
    d = mx - mn + 1e-9
    r, g, b = a[..., 0], a[..., 1], a[..., 2]
    h = np.where(mx == r, ((g - b) / d) % 6, np.where(mx == g, (b - r) / d + 2, (r - g) / d + 4)) / 6
    return h, np.where(mx > 0, (mx - mn) / (mx + 1e-9), 0), mx


def _hsv_to_rgb(h, s, v):
    import numpy as np
    i = np.floor(h * 6) % 6
    f = h * 6 - np.floor(h * 6)
    p, q, t = v * (1 - s), v * (1 - s * f), v * (1 - s * (1 - f))
    out = np.zeros(h.shape + (3,))
    for k, (r, g, b) in enumerate(((v, t, p), (q, v, p), (p, v, t), (p, q, v), (t, p, v), (v, p, q))):
        m = i == k
        out[m] = np.stack([r[m], g[m], b[m]], -1)
    return out


def paint_texture():
    """外板のテクスチャ: スキャンの青を実車の青に置き換え、動画から拾った黄色い帯と青を塗る。"""
    import numpy as np
    img = np.asarray(Image.open(os.path.join(SCAN_DIR, "paint.png")).convert("RGB"), dtype=np.float64) / 255
    h, s, v = _rgb_to_hsv(img)
    th, ts, tv = _rgb_to_hsv(np.array(PAINT_BLUE, dtype=np.float64) / 255)
    lo, hi = SCAN_BLUE_HUE
    # 青の範囲の中は置き換え、範囲の端 0.03 は元の色へなめらかに戻す。白っぽい所（彩度の低い所）は弱める
    w = np.clip(np.minimum(h - lo, hi - h) / 0.03, 0, 1) * np.clip((s - 0.12) / 0.15, 0, 1)
    # スキャンの青は、写った所の鮮やかな青と、写らなかった所を埋めたくすんだ青緑とで明るさ・彩度の幅が大きい。
    # 中央値を塗装の青に合わせ、ばらつきは 0.3 乗に縮める（スキャンの陰影の焼き込みも弱まる）
    core = w > 0.99
    s50 = np.median(s[core]) if core.any() else ts
    v50 = np.median(v[core]) if core.any() else tv
    new = _hsv_to_rgb(np.full_like(h, th), np.clip(ts * (np.maximum(s, 1e-3) / s50) ** 0.3, 0, 1),
                      np.clip(tv * (np.maximum(v, 1e-3) / v50) ** 0.3, 0, 1))
    out = img * (1 - w[..., None]) + new * w[..., None]
    (u0, u1), dv = TOP_CLEAN
    hh, ww = h.shape
    uu = (np.arange(ww) + 0.5) / ww
    vv = 1 - (np.arange(hh) + 0.5) / hh
    band = ((uu > u0) & (uu < u1))[None, :] & (np.abs(vv - 0.5) < dv)[:, None]
    white = band * np.clip((0.35 - s) / 0.1, 0, 1) * np.clip((v - 0.45) / 0.1, 0, 1)
    out = out * (1 - white[..., None]) + np.array(PAINT_BLUE) / 255 * white[..., None]
    path = os.path.join(SCAN_DIR, "paint_video.png")
    if os.path.exists(path):
        mask = np.asarray(Image.open(path).convert("RGB").resize(out.shape[1::-1], Image.BILINEAR), dtype=np.float64) / 255
        for ch, col in ((2, PAINT_BLUE), (0, PAINT_YELLOW)):
            a = mask[..., ch:ch + 1]
            out = out * (1 - a) + np.array(col) / 255 * a
    return png_bytes(Image.fromarray((out * 255 + 0.5).astype(np.uint8)))


def scan_preview(size=(1022, 575)):
    """プレビュー画像: scan_model.py が描いた画像があればそれを、無ければ外板テクスチャを縮めたもの。"""
    path = os.path.join(SCAN_DIR, "preview.jpg")
    if os.path.exists(path):
        return Image.open(path).convert("RGB").resize(size)
    img = Image.new("RGB", size, (70, 80, 90))
    paint = Image.open(os.path.join(SCAN_DIR, "paint.png")).convert("RGB")
    paint.thumbnail((size[0], size[1]))
    img.paste(paint, ((size[0] - paint.width) // 2, (size[1] - paint.height) // 2))
    return img


def build_scan(car_dir, car_id, spec, radius, tyre_width, rear_track):
    """実車スキャンから作った scan_model/ を使う車体。"""
    import json
    from kn5_writer import ArrayMesh, split_arrays

    with open(os.path.join(SCAN_DIR, "meta.json")) as f:
        meta = json.load(f)
    half_wb = spec["wheelbase"] / 2
    half_track = spec["front_track"] / 2

    base = {"ksAmbient": 0.4, "ksDiffuse": 0.5, "ksSpecular": 0.1, "ksSpecularEXP": 20,
            "ksEmissive": 0.0, "ksAlphaRef": 0.0}
    refl = {"fresnelC": 0.06, "fresnelEXP": 3.0, "fresnelMaxLevel": 0.45, "isAdditive": 0.0}
    textures = {}
    mats = {}
    materials = []

    def material(key, shader, props, image_bytes, tex_name, alpha_blend=False):
        textures[tex_name] = image_bytes
        mats[key] = len(materials)
        materials.append(Material("hurosiki_" + key, shader, props, {"txDiffuse": tex_name}, alpha_blend=alpha_blend))

    def scan_png(name):
        with open(os.path.join(SCAN_DIR, name), "rb") as f:
            return f.read()

    # 塗装: 光沢のある青（映り込みあり）。内側: つや消しのカーボン。車内: スキャンの色
    material("paint", "ksPerPixelReflection",
             dict(base, ksAmbient=0.45, ksDiffuse=0.55, ksSpecular=0.35, ksSpecularEXP=50, **refl),
             paint_texture(), "hurosiki_paint.png")
    # カウルの内側のカーボンは光を返しにくい黒（車内写真のつや消しの CFRP）
    material("carbon", "ksPerPixel", dict(base, ksAmbient=0.22, ksDiffuse=0.28, ksSpecular=0.06, ksSpecularEXP=15),
             scan_png("carbon.png"), "hurosiki_carbon.png")
    material("glass", "ksPerPixel", dict(base, ksAmbient=0.3, ksDiffuse=0.2, ksSpecular=0.8, ksSpecularEXP=120),
             scan_png("glass.png"), "hurosiki_glass.png", alpha_blend=True)
    # 前のガラスの車内側: CSP の Rain FX は ksWindscreen のメッシュをフロントガラスとして扱い、水滴を描く。
    # Kunos の車（abarth500 の INT_Vetro）と同じく、車内から見える面だけをこのシェーダーにする
    material("windscreen", "ksWindscreen",
             dict(base, ksAmbient=0.45, ksDiffuse=0.45, ksSpecular=1.0, ksSpecularEXP=10, ksAlphaRef=0.5),
             scan_png("glass.png"), "hurosiki_glass.png", alpha_blend=True)
    # 水膜: キャノピーの内側に重ねる層。CSP があると car_extension/ext_config.ini でガラスのシェーダーに置き換わり、
    # 水滴の法線マップで景色を屈折させてぼかす（強さは rain_film.lua が雨に合わせて変える）。
    # CSP が無いときは、透明なテクスチャのまま何も見えない
    material("rain_film", "ksPerPixelNM", dict(base, ksAmbient=0.6, ksDiffuse=0.4, ksSpecular=0.0, ksSpecularEXP=1),
             png_bytes(Image.new("RGBA", (8, 8), (255, 255, 255, 0))), "hurosiki_rain_film.png", alpha_blend=True)
    textures["hurosiki_raindrops_nm.png"] = _raindrop_normal_png()
    materials[mats["rain_film"]].textures["txNormal"] = "hurosiki_raindrops_nm.png"
    material("cockpit", "ksPerPixel", dict(base, ksSpecular=0.05),
             scan_png("cockpit.png"), "hurosiki_cockpit.png")
    material("tyre", "ksPerPixel", dict(base, ksAmbient=0.3, ksDiffuse=0.35, ksSpecular=0.05),
             _solid_png((22, 22, 22)), "hurosiki_tyre.png")
    material("metal", "ksPerPixelReflection",
             dict(base, ksAmbient=0.4, ksDiffuse=0.45, ksSpecular=0.8, ksSpecularEXP=80,
                  **dict(refl, fresnelC=0.3, fresnelMaxLevel=0.7)),
             _solid_png((200, 202, 205)), "hurosiki_metal.png")
    material("spoke", "ksPerPixel", dict(base, ksSpecular=0.6, ksSpecularEXP=60),
             _solid_png((185, 188, 192)), "hurosiki_spoke.png")
    # 脚: 窓から日が差しても白っぽく光らないよう、拡散光を抑えて照り返しは無くす
    material("legs", "ksPerPixel", dict(base, ksAmbient=0.26, ksDiffuse=0.26, ksSpecular=0.0, ksSpecularEXP=1),
             _denim_png(), "hurosiki_legs.png")
    material("shoes", "ksPerPixel", dict(base, ksAmbient=0.3, ksDiffuse=0.4, ksSpecular=0.15, ksSpecularEXP=30),
             _solid_png(SHOE_COLOUR), "hurosiki_shoes.png")

    def meshes(part, data=None, name=None):
        pos, nrm, uv, tri, mat = data if data is not None else _load_part(part)
        if data is not None:
            # 三角形の一部だけを渡されたときは、使う頂点だけに詰める（余分な頂点で細かく分割されないように）
            import numpy as np
            used, tri = np.unique(tri, return_inverse=True)
            tri = tri.reshape(-1, 3)
            pos, nrm, uv = pos[used], nrm[used], uv[used]
        out = []
        for i, (p, n, t, f) in enumerate(split_arrays(pos, nrm, uv, tri)):
            m = ArrayMesh("%s_%d" % (name or part, i), mats[mat], p, n, t, f)
            if mat in ("glass", "windscreen", "rain_film"):
                m.transparent = True
                m.cast_shadows = False
            if part == "cockpit":
                m.cast_shadows = False
            out.append(m)
        return out, pos

    root = Node(car_id)
    body = root.add(Node("BODY"))
    skin, skin_pos = meshes("skin")
    for part in ("skin_inner", "skin_rim"):
        body.children += meshes(part)[0]
    body.children += skin
    ex, ey, ez = DRIVER_EYE
    eyes = (ey, ez, ex)
    glass = _load_part("glass")
    front = _windscreen_tris(glass, eyes)
    g_pos, g_nrm, g_uv, g_tri, _ = glass
    body.children += meshes("glass", (g_pos, g_nrm, g_uv, g_tri[~front], "glass"))[0]
    body.children += meshes("glass", (g_pos, g_nrm, g_uv, g_tri[front], "windscreen"), "windscreen")[0]
    body.children += meshes("glass", _rain_film_part(glass, eyes), "rain_film")[0]
    _copy_car_extension(car_dir)

    wheels = {
        "LF": (half_track, half_wb, 0.0, True),
        "RF": (-half_track, half_wb, 0.0, True),
        # 後輪は物理上2輪（極小トレッド）だが、見た目は中央の1輪だけ描く
        "LR": (rear_track / 2, -half_wb, -rear_track / 2, True),
        "RR": (-rear_track / 2, -half_wb, 0.0, False),
    }
    for key, (x, z, mesh_dx, visible) in wheels.items():
        node = root.add(Node("WHEEL_" + key, (x, radius, z)))
        if visible:
            node.children += spoked_wheel("wheel_" + key, radius, tyre_width, mats, mesh_dx)
        root.add(Node("SUSP_" + key, (x, radius, z)))

    # 車内の物は車内視点（COCKPIT_HR）だけに置く。外からは窓越しに暗く見えるだけなので省く
    # 車両座標 (+X 前, +Y 左, +Z 上) → AC (X=左, Y=上, Z=前)。DRIVEREYES はモデルの座標のまま（eyes は上で計算済み）
    cockpit = (0.0, 0.30, -0.10)
    hr = root.add(Node("COCKPIT_HR", cockpit, [Node("STEER_HR", (0.0, 0.05, 0.25))]))
    cock_meshes = meshes("cockpit")[0]
    for m in cock_meshes:
        m.pos = m.pos - [[cockpit[0], cockpit[1], cockpit[2]]]
    hr.children += cock_meshes
    # ドライバーは AC では隠しているが、車内視点では膝が正面の開口の下側を遮るので脚だけ置く
    hr.children += leg_meshes(mats, cockpit)
    root.add(Node("COCKPIT_LR", cockpit, [Node("STEER_LR", (0.0, 0.05, 0.25))]))
    write_kn5(os.path.join(car_dir, car_id + ".kn5"), root, materials, textures)

    # コライダー: 外板の外接箱（地面に擦らないよう下面は少し上げる）
    lo = skin_pos.min(0)
    hi = skin_pos.max(0)
    col_lo = (float(lo[0]), max(float(lo[1]), spec["ground_clearance"]) + 0.03, float(lo[2]))
    col_hi = (float(hi[0]), float(hi[1]), float(hi[2]))
    centre, size = write_collider(car_dir, col_lo, col_hi)

    write_skin_and_ui(car_dir, "00_blue", scan_preview(), PAINT_BLUE, PAINT_YELLOW)

    return {
        "z_nose": float(hi[2]),
        "z_tail": float(lo[2]),
        "collider_centre": centre,
        "collider_size": size,
        "cockpit": cockpit,
        "eyes": eyes,
        "skin": "00_blue",
        "skin_name": "Blue",
    }


# ---------------------------------------------------------------- 出力

def build(car_dir, car_id, spec, radius, tyre_width, rear_track):
    """車両フォルダに kn5・影画像・スキンを書き出す。戻り値は他の ini で使う寸法。

    scan_model/（scan_model.py が実車スキャンから作ったモデル）があればそれを使い、
    無ければ仕様書の寸法から作った簡易形状にする。
    """
    if os.path.exists(os.path.join(SCAN_DIR, "meta.json")):
        return build_scan(car_dir, car_id, spec, radius, tyre_width, rear_track)
    return build_simple(car_dir, car_id, spec, radius, tyre_width, rear_track)


def build_simple(car_dir, car_id, spec, radius, tyre_width, rear_track):
    """仕様書の寸法から作った簡易形状の車体。"""
    shape = Shape(spec)
    half_wb = spec["wheelbase"] / 2
    half_track = spec["front_track"] / 2

    body_png = "hurosiki_body.png"
    wheel_png = "hurosiki_wheel.png"
    props = {"ksAmbient": 0.35, "ksDiffuse": 0.45, "ksSpecular": 0.25, "ksSpecularEXP": 40,
             "ksEmissive": 0.0, "ksAlphaRef": 0.0}
    materials = [
        Material("hurosiki_body", "ksPerPixel", props, {"txDiffuse": body_png}),
        Material("hurosiki_wheel", "ksPerPixel", dict(props, ksSpecular=0.1), {"txDiffuse": wheel_png}),
    ]
    textures = {body_png: png_bytes(body_texture()), wheel_png: png_bytes(wheel_texture())}

    root = Node(car_id)
    root.add(Node("BODY", children=[body_mesh(shape, 0)]))
    wheels = {
        "LF": (half_track, half_wb, 0.0, True),
        "RF": (-half_track, half_wb, 0.0, True),
        # 後輪は物理上2輪（極小トレッド）だが、見た目は中央の1輪だけ描く
        "LR": (rear_track / 2, -half_wb, -rear_track / 2, True),
        "RR": (-rear_track / 2, -half_wb, 0.0, False),
    }
    for key, (x, z, mesh_dx, visible) in wheels.items():
        node = root.add(Node("WHEEL_" + key, (x, radius, z)))
        if visible:
            node.add(wheel_mesh("tyre_" + key, radius, tyre_width, 1, mesh_dx))
        root.add(Node("SUSP_" + key, (x, radius, z)))
    # 操作系のダミー（視点とステアリングアニメーションの基準）
    cockpit = (0.0, 0.30, -0.10)
    for suffix in ("HR", "LR"):
        root.add(Node("COCKPIT_" + suffix, cockpit, [Node("STEER_" + suffix, (0.0, 0.05, 0.25))]))
    write_kn5(os.path.join(car_dir, car_id + ".kn5"), root, materials, textures)

    # コライダー（車体を包む箱。地面に擦らないよう下面は少し上げる）
    col_lo = (-spec["width"] / 2, spec["ground_clearance"] + 0.03, shape.z(1.0))
    col_hi = (spec["width"] / 2, spec["height"], shape.z_nose)
    col_centre, col_size = write_collider(car_dir, col_lo, col_hi)

    # スキン（テクスチャを同名ファイルで置くと差し替えられる）
    skin_dir = write_skin_and_ui(car_dir, "00_white", side_view(spec, radius), (245, 245, 245), (0, 90, 200))
    body_texture().save(os.path.join(skin_dir, body_png))

    return {
        "z_nose": shape.z_nose,
        "z_tail": shape.z(1.0),
        "collider_centre": col_centre,
        "collider_size": col_size,
        "cockpit": cockpit,
        "skin": "00_white",
        "skin_name": "White",
    }


if __name__ == "__main__":
    from emc_common import BUILD_DIR, load_params
    p = load_params()
    out = os.path.join(BUILD_DIR, p["car_id"])
    os.makedirs(out, exist_ok=True)
    info = build(out, p["car_id"], p["spec"], p["identified"]["tyre_radius"],
                 p["spec"]["tyre_width"], p["assumed"]["rear_track_physics"])
    print(info)
