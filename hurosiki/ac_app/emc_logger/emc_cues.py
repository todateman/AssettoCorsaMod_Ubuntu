# -*- coding: utf-8 -*-
"""走行支援の合図（加速・停止）を決めるロジック。

走行戦略書（suzuka_strategy_2027.md）のロガーの合図と同じ考え方:
  - 加速の合図は速度だけ: on_kmh まで落ちたら加速
  - 頂上の手前の登り（頂上ゾーン）で加速中は、位置ごとの「止める速度」に達したら停止。
    止めたあとは頂上まで惰行し、restart_kmh を割るまで加速の合図を出さない
  - 下り（惰行ゾーン）では加速しない。restart_kmh を割ったときだけ加速
  - 折り返し（turns。設定のあるコースだけ）の中では加速しない。restart_kmh を割ったときだけ加速。
    手前の区間で、折り返しを出るまで on_kmh を保てる速度（表）を下回っていたら、先に加速しておく
  - それ以外で加速中は off_kmh で停止

AC 内蔵の Python 3.3 と机上の計算（tools/make_strategy.py）の両方から使うので、
標準ライブラリにも依存しない書き方にしている。
"""

ACCEL = "ACCEL"              # 加速!（始動して全開）
STOP = "STOP"                # 停止!（アクセルを離す）
BRAKE = "BRAKE"              # 減速!（速度上限を超えている）
CUT_AT = "CUT_AT"            # 頂上ゾーンで加速中: この速度で停止
STOP_AT = "STOP_AT"          # 加速中: この速度で停止
COAST_CREST = "COAST_CREST"  # 頂上まで惰行
COAST = "COAST"              # 惰行
COAST_TURN = "COAST_TURN"    # 折り返しの中は惰行（加速しない）

LAUNCH_MARGIN_KMH = 3.0      # 下りでの発進: restart_kmh + この値まで加速したら止める


def in_range(a, b, x):
    """周回内の区間 [a, b) に x が入っているか（b < a なら周回をまたぐ区間）。"""
    if a <= b:
        return a <= x < b
    return x >= a or x < b


def table_value(table, pos):
    """[[位置m, 速度km/h], ...] の表を位置で線形補間する（範囲外は端の値）。"""
    if pos <= table[0][0]:
        return table[0][1]
    if pos >= table[-1][0]:
        return table[-1][1]
    for i in range(1, len(table)):
        if pos <= table[i][0]:
            x0, y0 = table[i - 1]
            x1, y1 = table[i]
            return y0 + (y1 - y0) * (pos - x0) / (x1 - x0)
    return table[-1][1]


class CueEngine(object):
    def __init__(self, strategy):
        self.s = strategy
        self.lap_m = strategy["lap_m"]
        self.on_kmh = strategy["on_kmh"]
        self.off_kmh = strategy["off_kmh"]
        self.restart_kmh = strategy["restart_kmh"]
        self.cut_lag_s = strategy["cut_lag_s"]
        self.speed_cap = strategy.get("speed_cap_kmh")
        self.crests = strategy["crests"]
        self.turns = strategy.get("turns", [])
        self.cut_latched = None      # 止め時の合図を出した頂上の名前
        self.crest_speeds = {}       # 頂上を越えたときの速度 {名前: km/h}
        self.prev_pos = None

    def _crest_zone(self, pos):
        for crest in self.crests:
            if in_range(crest["zone_start_m"], crest["crest_m"], pos):
                return crest
        return None

    def _coasting_zone(self, pos):
        for crest in self.crests:
            if in_range(crest["crest_m"], crest["coast_end_m"], pos):
                return True
        return False

    def _turn(self, pos):
        """折り返し（加速しない区間）の中なら、その設定。"""
        for turn in self.turns:
            if in_range(turn["start_m"], turn["end_m"], pos):
                return turn
        return None

    def _needs_speed_for_turn(self, pos, kmh):
        """折り返しの手前で、出口まで惰行するのに速度が足りないか。"""
        for turn in self.turns:
            if in_range(turn["approach_m"], turn["start_m"], pos):
                return kmh <= table_value(turn["table"], pos)
        return False

    def _off_kmh(self, pos):
        """加速を止める速度。折り返しの手前では、進入が速くなりすぎないように下げる。"""
        for turn in self.turns:
            if in_range(turn["slow_m"], turn["start_m"], pos):
                return min(self.off_kmh, turn["off_kmh"])
        return self.off_kmh

    def update(self, pos, kmh, gas_on):
        """現在位置 [m]・速度 [km/h]・アクセル状態から合図を返す: (種別, 数値 or None)。"""
        pos = pos % self.lap_m
        # 頂上の通過速度を記録する
        if self.prev_pos is not None:
            for crest in self.crests:
                if self.prev_pos < crest["crest_m"] <= pos:
                    self.crest_speeds[crest["name"]] = kmh
        self.prev_pos = pos

        zone = self._crest_zone(pos)
        if self.cut_latched and (zone is None or zone["name"] != self.cut_latched):
            self.cut_latched = None  # 頂上を越えた（またはゾーンを出た）

        coasting = self._coasting_zone(pos)
        if self.speed_cap and coasting and kmh > self.speed_cap:
            return (BRAKE, self.speed_cap)

        in_turn = self._turn(pos) is not None
        if gas_on:
            if coasting or in_turn:
                # 下りと折り返しでは加速しない。止まりそうなとき（発進を含む）だけ少し回す
                limit = self.restart_kmh + LAUNCH_MARGIN_KMH
                return (STOP, None) if kmh >= limit else (STOP_AT, limit)
            if zone is not None:
                # 止まるまでの遅れのあいだに進む先の位置で、止める速度の表を引く
                ahead = pos + kmh / 3.6 * self.cut_lag_s
                cut = table_value(zone["table"], min(ahead, zone["crest_m"]))
                if kmh >= cut or self.cut_latched == zone["name"]:
                    self.cut_latched = zone["name"]
                    return (STOP, None)
                return (CUT_AT, cut)
            off = self._off_kmh(pos)
            return (STOP, None) if kmh >= off else (STOP_AT, off)

        if kmh < self.restart_kmh:
            return (ACCEL, None)
        if zone is not None and self.cut_latched == zone["name"]:
            return (COAST_CREST, None)
        if coasting:
            return (COAST, None)
        if in_turn:
            return (COAST_TURN, None)
        if kmh <= self.on_kmh or self._needs_speed_for_turn(pos, kmh):
            return (ACCEL, None)
        return (COAST, None)
