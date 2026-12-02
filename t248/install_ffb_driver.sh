#!/bin/bash
# T248 のフォースフィードバック（FFB）用ドライバ hid-tmff2 を DKMS で入れる。
#
# 使い方:
#   ./install_ffb_driver.sh            入れる（途中で sudo のパスワードを聞かれる）
#   ./install_ffb_driver.sh --remove   外す
#
# Linux 標準のドライバ（hid-generic）は T248 の FFB に対応していないので、
# https://github.com/Kimplul/hid-tmff2 の hid-tmff-new モジュールを使う。
# DKMS で入れるので、カーネルが更新されても自動で作り直される。
#
# 取得するのはタグ 0.83 の決まったコミットだけ（中身が勝手に変わらないように）。
# このタグの dkms/dkms-install.sh は版数（0.83）と dkms.conf の PACKAGE_VERSION（0.82）が
# 食い違っていて DKMS の登録に失敗するおそれがあるため、ここでは dkms.conf の版数で登録する。
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
URL="https://github.com/Kimplul/hid-tmff2.git"
TAG="0.83"
COMMIT="f004195a73be722f6384ecae7d98161481151dff"
SRC="$HERE/build/hid-tmff2"
NAME="hid-tmff2"

case "${1:-}" in
    ""|--remove) ;;
    *) sed -n '2,/^set -/p' "${BASH_SOURCE[0]}" | sed '$d; s/^# \{0,1\}//'; exit 1 ;;
esac

installed_versions() {
    dkms status -m "$NAME" 2>/dev/null | sed -n "s|^$NAME/\([^,:]*\).*|\1|p" | sort -u
}

if [ "${1:-}" = "--remove" ]; then
    for v in $(installed_versions); do
        sudo dkms remove -m "$NAME" -v "$v" --all
        sudo rm -rf "/usr/src/$NAME-$v"
    done
    sudo modprobe -r hid-tmff-new 2>/dev/null || true
    echo "hid-tmff2 を外しました。ハンコンの USB を挿し直すと標準のドライバに戻ります。"
    exit 0
fi

# 1. ビルドに必要なもの（入っていれば何もしない）
need=()
for p in dkms "linux-headers-$(uname -r)" joystick git; do
    dpkg -s "$p" >/dev/null 2>&1 || need+=("$p")
done
if [ ${#need[@]} -gt 0 ]; then
    sudo apt-get install -y "${need[@]}"
fi

# 2. ソースの取得（サブモジュール hid-tminit も含む）
if [ ! -d "$SRC/.git" ]; then
    mkdir -p "$(dirname "$SRC")"
    git clone --recurse-submodules --branch "$TAG" "$URL" "$SRC"
fi
if [ "$(git -C "$SRC" rev-parse HEAD)" != "$COMMIT" ]; then
    echo "取得したソースが想定のコミット（$COMMIT）ではありません: $SRC を消してやり直してください" >&2
    exit 1
fi
git -C "$SRC" submodule update --init --recursive

# 3. DKMS に登録してビルド・インストール
VER="$(sed -n 's/^PACKAGE_VERSION="\(.*\)"/\1/p' "$SRC/dkms/dkms.conf")"
DST="/usr/src/$NAME-$VER"
if dkms status -m "$NAME" -v "$VER" -k "$(uname -r)" 2>/dev/null | grep -q installed; then
    echo "[SKIP] $NAME $VER はこのカーネル（$(uname -r)）向けにインストール済み"
else
    # 古い版や、作りかけの登録があれば外してから入れ直す
    for v in $(installed_versions); do
        sudo dkms remove -m "$NAME" -v "$v" --all || true
    done
    sudo rm -rf "$DST"
    sudo mkdir -p "$DST"
    sudo cp -r "$SRC"/* "$DST"/
    sudo cp "$SRC/dkms/dkms.conf" "$DST/"
    sudo dkms add -m "$NAME" -v "$VER"
    sudo dkms build -m "$NAME" -v "$VER"
    sudo dkms install -m "$NAME" -v "$VER"
    echo "[OK] $NAME $VER をインストールしました"
fi

# 4. 今つながっているハンコンを新しいドライバにつなぎ直す
sudo modprobe hid-tmff-new
echo
echo "ハンコンの USB を一度抜いて、挿し直してください（数秒でキャリブレーションの回転が終わります）。"
read -r -p "挿し直したら Enter を押してください: " _
sleep 2
"$HERE/install.sh" --check || true
echo
echo "手で FFB を試すには: fftest /dev/input/by-id/usb-Thrustmaster_Thrustmaster_Racing_Wheel_FFB-event-joystick"
echo "（数字を入れると、そのエフェクトでハンドルが動きます。ハンドルから手を離さないでください）"
