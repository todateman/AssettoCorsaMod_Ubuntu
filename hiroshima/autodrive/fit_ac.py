#!/usr/bin/env python3
"""AC の走行記録（runs/<名前>/）から、走行抵抗・旋回抵抗・駆動力の補正を求めて data/ac_fit.json に書く。

惰行は 1 秒ごとのエネルギー収支を最小二乗、加速は速度の増え方を机上のトルクと比べる。
使い方: fit_ac.py runs/<名前> [runs/<名前> ...]
"""
import csv
import json
import os
import sys

import numpy as np

import model
import optimize_line as ol
from plan_common import HERE, course, load_params


def load(d):
    r = list(csv.DictReader(open(os.path.join(d, "driver.csv"))))
    col = lambda k: np.array([float(x[k]) for x in r])
    return {k: col(k) for k in r[0]}


def main():
    c = course()
    rows, acc = [], []
    for d in sys.argv[1:]:
        plan = json.load(open(os.path.join(d, "plan.json")))
        off = plan.get("offset") or c.offset
        tr = model.Track(c, off)
        L = load(d)
        car = model.Car({"c0": None, "k": None, "kc": 0.0, "torque": 1.0})
        n = tr.n
        i = np.floor((tr.s0 + L["station"])).astype(int) % n
        v = L["kmh"] / 3.6
        t = L["t"]
        # 高さは横ずれが小さいのでルート上の値を使う
        h = np.interp((tr.s0 + L["station"]) % n, np.arange(n + 1), np.append(tr.h, tr.h[0]))
        a = v * v * tr.kappa[i] + 9.80665 * tr.bank[i]
        k = 0
        while k < len(t) - 2:
            j = np.searchsorted(t, t[k] + 1.0)
            if j >= len(t):
                break
            if t[k] > 15 and L["gas_cmd"][max(k - 30, 0):j + 1].max() == 0 and v[k:j].min() > 3:
                s = np.trapezoid(v[k:j + 1], t[k:j + 1])
                loss = -((v[j] ** 2 - v[k] ** 2) / 2 + car.grav * (h[j] - h[k])) / s
                rows.append((loss, (v[k:j] ** 2).mean(), (a[k:j] ** 2).mean(), tr.turn[i[k]]))
            k = j
        g = L["gas_cmd"]
        e = np.diff(np.concatenate([[0], g, [0]]))
        for p, q in zip(np.where(e == 1)[0], np.where(e == -1)[0] - 1):
            if t[p] < 5:
                continue
            acc.append((v, t, p + 20, q - 4, tr, i, h))
    R = np.array(rows, float)
    A = np.c_[np.ones(len(R)), R[:, 1], R[:, 2]]
    ok = np.ones(len(R), bool)
    for _ in range(4):
        x = np.linalg.lstsq(A[ok], R[ok, 0], rcond=None)[0]
        res = R[:, 0] - A @ x
        ok = np.abs(res) < 3 * res[ok].std()
    car = model.Car({"c0": None, "k": None, "kc": 0.0, "torque": 1.0})
    print("惰行 %d 区間（採用 %d）残差 σ=%.4f m/s2" % (len(R), ok.sum(), res[ok].std()))
    for vk in (20, 25, 30):
        u = (vk / 3.6) ** 2
        print("  %d km/h の抵抗: AC %.4f / 机上 %.4f m/s2（比 %.3f）" % (vk, x[0] + x[1] * u, car.c0 + car.k * u, (x[0] + x[1] * u) / (car.c0 + car.k * u)))
    m = R[:, 3] > 0
    if m.any():
        base = x[0] + x[1] * R[m, 1]
        print("  折り返し: 抵抗は直線の %.2f 倍（記録）/ %.2f 倍（モデル）、横加速度 %.2f m/s2、kc=%.5f" % (
            (R[m, 0] / base).mean(), ((base + x[2] * R[m, 2]) / base).mean(), np.sqrt(R[m, 2].mean()), x[2]))
    ratio = []
    for v, t, p, q, tr, i, h in acc:
        if q - p < 40:
            continue
        # 速度の増加（エネルギー）から駆動の加速度を求め、机上のトルクと比べる
        s = np.trapezoid(v[p:q], t[p:q])
        vm2 = (v[p:q] ** 2).mean()
        drive = ((v[q] ** 2 - v[p] ** 2) / 2 + car.grav * (h[q] - h[p])) / s + x[0] + x[1] * vm2
        ds = np.gradient(t[p:q]) * v[p:q]
        ref = (np.interp(v[p:q], car.v_tab, car.acc_tab) * ds).sum() / ds.sum()
        ratio.append(drive / ref)
    print("加速 %d 回: 駆動力 AC/机上 = %.3f ± %.3f" % (len(ratio), np.mean(ratio), np.std(ratio)))
    out = {"c0": float(x[0]), "k": float(x[1]), "kc": float(max(x[2], 0)), "torque": float(np.mean(ratio)), "runs": [os.path.basename(d) for d in sys.argv[1:]]}
    # 発進: クラッチが滑る間の回転（燃料はこれに比例する）
    L = load(sys.argv[1])
    json.dump(out, open(os.path.join(HERE, "data", "ac_fit.json"), "w"), indent=1)
    print(out)


if __name__ == "__main__":
    main()
