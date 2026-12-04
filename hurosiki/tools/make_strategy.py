#!/usr/bin/env python3
"""EMC Logger（AC 内アプリ）用の走行支援設定を作る。

AC のコースの AI ライン（fast_lane.ai）から標高を読み、params.json の strategy に書いた
頂上ごとに「この位置でこの速度になったら止める」表を作る。走行戦略書（suzuka_strategy_2027.md）の
頂上の止め時（crest_cut_table）と同じ考え方で、頂上を目標速度で越えるのに要る速度を、
頂上から逆向きに積分して求める。

実コースではなく AC のコース MOD の標高・距離で計算するので、AC 内の走行とそのまま合う。
作った設定で 8 周を机上で走らせ、頂上の速度・時間・燃料も表示する。

使い方: python3 make_strategy.py        （全コース × 全車両バリエーション）
出力  : build/strategies/<コース>_<レイアウト>_<車両>.json
"""
import bisect
import json
import os
import struct
import sys

from emc_common import BUILD_DIR, G, ROOT_DIR, load_params, variants
from simulate import DT, CarModel

sys.path.insert(0, os.path.join(ROOT_DIR, "ac_app", "emc_logger"))
import emc_cues  # noqa: E402  （AC 内アプリと同じ合図ロジックを使う）

AC_DIR = os.environ.get("AC_DIR", os.path.expanduser("~/.local/share/Steam/steamapps/common/assettocorsa"))
TABLE_STEP_M = 5
BRAKE_DECEL = 2.0  # 机上走行で「減速!」に従うときの減速度 [m/s2]


class Track:
    """AI ラインの距離と標高。"""

    def __init__(self, track, layout):
        path = os.path.join(AC_DIR, "content", "tracks", track, layout, "ai", "fast_lane.ai")
        with open(path, "rb") as f:
            data = f.read()
        count = struct.unpack_from("<4i", data, 0)[1]
        pts = [struct.unpack_from("<4f", data, 16 + 20 * i) for i in range(count)]
        self.s = [p[3] for p in pts]
        self.y = [p[1] for p in pts]
        self.lap_m = self.s[-1]

    def height(self, x):
        x %= self.lap_m
        i = min(max(bisect.bisect(self.s, x), 1), len(self.s) - 1)
        f = (x - self.s[i - 1]) / ((self.s[i] - self.s[i - 1]) or 1.0)
        return self.y[i - 1] * (1 - f) + self.y[i] * f

    def slope(self, x, span=10.0):
        return (self.height(x + span / 2) - self.height(x - span / 2)) / span

    def extreme(self, lo, hi, highest=True):
        """区間 [lo, hi] で最も高い（低い）位置。"""
        xs = [lo + i for i in range(int(hi - lo) + 1)]
        pick = max if highest else min
        return pick(xs, key=self.height)


def crest_cut_table(track, car, crest_m, zone_start_m, target_kmh):
    """頂上を target_kmh で越えるのに要る速度を、頂上から逆向きに積分した表 [[位置m, km/h], ...]。"""
    v2 = (target_kmh / 3.6) ** 2
    table = []
    x = crest_m
    step = 0.5
    while x >= zone_start_m - 1e-6:
        if abs((crest_m - x) / TABLE_STEP_M - round((crest_m - x) / TABLE_STEP_M)) < 1e-6:
            table.append([round(x, 1), round(v2 ** 0.5 * 3.6, 1)])
        # 惰行の減速度（勾配＋走行抵抗）ぶんだけ、手前では速度が高くなければならない
        decel = car.c0 + car.k * v2 + car.mass * G * track.slope(x - step / 2) / car.m_eff
        v2 = max(v2 + 2 * decel * step, 0.25)
        x -= step
    table.reverse()
    return table


def coast_slope_end(track, car, crest_m, on_kmh, window=25.0, step=5.0):
    """頂上の先で、惰行しても速度が上がらなくなる位置（25 m 平均の下り勾配が、on_kmh での惰行の抵抗より緩くなるところ）。

    頂上の先のくぼみまでの区間（coast_after = "dip" と同じ範囲）を超えない。
    下りが短く、その先がほぼ平ら（勾配が走行抵抗と釣り合う）なコースで、平らな所まで「加速しない」にしないために使う。
    """
    dip = track.extreme(crest_m, crest_m + 250, highest=False)
    v2 = (on_kmh / 3.6) ** 2
    need = (car.c0 + car.k * v2) * car.m_eff / (car.mass * G)     # これより急な下りなら惰行で速度が上がる
    x, descended = crest_m, False
    while x < dip:
        g = (track.height(x + window) - track.height(x)) / window
        if g < -need:
            descended = True
        elif descended:
            return x
        x += step
    return dip


def make(params, cfg, var):
    track = Track(cfg["track"], cfg["layout"])
    car = CarModel(params, var["resistance"])
    st = params["strategy"]
    bottom = track.extreme(0, track.lap_m, highest=False)
    crests = []
    for c in cfg["crests"]:
        crest_m = track.extreme(c["search_m"][0], c["search_m"][1])
        if c["coast_after"] == "bottom":
            coast_end = bottom  # コースの最低点まで加速しない
        elif c["coast_after"] == "slope":
            coast_end = coast_slope_end(track, car, crest_m, cfg["on_kmh"])  # 惰行で速度が上がる下りの間だけ
        else:
            coast_end = track.extreme(crest_m, crest_m + 250, highest=False)  # 頂上の先のくぼみまで
        zone_start = crest_m - c["zone_before_m"]
        crests.append({
            "name": c["name"],
            "crest_m": float(crest_m),
            "zone_start_m": float(zone_start),
            "coast_end_m": float(coast_end),
            "target_kmh": c["target_kmh"],
            "table": crest_cut_table(track, car, crest_m, zone_start, c["target_kmh"]),
        })
    strategy = {
        "track": cfg["track"], "layout": cfg["layout"], "car": var["car_id"],
        "lap_m": round(track.lap_m, 1), "laps": cfg["laps"], "start_m": cfg["start_m"],
        # 加速・停止の速度はコースごとに上書きできる（平坦なコースなど）
        "on_kmh": cfg.get("on_kmh", st["on_kmh"]), "off_kmh": cfg.get("off_kmh", st["off_kmh"]),
        "restart_kmh": st["restart_kmh"],
        "cut_lag_s": st["cut_lag_s"],
        "crests": crests,
    }
    if cfg.get("turns"):
        # 折り返し: 出口で on_kmh を保てる速度を、出口から逆向きに積分した表にする（頂上の止め時と同じ計算）
        strategy["turns"] = [{
            "name": t["name"], "start_m": t["start_m"], "end_m": t["end_m"], "approach_m": t["start_m"] - t["approach_m"],
            "slow_m": t["start_m"] - t["slow_m"], "off_kmh": t["off_kmh"],
            # 止める速度のすぐ下では加速させない（一瞬だけの始動を防ぐ）
            "table": [[m, min(k, t["off_kmh"] - 2.0)] for m, k in crest_cut_table(
                track, car, t["end_m"], t["start_m"] - t["approach_m"], strategy["on_kmh"] + t["margin_kmh"])],
        } for t in cfg["turns"]]
    if "accel_lag_s" in cfg:
        strategy["accel_lag_s"] = cfg["accel_lag_s"]  # 合図から踏むまでの遅れ（机上走行用）
    if "time_limit" in cfg:
        # 公式の制限時間から、AC のスタート→ゴールが公式より短い分（平均速度で割った時間）を引く。
        # official_gap_m が null のコースは、公式距離がスタートとゴールの間隔を含まないので補正しない
        tl = cfg["time_limit"]
        gap = (cfg["start_m"] - cfg.get("goal_m", cfg["start_m"])) % track.lap_m
        if tl.get("official_gap_m") is None:
            strategy["time_limit_s"] = tl["official_s"]
        else:
            strategy["time_limit_s"] = round(tl["official_s"] - (gap - tl["official_gap_m"]) / tl["average_kmh"] * 3.6, 2)
    if "goal_m" in cfg:
        strategy["goal_m"] = cfg["goal_m"]  # ゴールがスタートと別の位置にあるコース
    if var.get("speed_cap_kmh"):
        strategy["speed_cap_kmh"] = var["speed_cap_kmh"]
    return strategy, track, car


def drive(strategy, track, car):
    """合図どおりに走る仮想ドライバーで規定周回を走り、結果を返す。"""
    engine = emc_cues.CueEngine(strategy)
    lag = strategy["cut_lag_s"]
    x = float(strategy["start_m"])
    v = t = fuel = 0.0
    gas = False
    stop_at = None   # 「停止!」が出てから実際に止めるまでの遅れ
    go_at = None     # 「加速!」が出てから実際に踏むまでの遅れ（既定は 0）
    starts = 0
    laps = 0
    lap_start_t = 0.0
    lap_times, crest_log, vmax = [], [], 0.0
    x_lap0 = x
    # 規定周回の走行距離。ゴールがスタートの手前にあれば、その分だけ最後の周が短い
    race_m = strategy["laps"] * track.lap_m
    if "goal_m" in strategy:
        race_m -= (strategy["start_m"] - strategy["goal_m"]) % track.lap_m
    while (x - strategy["start_m"] < race_m if "goal_m" in strategy else laps < strategy["laps"]) and t < 3600:
        code, _ = engine.update(x, v * 3.6, gas)
        brake = code == emc_cues.BRAKE
        if code == emc_cues.ACCEL and not gas:
            if go_at is None:
                go_at = t + strategy.get("accel_lag_s", 0.0)
            if t >= go_at:
                gas, stop_at, go_at = True, None, None
                starts += 1
        elif code in (emc_cues.STOP, emc_cues.BRAKE) and gas:
            if stop_at is None:
                stop_at = t + lag
            if t >= stop_at:
                gas, stop_at = False, None
        v, df = car.step(v, gas, track.slope(x), DT)
        if brake:
            v = max(v - BRAKE_DECEL * DT, 0.0)
        x += v * DT
        t += DT
        fuel += df
        vmax = max(vmax, v * 3.6)
        if x - x_lap0 >= track.lap_m:
            laps += 1
            x_lap0 += track.lap_m
            lap_times.append(t - lap_start_t)
            lap_start_t = t
            crest_log.append(dict(engine.crest_speeds))
        if v < 0.2 and t > 30 and not gas:
            break
    return {
        "finished": laps >= strategy["laps"] or ("goal_m" in strategy and x - strategy["start_m"] >= race_m),
        "laps": strategy["laps"] if "goal_m" in strategy else laps, "time": t, "fuel": fuel,
        "dist": x - strategy["start_m"], "starts": starts, "lap_times": lap_times,
        "crests": crest_log, "vmax": vmax, "stopped_at": x % track.lap_m,
    }


def main():
    params = load_params()
    out_dir = os.path.join(BUILD_DIR, "strategies")
    os.makedirs(out_dir, exist_ok=True)
    for cfg in params["strategy"]["tracks"]:
        try:
            Track(cfg["track"], cfg["layout"])
        except OSError:
            print("コースが見つからないので飛ばします: %s/%s" % (cfg["track"], cfg["layout"]))
            continue
        for var in variants(params):
            strategy, track, car = make(params, cfg, var)
            name = "%s_%s_%s.json" % (cfg["track"], cfg["layout"], var["car_id"])
            with open(os.path.join(out_dir, name), "w", encoding="utf-8") as f:
                json.dump(strategy, f, ensure_ascii=False, indent=1)
            print("== %s（%s）" % (name, var["note"]))
            for c in strategy["crests"]:
                table = c["table"]
                picks = table[::max(len(table) // 8, 1)]
                print("  頂上 %-6s %4.0f m（目標 %d km/h）止め時の区間 %4.0f m〜、頂上の先は %4.0f m まで加速しない" % (
                    c["name"], c["crest_m"], c["target_kmh"], c["zone_start_m"], c["coast_end_m"]))
                print("    止める速度: " + "  ".join("%.0fm=%.1f" % (m, k) for m, k in picks))
            r = drive(strategy, track, car)
            if r["finished"]:
                steady = r["crests"][2] if len(r["crests"]) > 2 else r["crests"][-1]
                print("  机上走行 %d 周: 合計 %d:%02d（1周目 %d 秒、3周目 %d 秒）、燃料 %.1f ml（%.0f km/L）、始動 %d 回、最高 %.0f km/h" % (
                    r["laps"], r["time"] // 60, r["time"] % 60, r["lap_times"][0], r["lap_times"][2],
                    r["fuel"], r["dist"] / r["fuel"], r["starts"], r["vmax"]))
                if steady:
                    print("    3周目の頂上の速度: " + "、".join("%s %.1f km/h" % (k, v) for k, v in steady.items()))
                print("    平均 %.1f km/h（走行距離 %.0f m）" % (r["dist"] / r["time"] * 3.6, r["dist"]))
            else:
                print("  机上走行: %d 周目の %.0f m で止まりました" % (r["laps"] + 1, r["stopped_at"]))
    print("設定を書き出しました: %s" % out_dir)


if __name__ == "__main__":
    main()
