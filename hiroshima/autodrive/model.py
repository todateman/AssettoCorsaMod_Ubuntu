"""コース上の縦方向の車両モデル。AC の実測に合わせた補正（data/ac_fit.json）を掛けて使う。"""
import json
import math
import os

import numpy as np
from numba import njit

from plan_common import HERE, LAPS, START_STATION, course, load_params, station_of
from emc_common import G, resistance, synced_rpm, torque_points
import optimize_line as ol

FIT = os.path.join(HERE, "data", "ac_fit.json")
START_OFFSET = -3.0          # AC の発進位置（スタートラインの手前 [断面]）
TURN_CAP_KMH = 28.0          # 折り返しの進入速度の上限（実走で問題のなかった速度）
TURNS_AI = [(440, 532), (1588, 1674)]   # 折り返し（AI ライン距離）。この中では加速しない


def load_fit():
    f = {"c0": None, "k": None, "kc": 0.012, "torque": 1.0}
    if os.path.exists(FIT):
        f.update(json.load(open(FIT)))
    return f


def START_STATION_IDX(c):
    """スタートラインの断面番号。"""
    return station_of(c, START_STATION)


class Track:
    """ルート（横位置 t）に沿った 1 周ぶんの距離・勾配・曲率・横断勾配。"""

    def __init__(self, c, t):
        g = ol.Geometry(c)
        self.n = c.n
        t = np.asarray(t, float)
        self.t = t
        h = np.array([c.height(i, t[i]) for i in range(c.n)])
        ds2 = g.length(t)
        self.h = h
        self.ds = np.sqrt(ds2 ** 2 + (np.roll(h, -1) - h) ** 2)
        # 路面の細かい凹凸は車の長さで均される
        w = 4
        self.slope = (np.roll(h, -w) - np.roll(h, w + 0)) / (sum(np.roll(self.ds, -k) for k in range(-w, w)))
        k = g.curvature(t)
        self.kappa = (k + np.roll(k, 1) + np.roll(k, -1)) / 3
        self.bank = g.bank(t)
        self.lat = None
        self.s0 = station_of(c, START_STATION)
        self.turn = np.zeros(c.n, bool)
        for a, b in TURNS_AI:
            self.turn[station_of(c, a):station_of(c, b)] = True


class Car:
    def __init__(self, fit=None, scale=1.0):
        p = load_params()
        fit = fit or load_fit()
        c0, k = resistance(p, "identified")
        self.c0 = (fit["c0"] or c0) * scale
        self.k = (fit["k"] or k) * scale
        self.kc = fit["kc"] * scale
        self.gear, self.radius = p["spec"]["gear_ratio"], p["identified"]["tyre_radius"]
        self.mass = p["identified"]["total_mass"]
        self.m_eff = self.mass * p["assumed"]["rotating_mass_factor"]
        self.grav = G * self.mass / self.m_eff
        self.consumption = p["identified"]["consumption"]
        pts = torque_points(p)
        self.v_tab = np.linspace(0, 15, 1501)
        rpm = np.array([synced_rpm(v, self.radius, self.gear) for v in self.v_tab])
        tq = np.interp(rpm, [a for a, _ in pts], [b for _, b in pts]) * fit["torque"]
        self.acc_tab = tq * self.gear / self.radius / self.m_eff
        self.rpm_tab = rpm
        # 発進時は遠心クラッチの代わりのオートクラッチが滑り、エンジンはつながる回転より下がらない
        self.rpm_tab = np.maximum(rpm, fit.get("launch_rpm", 0.0))


@njit(cache=True)
def _lookup(tab, v):
    x = v * 100.0
    i = int(x)
    if i >= len(tab) - 1:
        return tab[-1]
    f = x - i
    return tab[i] * (1 - f) + tab[i + 1] * f


@njit(cache=True)
def decel(v, i, c0, k, kc, grav, slope, kappa, bank):
    a = v * v * kappa[i] + 9.80665 * bank[i]
    return c0 + k * v * v + kc * a * a + grav * slope[i]


@njit(cache=True)
def solve_dp(N, n, s0, start, ds, slope, kappa, bank, turn, cap, c0, k, kc, grav, cons, acc, rpm, lam, fstart, emax, ne, vmin):
    """後ろ向きの動的計画法。状態は速度の 2 乗 E と ON/OFF。"""
    dE = emax / (ne - 1)
    Jon, Joff = np.zeros(ne), np.zeros(ne)
    pol = np.zeros((N, 2, ne), np.uint8)
    BIG = 1e9
    for step in range(N - 1, -1, -1):
        i = (s0 + start + step) % n
        d = ds[i]
        Non, Noff = np.empty(ne), np.empty(ne)
        for j in range(ne):
            E = j * dE
            v = np.sqrt(E)
            r = decel(v, i, c0, k, kc, grav, slope, kappa, bank)
            # 惰行
            E2 = E - 2 * r * d
            if E2 < vmin * vmin:
                co = BIG
            else:
                x = E2 / dE
                a = min(int(x), ne - 2)
                f = min(x - a, 1.0)
                co = lam * 2 * d / (v + np.sqrt(E2)) + Joff[a] * (1 - f) + Joff[a + 1] * f
            # 加速
            E2 = E + 2 * (_lookup(acc, v) - r) * d
            E2 = max(E2, 1e-4)
            if E2 >= emax or (turn[i] and step > 60):
                cn = BIG
            else:
                x = E2 / dE
                a = min(int(x), ne - 2)
                f = x - a
                dt = 2 * d / (v + np.sqrt(E2))
                vm = (v + np.sqrt(E2)) / 2
                cn = (lam + _lookup(rpm, vm) * cons) * dt + Jon[a] * (1 - f) + Jon[a + 1] * f
            if turn[i] and v > cap:
                pen = (v - cap) * 5.0
                co += pen
                cn += pen
            on_cost = cn + fstart
            if on_cost < co:
                Noff[j] = min(on_cost, BIG)
                pol[step, 0, j] = 1
            else:
                Noff[j] = min(co, BIG)
            if cn < co:
                Non[j] = min(cn, BIG)
                pol[step, 1, j] = 1
            else:
                Non[j] = min(co, BIG)
        Jon, Joff = Non, Noff
    return pol, Joff[0]


@njit(cache=True)
def forward(N, n, s0, start, ds, slope, kappa, bank, c0, k, kc, grav, cons, acc, rpm, pol, emax, ne, on, off, nb, sub):
    """前向きの走行。nb >= 0 のときは区間の表（on/off の位置 [断面]）で、負なら方策 pol で動かす。"""
    dE = emax / (ne - 1)
    E, g, t, fuel, starts = 1e-4, 0, 0.0, 0.0, 0
    V, TT, GG, FF = np.empty(N + 1), np.empty(N + 1), np.empty(N + 1, np.uint8), np.empty(N + 1)
    V[0] = TT[0] = FF[0] = 0.0
    GG[0] = 0
    b = 0
    for step in range(N):
        i = (s0 + start + step) % n
        if nb < 0:
            j = min(int(E / dE + 0.5), ne - 1)
            want = pol[step, g, j]
            if want and not g:
                starts += 1
            g = want
        for q in range(sub):
            x = step + q / sub
            if nb >= 0:
                while b < nb and x >= off[b]:
                    b += 1
                want = 1 if (b < nb and x >= on[b]) else 0
                if want and not g:
                    starts += 1
                g = want
            d = ds[i] / sub
            v = np.sqrt(E)
            r = decel(v, i, c0, k, kc, grav, slope, kappa, bank)
            a = (_lookup(acc, v) if g else 0.0) - r
            E2 = E + 2 * a * d
            if E2 < 1e-4:
                E2 = 1e-4
            v2 = np.sqrt(E2)
            vm = (v + v2) / 2
            # 中点で加速度を取り直す（2 次精度）
            r = decel(vm, i, c0, k, kc, grav, slope, kappa, bank)
            a = (_lookup(acc, vm) if g else 0.0) - r
            E2 = max(E + 2 * a * d, 1e-4)
            v2 = np.sqrt(E2)
            dt = 2 * d / (v + v2)
            t += dt
            if g:
                fuel += _lookup(rpm, (v + v2) / 2) * cons * dt
            E = E2
        V[step + 1], TT[step + 1], GG[step + 1], FF[step + 1] = np.sqrt(E), t, g, fuel
    return t, fuel, starts, V, TT, GG, FF


class Problem:
    def __init__(self, track, car, laps=LAPS):
        self.tr, self.car = track, car
        self.start = int(START_OFFSET)
        self.N = laps * track.n - track.s0 - self.start
        self.emax, self.ne = (42 / 3.6) ** 2, 2400
        f = load_fit()
        self.launch_time, self.launch_fuel = f.get("launch_time", 0.0), f.get("launch_fuel", 0.0)

    def _a(self):
        t, c = self.tr, self.car
        return (self.N, t.n, t.s0, self.start, t.ds, t.slope, t.kappa, t.bank)

    def _c(self):
        c = self.car
        return (c.c0, c.k, c.kc, c.grav, c.consumption, c.acc_tab, c.rpm_tab)

    def dp(self, lam, fstart, ne=None):
        ne = ne or self.ne
        pol, J = solve_dp(*self._a(), self.tr.turn, TURN_CAP_KMH / 3.6, *self._c(), lam, fstart, self.emax, ne, 1.0)
        r = forward(*self._a(), *self._c(), pol, self.emax, ne, np.zeros(1), np.zeros(1), -1, 1)
        return pol, r

    def solve(self, limit, fstart, ne=None, n_iter=22):
        """所要時間が limit 以下で最大になる λ を二分探索する。"""
        lo, hi, best = 0.0, 0.06, None
        for _ in range(n_iter):
            m = (lo + hi) / 2
            _, r = self.dp(m, fstart, ne)
            if r[0] > limit:
                lo = m
            else:
                hi, best = m, (m, r)
        return best

    def run(self, on, off, sub=4):
        return forward(*self._a(), *self._c(), np.zeros((1, 2, 1), np.uint8), 1.0, 2, np.asarray(on, float),
                       np.asarray(off, float), len(on), sub)


def bursts_of(gas):
    """ON/OFF の列 → [(開始, 終了)]（発進からの断面数）。"""
    d = np.diff(np.concatenate([[0], gas[1:].astype(int), [0]]))
    return list(zip(np.where(d == 1)[0].astype(float), np.where(d == -1)[0].astype(float)))
