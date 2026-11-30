#!/bin/bash
AC_DIR="$HOME/.local/share/Steam/steamapps/common/assettocorsa"
CM_SRC="$HOME/AssettoCorsaMod_Ubuntu/Content Manager.exe"
CM_DST="$AC_DIR/Content Manager Safe.exe"

[ -f "$CM_DST" ] || cp "$CM_SRC" "$CM_DST"

if [ ! -L "$AC_DIR/AssettoCorsa.exe" ]; then
    mv "$AC_DIR/AssettoCorsa.exe" "$AC_DIR/AssettoCorsa.exe.bak" 2>/dev/null || true
    ln -sf "Content Manager Safe.exe" "$AC_DIR/AssettoCorsa.exe"
fi

# --- CSP（Custom Shaders Patch）の起動エラー対策 ---
# Wine 11 の新しい PDB 読み取りでは CSP が AC の関数を見つけられず、エラーのウィンドウが出るので、旧方式を使わせる。
# CSP を使わずに起動したいときは、次の行を export WINEDLLOVERRIDES="dwrite=b" PROTONFIXES_DISABLE=1 に置き換える。
export WINE_DBGHELP_OLD_PDB=1

exec "$@"