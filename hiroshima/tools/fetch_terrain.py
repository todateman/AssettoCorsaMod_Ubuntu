#!/usr/bin/env python3
"""コースの元データ（道路の位置と標高）を取得して data/ に保存する。

- 道路の中心線: OpenStreetMap（ODbL）の高速体験コース
- 標高: 国土地理院 標高タイル DEM1A（1m メッシュ）

保存したファイルだけでコースを再ビルドできるので、実行するのは元データを更新するときだけでよい。

使い方: python3 fetch_terrain.py
出力  : data/osm_course.json, data/dem1a.json.gz
"""
import gzip
import io
import json
import math
import os
import urllib.error
import urllib.request

from PIL import Image

DATA_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data")
USER_AGENT = "track-builder"          # 連絡先などの個人情報は入れない
WAYS = [131951595, 131951607, 131951594, 131951596]  # 走行順（時計回り）。607 と 596 がトンネル
TUNNELS = {131951607, 131951596}
ZOOM = 17
MARGIN_M = 60.0                       # コースの外側に含める地形の幅
M_PER_DEG_LAT = 110922.0              # 北緯34.41度での1度あたりの距離（GRS80）
M_PER_DEG_LON = 91942.0


def get(url):
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=60) as r:
        return r.read()


def fetch_osm():
    ways = []
    for wid in WAYS:
        d = json.loads(get("https://api.openstreetmap.org/api/0.6/way/%d/full.json" % wid))
        nodes = {e["id"]: (e["lat"], e["lon"]) for e in d["elements"] if e["type"] == "node"}
        way = next(e for e in d["elements"] if e["type"] == "way")
        ways.append({"id": wid, "tunnel": wid in TUNNELS, "points": [nodes[n] for n in way["nodes"]]})
    for a, b in zip(ways, ways[1:] + ways[:1]):
        if a["points"][-1] != b["points"][0]:
            raise SystemExit("OSM の道路がつながっていません: %d → %d" % (a["id"], b["id"]))
    return ways


def world_px(lat, lon):
    n = 2 ** ZOOM * 256
    return (lon + 180) / 360 * n, (1 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2 * n


def fetch_dem(ways):
    """コースを囲む範囲の標高を、地図の画素格子のまま保存する（None = データなし）。"""
    pts = [p for w in ways for p in w["points"]]
    lat0, lat1 = min(p[0] for p in pts) - MARGIN_M / M_PER_DEG_LAT, max(p[0] for p in pts) + MARGIN_M / M_PER_DEG_LAT
    lon0, lon1 = min(p[1] for p in pts) - MARGIN_M / M_PER_DEG_LON, max(p[1] for p in pts) + MARGIN_M / M_PER_DEG_LON
    x0, y0 = (int(v) for v in world_px(lat1, lon0))
    x1, y1 = (int(v) for v in world_px(lat0, lon1))
    tiles = {}
    for tx in range(x0 // 256, x1 // 256 + 1):
        for ty in range(y0 // 256, y1 // 256 + 1):
            try:
                url = "https://cyberjapandata.gsi.go.jp/xyz/dem1a_png/%d/%d/%d.png" % (ZOOM, tx, ty)
                tiles[tx, ty] = Image.open(io.BytesIO(get(url))).convert("RGB").load()
            except urllib.error.HTTPError as e:
                if e.code != 404:
                    raise
                tiles[tx, ty] = None
    cm = []
    for y in range(y0, y1 + 1):
        row = []
        for x in range(x0, x1 + 1):
            px = tiles[x // 256, y // 256]
            v = None
            if px:
                r, g, b = px[x % 256, y % 256]
                v = r * 65536 + g * 256 + b
                v = None if v == 8388608 else (v if v < 8388608 else v - 16777216)
            row.append(v)
        cm.append(row)
    return {"zoom": ZOOM, "x0": x0, "y0": y0, "unit": "cm", "rows": cm}


def main():
    os.makedirs(DATA_DIR, exist_ok=True)
    ways = fetch_osm()
    with open(os.path.join(DATA_DIR, "osm_course.json"), "w", encoding="utf-8") as f:
        json.dump({"source": "© OpenStreetMap contributors (ODbL 1.0)", "ways": ways}, f, ensure_ascii=False, indent=1)
    dem = fetch_dem(ways)
    dem["source"] = "国土地理院 標高タイル（基盤地図情報数値標高モデル DEM1A）"
    with gzip.GzipFile(os.path.join(DATA_DIR, "dem1a.json.gz"), "wb", mtime=0) as f:
        f.write(json.dumps(dem, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
    rows = dem["rows"]
    total = sum(len(r) for r in rows)
    print("標高 %d x %d 点（欠測 %d 点）" % (len(rows[0]), len(rows), sum(v is None for r in rows for v in r)))
    print("保存しました: %s（%d 点）" % (DATA_DIR, total))


if __name__ == "__main__":
    main()
