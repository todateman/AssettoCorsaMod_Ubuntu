#!/usr/bin/env python3
"""kn5 から、路面の種別（surfaces.ini の KEY）ごとの物理メッシュの三角形を取り出す。

AC は、名前が「数字 ＋ KEY」で始まるメッシュ（例: 1ROAD_01、2KERB）を、surfaces.ini のその KEY の路面として扱う。
ここでは KEY を指定して、そのメッシュの三角形をワールド座標（AC 座標）で返す。親ノードの変換行列も掛ける。

大きな kn5（数百 MB）でもテクスチャは読み飛ばすだけなので、メモリに全体を読み込まない（mmap）。

使い方: python3 kn5_surfaces.py <file.kn5>        メッシュの名前と、名前から読み取った路面の種別ごとの数を表示
"""
import mmap
import re
import struct
import sys
from collections import Counter

SURFACE_RE = re.compile(r"^\d+([A-Za-z_]+?)(?:[_\-.]|\d|$)")


class Reader:
    def __init__(self, buf):
        self.b, self.p = buf, 0

    def skip_counted(self, size):
        """個数（int）を読み、個数 × size バイトを読み飛ばす。"""
        n = self.take("i")
        self.p += n * size

    def take(self, fmt):
        vals = struct.unpack_from("<" + fmt, self.b, self.p)
        self.p += struct.calcsize("<" + fmt)
        return vals if len(vals) > 1 else vals[0]

    def string(self):
        n = self.take("i")
        s = bytes(self.b[self.p:self.p + n]).decode("utf-8", "replace")
        self.p += n
        return s


def surface_key(name, keys):
    """メッシュ名が「数字 ＋ KEY」で始まるなら、その KEY（keys のうち一致する最も長いもの）。"""
    m = re.match(r"^\d+(.*)$", name)
    if not m:
        return None
    rest = m.group(1).upper()
    hit = [k for k in keys if rest.startswith(k.upper())]
    return max(hit, key=len) if hit else None


def mul(a, b):
    """4x4 行列（16 個の float、行優先）の積 a·b（AC の kn5 は行ベクトル × 行列）。"""
    return tuple(sum(a[r * 4 + k] * b[k * 4 + c] for k in range(4)) for r in range(4) for c in range(4))


def meshes(path, want=None, names=None):
    """(メッシュ名, 変換行列, 頂点 [(x, y, z)], 三角形の頂点番号 [(i, j, k)]) を順に返す。

    want(name) が偽のメッシュは頂点を読まない（名前だけ見て飛ばす）。names にリストを渡すと、すべてのメッシュの名前を足す。
    """
    with open(path, "rb") as f:
        buf = mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ)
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
        out = []
        ident = (1.0, 0, 0, 0, 0, 1.0, 0, 0, 0, 0, 1.0, 0, 0, 0, 0, 1.0)

        def node(parent):
            cls = r.take("i")
            name = r.string()
            nchild = r.take("i")
            r.take("B")
            mat = parent
            if cls == 1:
                m = r.take("16f")
                mat = mul(m, parent)
            elif cls == 2:
                r.p += 3
                nv = r.take("i")
                if names is not None:
                    names.append(name)
                if want is None or want(name):
                    raw = struct.unpack_from("<%df" % (nv * 11), buf, r.p)
                    verts = [raw[i * 11:i * 11 + 3] for i in range(nv)]
                    r.p += nv * 44
                    ni = r.take("i")
                    idx = struct.unpack_from("<%dH" % ni, buf, r.p)
                    r.p += ni * 2
                    out.append((name, parent, verts, [idx[i:i + 3] for i in range(0, ni - 2, 3)]))
                else:
                    r.p += nv * 44
                    r.skip_counted(2)
                r.p += 4 + 4 + 8 + 16 + 1
            elif cls == 3:
                r.p += 3
                for _ in range(r.take("i")):
                    r.string()
                    r.p += 64
                r.skip_counted(76)
                r.skip_counted(2)
                r.p += 4 + 4 + 8
            else:
                raise ValueError("未知のノード種別 %d（%s）" % (cls, name))
            for _ in range(nchild):
                node(mat)

        node(ident)
        buf.close()
    return out


def triangles(paths, keys):
    """kn5 の一覧から、keys（路面の KEY）のメッシュの三角形 [(KEY, (p0, p1, p2)), ...] をワールド座標で返す。"""
    tris = []
    for path in paths:
        for name, m, verts, faces in meshes(path, lambda n: surface_key(n, keys) is not None):
            key = surface_key(name, keys)
            w = [(x * m[0] + y * m[4] + z * m[8] + m[12], x * m[1] + y * m[5] + z * m[9] + m[13],
                  x * m[2] + y * m[6] + z * m[10] + m[14]) for x, y, z in verts]
            tris += [(key, (w[a], w[b], w[c])) for a, b, c in faces]
    return tris


if __name__ == "__main__":
    names = []
    meshes(sys.argv[1], lambda n: False, names)
    print("メッシュ %d 個" % len(names))
    pref = Counter(re.sub(r"[_\-.\d].*$", "", re.sub(r"^\d+", "", n)) for n in names if re.match(r"^\d+", n))
    print("「数字 ＋ 名前」のメッシュ: %s" % ", ".join("%s=%d" % kv for kv in pref.most_common(30)))
