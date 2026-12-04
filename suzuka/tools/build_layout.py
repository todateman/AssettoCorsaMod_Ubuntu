#!/usr/bin/env python3
"""鈴鹿サーキット 東コース・エコマイレッジチャレンジ（emc_suzuka_east）のコース一式を build/emc_suzuka_east/ に生成する。

元にするのは、導入済みのコース MOD rt_suzuka の東コース（suzukaeast）。走行方向は同じ（時計回り）。
MOD のファイルは読むだけで、変更も複製もしない（kn5 などは install.sh がシンボリックリンクで参照する）。
ここで作るのは、大会に合わせた次のものだけ。

- emc_suzuka_east.kn5 : スタート位置（ピットレーン）・ピット・ゴールの計時ライン（AC_TIME_0）などのダミーノードだけの kn5。
                        models.ini の先頭に置き、MOD の同名のダミーより先に見つかるようにする
- ai/fast_lane.ai     : 燃費の良い走行ライン（周回距離の基準。ゴール = 0 m）。tools/emc_line.py で求める
- ai/pit_lane.ai      : MOD のピットレーン（そのまま）
- data/*.ini          : カメラはこの AI ラインの位置に置き換え。路面などは MOD の設定をそのまま使う
- map.png・ui/        : このレイアウトの地図とプレビュー

使い方: python3 build_layout.py
必要  : python3・numpy・Pillow、導入済みの rt_suzuka
"""
import importlib.util
import json
import math
import os
import shutil
import sys

from PIL import Image

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
REPO = os.path.dirname(ROOT)
sys.path.insert(0, os.path.join(REPO, "hurosiki", "tools"))
sys.path.insert(0, os.path.join(REPO, "hiroshima", "tools"))
sys.path.insert(0, os.path.join(REPO, "tools"))
from kn5_writer import Material, Node, write_kn5  # noqa: E402
from build_track import write_ai  # noqa: E402  （広島コースと同じ AI ラインの書き出し）
import emc_line  # noqa: E402
import kn5_surfaces  # noqa: E402

# AI ラインの読み書き・ダミーノード・地図などは、もてぎの生成スクリプトと共通
_spec = importlib.util.spec_from_file_location("motegi_layout", os.path.join(REPO, "motegi", "tools", "build_layout.py"))
M = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(M)
read_ai, read_dummies, read_ini, write_ini = M.read_ai, M.read_dummies, M.read_ini, M.write_ini
Line, left_of, gate_station, dummy = M.Line, M.left_of, M.gate_station, M.dummy

AC_DIR = os.environ.get("AC_DIR", os.path.expanduser("~/.local/share/Steam/steamapps/common/assettocorsa"))
# 元のコースのフォルダ直下にあり、kn5 のほかにリンクで参照するもの（CSP の設定・テクスチャ）
EXTRA_LINKS = ("extension", "rt_suzuka.vao-patch", "people_sit.dds", "people_stand.dds")


def load_params():
    with open(os.path.join(ROOT, "params.json"), encoding="utf-8") as f:
        return json.load(f)


def source_dir(p):
    return os.path.join(AC_DIR, "content", "tracks", p["source"]["track"])


def control_gate(p):
    """元のレイアウトのコントロールライン（AC_TIME_0）の両端 ((x, z), (x, z))。"""
    dm = read_dummies(os.path.join(source_dir(p), p["source"]["layout_kn5"]))
    a, b = dm["AC_TIME_0_L"], dm["AC_TIME_0_R"]
    return (a[12], a[14]), (b[12], b[14])


def avoid_points(p):
    """踏まない路面（縁石など）の物理メッシュを、0.3 m 間隔の点にしたもの（N×3）。"""
    ln = p["line"]
    tris = kn5_surfaces.triangles([os.path.join(source_dir(p), f) for f in ln["avoid_kn5"]], ln["avoid_surfaces"])
    if not tris:
        sys.exit("踏まない路面（%s）のメッシュが見つかりません" % ", ".join(ln["avoid_surfaces"]))
    return emc_line.sample_triangles([t for _, t in tris])


def make_line(p):
    """燃費の良い走行ライン（0 m = ゴール）。"""
    lay = os.path.join(source_dir(p), p["source"]["layout"])
    pts, side = read_ai(os.path.join(lay, "ai", "fast_lane.ai"))
    if not side:
        sys.exit("元の AI ラインにコース幅の記録がありません")
    ln = p["line"]
    out, lw, rw = emc_line.optimize(pts, [s[0] for s in side], [s[1] for s in side], ln["half_width_m"], step=ln["opt_step_m"],
                                    avoid=avoid_points(p))
    rough = Line(out, lw, rw)
    pos = p["positions"]
    s_ctrl = gate_station(rough, *control_gate(p))
    goal = s_ctrl - (pos["gap_m"] - pos["control_to_start_m"])
    return rough.resample(goal, ln["step_m"]), pts


def pit_line(p):
    pts, _ = read_ai(os.path.join(source_dir(p), p["source"]["layout"], "ai", "pit_lane.ai"))
    return Line(pts, [0.0] * len(pts), [0.0] * len(pts))


def beyond_edge(old, x, z):
    """点 (x, z) が、元のレイアウトのコースの端（AI ラインに記録された幅）からどれだけ外にあるか [m]。中なら負。"""
    s = old.project(x, z)
    ox, _, oz, lw, rw = old.at(s)
    lx, lz = left_of(*old.heading(s))
    lat = (x - ox) * lx + (z - oz) * lz
    return max(lat - lw, -lat - rw)


def old_line(p):
    pts, side = read_ai(os.path.join(source_dir(p), p["source"]["layout"], "ai", "fast_lane.ai"))
    return Line(pts, [s[0] for s in side], [s[1] for s in side])


def pit_station(pit, line, s_target, old):
    """ピットレーン上で、AI ラインへの射影が s_target になる位置（ピットレーンの距離）。

    ピットレーンが本コースの外にある区間（コースの端から 3 m 以上外）だけを探す。
    """
    best = None
    for k in range(int(pit.length)):
        x, _, z, _, _ = pit.at(k)
        s = line.project(x, z)
        if beyond_edge(old, x, z) < 3.0:
            continue
        e = abs((s - s_target + line.length / 2) % line.length - line.length / 2)
        if best is None or e < best[0]:
            best = (e, k)
    if best is None or best[0] > 2.0:
        sys.exit("スタート位置（%.0f m）の横にピットレーンが見つかりません" % s_target)
    # 1 m 刻みで見つけた位置を、0.05 m 刻みで詰める
    k0 = best[1]
    return min((abs((line.project(*pit.at(k0 + d / 20)[0:3:2]) - s_target + line.length / 2) % line.length - line.length / 2), k0 + d / 20)
               for d in range(-20, 21))[1]


def markers(p, line, pit, old):
    """発進位置・ピット（ピットレーンのスタート位置から後ろへ）・ゴールの計時ライン・ホットラップの開始位置。"""
    sp, pos = p["spawn"], p["positions"]
    out = []
    k0 = pit_station(pit, line, pos["start_m"], old)
    for k in range(sp["count"]):
        s = k0 - k * sp["spacing_m"]
        x, y, z, _, _ = pit.at(s)
        fx, fz = pit.heading(s)
        out.append(dummy("AC_START_%d" % k, (x, y + 0.5, z), (fx, fz)))
        out.append(dummy("AC_PIT_%d" % k, (x, y + 0.5, z), (fx, fz)))
    s = -pos["hotlap_before_m"]
    x, y, z, _, _ = line.at(s)
    out.append(dummy("AC_HOTLAP_START_0", (x, y + 0.5, z), line.heading(s)))
    # ゴール（AI ラインの 0 m）。コースの端から外へ margin_m 広げる。AC_TIME_1/2（区間）は元のレイアウトのまま
    x, y, z, lw, rw = line.at(0.0)
    f = line.heading(0.0)
    lx, lz = left_of(*f)
    m = p["goal_gate"]["margin_m"]
    out.append(dummy("AC_TIME_0_L", (x + lx * (lw + m), y, z + lz * (lw + m)), f))
    out.append(dummy("AC_TIME_0_R", (x - lx * (rw + m), y, z - lz * (rw + m)), f))
    return out, k0


def cameras(src, dst, f):
    """TV カメラの区間を、この AI ラインの位置（正規化）に置き換える。走行方向は同じなので IN < OUT のまま。"""
    secs = read_ini(src)
    head = [s for s in secs if s[0] == "HEADER"]
    cams = []
    for name, rows in secs:
        if not name.startswith("CAMERA_"):
            continue
        d = dict(rows)
        a, b = f(d["IN_POINT"]), f(d["OUT_POINT"])
        for lo, hi in ([(a, b)] if a < b else [(a, 1.0), (0.0, b)]):
            cams.append((lo, [(k, ("%.4f" % lo if k == "IN_POINT" else "%.4f" % hi if k == "OUT_POINT" else v)) for k, v in rows]))
    cams.sort(key=lambda c: c[0])
    hrows = [(k, str(len(cams)) if k == "CAMERA_COUNT" else v) for k, v in head[0][1]] if head else [("VERSION", "3"), ("CAMERA_COUNT", str(len(cams)))]
    write_ini(dst, [("HEADER", hrows)] + [("CAMERA_%d" % i, rows) for i, (_, rows) in enumerate(cams)])
    return len(cams)


def ui(p, line, out):
    pos = p["positions"]
    marks = [(0.0, (60, 120, 255, 255)), (pos["start_m"], (230, 40, 40, 255))]
    margin, scale = 20, 1.0
    xs, zs = [q[0] for q in line.pts], [q[2] for q in line.pts]
    w, h = int(max(xs) - min(xs) + 2 * margin), int(max(zs) - min(zs) + 2 * margin)
    with open(os.path.join(out, "data", "map.ini"), "w", encoding="utf-8") as f:
        f.write("[PARAMETERS]\nWIDTH=%d\nHEIGHT=%d\nMARGIN=%d\nSCALE_FACTOR=%s\nMAX_SIZE=1600\nX_OFFSET=%.3f\nZ_OFFSET=%.3f\n"
                "DRAWING_SIZE=10\n" % (w, h, margin, scale, margin - min(xs), margin - min(zs)))
    M.outline(line, (w, h), margin, 6, (255, 255, 255, 255), scale=scale).save(os.path.join(out, "map.png"))
    os.makedirs(os.path.join(out, "ui"), exist_ok=True)
    img = M.outline(line, (512, 512), 30, 6, (255, 255, 255, 255), marks)
    M.arrows(img, line, (512, 512), 30, (255, 255, 255, 255))
    img.save(os.path.join(out, "ui", "outline.png"))
    prev = Image.new("RGB", (355, 200), (48, 66, 52))
    o = M.outline(line, (355, 200), 16, 5, (235, 235, 235, 255), marks)
    prev.paste(o, (0, 0), o)
    prev.save(os.path.join(out, "ui", "preview.png"))
    ev = p["event"]
    with open(os.path.join(out, "ui", "ui_track.json"), "w", encoding="utf-8") as f:
        json.dump({
            "name": p["name"],
            "description": "Honda Eco Mileage Challenge layout: Suzuka Circuit East Course (%d laps, %d m). "
                           "Start in the pit lane %d m after the control line, goal %d m before the start. "
                           "AI line: fuel-saving line inside the track. "
                           "Track model: rt_suzuka by Reboot Team (required, not included)." % (
                               ev["laps"], ev["official_distance_m"], pos["control_to_start_m"], pos["gap_m"]),
            "tags": ["circuit", "eco mileage", "japan"], "geotags": ["34.8431", "136.5410"],
            "country": "Japan", "city": "Suzuka", "length": "%d" % round(line.length), "width": "10-15",
            "pitboxes": str(p["spawn"]["count"]), "run": "clockwise",
            "author": "Track model: Reboot Team / eco mileage layout: generated"}, f, ensure_ascii=False, indent=1)


def models(src, layout, tid):
    """models.ini（先頭はこのレイアウトのダミーの kn5）と、参照する MOD のファイルの一覧。"""
    out, files = M.models(src, layout, tid)
    files += [x for x in EXTRA_LINKS if os.path.exists(os.path.join(src, x))]
    return out, list(dict.fromkeys(files))      # 同じ kn5 を複数の物体が使うので、リンクは 1 つずつ


def main():
    p = load_params()
    tid = p["track_id"]
    src = source_dir(p)
    lay = os.path.join(src, p["source"]["layout"])
    if not os.path.isdir(lay):
        sys.exit("元のコース MOD が見つかりません: %s\n"
                 "rt_suzuka（README の Step 7 の方法 B）を導入してください" % lay)
    if p["positions"]["start_m"] != p["positions"]["gap_m"]:
        sys.exit("params.json の positions.start_m と gap_m が違います（0 m がゴールなので、スタートは gap_m）")
    out = os.path.join(ROOT, "build", tid)
    shutil.rmtree(out, ignore_errors=True)
    for d in ("ai", "data", "ui"):
        os.makedirs(os.path.join(out, d))

    line, old_pts = make_line(p)
    write_ai(os.path.join(out, "ai", "fast_lane.ai"), line.pts, line.left, line.right)
    shutil.copy(os.path.join(out, "ai", "fast_lane.ai"), os.path.join(out, "data", "ideal_line.ai"))
    shutil.copy(os.path.join(lay, "ai", "pit_lane.ai"), os.path.join(out, "ai", "pit_lane.ai"))

    pit = pit_line(p)
    root = Node(tid)
    marks, k0 = markers(p, line, pit, old_line(p))
    for m in marks:
        root.add(m)
    mat = Material("emc_dummy", "ksPerPixel", {"ksAmbient": 0.4, "ksDiffuse": 0.4, "ksSpecular": 0.0, "ksSpecularEXP": 1,
                                              "ksEmissive": 0, "ksAlphaRef": 0})
    write_kn5(os.path.join(out, tid + ".kn5"), root, [mat])

    sdata = os.path.join(lay, "data")
    for name in ("surfaces.ini", "lighting.ini", "groove.ini", "audio_sources.ini", "crew.ini", "camera_facing.ini"):
        if os.path.exists(os.path.join(sdata, name)):
            shutil.copy(os.path.join(sdata, name), os.path.join(out, "data", name))
    ncam = cameras(os.path.join(sdata, "cameras.ini"), os.path.join(out, "data", "cameras.ini"), M.remap(old_pts, line))
    mods, files = models(src, p["source"]["layout"], tid)
    write_ini(os.path.join(out, "models.ini"), mods)
    with open(os.path.join(out, "links.txt"), "w", encoding="utf-8") as fp:
        fp.write("".join(x + "\n" for x in files))
    ui(p, line, out)

    ys = [q[1] for q in line.pts]
    dist, turn, rmin = emc_line.cost(line.pts)
    od, ot, _ = emc_line.cost(old_pts)
    s_ctrl = gate_station(line, *control_gate(p))
    print("コースを生成しました: %s" % out)
    print("  AI ライン 1 周 %.1f m（元の AI ライン %.1f m、公式 %d m）、旋回抵抗の距離換算 %.1f m（元 %.1f m）、最小半径 %.0f m" % (
        line.length, od, p["event"]["official_lap_m"], turn, ot, rmin))
    print("  ゴール 0 m / コントロールライン %.0f m / スタート %d m（ピットレーンの %.0f m 地点）" % (s_ctrl, p["positions"]["start_m"], k0))
    print("  標高差 %.2f m / カメラ %d 台" % (max(ys) - min(ys), ncam))


if __name__ == "__main__":
    main()
