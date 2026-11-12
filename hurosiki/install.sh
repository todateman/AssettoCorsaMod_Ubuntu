#!/bin/bash
# HUROSIKI 車両MOD（emc_hurosiki）と走行ロガーアプリ（emc_logger）を Assetto Corsa に配置する。
#
# 使い方:
#   ./install.sh            ビルド済みの build/emc_hurosiki を配置
#   ./install.sh --build    params.json から再ビルドしてから配置
#   ./install.sh --remove   配置したものを削除
#
# 既存の車両・コースには手を加えない。サウンドとドライバーアニメーションは
# 導入済みの Kunos 車両（abarth500）からローカルで複製する（リポジトリには含めない）。
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
AC_DIR="${AC_DIR:-$HOME/.local/share/Steam/steamapps/common/assettocorsa}"
AC_DOCS="${AC_DOCS:-$HOME/.local/share/Steam/steamapps/compatdata/244210/pfx/drive_c/users/steamuser/Documents/Assetto Corsa}"
CAR_ID="emc_hurosiki"
SOUND_DONOR="abarth500"

CAR_DST="$AC_DIR/content/cars/$CAR_ID"
APP_DST="$AC_DIR/apps/python/emc_logger"

if [ ! -d "$AC_DIR/content/cars" ]; then
    echo "Assetto Corsa が見つかりません: $AC_DIR （環境変数 AC_DIR で指定できます）" >&2
    exit 1
fi

if [ "${1:-}" = "--remove" ]; then
    rm -rf "$CAR_DST"
    # 走行ログ（logs/）は残す
    rm -f "$APP_DST/emc_logger.py"
    echo "削除しました: $CAR_DST, $APP_DST/emc_logger.py"
    exit 0
fi

if [ "${1:-}" = "--build" ] || [ ! -d "$HERE/build/$CAR_ID" ]; then
    python3 "$HERE/tools/build_car.py"
fi

# --- 車両本体 ---
rm -rf "$CAR_DST"
cp -r "$HERE/build/$CAR_ID" "$CAR_DST"

# --- サウンド: 既存車両のバンクを車両名に合わせて複製し、イベント名を書き換えた GUIDs.txt を作る ---
DONOR_DIR="$AC_DIR/content/cars/$SOUND_DONOR"
if [ -f "$DONOR_DIR/sfx/$SOUND_DONOR.bank" ]; then
    mkdir -p "$CAR_DST/sfx"
    cp "$DONOR_DIR/sfx/$SOUND_DONOR.bank" "$CAR_DST/sfx/$CAR_ID.bank"
    GUIDS="$(tr -d '\r' < "$AC_DIR/content/sfx/GUIDs.txt")"
    {
        grep -E "bank:/common$|bank:/$SOUND_DONOR$| bus:/| vca:/" <<< "$GUIDS" || true
        grep -E "event:/cars/$SOUND_DONOR/" <<< "$GUIDS" \
            | sed "s#event:/cars/$SOUND_DONOR/#event:/cars/$CAR_ID/#"
    } > "$CAR_DST/sfx/GUIDs.txt"
else
    echo "警告: サウンド流用元 $SOUND_DONOR が見つからないため、エンジン音は鳴りません" >&2
fi

# --- ドライバーの姿勢・ステアリングアニメーション（読み込みエラー回避用。ドライバー自体は非表示）---
if [ -f "$DONOR_DIR/animations/steer.ksanim" ]; then
    mkdir -p "$CAR_DST/animations"
    cp "$DONOR_DIR/animations/steer.ksanim" "$CAR_DST/animations/"
fi
# 姿勢ファイルは骨格の基準位置を地面下に書き換えて、ドライバーが外から見えないようにする
if [ -f "$DONOR_DIR/driver_base_pos.knh" ]; then
    python3 "$HERE/tools/hide_driver.py" "$DONOR_DIR/driver_base_pos.knh" "$CAR_DST/driver_base_pos.knh"
fi

# --- 走行ロガーアプリ ---
mkdir -p "$APP_DST"
cp "$HERE/ac_app/emc_logger/emc_logger.py" "$APP_DST/"

# アプリを有効化（python.ini に項目がなければ追記する）
PY_INI="$AC_DOCS/cfg/python.ini"
if [ -f "$PY_INI" ] && ! grep -q '^\[EMC_LOGGER\]' "$PY_INI"; then
    printf '\r\n[EMC_LOGGER]\r\nACTIVE=1\r\n' >> "$PY_INI"
    echo "python.ini に EMC_LOGGER を追加しました"
fi

echo "配置しました:"
echo "  車両   : $CAR_DST"
echo "  アプリ : $APP_DST"
echo "Content Manager で車両「HUROSIKI」、コース「Tochigi Oval」を選んで走行してください。"
echo "走行ログは $APP_DST/logs/ に保存されます。"
