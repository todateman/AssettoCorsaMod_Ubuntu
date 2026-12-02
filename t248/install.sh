#!/bin/bash
# Thrustmaster T248 + 49インチディスプレイ用のプリセットを Assetto Corsa に入れる。
#
# 使い方:
#   ./install.sh            操作設定を適用し、起動スクリプトを ~/.local/bin に置く
#   ./install.sh --check    ハンコン・FFB ドライバ・ディスプレイの状態を表示するだけ
#   ./install.sh --remove   操作設定を適用前に戻し、起動スクリプトを消す
#
# 操作設定（controls.ini）は controls_t248.ini に書いたキーだけを書き換えるので、
# キーボードの割り当てなどほかの設定は残る。初回の適用前の controls.ini は
# controls.ini.before_t248 に退避する。
# Content Manager の「Controls」のプリセット一覧にも「Thrustmaster T248」として追加する。
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO="$(dirname "$HERE")"
CFG_DIR="${AC_CFG_DIR:-$HOME/.local/share/Steam/steamapps/compatdata/244210/pfx/drive_c/users/steamuser/Documents/Assetto Corsa/cfg}"
CONTROLS="$CFG_DIR/controls.ini"
BACKUP="$CONTROLS.before_t248"
PRESET="$CFG_DIR/controllers/savedsetups/Thrustmaster T248.ini"
LAUNCHER="$HOME/.local/bin/ac_launch_t248.sh"

check() {
    echo "--- ハンコン ---"
    local dev
    dev="$(grep -l -i '044f' /sys/bus/hid/devices/*/uevent 2>/dev/null | head -1 || true)"
    if [ -z "$dev" ]; then
        echo "  Thrustmaster のハンコンが見つかりません（USB を挿し直してください）"
    else
        local id driver
        id="$(sed -n 's/^HID_ID=0003:0000044F:0000\(....\)$/\1/p' "$dev" | tr 'A-F' 'a-f')"
        driver="$(readlink "$(dirname "$dev")/driver" || true)"
        driver="${driver##*/}"
        driver="${driver:-なし}"
        case "$id" in
            b696) echo "  044f:b696（T248 PC モード）: OK" ;;
            b66d) echo "  044f:b66d（PS4 互換モード）: プリセットは PC モード（b696）用です。USB を挿し直すか、ハンコンの MODE を確認してください" ;;
            *)    echo "  044f:$id: T248 の PC モード（b696）ではありません" ;;
        esac
        echo "  ドライバ: $driver"
        # EV_FF（bit 21）があれば Linux から FFB を送れる
        local ev
        ev="$(grep -A8 'Thrustmaster' /proc/bus/input/devices | sed -n 's/^B: EV=//p' | head -1 || true)"
        if [ -n "$ev" ] && (( (16#$ev >> 21) & 1 )); then
            echo "  フォースフィードバック: 使える"
        else
            echo "  フォースフィードバック: 使えない → ./install_ffb_driver.sh で hid-tmff2 を入れてください"
        fi
    fi
    echo "--- ディスプレイ ---"
    xrandr --query | awk '/ connected/ { for (i = 1; i <= NF; i++) if ($i ~ /mm$/) { w = $i + 0; h = $(i + 2) + 0; break }
        printf "  %-8s %s  %.0f インチ\n", $1, ($3 == "primary" ? "主画面" : "      "), sqrt(w * w + h * h) / 25.4 }'
}

if [ ! -f "$CONTROLS" ]; then
    echo "controls.ini が見つかりません: $CONTROLS" >&2
    echo "Assetto Corsa（Content Manager）を一度起動してから実行してください。" >&2
    exit 1
fi

case "${1:-}" in
    --check) check; exit 0 ;;
    ""|--remove) ;;
    *) sed -n '2,/^set -/p' "${BASH_SOURCE[0]}" | sed '$d; s/^# \{0,1\}//'; exit 1 ;;
esac

# Content Manager は終了時に controls.ini を書き戻すことがあるので、起動中は触らない
if pgrep -f "Content Manager Safe.exe" >/dev/null; then
    echo "Content Manager が起動中です。終了してから実行してください。" >&2
    exit 1
fi

if [ "${1:-}" = "--remove" ]; then
    if [ -f "$BACKUP" ]; then
        mv "$BACKUP" "$CONTROLS"
        echo "controls.ini を適用前に戻しました"
    fi
    rm -f "$PRESET" "$LAUNCHER"
    echo "プリセットと起動スクリプトを削除しました。Steam の起動オプションは ~/.local/bin/ac_launch.sh %command% に戻してください。"
    exit 0
fi

# 1. 操作設定（初回だけ元の controls.ini を退避）
[ -f "$BACKUP" ] || cp -p "$CONTROLS" "$BACKUP"
python3 -I "$REPO/tools/ac_ini.py" merge "$CONTROLS" "$HERE/controls_t248.ini"
mkdir -p "$(dirname "$PRESET")"
cp "$CONTROLS" "$PRESET"
echo "[OK] controls.ini に T248 の割り当てを書き込みました（元の設定: $(basename "$BACKUP")）"
echo "[OK] Content Manager の Controls プリセット「Thrustmaster T248」を追加しました"

# 2. 起動スクリプト
mkdir -p "$(dirname "$LAUNCHER")"
install -m 0755 "$REPO/ac_launch_t248.sh" "$LAUNCHER"
echo "[OK] 起動スクリプトを置きました: $LAUNCHER"

echo
check
echo
echo "残りの手順:"
echo "  1. FFB が「使えない」なら ./install_ffb_driver.sh を実行（sudo のパスワードを聞かれます）"
echo "  2. Steam > Assetto Corsa > プロパティ > 起動オプションを次にする:"
echo "       ~/.local/bin/ac_launch_t248.sh %command%"
echo "  3. 視距離や解像度は $HERE/display.conf で変えられます"
