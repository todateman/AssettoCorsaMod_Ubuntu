#!/usr/bin/env python3
"""2026 全国大会の再現用のコース（emc_motegi_oval）を build/emc_motegi_oval/ に生成する。

元にするのは、導入済みのコース MOD tochigi_racing_ring のオーバル（circuit_oval）。MOD のファイルは読むだけで、
変更も複製もしない（kn5 は install.sh がシンボリックリンクで参照する）。ここで作るのは次のものだけ。

- emc_motegi_oval.kn5 : 発進位置（実車が決勝のスタートで止まっていた位置と向き）・計時ラインのダミーだけの kn5。
                        models.ini の先頭に置き、MOD の同名のダミーより先に見つかるようにする
- ai/fast_lane.ai     : 実車が走ったライン（register.py の real_line.json。距離 0 はロガーのコントロールライン）
- data/*.ini          : カメラは新しいラインの位置に置き換え。路面などは MOD の設定をそのまま使う
- map.png・ui/        : このレイアウトの地図とプレビュー

使い方: python3 make_layout.py     （先に build_lane.py・register.py・make_replay_plan.py を実行しておく）
"""
import json
import math
import os
import re
import shutil

import numpy as np

import common as C
from build_track import write_ai  # hiroshima/tools（AI ラインの書き出し）
from kn5_writer import Material, Node, write_kn5  # hurosiki/tools

B = C.motegi_layout()     # motegi/tools/build_layout.py（MOD の読み取り・ダミー・カメラ・地図）


def main():
    p = C.load_params()
    tid = p["track_id"]
    src = C.source_dir(p)
    lay = os.path.join(src, p["source"]["layout"])
    out = os.path.join(C.BUILD, tid)
    shutil.rmtree(out, ignore_errors=True)
    for d in ("ai", "data", "ui"):
        os.makedirs(os.path.join(out, d))

    rl = json.load(open(os.path.join(C.BUILD, "real_line.json"), encoding="utf-8"))
    ys = np.array(rl["y"])
    if p.get("elevation", {}).get("fix"):          # 起伏の補正（fix_elevation.py）を足した高さ
        ys = ys + C.ElevationFix.load().dy(np.array(rl["xz"]))
    pts = [(x, y, z) for (x, z), y in zip(rl["xz"], ys)]
    line = B.Line(pts, [4.0] * len(pts), [4.0] * len(pts))
    write_ai(os.path.join(out, "ai", "fast_lane.ai"), pts, [4.0] * len(pts), [4.0] * len(pts))
    shutil.copy(os.path.join(out, "ai", "fast_lane.ai"), os.path.join(out, "data", "ideal_line.ai"))
    # ピットレーンのライン（pit_lane.ai）は置かない（AI の車は走らせないので要らない）

    # 発進位置: 再生の計画の最初の点（実車が止まっていた位置）から、ルートの向きに並べる
    plan = json.load(open(os.path.join(C.BUILD, "replay_plan.json"), encoding="utf-8"))
    rx, ry, rz, cum = plan["x"], plan["y"], plan["z"], plan["cum"]
    k = next(i for i in range(len(cum)) if cum[i] >= 4.0)
    f = np.array([rx[k] - rx[0], rz[k] - rz[0]])
    f /= np.linalg.norm(f)
    root = Node(tid)
    spawn = []
    for i in range(p["spawn"]["count"]):
        back = i * p["spawn"]["spacing_m"]
        at = (rx[0] - f[0] * back, ry[0] + 0.3, rz[0] - f[1] * back)
        spawn.append(B.dummy("AC_START_%d" % i, at, f))     # ピット（AC_PIT_*）は MOD のものを使う（発進位置に置くとピット作業の画面が出る）
    for m in spawn:
        root.add(m)
    # 計時ライン: 0 はロガーのコントロールライン、1 は半周先。ラインの左右 12 m
    for g, s in enumerate((0.0, line.length / 2)):
        x, y, z, _, _ = line.at(s)
        fx, fz = line.heading(s)
        lx, lz = B.left_of(fx, fz)
        root.add(B.dummy("AC_TIME_%d_L" % g, (x + lx * 12, y + 0.5, z + lz * 12), (fx, fz)))
        root.add(B.dummy("AC_TIME_%d_R" % g, (x - lx * 12, y + 0.5, z - lz * 12), (fx, fz)))
    x, y, z, _, _ = line.at(-150)
    root.add(B.dummy("AC_HOTLAP_START_0", (x, y + 0.5, z), line.heading(-150)))
    mat = Material("emc_dummy", "ksPerPixel", {"ksAmbient": 0.4, "ksDiffuse": 0.4, "ksSpecular": 0.0, "ksSpecularEXP": 1,
                                              "ksEmissive": 0, "ksAlphaRef": 0})
    write_kn5(os.path.join(out, tid + ".kn5"), root, [mat])

    sdata = os.path.join(lay, "data")
    for name in ("surfaces.ini", "lighting.ini", "groove.ini", "audio_sources.ini", "crew.ini", "cameras_start.ini"):
        if os.path.exists(os.path.join(sdata, name)):
            shutil.copy(os.path.join(sdata, name), os.path.join(out, "data", name))
    # 発進位置（実車がスタートを待っていたピットレーン）の路面は、MOD では PITLANE（IS_PITLANE=1）。
    # その上にいると、AC はレースでピット作業のメニューを出し、走り出しの 20 秒ほど録画に映る。ピットレーン扱いをやめる
    sp = os.path.join(out, "data", "surfaces.ini")
    text = open(sp, encoding="utf-8", errors="replace").read()
    open(sp, "w", encoding="utf-8").write(re.sub(r"(?m)^IS_PITLANE=1", "IS_PITLANE=0", text))
    old, _ = B.read_ai(os.path.join(lay, "ai", "fast_lane.ai"))
    ncam = remap_cameras(os.path.join(sdata, "cameras.ini"), os.path.join(out, "data", "cameras.ini"), old, line)
    mods, files = B.models(src, p["source"]["layout"], tid)
    B.write_ini(os.path.join(out, "models.ini"), mods)
    # 起伏を補正した kn5（build/kn5_fixed/）は写しを置き、それ以外は元の MOD へのリンクにする（install.sh）
    fixed = set(p["elevation"]["kn5"]) if p.get("elevation", {}).get("fix") else set()
    with open(os.path.join(out, "links.txt"), "w", encoding="utf-8") as fp:
        fp.write("".join(x + "\n" for x in files if x not in fixed))
    ui(p, line, out, plan)
    print("コースを生成しました: %s（ライン 1 周 %.1f m、発進位置 (%.1f, %.1f)、カメラ %d 台）" % (
        out, line.length, rx[0], rz[0], ncam))


def remap_cameras(src, dst, old_pts, line):
    """TV カメラの区間（元の AI ラインの正規化位置）を、新しいラインの正規化位置に置き換える（回る向きは同じ）。"""
    f = B.remap(old_pts, line)
    secs = B.read_ini(src)
    head = [s for s in secs if s[0] == "HEADER"]
    cams = []
    for name, rows in secs:
        if not name.startswith("CAMERA_"):
            continue
        d = dict(rows)
        a, b = f(d["IN_POINT"]), f(d["OUT_POINT"])
        for lo, hi in ([(a, b)] if a < b else [(a, 1.0), (0.0, b)]):
            cams.append((lo, [(k, "%.4f" % lo if k == "IN_POINT" else "%.4f" % hi if k == "OUT_POINT" else v) for k, v in rows]))
    cams.sort(key=lambda c: c[0])
    hrows = [(k, str(len(cams)) if k == "CAMERA_COUNT" else v) for k, v in head[0][1]] if head else [
        ("VERSION", "3"), ("CAMERA_COUNT", str(len(cams)))]
    B.write_ini(dst, [("HEADER", hrows)] + [("CAMERA_%d" % i, rows) for i, (_, rows) in enumerate(cams)])
    return len(cams)


def ui(p, line, out, plan):
    from PIL import Image
    margin, scale = 20, 1.0
    xs, zs = [q[0] for q in line.pts], [q[2] for q in line.pts]
    w, h = int(max(xs) - min(xs) + 2 * margin), int(max(zs) - min(zs) + 2 * margin)
    with open(os.path.join(out, "data", "map.ini"), "w", encoding="utf-8") as f:
        f.write("[PARAMETERS]\nWIDTH=%d\nHEIGHT=%d\nMARGIN=%d\nSCALE_FACTOR=%s\nMAX_SIZE=1600\nX_OFFSET=%.3f\nZ_OFFSET=%.3f\n"
                "DRAWING_SIZE=10\n" % (w, h, margin, scale, margin - min(xs), margin - min(zs)))
    B.outline(line, (w, h), margin, 6, (255, 255, 255, 255), scale=scale).save(os.path.join(out, "map.png"))
    img = B.outline(line, (512, 512), 30, 6, (255, 255, 255, 255), [(0.0, (60, 120, 255, 255))])
    B.arrows(img, line, (512, 512), 30, (255, 255, 255, 255))
    img.save(os.path.join(out, "ui", "outline.png"))
    prev = Image.new("RGB", (355, 200), (48, 66, 52))
    o = B.outline(line, (355, 200), 16, 5, (235, 235, 235, 255), [(0.0, (60, 120, 255, 255))])
    prev.paste(o, (0, 0), o)
    prev.save(os.path.join(out, "ui", "preview.png"))
    with open(os.path.join(out, "ui", "ui_track.json"), "w", encoding="utf-8") as f:
        json.dump({
            "name": p["name"],
            "description": "Reproduction of the Honda Eco Mileage Challenge 2026 national final (Mobility Resort Motegi oval, "
                           "2026-10-25): the AI line is the line driven by HUROSIKI (GPS), the start position is where it "
                           "stood at the start. Track model: Tochigi Racing Ring by Mitja Bonca (required, not included).",
            "tags": ["oval", "eco mileage", "japan"], "geotags": ["36.5335", "140.2280"], "country": "Japan",
            "city": "Motegi", "length": "%d" % round(line.length), "width": "10-25", "pitboxes": str(p["spawn"]["count"]),
            "run": "anti-clockwise", "author": "Track model: Mitja Bonca, URD / layout: generated"}, f, ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
