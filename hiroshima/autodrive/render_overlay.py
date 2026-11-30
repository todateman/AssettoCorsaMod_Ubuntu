#!/usr/bin/env python3
"""録画に、走行に必要な情報のオーバーレイと半透明のカウルの枠を重ねる。

使い方: render_overlay.py runs/<名前> 出力.mp4 --offset-ms -36 [--from 秒] [--to 秒] [--workers N]
  時刻は発進からの秒。--offset-ms は「映像の時刻に足すと記録の時刻になる値」（sync_check.py で測る）
"""
import argparse
import bisect
import csv
import json
import os
import subprocess
import sys
from concurrent.futures import ProcessPoolExecutor

import numpy as np
from PIL import Image, ImageDraw, ImageFont

import sync_check
from plan_common import HERE, course

FPS_OUT, FPS_HUD = 60, 30
TOP_H, BOT_H = 168, 300
W = 1920
FONT_B = "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc"
FONT_R = "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"
INK, DIM = (255, 255, 255, 255), (196, 204, 214, 255)
PANEL = (10, 14, 20, 190)
GREEN, RED, BLUE, AMBER = (12, 163, 12, 255), (208, 59, 59, 255), (42, 120, 214, 255), (250, 178, 25, 255)
LINE = (120, 190, 255, 255)
FSTART = 0.05
_fonts = {}


def font(size, bold=True):
    k = (size, bold)
    if k not in _fonts:
        _fonts[k] = ImageFont.truetype(FONT_B if bold else FONT_R, size, index=0)
    return _fonts[k]


def clock(t, tenth=True):
    s = "-" if t < 0 else ""
    t = abs(t)
    return "%s%d:%04.1f" % (s, t // 60, int(t * 10) / 10 % 60) if tenth else "%s%d:%02d" % (s, t // 60, int(t) % 60)


class Data:
    def __init__(self, d):
        self.plan = p = json.load(open(os.path.join(d, "plan.json")))
        r = list(csv.DictReader(open(os.path.join(d, "driver.csv"))))
        col = lambda k: np.array([float(x[k]) for x in r])
        self.t, self.wall, self.st, self.kmh = col("t"), col("wall"), col("station"), col("kmh")
        self.lat, self.gas, self.burst, self.fuel, self.starts = col("lateral"), col("gas_cmd"), col("burst"), col("fuel"), col("starts")
        self.steer = col("steer_cmd")
        sim = col("sim_t")
        lg = list(csv.DictReader(open(os.path.join(d, "log.csv"))))
        lt = np.array([float(x["sim_t"]) for x in lg])
        self.rpm = np.interp(sim, lt, [float(x["rpm"]) for x in lg])
        self.v0 = sync_check.video_start(d)
        self.n, self.s0 = p["n"], p["start_station"]
        self.cum = np.array(p["cum"])
        self.lap_m = self.cum[-1]
        self.plan_v, self.plan_t = np.array(p["plan_v"]), np.array(p["plan_t"])
        self.bursts = p["bursts"]
        self.limit = p["limit_s"]
        self.end_t, self.end_wall = self.t[-1], self.wall[-1]
        self.race_m = self.dist_of(p["race_stations"])
        self.off_m, self.min_kmh = p["official"]["distance_m"], p["official"]["min_average_kmh"]
        self.full_m = float(self.race_m - self.dist_of(model_start()))
        c = course()
        self.sd = np.array([c.to_sd(c.at(i, p["offset"][i])) for i in range(c.n)])
        self.off = np.array(p["offset"])
        import model
        tr = model.Track(c, p["offset"])
        self.turn = tr.turn
        # 車線の端（M 線から左が正）。折り返しの内側の平坦車線では、区分線（0）と内側の白線
        self.lane_r, self.lane_l = np.zeros(c.n), np.zeros(c.n)
        st = c.p["straight"]
        for i in range(c.n):
            north = c.tan[i][0] * c.ux + c.tan[i][1] * c.uy > 0
            s = st["north"] if north else st["south"]
            if c.wi[i] > 0.8:
                self.lane_r[i], self.lane_l[i] = -c.wi[i], 0.0
            else:
                self.lane_r[i], self.lane_l[i] = -c.wi[i], abs(s["right"] - s["lane"])
        t = self.turn.astype(int)
        self.turn_starts = [i for i in range(c.n) if t[i] and not t[i - 1]]
        self.turn_ends = [i for i in range(c.n) if t[i - 1] and not t[i]]

    def dist_of(self, st):
        """スタートラインからの通算の距離 [m]（ルートに沿って）。"""
        x = np.asarray(st, float) + self.s0
        lap = np.floor(x / self.n)
        return lap * self.lap_m + np.interp(x - lap * self.n, np.arange(self.n + 1), self.cum) - self.cum[self.s0]

    def at(self, t):
        k = min(max(bisect.bisect_right(self.t, t) - 1, 0), len(self.t) - 1)
        return k


class Hud:
    def __init__(self, D):
        self.D = D
        self.base = self.static()

    # --- 配置 ---
    MAP = (1382, 470 - 300 + 12 - 168 + 168, 526, 118)        # x, y（帯の中の座標）, 幅, 高さ
    PLOT = (640, 168 + 44, 700, 206)

    def static(self):
        """動かない部分（パネルの地・見出し・コース図・軸）。上の帯と下の帯を縦につないだ 1 枚。"""
        im = Image.new("RGBA", (W, TOP_H + BOT_H), (0, 0, 0, 0))
        d = ImageDraw.Draw(im)
        for box in ((16, 12, 820, 156), (836, 12, 1400, 156), (1416, 12, 1904, 156),
                    (16, TOP_H + 8, 612, TOP_H + 288), (628, TOP_H + 8, 1364, TOP_H + 288), (1380, TOP_H + 8, 1904, TOP_H + 288)):
            d.rounded_rectangle(box, 12, fill=PANEL)
        d.text((856, 20), "経過時間 / 制限時間", font=font(22, False), fill=DIM)
        d.text((1436, 20), "ゴール見込み（計画との比較）", font=font(22, False), fill=DIM)
        y = TOP_H + 8
        d.text((36, y + 8), "速度", font=font(22, False), fill=DIM)
        d.text((350, y + 8), "燃料（AC の実走）", font=font(22, False), fill=DIM)
        d.text((648, y + 8), "速度の計画と実際（後ろ 100 m 〜 前 400 m）", font=font(22, False), fill=DIM)
        d.text((1400, y + 8), "コース図（横方向を拡大）", font=font(22, False), fill=DIM)
        x0, y0, w, h = self.plot()
        for v in (20, 25, 30):
            yy = self.py(v)
            d.line((x0, yy, x0 + w, yy), fill=(255, 255, 255, 40), width=1)
            d.text((x0 - 8, yy), str(v), font=font(18, False), fill=DIM, anchor="rm")
        for m in (0, 100, 200, 300, 400):
            xx = self.px(m) - (18 if m == 400 else 0)
            d.text((xx, y0 + h + 4), "現在" if m == 0 else "%d m" % m, font=font(18, False), fill=DIM, anchor="ma")
        # コース図
        pts = [self.mp(i) for i in range(0, self.D.n, 4)]
        d.line(pts + pts[:1], fill=(170, 178, 188, 255), width=4, joint="curve")
        self.map_base = None
        gx, gy = self.mp(0)
        d.line((gx, gy - 9, gx, gy + 9), fill=(90, 150, 255, 255), width=4)
        sx, sy = self.mp(self.D.s0)
        d.line((sx, sy - 9, sx, sy + 9), fill=(255, 90, 90, 255), width=4)
        d.text((gx, gy - 12), "ゴール", font=font(17, False), fill=DIM, anchor="mb")
        d.text((sx, sy - 12), "スタート", font=font(17, False), fill=DIM, anchor="mb")
        # 加速する区間（4 周目の代表値）
        for b in self.D.bursts:
            lap = int((self.D.s0 + b["on"]) // self.D.n)
            if lap == 3:
                a, e = int(self.D.s0 + b["on"]), int(self.D.s0 + b["off_pos"])
                d.line([self.mp(i % self.D.n) for i in range(a, e + 1, 2)], fill=GREEN, width=8)
        ly = y + 168
        d.line((1400, ly, 1428, ly), fill=GREEN, width=8)
        d.text((1436, ly), "加速する区間", font=font(18, False), fill=DIM, anchor="lm")
        d.text((1400, y + 186), "車線内の位置", font=font(22, False), fill=DIM)
        return im

    def plot(self):
        return 690, TOP_H + 56, 650, 184

    def px(self, m):
        x0, _, w, _ = self.plot()
        return x0 + (m + 100) / 500.0 * w

    def py(self, v):
        _, y0, _, h = self.plot()
        return y0 + h - (np.clip(v, 12, 33) - 12) / 21.0 * h

    def mp(self, i):
        s, dd = self.D.sd[i % self.D.n]
        lo, hi = self.D.sd[:, 0].min(), self.D.sd[:, 0].max()
        dl, dh = self.D.sd[:, 1].min(), self.D.sd[:, 1].max()
        return (1404 + (s - lo) / (hi - lo) * 476, TOP_H + 74 + (dd - dl) / (dh - dl) * 66)

    def draw(self, t):
        """発進から t 秒の状態を描く。"""
        D = self.D
        im = self.base.copy()
        d = ImageDraw.Draw(im)
        k = D.at(t)
        done = t >= D.end_t
        st, kmh = D.st[k], D.kmh[k]
        pos = float(D.dist_of(st))
        gas = D.gas[k] > 0 and not done and t >= 0
        nb = int(D.burst[k])
        t_show = min(max(t, 0), D.end_t)
        # 周回: ゴールラインを通過するたびに増える
        lap = min(max(int((st + D.s0) // D.n) + 1, 1), D.plan["laps"])
        i = int(np.floor(st + D.s0)) % D.n

        # --- 今の操作と次の操作 ---
        if t < 0:
            head, col, sub = "発進待ち", BLUE, "発進まで %.0f 秒" % np.ceil(-t)
        elif done:
            ok = D.end_t <= D.limit
            head, col, sub = "ゴール", GREEN if ok else RED, "制限時間まで %.1f 秒を残して完走" % (D.limit - D.end_t)
        elif gas:
            b = D.bursts[min(nb, len(D.bursts) - 1)]
            rest = max(float(D.dist_of(b["off_pos"])) - pos, 0)
            head, col, sub = "加速", GREEN, "%.1f km/h で停止（あと約 %.0f m）" % (b["off"], rest)
        else:
            head, col = "惰行", BLUE
            if nb < len(D.bursts):
                b = D.bursts[nb]
                rest = float(D.dist_of(b["on"])) - pos
                sub = "次の加速まで %.0f m" % max(rest, 0)
                if rest < 40:
                    head, col = "まもなく加速", AMBER
            else:
                sub = "ゴールまで惰行 %.0f m" % max(D.race_m - pos, 0)
        d.rounded_rectangle((28, 24, 420, 144), 10, fill=col)
        d.text((224, 84), head, font=font(62 if len(head) <= 4 else 52), fill=(20, 20, 20, 255) if col == AMBER else INK, anchor="mm")
        d.text((440, 30), sub, font=font(30 if len(sub) <= 13 else 24), fill=INK)
        # 折り返しの予告
        msg = ""
        if D.turn[i]:
            e = min((x - i) % D.n for x in D.turn_ends)
            msg = "折り返し中　出口まで %d m" % e
        else:
            s = min((x - i) % D.n for x in D.turn_starts)
            msg = "折り返しまで %d m" % s if s <= 250 else ""
        if msg and t >= 0 and not done:
            d.rectangle((440, 92, 448, 136), fill=AMBER if not D.turn[i] else RED)
            d.text((460, 114), msg, font=font(28), fill=INK, anchor="lm")
        # --- 時間 ---
        d.text((856, 48), clock(t_show), font=font(54), fill=INK)
        d.text((1096, 74), "/ " + clock(D.limit), font=font(34, False), fill=DIM)
        d.text((856, 116), "残り %s" % clock(D.limit - t_show, False), font=font(28), fill=INK)
        d.text((1120, 116), "%d / %d 周目" % (lap, D.plan["laps"]), font=font(28), fill=INK)
        # --- 見込み ---
        s = min(max(st - model_start(), 0), len(D.plan_t) - 1)
        late = t_show - float(np.interp(s, np.arange(len(D.plan_t)), D.plan_t)) if t > 0 else 0.0
        fin = D.end_t if done else D.plan_t[-1] + late
        margin = D.limit - fin
        d.text((1436, 48), clock(fin), font=font(54), fill=INK)
        d.text((1436, 116), "余裕 %+.0f 秒" % margin, font=font(28), fill=INK if margin >= 0 else RED)
        d.text((1660, 116), "計画比 %+.1f 秒" % late, font=font(26, False), fill=DIM)
        # --- 速度 ---
        y = TOP_H + 8
        d.text((250, y + 22), "%.1f" % kmh, font=font(104), fill=INK, anchor="ra")
        d.text((258, y + 108), "km/h", font=font(26, False), fill=DIM)
        d.text((36, y + 160), "回転 %4d rpm" % round(D.rpm[k]), font=font(26, False), fill=DIM)
        d.text((36, y + 200), "1 速　アクセル %s" % ("全開" if gas else "オフ"), font=font(26), fill=INK)
        avg = pos_avg(D, k, t_show)
        d.text((36, y + 238), "平均 %.2f / 最低 %.0f" % (avg * D.off_m / D.full_m, D.min_kmh), font=font(26, False), fill=DIM)
        # --- 燃料 ---
        fuel, ns = D.fuel[k], int(D.starts[k])
        dist = pos - float(D.dist_of(model_start()))
        d.text((350, y + 36), "%.2f" % fuel, font=font(54), fill=INK)
        d.text((512, y + 66), "ml", font=font(28, False), fill=DIM)
        d.text((350, y + 112), ("%.0f km/L" % (dist / fuel)) if fuel > 0.3 else "--- km/L", font=font(31), fill=INK)
        d.text((350, y + 160), "始動 %d 回" % ns, font=font(28), fill=INK)
        if fuel > 0.3:
            d.text((598, y + 106), "公式距離で", font=font(17, False), fill=DIM, anchor="ra")
            d.text((598, y + 128), "%.0f km/L" % (dist / fuel * D.off_m / D.full_m), font=font(17, False), fill=DIM, anchor="ra")
        tot = fuel + ns * FSTART
        d.text((350, y + 200), "始動コスト込み", font=font(22, False), fill=DIM)
        d.text((350, y + 228), ("%.2f ml / %.0f km/L" % (tot, dist / tot)) if fuel > 0.3 else "---", font=font(26, False), fill=INK)
        # --- 速度の計画 ---
        x0, y0, w, h = self.plot()
        g = np.arange(int(st) - 110, int(st) + 420, 3)
        m = D.dist_of(g) - pos
        vis = (m >= -100) & (m <= 400) & (g >= model_start()) & (g - model_start() < len(D.plan_v))
        seg = g[vis]
        for b in D.bursts[max(nb - 2, 0):nb + 4]:
            a, e = float(D.dist_of(b["on"])) - pos, float(D.dist_of(b["off_pos"])) - pos
            if e > -100 and a < 400:
                d.rectangle((self.px(max(a, -100)), y0, self.px(min(e, 400)), y0 + h), fill=(12, 163, 12, 70))
                if a > 10:
                    d.text((self.px(max(a, -100)) + 2, y0 + 2), "加速", font=font(18), fill=INK)
        for q in seg[::3]:
            if D.turn[(int(q) + D.s0) % D.n]:
                mm = float(D.dist_of(q)) - pos
                d.rectangle((self.px(mm), y0 + h - 8, self.px(mm) + 12, y0 + h), fill=(250, 178, 25, 200))
        if len(seg) > 1:
            pv = D.plan_v[(seg - model_start()).astype(int)]
            d.line([(self.px(a), self.py(v)) for a, v in zip(m[vis], pv)], fill=LINE, width=3, joint="curve")
        back = np.searchsorted(D.st[:k + 1], st - 105)
        tr = range(back, k, max((k - back) // 40, 1))
        hist = [(self.px(float(D.dist_of(D.st[j])) - pos), self.py(D.kmh[j])) for j in tr if float(D.dist_of(D.st[j])) - pos >= -100]
        if len(hist) > 1:
            d.line(hist, fill=(255, 255, 255, 255), width=3)
        d.line((self.px(0), y0, self.px(0), y0 + h), fill=(255, 255, 255, 120), width=1)
        cx, cy = self.px(0), self.py(kmh)
        d.ellipse((cx - 8, cy - 8, cx + 8, cy + 8), fill=INK, outline=(10, 14, 20, 255), width=2)
        # --- コース図の現在地 ---
        mx, my = self.mp(i)
        d.ellipse((mx - 9, my - 9, mx + 9, my + 9), fill=RED, outline=INK, width=3)
        # --- 車線内の位置 ---
        bx, bw, by = 1410, 466, y + 222
        lo, hi = D.lane_r[i], D.lane_l[i]
        fx = lambda v: bx + (hi - v) / max(hi - lo, 0.1) * bw          # 左端＝車線の左の線
        d.rectangle((bx, by, bx + bw, by + 34), fill=(70, 74, 80, 255))
        d.line((bx, by - 2, bx, by + 36), fill=INK, width=5)
        d.line((bx + bw, by - 2, bx + bw, by + 36), fill=INK, width=5)
        tx = fx(D.off[i])
        d.polygon([(tx - 8, by - 10), (tx + 8, by - 10), (tx, by + 2)], fill=LINE)
        car = D.off[i] + D.lat[k]
        half = 0.32 / max(hi - lo, 0.1) * bw
        d.rounded_rectangle((fx(car) - half, by + 6, fx(car) + half, by + 28), 6, fill=INK)
        d.text((bx, by + 38), "左の線まで %.1f m" % (hi - car), font=font(18, False), fill=DIM)
        d.text((bx + bw, by + 38), "右の線まで %.1f m" % (car - lo), font=font(18, False), fill=DIM, anchor="ra")
        return im


def model_start():
    import model
    return int(model.START_OFFSET)


def pos_avg(D, k, t):
    return (float(D.dist_of(D.st[k])) - float(D.dist_of(model_start()))) / t * 3.6 if t > 1 else 0.0


def credit(extra):
    """末尾に出す出典と条件の 1 枚。"""
    im = Image.new("RGBA", (W, 1080), (8, 12, 18, 235))
    d = ImageDraw.Draw(im)
    y = 90
    for text, size, bold in extra:
        d.text((120, y), text, font=font(size, bold), fill=INK if bold else DIM)
        y += int(size * 1.62)
    return im


def segment(args):
    d, out, t0, t1, off, idx, frame = args
    D = Data(d)
    hud = Hud(D)
    # 映像の時刻 = 発進の実時刻 - 録画開始 + t - ずれ
    vs = D.wall[0] - D.v0 + t0 - off
    n = int(round((t1 - t0) * FPS_HUD))
    cmd = ["ffmpeg", "-v", "error", "-y", "-ss", "%.4f" % vs, "-t", "%.4f" % (t1 - t0 + 0.5), "-i", os.path.join(d, "raw.mkv"),
           "-f", "rawvideo", "-pix_fmt", "rgba", "-s", "%dx%d" % (W, TOP_H + BOT_H), "-r", str(FPS_HUD), "-i", "-",
           "-loop", "1", "-r", str(FPS_OUT), "-i", frame, "-filter_complex",
           "[0:v]fps=%d:start_time=0[v];[2:v]format=rgba,colorchannelmixer=aa=0.45[f];[v][f]overlay=shortest=1[a];"
           "[1:v]split[h1][h2];[h1]crop=%d:%d:0:0[t];[h2]crop=%d:%d:0:%d[b];[a][t]overlay=0:0[x];[x][b]overlay=0:%d[o]" % (
               FPS_OUT, W, TOP_H, W, BOT_H, TOP_H, 1080 - BOT_H),
           "-map", "[o]", "-frames:v", str(int(round((t1 - t0) * FPS_OUT))), "-c:v", "h264_nvenc", "-preset", "p5", "-rc", "vbr", "-cq", "25",
           "-b:v", "0", "-pix_fmt", "yuv420p", "-g", "120", out]
    p = subprocess.Popen(cmd, stdin=subprocess.PIPE)
    try:
        for k in range(n + 4):
            p.stdin.write(hud.draw(t0 + k / FPS_HUD).tobytes())
        p.stdin.close()
    except BrokenPipeError:
        pass
    if p.wait():
        raise RuntimeError("ffmpeg が失敗しました: %s" % out)
    return out


def audio(d, out, t0, t1, off, D):
    """音声を切り出す。音声は映像と別に開始時刻が記録されているが、ffmpeg が映像に合わせて並べている。"""
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", "%.4f" % (D.wall[0] - D.v0 + t0 - off), "-t", "%.4f" % (t1 - t0),
                    "-i", os.path.join(d, "raw.mkv"), "-vn", "-c:a", "aac", "-b:a", "160k", out], check=True)


def build(d, out, t0, t1, off, workers, frame):
    tmp = out + ".parts"
    os.makedirs(tmp, exist_ok=True)
    step = max((t1 - t0) / (workers * 3), 10.0)
    edges = [t0 + round(i * step, 1) for i in range(int((t1 - t0) / step))] + [t1]
    if edges[-1] - edges[-2] < 2 and len(edges) > 2:
        edges.pop(-2)
    jobs = [(d, os.path.join(tmp, "%03d.mp4" % i), a, b, off, i, frame) for i, (a, b) in enumerate(zip(edges, edges[1:]))]
    with ProcessPoolExecutor(workers) as ex:
        for i, _ in enumerate(ex.map(segment, jobs)):
            print("  %d / %d" % (i + 1, len(jobs)), flush=True)
    with open(os.path.join(tmp, "list.txt"), "w") as f:
        f.writelines("file '%03d.mp4'\n" % i for i in range(len(jobs)))
    audio(d, os.path.join(tmp, "a.m4a"), t0, t1, off, Data(d))
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "concat", "-safe", "0", "-i", os.path.join(tmp, "list.txt"),
                    "-i", os.path.join(tmp, "a.m4a"), "-c", "copy", "-movflags", "+faststart", out], check=True)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("run")
    ap.add_argument("out")
    ap.add_argument("--offset-ms", type=float, default=0)
    ap.add_argument("--from", dest="a", type=float, default=-2)
    ap.add_argument("--to", dest="b", type=float, default=None)
    ap.add_argument("--workers", type=int, default=6)
    a = ap.parse_args()
    D = Data(a.run)
    build(a.run, a.out, a.a, a.b if a.b is not None else D.end_t + 6, a.offset_ms / 1000, a.workers, os.path.join(HERE, "assets/cowl.png"))
