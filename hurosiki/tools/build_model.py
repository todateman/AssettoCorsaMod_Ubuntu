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


# ---------------------------------------------------------------- 出力

def build(car_dir, car_id, spec, radius, tyre_width, rear_track):
    """車両フォルダに kn5・影画像・スキンを書き出す。戻り値は他の ini で使う寸法。"""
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
    # Kunos 製と同じ「ルート → ノード → メッシュ」の階層にする（メッシュをルート直下に置くと AC が落ちる）
    col_root = Node("FBX: collider.fbx", children=[
        Node("collider", children=[box_mesh("collider", 0, col_lo, col_hi)])])
    write_kn5(os.path.join(car_dir, "collider.kn5"), col_root, [Material("GL", "GL")])

    # 影画像
    shadow_image((512, 512), 28).save(os.path.join(car_dir, "body_shadow.png"))
    for i in range(4):
        shadow_image((64, 64), 6).save(os.path.join(car_dir, "tyre_%d_shadow.png" % i))

    # スキン（テクスチャを同名ファイルで置くと差し替えられる）
    skin_dir = os.path.join(car_dir, "skins", "00_white")
    os.makedirs(skin_dir, exist_ok=True)
    body_texture().save(os.path.join(skin_dir, body_png))
    side_view(spec, radius).save(os.path.join(skin_dir, "preview.jpg"), quality=90)
    livery = Image.new("RGBA", (64, 64), (245, 245, 245, 255))
    ImageDraw.Draw(livery).rectangle([0, 26, 64, 38], fill=(0, 90, 200, 255))
    livery.save(os.path.join(skin_dir, "livery.png"))

    # バッジ・ロゴ
    badge = Image.new("RGB", (128, 128), (0, 90, 200))
    bd = ImageDraw.Draw(badge)
    bd.text((14, 34), "EMC", font=_font(44), fill=(255, 255, 255))
    bd.text((12, 86), "HUROSIKI", font=_font(18), fill=(255, 255, 255))
    os.makedirs(os.path.join(car_dir, "ui"), exist_ok=True)
    badge.save(os.path.join(car_dir, "ui", "badge.png"))
    badge.save(os.path.join(car_dir, "logo.png"))

    return {
        "z_nose": shape.z_nose,
        "z_tail": shape.z(1.0),
        "collider_centre": tuple((col_lo[k] + col_hi[k]) / 2 for k in range(3)),
        "collider_size": tuple(col_hi[k] - col_lo[k] for k in range(3)),
        "cockpit": cockpit,
    }


if __name__ == "__main__":
    from emc_common import BUILD_DIR, load_params
    p = load_params()
    out = os.path.join(BUILD_DIR, p["car_id"])
    os.makedirs(out, exist_ok=True)
    info = build(out, p["car_id"], p["spec"], p["identified"]["tyre_radius"],
                 p["spec"]["tyre_width"], p["assumed"]["rear_track_physics"])
    print(info)
