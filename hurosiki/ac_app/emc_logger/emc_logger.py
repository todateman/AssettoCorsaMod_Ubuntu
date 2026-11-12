# -*- coding: utf-8 -*-
"""EMC Logger: エコマイレッジ走行の記録・燃費表示用 Assetto Corsa アプリ。

- 速度・回転数・アクセル開度・位置を約10HzでCSVに記録する
- 燃料は AC と同じ式 (rpm * gas * CONSUMPTION / 1000 [L/s]) をアプリ側で倍精度積算する
  （数十ml規模の消費は AC 本体の燃料計では桁落ちして読めないため）
- 走行距離と積算燃料から km/L を表示する

CSV は apps/python/emc_logger/logs/ に保存される。
AC 内蔵の Python 3.3 で動くため、新しい構文（f文字列など）は使わない。
"""
import os
import time

import ac
import acsys

APP_NAME = "EMC Logger"
LOG_INTERVAL = 0.1          # CSV 記録間隔 [s]
DEFAULT_CONSUMPTION = 3.5e-5

app_dir = os.path.dirname(os.path.abspath(__file__))

state = {
    "consumption": DEFAULT_CONSUMPTION,
    "time": 0.0,        # 計測開始からの時間 [s]
    "dist": 0.0,        # 走行距離 [m]
    "fuel_ml": 0.0,     # 積算燃料 [ml]
    "gas_time": 0.0,    # アクセルを踏んでいた時間 [s]
    "since_log": 0.0,
    "file": None,
    "labels": {},
}


def read_consumption(car_name):
    """車両の data/car.ini から [FUEL] CONSUMPTION を読む（data.acd 化された車は既定値）。"""
    path = os.path.join("content", "cars", car_name, "data", "car.ini")
    try:
        section = ""
        with open(path, "r", errors="ignore") as f:
            for line in f:
                line = line.split(";")[0].strip()
                if line.startswith("["):
                    section = line.strip("[]").upper()
                elif section == "FUEL" and line.upper().startswith("CONSUMPTION"):
                    return float(line.split("=")[1])
    except Exception:
        pass
    return DEFAULT_CONSUMPTION


def open_log():
    """新しい CSV を開く。"""
    close_log()
    log_dir = os.path.join(app_dir, "logs")
    if not os.path.isdir(log_dir):
        os.makedirs(log_dir)
    name = "emc_%s_%s_%s.csv" % (time.strftime("%Y%m%d_%H%M%S"), ac.getCarName(0), ac.getTrackName(0))
    f = open(os.path.join(log_dir, name), "w")
    f.write("time_s,speed_kmh,rpm,gas,brake,gear,dist_m,fuel_ml,lap,spline,x,y,z\n")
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
    open_log()


def acMain(ac_version):
    window = ac.newApp(APP_NAME)
    ac.setSize(window, 230, 190)
    rows = ["speed", "rpm", "dist", "fuel", "kmpl", "gas_time"]
    for i, key in enumerate(rows):
        label = ac.addLabel(window, "")
        ac.setPosition(label, 12, 32 + i * 20)
        ac.setFontSize(label, 15)
        state["labels"][key] = label
    button = ac.addButton(window, "RESET")
    ac.setPosition(button, 12, 156)
    ac.setSize(button, 206, 24)
    ac.addOnClickedListener(button, reset)

    state["consumption"] = read_consumption(ac.getCarName(0))
    open_log()
    return APP_NAME


def acUpdate(delta_t):
    try:
        speed = ac.getCarState(0, acsys.CS.SpeedKMH)
        rpm = ac.getCarState(0, acsys.CS.RPM)
        gas = ac.getCarState(0, acsys.CS.Gas)

        # 積算（AC の燃料消費式と同じ）
        state["time"] += delta_t
        state["dist"] += speed / 3.6 * delta_t
        state["fuel_ml"] += rpm * gas * state["consumption"] * delta_t
        if gas > 0.05:
            state["gas_time"] += delta_t

        state["since_log"] += delta_t
        if state["since_log"] < LOG_INTERVAL:
            return
        state["since_log"] = 0.0

        labels = state["labels"]
        ac.setText(labels["speed"], "Speed   %5.1f km/h" % speed)
        ac.setText(labels["rpm"], "RPM     %5.0f" % rpm)
        ac.setText(labels["dist"], "Dist    %6.0f m" % state["dist"])
        ac.setText(labels["fuel"], "Fuel    %6.2f ml" % state["fuel_ml"])
        if state["fuel_ml"] > 0.01:
            ac.setText(labels["kmpl"], "Economy %6.0f km/L" % (state["dist"] / state["fuel_ml"]))
        else:
            ac.setText(labels["kmpl"], "Economy    --- km/L")
        ac.setText(labels["gas_time"], "Gas on  %5.1f s" % state["gas_time"])

        if state["file"] is not None:
            pos = ac.getCarState(0, acsys.CS.WorldPosition)
            state["file"].write("%.2f,%.2f,%.0f,%.3f,%.3f,%d,%.1f,%.4f,%d,%.5f,%.2f,%.3f,%.2f\n" % (
                state["time"], speed, rpm, gas,
                ac.getCarState(0, acsys.CS.Brake),
                ac.getCarState(0, acsys.CS.Gear),
                state["dist"], state["fuel_ml"],
                ac.getCarState(0, acsys.CS.LapCount),
                ac.getCarState(0, acsys.CS.NormalizedSplinePosition),
                pos[0], pos[1], pos[2]))
    except Exception as e:
        ac.log("EMC Logger error: %s" % e)


def acShutdown():
    close_log()
