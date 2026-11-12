#!/usr/bin/env python3
"""ドライバーの姿勢ファイル（driver_base_pos.knh）を書き換え、ドライバーを地面下へ移して隠す。

HUROSIKI のドライバーはカウル内に寝そべっていて外から見えない。AC はドライバーモデルを
必ず表示し、driver3d.ini の POSITION も効かないため、骨格の基準ノード（腰）の位置を
地面下にずらして見えなくする。

使い方: python3 hide_driver.py <元の.knh> <出力.knh>
"""
import struct
import sys

ROOT_BONE = "DRIVER:RIG_Center"   # 骨格全体の基準（腰）
HIDDEN_POS = (0.0, -5.0, 0.0)     # 車両原点から5m下


def convert(src, dst):
    data = bytearray(open(src, "rb").read())
    pos = 0
    moved = 0

    def node():
        nonlocal pos, moved
        n = struct.unpack_from("<i", data, pos)[0]
        name = data[pos + 4:pos + 4 + n].decode("utf-8", "replace")
        pos += 4 + n
        if name == ROOT_BONE:
            # 4x4行列（行優先）の平行移動成分は 12〜14 番目
            struct.pack_into("<3f", data, pos + 48, *HIDDEN_POS)
            moved += 1
        pos += 64
        children = struct.unpack_from("<i", data, pos)[0]
        pos += 4
        for _ in range(children):
            node()

    node()
    if pos != len(data) or moved != 1:
        raise SystemExit("knh の構造が想定と違います（%s が %d 個、読み取り %d/%d バイト）" % (
            ROOT_BONE, moved, pos, len(data)))
    open(dst, "wb").write(data)


if __name__ == "__main__":
    convert(sys.argv[1], sys.argv[2])
