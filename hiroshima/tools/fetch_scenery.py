#!/usr/bin/env python3
"""景観の元データを取得する。

- data/osm_scenery.json     建物（OpenStreetMap、ODbL）。リポジトリに含める
- data/cache/ortho.png      コース周辺の航空写真（国土地理院 全国最新写真）
- data/cache/far.png        遠景の航空写真
- data/cache/far_dem.json   遠景の標高（国土地理院 DEM10B）

data/cache/ はリポジトリに含めない（ビルド時に無ければ取得する）。

使い方: python3 fetch_scenery.py
"""
import io
import json
import math
import os
import sys
import urllib.error

from PIL import Image

from fetch_terrain import DATA_DIR, get
from geometry import load

CACHE = os.path.join(DATA_DIR, "cache")
NEAR = (-540.0, 540.0, -430.0, 430.0)   # 写真の範囲（東西・南北 m、コース座標）
FAR = 2560.0                            # 遠景の範囲（原点から ±m）
FAR_STEP = 64.0
NEAR_SIZE, FAR_SIZE = (2048, 1632), (2048, 2048)


def px(o, e, n, z):
    lat, lon = o["lat"] + n / o["m_per_deg_lat"], o["lon"] + e / o["m_per_deg_lon"]
    size = 2 ** z * 256
    return (lon + 180) / 360 * size, (1 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2 * size


def photo(o, box, size, z):
    """[東西・南北] の範囲を切り出し、コース座標に合わせた画像にする（上が北）。"""
    x0, y0 = px(o, box[0], box[3], z)
    x1, y1 = px(o, box[1], box[2], z)
    tx0, ty0, tx1, ty1 = int(x0 // 256), int(y0 // 256), int(x1 // 256), int(y1 // 256)
    img = Image.new("RGB", ((tx1 - tx0 + 1) * 256, (ty1 - ty0 + 1) * 256), (70, 90, 60))
    for tx in range(tx0, tx1 + 1):
        for ty in range(ty0, ty1 + 1):
            try:
                tile = Image.open(io.BytesIO(get("https://cyberjapandata.gsi.go.jp/xyz/seamlessphoto/%d/%d/%d.jpg" % (z, tx, ty))))
                img.paste(tile.convert("RGB"), ((tx - tx0) * 256, (ty - ty0) * 256))
            except urllib.error.HTTPError as e:
                if e.code != 404:
                    raise
    ox, oy = tx0 * 256, ty0 * 256
    return img.transform(size, Image.EXTENT, (x0 - ox, y0 - oy, x1 - ox, y1 - oy), Image.BICUBIC)


def far_dem(o):
    tiles = {}
    n = int(FAR * 2 / FAR_STEP) + 1
    rows = []
    for j in range(n):
        row = []
        for i in range(n):
            x, y = px(o, -FAR + i * FAR_STEP, -FAR + j * FAR_STEP, 14)
            k = (int(x // 256), int(y // 256))
            if k not in tiles:
                try:
                    tiles[k] = Image.open(io.BytesIO(get("https://cyberjapandata.gsi.go.jp/xyz/dem_png/14/%d/%d.png" % k))).convert("RGB").load()
                except urllib.error.HTTPError as e:
                    if e.code != 404:
                        raise
                    tiles[k] = None
            v = None
            if tiles[k]:
                r, g, b = tiles[k][int(x % 256), int(y % 256)]
                v = r * 65536 + g * 256 + b
                v = None if v == 8388608 else round((v if v < 8388608 else v - 16777216) * 0.01, 1)
            row.append(v)
        rows.append(row)
    return rows


def buildings(o):
    e0, e1, n0, n1 = NEAR
    box = (o["lon"] + e0 / o["m_per_deg_lon"], o["lat"] + n0 / o["m_per_deg_lat"],
           o["lon"] + e1 / o["m_per_deg_lon"], o["lat"] + n1 / o["m_per_deg_lat"])
    d = json.loads(get("https://api.openstreetmap.org/api/0.6/map.json?bbox=%.5f,%.5f,%.5f,%.5f" % box))["elements"]
    nodes = {e["id"]: e for e in d if e["type"] == "node"}
    keep = ("building", "height", "building:levels")
    out = []
    for e in d:
        t = e.get("tags", {})
        if e["type"] == "way" and "building" in t and e["nodes"][0] == e["nodes"][-1]:
            ring = [[round((nodes[k]["lon"] - o["lon"]) * o["m_per_deg_lon"], 2),
                     round((nodes[k]["lat"] - o["lat"]) * o["m_per_deg_lat"], 2)] for k in e["nodes"][:-1]]
            out.append({"tags": {k: t[k] for k in keep if k in t}, "ring": ring})
    return out


def main():
    o = load("params.json")["origin"]
    os.makedirs(CACHE, exist_ok=True)
    path = os.path.join(DATA_DIR, "osm_scenery.json")
    if "--osm" in sys.argv or not os.path.exists(path):
        b = buildings(o)
        with open(path, "w", encoding="utf-8") as f:
            json.dump({"source": "© OpenStreetMap contributors (ODbL 1.0)", "buildings": b}, f, ensure_ascii=False, separators=(",", ":"))
        print("建物 %d 棟" % len(b))
    photo(o, NEAR, NEAR_SIZE, 18).save(os.path.join(CACHE, "ortho.png"))
    photo(o, (-FAR, FAR, -FAR, FAR), FAR_SIZE, 15).save(os.path.join(CACHE, "far.png"))
    rows = far_dem(o)
    with open(os.path.join(CACHE, "far_dem.json"), "w", encoding="utf-8") as f:
        json.dump({"range": FAR, "step": FAR_STEP, "rows": rows}, f)
    print("航空写真と遠景の標高を保存しました: %s（標高 %.0f〜%.0f m、欠測 %d）" % (
        CACHE, min(v for r in rows for v in r if v is not None), max(v for r in rows for v in r if v is not None),
        sum(v is None for r in rows for v in r)))


if __name__ == "__main__":
    main()
