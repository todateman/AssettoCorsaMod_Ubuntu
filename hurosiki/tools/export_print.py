#!/usr/bin/env python3
"""HUROSIKI を 3D プリンタ向けに書き出す（STL と、テクスチャ付き OBJ）。

scan_model/（実車スキャンから作った外板・窓）を縮尺して mm 単位で出力する。

  hurosiki_<縮尺>.stl          … 中身の詰まった一体物（車体 + 車輪）。単色の FDM / 光造形向け
  hurosiki_<縮尺>_color.obj    … テクスチャ付き。外板に塗装の画像が貼ってある。フルカラー造形向け
  (.mtl と .png が一緒に出る)

STL は外板の上面の形から中身を詰めて作るので、車体の下面は平ら、車輪の接地面も平らに切ってある（そのまま置いて印刷できる）。
OBJ は外板・窓を厚みのある殻にしてあり、車輪の窓から中が見える実車の形のまま（下面は開いている）。

使い方: python3 export_print.py [--scale 12] [--pitch 0.004] [--out ../print]
  --scale  縮尺の分母（12 なら 1/12。車長 2.99 m → 約 249 mm）
  --pitch  STL の格子の大きさ [m]（実寸。小さいほど細かいがファイルが大きい）
必要なもの: numpy, scipy, scikit-image, trimesh, Pillow（manifold3d があれば車輪との結合がきれいになる）
"""
import argparse
import json
import os
import shutil

import networkx as nx
import numpy as np
import trimesh
from scipy import ndimage
from skimage import measure

HERE = os.path.dirname(os.path.abspath(__file__))
SCAN_DIR = os.path.join(os.path.dirname(HERE), "scan_model")

# 車輪（実寸 [m]）。リムは 20 インチ自転車用。スポークは細すぎて印刷できないので円盤にする
TYRE_RADIUS = 0.245
RIM_RADIUS = 0.203
TYRE_HALF_WIDTH = 0.03        # 後輪も印刷では前輪と同じ太さの 1 輪にする
DISC_HALF = 0.012
HUB_RADIUS = 0.035
GROUND_CUT = 0.008            # この高さで車輪の下を平らに切る（接地面になる）。車体の底は 0.023 なので、既定では車輪が 1.5 mm（1/12）出る


def load_part(name):
    d = np.load(os.path.join(SCAN_DIR, name + ".npz"))
    return d["v"].astype(np.float64), d["n"].astype(np.float64), d["uv"].astype(np.float64), d["f"].astype(np.int64)


# ---------------------------------------------------------------- 車輪

def wheel_mesh(center):
    """車輪を 1 つ作る（車軸 = Y）。タイヤ + 円盤状のリム + ハブ。"""
    t, rr, d, h, hub = TYRE_HALF_WIDTH, RIM_RADIUS, DISC_HALF, TYRE_HALF_WIDTH, HUB_RADIUS
    profile = [(0, -h), (hub, -h), (hub, -d), (rr, -d), (rr, -t), (TYRE_RADIUS - 0.007, -t),
               (TYRE_RADIUS, -t + 0.008), (TYRE_RADIUS, t - 0.008), (TYRE_RADIUS - 0.007, t),
               (rr, t), (rr, d), (hub, d), (hub, h), (0, h)]
    n = 96
    verts, faces = [], []
    for k in range(n):
        a = 2 * np.pi * k / n
        for r, x in profile:
            verts.append((r * np.cos(a), x, r * np.sin(a)))
    m = len(profile)
    for k in range(n):
        k2 = (k + 1) % n
        for i in range(m - 1):   # 最後の点 → 最初の点は車軸の上で面にならない
            j = i + 1
            faces.append((k * m + i, k2 * m + i, k2 * m + j))
            faces.append((k * m + i, k2 * m + j, k * m + j))
    mesh = trimesh.Trimesh(np.array(verts), np.array(faces), process=True)
    mesh.update_faces(mesh.nondegenerate_faces())
    mesh.remove_unreferenced_vertices()
    trimesh.repair.fix_normals(mesh)
    mesh.apply_translation(center)
    return mesh


def wheel_centers():
    with open(os.path.join(SCAN_DIR, "meta.json")) as f:
        w = json.load(f)["wheels"]
    return [w["WHEEL_LF"]["center"], w["WHEEL_RF"]["center"],
            [w["WHEEL_LR"]["center"][0], 0.0, w["WHEEL_LR"]["center"][2]]]


# ---------------------------------------------------------------- STL（中身の詰まった一体物）

def solid_body(pitch):
    """外板と窓を壁にして、中身の詰まった車体を作る。

    外板の穴（窓・車輪の穴）は三角形で塞いでから、細かい点で壁を作る。外の空気を 1 点から流し込み、
    流れ込めなかった所（壁と中身）をすべて車体とする。
    """
    skin = load_part("skin")
    glass = load_part("glass")
    sm = trimesh.Trimesh(skin[0], skin[3], process=True)
    trimesh.repair.fill_holes(sm)
    gm = trimesh.Trimesh(glass[0], glass[3], process=False)
    # 残った大きな穴（窓・前端・車輪の穴）は、穴の縁の中心から扇状に三角形を張って塞ぐ
    edges = sm.edges_sorted
    uniq, cnt = np.unique(edges, axis=0, return_counts=True)
    graph = nx.Graph()
    graph.add_edges_from(uniq[cnt == 1].tolist())
    fan_v, fan_f = [], []
    for comp in nx.connected_components(graph):
        ring = sm.vertices[sorted(comp)]
        if len(ring) < 3:
            continue
        # 縁の点を角度順に並べるのは難しいので、縁の各辺と中心で三角形を作る
        c = ring.mean(0)
        sub = graph.subgraph(comp)
        for a, b in sub.edges:
            base = len(fan_v)
            fan_v += [sm.vertices[a], sm.vertices[b], c]
            fan_f.append((base, base + 1, base + 2))
    cap = trimesh.Trimesh(np.array(fan_v), np.array(fan_f), process=False) if fan_f else None
    meshes = [sm, gm] + ([cap] if cap is not None else [])
    pts = np.vstack([m.sample(max(int(m.area / (pitch * 0.5) ** 2), 10)) for m in meshes])
    lo = skin[0].min(0) - pitch * 5
    hi = skin[0].max(0) + pitch * 5
    shape = np.ceil((hi - lo) / pitch).astype(int)
    idx = np.clip(np.floor((pts - lo) / pitch).astype(int), 0, shape - 1)
    wall = np.zeros(shape, dtype=bool)
    wall[idx[:, 0], idx[:, 1], idx[:, 2]] = True
    wall = ndimage.binary_dilation(wall, iterations=1)
    air = ~wall
    labels, _ = ndimage.label(air)
    outside = labels == labels[0, 0, 0]
    vol = (~outside).astype(np.float32)
    vol = ndimage.gaussian_filter(np.pad(vol, 2), 0.8)
    v, f, _, _ = measure.marching_cubes(vol, 0.5, spacing=(pitch,) * 3)
    v += lo - 2 * pitch
    body = trimesh.Trimesh(v, f[:, ::-1], process=True)
    # 面積のない三角形と、ごく小さな破片を取り除き、格子の段差をなだらかにする
    body.update_faces(body.nondegenerate_faces())
    body = max(body.split(only_watertight=False), key=lambda m: len(m.faces))
    trimesh.smoothing.filter_taubin(body, iterations=40)
    return body


def build_stl(pitch, scale, path):
    body = solid_body(pitch)
    parts = [body] + [wheel_mesh(c) for c in wheel_centers()]
    try:
        merged = trimesh.boolean.union(parts, engine="manifold")
    except Exception as e:  # manifold3d が無いとき
        print("  結合に失敗（%s）。車輪と車体は重ねたまま出力します" % e)
        merged = trimesh.util.concatenate(parts)
    # 接地面を平らに切って、底を 0 に合わせる
    merged = merged.slice_plane([0, 0, GROUND_CUT], [0, 0, 1], cap=True)
    merged.apply_translation([0, 0, -merged.bounds[0][2]])
    merged.apply_scale(1000.0 / scale)
    merged.merge_vertices()
    merged.export(path)
    print("  STL: %s  水密=%s  体積=%.1f cm3  寸法 %s mm" % (
        os.path.basename(path), merged.is_watertight, merged.volume / 1000,
        np.round(merged.extents, 1)))
    return merged


# ---------------------------------------------------------------- OBJ（テクスチャ付きの殻）

def thicken(v, n, uv, f, t):
    """曲面を内側へ t だけ厚くして閉じた殻にする。戻り値は (頂点, 法線, uv, 三角形, 材質の面の区分)。"""
    nv = len(v)
    inner = v - n * t
    # 縫い目（uv の切れ目）で複製された頂点を位置でまとめて、本当の境界の辺だけ見つける
    _, weld = np.unique(np.round(v * 1e5).astype(np.int64), axis=0, return_inverse=True)
    weld = weld.reshape(-1)
    edges = np.concatenate([f[:, [0, 1]], f[:, [1, 2]], f[:, [2, 0]]])
    key = np.sort(weld[edges], axis=1)
    _, first, inv, cnt = np.unique(key, axis=0, return_index=True, return_inverse=True, return_counts=True)
    inv = inv.reshape(-1)
    bound = edges[cnt[inv] == 1]
    outer_f = f
    inner_f = f[:, ::-1] + nv
    # 境界の縁: 外側の辺 (a, b) と内側の辺をつなぐ
    a, b = bound[:, 0], bound[:, 1]
    rim_f = np.concatenate([np.stack([a, b, b + nv], 1), np.stack([a, b + nv, a + nv], 1)])
    verts = np.vstack([v, inner])
    nrm = np.vstack([n, -n])
    uvs = np.vstack([uv, uv])
    faces = np.vstack([outer_f, inner_f, rim_f])
    return verts, nrm, uvs, faces, (len(outer_f), len(inner_f), len(rim_f))


def write_obj(path, scale, thick):
    base = os.path.splitext(os.path.basename(path))[0]
    out_dir = os.path.dirname(path)
    k = 1000.0 / scale
    objs = []   # (名前, 材質名, 頂点, 法線, uv, 三角形)

    # 外板: 外側は塗装、内側と縁はカーボン。法線の向きは外板と同じ
    v, n, uv, f = load_part("skin")
    verts, nrm, uvs, faces, (no, ni, nr) = thicken(v, n, uv, f, thick)
    objs.append(("skin", "paint", verts, nrm, uvs, faces[:no]))
    objs.append(("skin_inner", "carbon", verts, nrm, uvs, faces[no:]))
    # 窓: 色のついた不透明の殻（フルカラー造形は透明にできないので）
    v, n, uv, f = load_part("glass")
    verts, nrm, uvs, faces, _ = thicken(v, n, uv, f, thick)
    objs.append(("glass", "glass", verts, nrm, uvs, faces))
    # 車輪
    for i, c in enumerate(wheel_centers()):
        w = wheel_mesh(c)
        objs.append(("wheel_%d" % i, "tyre", w.vertices.copy(), w.vertex_normals.copy(),
                     np.zeros((len(w.vertices), 2)), w.faces.copy()))

    # STL と同じ高さを底（0）にする
    zshift = GROUND_CUT
    with open(os.path.join(out_dir, base + ".mtl"), "w") as m:
        m.write("# HUROSIKI の材質（寸法は mm、縮尺 1/%g）\n" % scale)
        m.write("newmtl paint\nKd 1 1 1\nKa 1 1 1\nKs 0.2 0.2 0.2\nmap_Kd hurosiki_paint.png\n\n")
        m.write("newmtl carbon\nKd 1 1 1\nKa 1 1 1\nKs 0 0 0\nmap_Kd hurosiki_carbon.png\n\n")
        m.write("newmtl glass\nKd 1 1 1\nKa 1 1 1\nKs 0.5 0.5 0.5\nmap_Kd hurosiki_glass.png\n\n")
        m.write("newmtl tyre\nKd 0.09 0.09 0.09\nKa 0.09 0.09 0.09\nKs 0.05 0.05 0.05\n")
    for src, dst in (("paint.png", "hurosiki_paint.png"), ("carbon.png", "hurosiki_carbon.png"),
                     ("glass.png", "hurosiki_glass.png")):
        shutil.copyfile(os.path.join(SCAN_DIR, src), os.path.join(out_dir, dst))

    off_v = off_t = off_n = 0
    lines = ["# HUROSIKI 1/%g（単位 mm）" % scale, "mtllib %s.mtl" % base]
    for name, mat, v, n, uv, f in objs:
        p = (v - [0, 0, zshift]) * k
        lines.append("o %s" % name)
        lines.append("usemtl %s" % mat)
        # 使う頂点だけに詰める
        used, f2 = np.unique(f, return_inverse=True)
        f2 = f2.reshape(-1, 3)
        for q in p[used]:
            lines.append("v %.4f %.4f %.4f" % tuple(q))
        for q in uv[used]:
            lines.append("vt %.5f %.5f" % (q[0], q[1]))
        for q in n[used]:
            lines.append("vn %.5f %.5f %.5f" % tuple(q))
        for tri in f2 + 1:
            a, b, c = (tri + off_v)
            lines.append("f %d/%d/%d %d/%d/%d %d/%d/%d" % (a, a, a, b, b, b, c, c, c))
        off_v += len(used)
    with open(path, "w") as fp:
        fp.write("\n".join(lines) + "\n")
    print("  OBJ: %s（%d パーツ）" % (os.path.basename(path), len(objs)))


def main():
    global GROUND_CUT
    ap = argparse.ArgumentParser()
    ap.add_argument("--scale", type=float, default=12, help="縮尺の分母")
    ap.add_argument("--pitch", type=float, default=0.004, help="STL の格子の大きさ [m]（実寸）")
    ap.add_argument("--thick", type=float, default=0.018, help="OBJ の殻の厚み [m]（実寸）")
    ap.add_argument("--ground", type=float, default=GROUND_CUT,
                    help="車輪を平らに切る高さ [m]（0.023 以上にすると車輪は出っ張らず、底が一面で平らになる）")
    ap.add_argument("--out", default=os.path.join(os.path.dirname(HERE), "print"))
    args = ap.parse_args()
    GROUND_CUT = args.ground
    os.makedirs(args.out, exist_ok=True)
    tag = "1-%g" % args.scale
    print("縮尺 1/%g" % args.scale)
    build_stl(args.pitch, args.scale, os.path.join(args.out, "hurosiki_%s.stl" % tag))
    write_obj(os.path.join(args.out, "hurosiki_%s_color.obj" % tag), args.scale, args.thick)


if __name__ == "__main__":
    main()
