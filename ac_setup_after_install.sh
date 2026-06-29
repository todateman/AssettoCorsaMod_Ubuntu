#!/bin/bash
# Assetto Corsa セットアップスクリプト（ACインストール後に実行）

set -e

AC_DIR="$HOME/.local/share/Steam/steamapps/common/assettocorsa"
STEAM_DIR="$HOME/.local/share/Steam"
COMPAT_DATA="$STEAM_DIR/steamapps/compatdata/244210"
CM_SRC="$HOME/AssettoCorsaMod_Ubuntu/Content Manager.exe"
CM_SAFE="$AC_DIR/Content Manager Safe.exe"

echo "=== Assetto Corsa セットアップ ==="

# ACフォルダ確認
if [ ! -d "$AC_DIR" ]; then
    echo "ERROR: Assetto Corsa が見つかりません: $AC_DIR"
    echo "Steamから先にインストールしてください"
    exit 1
fi
echo "[OK] AC フォルダ確認: $AC_DIR"

# Content Manager.exe を Safe.exe としてコピー
if [ ! -f "$CM_SAFE" ]; then
    if [ -f "$CM_SRC" ]; then
        cp "$CM_SRC" "$CM_SAFE"
        echo "[OK] Content Manager Safe.exe を配置しました"
    else
        echo "ERROR: $CM_SRC が見つかりません"
        exit 1
    fi
else
    echo "[SKIP] Content Manager Safe.exe 既存"
fi

# Proton prefix 確認
if [ ! -d "$COMPAT_DATA/pfx" ]; then
    echo "ERROR: Proton prefix が未初期化です"
    echo "SteamからACを一度起動してください（クラッシュしても可）"
    exit 1
fi
echo "[OK] Proton prefix 確認"

# loginusers.vdf シンボリックリンク作成
STEAM_CFG_WINE="$COMPAT_DATA/pfx/drive_c/Program Files (x86)/Steam/config"
mkdir -p "$STEAM_CFG_WINE"

VDF_LINK="$STEAM_CFG_WINE/loginusers.vdf"
VDF_SRC="$STEAM_DIR/config/loginusers.vdf"

if [ ! -L "$VDF_LINK" ]; then
    ln -s "$VDF_SRC" "$VDF_LINK"
    echo "[OK] loginusers.vdf シンボリックリンク作成"
else
    echo "[SKIP] loginusers.vdf リンク既存"
fi

# AssettoCorsa.exe を Content Manager Safe.exe のシンボリックリンクに差し替え
# モダンSteam（2020年以降）では起動オプションのproton置き換えが機能しないため
if [ -L "$AC_DIR/AssettoCorsa.exe" ]; then
    echo "[SKIP] AssettoCorsa.exe シンボリックリンク既存"
elif [ -f "$AC_DIR/AssettoCorsa.exe" ]; then
    mv "$AC_DIR/AssettoCorsa.exe" "$AC_DIR/AssettoCorsa.exe.bak"
    ln -s "Content Manager Safe.exe" "$AC_DIR/AssettoCorsa.exe"
    echo "[OK] AssettoCorsa.exe -> Content Manager Safe.exe シンボリックリンク作成"
    echo "     元ファイルは AssettoCorsa.exe.bak に退避済み"
else
    echo "WARN: AssettoCorsa.exe が見つかりません（AC が正常にインストールされているか確認）"
fi

echo ""
echo "=== 残り手順（手動）==="
echo "1. Steam > Assetto Corsa > プロパティ > 互換性"
echo "   「GE-Proton（最新版）」を選択"
echo "   ※ ドロップダウンに表示されない場合はSteamを完全再起動"
echo ""
echo "2. Steam > Assetto Corsa > プロパティ > 起動オプションに以下を設定："
echo "   ~/.local/bin/ac_launch.sh %command%"
echo "   ※ 整合性チェックでファイルが上書きされても自動復元される"
echo ""
echo "3. Steamの「プレイ」ボタンで起動 → Content Manager が開く"
echo ""
echo "4. 初回: AC ルートフォルダの指定を求められたら以下を入力："
echo "   Z:\\home\\$(whoami)\\.local\\share\\Steam\\steamapps\\common\\assettocorsa"
echo ""
echo "5. CM内で「Content > Tracks」から鈴鹿東コース・もてぎオーバルをインストール"
echo ""
echo "=== Steam更新でAssettoCorsa.exeが上書きされた場合の復旧 ==="
echo "ln -sf 'Content Manager Safe.exe' \"$AC_DIR/AssettoCorsa.exe\""
echo ""
echo "セットアップ完了！"
