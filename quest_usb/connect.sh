#!/bin/bash
# Meta Quest を Wi-Fi ではなく USB ケーブルで WiVRn につなぐ。
#
# 使い方:
#   ./connect.sh                 USB でつなぐ（WiVRn ダッシュボードを起動し、Running を ON にしてから実行する）
#   ./connect.sh --off           USB の転送をやめる（Wi-Fi の接続に戻す）
#   ./connect.sh --install-udev  Quest 用の udev ルールを入れる（最初に一度だけ。sudo のパスワードを聞かれる）
#
# 仕組み: adb reverse でヘッドセットの localhost:9757 を PC の WiVRn サーバー（9757）へ転送し、
# ヘッドセットの WiVRn アプリを wivrn+tcp://127.0.0.1:9757 を指定して起動する。
# 映像・トラッキング・音声はすべて USB ケーブルの中の TCP で流れるので、Wi-Fi の混み具合の影響を受けない。
# WiVRn ダッシュボードの「USBで接続する」ボタンと同じ処理で、つながらないときに原因を表示する。
#
# 前提: ヘッドセットの開発者モードが ON で、PC からの USB デバッグを許可していること（README の VR 節を参照）。
set -uo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PORT=9757
URI="wivrn+tcp://127.0.0.1:$PORT"
WAIT_DEVICE=30    # ヘッドセットが adb に見えるまで待つ秒数
WAIT_CONNECT=30   # WiVRn アプリがつながるまで待つ秒数

usage() { sed -n '2,/^set -/p' "${BASH_SOURCE[0]}" | sed '$d; s/^# \{0,1\}//'; }

case "${1:-}" in
    ""|--off|--install-udev) ;;
    -h|--help) usage; exit 0 ;;
    *) usage; exit 1 ;;
esac

if [ "${1:-}" = "--install-udev" ]; then
    sudo install -m 644 "$HERE/51-meta-quest.rules" /etc/udev/rules.d/51-meta-quest.rules
    sudo udevadm control --reload-rules
    sudo udevadm trigger --subsystem-match=usb --attr-match=idVendor=2833
    # 権限が無い状態で開いた adb サーバーを止めておく（次の adb コマンドで開き直す）
    command -v adb >/dev/null && adb kill-server 2>/dev/null
    echo "udev ルールを入れました。Quest の USB ケーブルを挿し直してください。"
    exit 0
fi

if ! command -v adb >/dev/null; then
    echo "adb がありません。sudo apt install adb で入れてください。" >&2
    exit 1
fi

# USB でつながっている adb の端末を1台選び、「シリアル 状態」を返す。
# Wi-Fi 越しの adb（シリアルが 192.168.x.x:5555 の形）は除く。Quest が複数あれば model:Quest を優先する。
find_device() {
    adb devices -l 2>/dev/null | tail -n +2 | awk '
        NF && $1 !~ /:/ {
            state = ($2 == "no") ? "no-permissions" : $2
            line = $1 " " state
            if (first == "") first = line
            if ($0 ~ /model:Quest/ && quest == "") quest = line
        }
        END { print (quest != "" ? quest : first) }'
}

# WiVRn サーバー（9757）につながっている相手を数える。引数 local = PC 自身から（USB の転送経由）、remote = それ以外（Wi-Fi）
# （pipefail の下で grep -q をパイプの後ろに置くと、前のコマンドが SIGPIPE で失敗扱いになるので、awk で数える）
count_peers() {
    ss -Htn state established "( sport = :$PORT )" 2>/dev/null | awk -v want="$1" '
        { local = ($4 ~ /^(127\.0\.0\.1|\[::1\]|\[::ffff:127\.0\.0\.1\]):/) }
        (want == "local" && local) || (want == "remote" && !local) { n++ }
        END { print n + 0 }'
}

if [ "${1:-}" = "--off" ]; then
    adb devices 2>/dev/null | tail -n +2 | awk 'NF && $2 == "device" {print $1}' | while read -r s; do
        adb -s "$s" reverse --remove "tcp:$PORT" 2>/dev/null
    done
    echo "USB の転送をやめました。ヘッドセットの WiVRn アプリから、Wi-Fi で PC を選んでつなぎ直してください。"
    exit 0
fi

# --- 1. WiVRn サーバーが動いているか ---
# ヘッドセットが1台つながるとサーバーはポートでの待ち受けをやめるので、ポートではなくプロセスで確かめる
if ! pgrep -x wivrn-server >/dev/null; then
    echo "WiVRn サーバーが動いていません。" >&2
    echo "WiVRn ダッシュボードを起動し、Running を ON にしてから実行してください。" >&2
    exit 1
fi
# すでに USB（adb の転送）でつながっていれば何もしない（ダッシュボードの「USBにて自動接続」でつながった場合など）
if [ "$(count_peers local)" -gt 0 ]; then
    echo "すでに USB で接続しています。このまま Assetto Corsa を起動してください。"
    exit 0
fi

# --- 2. ヘッドセットが adb で使えるようになるまで待つ ---
echo "Quest が USB でつながるのを待っています（最大 ${WAIT_DEVICE} 秒）..."
SERIAL="" ; LAST_STATE=""
for _ in $(seq 1 "$WAIT_DEVICE"); do
    read -r SERIAL STATE <<<"$(find_device)"
    if [ "${STATE:-}" = "device" ]; then
        break
    fi
    if [ -n "${STATE:-}" ] && [ "$STATE" != "$LAST_STATE" ]; then
        case "$STATE" in
            unauthorized)
                echo "  ヘッドセットをかぶり、「USB デバッグを許可しますか？」で「このコンピューターから常に許可」にチェックして「許可」を押してください。" ;;
            no-permissions)
                echo "  USB の使用権限がありません。先に ./connect.sh --install-udev を実行し、ケーブルを挿し直してください。" ;;
            *)
                echo "  ヘッドセットの状態: $STATE" ;;
        esac
        LAST_STATE="$STATE"
    fi
    sleep 1
done
if [ "${STATE:-}" != "device" ]; then
    echo "Quest が adb に見えません。次を確認してください:" >&2
    echo "  - USB ケーブルでつながっている（データ通信ができるケーブル。充電専用ケーブルは不可）" >&2
    echo "  - ヘッドセットの開発者モードが ON（スマートフォンの Meta Horizon アプリで設定する）" >&2
    echo "  - USB の使用権限（./connect.sh --install-udev を一度実行）" >&2
    exit 1
fi
MODEL="$(adb -s "$SERIAL" shell getprop ro.product.model 2>/dev/null | tr -d '\r')"
echo "ヘッドセットを検出: ${MODEL:-不明} ($SERIAL)"

# --- 3. Wi-Fi でつながっていたら切る（同じヘッドセットが二重につながらないように） ---
if [ "$(count_peers remote)" -gt 0 ]; then
    echo "Wi-Fi の接続を切ります..."
    flatpak run --command=wivrnctl io.github.wivrn.wivrn disconnect >/dev/null 2>&1
fi
# サーバーが次の接続を待ち受けるまで待つ（切った直後や、前の接続の後片付けの間は待ち受けていない）
for _ in $(seq 1 10); do
    [ -n "$(ss -Hltn "sport = :$PORT" 2>/dev/null)" ] && break
    sleep 1
done
if [ -z "$(ss -Hltn "sport = :$PORT" 2>/dev/null)" ]; then
    echo "WiVRn サーバーが接続を待ち受けていません（ポート $PORT）。ダッシュボードで接続中のヘッドセットが無いか確認してください。" >&2
    exit 1
fi

# --- 4. ヘッドセットの localhost:9757 を PC の WiVRn サーバーへ転送する ---
if ! adb -s "$SERIAL" reverse "tcp:$PORT" "tcp:$PORT" >/dev/null; then
    echo "adb reverse に失敗しました。" >&2
    exit 1
fi

# --- 5. WiVRn アプリを USB 経由の接続先で起動する ---
# パッケージ名は入れ方で変わる（Meta Store 版 org.meumeu.wivrn、GitHub 版 org.meumeu.wivrn.github など）
PACKAGES="$(adb -s "$SERIAL" shell pm list packages org.meumeu.wivrn 2>/dev/null | tr -d '\r' | sed -n 's/^package://p')"
if grep -qx "org.meumeu.wivrn" <<<"$PACKAGES"; then
    PKG="org.meumeu.wivrn"
else
    PKG="$(head -n 1 <<<"$PACKAGES")"
fi
if [ -z "$PKG" ]; then
    echo "ヘッドセットに WiVRn アプリが入っていません。Meta Store か、ダッシュボードの「USBでインストール」で入れてください。" >&2
    exit 1
fi
adb -s "$SERIAL" shell am force-stop "$PKG" >/dev/null 2>&1
adb -s "$SERIAL" shell am start -a android.intent.action.VIEW -d "$URI" "$PKG" >/dev/null

# --- 6. つながったか確かめる ---
echo "WiVRn アプリ（$PKG）を起動しました。つながるのを待っています（最大 ${WAIT_CONNECT} 秒）..."
for _ in $(seq 1 "$WAIT_CONNECT"); do
    if [ "$(count_peers local)" -gt 0 ]; then
        echo "USB で接続しました。このまま Assetto Corsa を起動してください。"
        exit 0
    fi
    sleep 1
done
echo "まだつながっていません。ヘッドセットをかぶると接続が始まることがあります。" >&2
echo "初めての Quest なら、ヘッドセットに出る PIN をダッシュボードで入力してペアリングしてください。" >&2
exit 1
