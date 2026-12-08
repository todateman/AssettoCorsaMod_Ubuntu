#!/usr/bin/env python3
"""再生用のコースの起伏を、実走の標高に合わせる（build/elevation_fix.npz と build/kn5_fixed/*.kn5）。

MOD（tochigi_racing_ring）の起伏は、実車のラインの上で 1.4 m しかない。実走の GPS の標高（気圧計でも確認）は 3.3 m ある。
時刻どおりにアクセルを操作する再生では、この差が惰行の速度を大きく変えてしまう。そこで次のようにする。

1. 実車のラインの上で、補正量 D(s) = 実走の標高 − MOD の路面の高さ を求める（実走の標高は GPS の bin_m ごとの中央値。
   両方を smooth_m でならし、平均は 0 にする）
2. ラインの上に step_m おきに置いた点の補正量を、ガウスの重みで周りへ広げる（common.ElevationFix）。
   コースの幅の中では D(s) そのもの、ラインから離れると 0 に戻る
3. params.json の elevation.kn5 に挙げた kn5（見た目と物理の両方）の頂点を、その場所の補正量だけ上下に動かした写しを作る。
   見た目と物理を同じだけ動かすので、車が路面から浮いたり沈んだりして見えることはない

元の MOD のファイルは書き換えない。elevation.fix が false なら何もしない。

使い方: python3 fix_elevation.py        （数分。写しは合わせて約 340 MB）
"""
import json
import os
import shutil
import struct
import time

import numpy as np

import common as C
from kn5_surfaces import Reader, mul

OUT = os.path.join(C.BUILD, "kn5_fixed")


PROFILE = os.path.join(C.BUILD, "real_elevation.json")


def target_profile(p, line):
    """実走の標高を、実車のラインの距離 s（0 = ロガーのコントロールライン）ごとに求める。

    周回中（2〜7 周目、5 km/h 以上）の GPS の標高から周ごとの平均を引き（GPS の高さのずれを除く）、
    bin_m ごとの中央値をとって ±smooth_m でならす。1 コーナーの入口でバンクから降りる所（50 m で 0.8 m）のような
    短い起伏も残すため、hurosiki の同定値（20 m ごと）より細かくとる。build/real_elevation.json にも書く。
    """
    ep = p["elevation"]
    log = C.Log(C.media(p, p["log"]))
    tr = np.load(os.path.join(C.BUILD, "track_real.npz"))
    L = line.length
    last = int(log.lap.max())
    m = (log.lap >= 2) & (log.lap < last) & ~np.isnan(tr["s"]) & (log.kmh > 5) & log.gnss
    s, a, lap = tr["s"][m], log.alt[m].copy(), log.lap[m]
    for k in np.unique(lap):
        a[lap == k] -= a[lap == k].mean()
    nb = int(round(L / ep["bin_m"]))
    b = np.minimum((s / L * nb).astype(int), nb - 1)
    prof = np.array([np.median(a[b == k]) if (b == k).sum() >= 5 else np.nan for k in range(nb)])
    ok = ~np.isnan(prof)
    prof = np.interp(np.arange(nb), np.flatnonzero(ok), prof[ok], period=nb)
    prof = C.smooth_periodic(prof, max(int(ep["smooth_m"] / ep["bin_m"]), 1))
    prof -= prof.mean()
    ps = (np.arange(nb) + 0.5) * L / nb
    with open(PROFILE, "w", encoding="utf-8") as f:
        json.dump({"_comment": "実走の標高（GPS。周ごとの平均を引き、周回位置ごとの中央値）。s は実車のラインの距離 [m]",
                   "s": np.round(ps, 2).tolist(), "elevation": np.round(prof, 3).tolist(),
                   "laps": [int(k) for k in np.unique(lap)], "bin_m": ep["bin_m"]}, f, ensure_ascii=False)
    return lambda q: np.interp(q, ps, prof, period=L)


def build_fix(p):
    ep = p["elevation"]
    rl = json.load(open(os.path.join(C.BUILD, "real_line.json"), encoding="utf-8"))
    line = C.Loop(np.array(rl["xz"]))
    L = line.length
    s = line.cum[:-1]
    cur = np.array(rl["y"])                     # MOD の路面の高さ（register.py が物理メッシュから引いた値）
    tgt = target_profile(p, line)(s)
    # 実走の標高はならしてあるので、MOD の路面の高さも同じだけならしてから差をとる
    cur_s = C.smooth_periodic(cur, max(int(ep["smooth_m"] / (L / len(s))), 1))
    d = tgt - cur_s
    d -= d.mean()
    ss = np.arange(0, L, ep["step_m"])
    fix = C.ElevationFix(line.at(ss), np.interp(ss, s, d, period=L), ep["sigma_m"], ep["g0"])
    # ライン上で、広げた後の補正がねらいの値からどれだけずれるか（ガウスでならされる分）
    got = fix.dy(line.at(s))
    print("補正量: %+.2f 〜 %+.2f m（ライン上でねらいとの差 最大 %.2f m）。高低差 MOD %.2f m → %.2f m（実走 %.2f m）" % (
        d.min(), d.max(), np.abs(got - d).max(), np.ptp(cur), np.ptp(cur + got), np.ptp(tgt)))
    return fix, line


class Grid:
    """補正量を 2 m のマス目に前もって計算しておき、双一次補間で引く（頂点が数百万あるため）。"""

    def __init__(self, fix, cell=2.0):
        self.fix, self.cell = fix, cell
        self.lo = fix.lo
        nx, nz = (np.ceil((fix.hi - fix.lo) / cell)).astype(int) + 2
        gx, gz = np.meshgrid(self.lo[0] + np.arange(nx) * cell, self.lo[1] + np.arange(nz) * cell, indexing="ij")
        self.v = fix.dy(np.c_[gx.ravel(), gz.ravel()]).reshape(nx, nz)

    def dy(self, xz):
        f = (xz - self.lo) / self.cell
        i = np.floor(f).astype(int)
        ok = np.all((i >= 0) & (i < np.array(self.v.shape) - 1), axis=1)
        out = np.zeros(len(xz))
        i0, i1 = i[ok, 0], i[ok, 1]
        u, w = f[ok, 0] - i0, f[ok, 1] - i1
        v = self.v
        out[ok] = (v[i0, i1] * (1 - u) * (1 - w) + v[i0 + 1, i1] * u * (1 - w) +
                   v[i0, i1 + 1] * (1 - u) * w + v[i0 + 1, i1 + 1] * u * w)
        return out


def mesh_table(buf):
    """kn5 のメッシュごとの (頂点の位置（バイト）, 頂点数, 変換行列, 境界球の位置（バイト）)。"""
    r = Reader(buf)
    r.p = 6
    version = r.take("i")
    if version > 5:
        r.take("i")
    for _ in range(r.take("i")):            # テクスチャ
        r.take("i")
        r.string()
        r.skip_counted(1)
    for _ in range(r.take("i")):            # マテリアル
        r.string()
        r.string()
        r.take("B")
        r.take("B")
        if version > 4:
            r.take("i")
        for _ in range(r.take("i")):
            r.string()
            r.p += 40
        for _ in range(r.take("i")):
            r.string()
            r.take("i")
            r.string()
    out, skinned = [], 0
    ident = (1.0, 0, 0, 0, 0, 1.0, 0, 0, 0, 0, 1.0, 0, 0, 0, 0, 1.0)
    # 再帰の代わりにスタックで子を数える（ノードが深いと再帰の上限に当たるため）
    pending = [ident]
    todo = 1
    while todo:
        parent = pending.pop()
        todo -= 1
        cls = r.take("i")
        r.string()
        nchild = r.take("i")
        r.take("B")
        mat = parent
        if cls == 1:
            mat = mul(r.take("16f"), parent)
        elif cls == 2:
            r.p += 3
            nv = r.take("i")
            vpos = r.p
            r.p += nv * 44
            r.skip_counted(2)
            r.p += 4 + 4 + 8
            out.append((vpos, nv, parent, r.p))
            r.p += 16 + 1
        elif cls == 3:
            r.p += 3
            for _ in range(r.take("i")):
                r.string()
                r.p += 64
            r.skip_counted(76)
            r.skip_counted(2)
            r.p += 4 + 4 + 8
            skinned += 1
        else:
            raise ValueError("未知のノード種別 %d" % cls)
        # 子は前から順に読むので、スタックには同じ親を子の数だけ積む
        pending.extend([mat] * nchild)
        todo += nchild
    if r.p != len(buf):
        raise ValueError("kn5 の読み取りが末尾と合いません（%d / %d バイト）" % (r.p, len(buf)))
    return out, skinned


def deform(src, dst, grid):
    buf = bytearray(open(src, "rb").read())
    meshes, skinned = mesh_table(buf)
    nv_all, moved, dmax = 0, 0, 0.0
    for vpos, nv, m, bpos in meshes:
        if nv == 0:
            continue
        raw = np.frombuffer(buf, np.float32, nv * 11, vpos).reshape(nv, 11)
        M = np.array(m, float).reshape(4, 4)
        w = raw[:, :3].astype(float) @ M[:3, :3] + M[3, :3]
        dy = grid.dy(w[:, [0, 2]])
        nv_all += nv
        if not np.any(np.abs(dy) > 1e-4):
            continue
        # ワールドの上向きの移動 (0, dy, 0) を、メッシュの座標に戻す（行ベクトル × 行列なので逆行列を右から掛ける）
        local = np.outer(dy, [0.0, 1.0, 0.0]) @ np.linalg.inv(M[:3, :3])
        pos = (raw[:, :3] + local).astype(np.float32)
        buf[vpos:vpos + nv * 44] = np.ascontiguousarray(np.c_[pos, raw[:, 3:]].astype(np.float32)).tobytes()
        # 境界球（中心はメッシュの座標）: 中心を動かし、半径を補正量の幅だけ広げる
        cx, cy, cz, rad = struct.unpack_from("<4f", buf, bpos)
        c = np.array([cx, cy, cz]) @ M[:3, :3] + M[3, :3]
        dc = np.array([0.0, grid.dy(c[None, [0, 2]])[0], 0.0]) @ np.linalg.inv(M[:3, :3])
        struct.pack_into("<4f", buf, bpos, cx + dc[0], cy + dc[1], cz + dc[2], rad + float(np.ptp(dy)) + 0.01)
        moved += 1
        dmax = max(dmax, float(np.abs(dy).max()))
    open(dst, "wb").write(buf)
    return len(meshes), moved, nv_all, dmax, skinned


def main():
    p = C.load_params()
    ep = p.get("elevation", {})
    if not ep.get("fix"):
        print("起伏の補正はしません（params.json の elevation.fix が false）")
        for f in (C.ElevationFix.PATH, PROFILE):
            if os.path.exists(f):
                os.remove(f)
        shutil.rmtree(OUT, ignore_errors=True)       # install.sh は、ここにある kn5 を写しとして置く
        return
    fix, line = build_fix(p)
    fix.save()
    t0 = time.time()
    grid = Grid(fix)
    os.makedirs(OUT, exist_ok=True)
    for name in ep["kn5"]:
        n, moved, nv, dmax, skinned = deform(os.path.join(C.source_dir(p), name), os.path.join(OUT, name), grid)
        print("  %-26s メッシュ %5d（動かした %5d、頂点 %8d、最大 %.2f m%s）" % (
            name, n, moved, nv, dmax, "、スキンメッシュ %d は動かさない" % skinned if skinned else ""))
    print("補正した kn5: %s（%.0f 秒）" % (OUT, time.time() - t0))


if __name__ == "__main__":
    main()
