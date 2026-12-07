#!/usr/bin/env python3
"""実車の車載動画と、AC での再生の録画を並べ、両方の走行データを下に出した動画を作る。

    ┌────────────── 実車 ──────────────┬──────────── Assetto Corsa ────────────┐
    │       960×540（車載動画）         │   960×540（同じ時刻の AC の録画）       │
    ├──────────────────────────────────┴────────────────────────────────────────┤
    │ 速度・アクセル・距離の差・燃料 │ 速度の推移（直近 90 秒） │ コース図（両者の位置） │
    └───────────────────────────────────────────────────────────────────────────┘

時刻は AC の走行開始からの秒（τ）でそろえる。実車の映像は「実走の時刻 = t_ref + τ」の所、AC の録画は
「driver.csv の実時刻（wall）− 録画の開始時刻（ffmpeg.log）」の所を出す。

- cowl  : カウル上カメラ（VSYSTO F9）。AC は run_ac.py --camera cowl で撮り、cowl_view.py と同じ変換で実車のカメラの向きと画角に直す
- mouth : カウル内のドライバーの口元のカメラ（DJI Osmo Action 4）。AC は口元を再現せず、運転者の目の視点で撮る

使い方: python3 make_videos.py cowl ../runs/<名前> 出力.mp4 [--from 秒] [--to 秒] [--workers 8]
"""
import argparse
import bisect
import csv
import json
import math
import os
import re
import subprocess
import sys
from concurrent.futures import ProcessPoolExecutor
from datetime import datetime

import numpy as np
from PIL import Image, ImageDraw, ImageFont

import common as C

sys.path.insert(0, os.path.join(C.REPO, "hurosiki", "tools"))
W, H, PH = 1920, 1080, 540          # 出力・上段の高さ
HUD_FPS, FPS = 10, 30
FONT_B = "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc"
FONT_R = "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"
BG, PANEL, INK, DIM, GRID = (14, 17, 22), (28, 33, 41), (240, 242, 245), (160, 168, 180), (58, 64, 74)
REAL, SIM = (51, 140, 237), (231, 102, 36)      # 実走（系列 1）・AC（系列 2）。暗い地の色
ON_REAL, ON_SIM = (51, 140, 237, 90), (231, 102, 36, 90)
_fonts = {}


def font(size, bold=True):
    k = (size, bold)
    if k not in _fonts:
        _fonts[k] = ImageFont.truetype(FONT_B if bold else FONT_R, size, index=0)
    return _fonts[k]


def clock(t):
    s = "-" if t < 0 else ""
    t = abs(t)
    return "%s%d:%04.1f" % (s, t // 60, t % 60)


def video_start(d):
    text = open(os.path.join(d, "ffmpeg.log"), errors="replace").read()
    return float(re.search(r"x11grab.*?start: ([\d.]+)", text, re.S).group(1))


class Data:
    """HUD に出す値（τ の 0.1 秒ごと）。"""

    def __init__(self, p, run, t0, t1):
        self.plan = plan = json.load(open(os.path.join(run, "plan.json"), encoding="utf-8"))
        dr = list(csv.DictReader(open(os.path.join(run, "driver.csv"))))
        lg = list(csv.DictReader(open(os.path.join(run, "log.csv"))))
        col = lambda rows, k: np.array([float(r[k]) for r in rows])
        dt, sim0 = col(dr, "t"), float(dr[0]["sim_t"])
        self.wall = (dt, col(dr, "wall"))
        lt = col(lg, "sim_t") - sim0
        log = C.Log(C.media(p, p["log"]))
        tr = np.load(os.path.join(C.BUILD, "track_real.npz"))
        rl = json.load(open(os.path.join(C.BUILD, "real_line.json"), encoding="utf-8"))
        self.line = np.array(rl["xz"])
        L = rl["length"]
        self.t_ref = t_ref = plan["real"]["t_ref"]
        self.tt = tt = np.round(np.arange(t0, t1 + 1e-6, 1 / HUD_FPS), 3)
        rt = t_ref + tt
        self.r_kmh = log.at("kmh", rt)
        self.r_on = np.interp(rt, log.t, (log.inj_ms > 0).astype(float)) > 0.5
        self.r_dist = log.at("dist", rt) - log.at("dist", t_ref)
        self.r_fuel = log.at("fuel", rt) - log.at("fuel", t_ref)
        ok = ~np.isnan(tr["xz"][:, 0])
        self.r_xz = np.stack([np.interp(rt, log.t[ok], tr["xz"][ok, 0]), np.interp(rt, log.t[ok], tr["xz"][ok, 1])], 1)
        self.a_kmh = np.interp(tt, lt, col(lg, "speed_kmh"), left=0)
        self.a_on = np.interp(tt, lt, col(lg, "gas"), left=0) > 0.5
        dist = col(lg, "dist")
        fuel = col(lg, "fuel_ml")
        i0 = int(np.searchsorted(lt, 0))
        self.a_dist = np.interp(tt, lt, dist - dist[i0], left=0)
        self.a_fuel = np.interp(tt, lt, fuel - fuel[i0], left=0)
        self.a_xz = np.stack([np.interp(tt, lt, col(lg, "x")), np.interp(tt, lt, col(lg, "z"))], 1)
        # コントロールラインの通過回数
        real_cross = np.array([log.t[i] - t_ref for i in np.flatnonzero(np.diff(log.lap) > 0) + 1 if log.t[i] > t_ref])
        s_start = plan["real"]["route_line_s"][0]
        st = np.maximum.accumulate(col(dr, "station"))
        marks = [k * L - s_start for k in range(1, 20) if 0 < k * L - s_start < st[-1]]
        ac_cross = np.array([np.interp(m, st, dt) for m in marks])
        self.r_cross = np.searchsorted(real_cross, tt, side="right")
        self.a_cross = np.searchsorted(ac_cross, tt, side="right")
        self.laps = len(real_cross)
        self.end_real = float(log.t[np.flatnonzero(np.diff(log.lap) > 0)[-1] + 1] - t_ref)

    def ac_video_time(self, tau, v0, offset):
        """AC の録画の中の時刻（τ → 実時刻 → 録画の開始からの秒）。"""
        return float(np.interp(tau, *self.wall)) - v0 + offset


class Hud:
    """下段（1920×540）。"""
    SPEED = (560, 36, 840, 440)         # 速度の推移の枠 x, y, w, h
    MAP = (1440, 20, 460, 500)

    def __init__(self, D, title):
        self.D = D
        self.span = 90.0
        xy = np.r_[D.line, D.line[:1]]
        lo, hi = xy.min(0), xy.max(0)
        mx, my, mw, mh = self.MAP
        self.sc = min((mw - 40) / (hi[0] - lo[0]), (mh - 80) / (hi[1] - lo[1]))
        self.org = (lo, mx + (mw - (hi[0] - lo[0]) * self.sc) / 2, my + 50 + (mh - 80 - (hi[1] - lo[1]) * self.sc) / 2)
        self.base = self.static(title, xy)

    def to_map(self, q):
        lo, ox, oy = self.org
        return (ox + (q[0] - lo[0]) * self.sc, oy + (q[1] - lo[1]) * self.sc)

    def static(self, title, xy):
        im = Image.new("RGB", (W, PH), BG)
        d = ImageDraw.Draw(im)
        for box in ((12, 12, 540, 528), (552, 12, 1420, 528), (1432, 12, 1908, 528)):
            d.rounded_rectangle(box, 12, fill=PANEL)
        d.text((28, 22), title, font=font(24), fill=INK)
        x, y, w, h = self.SPEED
        d.text((x, 20), "速度の推移（直近 %d 秒）と全開の区間" % self.span, font=font(20, False), fill=DIM)
        for v in range(0, 41, 10):
            yy = y + h - v / 40 * h
            d.line([(x, yy), (x + w, yy)], fill=GRID, width=1)
            d.text((x + w + 6, yy - 12), "%d" % v, font=font(18, False), fill=DIM)
        d.text((x + w - 80, y + h + 10), "km/h", font=font(18, False), fill=DIM)
        mx, my, mw, mh = self.MAP
        d.text((mx + 16, my + 8), "位置（上から見たコース）", font=font(20, False), fill=DIM)
        d.line([self.to_map(q) for q in xy], fill=GRID, width=5)
        # 凡例（色と名前）
        for k, (c, name) in enumerate(((REAL, "実車"), (SIM, "AC"))):
            yy = my + mh - 40
            xx = mx + 30 + k * 140
            d.ellipse((xx, yy, xx + 18, yy + 18), fill=c)
            d.text((xx + 26, yy - 4), name, font=font(20), fill=INK)
        return im

    def frame(self, k):
        D = self.D
        im = self.base.copy()
        d = ImageDraw.Draw(im, "RGBA")
        tau = D.tt[k]
        # --- 数値 ---
        d.text((28, 62), "走行開始から %s" % clock(tau), font=font(26), fill=INK)
        y = 112
        for row, (c, name, kmh, on, cross) in enumerate(((REAL, "実車", D.r_kmh[k], D.r_on[k], D.r_cross[k]),
                                                        (SIM, "AC", D.a_kmh[k], D.a_on[k], D.a_cross[k]))):
            yy = y + row * 110
            d.rounded_rectangle((28, yy, 524, yy + 98), 10, fill=(20, 24, 30))
            d.rectangle((28, yy, 36, yy + 98), fill=c)
            d.text((50, yy + 8), name, font=font(26), fill=INK)
            # 周回はロガーのコントロールラインの通過で数える（AC が先行していれば、AC の方が先に次の周になる）
            d.text((130, yy + 12), "%d / %d 周" % (cross + 1, D.laps) if cross < D.laps else "ゴール",
                   font=font(22, False), fill=DIM)
            d.text((50, yy + 46), "全開" if on else "惰行", font=font(30), fill=INK if on else DIM)
            if on:
                d.rounded_rectangle((44, yy + 48, 124, yy + 88), 8, outline=c, width=3)
            sp = "%.1f" % kmh
            fw = d.textlength(sp, font=font(64))
            d.text((420 - fw, yy + 10), sp, font=font(64), fill=INK)
            d.text((430, yy + 46), "km/h", font=font(22, False), fill=DIM)
        gap = round(D.a_dist[k] - D.r_dist[k])
        y = 348
        d.text((28, y), "距離", font=font(22, False), fill=DIM)
        d.text((120, y - 6), "実車 %6.0f m　AC %6.0f m" % (D.r_dist[k], D.a_dist[k]), font=font(28), fill=INK)
        d.text((28, y + 44), "AC の差", font=font(22, False), fill=DIM)
        d.text((120, y + 38), "%+d m（%s）" % (gap, "先行" if gap > 0 else "遅れ" if gap < 0 else "同じ"), font=font(28), fill=INK)
        d.text((28, y + 88), "燃料", font=font(22, False), fill=DIM)
        d.text((120, y + 82), "実車 %.2f ml　AC %.2f ml" % (D.r_fuel[k], D.a_fuel[k]), font=font(28), fill=INK)
        d.text((28, y + 132), "同じ時刻にアクセルを同じだけ踏んだときの違い", font=font(18, False), fill=DIM)
        # --- 速度の推移 ---
        x, yb, w, h = self.SPEED
        a = max(0, k - int(self.span * HUD_FPS))
        sl = slice(a, k + 1)
        ts = D.tt[sl]
        xs = x + (ts - (tau - self.span)) / self.span * w
        for on, c in ((D.r_on[sl], ON_REAL), (D.a_on[sl], ON_SIM)):
            band = (yb + h - 22, yb + h - 12) if c is ON_REAL else (yb + h - 10, yb + h)
            runs = np.flatnonzero(np.diff(np.r_[0, on.astype(int), 0]))
            for s0, s1 in zip(runs[::2], runs[1::2]):
                d.rectangle((xs[s0], yb, xs[min(s1, len(xs) - 1)], yb + h), fill=c[:3] + (40,))
                d.rectangle((xs[s0], band[0], xs[min(s1, len(xs) - 1)], band[1]), fill=c[:3] + (255,))
        for v, c in ((D.r_kmh[sl], REAL), (D.a_kmh[sl], SIM)):
            pts = list(zip(xs, yb + h - np.clip(v, 0, 40) / 40 * h))
            if len(pts) > 1:
                d.line(pts, fill=c, width=3)
        # 線の端に名前（直接のラベル）
        for v, c, name in ((D.r_kmh[k], REAL, "実車"), (D.a_kmh[k], SIM, "AC")):
            yy = yb + h - min(max(v, 0), 40) / 40 * h
            d.ellipse((x + w - 6, yy - 6, x + w + 6, yy + 6), fill=c, outline=PANEL, width=2)
        # --- コース図 ---
        for q, c in ((D.r_xz[k], REAL), (D.a_xz[k], SIM)):
            px, py = self.to_map(q)
            d.ellipse((px - 10, py - 10, px + 10, py + 10), fill=c, outline=PANEL, width=3)
        return im.tobytes()


_HUD = None


def _init(args):
    global _HUD
    p, run, t0, t1, title = args
    _HUD = Hud(Data(p, run, t0, t1), title)


def _frame(k):
    return _HUD.frame(k)


def labels(left, right):
    """上段の映像の見出し（透過 PNG）。"""
    im = Image.new("RGBA", (W, PH), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    for x, text, c in ((0, left, REAL), (960, right, SIM)):
        tw = d.textlength(text, font=font(24))
        d.rounded_rectangle((x + 12, 12, x + 40 + tw, 52), 8, fill=(10, 12, 16, 170))
        d.rectangle((x + 12, 12, x + 18, 52), fill=c)
        d.text((x + 28, 15), text, font=font(24), fill=INK)
    return im


def sources(p, view, run, D, t0, offset_ms, tmp):
    """実車の映像と AC の録画の ffmpeg の入力（τ = t0 の所から）と、AC の録画を 960×540 に直すフィルタ。

    戻り値 (実車の入力, AC の入力, AC のフィルタ, 実車の映像の開始 [秒], AC の録画の開始 [秒])。
    """
    vp = p["videos"][view]
    # 実車の映像: 同期の JSON の wall_start が、（連結した）動画の 0 秒
    sync = json.load(open(C.media(p, vp["sync"]), encoding="utf-8"))
    seg = sync["segments"][0]
    ws = datetime.fromisoformat(seg["wall_start"])
    wall0 = ws.hour * 3600 + ws.minute * 60 + ws.second + ws.microsecond / 1e6
    real_ss = D.t_ref + t0 - wall0 + seg["video_start"]
    files = [C.media(p, f) for f in vp["files"]]
    if len(files) > 1:
        lst = os.path.join(tmp, "real_%s.txt" % view)
        open(lst, "w").writelines("file '%s'\n" % f for f in files)
        real_in = ["-f", "concat", "-safe", "0", "-ss", "%.3f" % real_ss, "-i", lst]
    else:
        real_in = ["-ss", "%.3f" % real_ss, "-i", files[0]]
    ac_ss = D.ac_video_time(t0, video_start(run), offset_ms / 1000)
    ac_in = ["-ss", "%.3f" % ac_ss, "-i", os.path.join(run, "raw.mkv")]
    if view == "cowl":
        import cowl_view
        ac_chain = "fps=%d,%s,scale=960:540,setsar=1" % (FPS, cowl_view.v360_filter(1920, 1080, 62))
    else:
        ac_chain = "fps=%d,scale=960:540,setsar=1" % FPS
    return real_in, ac_in, ac_chain, real_ss, ac_ss


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("view", choices=("cowl", "mouth"))
    ap.add_argument("run")
    ap.add_argument("out")
    ap.add_argument("--from", dest="t0", type=float, default=-2.0, help="τ（AC の走行開始からの秒）")
    ap.add_argument("--to", dest="t1", type=float, default=None)
    ap.add_argument("--offset-ms", type=float, default=-40, help="AC の録画のずれ（映像の時刻に足すと記録の時刻）")
    ap.add_argument("--workers", type=int, default=8)
    a = ap.parse_args()
    p = C.load_params()
    vp = p["videos"][a.view]
    run = os.path.abspath(a.run)
    plan = json.load(open(os.path.join(run, "plan.json"), encoding="utf-8"))
    t1 = a.t1 if a.t1 is not None else plan["end_t"]
    D = Data(p, run, a.t0, t1)
    nf = len(D.tt)
    tmp = os.path.splitext(a.out)[0] + "_tmp"
    os.makedirs(tmp, exist_ok=True)
    real_in, ac_in, ac_chain, real_ss, ac_ss = sources(p, a.view, run, D, a.t0, a.offset_ms, tmp)
    lab = os.path.join(tmp, "labels.png")
    labels("実車　%s（2026-10-25 決勝）" % vp["label"],
           "Assetto Corsa（同じ時刻にアクセルを操作）").save(lab)
    ac_f = "[1:v]%s[a]" % ac_chain
    dur = nf / HUD_FPS
    fc = ";".join([
        "[0:v]fps=%d,scale=960:540,setsar=1[r]" % FPS, ac_f,
        "[2:v]fps=%d[h]" % FPS, "[r][a]hstack=inputs=2[top]", "[top][3:v]overlay=0:0[topl]",
        "[topl][h]vstack=inputs=2,format=yuv420p[v]"])
    cmd = ["ffmpeg", "-v", "error", "-y"] + real_in + ac_in + [
        "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", "%dx%d" % (W, PH), "-r", str(HUD_FPS), "-i", "-",
        "-loop", "1", "-i", lab, "-filter_complex", fc, "-map", "[v]", "-map", "0:a?", "-t", "%.3f" % dur,
        "-c:v", "h264_nvenc", "-preset", "p5", "-rc", "vbr", "-cq", "24", "-b:v", "0", "-r", str(FPS), "-g", str(FPS * 2),
        "-c:a", "aac", "-b:a", "128k", "-movflags", "+faststart", a.out]
    print("書き出し: %s（%s、τ %.1f〜%.1f 秒、%d コマ）" % (a.out, a.view, a.t0, t1, nf), flush=True)
    print("  実車の映像 %.2f 秒から、AC の録画 %.2f 秒から" % (real_ss, ac_ss), flush=True)
    title = "2026 全国大会 決勝（もてぎ オーバル）の再現"
    ff = subprocess.Popen(cmd, stdin=subprocess.PIPE)
    # ex.map は全部のコマを一度に頼むので、ffmpeg が遅いと出来上がったコマが溜まってメモリを使い切る。
    # 先に頼むのは BATCH コマまでにし、ffmpeg に渡し終えてから次を頼む
    batch = 32 * a.workers * 2
    with ProcessPoolExecutor(a.workers, initializer=_init, initargs=((p, run, a.t0, t1, title),)) as ex:
        for b0 in range(0, nf, batch):
            for i, b in enumerate(ex.map(_frame, range(b0, min(b0 + batch, nf)), chunksize=32), b0):
                ff.stdin.write(b)
                if i % (HUD_FPS * 120) == 0:
                    print("  %s / %s" % (clock(D.tt[i]), clock(t1)), flush=True)
    ff.stdin.close()
    if ff.wait():
        sys.exit("ffmpeg が失敗しました")
    for f in os.listdir(tmp):
        os.remove(os.path.join(tmp, f))
    os.rmdir(tmp)
    print("書き出しました:", a.out)


if __name__ == "__main__":
    main()
