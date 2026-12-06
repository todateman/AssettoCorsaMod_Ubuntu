#!/bin/bash
# AC起動前にContent Manager環境を自動復元するラッパー（VR / WiVRn 対応版）
#
# Meta Quest 3S + WiVRn で VR プレイする場合、Steam の起動オプションを
#   ~/.local/bin/ac_launch_vr.sh %command%
# に切り替えて使う（通常のデスクトッププレイ用 ac_launch.sh とは別スクリプト）。

AC_DIR="$HOME/.local/share/Steam/steamapps/common/assettocorsa"
CM_SRC="$HOME/AssettoCorsaMod_Ubuntu/Content Manager.exe"
CM_DST="$AC_DIR/Content Manager Safe.exe"

# Content Manager Safe.exe が消えていたら復元
if [ ! -f "$CM_DST" ]; then
    cp "$CM_SRC" "$CM_DST"
fi

# AssettoCorsa.exe が symlink でなければ（整合性チェックで上書きされた）差し替え
if [ ! -L "$AC_DIR/AssettoCorsa.exe" ]; then
    mv "$AC_DIR/AssettoCorsa.exe" "$AC_DIR/AssettoCorsa.exe.bak" 2>/dev/null || true
    ln -sf "Content Manager Safe.exe" "$AC_DIR/AssettoCorsa.exe"
fi

# --- CSP（Custom Shaders Patch）の起動エラー対策 ---
# Wine 11 の新しい PDB 読み取りでは CSP が AC の関数を見つけられず、エラーのウィンドウが出るので、旧方式を使わせる。
# CSP を使わずに起動したいときは、次の行を export WINEDLLOVERRIDES="dwrite=b" PROTONFIXES_DISABLE=1 に置き換える。
export WINE_DBGHELP_OLD_PDB=1

# --- 表示モードを VR（OpenVR）にする ---
# ac_launch.sh / ac_launch_t248.sh は起動時に通常の表示（DEFAULT）へ戻すので、VR のときはここで切り替える。
CFG_DIR="$HOME/.local/share/Steam/steamapps/compatdata/244210/pfx/drive_c/users/steamuser/Documents/Assetto Corsa/cfg"
if [ -f "$CFG_DIR/video.ini" ]; then
    python3 -I "$HOME/AssettoCorsaMod_Ubuntu/tools/ac_ini.py" set "$CFG_DIR/video.ini" CAMERA.MODE=OPENVR
fi

# --- VR (WiVRn 経由 Meta Quest 3S) ---
# AC は OpenVR API しかネイティブ対応していないため、xrizer（WiVRn公式同梱の
# OpenVR互換レイヤー）で OpenVR 呼び出しを WiVRn の OpenXR ランタイムへブリッジする。
# サードパーティ製 OpenComposite（GitLab CI版）は "Failed to enumerate XR
# extensions: -13" で初期化に失敗したため、WiVRnが動作確認済みのxrizerに切り替えた。
export VR_OVERRIDE="$HOME/AssettoCorsaMod_Ubuntu/xrizer"
export XR_RUNTIME_JSON="$HOME/AssettoCorsaMod_Ubuntu/wivrn_absolute_runtime.json"
export PRESSURE_VESSEL_FILESYSTEMS_RW="/run/user/$(id -u)/wivrn"
export PRESSURE_VESSEL_IMPORT_OPENXR_1_RUNTIMES=1

# --- WiVRn が更新されたら、xrizer と WiVRn ランタイムの複製を作り直す ---
# 上の2つは WiVRn の Flatpak からの複製なので、Flatpak が自動更新されると古いまま残り、
# 新しい WiVRn サーバーにつながらなくなる（xrizer のログに ERROR_RUNTIME_UNAVAILABLE が出て VR に映らない）。
# 起動のたびに Flatpak 側と1ファイルずつ比べ、違えば AC を起動する前にコピーし直す。
sync_from_flatpak() {
    local src="$1" dst="$2" f
    [ -d "$src" ] || return 0
    while IFS= read -r -d '' f; do
        if ! cmp -s "$src/$f" "$dst/$f"; then
            echo "WiVRn の更新を検出したので複製し直します: $src → $dst"
            mkdir -p "$dst"
            # 消してから置き直す（動作中のプロセスが読み込んでいるファイルを書き換えないため）
            cp -aL --remove-destination "$src/." "$dst/"
            return
        fi
    done < <(cd "$src" && find . \( -type f -o -type l \) -print0)
}
for WIVRN_FILES in /var/lib/flatpak/app/io.github.wivrn.wivrn/x86_64/stable/active/files \
                   "$HOME/.local/share/flatpak/app/io.github.wivrn.wivrn/x86_64/stable/active/files"; do
    if [ -d "$WIVRN_FILES" ]; then
        sync_from_flatpak "$WIVRN_FILES/lib/wivrn" "$HOME/AssettoCorsaMod_Ubuntu/wivrn_openxr_runtime"
        sync_from_flatpak "$WIVRN_FILES/xrizer" "$VR_OVERRIDE"
        break
    fi
done

# --- 音声をWiVRn(Quest 3S)へ自動切り替え、AC終了後は元のデバイスに戻す ---
# exec を使わず "$@" の終了を待つことで、trap による後処理を確実に実行する。
ORIGINAL_SINK="$(pactl get-default-sink 2>/dev/null)"

restore_audio() {
    if [ -n "$ORIGINAL_SINK" ]; then
        pactl set-default-sink "$ORIGINAL_SINK" 2>/dev/null
    fi
}
trap restore_audio EXIT

# wivrn.sink は Quest 3S が接続してセッションが始まるまで存在しないことがあるため、
# 出現を最大10秒待ってから切り替える（見つからなくてもACの起動は続行する）。
for _ in $(seq 1 10); do
    pactl set-default-sink wivrn.sink 2>/dev/null && break
    sleep 1
done

"$@"
