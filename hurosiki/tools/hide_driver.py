#!/usr/bin/env python3
"""ドライバーを地面下へ移して隠すため、姿勢ファイル（.knh）とアニメーション（.ksanim）を書き換える。

HUROSIKI のドライバーはカウル内に寝そべっていて外から見えない。AC はドライバーモデルを
必ず表示し、driver3d.ini の POSITION も効かないため、骨格の基準ノード（腰）の位置を
地面下にずらして見えなくする。
ステアリングアニメーションは全フレームで腰の位置を上書きするので、姿勢ファイルだけでなく
アニメーション側も同じ位置に書き換える必要がある。

使い方: python3 hide_driver.py <元ファイル(.knh / .ksanim)> <出力ファイル>
"""
import struct
import sys

ROOT_BONE = "DRIVER:RIG_Center"   # 骨格全体の基準（腰）
HIDDEN_POS = (0.0, -5.0, 0.0)     # 車両原点から5m下


def _name(data, pos):
    n = struct.unpack_from("<i", data, pos)[0]
    return data[pos + 4:pos + 4 + n].decode("utf-8", "replace"), pos + 4 + n


def convert_knh(data):
    """姿勢ファイル: ノード名・4x4行列・子の数が入れ子で並ぶ。"""
    pos = 0
    moved = 0

    def node():
        nonlocal pos, moved
        name, pos = _name(data, pos)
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
    return moved, pos


def convert_ksanim(data):
    """アニメーション: バージョン・ノード数のあと、ノードごとに名前・フレーム数・フレーム列。"""
    version, count = struct.unpack_from("<ii", data, 0)
    pos = 8
    moved = 0
    for _ in range(count):
        name, pos = _name(data, pos)
        frames = struct.unpack_from("<i", data, pos)[0]
        pos += 4
        if version == 1:
            size, offset = 64, 48   # 4x4行列。平行移動は 12〜14 番目
        else:
            size, offset = 40, 16   # 回転(4)・位置(3)・拡大(3)
        if name == ROOT_BONE:
            for f in range(frames):
                struct.pack_into("<3f", data, pos + f * size + offset, *HIDDEN_POS)
            moved += 1
        pos += frames * size
    return moved, pos


def convert(src, dst):
    data = bytearray(open(src, "rb").read())
    moved, end = convert_ksanim(data) if src.lower().endswith(".ksanim") else convert_knh(data)
    if end != len(data) or moved != 1:
        raise SystemExit("%s の構造が想定と違います（%s が %d 個、読み取り %d/%d バイト）" % (
            src, ROOT_BONE, moved, end, len(data)))
    open(dst, "wb").write(data)


if __name__ == "__main__":
    convert(sys.argv[1], sys.argv[2])
