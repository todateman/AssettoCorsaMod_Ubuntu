# -*- coding: utf-8 -*-
"""制限時間のあるコースで、経過時間・残り時間・ゴールの見込みを計算するロジック。

  - 計時は発進（アクセルを踏んで動き出したとき）から、規定の走行距離に達する（ゴールを通過する）まで
  - 距離は AC の周回位置の変化から求める（蛇行しても周回と合う）
  - ゴールの見込みは、直近 1 周ぶん（1 周未満なら発進から）の平均速度で残りを走るとした時刻
  - ピットへ戻るなどで位置が飛んだら計時を止める。次の発進で最初から計り直す

AC 内蔵の Python 3.3 と机上の検査の両方から使うので、標準ライブラリにも依存しない書き方にしている。
"""

READY = "READY"          # 発進待ち
RUN = "RUN"              # 計時中
FINISHED = "FINISHED"    # ゴールした
ABORTED = "ABORTED"      # 途中で位置が飛んだ（ピットへ戻った、セッションのやり直しなど）

START_KMH = 0.5          # これより速く、アクセルを踏んでいれば発進とみなす
JUMP_M = 30.0            # 1 フレームでこれ以上位置が動いたら、飛んだとみなす
SAMPLE_M = 20.0          # 平均速度を求めるための記録の間隔
MIN_PREDICT_M = 400.0    # これより短い距離では、見込みを出さない（加速と惰行の偏りが大きい）


def clock(sec, tenths=False):
    """秒を m:ss（または m:ss.t）にする。"""
    sign = "-" if sec < 0 else ""
    sec = abs(sec)
    if tenths:
        t = int(sec * 10 + 1e-6)
        return "%s%d:%02d.%d" % (sign, t // 600, t // 10 % 60, t % 10)
    s = int(sec + 1e-6)
    return "%s%d:%02d" % (sign, s // 60, s % 60)


class RaceTimer(object):
    def __init__(self, strategy):
        self.limit = strategy["time_limit_s"]
        self.lap_m = strategy["lap_m"]
        self.laps = strategy["laps"]
        self.start_m = strategy["start_m"]
        self.goal_m = strategy.get("goal_m", self.start_m)
        self.race_m = self.laps * self.lap_m - (self.start_m - self.goal_m) % self.lap_m
        self.clear()

    def clear(self):
        self.state = READY
        self.elapsed = 0.0
        self.progress = 0.0      # スタートラインからの距離 [m]
        self.first = 0.0         # 発進した位置（スタートラインからの距離。手前なら負）
        self.prev = None         # 直前に採用した周回位置（0〜1）
        self.moved = 0.0         # prev を採用してから車が動いた距離 [m]
        self.rearmed = False     # ゴール・中断のあと、次の発進で計り直してよいか
        self.samples = []        # [(距離, 時刻)]

    def update(self, dt, spline, kmh, gas_on, moved_m):
        """1 フレーム進める。moved_m は車の実座標が動いた距離 [m]。

        計り直しが必要な発進なら True を返す（呼び出し側は燃料などもリセットし、もう一度呼ぶ）。
        """
        jumped = moved_m >= JUMP_M
        step = self._step(spline, moved_m, jumped)
        launching = gas_on and kmh > START_KMH and not jumped

        if self.state == READY:
            if launching:
                self._start(spline)
            return False
        if self.state == RUN:
            if jumped:
                self.state = ABORTED
                self.rearmed = True
            else:
                self._advance(dt, step)
            return False
        # ゴール後・中断後は結果を表示したままにし、停車（またはピットへ戻った）あとの発進で計り直す
        if jumped or kmh < START_KMH:
            self.rearmed = True
        return self.rearmed and launching

    def _step(self, spline, moved_m, jumped):
        """周回位置の変化 [m]。車の動きと合わない変化（並行する反対車線の位置を拾った等）は捨てる。"""
        if self.prev is None or jumped:
            self.prev = spline
            self.moved = 0.0
            return 0.0
        self.moved += moved_m
        d = spline - self.prev
        d -= 1.0 if d > 0.5 else (-1.0 if d < -0.5 else 0.0)
        step = d * self.lap_m
        if abs(step) > self.moved * 1.5 + 5.0:
            return 0.0      # prev は更新しない。正しい位置に戻れば、その間の分もまとめて進む
        self.prev = spline
        self.moved = 0.0
        return step

    def _start(self, spline):
        self.state = RUN
        self.rearmed = False
        # スタートラインまでの距離（手前から発進したら負）
        d = (spline * self.lap_m - self.start_m) % self.lap_m
        self.progress = d - self.lap_m if d > self.lap_m / 2 else d
        self.first = self.progress
        self.elapsed = 0.0
        self.samples = [(self.progress, 0.0)]

    def _advance(self, dt, step):
        before = self.progress
        self.progress += step
        self.elapsed += dt
        if self.progress >= self.race_m:
            # ゴールラインを越えた瞬間の時刻に直す
            over = (self.progress - self.race_m) / (self.progress - before) if self.progress > before else 0.0
            self.elapsed -= dt * over
            self.progress = self.race_m
            self.state = FINISHED
        elif self.progress - self.samples[-1][0] >= SAMPLE_M:
            self.samples.append((self.progress, self.elapsed))
            keep = int(self.lap_m / SAMPLE_M) + 2
            if len(self.samples) > keep:
                del self.samples[0]

    # --- 表示用の値 ---
    def left(self):
        """残り時間 [s]（負なら超過）。"""
        return self.limit - self.elapsed

    def lap(self):
        """走行中の周（1〜）。ゴールラインを通過するたびに増える。"""
        n = int((self.progress + (self.start_m - self.goal_m) % self.lap_m) / self.lap_m) + 1
        return max(1, min(n, self.laps))

    def average(self):
        """発進からの平均速度 [km/h]。"""
        if self.state == READY or self.elapsed < 1.0:
            return None
        return (self.progress - self.first) / self.elapsed * 3.6

    def need(self):
        """残り時間を使い切るのに必要な平均速度 [km/h]。"""
        if self.state != RUN or self.left() <= 0.0:
            return None
        return (self.race_m - self.progress) / self.left() * 3.6

    def finish(self):
        """ゴールの見込み [s]。ゴール後は実際のタイム。"""
        if self.state == FINISHED:
            return self.elapsed
        if self.state != RUN or self.progress - self.first < MIN_PREDICT_M:
            return None
        d0, t0 = self.samples[0]
        if self.elapsed - t0 < 1.0 or self.progress - d0 < 1.0:
            return None
        return self.elapsed + (self.race_m - self.progress) * (self.elapsed - t0) / (self.progress - d0)

    def margin(self):
        """ゴールの見込みと制限時間の差 [s]（正なら間に合う）。"""
        f = self.finish()
        return None if f is None else self.limit - f

    def rows(self):
        """表示する 4 行の文字列。"""
        head = {READY: "READY", RUN: clock(self.elapsed, True), FINISHED: clock(self.elapsed, True),
                ABORTED: clock(self.elapsed, True)}[self.state]
        left = self.left()
        if self.state == FINISHED:
            second = "GOAL   " + ("IN TIME" if left >= 0 else "OVER TIME")
        elif self.state == ABORTED:
            second = "STOPPED"
        else:
            second = ("LEFT %s" % clock(left) if left >= 0 else "OVER %s" % clock(-left)) + "   LAP %d/%d" % (self.lap(), self.laps)
        fin, need, avg = self.finish(), self.need(), self.average()
        third = "Finish --" if fin is None else "Finish %s  (%+d s)" % (clock(fin), int(round(self.limit - fin)))
        fourth = "Need %s  Avg %s km/h" % ("%.1f" % need if need is not None and need < 200 else "--", "%.1f" % avg if avg is not None else "--")
        return [head + " / " + clock(self.limit, True), second, third, fourth]
