#!/bin/bash
# 2026 全国大会（もてぎ オーバル）の再現用のコース（emc_motegi_oval）と、再生の計画を作り、Assetto Corsa に配置する。
#
# 使い方:
#   ./install.sh            生成して配置（走るライン・GPS の当てはめ・起伏の補正・再生の計画・コース）
#   ./install.sh --remove   配置したコースを削除
#
# 元のコース MOD tochigi_racing_ring と、素材フォルダ（params.json の media_dir）の実走ログが必要。
# MOD のファイルには手を加えない。kn5 は、起伏を補正したもの（tools/fix_elevation.py）は写しを置き、
# 残りは content/tracks/emc_motegi_oval/ からシンボリックリンクで参照する。
# 計算には numpy・scipy・Pillow が要る（hiroshima/autodrive/.venv を使う。無ければ python3）。
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
AC_DIR="${AC_DIR:-$HOME/.local/share/Steam/steamapps/common/assettocorsa}"
TRACK="emc_motegi_oval"
SOURCE="tochigi_racing_ring"
DST="$AC_DIR/content/tracks/$TRACK"
SRC="$AC_DIR/content/tracks/$SOURCE"
PY="$HERE/../hiroshima/autodrive/.venv/bin/python"
[ -x "$PY" ] || PY=python3

case "${1:-}" in
    ""|--remove) ;;
    *) sed -n '2,/^set -/p' "${BASH_SOURCE[0]}" | sed '$d; s/^# \{0,1\}//' ; exit 1 ;;
esac

if [ "${1:-}" = "--remove" ]; then
    rm -rf "$DST"
    echo "削除しました: $DST"
    exit 0
fi

if [ ! -d "$SRC/circuit_oval" ]; then
    echo "元のコース MOD が見つかりません: $SRC （README の Step 8 で導入してください）" >&2
    exit 1
fi

# ROS などの PYTHONPATH を外す（仮想環境の numpy と混ざらないように）
unset PYTHONPATH
cd "$HERE/tools"
"$PY" -E build_lane.py
"$PY" -E register.py
"$PY" -E fix_elevation.py
"$PY" -E make_replay_plan.py
"$PY" -E make_layout.py

rm -rf "$DST"
mkdir -p "$DST"
cp -r "$HERE/build/$TRACK/." "$DST/"
rm -f "$DST/links.txt"
while read -r f; do
    [ -n "$f" ] && ln -s "../$SOURCE/$f" "$DST/$f"
done < "$HERE/build/$TRACK/links.txt"
# 起伏を補正した kn5 は写しを置く（params.json の elevation.fix が true のときだけ build/kn5_fixed/ がある）
if [ -d "$HERE/build/kn5_fixed" ]; then
    cp "$HERE/build/kn5_fixed/"*.kn5 "$DST/"
    echo "  コース : $DST（起伏を補正した kn5 の写し ＋ 残りは ../$SOURCE/ へのリンク）"
else
    echo "  コース : $DST（kn5 は ../$SOURCE/ へのリンク）"
fi
echo "  計画   : $HERE/build/replay_plan.json（車内の映像と比べる走行用は replay_plan_driver.json）"
