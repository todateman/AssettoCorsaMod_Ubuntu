"""kn5 を Blender で描画して確認する（車体の組み上がり・車内視点・プレビュー画像）。

使い方: blender -b -P tools/render_kn5.py -- <kn5> <出力フォルダ> [視点名,...]
  視点名: side, persp_fl, persp_rr, persp_front, wheel_close, eye_fwd, eye_left, eye_photo, eye_photo_l, eye_photo_r, preview
  preview は選択画面用（1022x575）。scan_model/preview.jpg に置くと build_model.py がスキンのプレビューに使う。
  eye_* は kn5 と同じ車両フォルダの data/car.ini の DRIVEREYES から見る（無ければ scan_model/meta.json の eye）。
  eye_photo* は車内写真（Pixel 7a の超広角、35 mm 換算 14 mm、4:3）と同じ画角で、正面・左前・右前を見る。
  写真と並べて、窓・前輪の覆い・膝の見え方を比べる（写真のカメラは目と同じ位置ではないので目安）。
"""
import json
import os
import struct
import sys
import tempfile

import bpy
import mathutils
import numpy as np

argv = sys.argv[sys.argv.index("--") + 1:]
path, outdir = argv[0], argv[1]
only = argv[2].split(",") if len(argv) > 2 else None
meta_path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scan_model", "meta.json")
eye = json.load(open(meta_path))["eye"] if os.path.exists(meta_path) else [0.13, 0.0, 0.35]
car_ini = os.path.join(os.path.dirname(os.path.abspath(path)), "data", "car.ini")
if os.path.exists(car_ini):
    for line in open(car_ini, encoding="utf-8"):
        if line.startswith("DRIVEREYES="):
            ax, ay, az = (float(t) for t in line.split("=")[1].split(";")[0].split(","))
            eye = [az, ax, ay]  # AC (X=左, Y=上, Z=前) → 車両座標

data = open(path, "rb").read()
pos = 0


def rd(fmt):
    global pos
    r = struct.unpack_from("<" + fmt, data, pos)
    pos += struct.calcsize("<" + fmt)
    return r


def rs():
    global pos
    n, = rd("i")
    s = data[pos:pos + n].decode()
    pos += n
    return s


assert data[:6] == b"sc6969"
pos = 6
rd("i")
bpy.ops.wm.read_factory_settings(use_empty=True)
tmp = tempfile.mkdtemp()
images = {}
for _ in range(rd("i")[0]):
    rd("i")
    name = rs()
    n, = rd("i")
    p = os.path.join(tmp, name)
    open(p, "wb").write(data[pos:pos + n])
    pos += n
    images[name] = bpy.data.images.load(p)
mats = []
for _ in range(rd("i")[0]):
    name = rs()
    rs()
    blend, _, _ = rd("BBi")
    for _ in range(rd("i")[0]):
        rs()
        rd("f")
        pos += 36
    tex = None
    for _ in range(rd("i")[0]):
        rs()
        rd("i")
        tex = rs()
    m = bpy.data.materials.new(name)
    m.use_nodes = True
    t = m.node_tree.nodes.new("ShaderNodeTexImage")
    t.image = images[tex]
    m.node_tree.links.new(t.outputs[0], m.node_tree.nodes["Principled BSDF"].inputs[0])
    if blend:
        m.diffuse_color = (0.12, 0.14, 0.18, 0.4)
    mats.append(m)
scene = bpy.context.scene


def read_node(parent):
    """ノードを読み、メッシュを車両座標（+X 前, +Y 左, +Z 上）に直して置く。"""
    global pos
    kind, = rd("i")
    name = rs()
    if kind == 1:
        nch, _ = rd("iB")
        world = np.array(rd("16f")).reshape(4, 4) @ parent  # 行ベクトルの規約
        for _ in range(nch):
            read_node(world)
        return
    rd("iB")
    rd("BBB")
    nv, = rd("i")
    a = np.frombuffer(data, "<f4", nv * 11, pos).reshape(nv, 11)
    pos += nv * 44
    ni, = rd("i")
    idx = np.frombuffer(data, "<u2", ni, pos).reshape(-1, 3)
    pos += ni * 2
    mid, = rd("i")
    rd("i")
    rd("ff")
    rd("4f")
    rd("B")
    p = np.c_[a[:, :3], np.ones(nv)] @ parent
    n = a[:, 3:6] @ parent[:3, :3]
    me = bpy.data.meshes.new(name)
    me.from_pydata(p[:, [2, 0, 1]].tolist(), [], idx.astype(int).tolist())
    uv = a[:, 6:8].copy()
    uv[:, 1] = 1 - uv[:, 1]
    me.uv_layers.new().data.foreach_set("uv", uv[idx.ravel()].ravel())
    me.normals_split_custom_set_from_vertices(n[:, [2, 0, 1]].tolist())
    me.materials.append(mats[mid])
    scene.collection.objects.link(bpy.data.objects.new(name, me))


read_node(np.eye(4))
scene.render.engine = "BLENDER_WORKBENCH"
scene.display.shading.light = "STUDIO"
scene.display.shading.color_type = "TEXTURE"
scene.display.shading.show_specular_highlight = True
scene.display.shading.show_backface_culling = True
scene.world = bpy.data.worlds.new("world")
world_colour = tuple(scene.world.color)
cam = bpy.data.cameras.new("camera")
cam_obj = bpy.data.objects.new("camera", cam)
scene.collection.objects.link(cam_obj)
scene.camera = cam_obj

# 名前: (カメラ位置, 注視点, 正射影の幅 / None = 透視 / "eye" = 車内の広角)
VIEWS = {
    "side": ((0, -4, 0.27), (0, 0, 0.27), 3.3),
    "persp_fl": ((3.4, 2.4, 1.5), (0, 0, 0.25), None),
    "persp_rr": ((-3.4, -2.4, 1.3), (0, 0, 0.25), None),
    "persp_front": ((2.6, -1.0, 0.9), (0.6, 0, 0.3), None),
    "wheel_close": ((1.3, -1.0, 0.35), (0.8, -0.25, 0.25), None),
    "eye_fwd": (tuple(eye), (1.5, 0, 0.25), "eye"),
    "eye_left": (tuple(eye), (0.3, 1.0, 0.3), "eye"),
    "eye_photo": (tuple(eye), (1.5, 0, 0.88), "photo"),
    "eye_photo_l": (tuple(eye), (0.8, 0.75, 0.75), "photo"),
    "eye_photo_r": (tuple(eye), (0.8, -0.75, 0.75), "photo"),
    "preview": ((2.9, -2.2, 1.0), (0.05, 0, 0.22), "preview"),
}
os.makedirs(outdir, exist_ok=True)
for name, (cpos, target, kind) in VIEWS.items():
    if only and name not in only:
        continue
    cam_obj.location = cpos
    cam_obj.rotation_euler = (mathutils.Vector(target) - mathutils.Vector(cpos)).to_track_quat("-Z", "Y").to_euler()
    scene.render.resolution_x, scene.render.resolution_y = {"preview": (1022, 575), "photo": (1200, 900)}.get(
        kind, (1600, 900))
    cam.sensor_fit, cam.sensor_width = "AUTO", 36
    # 写真と比べる視点は、窓の外（背景）を室内の壁のように明るくする
    scene.world.color = (0.8, 0.8, 0.8) if kind == "photo" else world_colour
    if kind == "eye":
        cam.type, cam.lens, cam.clip_start = "PERSP", 12, 0.01
    elif kind == "photo":
        # 35 mm 換算は対角 43.3 mm が基準。4:3 の横は 34.6 mm（横の画角 102°）
        cam.type, cam.lens, cam.clip_start, cam.sensor_width = "PERSP", 14, 0.01, 34.6
    elif isinstance(kind, float):
        cam.type, cam.ortho_scale = "ORTHO", kind
    else:
        cam.type, cam.lens, cam.clip_start = "PERSP", 35, 0.05
    if kind == "preview":
        scene.render.image_settings.file_format = "JPEG"
        scene.render.filepath = os.path.join(outdir, name + ".jpg")
    else:
        scene.render.image_settings.file_format = "PNG"
        scene.render.filepath = os.path.join(outdir, name + ".png")
    bpy.ops.render.render(write_still=True)
