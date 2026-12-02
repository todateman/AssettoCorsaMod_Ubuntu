# Thrustmaster T248 + 49インチディスプレイでのプレイ

ハンドルコントローラー Thrustmaster T248 と、外部ディスプレイ（49インチ・HDMI 接続）の組み合わせでプレイするためのプリセット。

| 項目 | 内容 |
| --- | --- |
| ハンコン | Thrustmaster T248（PC モード、USB ID `044f:b696`）＋付属の3ペダル |
| ディスプレイ | 49インチ（1085mm × 610mm、HDMI-0）。3840x2160 / 59.94Hz で表示 |
| FFB ドライバ | [hid-tmff2](https://github.com/Kimplul/hid-tmff2)（タグ 0.83）。Linux 標準のドライバでは FFB が出ない |

## 手順

```bash
cd ~/AssettoCorsaMod_Ubuntu/t248

# 1. FFB ドライバを入れる（初回だけ。sudo のパスワードを聞かれる。途中で USB の挿し直しを求められる）
./install_ffb_driver.sh

# 2. 操作設定を適用し、起動スクリプトを ~/.local/bin に置く（Content Manager は終了しておく）
./install.sh

# 状態の確認だけ（ハンコンのモード・ドライバ・FFB・ディスプレイ）
./install.sh --check
```

3. Steam → Assetto Corsa → プロパティ → 起動オプションを次にする。

```text
~/.local/bin/ac_launch_t248.sh %command%
```

4. Steam の「プレイ」で起動すると、49インチが 4K の主ディスプレイに切り替わり、AC は全画面でそこに表示される。Content Manager を終了すると、画面の配置・解像度と映像設定は元に戻る。

> **VR やモニター1枚でのプレイに戻すとき**: 起動オプションを `ac_launch_vr.sh` / `ac_launch.sh` に戻す。操作設定（ハンコンの割り当て・FFB）はそのままで使える。`ac_launch_t248.sh` は終了時に映像設定（VR 用の `CAMERA MODE=OPENVR` を含む）を元に戻すので、VR へ切り替えるときに Content Manager で設定し直す必要はない。VR で視点がずれたら、ハンコンの OPTIONS ボタンで再センタリングする。

## プリセットの中身

### 操作設定（`controls_t248.ini`）

`install.sh` は、今の `controls.ini` にこのファイルのキーだけを書き込む。キーボードの割り当てなど、ほかの設定は残る。初回の適用前の設定は `controls.ini.before_t248` に退避する。Content Manager の「Settings → Assetto Corsa → Controls」のプリセット一覧にも「Thrustmaster T248」として追加する。

| 操作 | Linux の入力 | AC の割り当て |
| --- | --- | --- |
| ハンドル | `ABS_X`（0〜65535、右で増える） | AXLE 0、回転角 900° |
| アクセル | `ABS_RZ`（0〜1023、離すと最大） | AXLE 5、MIN=1 / MAX=-1（反転） |
| ブレーキ | `ABS_Y`（同上） | AXLE 1、反転、GAMMA 2.4 |
| クラッチ | `ABS_THROTTLE`（同上） | AXLE 6（スライダー）、反転 |
| シフトアップ | 右パドル `BTN_THUMB` | BUTTON 1 |
| シフトダウン | 左パドル `BTN_TRIGGER` | BUTTON 0 |
| 視点の切り替え（F1 と同じ） | 右側のひし形の上（PS 版の △）`BTN_THUMB2` | BUTTON 2 |
| 左を見る（押している間） | 右側のひし形の左（□）`BTN_TOP` | BUTTON 3 |
| 右を見る（押している間） | 右側のひし形の右（○）`BTN_TOP2` | BUTTON 4 |
| 振り返り（押している間） | 右側のひし形の下（×）`BTN_PINKIE` | BUTTON 5 |
| VR の視点の再センタリング | 中央付近右側の OPTIONS `BTN_BASE2` | BUTTON 7 |

FFB は T248（ギアとベルトの組み合わせ）向けに、全体の強さ 90%、最小の力 5%、縁石 30%・路面 30%・ABS 25%、スリップ 0%。CSP のソフトロック（車ごとの切れ角の端でハンドルを止める）を有効にする。

### 表示（`display.conf` と `ac_launch_t248.sh`）

起動スクリプトは、AC の起動中だけ次のように切り替え、終了したら元に戻す。

- 49インチ（接続中で物理サイズが最大のディスプレイ）を主ディスプレイにし、`MODE` / `RATE` の解像度にする。ほかの画面は点けたまま、49インチをその右に置く
- `video.ini` を全画面・同じ解像度・垂直同期ありにする（VR 用の `CAMERA MODE=OPENVR` も、終了時に元へ戻る）
- 車載視点の縦の視野角（FOV）を、画面の高さ（610mm）と視距離（`DISTANCE_CM`）から計算する。既定の 100cm で 33.9°

| 設定 | 既定値 | 説明 |
| --- | --- | --- |
| `OUTPUT` | `auto` | 表示先の出力名（例: `HDMI-0`） |
| `MODE` / `RATE` | `3840x2160` / `59.94` | 重いときは `2560x1440` / `59.95` や `1920x1080` / `60` |
| `VSYNC` | `1` | 垂直同期 |
| `DISTANCE_CM` | `100` | 目から画面までの距離。実寸を測って入れると距離感が合う（80cm なら 41.7°、120cm なら 28.5°） |
| `OTHER_DISPLAYS` | `keep` | `off` にするとプレイ中はほかの画面を消す |
| `AUDIO_SINK` | 空 | 49インチのスピーカーで鳴らすなら `alsa_output.pci-0000_06_00.1.hdmi-stereo` |

起動スクリプトのログは `/run/user/<uid>/ac_launch_t248.log` に残る。

## 割り当ての確認方法

軸とボタンの番号は、`evtest` でハンコンを1つずつ操作して確かめた。

```bash
evtest /dev/input/by-id/usb-Thrustmaster_Thrustmaster_Racing_Wheel_FFB-event-joystick
```

ボタンは Event code の小さい順に番号が付く（`BTN_TRIGGER` 288〜303 → BUTTON 0〜15、`BTN_TRIGGER_HAPPY1` 704〜713 → BUTTON 16〜25）。ほかのボタンを割り当てたいときは、evtest で押したボタンの Event code からこの規則で番号を出し、`controls_t248.ini` に書いて `./install.sh` をもう一度実行する。

Proton（Wine）は Linux の軸を `X, Y, Z, RX, RY, RZ, THROTTLE, RUDDER` の順に DirectInput の `X, Y, Z, Rx, Ry, Rz, スライダー0, スライダー1` へ並べるので、AC の AXLE 番号は evtest の Event code（0〜7）と同じになる。Content Manager でアクセルを踏んで割り当てたときも AXLE 5 になることを確かめた。

## FFB ドライバについて

- Linux 標準の `hid-generic` は T248 の FFB に対応していない（`/proc/bus/input/devices` の `EV=` に FF のビット 21 が立たない）。`install_ffb_driver.sh` で hid-tmff2 を DKMS で入れると、カーネル更新時にも自動で作り直される
- hid-tmff2 タグ 0.83 の `dkms/dkms-install.sh` は、版数（0.83）と `dkms.conf` の版数（0.82）が食い違っている。`install_ffb_driver.sh` は `dkms.conf` の版数で登録する
- ハンドルの回転角の既定値はドライバ側で 900°。ゲインなどを変えたいときは [Oversteer](https://github.com/berarma/oversteer) を使う
- 外すとき: `./install_ffb_driver.sh --remove`

## 注意

- T248 は最初に `044f:b66d`（T300RS の PS4 モードと同じ ID）で認識され、その後 `044f:b696`（PC モード）に変わったことがある。プリセットは PC モード（b696）用なので、`./install.sh --check` で b66d と出たら USB を挿し直す
- 操作設定を外すとき: `./install.sh --remove`（controls.ini を適用前に戻し、プリセットと起動スクリプトを消す）
