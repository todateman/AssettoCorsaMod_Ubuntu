# -*- coding: utf-8 -*-
"""EMC Autodrive: 車の状態を毎フレーム state.txt に書き出し、記録する（AC の Python アプリ）。

操縦は Linux 側の driver.py が行う（仮想ゲームパッド）。run_ac.py が一時的に配置する。
AC 内蔵の Python 3.3 で動くため、新しい構文は使わない。
"""
import os

import ac
import acsys

DIR = os.path.dirname(os.path.abspath(__file__))
S = {"t": 0.0, "n": 0, "fuel": 0.0, "dist": 0.0, "k": 3.503e-5, "lim": 5500.0, "app": None, "f": None, "log": None, "wait": 0.0, "cam": 0.0}


def acMain(version):
    try:
        with open(os.path.join(DIR, "app.cfg")) as f:
            for line in f:
                key, val = line.split("=")
                S[key.strip()] = float(val)
        S["f"] = open(os.path.join(DIR, "state.txt"), "wb", 0)
        S["log"] = open(os.path.join(DIR, "log.csv"), "w")
        S["log"].write("sim_t,dt,speed_kmh,rpm,gas,brake,steer,gear,x,y,z,hx,hy,hz,spline,lap,fuel_ml,dist,gx,gz,tyres_out\n")
    except Exception as e:
        ac.log("EMC Autodrive: %s" % e)
    app = ac.newApp("EMC Autodrive")
    S["app"] = app
    ac.setSize(app, 10, 10)
    ac.setTitle(app, " ")
    ac.setIconPosition(app, 0, -10000)
    ac.drawBorder(app, 0)
    ac.setBackgroundOpacity(app, 0)
    ac.setVisible(app, 0)
    return "EMC Autodrive"


def acUpdate(dt):
    try:
        g = lambda k: ac.getCarState(0, k)
        kmh, rpm, gas, brake = g(acsys.CS.SpeedKMH), g(acsys.CS.RPM), g(acsys.CS.Gas), g(acsys.CS.Brake)
        steer, gear, pos = g(acsys.CS.Steer), g(acsys.CS.Gear), g(acsys.CS.WorldPosition)
        spline, lap, acc = g(acsys.CS.NormalizedSplinePosition), g(acsys.CS.LapCount), g(acsys.CS.AccG)
        w = [ac.getCarState(0, acsys.CS.TyreContactPoint, i) for i in range(4)]
        h = [(w[0][i] + w[1][i] - w[2][i] - w[3][i]) / 2.0 for i in range(3)]
        l = (h[0] ** 2 + h[1] ** 2 + h[2] ** 2) ** 0.5 or 1.0
        h = [q / l for q in h]
        S["t"] += dt
        S["n"] += 1
        if rpm < S["lim"]:
            S["fuel"] += rpm * gas * S["k"] * dt
        S["dist"] += kmh / 3.6 * dt
        # 視点は、ずれていたら戻す（走行画面へ移るときに後方視点へ変わるため）
        S["wait"] += dt
        if S["wait"] > 0.5:
            S["wait"] = 0.0
            if S["cam"] == 4:
                # カウル上カメラ（ドライブ用カメラのダッシュカム）。ドライブ用カメラのどれにするかは、
                # run_ac.py が F1 キーで選ぶ
                if ac.getCameraMode() != acsys.CM.Drivable:
                    ac.setCameraMode(acsys.CM.Drivable)
            elif ac.getCameraMode() != acsys.CM.Cockpit:
                ac.setCameraMode(acsys.CM.Cockpit)
        out = ac.getCarState(0, acsys.CS.LapTime)
        body = "%d %.4f %.4f %.1f %.3f %.3f %.4f %d %.4f %.4f %.4f %.6f %.6f %.6f %.7f %d %.6f %.3f %.0f" % (
            S["n"], S["t"], kmh, rpm, gas, brake, steer, gear, pos[0], pos[1], pos[2], h[0], h[1], h[2], spline, lap,
            S["fuel"], S["dist"], out)
        # 書きかけを読まれても分かるように、先頭と末尾に同じ番号を付けて固定長で上書きする
        S["f"].seek(0)
        S["f"].write(("%-298s%8d\n" % (body, S["n"])).encode("ascii"))
        S["log"].write("%.4f,%.4f,%.4f,%.1f,%.3f,%.3f,%.4f,%d,%.4f,%.4f,%.4f,%.6f,%.6f,%.6f,%.7f,%d,%.6f,%.3f,%.4f,%.4f,%d\n" % (
            S["t"], dt, kmh, rpm, gas, brake, steer, gear, pos[0], pos[1], pos[2], h[0], h[1], h[2], spline, lap,
            S["fuel"], S["dist"], acc[0], acc[2], ac.getCarState(0, acsys.CS.IsOutOfTrack) if hasattr(acsys.CS, "IsOutOfTrack") else 0))
        if S["n"] % 200 == 0:
            S["log"].flush()
    except Exception as e:
        ac.log("EMC Autodrive error: %s" % e)


def acShutdown():
    for k in ("f", "log"):
        try:
            S[k].close()
        except Exception:
            pass
