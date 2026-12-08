"""実走の再現（Real2Sim）の共通処理。

- 実走ログ（Chibi-T_Furoshiki_Logger の CSV）の読み込み。記録日時（実時刻）も残す
- コース MOD の物理メッシュの高さ（x, z → y と路面の種別）
- 走行ライン（コースウォークで決めた「バンクの始まりから内側へ何 m」を、AC のコースの断面に当てはめたもの）
- GPS の緯度経度 → AC の座標（register.py が求めた剛体変換）

AC の座標は X = 東、Z = 南（上から見て、+Z が南）。高さは Y。
"""
import csv
import json
import math
import os
import sys
from datetime import datetime

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
REPO = os.path.dirname(ROOT)
BUILD = os.path.join(ROOT, "build")
sys.path.insert(0, os.path.join(REPO, "tools"))
sys.path.insert(0, os.path.join(REPO, "hiroshima", "tools"))
sys.path.insert(0, os.path.join(REPO, "hurosiki", "tools"))

AC_DIR = os.environ.get("AC_DIR", os.path.expanduser("~/.local/share/Steam/steamapps/common/assettocorsa"))
EARTH_R = 6378137.0


def motegi_layout():
    """motegi/tools/build_layout.py（MOD の AI ライン・ダミーの読み取り、ダミーノード、地図）。同じ名前のモジュールと混ざらないよう、パスを指定して読む。"""
    import importlib.util
    if "motegi_build_layout" not in sys.modules:
        spec = importlib.util.spec_from_file_location("motegi_build_layout", os.path.join(REPO, "motegi", "tools", "build_layout.py"))
        mod = importlib.util.module_from_spec(spec)
        sys.modules["motegi_build_layout"] = mod
        spec.loader.exec_module(mod)
    return sys.modules["motegi_build_layout"]


def load_params():
    with open(os.path.join(ROOT, "params.json"), encoding="utf-8") as f:
        return json.load(f)


def media(p, name):
    """素材フォルダ（params.json の media_dir）の中のパス。"""
    return os.path.join(os.path.expanduser(p["media_dir"]), name)


def source_dir(p):
    return os.path.join(AC_DIR, "content", "tracks", p["source"]["track"])


# ---------------------------------------------------------------- 実走ログ
LOG_COLS = {
    "wall": "記録日時", "kmh": "速度(km/h)", "lap": "ラップ数(周目)", "run_t": "走行時間(秒)", "rpm": "回転数(rpm)",
    "inj_ms": "燃料噴射時間(ms)", "dist": "走行距離積算(m)", "fuel": "積算燃料消費量(ml)", "lat": "lat(緯度)",
    "lng": "lng(経度)", "alt": "標高(m)",
}


def wall_seconds(text):
    """'2026/10/25 12:23:08.3' → その日の 0 時からの秒。"""
    d = datetime.strptime(text.strip(), "%Y/%m/%d %H:%M:%S.%f")
    return d.hour * 3600 + d.minute * 60 + d.second + d.microsecond / 1e6


def clock_of(sec):
    """その日の 0 時からの秒 → 'HH:MM:SS.s'。"""
    return "%02d:%02d:%04.1f" % (sec // 3600, sec // 60 % 60, sec % 60)


class Log:
    """実走ログ。列ごとの numpy 配列。t は記録日時（その日の 0 時からの秒）。

    ロガーは同じ時刻を 2 行書くことがあるので、時刻が進んでいない行は後の行で置き換える。
    """

    def __init__(self, path):
        with open(path, encoding="utf-8-sig", newline="") as f:
            rows = list(csv.reader(f))
        head = {k: i for i, k in enumerate(rows[0])}
        out = {k: [] for k in LOG_COLS}
        last = None

        def num(r, name):
            try:
                return float(r[head[name]])
            except (ValueError, IndexError):
                return float("nan")

        for r in rows[1:]:
            t = wall_seconds(r[head[LOG_COLS["wall"]]])
            vals = {k: (t if k == "wall" else num(r, c)) for k, c in LOG_COLS.items()}
            if last is not None and t <= last:
                if t == last:
                    for k in LOG_COLS:
                        out[k][-1] = vals[k]
                continue
            for k in LOG_COLS:
                out[k].append(vals[k])
            last = t
        for k, v in out.items():
            setattr(self, k, np.array(v))
        self.t = self.wall
        self.v = self.kmh / 3.6
        self.n = len(self.t)
        self.gnss = (self.lat > 30) & (self.lng > 100)
        self.path = path

    def at(self, name, t):
        return np.interp(t, self.t, getattr(self, name))


def bursts(log, params):
    """加速（燃料噴射）の区間 [(噴射開始の時刻, クラッチがつながった時刻, 噴射終了の時刻), ...]。

    hurosiki/tools/analyze_log.py と同じ決め方: 噴射が gap_s 以内に途切れたものはつなぐ。3 秒未満は捨てる。
    クラッチがつながった時刻は、噴射開始後に回転数が clutch_rpm を超えた時刻（実車の始動遅れの終わり）。
    """
    b = params["burst"]
    on = log.inj_ms > 0
    runs, i = [], 0
    while i < log.n:
        if on[i]:
            j = i
            while j + 1 < log.n and on[j + 1]:
                j += 1
            if runs and log.t[i] - log.t[runs[-1][1]] < b["gap_s"]:
                runs[-1] = (runs[-1][0], j)
            else:
                runs.append((i, j))
            i = j + 1
        else:
            i += 1
    out = []
    for a, e in runs:
        if log.t[e] - log.t[a] < b["min_s"]:
            continue
        k = a
        while k < e and log.rpm[k] < b["clutch_rpm"]:
            k += 1
        out.append((float(log.t[a]), float(log.t[k]), float(log.t[e])))
    return out


# ---------------------------------------------------------------- 物理メッシュ
class Height:
    """コース MOD の物理メッシュの高さ。at(x, z) → (y, 路面の種別) か None。

    AC は名前が「数字 ＋ KEY」のメッシュを路面として扱う（tools/kn5_surfaces.py）。同じ場所に重なる面は、高い方をとる。
    """

    def __init__(self, p, cell=2.0, fixed=False):
        """fixed: 再生用のコースの高さ（fix_elevation.py の補正を足した高さ）を返す。"""
        import kn5_surfaces
        self.fix = ElevationFix.load() if fixed and p.get("elevation", {}).get("fix") else None
        cache = os.path.join(BUILD, "physics_tris.npz")
        keys = p["source"]["surfaces"]
        if os.path.exists(cache):
            z = np.load(cache, allow_pickle=False)
            self.T, self.K, self.keys = z["T"], z["K"], [str(k) for k in z["keys"]]
        else:
            tris = kn5_surfaces.triangles([os.path.join(source_dir(p), f) for f in p["source"]["physics_kn5"]], keys)
            self.T = np.array([t for _, t in tris], float)
            self.K = np.array([keys.index(k) for k, _ in tris])
            self.keys = keys
            os.makedirs(BUILD, exist_ok=True)
            np.savez(cache, T=self.T, K=self.K, keys=np.array(keys))
        self.cell = cell
        mn = np.floor(self.T[:, :, [0, 2]].min(1) / cell).astype(int)
        mx = np.floor(self.T[:, :, [0, 2]].max(1) / cell).astype(int)
        self.grid = {}
        for i in range(len(self.T)):
            for gx in range(mn[i, 0], mx[i, 0] + 1):
                for gz in range(mn[i, 1], mx[i, 1] + 1):
                    self.grid.setdefault((gx, gz), []).append(i)

    def at(self, x, z):
        best = None
        for i in self.grid.get((int(math.floor(x / self.cell)), int(math.floor(z / self.cell))), ()):
            a, b, c = self.T[i]
            v0x, v0z = c[0] - a[0], c[2] - a[2]
            v1x, v1z = b[0] - a[0], b[2] - a[2]
            v2x, v2z = x - a[0], z - a[2]
            d00, d01, d11 = v0x * v0x + v0z * v0z, v0x * v1x + v0z * v1z, v1x * v1x + v1z * v1z
            d20, d21 = v2x * v0x + v2z * v0z, v2x * v1x + v2z * v1z
            den = d00 * d11 - d01 * d01
            if abs(den) < 1e-12:
                continue
            u, v = (d11 * d20 - d01 * d21) / den, (d00 * d21 - d01 * d20) / den
            if u >= -1e-6 and v >= -1e-6 and u + v <= 1 + 1e-6:
                y = a[1] + u * (c[1] - a[1]) + v * (b[1] - a[1])
                if best is None or y > best[0]:
                    best = (float(y), self.keys[self.K[i]])
        if best and self.fix:
            best = (best[0] + float(self.fix.dy(np.array([[x, z]]))[0]), best[1])
        return best


# ---------------------------------------------------------------- 起伏の補正
class ElevationFix:
    """再生用のコースの高さの補正（fix_elevation.py が build/elevation_fix.npz に書く）。

    実車のラインの上の点 P_i（間隔 step_m）に補正量 D_i があり、場所 q の補正はガウスの重み
    g_i = exp(-|q - P_i|^2 / 2σ^2) による加重平均 Σ g_i D_i / (Σ g_i + g0)。
    ラインの近く（コースの幅の中）では Σ g_i が大きいので D_i そのものになり、ラインから離れると g0 が勝って 0 に近づく。
    """
    PATH = os.path.join(BUILD, "elevation_fix.npz")

    def __init__(self, P, D, sigma, g0):
        self.P, self.D, self.sigma, self.g0 = np.asarray(P, float), np.asarray(D, float), float(sigma), float(g0)
        self.lo, self.hi = self.P.min(0) - 6 * sigma, self.P.max(0) + 6 * sigma

    @classmethod
    def load(cls):
        if not os.path.exists(cls.PATH):
            raise SystemExit("起伏の補正がありません（先に fix_elevation.py を実行してください）: " + cls.PATH)
        z = np.load(cls.PATH)
        return cls(z["P"], z["D"], z["sigma"], z["g0"])

    def save(self):
        np.savez(self.PATH, P=self.P, D=self.D, sigma=self.sigma, g0=self.g0)

    def dy(self, xz, chunk=20000):
        """点 [(x, z), ...] の補正量 [m]。"""
        xz = np.asarray(xz, float)
        out = np.zeros(len(xz))
        near = np.flatnonzero(np.all((xz >= self.lo) & (xz <= self.hi), axis=1))
        k = -0.5 / self.sigma ** 2
        for a in range(0, len(near), chunk):
            idx = near[a:a + chunk]
            q = xz[idx]
            d2 = ((q[:, None, :] - self.P[None, :, :]) ** 2).sum(-1)
            g = np.exp(d2 * k)
            out[idx] = (g @ self.D) / (g.sum(1) + self.g0)
        return out


# ---------------------------------------------------------------- 閉じた折れ線
class Loop:
    """閉じた折れ線（AC の x, z）。距離 s での位置・向き・左向きの法線と、点からの射影。"""

    def __init__(self, xz):
        self.p = np.asarray(xz, float)
        self.n = len(self.p)
        seg = np.linalg.norm(np.roll(self.p, -1, 0) - self.p, axis=1)
        self.cum = np.r_[0.0, np.cumsum(seg)]
        self.length = float(self.cum[-1])

    def at(self, s):
        s = np.asarray(s, float) % self.length
        i = np.clip(np.searchsorted(self.cum, s, side="right") - 1, 0, self.n - 1)
        f = (s - self.cum[i]) / np.maximum(self.cum[i + 1] - self.cum[i], 1e-9)
        a, b = self.p[i], self.p[(i + 1) % self.n]
        return a + (b - a) * np.asarray(f)[..., None]

    def heading(self, s, span=2.0):
        d = self.at(np.asarray(s) + span) - self.at(np.asarray(s) - span)
        return d / np.linalg.norm(d, axis=-1, keepdims=True)

    def left(self, s):
        """走行方向の左（X = 東、Z = 南なので、(fz, -fx)）。"""
        f = self.heading(s)
        return np.stack([f[..., 1], -f[..., 0]], -1)

    def project(self, xz, near=None, window=60.0):
        """点の列 → (距離 s, 左が正の横ずれ)。near を渡すと、その距離の前後 window [m] だけを探す。"""
        xz = np.atleast_2d(np.asarray(xz, float))
        a = self.p
        b = np.roll(self.p, -1, 0)
        d = b - a
        l2 = np.maximum((d ** 2).sum(1), 1e-12)
        out_s, out_e = np.zeros(len(xz)), np.zeros(len(xz))
        for k, q in enumerate(xz):
            if near is None:
                idx = np.arange(self.n)
            else:
                c = int(np.searchsorted(self.cum, near[k] % self.length))
                w = int(window / (self.length / self.n)) + 2
                idx = np.arange(c - w, c + w) % self.n
            t = np.clip(((q - a[idx]) * d[idx]).sum(1) / l2[idx], 0, 1)
            foot = a[idx] + d[idx] * t[:, None]
            e2 = ((foot - q) ** 2).sum(1)
            j = int(np.argmin(e2))
            i = idx[j]
            out_s[k] = self.cum[i] + t[j] * math.sqrt(l2[i])
            # 左が正: 進行方向 (dx, dz) の左は (dz, -dx)
            r = q - foot[j]
            out_e[k] = (r[0] * d[i][1] - r[1] * d[i][0]) / math.sqrt(l2[i])
        return out_s, out_e


def smooth_periodic(a, half):
    k = np.ones(2 * half + 1) / (2 * half + 1)
    return np.convolve(np.r_[a[-half:], a, a[:half]], k, "valid")


# ---------------------------------------------------------------- 走行ライン
def load_lane():
    """build_lane.py が作った走行ライン（1 m 間隔、ゴールではなく MOD の AI ラインの 0 m から）。"""
    with open(os.path.join(BUILD, "lane.json"), encoding="utf-8") as f:
        d = json.load(f)
    d["loop"] = Loop(np.array(d["xz"]))
    return d


# ---------------------------------------------------------------- GPS → AC
def gnss_local(p, lat, lng):
    """緯度経度 → 基準点からの東・南 [m]（AC の X・Z と同じ向き）。"""
    lat0, lng0 = p["register"]["origin"]
    e = (np.asarray(lng) - lng0) * math.radians(1) * EARTH_R * math.cos(math.radians(lat0))
    n = (np.asarray(lat) - lat0) * math.radians(1) * EARTH_R
    return np.stack([e, -n], -1)


def load_registration():
    with open(os.path.join(BUILD, "registration.json"), encoding="utf-8") as f:
        return json.load(f)


def to_ac(p, reg, lat, lng):
    """緯度経度 → AC の (x, z)。"""
    th = reg["rotation_rad"]
    rm = np.array([[math.cos(th), math.sin(th)], [-math.sin(th), math.cos(th)]])
    return gnss_local(p, lat, lng) @ rm + np.array(reg["translation"])
