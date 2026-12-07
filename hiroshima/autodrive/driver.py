"""plan.json に従って車を操縦する。状態は AC の Python アプリの state.txt から読み、仮想ゲームパッドで操作する。"""
import math
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
                                "hurosiki", "ac_app", "emc_logger"))
import emc_cues  # noqa: E402  （mode = "strategy" で EMC Logger と同じ合図に従う）


class State:
    FIELDS = ("n t kmh rpm gas brake steer gear x y z hx hy hz spline lap fuel dist laptime").split()

    def __init__(self, path):
        self.path, self.fd = path, None

    def read(self):
        if self.fd is None:
            if not os.path.exists(self.path):
                return None
            self.fd = os.open(self.path, os.O_RDONLY)
        b = os.pread(self.fd, 307, 0)
        if len(b) != 307 or not b.endswith(b"\n"):
            return None
        p = b[:298].split()
        if len(p) != len(self.FIELDS) or int(p[0]) != int(b[298:306]):
            return None
        d = dict(zip(self.FIELDS, map(float, p)))
        return d


class Driver:
    def __init__(self, plan):
        self.p = plan
        self.N = plan["n"]
        self.x, self.z, self.cum = plan["x"], plan["z"], plan["cum"]
        self.idx = None
        self.prog = 0.0
        self.base = 0
        self.t0 = self.f0 = self.d0 = None
        self.gas, self.steer = 0, 0.0
        self.starts = 0
        self.stop_at = self.go_at = None
        self.burst, self.target = 0, None
        self.lateral = 0.0
        self.events = []
        self.engine = emc_cues.CueEngine(plan["strategy"]) if plan.get("mode") == "strategy" else None
        self.brake = 0.0

    def locate(self, s):
        N, x, z = self.N, s["x"], s["z"]
        if self.idx is None:
            # 周回しないルート（plan["open"]、実走の再生）は同じ場所を何度も通るので、出発点の近くだけを探す
            s0 = self.p["start_station"]
            rng = range(max(0, s0 - 30), min(N, s0 + 60)) if self.p.get("open") else range(N)
        else:
            rng = range(self.idx - 5, self.idx + 26)
        i = min(rng, key=lambda k: (self.x[k % N] - x) ** 2 + (self.z[k % N] - z) ** 2) % N
        if self.idx is None:
            d = (i - self.p["start_station"]) % N
            self.base = d - N if d > N / 2 else d
        else:
            d = (i - self.idx) % N
            self.base += d - N if d > N / 2 else d
        self.idx = i
        a, b = (i - 1) % N, (i + 1) % N
        ex, en = self.x[b] - self.x[a], -(self.z[b] - self.z[a])
        l = math.hypot(ex, en)
        ex, en = ex / l, en / l
        rx, rn = x - self.x[i], -(z - self.z[i])
        fr = max(-1.0, min(1.0, (rx * ex + rn * en) / (l / 2)))
        self.lateral = ex * rn - en * rx       # 左が正
        self.prog = self.base + fr
        return i + fr

    def steering(self, s, f):
        """先読み追従（後軸まわり）。前方の注視点へ向かう円弧の切れ角を求める。"""
        p, N = self.p, self.N
        want = max(p["look_min"], s["kmh"] / 3.6 * p["look_t"])
        i = math.floor(f)
        fr = f - i
        while True:
            j = i % N
            seg = self.cum[j + 1] - self.cum[j]
            if want <= seg * (1 - fr):
                fr += want / seg
                break
            want -= seg * (1 - fr)
            i, fr = i + 1, 0.0
        j, k = i % N, (i + 1) % N
        tx = self.x[j] + (self.x[k] - self.x[j]) * fr
        tz = self.z[j] + (self.z[k] - self.z[j]) * fr
        hx, hn = s["hx"], -s["hz"]
        l = math.hypot(hx, hn)
        hx, hn = hx / l, hn / l
        rx = tx - s["x"] + hx * p["wheelbase"] / 2
        rn = -(tz - s["z"]) + hn * p["wheelbase"] / 2
        alpha = math.atan2(hx * rn - hn * rx, hx * rx + hn * rn)    # 左が正
        delta = math.atan(2 * p["wheelbase"] * math.sin(alpha) / math.hypot(rx, rn)) * p["steer_gain"]
        return -delta / math.radians(p["max_wheel_deg"])

    def cue(self, pos, kmh, on):
        """合図（EMC Logger の emc_cues と同じ規則。頂上の設定が無いコース用）。"""
        c = self.p["cues"]
        in_turn, off, need = False, c["off_kmh"], False
        for u in c["turns"]:
            in_turn |= u["start_m"] <= pos < u["end_m"]
            if u["slow_m"] <= pos < u["start_m"]:
                off = min(off, u["off_kmh"])
            if u["approach_m"] <= pos < u["start_m"]:
                tb, v = u["table"], u["table"][-1][1]
                for (a, va), (b, vb) in zip(tb, tb[1:]):
                    if pos <= b:
                        v = va + (vb - va) * max(0.0, pos - a) / (b - a)
                        break
                need |= kmh <= v
        if on:
            return kmh < c["restart_kmh"] + 3 if in_turn else kmh < off
        if kmh < c["restart_kmh"]:
            return True
        return not in_turn and (kmh <= c["on_kmh"] or need)

    def throttle(self, s, t):
        p, kmh = self.p, s["kmh"]
        if p["mode"] == "replay":
            # 実走の再生: 走行開始からの時刻で、アクセル（全開か全閉）とブレーキを実走の時刻表どおりに操作する
            r = p["replay"]
            self.gas = 1 if any(a <= t < b for a, b in r["gas"]) else 0
            self.brake = r["brake_value"] if any(a <= t < b for a, b in r["brake"]) else 0.0
            self.burst = sum(1 for a, _ in r["gas"] if a <= t)
            return
        if p["mode"] in ("cues", "strategy"):
            if self.engine:     # EMC Logger の合図（頂上・下りの設定を含む）。加速の合図か、止める速度に達していなければ踏む
                code, _ = self.engine.update(s["spline"] * p["strategy"]["lap_m"], kmh, self.gas > 0)
                want = code in (emc_cues.ACCEL, emc_cues.STOP_AT, emc_cues.CUT_AT)
                lags = (p["strategy"].get("accel_lag_s", 0.0), p["strategy"]["cut_lag_s"])
            else:
                want = self.cue(s["spline"] * p["cues"]["lap_m"], kmh, self.gas > 0)
                lags = (p["cues"]["accel_lag_s"], p["cues"]["cut_lag_s"])
            if want and not self.gas:
                self.go_at = self.go_at if self.go_at is not None else t + lags[0]
                if t >= self.go_at:
                    self.gas, self.stop_at, self.go_at = 1, None, None
            elif not want and self.gas:
                self.stop_at = self.stop_at if self.stop_at is not None else t + lags[1]
                if t >= self.stop_at:
                    self.gas, self.stop_at, self.go_at = 0, None, None
            elif want:
                self.stop_at = None
            else:
                self.go_at = None
            return
        if self.burst >= len(p["bursts"]):
            self.gas = 0
            return
        b = p["bursts"][self.burst]
        if not self.gas:
            if self.prog >= b["on"]:
                self.gas = 1
                late = t - b["t_on"]        # 遅れていれば少し速く、進んでいれば少し遅くまで加速して時間を合わせる
                adj = max(-p["adj_max"], min(p["adj_max"], late * p["adj_gain"])) if self.burst else 0.0
                self.target = min(b["off"] + adj, b.get("cap", 99))
        elif kmh >= self.target or self.prog >= b["off_pos"] + p["off_slack_m"]:
            self.gas = 0
            self.burst += 1

    def step(self, s, dt):
        """1 フレーム分の操作を決める。戻り値は (steer, gas)。"""
        f = self.locate(s)
        if self.t0 is None:
            self.t0, self.f0, self.d0 = s["t"], s["fuel"], s["dist"]
        t = s["t"] - self.t0
        was = self.gas
        self.throttle(s, t)
        if self.gas and not was:
            self.starts += 1
        if self.gas != was:
            self.events.append((round(t, 3), round(self.prog, 2), round(s["kmh"], 2), self.gas, round(s["fuel"] - self.f0, 5)))
        want = max(-1.0, min(1.0, self.steering(s, f)))
        r = self.p["steer_rate"] * dt
        self.steer = max(self.steer - r, min(self.steer + r, want))
        return self.steer, self.gas
