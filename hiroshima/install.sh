#!/bin/bash
# スーパーマイレッジカーチャレンジ広島のコース（emc_hiroshima）を Assetto Corsa に配置する。
#
# 使い方:
#   ./install.sh            ビルド済みの build/ を配置
#   ./install.sh --build    params.json から再ビルド・検査してから配置
#   ./install.sh --remove   配置したものを削除
#
# 既存のコース・車両・アプリ本体には手を加えない。EMC Logger が導入済みなら、
# このコースの走行支援設定（制限時間を含む）（strategies/emc_hiroshima_*.json）だけを追加する。
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
AC_DIR="${AC_DIR:-$HOME/.local/share/Steam/steamapps/common/assettocorsa}"
TRACK="emc_hiroshima"
DST="$AC_DIR/content/tracks/$TRACK"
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

if [ "${1:-}" = "--build" ] || [ ! -f "$HERE/build/$TRACK/$TRACK.kn5" ]; then
    # 標高データはリポジトリに含めていないので、無ければ国土地理院から取得する
    [ -f "$HERE/data/dem1a.json.gz" ] || python3 "$HERE/tools/fetch_terrain.py"
    # 景観用の航空写真・遠景の標高も同様（data/cache/ に保存）
    for f in ortho.png far.png far_dem.json; do
        [ -f "$HERE/data/cache/$f" ] || { python3 "$HERE/tools/fetch_scenery.py"; break; }
    done
    python3 "$HERE/tools/build_track.py"
    python3 "$HERE/tools/check_track.py"
fi

# 手で追加した景観（scenery*.kn5 と models.ini）は残し、生成物だけを上書きする
mkdir -p "$DST"
if compgen -G "$DST/scenery*.kn5" > /dev/null && [ -f "$DST/models.ini" ]; then
    KEEP="$(mktemp)"
    cp "$DST/models.ini" "$KEEP"
    cp -r "$HERE/build/$TRACK/." "$DST/"
    mv "$KEEP" "$DST/models.ini"
else
    cp -r "$HERE/build/$TRACK/." "$DST/"
fi
echo "  コース : $DST"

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
echo "Content Manager でコース「Hiroshima Driving Center - Expressway Course」を選んで走行してください。"
