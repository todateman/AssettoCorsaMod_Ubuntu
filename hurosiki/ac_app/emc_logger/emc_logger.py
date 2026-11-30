# -*- coding: utf-8 -*-
"""EMC Logger: エコマイレッジ走行の走行支援・記録用 Assetto Corsa アプリ。

- 走行支援: 走行戦略書と同じ考え方で「加速」「停止」の合図を大きく表示する
  （設定は strategies/<コース>_<レイアウト>_<車両>.json。tools/make_strategy.py が作る）
- 記録: 速度・回転数・アクセル開度・位置・合図を約10HzでCSVに保存する（logs/）
- 燃費: 燃料は AC と同じ式 (rpm * gas * CONSUMPTION / 1000 [L/s]) をアプリ側で倍精度積算する
  （数十ml規模の消費は AC 本体の燃料計では桁落ちして読めないため）

AC 内蔵の Python 3.3 で動くため、新しい構文（f文字列など）は使わない。
AC の標準フォントは日本語を表示できないので、画面の文字は英数字にしている。
"""
import json
import os
import sys
import time

import ac
import acsys

app_dir = os.path.dirname(os.path.abspath(__file__))
if app_dir not in sys.path:
    sys.path.insert(0, app_dir)
import emc_cues  # noqa: E402
import emc_timer  # noqa: E402

APP_NAME = "EMC Logger"
LOG_INTERVAL = 0.1          # CSV 記録・表示更新の間隔 [s]
DEFAULT_CONSUMPTION = 3.5e-5
GAS_ON = 0.5                # これ以上のアクセル開度を「加速中」とみなす
WIDTH, HEIGHT = 330, 300
TIMER_HEIGHT = 124          # 制限時間のあるコースで、時間の表示に足す高さ
MARGIN_LOW_S = 30.0         # ゴールの見込みの余裕がこれを切ったら黄色、間に合わなければ赤
WHITE, YELLOW, RED = (1.0, 1.0, 1.0), (1.0, 0.85, 0.1), (1.0, 0.25, 0.2)

# 合図の表示: 種別 → (文字列の書式, 背景色 RGB)
CUE_STYLE = {
    emc_cues.ACCEL: ("ACCEL!", (0.0, 0.55, 0.1)),
    emc_cues.STOP: ("STOP!", (0.75, 0.0, 0.0)),
    emc_cues.BRAKE: ("BRAKE! >%.0f", (0.8, 0.4, 0.0)),
    emc_cues.CUT_AT: ("CREST CUT %.1f", (0.1, 0.1, 0.1)),
    emc_cues.STOP_AT: ("STOP AT %.1f", (0.1, 0.1, 0.1)),
    emc_cues.COAST_CREST: ("COAST TO CREST", (0.0, 0.15, 0.4)),
    emc_cues.COAST: ("COAST", (0.1, 0.1, 0.1)),
    emc_cues.COAST_TURN: ("COAST - TURN", (0.0, 0.15, 0.4)),
}
NEUTRAL_STYLE = ("ACCEL! GEAR 1", (0.0, 0.55, 0.1))   # 加速の合図なのにニュートラル
GEAR_NEUTRAL = 1            # acsys.CS.Gear: 0=R, 1=N, 2=1速

state = {
    "window": None,
    "consumption": DEFAULT_CONSUMPTION,
    "limiter": 1e9,
    "time": 0.0,        # 計測開始からの時間 [s]
    "dist": 0.0,        # 走行距離 [m]
    "fuel_ml": 0.0,     # 積算燃料 [ml]
    "gas_time": 0.0,    # アクセルを踏んでいた時間 [s]
    "starts": 0,        # 加速（始動）の回数
    "gas_was_on": False,
    "since_log": 0.0,
    "file": None,
    "labels": {},
    "engine": None,     # 合図ロジック（設定が無いコースでは None）
    "lap_m": 0.0,
    "timer": None,      # 制限時間の計時（設定が無いコースでは None）
    "last_pos": None,   # 直前のフレームの車の位置（計時用）
    "cue": "",
    "colour": (0.1, 0.1, 0.1),
}


def read_car_value(car_name, filename, section, key, default):
    """車両の data フォルダの ini から値を読む（data.acd 化された車は既定値）。"""
    path = os.path.join("content", "cars", car_name, "data", filename)
    try:
        current = ""
        with open(path, "r", errors="ignore") as f:
            for line in f:
                line = line.split(";")[0].strip()
                if line.startswith("["):
                    current = line.strip("[]").upper()
                elif current == section and line.upper().startswith(key + "="):
                    return float(line.split("=")[1])
    except Exception:
        pass
    return default


def load_strategy():
    """コース・レイアウト・車両に合う走行支援設定を読む。無ければ None。"""
    track = ac.getTrackName(0)
    layout = ac.getTrackConfiguration(0)
    car = ac.getCarName(0)
    folder = os.path.join(app_dir, "strategies")
    names = ["%s_%s_%s.json" % (track, layout, car), "%s_%s.json" % (track, layout)]
    for name in names:
        path = os.path.join(folder, name)
        if os.path.isfile(path):
            with open(path, "r") as f:
                return json.load(f)
    return None


def open_log():
    """新しい CSV を開く。"""
    close_log()
    log_dir = os.path.join(app_dir, "logs")
    if not os.path.isdir(log_dir):
        os.makedirs(log_dir)
    name = "emc_%s_%s_%s.csv" % (time.strftime("%Y%m%d_%H%M%S"), ac.getCarName(0), ac.getTrackName(0))
    f = open(os.path.join(log_dir, name), "w")
    f.write("time_s,speed_kmh,rpm,gas,brake,gear,dist_m,fuel_ml,lap,spline,x,y,z,cue\n")
    state["file"] = f


def close_log():
    if state["file"] is not None:
        try:
            state["file"].close()
        except Exception:
            pass
        state["file"] = None


def reset(*args):
    """計測をリセットして新しい CSV に切り替える。"""
    state["time"] = state["dist"] = state["fuel_ml"] = state["gas_time"] = 0.0
    state["since_log"] = 0.0
    state["starts"] = 0
    if state["engine"] is not None:
        state["engine"].crest_speeds = {}
    if state["timer"] is not None:
        state["timer"].clear()
    open_log()


def update_timer(delta_t, spline, speed, gas_on):
    """制限時間の計時を 1 フレーム進める。"""
    timer = state["timer"]
    if timer is None:
        return
    p = ac.getCarState(0, acsys.CS.WorldPosition)
    q = state["last_pos"]
    moved = 0.0 if q is None else ((p[0] - q[0]) ** 2 + (p[1] - q[1]) ** 2 + (p[2] - q[2]) ** 2) ** 0.5
    state["last_pos"] = (p[0], p[1], p[2])
    if timer.update(delta_t, spline, speed, gas_on, moved):
        reset()     # 走り直し。燃料・距離・ログも最初から
        timer.update(delta_t, spline, speed, gas_on, 0.0)


def show_timer():
    timer = state["timer"]
    margin = timer.left() if timer.state == emc_timer.FINISHED else timer.margin()
    colour = WHITE
    if timer.left() < 0.0 or (margin is not None and margin < 0.0):
        colour = RED
    elif margin is not None and margin < MARGIN_LOW_S and timer.state == emc_timer.RUN:
        colour = YELLOW
    for key, text in zip(("time", "left", "finish", "need"), timer.rows()):
        ac.setText(state["labels"][key], text)
        ac.setFontColor(state["labels"][key], colour[0], colour[1], colour[2], 1.0)


def acMain(ac_version):
    window = ac.newApp(APP_NAME)
    state["window"] = window

    try:
        strategy = load_strategy()
        if strategy is not None:
            state["engine"] = emc_cues.CueEngine(strategy)
            state["lap_m"] = strategy["lap_m"]
            if "time_limit_s" in strategy:
                state["timer"] = emc_timer.RaceTimer(strategy)
    except Exception as e:
        ac.log("EMC Logger: strategy load error: %s" % e)
    extra = TIMER_HEIGHT if state["timer"] is not None else 0   # 時間の表示があるコースだけ縦に広げる
    ac.setSize(window, WIDTH, HEIGHT + extra)

    cue = ac.addLabel(window, "")
    ac.setPosition(cue, 12, 34)
    ac.setFontSize(cue, 34)
    state["labels"]["cue"] = cue

    if extra:
        for key, y, size in (("time", 86, 32), ("left", 126, 24), ("finish", 156, 20), ("need", 182, 20)):
            label = ac.addLabel(window, "")
            ac.setPosition(label, 12, y)
            ac.setFontSize(label, size)
            state["labels"][key] = label

    rows = ["speed", "pos", "crest", "fuel", "kmpl", "gas"]
    for i, key in enumerate(rows):
        label = ac.addLabel(window, "")
        ac.setPosition(label, 12, 92 + extra + i * 27)
        ac.setFontSize(label, 20)
        state["labels"][key] = label

    button = ac.addButton(window, "RESET")
    ac.setPosition(button, 12, HEIGHT + extra - 34)
    ac.setSize(button, WIDTH - 24, 24)
    ac.addOnClickedListener(button, reset)

    car = ac.getCarName(0)
    state["consumption"] = read_car_value(car, "car.ini", "FUEL", "CONSUMPTION", DEFAULT_CONSUMPTION)
    # 燃料の単位を ml にしている車（比重が極端に小さい）は、L 単位の係数に戻す
    if 0.0 < read_car_value(car, "car.ini", "FUEL_EXT", "KG_PER_LITER", 0.75) < 0.01:
        state["consumption"] /= 1000.0
    state["limiter"] = read_car_value(car, "engine.ini", "ENGINE_DATA", "LIMITER", 1e9)
    open_log()
    return APP_NAME


def update_cue(speed, gas, spline, gear):
    """合図を更新する。設定の無いコースでは速度だけの簡易表示にする。

    ギヤは1速に入れたままで走る前提（惰行も1速のままで狙いの走行抵抗になるよう調整してある）。
    加速の合図のときにニュートラルだったら、1速に入れる合図に差し替える。
    """
    engine = state["engine"]
    if engine is None:
        state["cue"], state["colour"] = "NO STRATEGY", (0.1, 0.1, 0.1)
        return ""
    code, value = engine.update(spline * state["lap_m"], speed, gas >= GAS_ON)
    text, colour = CUE_STYLE[code]
    if code == emc_cues.ACCEL and gear == GEAR_NEUTRAL and speed > 1.0:
        text, colour = NEUTRAL_STYLE
        code = "NEUTRAL"
    state["cue"] = (text % value) if "%" in text else text
    state["colour"] = colour
    return code


def acUpdate(delta_t):
    try:
        speed = ac.getCarState(0, acsys.CS.SpeedKMH)
        rpm = ac.getCarState(0, acsys.CS.RPM)
        gas = ac.getCarState(0, acsys.CS.Gas)
        spline = ac.getCarState(0, acsys.CS.NormalizedSplinePosition)
        update_timer(delta_t, spline, speed, gas >= GAS_ON)

        # 積算（AC の燃料消費式と同じ。リミッター以上は燃料カットなので数えない）
        state["time"] += delta_t
        state["dist"] += speed / 3.6 * delta_t
        if rpm < state["limiter"]:
            state["fuel_ml"] += rpm * gas * state["consumption"] * delta_t
        gas_on = gas >= GAS_ON
        if gas_on:
            state["gas_time"] += delta_t
            if not state["gas_was_on"]:
                state["starts"] += 1
        state["gas_was_on"] = gas_on

        gear = ac.getCarState(0, acsys.CS.Gear)
        code = update_cue(speed, gas, spline, gear)

        # 背景色は AC が毎フレーム戻すので、毎回設定する
        window = state["window"]
        colour = state["colour"]
        ac.setBackgroundColor(window, colour[0], colour[1], colour[2])
        ac.setBackgroundOpacity(window, 0.85)

        state["since_log"] += delta_t
        if state["since_log"] < LOG_INTERVAL:
            return
        state["since_log"] = 0.0

        labels = state["labels"]
        ac.setText(labels["cue"], state["cue"])
        if state["timer"] is not None:
            show_timer()
        ac.setText(labels["speed"], "Speed  %5.1f km/h  %4.0f rpm" % (speed, rpm))
        engine = state["engine"]
        if engine is not None:
            ac.setText(labels["pos"], "Pos    %5.0f m" % (spline * state["lap_m"]))
            crest = "  ".join("%s %.1f" % (c["name"][:3], engine.crest_speeds[c["name"]])
                              for c in engine.crests if c["name"] in engine.crest_speeds)
            ac.setText(labels["crest"], "Crest  " + (crest or "--"))
        else:
            ac.setText(labels["pos"], "Pos    %5.3f" % spline)
            ac.setText(labels["crest"], "")
        ac.setText(labels["fuel"], "Fuel   %6.2f ml  %5.0f m" % (state["fuel_ml"], state["dist"]))
        if state["fuel_ml"] > 0.01:
            ac.setText(labels["kmpl"], "Econ   %6.0f km/L" % (state["dist"] / state["fuel_ml"]))
        else:
            ac.setText(labels["kmpl"], "Econ      --- km/L")
        ac.setText(labels["gas"], "Burn   %2d times  %5.1f s" % (state["starts"], state["gas_time"]))

        if state["file"] is not None:
            pos = ac.getCarState(0, acsys.CS.WorldPosition)
            state["file"].write("%.2f,%.2f,%.0f,%.3f,%.3f,%d,%.1f,%.4f,%d,%.5f,%.2f,%.3f,%.2f,%s\n" % (
                state["time"], speed, rpm, gas,
                ac.getCarState(0, acsys.CS.Brake),
                gear,
                state["dist"], state["fuel_ml"],
                ac.getCarState(0, acsys.CS.LapCount),
                spline, pos[0], pos[1], pos[2], code))
    except Exception as e:
        ac.log("EMC Logger error: %s" % e)


def acShutdown():
    close_log()
