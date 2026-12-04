#!/bin/bash
# ホンダエコマイレッジチャレンジ用 鈴鹿サーキット 東コース（emc_suzuka_east）を Assetto Corsa に配置する。
#
# 使い方:
#   ./install.sh            生成・検査して配置（EMC Logger の走行支援設定も追加）
#   ./install.sh --remove   配置したものを削除
#
# 元のコース MOD rt_suzuka が導入済みである必要がある。MOD のファイルには手を加えず、
# kn5 などは content/tracks/emc_suzuka_east/ からシンボリックリンクで参照する。
# EMC Logger が導入済みなら、このコースの走行支援設定（strategies/emc_suzuka_east_*.json）だけを追加する。
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
AC_DIR="${AC_DIR:-$HOME/.local/share/Steam/steamapps/common/assettocorsa}"
TRACK="emc_suzuka_east"
SOURCE="rt_suzuka"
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

if [ ! -d "$SRC/suzukaeast" ]; then
    echo "元のコース MOD が見つかりません: $SRC" >&2
    echo "README の Step 7（方法 B）で rt_suzuka.7z を展開して content/tracks/ に置くか、" >&2
    echo "  7z x rt_suzuka.7z -o\"$AC_DIR/content/tracks/\"" >&2
    echo "で展開してから、もう一度実行してください。" >&2
    exit 1
fi

# 生成物は導入済みの MOD から作るので、毎回作り直す（走行ラインの最適化を含めて 20 秒ほど）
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
echo "  コース : $DST（kn5 などは ../$SOURCE/ へのリンク）"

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
echo "Content Manager でコース「Suzuka East Course (Eco Mileage)」を選んで走行してください。"
