#!/usr/bin/env python3
"""実走ログから、AC で同じ走りを再生する計画（build/replay_plan.json）を作る。

- ルート: 実車が止まっていた発進位置から、発進レーン → 7 周 → ゴールレーンでピットへ曲がる所まで、GPS の軌跡どおり。
  周回中は実車のライン（register.py の real_line.json）に乗せ、そこから 3 m 以上離れた所（発進レーン・ゴールレーン）
  だけ GPS の横位置を使う。路面からはみ出す所はラインの方へ寄せる
- アクセル: 実走の加速ごとに、速度が上がり始めた時刻から噴射が終わった時刻（＋ off_delay_s）まで全開。
  AC には始動の遅れが無いので、噴射開始ではなく実際に駆動が始まった時刻に合わせる。速度が上がらなかった噴射（始動の失敗）は踏まない
- ブレーキ: 加速していないのに brake_decel より強く減速している所
- 時刻: AC の走行開始（t = 0）は、実走で最初に動き出した時刻の lead_s 秒前

hiroshima/autodrive/run_ac.py の mode = "replay" で走らせる（driver.py）。

使い方: python3 make_replay_plan.py
"""
import json
import os

import numpy as np

import common as C

# 視点の位置（eye・eye_pitch）は引き継がない。広島の計画の値は、車両の目の位置を決め直す前のもの（目より 16 cm 低い）。
# 計画に eye が無ければ、run_ac.py は車両データの運転者の目の位置（car.ini の DRIVEREYES）で撮る
KEEP = ("wheelbase", "max_wheel_deg", "limiter", "consumption", "look_min", "look_t", "steer_gain", "steer_rate",
        "wait_s", "coast_after_s", "quit_after_s", "log_dt", "fov")


def thrust(log, bursts, rp):
    """各加速の、駆動が始まった時刻（速度の上がり方が、直前の惰行より rise_accel 以上強くなった時刻）。

    戻り値 [(噴射開始, 駆動開始 or None, 噴射終了), ...]。噴射中に速度が上がらなければ None（始動の失敗）。
    """
    t, v = log.t, log.v
    out = []
    for a, _, e in bursts:
        ia, ie = int(np.searchsorted(t, a)), int(np.searchsorted(t, e))
        i0 = int(np.searchsorted(t, a - 3))
        coast = (v[ia] - v[i0]) / (t[ia] - t[i0]) if ia > i0 else 0.0
        j, found = ia, None
        while j < ie:
            k = min(j + 5, log.n - 1)
            if (v[k] - v[j]) / (t[k] - t[j]) >= coast + rp["rise_accel"]:
                found = float(t[j])
                break
            j += 1
        out.append((a, found, e))
    return out


def brakes(log, bursts, rp, t0, t1):
    """ブレーキの区間 [(開始, 終了)]（実走の時刻）。1 秒の差分で brake_decel より強く減速し、加速中でない所。"""
    t, v = log.t, log.v
    k = 10
    acc = np.r_[(v[k:] - v[:-k]) / (t[k:] - t[:-k]), np.zeros(k)]
    on = (acc < -rp["brake_decel"]) & (log.kmh > 3) & (t < t1)
    for a, _, e in bursts:
        on &= ~((t >= a) & (t <= e + 1))
    out = []
    for i in np.flatnonzero(on):
        if out and t[i] - out[-1][1] < 1.0:
            out[-1][1] = float(t[i] + k * 0.1)
        else:
            out.append([float(t[i]), float(t[i] + k * 0.1)])
    return [(a, b) for a, b in out if b - a >= 0.5 and a >= t0]


def main():
    p = C.load_params()
    rp = p["replay"]
    log = C.Log(C.media(p, p["log"]))
    tr = np.load(os.path.join(C.BUILD, "track_real.npz"))
    rl = json.load(open(os.path.join(C.BUILD, "real_line.json"), encoding="utf-8"))
    line = C.Loop(np.array(rl["xz"]))
    L = line.length
    bursts = thrust(log, C.bursts(log, p), rp)
    go = next(b[1] for b in bursts if b[1] is not None)
    t_ref = go - rp["lead_s"]
    # 発進位置: 最初の噴射の前 10 秒の GPS の中央値
    a0 = bursts[0][0]
    st = log.gnss & (log.t >= a0 - 10) & (log.t < a0)
    start_xz = np.median(tr["xz"][st], axis=0)
    s0, e0 = line.project(start_xz[None])
    # 走行中の、ライン上の通算の距離（周回で巻き戻らないように展開）と横ずれ
    mv = log.gnss & (log.t >= go) & (log.kmh > 1.5)
    idx = np.flatnonzero(mv)
    s = np.unwrap(tr["s"][idx] / L * 2 * np.pi) / (2 * np.pi) * L
    s += np.round((s0[0] - s[0]) / L) * L          # 発進位置と同じ周に合わせる
    e = tr["e"][idx]
    # ルートの終わり: 最後の周回のあと、ラインから route_end_e_m 以上離れた所（ピットへ曲がる所）
    last_lap = log.lap[idx] >= log.lap[idx].max()
    far = np.flatnonzero(last_lap & (e > rp["route_end_e_m"]))
    iend = far[0] if len(far) else len(idx) - 1
    S, E, T = np.maximum.accumulate(s[:iend + 1]), e[:iend + 1], log.t[idx[:iend + 1]]
    grid = np.arange(s0[0], S[-1], 1.0)
    Eg = np.interp(grid, S, E)
    Eg[grid - grid[0] < 1] = e0[0]
    w = np.clip((np.abs(Eg) - rp["lane_e_m"]) / rp["lane_e_m"], 0, 1)
    lat = w * Eg
    k = np.ones(21) / 21
    lat = np.convolve(np.r_[np.full(10, lat[0]), lat, np.full(10, lat[-1])], k, "valid")
    lat[0] = e0[0]
    xz = line.at(grid) + line.left(grid) * lat[:, None]
    H = C.Height(p, fixed=True)               # 再生用のコースの高さ（起伏の補正込み）
    moved = 0
    for i in range(len(grid)):
        lf = line.left(grid[i])
        for _ in range(120):
            if all(H.at(*(xz[i] + lf * sgn * rp["edge_margin_m"])) for sgn in (-1, 1)):
                break
            xz[i] -= lf * np.sign(lat[i]) * 0.25
            moved += 1
    ys = np.array([(lambda r: r[0] if r else np.nan)(H.at(*q)) for q in xz])
    bad = np.isnan(ys)
    ys[bad] = np.interp(np.flatnonzero(bad), np.flatnonzero(~bad), ys[~bad])
    seg = np.linalg.norm(np.diff(xz, axis=0), axis=1)
    cum = np.r_[0.0, np.cumsum(seg)]
    t_end = float(T[-1])
    gas = [(round(b - t_ref, 3), round(e_ + rp["off_delay_s"] - t_ref, 3)) for a, b, e_ in bursts if b is not None]
    failed = [round(a - t_ref, 3) for a, b, _ in bursts if b is None]
    brk = [(round(a - t_ref, 3), round(b - t_ref, 3)) for a, b in brakes(log, [(a, 0, e_) for a, _, e_ in bursts], rp, go, t_end + rp["tail_s"])]
    base = json.load(open(os.path.join(C.REPO, "hiroshima", "autodrive", "data", "plan.json")))
    plan = {k_: base[k_] for k_ in KEEP}
    end_t = round(t_end - t_ref + rp["tail_s"], 3)
    plan.update({
        "track": p["track_id"], "car": p["car"], "mode": "replay", "open": True, "spawn": "START",
        "weather": rp["weather"], "sun_angle": rp["sun_angle"],
        "n": len(grid), "x": np.round(xz[:, 0], 4).tolist(), "z": np.round(xz[:, 1], 4).tolist(),
        "y": np.round(ys, 4).tolist(), "cum": np.round(np.r_[cum, cum[-1] + 1.0], 4).tolist(),
        "start_station": 0, "race_stations": len(grid) - 3, "laps": int(log.lap[idx].max() - 1),
        "replay": {"gas": gas, "brake": brk, "brake_value": rp["brake"], "failed_starts": failed},
        "end_t": end_t, "max_time": end_t + 60,
        "real": {"log": os.path.basename(log.path), "t_ref": t_ref, "t_ref_clock": C.clock_of(t_ref),
                 "line_s_start": float(s0[0]), "route_line_s": [float(grid[0]), float(grid[-1])],
                 "t_route_end": t_end},
    })
    with open(os.path.join(C.BUILD, "replay_plan.json"), "w", encoding="utf-8") as f:
        json.dump(plan, f, ensure_ascii=False)
    # 車内の映像と比べる走行用（運転者の目の視点。自動露出の上限を下げ、窓の外が白く飛ばないようにする）
    with open(os.path.join(C.BUILD, "replay_plan_driver.json"), "w", encoding="utf-8") as f:
        json.dump(dict(plan, exposure_max=p["videos"]["mouth"]["ac_exposure_max"]), f,
                  ensure_ascii=False)
    print("再生の計画: build/replay_plan.json（車内の映像と比べる走行用は build/replay_plan_driver.json）")
    print("  ルート %.0f m（%d 点、路面に収めるため寄せた回数 %d）、発進位置 (%.1f, %.1f) 横ずれ %+.1f m" % (
        cum[-1], len(grid), moved, xz[0, 0], xz[0, 1], e0[0]))
    print("  時刻 0 = 実走の %s（最初に動き出した %.1f 秒前）、終了 %.1f 秒（実走 %s）" % (
        C.clock_of(t_ref), rp["lead_s"], end_t, C.clock_of(t_end + rp["tail_s"])))
    print("  加速 %d 回（始動の失敗 %d 回: %s 秒）、ブレーキ %d 回 %s" % (
        len(gas), len(failed), failed, len(brk), brk))


if __name__ == "__main__":
    main()
