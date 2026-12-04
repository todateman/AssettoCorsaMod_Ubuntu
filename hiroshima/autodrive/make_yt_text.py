"""make_emc_videos.py で作った動画の、YouTube 用のタイトルと説明文（チャプターつき）とタグを作る。

使い方: make_yt_text.py runs/<名前> <動画フォルダ> <出力フォルダ>
  出力: <file>_full.txt / <file>_digest.txt（説明文）、<file>_full.title / <file>_digest.title、<file>.tags
"""
import json
import os
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import render_emc as R  # noqa: E402

run, vdir, out = sys.argv[1:4]
D = R.Data(run)
r, s = D.res, D.strat
track = D.plan["track"]
cfg = {
    "emc_suzuka_east": dict(
        name="EMC鈴鹿サーキット東コース", short="鈴鹿 東コース", file="suzuka_east",
        lead="Honda エコマイレッジチャレンジ鈴鹿大会の東コース（8 周）",
        start="スタートはピットレーンの中（大会と同じ）。ピットレーンを走って第 1 コーナーの入口で本コースに合流します。",
        line="縁石と緑の帯を踏まず、「距離 ＋ 旋回の抵抗」が最小になるように計算した走行ライン（1 周 2,189 m）",
        laps_note="1 周目はピットレーンから遅い速度で合流しますが、2 周目からはホームストレートの下りで加速したまま第 1・第 2 コーナーに入ります（最高 57.6 → 69.8 km/h）。S 字での始動も 2 回 → 1 回に変わります。",
        uncertain="スタート位置は車載映像と走行戦略書からの推定で、±30 m 程度の誤差があり得ます。",
        src=["コース: rt_suzuka（Reboot Team）の東コースに、スタート・ゴール・走行ラインを追加（MOD のファイルは変更していません）",
             "2026 年 Honda エコ マイレッジ チャレンジ 第 39 回 鈴鹿大会 大会規則書（周回数・距離・規定時間）"],
        tags="Assetto Corsa,エコマイレッジチャレンジ,鈴鹿サーキット,東コース,エコラン,自動運転,HUROSIKI"),
    "emc_motegi_west": dict(
        name="EMCもてぎ西コース・逆走", short="もてぎ 西コース・逆走", file="motegi_west_reverse",
        lead="Honda エコマイレッジチャレンジもてぎ大会の西コース・逆走（反時計回り、10 周）",
        start="スタートはコントロールラインの 130 m 先（推定）。",
        line="縁石を踏まず、「距離 ＋ 旋回の抵抗」が最小になるように計算した走行ライン（1 周 1,452 m）",
        laps_note="南端の手前で加速を始める位置が、周ごとに頂上の区間の手前・中と入れ替わるため、1 周の時間が 195.5 秒と 207.9 秒で交互になります。",
        uncertain="スタート位置は車載映像と規則書のコース図からの推定で、±15 m 程度の誤差があり得ます。",
        src=["コース: Tochigi Racing Ring v1.2（Mitja Bonca, URD）の西コースを逆回りにして使用（MOD のファイルは変更していません）",
             "2026 年 Honda エコ マイレッジ チャレンジ もてぎ大会 大会規則書（周回数・周長・規定時間）"],
        tags="Assetto Corsa,エコマイレッジチャレンジ,モビリティリゾートもてぎ,西コース,エコラン,自動運転,HUROSIKI"),
}[track]


def ts(sec):
    sec = int(round(sec))
    return "%d:%02d:%02d" % (sec // 3600, sec // 60 % 60, sec % 60) if sec >= 3600 else "%d:%02d" % (sec // 60, sec % 60)


kml = D.race_m / 1000 / (r["fuel_ml"] / 1000)
crest = "、".join("%s %d km/h" % (R.label(c), c["target_kmh"]) for c in D.crests)
common_top = [
    "Assetto Corsa（AC）で、%sを、燃費の良い走行ラインと走行支援（EMC Logger）の合図どおりに自動運転で走らせた記録です。" % cfg["lead"],
    "",
    "■ 結果（AC での自動運転、車両 HUROSIKI Motegi 2026）",
    "・%d 周 %s m：%s（規定時間 %s、余裕 %.0f 秒）" % (D.laps, format(int(round(D.race_m)), ","), R.clock(r["time"]), R.clock(D.limit), D.limit - r["time"]),
    "・燃料 %.2f ml（%.0f km/L）・始動 %d 回" % (r["fuel_ml"], kml, r["starts"]),
    "・合図：%d km/h まで落ちたら加速、%d km/h で停止。頂上：%s で越える" % (s["on_kmh"], s["off_kmh"], crest),
    "・" + cfg["start"],
    "",
    "■ 画面の見方",
    "・左上：走行支援の合図（加速 ／ 惰行 ／ 頂上まで惰行 ／ 下りでは加速しない）と、次の区間の予告",
    "・上の中央：経過時間と規定時間、周回　・右上：ゴールの見込み（ここまでの平均速度で走ったとき）",
    "・左下：速度・回転・燃料・km/L・始動回数",
    "・下の中央：速度の推移（白＝惰行、緑＝加速）と合図の速度（緑＝加速、赤＝停止、橙＝頂上の手前の止める速度）、青い帯＝加速しない下り、灰色＝前方の標高",
    "・右下：コース図　・画面の左：AC 内のアプリ EMC Logger の表示　・半透明の枠：カウルの開口部（近似）",
    "",
]
common_bottom = [
    "",
    "■ 条件と注意",
    "・走行ライン：" + cfg["line"],
    "・車両 MOD：HUROSIKI（Motegi 2026）。AC には始動の遅れと失敗がなく、燃費は実車より良く出ます",
    "・" + cfg["uncertain"],
    "・他車なし・無風。大会の公式な記録ではありません",
    "",
    "■ 出典",
] + ["・" + x for x in cfg["src"]] + [
    "・作り方（コース・走行ライン・自動運転・動画）：https://github.com/todateman/AssettoCorsaMod_Ubuntu",
]

# 全編のチャプター: 周の始まり（映像の時刻 = 発進からの時刻 + 3 秒）
laps_t = [0.0]
for k in range(1, D.laps):
    u = D.u0 + k
    laps_t.append(float(np.interp(u, D.u, D.t)) + 3)
full_ch = ["■ チャプター", "0:00 発進（1 周目）"] + ["%s %d 周目" % (ts(t), i + 1) for i, t in enumerate(laps_t) if i > 0]
full_ch.append("%s ゴール・結果" % ts(r["time"] + 3 - 20))
# 短縮版のチャプター: カード 2 秒 ＋ 場面
cuts = json.load(open(os.path.join(vdir, cfg["file"] + "_cuts.json")))["cuts"]
dig_ch, t = ["■ チャプター"], 0.0
for t0, t1, lab in cuts:
    dig_ch.append("%s %s" % (ts(t), lab))
    t += 2 + (t1 - t0)
dig_ch.append("%s 結果と出典" % ts(t))
os.makedirs(out, exist_ok=True)
for kind, title, ch in (("full", "AssettoCorsaで%s・AIで運転（%d 周 全編・走行支援の表示つき）" % (cfg["name"], D.laps), full_ch),
                        ("digest", "AssettoCorsaで%s・AIで運転（短縮版・走行支援の表示つき）" % cfg["name"], dig_ch)):
    body = common_top + ch + ["", "■ 周による違い", "・" + cfg["laps_note"]] + common_bottom
    if kind == "digest":
        body = body[:1] + ["全 %d 周の動画から、発進から 1 周目・2 周目のまるごと 1 周・最後の頂上からゴールを抜き出した短縮版です。" % D.laps] + body[1:]
    open(os.path.join(out, "%s_%s.txt" % (cfg["file"], kind)), "w", encoding="utf-8").write("\n".join(body) + "\n")
    open(os.path.join(out, "%s_%s.title" % (cfg["file"], kind)), "w", encoding="utf-8").write(title)
    open(os.path.join(out, "%s.tags" % cfg["file"]), "w", encoding="utf-8").write(cfg["tags"])
    print(title, len(title))
