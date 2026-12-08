#!/usr/bin/env python3
"""AC と実車の、車外と車内の映像を 1 画面に 4 つ並べた動画を作る（Real2Sim の紹介用）。

    ┌──── Assetto Corsa 車外 ────┬──────── 実車 車外 ────────┐
    │  カウル上カメラの位置       │  カウル上カメラ（VSYSTO F9） │
    ├──── Assetto Corsa 車内 ────┼──────── 実車 車内 ────────┤
    │  ドライバーの目の視点       │  ドライバーの口元（DJI）     │
    └────────────────────────────┴────────────────────────────┘

それぞれの映像の左下に、その映像の走行の速度・全開か惰行か・周回を出す。
AC の車外と車内は、同じ時刻表で別々に走らせた 2 回の録画なので（AC は 1 回の走行で 1 つの視点しか撮れない）、
速度と周回はそれぞれの走行の記録から出す。時刻の合わせ方は make_videos.py と同じ。

使い方: python3 make_quad.py ../runs/<車外の走行> ../runs/<車内の走行> 出力.mp4 [--from 秒] [--to 秒] [--workers 8]
"""
import argparse
import json
import os
import subprocess
import sys
from concurrent.futures import ProcessPoolExecutor

from PIL import Image, ImageDraw

import common as C
from make_videos import (DIM, FPS, HUD_FPS, INK, REAL, SIM, Data, clock, font, sources)

W, H = 1920, 1080
PW, PH = 960, 540                    # 1 つの映像
INTRO_S = 10.0                       # 始めに説明を出す長さ [秒]
SHADE = (10, 12, 16, 175)
CENTER_GAP = 150                     # 右の列の見出しと速度を、真ん中の時刻の表示に重ならないよう右へずらす量 [px]


def pill(d, x, y, text, c, size=24):
    """色の帯の付いた見出し。"""
    tw = d.textlength(text, font=font(size))
    d.rounded_rectangle((x, y, x + tw + 30, y + size + 18), 8, fill=SHADE)
    d.rectangle((x, y, x + 6, y + size + 18), fill=c)
    d.text((x + 18, y + 4), text, font=font(size), fill=INK)


class Quad:
    """映像の上に重ねる絵（1920×1080 の RGBA）。"""

    # (左上の x, y, 系列の色, 見出し, 速度などを出す走行の番号: 0 = 車外の AC, 1 = 車内の AC, 2 = 実車)
    PANES = ((0, 0, SIM, "Assetto Corsa　車外（カウル上）", 0),
             (PW, 0, REAL, "実車　車外（カウル上のカメラ）", 2),
             (0, PH, SIM, "Assetto Corsa　車内（ドライバーの目）", 1),
             (PW, PH, REAL, "実車　車内（ドライバーの口元のカメラ）", 2))

    def __init__(self, Dc, Dd, t0):
        self.Dc, self.Dd, self.t0 = Dc, Dd, t0
        self.base = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        d = ImageDraw.Draw(self.base)
        for x, y, c, text, _ in self.PANES:
            pill(d, x + 12 + (CENTER_GAP if x else 0), y + 12, text, c)

    def values(self, src, k):
        """(速度, 全開か, 周回の表示)。"""
        D = self.Dc if src != 1 else self.Dd
        if src == 2:
            kmh, on, cross = D.r_kmh[k], D.r_on[k], D.r_cross[k]
        else:
            kmh, on, cross = D.a_kmh[k], D.a_on[k], D.a_cross[k]
        return kmh, on, ("%d / %d 周" % (cross + 1, D.laps) if cross < D.laps else "ゴール")

    def frame(self, k):
        im = self.base.copy()
        d = ImageDraw.Draw(im, "RGBA")
        tau = self.Dc.tt[k]
        for x, y, c, _, src in self.PANES:
            kmh, on, lap = self.values(src, k)
            bx, by = x + 12 + (CENTER_GAP if x else 0), y + PH - 84
            d.rounded_rectangle((bx, by, bx + 380, by + 72), 10, fill=SHADE)
            d.rectangle((bx, by, bx + 6, by + 72), fill=c)
            sp = "%.1f" % kmh
            fw = d.textlength(sp, font=font(48))
            d.text((bx + 140 - fw, by + 2), sp, font=font(48), fill=INK)
            d.text((bx + 148, by + 30), "km/h", font=font(20, False), fill=DIM)
            d.text((bx + 222, by + 6), "全開" if on else "惰行", font=font(26), fill=INK if on else DIM)
            if on:
                d.rounded_rectangle((bx + 216, by + 8, bx + 280, by + 42), 6, outline=c, width=3)
            d.text((bx + 222, by + 42), lap, font=font(20, False), fill=DIM)
        # 真ん中: 走行開始からの時刻
        text = "走行開始から %s" % clock(tau)
        tw = d.textlength(text, font=font(24))
        d.rounded_rectangle((W / 2 - tw / 2 - 18, H / 2 - 24, W / 2 + tw / 2 + 18, H / 2 + 24), 12, fill=SHADE)
        d.text((W / 2 - tw / 2, H / 2 - 18), text, font=font(24), fill=INK)
        # 始めの説明（最後の 1 秒で消える）
        age = tau - self.t0
        if age < INTRO_S:
            a = min(1.0, INTRO_S - age)
            self.intro(d, a)
        return im.tobytes()

    def intro(self, d, a):
        lines = [(font(40), INK, "Real2Sim：実車の走りを Assetto Corsa で再生する"),
                 (font(26, False), DIM, "Honda エコマイレッジチャレンジ 2026 全国大会 決勝（もてぎ オーバル）"),
                 (font(26, False), INK, "左: Assetto Corsa　　右: 実車"),
                 (font(26, False), INK, "上: 車外（カウル上のカメラ）　　下: 車内（ドライバー）"),
                 (font(22, False), DIM, "実車のロガーの記録と同じ時刻に同じだけアクセルを踏み、実車の走ったラインをたどる")]
        bw, bh = 1240, 300
        x0, y0 = (W - bw) / 2, (H - bh) / 2
        d.rounded_rectangle((x0, y0, x0 + bw, y0 + bh), 16, fill=(10, 12, 16, int(225 * a)))
        y = y0 + 28
        for f, c, text in lines:
            tw = d.textlength(text, font=f)
            d.text(((W - tw) / 2, y), text, font=f, fill=c + (int(255 * a),))
            y += f.size + 26


_Q = None


def _init(args):
    global _Q
    p, runs, t0, t1 = args
    _Q = Quad(Data(p, runs[0], t0, t1), Data(p, runs[1], t0, t1), t0)


def _frame(k):
    return _Q.frame(k)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cowl_run", help="AC を --camera cowl で撮った走行")
    ap.add_argument("driver_run", help="AC を --camera driver で撮った走行")
    ap.add_argument("out")
    ap.add_argument("--from", dest="t0", type=float, default=-2.0, help="τ（AC の走行開始からの秒）")
    ap.add_argument("--to", dest="t1", type=float, default=None)
    ap.add_argument("--offset-ms", type=float, default=-40, help="AC の録画のずれ（映像の時刻に足すと記録の時刻）")
    ap.add_argument("--workers", type=int, default=8)
    a = ap.parse_args()
    p = C.load_params()
    runs = [os.path.abspath(r) for r in (a.cowl_run, a.driver_run)]
    plans = [json.load(open(os.path.join(r, "plan.json"), encoding="utf-8")) for r in runs]
    if plans[0]["real"]["t_ref"] != plans[1]["real"]["t_ref"]:
        sys.exit("2 つの走行の時刻表（t_ref）が違います")
    t1 = a.t1 if a.t1 is not None else min(pl["end_t"] for pl in plans)
    Dc, Dd = Data(p, runs[0], a.t0, t1), Data(p, runs[1], a.t0, t1)
    nf = len(Dc.tt)
    tmp = os.path.splitext(a.out)[0] + "_tmp"
    os.makedirs(tmp, exist_ok=True)
    rc_in, ac_in, ac_chain, rc_ss, ac_ss = sources(p, "cowl", runs[0], Dc, a.t0, a.offset_ms, tmp)
    rd_in, ad_in, ad_chain, rd_ss, ad_ss = sources(p, "mouth", runs[1], Dd, a.t0, a.offset_ms, tmp)
    real_f = "fps=%d,scale=%d:%d,setsar=1" % (FPS, PW, PH)
    # 入力: 0 実車の車外, 1 AC の車外, 2 実車の車内, 3 AC の車内, 4 重ねる絵
    fc = ";".join([
        "[1:v]%s[acw]" % ac_chain, "[0:v]%s[rcw]" % real_f, "[3:v]%s[adr]" % ad_chain, "[2:v]%s[rdr]" % real_f,
        "[acw][rcw][adr][rdr]xstack=inputs=4:layout=0_0|w0_0|0_h0|w0_h0[q]",
        "[4:v]fps=%d[o]" % FPS, "[q][o]overlay=0:0,format=yuv420p[v]"])
    dur = nf / HUD_FPS
    cmd = ["ffmpeg", "-v", "error", "-y"] + rc_in + ac_in + rd_in + ad_in + [
        "-f", "rawvideo", "-pix_fmt", "rgba", "-s", "%dx%d" % (W, H), "-r", str(HUD_FPS), "-i", "-",
        "-filter_complex", fc, "-map", "[v]", "-map", "2:a?", "-t", "%.3f" % dur,
        "-c:v", "h264_nvenc", "-preset", "p5", "-rc", "vbr", "-cq", "23", "-b:v", "0", "-r", str(FPS), "-g", str(FPS * 2),
        "-c:a", "aac", "-b:a", "160k", "-movflags", "+faststart", a.out]
    print("書き出し: %s（τ %.1f〜%.1f 秒、%d コマ）" % (a.out, a.t0, t1, nf), flush=True)
    print("  実車 車外 %.2f 秒・車内 %.2f 秒から、AC 車外 %.2f 秒・車内 %.2f 秒から" % (rc_ss, rd_ss, ac_ss, ad_ss), flush=True)
    ff = subprocess.Popen(cmd, stdin=subprocess.PIPE)
    # 出来上がったコマが溜まらないよう、先に頼むのは batch コマまで（make_videos.py と同じ）
    batch = 32 * a.workers * 2
    with ProcessPoolExecutor(a.workers, initializer=_init, initargs=((p, runs, a.t0, t1),)) as ex:
        for b0 in range(0, nf, batch):
            for i, b in enumerate(ex.map(_frame, range(b0, min(b0 + batch, nf)), chunksize=32), b0):
                ff.stdin.write(b)
                if i % (HUD_FPS * 120) == 0:
                    print("  %s / %s" % (clock(Dc.tt[i]), clock(t1)), flush=True)
    ff.stdin.close()
    if ff.wait():
        sys.exit("ffmpeg が失敗しました")
    for f in os.listdir(tmp):
        os.remove(os.path.join(tmp, f))
    os.rmdir(tmp)
    print("書き出しました:", a.out)


if __name__ == "__main__":
    main()
