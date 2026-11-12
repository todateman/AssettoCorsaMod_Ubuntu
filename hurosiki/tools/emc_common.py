"""HUROSIKI 車両MOD用の共通処理（ログ読み込み・パラメータ入出力・補間）。

標準ライブラリのみで動作する。
"""
import csv
import json
import math
import os

G = 9.80665  # 重力加速度 [m/s2]

TOOLS_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT_DIR = os.path.dirname(TOOLS_DIR)
PARAMS_PATH = os.path.join(ROOT_DIR, "params.json")
BUILD_DIR = os.path.join(ROOT_DIR, "build")
DEFAULT_LOG = os.path.expanduser("~/Downloads/LOG0672_燃料消費量燃費補正済.CSV")

# 実走ログの列名
COL = {
    "t": "走行時間(秒)",
    "v_kmh": "速度(km/h)",
    "lap": "ラップ数(周目)",
    "rpm": "回転数(rpm)",
    "inj_ms": "燃料噴射時間(ms)",
    "dist": "走行距離積算(m)",
    "fuel_ml": "積算燃料消費量(ml)",
    "alt": "標高(m)",
    "lat": "lat(緯度)",
    "lng": "lng(経度)",
    "air_temp": "気温(C)",
    "press_kpa": "気圧(kPa)",
}


def load_params():
    with open(PARAMS_PATH, encoding="utf-8") as f:
        return json.load(f)


def save_params(params):
    with open(PARAMS_PATH, "w", encoding="utf-8") as f:
        json.dump(params, f, ensure_ascii=False, indent=2)
        f.write("\n")


def load_log(path):
    """実走ログCSVを読み、列ごとの float リストの辞書を返す。

    同一時刻の重複行（ロガーの二重書き込み）は後の行を残して除去する。
    """
    with open(path, encoding="utf-8-sig", newline="") as f:
        rows = list(csv.reader(f))
    head = {name: i for i, name in enumerate(rows[0])}
    missing = [c for c in COL.values() if c not in head]
    if missing:
        raise ValueError("ログに必要な列がありません: %s" % ", ".join(missing))

    def num(row, name):
        try:
            return float(row[head[name]])
        except (ValueError, IndexError):
            return float("nan")

    log = {k: [] for k in COL}
    last_t = None
    dropped = 0
    for row in rows[1:]:
        t = num(row, COL["t"])
        if last_t is not None and t <= last_t:
            # 時刻が進んでいない行は直前の行を置き換える
            if t == last_t:
                for k in COL:
                    log[k][-1] = num(row, COL[k])
            dropped += 1
            continue
        for k in COL:
            log[k].append(num(row, COL[k]))
        last_t = t
    log["v"] = [x / 3.6 for x in log["v_kmh"]]
    log["n"] = len(log["t"])
    log["dropped_rows"] = dropped
    return log


def interp(xs, ys, x):
    """区分線形補間（範囲外は端の値）。"""
    if x <= xs[0]:
        return ys[0]
    if x >= xs[-1]:
        return ys[-1]
    lo, hi = 0, len(xs) - 1
    while hi - lo > 1:
        mid = (lo + hi) // 2
        if xs[mid] <= x:
            lo = mid
        else:
            hi = mid
    f = (x - xs[lo]) / (xs[hi] - xs[lo])
    return ys[lo] * (1 - f) + ys[hi] * f


def air_density(temp_c, press_kpa):
    """乾燥空気の密度 [kg/m3]。"""
    return press_kpa * 1000.0 / (287.05 * (temp_c + 273.15))


def synced_rpm(v, radius, gear_ratio):
    """車速 [m/s] に対する、クラッチ直結時のエンジン回転数 [rpm]。"""
    return v / radius * 60.0 / (2.0 * math.pi) * gear_ratio


class Elevation:
    """周回内距離 → 標高の周期プロファイル。"""

    def __init__(self, lap_length, bin_m, heights):
        self.lap_length = lap_length
        self.bin_m = bin_m
        self.h = heights

    def at(self, s):
        n = len(self.h)
        x = (s % self.lap_length) / self.bin_m
        k = int(x) % n
        f = x - int(x)
        return self.h[k] * (1 - f) + self.h[(k + 1) % n] * f

    def slope(self, s, span=30.0):
        """位置 s 周辺 span [m] の平均勾配（上りが正）。"""
        return (self.at(s + span / 2) - self.at(s - span / 2)) / span


def lap_starts(log):
    """各周回の開始時点の積算距離を返す {周回番号: 距離}。"""
    starts = {}
    for i in range(log["n"]):
        starts.setdefault(int(log["lap"][i]), log["dist"][i])
    return starts


def lap_position(log, starts, lap_length, i):
    """行 i の周回内距離 [m]。1周目はピットからの出走なので次周の開始位置から逆算する。"""
    lap = int(log["lap"][i])
    if lap == 1 and 2 in starts:
        return log["dist"][i] - starts[2] + lap_length
    return log["dist"][i] - starts[lap]


def variants(params):
    """車両バリエーションの一覧。各要素に car_id を補って返す。"""
    out = []
    for var in params["variants"]:
        var = dict(var)
        var["car_id"] = params["car_id"] + var["suffix"]
        out.append(var)
    return out


def find_variant(params, car_id=None):
    """car_id（省略時は先頭）に対応するバリエーション。"""
    items = variants(params)
    if car_id is None:
        return items[0]
    for var in items:
        if var["car_id"] == car_id:
            return var
    raise KeyError("未定義の車両です: %s" % car_id)


def resistance(params, profile="identified", for_ac=False):
    """走行抵抗の係数 (c0 [m/s2], k [1/m]) を返す。減速度 = c0 + k*v^2。

    for_ac=True のときだけ AC 合わせ込み倍率（ac_tuning）を掛ける（AC に書き出す値）。
    """
    idn, tune = params["identified"], params["ac_tuning"]
    if profile == "identified":
        scale = idn.get("replay_resistance_scale", 1.0)
        crr, k = idn["crr"] * scale, idn["aero_k"] * scale
    else:
        prof = params["resistance_profiles"][profile]
        crr, k = prof["crr"], prof["aero_k"]
    if not for_ac:
        return crr * G, k
    return crr * G * tune["rolling_resistance_scale"], k * tune["cda_scale"]


def torque_points(params, for_ac=False):
    """エンジン軸トルク曲線 [(直結rpm, Nm), ...]。power.lut とシミュレーションで共通に使う。

    中速域は実走ログ同定値。ログの点数が足りない低速・高速域は assumed の加速度表で補う。
    最初の点より低回転は一定、最後の点の先はリミッターまで同じ傾きで延ばす。
    """
    idn, spec, assumed = params["identified"], params["spec"], params["assumed"]
    radius, gear = idn["tyre_radius"], spec["gear_ratio"]
    m_eff = idn["total_mass"] * assumed["rotating_mass_factor"]
    scale = params["ac_tuning"]["torque_scale"] if for_ac else 1.0

    def from_accel(kmh, acc):
        return (round(synced_rpm(kmh / 3.6, radius, gear)), acc * m_eff * radius / gear)

    mid = [(r, t) for r, t in idn["torque_curve"]]
    low = [from_accel(*p) for p in assumed.get("low_speed_accel", [])]
    high = [from_accel(*p) for p in assumed.get("high_speed_accel", [])]
    pts = [p for p in low if p[0] < mid[0][0]] + mid + [p for p in high if p[0] > mid[-1][0]]
    limiter = assumed["limiter_rpm"]
    if pts[-1][0] < limiter:
        slope = (pts[-1][1] - pts[-2][1]) / (pts[-1][0] - pts[-2][0])
        pts.append((limiter, max(pts[-1][1] + slope * (limiter - pts[-1][0]), 0.0)))
    return [(r, round(t * scale, 3)) for r, t in pts if r <= limiter]
