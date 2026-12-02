#!/bin/bash
# Thrustmaster T248 + 49インチディスプレイでプレイするための起動ラッパー
#
# Steam の起動オプションを
#   ~/.local/bin/ac_launch_t248.sh %command%
# にして使う（通常用 ac_launch.sh・VR 用 ac_launch_vr.sh とは別スクリプト）。
#
# AC（Content Manager）の起動中だけ次のように切り替え、終了したら元に戻す:
#   - 49インチを主ディスプレイにして、解像度を t248/display.conf の値にする
#   - video.ini を「デスクトップ全画面」にする（VR 用の CAMERA MODE=OPENVR なども終了時に戻る）
#   - 車載視点の視野角（FOV）を、画面の高さと視距離から計算して camera_onboard.ini に書く
#   - display.conf で指定したときは、音の出力先を切り替える
#
# 動作確認用: DRY_RUN=1 にすると xrandr・pactl は実行せずに表示だけする。
# AC_CFG_DIR で cfg フォルダを差し替えられる。

REPO="$HOME/AssettoCorsaMod_Ubuntu"
AC_DIR="$HOME/.local/share/Steam/steamapps/common/assettocorsa"
CM_SRC="$REPO/Content Manager.exe"
CM_DST="$AC_DIR/Content Manager Safe.exe"
CFG_DIR="${AC_CFG_DIR:-$HOME/.local/share/Steam/steamapps/compatdata/244210/pfx/drive_c/users/steamuser/Documents/Assetto Corsa/cfg}"
LOG="${XDG_RUNTIME_DIR:-/tmp}/ac_launch_t248.log"

# Steam の起動オプション経由だと標準出力が見えないので、ログファイルにも残す
exec > >(tee "$LOG") 2>&1
echo "=== ac_launch_t248.sh $(date '+%F %T') ==="

ini() { python3 -I "$REPO/tools/ac_ini.py" "$@"; }
run() {
    if [ -n "${DRY_RUN:-}" ]; then echo "[dry-run] $*"; else "$@"; fi
}

# --- Content Manager 環境の自動復元（ac_launch.sh と同じ） ---
[ -f "$CM_DST" ] || cp "$CM_SRC" "$CM_DST"
if [ ! -L "$AC_DIR/AssettoCorsa.exe" ]; then
    mv "$AC_DIR/AssettoCorsa.exe" "$AC_DIR/AssettoCorsa.exe.bak" 2>/dev/null || true
    ln -sf "Content Manager Safe.exe" "$AC_DIR/AssettoCorsa.exe"
fi

# --- CSP（Custom Shaders Patch）の起動エラー対策（ac_launch.sh と同じ） ---
export WINE_DBGHELP_OLD_PDB=1

# --- 設定の読み込み ---
OUTPUT=auto MODE=3840x2160 RATE=59.94 VSYNC=1 DISTANCE_CM=100 OTHER_DISPLAYS=keep AUDIO_SINK=
# shellcheck source=t248/display.conf
[ -f "$REPO/t248/display.conf" ] && . "$REPO/t248/display.conf"

# 接続中のディスプレイを「名前 主画面(1/0) 配置(WxH+X+Y、消灯中は -) リフレッシュレート 幅mm 高さmm」で1行ずつ出す
displays() {
    xrandr --query | awk '
        function flush() { if (name != "") print name, prim, geom, rate, mw, mh; name = "" }
        / connected/ {
            flush(); name = $1; prim = ($3 == "primary") ? 1 : 0; geom = "-"; rate = "-"; mw = 0; mh = 0
            for (i = 3; i <= NF; i++) {
                if ($i ~ /^[0-9]+x[0-9]+\+[0-9]+\+[0-9]+$/) geom = $i
                if ($i ~ /^[0-9]+mm$/ && mw == 0) { mw = $i + 0; mh = $(i + 2) + 0 }
            }
            next
        }
        / disconnected/ { flush(); next }
        name != "" && /\*/ {
            for (i = 2; i <= NF; i++) if ($i ~ /\*/) { r = $i; gsub(/[*+]/, "", r); rate = r }
        }
        END { flush() }'
}

# --- 終了時に元へ戻す処理 ---
DISPLAY_BEFORE="$(displays)"
VIDEO_KEYS=(CAMERA.MODE VIDEO.FULLSCREEN VIDEO.WIDTH VIDEO.HEIGHT VIDEO.REFRESH VIDEO.VSYNC)
mapfile -t VIDEO_BEFORE < <(ini get "$CFG_DIR/video.ini" "${VIDEO_KEYS[@]}")
mapfile -t CAMERA_BEFORE < <(ini get "$CFG_DIR/camera_onboard.ini" MODE.FOV)
SINK_BEFORE="$(pactl get-default-sink 2>/dev/null)"

restore() {
    echo "--- 元の設定に戻します ---"
    ini set "$CFG_DIR/video.ini" "${VIDEO_BEFORE[@]}"
    ini set "$CFG_DIR/camera_onboard.ini" "${CAMERA_BEFORE[@]}"
    local args=() name prim geom rate _
    while read -r name prim geom rate _; do
        if [ "$geom" = "-" ]; then
            args+=(--output "$name" --off)
        else
            args+=(--output "$name" --mode "${geom%%+*}" --pos "$(echo "${geom#*+}" | tr + x)")
            [ "$rate" != "-" ] && args+=(--rate "$rate")
            [ "$prim" = 1 ] && args+=(--primary)
        fi
    done <<< "$DISPLAY_BEFORE"
    [ ${#args[@]} -gt 0 ] && run xrandr "${args[@]}"
    if [ -n "$AUDIO_SINK" ] && [ -n "$SINK_BEFORE" ]; then
        run pactl set-default-sink "$SINK_BEFORE"
    fi
}
trap restore EXIT
trap 'exit 130' INT TERM HUP

# --- 49インチを主ディスプレイにする ---
if [ "$OUTPUT" = auto ]; then
    # 物理サイズ（幅mm）が最大の接続中ディスプレイ
    OUTPUT="$(echo "$DISPLAY_BEFORE" | sort -k5,5nr | awk 'NR == 1 { print $1 }')"
fi
if ! echo "$DISPLAY_BEFORE" | awk -v o="$OUTPUT" '$1 == o { found = 1 } END { exit !found }'; then
    echo "ディスプレイ $OUTPUT が接続されていません。表示の切り替えはせずに起動します。" >&2
else
    args=() right=0
    while read -r name prim geom rate _; do
        [ "$name" = "$OUTPUT" ] && continue
        if [ "$OTHER_DISPLAYS" = off ]; then
            args+=(--output "$name" --off)
        elif [ "$geom" != "-" ]; then
            # ほかの画面と重ならないよう、49インチをいちばん右に置く
            w="${geom%%x*}"; x="$(echo "$geom" | cut -d+ -f2)"
            [ $((x + w)) -gt "$right" ] && right=$((x + w))
        fi
    done <<< "$DISPLAY_BEFORE"
    echo "表示先: $OUTPUT を $MODE ${RATE}Hz の主ディスプレイにします"
    if ! run xrandr --output "$OUTPUT" --mode "$MODE" --rate "$RATE" --pos "${right}x0" --primary "${args[@]}"; then
        echo "xrandr での切り替えに失敗しました。今の解像度のまま起動します。" >&2
    fi
    [ -z "${DRY_RUN:-}" ] && sleep 2   # 画面の切り替えが落ち着くのを待つ
fi

# 切り替え後の実際の解像度を AC に渡す（切り替えに失敗したときも画面に合わせる）
read -r _ _ geom rate mw mh < <(displays | awk -v o="$OUTPUT" '$1 == o')
[ -n "${DRY_RUN:-}" ] && geom="$MODE+0+0" && rate="$RATE"
if [ -n "$geom" ] && [ "$geom" != "-" ]; then
    size="${geom%%+*}"
    ini set "$CFG_DIR/video.ini" \
        CAMERA.MODE=DEFAULT VIDEO.FULLSCREEN=1 \
        "VIDEO.WIDTH=${size%x*}" "VIDEO.HEIGHT=${size#*x}" \
        "VIDEO.REFRESH=$(printf '%.0f' "$rate")" "VIDEO.VSYNC=$VSYNC"
    echo "video.ini: 全画面 ${size} $(printf '%.0f' "$rate")Hz VSYNC=$VSYNC"
fi

# --- 視野角（縦方向の FOV）= 2 × atan(画面の高さ/2 ÷ 視距離) ---
if [ -n "$mh" ] && [ "$mh" -gt 0 ] 2>/dev/null; then
    fov="$(awk -v h="$mh" -v d="$DISTANCE_CM" 'BEGIN { printf "%.1f", 2 * atan2(h / 20, d) * 180 / 3.14159265 }')"
    ini set "$CFG_DIR/camera_onboard.ini" "MODE.FOV=$fov"
    echo "camera_onboard.ini: FOV=$fov（画面の高さ ${mh}mm、視距離 ${DISTANCE_CM}cm）"
fi

# --- 音の出力先 ---
if [ -n "$AUDIO_SINK" ]; then
    run pactl set-default-sink "$AUDIO_SINK" || echo "音の出力先 $AUDIO_SINK に切り替えられませんでした。" >&2
fi

# exec を使わず終了を待つことで、trap による後処理を確実に実行する
"$@"
