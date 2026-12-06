#!/bin/bash
# HUROSIKI 車両MOD（emc_hurosiki ほか走行抵抗違い）と走行支援アプリ（emc_logger）を Assetto Corsa に配置する。
#
# 使い方:
#   ./install.sh            ビルド済みの build/ を配置
#   ./install.sh --build    params.json から再ビルドしてから配置
#   ./install.sh --remove   配置したものを削除
#
# 既存の車両・コースには手を加えない。サウンドとドライバーアニメーションは
# 導入済みの Kunos 車両（abarth500）からローカルで複製する（リポジトリには含めない）。
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
AC_DIR="${AC_DIR:-$HOME/.local/share/Steam/steamapps/common/assettocorsa}"
AC_DOCS="${AC_DOCS:-$HOME/.local/share/Steam/steamapps/compatdata/244210/pfx/drive_c/users/steamuser/Documents/Assetto Corsa}"
CAR_BASE="emc_hurosiki"      # 車両フォルダ名の先頭（走行抵抗違いのバリエーションが複数ある）
SOUND_DONOR="abarth500"

CARS_DST="$AC_DIR/content/cars"
APP_DST="$AC_DIR/apps/python/emc_logger"

if [ ! -d "$CARS_DST" ]; then
    echo "Assetto Corsa が見つかりません: $AC_DIR （環境変数 AC_DIR で指定できます）" >&2
    exit 1
fi

if [ "${1:-}" = "--remove" ]; then
    rm -rf "$CARS_DST/$CAR_BASE" "$CARS_DST/${CAR_BASE}"_*
    # 走行ログ（logs/）は残す
    rm -rf "$APP_DST/emc_logger.py" "$APP_DST/emc_cues.py" "$APP_DST/emc_timer.py" "$APP_DST/strategies"
    echo "削除しました: $CARS_DST/${CAR_BASE}*, $APP_DST のアプリ本体"
    exit 0
fi

if [ "${1:-}" = "--build" ] || [ ! -d "$HERE/build/$CAR_BASE" ]; then
    python3 "$HERE/tools/build_car.py"
fi
# 走行支援の設定は毎回作り直す（数秒で終わる。params.json にコースを足したときや、
# コースの MOD を後から入れたときに、古い設定のまま配置されるのを防ぐ）
AC_DIR="$AC_DIR" python3 "$HERE/tools/make_strategy.py" > /dev/null

DONOR_DIR="$CARS_DST/$SOUND_DONOR"
GUIDS="$(tr -d '\r' < "$AC_DIR/content/sfx/GUIDs.txt")"

# 以前のバリエーションが残らないよう、いったん消してから配置する
rm -rf "$CARS_DST/$CAR_BASE" "$CARS_DST/${CAR_BASE}"_*

for SRC in "$HERE/build/$CAR_BASE" "$HERE/build/${CAR_BASE}"_*; do
    [ -d "$SRC/data" ] || continue
    CAR_ID="$(basename "$SRC")"
    CAR_DST="$CARS_DST/$CAR_ID"

    # --- 車両本体 ---
    cp -r "$SRC" "$CAR_DST"

    # --- サウンド: 既存車両のバンクを車両名に合わせて複製し、イベント名を書き換えた GUIDs.txt を作る ---
    if [ -f "$DONOR_DIR/sfx/$SOUND_DONOR.bank" ]; then
        mkdir -p "$CAR_DST/sfx"
        cp "$DONOR_DIR/sfx/$SOUND_DONOR.bank" "$CAR_DST/sfx/$CAR_ID.bank"
        {
            grep -E "bank:/common$|bank:/$SOUND_DONOR$| bus:/| vca:/" <<< "$GUIDS" || true
            grep -E "event:/cars/$SOUND_DONOR/" <<< "$GUIDS" \
                | sed "s#event:/cars/$SOUND_DONOR/#event:/cars/$CAR_ID/#"
        } > "$CAR_DST/sfx/GUIDs.txt"
    else
        echo "警告: サウンド流用元 $SOUND_DONOR が見つからないため、エンジン音は鳴りません" >&2
    fi

    # --- ドライバーを隠す ---
    # 姿勢ファイルとステアリングアニメーションの両方で、骨格の基準位置を地面下に書き換える
    # （アニメーションが毎フレーム姿勢を上書きするので、片方だけでは隠れない）
    if [ -f "$DONOR_DIR/animations/steer.ksanim" ]; then
        mkdir -p "$CAR_DST/animations"
        python3 "$HERE/tools/hide_driver.py" "$DONOR_DIR/animations/steer.ksanim" "$CAR_DST/animations/steer.ksanim"
    fi
    if [ -f "$DONOR_DIR/driver_base_pos.knh" ]; then
        python3 "$HERE/tools/hide_driver.py" "$DONOR_DIR/driver_base_pos.knh" "$CAR_DST/driver_base_pos.knh"
    fi
    echo "  車両   : $CAR_DST"
done

# --- 走行支援・ロガーアプリ ---
mkdir -p "$APP_DST/strategies"
cp "$HERE/ac_app/emc_logger/emc_logger.py" "$HERE/ac_app/emc_logger/emc_cues.py" "$HERE/ac_app/emc_logger/emc_timer.py" "$APP_DST/"
if compgen -G "$HERE/build/strategies/*.json" > /dev/null; then
    rm -f "$APP_DST/strategies/"*.json
    cp "$HERE/build/strategies/"*.json "$APP_DST/strategies/"
fi

# アプリを有効化（python.ini に項目がなければ追記する）
PY_INI="$AC_DOCS/cfg/python.ini"
if [ -f "$PY_INI" ] && ! grep -q '^\[EMC_LOGGER\]' "$PY_INI"; then
    printf '\r\n[EMC_LOGGER]\r\nACTIVE=1\r\n' >> "$PY_INI"
    echo "python.ini に EMC_LOGGER を追加しました"
fi

# 保存済みセットアップの燃料を補正する（この車の燃料の単位は ml。以前の版の 0 や 1 が残っていると、
# 読み込まれてエンジンが始動しない・すぐ止まる）。変更前のファイルは .bak に残す
FUEL_ML="$(tr -d '\r' < "$HERE/build/$CAR_BASE/data/car.ini" | sed -n 's/^MAX_FUEL=\([0-9]*\).*/\1/p')"
for SETUP in "$AC_DOCS/setups/$CAR_BASE"/*/*.ini "$AC_DOCS/setups/${CAR_BASE}"_*/*/*.ini; do
    [ -f "$SETUP" ] || continue
    if tr -d '\r' < "$SETUP" | grep -A1 '^\[FUEL\]' | grep -qE '^VALUE=[01]$'; then
        cp "$SETUP" "$SETUP.bak"
        sed -i "/^\[FUEL\]/,/^VALUE=/ s/^VALUE=[01]\(\r\{0,1\}\)\$/VALUE=$FUEL_ML\1/" "$SETUP"
        echo "  セットアップの燃料を $FUEL_ML ml に補正: $SETUP"
    fi
done

echo "  アプリ : $APP_DST"
echo "Content Manager で車両「HUROSIKI (...)」を選んで走行してください。"
echo "走行ログは $APP_DST/logs/ に保存されます。"
