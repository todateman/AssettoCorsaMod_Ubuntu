#!/usr/bin/env python3
"""kn5 ファイルの構造を読み出して表示する検証用ツール。

使い方: python3 kn5_reader.py <file.kn5> [--mesh]
"""
import struct
import sys


class Reader:
    def __init__(self, data):
        self.b = data
        self.p = 0

    def take(self, fmt):
        vals = struct.unpack_from("<" + fmt, self.b, self.p)
        self.p += struct.calcsize("<" + fmt)
        return vals if len(vals) > 1 else vals[0]

    def string(self):
        n = self.take("i")
        s = self.b[self.p:self.p + n].decode("utf-8", "replace")
        self.p += n
        return s

    def skip(self, n):
        self.p += n


def read_kn5(path, show_mesh=False, out=print):
    r = Reader(open(path, "rb").read())
    magic = r.b[:6]
    r.p = 6
    version = r.take("i")
    if version > 5:
        r.take("i")  # 追加ヘッダ（未使用）
    out("magic=%r version=%d" % (magic, version))

    # テクスチャ
    ntex = r.take("i")
    out("textures: %d" % ntex)
    for _ in range(ntex):
        ttype = r.take("i")
        name = r.string()
        size = r.take("i")
        r.skip(size)
        out("  tex type=%d name=%s size=%d" % (ttype, name, size))

    # マテリアル
    nmat = r.take("i")
    out("materials: %d" % nmat)
    for _ in range(nmat):
        name = r.string()
        shader = r.string()
        blend = r.take("B")
        alpha_tested = r.take("B")
        depth = r.take("i") if version > 4 else 0
        nprop = r.take("i")
        props = []
        for _ in range(nprop):
            pname = r.string()
            val = r.take("f")
            r.skip(36)  # vec2 + vec3 + vec4
            props.append("%s=%.3g" % (pname, val))
        nsamp = r.take("i")
        samps = []
        for _ in range(nsamp):
            sname = r.string()
            slot = r.take("i")
            tex = r.string()
            samps.append("%s[%d]=%s" % (sname, slot, tex))
        out("  mat %s shader=%s blend=%d atest=%d depth=%d" % (name, shader, blend, alpha_tested, depth))
        out("      props: " + ", ".join(props))
        out("      samplers: " + ", ".join(samps))

    # ノード
    nodes = []

    def node(depth):
        cls = r.take("i")
        name = r.string()
        nchild = r.take("i")
        active = r.take("B")
        info = ""
        if cls == 1:
            m = r.take("16f")
            info = "pos=(%.3f, %.3f, %.3f)" % (m[12], m[13], m[14])
            if show_mesh:
                info += " m=" + " ".join("%.2f" % x for x in m[:12])
        elif cls == 2:
            flags = r.take("3B")
            nv = r.take("i")
            vstart = r.p
            r.skip(nv * 44)
            ni = r.take("i")
            r.skip(ni * 2)
            mat = r.take("i")
            layer = r.take("i")
            lod_in, lod_out = r.take("2f")
            bs = r.take("4f")
            renderable = r.take("B")
            info = "mesh v=%d i=%d mat=%d layer=%d lod=%.1f/%.1f flags=%s rend=%d bs=(%.2f,%.2f,%.2f r=%.2f)" % (
                nv, ni, mat, layer, lod_in, lod_out, flags, renderable, bs[0], bs[1], bs[2], bs[3])
            if show_mesh and nv:
                xs = [struct.unpack_from("<3f", r.b, vstart + 44 * k) for k in range(nv)]
                mn = [min(v[a] for v in xs) for a in range(3)]
                mx = [max(v[a] for v in xs) for a in range(3)]
                info += " bbox=(%.3f,%.3f,%.3f)-(%.3f,%.3f,%.3f)" % (*mn, *mx)
        elif cls == 3:
            flags = r.take("3B")
            nb = r.take("i")
            for _ in range(nb):
                r.string()
                r.skip(64)
            nv = r.take("i")
            r.skip(nv * 76)
            ni = r.take("i")
            r.skip(ni * 2)
            mat = r.take("i")
            layer = r.take("i")
            r.skip(8)
            info = "skinned v=%d i=%d mat=%d bones=%d" % (nv, ni, mat, nb)
        else:
            raise ValueError("未知のノード種別 %d (offset %d)" % (cls, r.p))
        nodes.append((depth, cls, name))
        out("%s[%d] %s active=%d %s" % ("  " * depth, cls, name, active, info))
        for _ in range(nchild):
            node(depth + 1)

    out("nodes:")
    node(0)
    out("読み取り終了位置 %d / ファイルサイズ %d" % (r.p, len(r.b)))
    return nodes


if __name__ == "__main__":
    read_kn5(sys.argv[1], "--mesh" in sys.argv)
