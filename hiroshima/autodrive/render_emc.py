#!/usr/bin/env python3
"""EMC Logger の合図で走らせた確認走行（mode = "strategy"。もてぎ・鈴鹿）の録画に、走行支援の表示と半透明のカウルの枠を重ねる。

表示の配置・描き方は広島コースの render_overlay.py と同じにしてある（上の帯と下の帯）。違いは次のとおり。
  - 合図は、記録（AC の周回位置・速度・アクセル）を EMC Logger と同じ emc_cues で再生して求める（自動運転も同じ規則で走っている）
  - 速度のグラフには、計画の速度の代わりに、加速・停止の速度、頂上の手前の「止める速度」、加速しない区間、前方の標高を描く
  - ゴールの見込みは、ここまでの平均速度で残りを走ったときの時刻

使い方: render_emc.py runs/<名前> 出力.mp4 [--offset-ms -40] [--from 秒] [--to 秒] [--workers N]
  時刻は発進からの秒。--offset-ms は「映像の時刻に足すと記録の時刻になる値」（広島コースの sync_check.py で測った値を使う）
"""
import argparse
import csv
import json
import os
import subprocess
import sys
from concurrent.futures import ProcessPoolExecutor

import numpy as np
from PIL import Image, ImageDraw

import render_overlay as ro
import sync_check
from plan_common import HERE

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(HERE)), "hurosiki", "ac_app", "emc_logger"))
import emc_cues  # noqa: E402

W, TOP_H, BOT_H = ro.W, ro.TOP_H, ro.BOT_H
INK, DIM, PANEL = ro.INK, ro.DIM, ro.PANEL
GREEN, RED, BLUE, AMBER = ro.GREEN, ro.RED, ro.BLUE, ro.AMBER
font, clock = ro.font, ro.clock
FSTART = ro.FSTART
CREST_LABEL = {"S": "S 字", "DUNLOP": "ダンロップ", "SOUTH": "南端"}
V_MAX = {"emc_suzuka_east": 65}       # 速度のグラフの上端 [km/h]（既定 40）
SPAN_BACK, SPAN_FWD = 100, 400        # 速度のグラフの範囲 [m]


def label(c):
    return CREST_LABEL.get(c["name"], c["name"])


def ahead(a, b, L):
    """周回上で a から b まで進む距離 [0, L)。"""
    return (b - a) % L


class Data:
    def __init__(self, d):
        self.plan = p = json.load(open(os.path.join(d, "plan.json")))
        self.res = json.load(open(os.path.join(d, "result.json")))
        self.strat = s = p["strategy"]
        r = list(csv.DictReader(open(os.path.join(d, "driver.csv"))))
        col = lambda k: np.array([float(x[k]) for x in r])
        self.t, self.wall, self.st, self.kmh = col("t"), col("wall"), col("station"), col("kmh")
        self.lat, self.gas, self.fuel, self.starts = col("lateral"), col("gas_cmd"), col("fuel"), col("starts")
        sim = col("sim_t")
        lg = list(csv.DictReader(open(os.path.join(d, "log.csv"))))
        lt = np.array([float(x["sim_t"]) for x in lg])
        self.rpm = np.interp(sim, lt, [float(x["rpm"]) for x in lg])
        # 周回位置（AC の spline）を周をまたいで続く値にする
        sp = np.array([float(x["spline"]) for x in lg])
        wraps = np.concatenate([[0], np.cumsum(np.diff(sp) < -0.5) - np.cumsum(np.diff(sp) > 0.5)])
        self.u = np.interp(sim, lt, sp + wraps)
        self.v0 = sync_check.video_start(d) if os.path.exists(os.path.join(d, "ffmpeg.log")) else None
        self.L = s["lap_m"]
        self.n, self.s0 = p["n"], p["start_station"]
        self.x, self.y, self.z = np.array(p["x"]), np.array(p["y"]), np.array(p["z"])
        self.periodic = p["n"] < p["race_stations"]           # もてぎ: 1 周の点を繰り返す。鈴鹿: スタートからの一続きの点
        self.race_m = float(p["race_stations"])
        self.laps = p["laps"]
        self.limit = s["time_limit_s"] * p["laps"] / s["laps"]
        self.off_m = self.limit * 25 / 3.6                    # 平均 25 km/h の距離（規定時間の基準）
        self.end_t = self.res["time"]
        self.u0 = int(np.floor(self.u[0]))
        # 合図を EMC Logger と同じ規則で再生する
        eng = emc_cues.CueEngine(s)
        self.code, self.val = [], np.zeros(len(self.t))
        for k in range(len(self.t)):
            c, v = eng.update(self.u[k] * self.L, self.kmh[k], self.gas[k] > 0)
            self.code.append(c)
            self.val[k] = v if v is not None else np.nan
        self.crests = s["crests"]

    def idx(self, st):
        """記録の位置（計画の点の番号の通算）→ 計画の点の番号。"""
        i = np.floor(np.asarray(st) + self.s0).astype(int)
        return i % self.n if self.periodic else np.clip(i, 0, self.n - 1)

    def at(self, t):
        return min(max(int(np.searchsorted(self.t, t, "right")) - 1, 0), len(self.t) - 1)


class Hud:
    MAP = (1404, TOP_H + 46, 476, 170)        # x, y, 幅, 高さ
    PLOT = (690, TOP_H + 56, 650, 184)

    def __init__(self, D):
        self.D = D
        self.vmax = V_MAX.get(D.plan["track"], 40)
        self.fit_map()
        self.base = self.static()

    def fit_map(self):
        """コース図: 長い向きを横にして枠に収める。"""
        D = self.D
        m = min(D.n, int(D.L * 1.3) + 600) if not D.periodic else D.n
        P = np.stack([D.x[:m], -D.z[:m]], 1)
        c = P.mean(0)
        _, _, vt = np.linalg.svd(P - c, full_matrices=False)
        Q = (P - c) @ vt.T
        Q[:, 1] *= -1 if np.linalg.det(vt) < 0 else 1
        lo, hi = Q.min(0), Q.max(0)
        x, y, w, h = self.MAP
        k = min(w / (hi[0] - lo[0]), h / (hi[1] - lo[1]))
        off = np.array([x + (w - k * (hi[0] - lo[0])) / 2, y + (h - k * (hi[1] - lo[1])) / 2])
        self.map_f = lambda px, pz: ((np.stack([px, -pz], -1) - c) @ vt.T * [1, -1 if np.linalg.det(vt) < 0 else 1] - lo) * [k, -k] + off + [0, k * (hi[1] - lo[1])]
        self.map_pts = [tuple(q) for q in self.map_f(D.x[:m:3], D.z[:m:3])]

    def mp(self, i):
        q = self.map_f(np.array([self.D.x[i]]), np.array([self.D.z[i]]))[0]
        return float(q[0]), float(q[1])

    def static(self):
        D = self.D
        im = Image.new("RGBA", (W, TOP_H + BOT_H), (0, 0, 0, 0))
        d = ImageDraw.Draw(im)
        for box in ((16, 12, 820, 156), (836, 12, 1400, 156), (1416, 12, 1904, 156),
                    (16, TOP_H + 8, 612, TOP_H + 288), (628, TOP_H + 8, 1364, TOP_H + 288), (1380, TOP_H + 8, 1904, TOP_H + 288)):
            d.rounded_rectangle(box, 12, fill=PANEL)
        d.text((856, 20), "経過時間 / 制限時間", font=font(22, False), fill=DIM)
        d.text((1436, 20), "ゴール見込み（ここまでの平均速度で）", font=font(22, False), fill=DIM)
        y = TOP_H + 8
        d.text((36, y + 8), "速度", font=font(22, False), fill=DIM)
        d.text((350, y + 8), "燃料（AC の実走）", font=font(22, False), fill=DIM)
        d.text((648, y + 8), "速度と合図（後ろ %d m 〜 前 %d m）・標高" % (SPAN_BACK, SPAN_FWD), font=font(22, False), fill=DIM)
        d.text((1400, y + 8), "コース図", font=font(22, False), fill=DIM)
        x0, y0, w, h = self.PLOT
        for v in range(10, self.vmax + 1, 10):
            yy = self.py(v)
            d.line((x0, yy, x0 + w, yy), fill=(255, 255, 255, 40), width=1)
            d.text((x0 - 8, yy), str(v), font=font(18, False), fill=DIM, anchor="rm")
        for m in (0, 100, 200, 300, 400):
            xx = self.px(m) - (18 if m == 400 else 0)
            d.text((xx, y0 + h + 4), "現在" if m == 0 else "%d m" % m, font=font(18, False), fill=DIM, anchor="ma")
        d.line(self.map_pts, fill=(170, 178, 188, 255), width=4, joint="curve")
        # ゴール・スタート（計画の最初の点）・頂上
        gi = self.D.idx(self.D.race_m)
        for i, name, colr in ((gi, "ゴール", (90, 150, 255, 255)), (self.D.idx(0), "スタート", (255, 90, 90, 255))):
            gx, gy = self.mp(i)
            d.ellipse((gx - 6, gy - 6, gx + 6, gy + 6), fill=colr)
            d.text((gx + 9, gy - 9), name, font=font(17, False), fill=DIM, anchor="lb")
        return im

    def px(self, m):
        x0, _, w, _ = self.PLOT
        return x0 + (m + SPAN_BACK) / float(SPAN_BACK + SPAN_FWD) * w

    def py(self, v):
        _, y0, _, h = self.PLOT
        return y0 + h - np.clip(v, 0, self.vmax) / float(self.vmax) * h

    def zone_of(self, pos):
        """pos が頂上の手前の登り・加速しない下りの中なら (種類, 頂上の設定, 区間の終わりまで [m])。"""
        L = self.D.L
        for c in self.D.crests:
            if emc_cues.in_range(c["zone_start_m"], c["crest_m"], pos):
                return "climb", c, ahead(pos, c["crest_m"], L)
            if emc_cues.in_range(c["crest_m"], c["coast_end_m"], pos):
                return "coast", c, ahead(pos, c["coast_end_m"], L)
        return None, None, 0

    def draw(self, t):
        D, L, s = self.D, self.D.L, self.D.strat
        im = self.base.copy()
        d = ImageDraw.Draw(im)
        k = D.at(t)
        done = t >= D.end_t
        st, kmh = D.st[k], D.kmh[k]
        pos = (D.u[k] * L) % L
        gas = D.gas[k] > 0 and not done and t >= 0
        code, val = D.code[k], D.val[k]
        t_show = min(max(t, 0), D.end_t)
        lap = min(max(int(np.floor(D.u[k])) - D.u0 + 1, 1), D.laps)
        kind, crest, rest = self.zone_of(pos)

        # --- 合図 ---
        if t < 0:
            head, col, sub = "発進待ち", BLUE, "発進まで %.0f 秒" % np.ceil(-t)
        elif done:
            ok = D.end_t <= D.limit
            head, col, sub = "ゴール", GREEN if ok else RED, "制限時間まで %.1f 秒を残して完走" % (D.limit - D.end_t)
        elif gas:
            head, col = "加速", GREEN
            if code == emc_cues.CUT_AT:
                sub = "%.1f km/h で停止" % val
            elif code == emc_cues.STOP_AT:
                sub = "%.0f km/h で停止" % val
            else:
                head, col, sub = "停止", AMBER, "アクセルを離す"
        else:
            if code == emc_cues.ACCEL:
                head, col, sub = "加速", GREEN, "始動して全開"
            elif code == emc_cues.COAST_CREST:
                head, col, sub = "頂上まで惰行", BLUE, "頂上まで %.0f m" % rest
            elif kind == "coast":
                head, col, sub = "惰行（下り）", BLUE, "加速しない あと %.0f m" % rest
            else:
                head, col = "惰行", BLUE
                sub = "%d km/h まで落ちたら加速" % s["on_kmh"]
                if kmh < s["on_kmh"] + 1.5:
                    head, col = "まもなく加速", AMBER
        d.rounded_rectangle((28, 24, 420, 144), 10, fill=col)
        d.text((224, 84), head, font=font(62 if len(head) <= 4 else 46), fill=(20, 20, 20, 255) if col == AMBER else INK, anchor="mm")
        d.text((440, 30), sub, font=font(30 if len(sub) <= 14 else 26), fill=INK)
        # 次の区間の予告
        msg, mc = "", AMBER
        if kind == "climb":
            msg, mc = "%s頂上を %d km/h で越える" % (label(crest), crest["target_kmh"]), RED
        elif kind == "coast":
            msg, mc = "%sの先の下り" % label(crest), BLUE
        else:
            nxt = min(D.crests, key=lambda c: ahead(pos, c["zone_start_m"], L))
            dist = ahead(pos, nxt["zone_start_m"], L)
            if dist <= 300:
                msg = "%sの登りまで %.0f m" % (label(nxt), dist)
        if msg and t >= 0 and not done:
            d.rectangle((440, 92, 448, 136), fill=mc)
            d.text((460, 114), msg, font=font(26), fill=INK, anchor="lm")
        # --- 時間 ---
        d.text((856, 48), clock(t_show), font=font(54), fill=INK)
        d.text((1096, 74), "/ " + clock(D.limit), font=font(34, False), fill=DIM)
        d.text((856, 116), "残り %s" % clock(D.limit - t_show, False), font=font(28), fill=INK)
        d.text((1120, 116), "%d / %d 周目" % (lap, D.laps), font=font(28), fill=INK)
        # --- 見込み ---
        if done:
            fin = D.end_t
        elif t_show > 30 and st > 50:
            fin = t_show * D.race_m / st
        else:
            fin = None
        if fin is None:
            d.text((1436, 48), "--:--.-", font=font(54), fill=INK)
        else:
            margin = D.limit - fin
            d.text((1436, 48), clock(fin), font=font(54), fill=INK)
            d.text((1436, 116), "余裕 %+.0f 秒" % margin, font=font(28), fill=INK if margin >= 0 else RED)
        d.text((1660, 116), "ゴールまで %.0f m" % max(D.race_m - st, 0), font=font(24, False), fill=DIM)
        # --- 速度 ---
        y = TOP_H + 8
        d.text((250, y + 22), "%.1f" % kmh, font=font(104), fill=INK, anchor="ra")
        d.text((258, y + 108), "km/h", font=font(26, False), fill=DIM)
        d.text((36, y + 160), "回転 %4d rpm" % round(D.rpm[k]), font=font(26, False), fill=DIM)
        d.text((36, y + 200), "1 速　アクセル %s" % ("全開" if gas else "オフ"), font=font(26), fill=INK)
        avg = st / t_show * 3.6 if t_show > 1 else 0.0
        d.text((36, y + 238), "平均 %.2f / 最低 25" % (avg * D.off_m / D.race_m), font=font(26, False), fill=DIM)
        # --- 燃料 ---
        fuel, ns = D.fuel[k], int(D.starts[k])
        d.text((350, y + 36), "%.2f" % fuel, font=font(54), fill=INK)
        d.text((512, y + 66), "ml", font=font(28, False), fill=DIM)
        d.text((350, y + 112), ("%.0f km/L" % (st / fuel)) if fuel > 0.3 else "--- km/L", font=font(31), fill=INK)
        d.text((350, y + 160), "始動 %d 回" % ns, font=font(28), fill=INK)
        tot = fuel + ns * FSTART
        d.text((350, y + 200), "始動コスト込み", font=font(22, False), fill=DIM)
        d.text((350, y + 228), ("%.2f ml / %.0f km/L" % (tot, st / tot)) if fuel > 0.3 else "---", font=font(26, False), fill=INK)
        # --- 速度と合図のグラフ ---
        x0, y0, w, h = self.PLOT
        ms = np.arange(-SPAN_BACK, SPAN_FWD + 1, 4)
        # 標高（前後の範囲で正規化した影）
        yy = D.y[D.idx(st + ms)]
        lo, hi = yy.min(), max(yy.max(), yy.min() + 2.0)
        poly = [(self.px(m), y0 + h - (e - lo) / (hi - lo) * h * 0.55) for m, e in zip(ms, yy)]
        d.polygon(poly + [(self.px(ms[-1]), y0 + h), (self.px(ms[0]), y0 + h)], fill=(150, 150, 160, 55))
        d.text((x0 + w - 4, y0 + h - 4), "標高差 %.1f m" % (yy.max() - yy.min()), font=font(16, False), fill=DIM, anchor="rd")
        # 頂上の手前（止める速度の表）・加速しない下り
        for c in D.crests:
            a = ahead(pos, c["zone_start_m"], L)
            if a > L / 2:
                a -= L
            e = a + ahead(c["zone_start_m"], c["crest_m"], L)
            if e > -SPAN_BACK and a < SPAN_FWD:
                tb = c["table"]
                pts = [(self.px(m), self.py(v)) for m, v in ((a + ahead(c["zone_start_m"], q, L), v) for q, v in tb)
                       if -SPAN_BACK <= m <= SPAN_FWD]
                if len(pts) > 1:
                    d.line(pts, fill=AMBER, width=3)
                cm = e
                if -SPAN_BACK <= cm <= SPAN_FWD:
                    d.line((self.px(cm), y0, self.px(cm), y0 + h), fill=(250, 178, 25, 160), width=2)
                    near_left = self.px(cm) - x0 < 150
                    d.text((self.px(cm) + (4 if near_left else -4), y0 + 2), "%s頂上 %d" % (label(c), c["target_kmh"]), font=font(17),
                           fill=INK, anchor="la" if near_left else "ra")
                ce = cm + ahead(c["crest_m"], c["coast_end_m"], L)
                if ce > -SPAN_BACK and cm < SPAN_FWD:
                    d.rectangle((self.px(max(cm, -SPAN_BACK)), y0 + h - 10, self.px(min(ce, SPAN_FWD)), y0 + h), fill=(42, 120, 214, 200))
        d.line((x0, self.py(s["on_kmh"]), x0 + w, self.py(s["on_kmh"])), fill=(12, 163, 12, 200), width=2)
        d.line((x0, self.py(s["off_kmh"]), x0 + w, self.py(s["off_kmh"])), fill=(208, 59, 59, 200), width=2)
        d.text((x0 + 4, self.py(s["on_kmh"]) - 2), "加速 %d" % s["on_kmh"], font=font(16), fill=INK, anchor="ld")
        d.text((x0 + 4, self.py(s["off_kmh"]) - 2), "停止 %d" % s["off_kmh"], font=font(16), fill=INK, anchor="ld")
        # 走ってきた速度（アクセルを踏んだところは緑）
        back = int(np.searchsorted(D.st[:k + 1], st - SPAN_BACK - 5))
        step = max((k - back) // 60, 1)
        js = list(range(back, k, step)) + [k]
        for j0, j1 in zip(js, js[1:]):
            m0, m1 = D.st[j0] - st, D.st[j1] - st
            if m0 >= -SPAN_BACK:
                d.line((self.px(m0), self.py(D.kmh[j0]), self.px(m1), self.py(D.kmh[j1])),
                       fill=GREEN if D.gas[j1] > 0 else INK, width=4 if D.gas[j1] > 0 else 3)
        d.line((self.px(0), y0, self.px(0), y0 + h), fill=(255, 255, 255, 120), width=1)
        cx, cy = self.px(0), self.py(kmh)
        d.ellipse((cx - 8, cy - 8, cx + 8, cy + 8), fill=INK, outline=(10, 14, 20, 255), width=2)
        # --- コース図の現在地 ---
        mx, my = self.mp(int(D.idx(st)))
        d.ellipse((mx - 9, my - 9, mx + 9, my + 9), fill=RED, outline=INK, width=3)
        d.text((1400, y + 248), "AI ラインからの横ずれ %+.2f m　標高 %.1f m" % (D.lat[k], D.y[D.idx(st)]), font=font(20, False), fill=DIM)
        return im


def credit(extra):
    return ro.credit(extra)


def segment(args):
    d, out, t0, t1, off, frame = args
    D = Data(d)
    hud = Hud(D)
    vs = D.wall[0] - D.v0 + t0 - off          # 映像の時刻 = 発進の実時刻 - 録画開始 + t - ずれ
    n = int(round((t1 - t0) * ro.FPS_HUD))
    cmd = ["ffmpeg", "-v", "error", "-y", "-ss", "%.4f" % vs, "-t", "%.4f" % (t1 - t0 + 0.5), "-i", os.path.join(d, "raw.mkv"),
           "-f", "rawvideo", "-pix_fmt", "rgba", "-s", "%dx%d" % (W, TOP_H + BOT_H), "-r", str(ro.FPS_HUD), "-i", "-",
           "-loop", "1", "-r", str(ro.FPS_OUT), "-i", frame, "-filter_complex",
           "[0:v]fps=%d:start_time=0[v];[2:v]format=rgba,colorchannelmixer=aa=0.45[f];[v][f]overlay=shortest=1[a];"
           "[1:v]split[h1][h2];[h1]crop=%d:%d:0:0[t];[h2]crop=%d:%d:0:%d[b];[a][t]overlay=0:0[x];[x][b]overlay=0:%d[o]" % (
               ro.FPS_OUT, W, TOP_H, W, BOT_H, TOP_H, 1080 - BOT_H),
           "-map", "[o]", "-frames:v", str(int(round((t1 - t0) * ro.FPS_OUT))), "-c:v", "h264_nvenc", "-preset", "p5", "-rc", "vbr",
           "-cq", "25", "-b:v", "0", "-pix_fmt", "yuv420p", "-g", "120", out]
    p = subprocess.Popen(cmd, stdin=subprocess.PIPE)
    try:
        for i in range(n + 4):
            p.stdin.write(hud.draw(t0 + i / ro.FPS_HUD).tobytes())
        p.stdin.close()
    except BrokenPipeError:
        pass
    if p.wait():
        raise RuntimeError("ffmpeg が失敗しました: %s" % out)
    return out


def build(d, out, t0, t1, off, workers, frame=None):
    frame = frame or os.path.join(HERE, "assets/cowl.png")
    tmp = out + ".parts"
    os.makedirs(tmp, exist_ok=True)
    step = max((t1 - t0) / (workers * 3), 10.0)
    edges = [t0 + round(i * step, 1) for i in range(int((t1 - t0) / step))] + [t1]
    if len(edges) > 2 and edges[-1] - edges[-2] < 2:
        edges.pop(-2)
    jobs = [(d, os.path.join(tmp, "%03d.mp4" % i), a, b, off, frame) for i, (a, b) in enumerate(zip(edges, edges[1:]))]
    with ProcessPoolExecutor(workers) as ex:
        for i, _ in enumerate(ex.map(segment, jobs)):
            print("  %d / %d" % (i + 1, len(jobs)), flush=True)
    with open(os.path.join(tmp, "list.txt"), "w") as f:
        f.writelines("file '%03d.mp4'\n" % i for i in range(len(jobs)))
    D = Data(d)
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", "%.4f" % (D.wall[0] - D.v0 + t0 - off), "-t", "%.4f" % (t1 - t0),
                    "-i", os.path.join(d, "raw.mkv"), "-vn", "-c:a", "aac", "-b:a", "160k", os.path.join(tmp, "a.m4a")], check=True)
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "concat", "-safe", "0", "-i", os.path.join(tmp, "list.txt"),
                    "-i", os.path.join(tmp, "a.m4a"), "-c", "copy", "-movflags", "+faststart", out], check=True)


def still(d, t, out):
    """確認用: 発進から t 秒の表示だけを PNG にする（録画は使わない）。"""
    D = Data(d)
    im = Hud(D).draw(t)
    bg = Image.new("RGBA", (W, 1080), (60, 90, 120, 255))
    bg.paste(im.crop((0, 0, W, TOP_H)), (0, 0), im.crop((0, 0, W, TOP_H)))
    bot = im.crop((0, TOP_H, W, TOP_H + BOT_H))
    bg.paste(bot, (0, 1080 - BOT_H), bot)
    bg.convert("RGB").save(out)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("run")
    ap.add_argument("out")
    ap.add_argument("--offset-ms", type=float, default=-40)
    ap.add_argument("--from", dest="a", type=float, default=-2)
    ap.add_argument("--to", dest="b", type=float, default=None)
    ap.add_argument("--workers", type=int, default=6)
    ap.add_argument("--still", type=float, default=None, help="表示だけをこの時刻 [s] で PNG に描く（確認用）")
    a = ap.parse_args()
    if a.still is not None:
        still(a.run, a.still, a.out)
    else:
        D = Data(a.run)
        build(a.run, a.out, a.a, a.b if a.b is not None else D.end_t + 6, a.offset_ms / 1000, a.workers)
