#!/bin/bash
# ホンダエコマイレッジチャレンジ用 もてぎ 西コース・逆走（emc_motegi_west）を Assetto Corsa に配置する。
#
# 使い方:
#   ./install.sh            生成・検査して配置（EMC Logger の走行支援設定も追加）
#   ./install.sh --remove   配置したものを削除
#
# 元のコース MOD tochigi_racing_ring が導入済みである必要がある。MOD のファイルには手を加えず、
# kn5 は content/tracks/emc_motegi_west/ からシンボリックリンクで参照する。
# EMC Logger が導入済みなら、このコースの走行支援設定（strategies/emc_motegi_west_*.json）だけを追加する。
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
AC_DIR="${AC_DIR:-$HOME/.local/share/Steam/steamapps/common/assettocorsa}"
TRACK="emc_motegi_west"
SOURCE="tochigi_racing_ring"
DST="$AC_DIR/content/tracks/$TRACK"
SRC="$AC_DIR/content/tracks/$SOURCE"
APP_STRATEGIES="$AC_DIR/apps/python/emc_logger/strategies"

if [ ! -d "$AC_DIR/content/tracks" ]; then
    echo "Assetto Corsa が見つかりません: $AC_DIR （環境変数 AC_DIR で指定できます）" >&2
    exit 1
fi

case "${1:-}" in
    ""|--build|--remove) ;;
    *) sed -n '2,/^set -/p' "${BASH_SOURCE[0]}" | sed '$d; s/^# \{0,1\}//' ; exit 1 ;;   # 知らない引数では配置しない
esac

if [ "${1:-}" = "--remove" ]; then
    rm -rf "$DST"
    rm -f "$APP_STRATEGIES/${TRACK}_"*.json
    echo "削除しました: $DST"
    exit 0
fi

if [ ! -d "$SRC/circuit_west" ]; then
    echo "元のコース MOD が見つかりません: $SRC" >&2
    echo "https://assettocorsamods.io/tracks/tochigi_racing_ring/ の tochigi_racing_ring.zip を Content Manager で導入するか、" >&2
    echo "  unzip tochigi_racing_ring.zip -d \"$AC_DIR/content/tracks/\"" >&2
    echo "で展開してから、もう一度実行してください。" >&2
    exit 1
fi

# 生成物は導入済みの MOD から作るので、毎回作り直す（数秒）
python3 "$HERE/tools/build_layout.py"
python3 "$HERE/tools/check_layout.py"

# 生成物を置き、MOD の kn5 はリンクで参照する（MOD のフォルダには何も足さない）
rm -rf "$DST"
mkdir -p "$DST"
cp -r "$HERE/build/$TRACK/." "$DST/"
rm -f "$DST/links.txt"
while read -r f; do
    [ -n "$f" ] && ln -s "../$SOURCE/$f" "$DST/$f"
done < "$HERE/build/$TRACK/links.txt"
echo "  コース : $DST（kn5 は ../$SOURCE/ へのリンク）"

# --- 走行支援の設定（EMC Logger） ---
if [ -d "$APP_STRATEGIES" ]; then
    OUT="$(mktemp -d)"
    AC_DIR="$AC_DIR" python3 "$HERE/tools/make_strategies.py" "$OUT"
    cp "$OUT/${TRACK}_"*.json "$APP_STRATEGIES/"
    rm -rf "$OUT"
    echo "  走行支援: $APP_STRATEGIES/${TRACK}_*.json"
else
    echo "  EMC Logger が未導入なので走行支援の設定は追加しません（hurosiki/install.sh --build で導入できます）"
fi
echo "Content Manager でコース「Motegi West Course - Reverse (Eco Mileage)」を選んで走行してください。"
