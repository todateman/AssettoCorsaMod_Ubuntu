#!/bin/bash
# AC起動前にContent Manager環境を自動復元するラッパー（デスクトップでの通常プレイ用）
#
# Steam の起動オプション: ~/.local/bin/ac_launch.sh %command%
# VR で遊ぶときは ac_launch_vr.sh、T248 で遊ぶときは ac_launch_t248.sh を使う。
REPO="$HOME/AssettoCorsaMod_Ubuntu"
AC_DIR="$HOME/.local/share/Steam/steamapps/common/assettocorsa"
CFG_DIR="$HOME/.local/share/Steam/steamapps/compatdata/244210/pfx/drive_c/users/steamuser/Documents/Assetto Corsa/cfg"
CM_SRC="$REPO/Content Manager.exe"
CM_DST="$AC_DIR/Content Manager Safe.exe"

# Content Manager Safe.exe が消えていたら復元
[ -f "$CM_DST" ] || cp "$CM_SRC" "$CM_DST"

# AssettoCorsa.exe が symlink でなければ（整合性チェックで上書きされた）差し替え
if [ ! -L "$AC_DIR/AssettoCorsa.exe" ]; then
    mv "$AC_DIR/AssettoCorsa.exe" "$AC_DIR/AssettoCorsa.exe.bak" 2>/dev/null || true
    ln -sf "Content Manager Safe.exe" "$AC_DIR/AssettoCorsa.exe"
fi

# --- 表示モードを通常（デスクトップ）に戻す ---
# VR で遊んだ後は video.ini が MODE=OPENVR のまま残る。このスクリプトは VR の中継（xrizer）を用意しないので、
# そのまま起動すると AC が VR の初期化で止まり、走行画面に進まない。
if [ -f "$CFG_DIR/video.ini" ]; then
    python3 -I "$REPO/tools/ac_ini.py" set "$CFG_DIR/video.ini" CAMERA.MODE=DEFAULT
fi

# --- WiVRn の音声出力が残っていたら知らせる ---
# WiVRn のサーバーが動いたまま Quest がつながっていないと、wivrn.sink が応答しない出力として残る。
# AC の音声エンジン（FMOD）は起動時に全ての出力を調べるので、そこで数分止まり、起動に失敗したように見える。
if pactl list short sinks 2>/dev/null | grep -q wivrn; then
    notify-send -u critical "Assetto Corsa" \
        "WiVRn の音声出力が残っています。AC の起動が数分止まることがあります。VR を使わないときは WiVRn を終了してから起動してください。" \
        2>/dev/null || true
fi

# --- CSP（Custom Shaders Patch）の起動エラー対策 ---
# Wine 11 の新しい PDB 読み取りでは CSP が AC の関数を見つけられず、エラーのウィンドウが出るので、旧方式を使わせる。
# CSP を使わずに起動したいときは、次の行を export WINEDLLOVERRIDES="dwrite=b" PROTONFIXES_DISABLE=1 に置き換える。
export WINE_DBGHELP_OLD_PDB=1

exec "$@"
