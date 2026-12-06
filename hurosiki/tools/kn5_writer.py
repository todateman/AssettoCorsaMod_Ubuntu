"""Assetto Corsa の kn5 モデルファイルを書き出す最小限のライブラリ（標準ライブラリのみ）。

座標系: X=左, Y=上, Z=前（右手系）。三角形は外から見て反時計回り。
UV は左上原点（v=0 が画像の上端）。
"""
import math
import struct


def _string(s):
    data = s.encode("utf-8")
    return struct.pack("<i", len(data)) + data


class Material:
    def __init__(self, name, shader="ksPerPixel", props=None, textures=None, alpha_test=False, alpha_blend=False):
        self.name = name
        self.shader = shader
        self.props = props or {}        # {プロパティ名: float}
        self.textures = textures or {}  # {サンプラ名: テクスチャ名}
        self.alpha_test = alpha_test    # True: 透明な画素を抜く（木や標識。シェーダーは ksPerPixelAT）
        self.alpha_blend = alpha_blend  # True: 半透明（ガラス）。深度は書き込まない

    def pack(self):
        out = _string(self.name) + _string(self.shader)
        # アルファブレンド, アルファテスト, 深度モード（0 = 通常, 1 = 読むだけ）
        out += struct.pack("<BBi", int(self.alpha_blend), int(self.alpha_test), int(self.alpha_blend))
        out += struct.pack("<i", len(self.props))
        for key, val in self.props.items():
            out += _string(key) + struct.pack("<f", float(val)) + b"\0" * 36
        out += struct.pack("<i", len(self.textures))
        for slot, (sampler, tex) in enumerate(self.textures.items()):
            out += _string(sampler) + struct.pack("<i", slot) + _string(tex)
        return out


class Mesh:
    """頂点 = (位置3, 法線3, uv2)。接線は書き出し時に補う。"""

    def __init__(self, name, material_id):
        self.name = name
        self.material_id = material_id
        self.vertices = []
        self.indices = []
        self.renderable = True   # False: 当たり判定だけのメッシュ（描画しない）
        self.transparent = False  # True: 半透明のメッシュ（不透明なものの後に描かれる）
        self.cast_shadows = True

    def add_vertex(self, pos, normal, uv):
        length = math.sqrt(sum(c * c for c in normal)) or 1.0
        self.vertices.append((tuple(pos), tuple(c / length for c in normal), tuple(uv)))
        return len(self.vertices) - 1

    def add_tri(self, a, b, c):
        self.indices += [a, b, c]

    def add_quad(self, a, b, c, d):
        """a→b→c→d が外から見て反時計回りの四角形。"""
        self.indices += [a, b, c, a, c, d]

    def pack(self):
        if len(self.vertices) > 65535:
            raise ValueError("メッシュ %s の頂点数が上限を超えています" % self.name)
        out = struct.pack("<i", 2) + _string(self.name) + struct.pack("<iB", 0, 1)
        out += struct.pack("<BBB", int(self.cast_shadows), 1, int(self.transparent))  # 影を落とす, 表示, 半透明
        out += struct.pack("<i", len(self.vertices))
        for pos, nrm, uv in self.vertices:
            # 接線: 法線と直交する向きを1つ選ぶ（法線マップは使わないので厳密でなくてよい）
            ref = (0.0, 0.0, 1.0) if abs(nrm[2]) < 0.9 else (1.0, 0.0, 0.0)
            tan = (ref[1] * nrm[2] - ref[2] * nrm[1],
                   ref[2] * nrm[0] - ref[0] * nrm[2],
                   ref[0] * nrm[1] - ref[1] * nrm[0])
            tl = math.sqrt(sum(c * c for c in tan)) or 1.0
            out += struct.pack("<11f", *pos, *nrm, *uv, *(c / tl for c in tan))
        out += struct.pack("<i", len(self.indices))
        out += struct.pack("<%dH" % len(self.indices), *self.indices)
        out += struct.pack("<ii", self.material_id, 0)  # マテリアル, レイヤー
        out += struct.pack("<ff", 0.0, 0.0)             # LOD in/out
        # 境界球
        xs = [v[0] for v in self.vertices]
        centre = [(min(p[a] for p in xs) + max(p[a] for p in xs)) / 2 for a in range(3)]
        radius = max(math.sqrt(sum((p[a] - centre[a]) ** 2 for a in range(3))) for p in xs)
        out += struct.pack("<4f", *centre, radius)
        out += struct.pack("<B", int(self.renderable))  # 描画対象
        return out


class ArrayMesh(Mesh):
    """numpy 配列から作るメッシュ（頂点の多いスキャンモデル用。書き出しも配列のまままとめて行う）。

    pos, nrm: (n,3)、uv: (n,2)、tri: (m,3)。頂点は 65535 個まで。
    """

    def __init__(self, name, material_id, pos, nrm, uv, tri):
        import numpy as np
        super().__init__(name, material_id)
        self.pos = np.asarray(pos, np.float32)
        n = np.asarray(nrm, np.float32)
        self.nrm = n / np.maximum(np.linalg.norm(n, axis=1, keepdims=True), 1e-12)
        self.uv = np.asarray(uv, np.float32)
        self.tri = np.asarray(tri, np.int64)

    def pack(self):
        import numpy as np
        nv = len(self.pos)
        if nv > 65535:
            raise ValueError("メッシュ %s の頂点数が上限を超えています" % self.name)
        out = struct.pack("<i", 2) + _string(self.name) + struct.pack("<iB", 0, 1)
        out += struct.pack("<BBB", int(self.cast_shadows), 1, int(self.transparent))
        out += struct.pack("<i", nv)
        nrm = self.nrm
        ref = np.where((np.abs(nrm[:, 2]) < 0.9)[:, None], [0.0, 0.0, 1.0], [1.0, 0.0, 0.0])
        tan = np.cross(ref, nrm)
        tan /= np.maximum(np.linalg.norm(tan, axis=1, keepdims=True), 1e-12)
        out += np.concatenate([self.pos, nrm, self.uv, tan], 1).astype("<f4").tobytes()
        idx = self.tri.ravel()
        out += struct.pack("<i", len(idx)) + idx.astype("<u2").tobytes()
        out += struct.pack("<ii", self.material_id, 0)
        out += struct.pack("<ff", 0.0, 0.0)
        centre = (self.pos.min(0) + self.pos.max(0)) / 2
        radius = float(np.linalg.norm(self.pos - centre, axis=1).max())
        out += struct.pack("<4f", *centre.tolist(), radius)
        out += struct.pack("<B", int(self.renderable))
        return out


def split_arrays(pos, nrm, uv, tri, limit=65000):
    """頂点が limit を超えるメッシュを、三角形のまとまりごとに分ける。戻り値: [(pos, nrm, uv, tri)]。"""
    import numpy as np
    tri = np.asarray(tri, np.int64)
    chunks, start = [], 0
    step = max(1000, int(len(tri) * limit / max(len(pos), 1) * 0.9))
    while start < len(tri):
        size = min(step, len(tri) - start)
        while True:
            part = tri[start:start + size]
            used = np.unique(part)
            if len(used) <= limit or size <= 1:
                break
            size //= 2
        remap = np.full(len(pos), -1, np.int64)
        remap[used] = np.arange(len(used))
        chunks.append((pos[used], nrm[used], uv[used], remap[part]))
        start += size
    return chunks


class Node:
    """変換ノード（ダミー）。子に Node か Mesh を持つ。"""

    def __init__(self, name, pos=(0.0, 0.0, 0.0), children=None, axes=None):
        self.name = name
        self.pos = pos
        # 回転: (X軸, Y軸, Z軸) の単位ベクトル。X=左, Y=上, Z=前。省略時は回転なし
        self.axes = axes or ((1, 0, 0), (0, 1, 0), (0, 0, 1))
        self.children = children or []

    def add(self, child):
        self.children.append(child)
        return child

    def pack(self):
        out = struct.pack("<i", 1) + _string(self.name) + struct.pack("<iB", len(self.children), 1)
        x, y, z = self.pos
        ax, ay, az = self.axes
        out += struct.pack("<16f", *ax, 0, *ay, 0, *az, 0, x, y, z, 1)
        for child in self.children:
            out += child.pack()
        return out


def write_kn5(path, root, materials, textures=None):
    """textures: {テクスチャ名: 画像ファイルのバイト列（PNG/DDS）}"""
    textures = textures or {}
    out = b"sc6969" + struct.pack("<i", 5)
    out += struct.pack("<i", len(textures))
    for name, data in textures.items():
        out += struct.pack("<i", 1) + _string(name) + struct.pack("<i", len(data)) + data
    out += struct.pack("<i", len(materials))
    for mat in materials:
        out += mat.pack()
    out += root.pack()
    with open(path, "wb") as f:
        f.write(out)
