# Assetto Corsa セットアップ手順（Ubuntu 22.04 + RTX 5060Ti）

ホンダエコマイレッジチャレンジで Assetto Corsa をシミュレータとして走行練習することを目的としたセットアップ手順です。  
本来はオリジナルのコースや車両を使用するためのMODの利用には、購入した Steam 版 Assetto Corsa を Windows で実行する必要がありますが、Proton-GE 経由で Linux 上で動作させる手順をまとめています。

---

## 動作確認済み環境

| 項目 | 要件 |
| --- | --- |
| OS | Ubuntu 22.04 LTS |
| GPU | NVIDIA RTX 5060Ti 16GB（推奨スペック大幅超過） |
| RAM | 32GB（最低6GB） |
| ストレージ | 空き50GB以上 |
| Steamアカウント | 購入済みであること |

---

## Step 1: Steam のインストール

```bash
# Steamのインストール
sudo apt update
sudo apt install steam -y

# または Snap 版
sudo snap install steam
```

> **注意**: Steam版のAssetto Corsaのみ MOD に対応しています。

---

## Step 2: Assetto Corsa の購入・インストール

1. Steam を起動し、**Assetto Corsa（App ID: 244210）** を購入
2. **Assetto Corsa Ultimate Edition** を推奨（DLC全込み）
3. Steamライブラリからインストール

---

## Step 3: Proton-GE のインストール

Assetto Corsa は Linux ネイティブ非対応のため、Proton（Wine ベースの互換レイヤー）が必要です。

```bash
# Flatpak 版（推奨: pip3 には protonup-qt パッケージが存在しないため）
flatpak install flathub net.davidotek.pupgui2
```

もしくは手動インストール：

```bash
# 最新リリースを GitHub から取得
# https://github.com/GloriousEggroll/proton-ge-custom/releases
# ダウンロードした .tar.gz を展開して配置

mkdir -p ~/.steam/root/compatibilitytools.d/
tar -xzf GE-Proton*.tar.gz -C ~/.steam/root/compatibilitytools.d/
```

---

## Step 4: Steam で Proton-GE を有効化

1. Steamを再起動
2. ライブラリで **Assetto Corsa** を右クリック → **プロパティ**
3. **互換性** タブを開く
4. 「特定のSteam Playツールの使用を強制する」にチェック
5. ドロップダウンから **GE-Proton（最新版）** を選択
6. ゲームを一度起動（クラッシュしても問題なし、フォルダ構造が生成される）

---

## Step 5: protontricks のインストール

Content Manager の導入に必要です。

```bash
sudo apt install python3-pip python3-venv -y
pip3 install protontricks
```

または Flatpak 版：

```bash
flatpak install flathub com.github.Matoking.protontricks
```

---

## Step 6: Content Manager のインストール

Content Manager（CM）は MOD 管理・ゲーム起動の統合フロントエンドです。

1. [https://acstuff.club/app](https://acstuff.club/app) から `Content Manager.zip` をダウンロード  
   直接ダウンロードの場合は GitHub リリースを使用：

```bash
curl -L -o ~/AssettoCorsaMod_Ubuntu/ContentManager.zip \
  "https://github.com/gro-ove/actools/releases/latest/download/Content.Manager.zip"
unzip ~/AssettoCorsaMod_Ubuntu/ContentManager.zip -d ~/AssettoCorsaMod_Ubuntu/ContentManager/
```

2. ゲームインストールフォルダに配置

```bash
# ゲームフォルダを確認
# Steam → Assetto Corsa 右クリック → 管理 → ローカルファイルを閲覧
# 通常: ~/.steam/steam/steamapps/common/assettocorsa/
# ※ ~/.steam/steam は ~/.local/share/Steam へのシンボリックリンク

cp ~/AssettoCorsaMod_Ubuntu/ContentManager/Content\ Manager.exe \
  ~/.steam/steam/steamapps/common/assettocorsa/
```

3. **Linux 用に重要**: `Content Manager.exe` を `Content Manager Safe.exe` にリネーム

```bash
mv ~/.steam/steam/steamapps/common/assettocorsa/Content\ Manager.exe \
   ~/.steam/steam/steamapps/common/assettocorsa/Content\ Manager\ Safe.exe
```

> `Safe.exe` にリネームすることで CEF のハードウェアアクセラレーションを無効化します（Linux では黒画面になるため必須）。

4. loginusers.vdf のシンボリックリンクを作成（CM が Steam を認識するため）

```bash
# パスは環境に合わせて変更
STEAM_LIB="$HOME/.steam/steam"
COMPAT_DATA="$STEAM_LIB/steamapps/compatdata/244210"

ln -s "$STEAM_LIB/config/loginusers.vdf" \
  "$COMPAT_DATA/pfx/drive_c/Program Files (x86)/Steam/config/loginusers.vdf"
```

5. `AssettoCorsa.exe` をシンボリックリンクに差し替え

```bash
AC_DIR="$HOME/.local/share/Steam/steamapps/common/assettocorsa"
mv "$AC_DIR/AssettoCorsa.exe" "$AC_DIR/AssettoCorsa.exe.bak"
ln -s "Content Manager Safe.exe" "$AC_DIR/AssettoCorsa.exe"
```

> **なぜ起動オプションではなくシンボリックリンクか**: `proton waitforexitandrun "..."` を起動オプション欄に設定する方法は、Steam 2020年以降のバージョンではコマンドの置き換えではなく前置処理として扱われるため機能しない。  
> シンボリックリンクにより Steam が `AssettoCorsa.exe` を起動しようとした際に透過的に CM が起動する。

6. 起動前に自動復元するラッパースクリプトを作成

```bash
cat > ~/.local/bin/ac_launch.sh << 'EOF'
#!/bin/bash
AC_DIR="$HOME/.local/share/Steam/steamapps/common/assettocorsa"
CM_SRC="$HOME/AssettoCorsaMod_Ubuntu/Content Manager.exe"
CM_DST="$AC_DIR/Content Manager Safe.exe"

[ -f "$CM_DST" ] || cp "$CM_SRC" "$CM_DST"

if [ ! -L "$AC_DIR/AssettoCorsa.exe" ]; then
    mv "$AC_DIR/AssettoCorsa.exe" "$AC_DIR/AssettoCorsa.exe.bak" 2>/dev/null || true
    ln -sf "Content Manager Safe.exe" "$AC_DIR/AssettoCorsa.exe"
fi

exec "$@"
EOF
chmod +x ~/.local/bin/ac_launch.sh
```

7. Steam の起動オプションに以下を設定：

```txt
~/.local/bin/ac_launch.sh %command%
```

> **仕組み**: Steam の整合性チェックで `AssettoCorsa.exe` や `Content Manager Safe.exe` が削除・上書きされても、「プレイ」ボタンを押すたびにスクリプトが自動復元してから起動する。

---

## Step 6.5: Content Manager 初回設定

初回起動時に AC ルートフォルダの指定を求められる。

Wine では Linux の `/` が `Z:\` にマッピングされるため、以下のパスを入力：

```txt
Z:\home\<USER>\.local\share\Steam\steamapps\common\assettocorsa
```

### プラグインについて

CM 起動時にプラグインのインストールを促されるが、いずれも任意：

| プラグイン | 用途 | 推奨度 |
| --- | --- | --- |
| 7-Zip | CM 内で `.7z` 形式の MOD を解凍 | 任意 |
| CSP（Custom Shaders Patch） | グラフィック大幅強化 | 任意（後から追加可） |

まず走行確認を優先し、プラグインは後から追加で問題ない。

---

## Step 7: 鈴鹿東コース MOD のインストール

### 方法A: Assetto Corsa Club 経由

1. CM の **Content** → **Tracks** を開く
2. 検索で `Suzuka East` を探す
3. **Download** をクリックしてインストール

### 方法B: 手動インストール（推奨）

1. `rt_suzuka.7z` もしくは `lsa_suzuka_east.rar` をダウンロード（rt_suzuka.7z のほうが精密）
   入手先は[参考リンク](#参考リンク)を参照
2. 解凍して `assettocorsa/content/tracks/` に配置

```bash
# 解凍（7z が必要）
sudo apt install p7zip-full -y
7z x rt_suzuka.7z

# tracks フォルダへ配置
mv rt_suzuka \
  ~/.steam/steam/steamapps/common/assettocorsa/content/tracks/
```

---

## Step 8: モビリティリゾートもてぎ オーバルコース MOD のインストール

> **旧称**: ツインリンクもてぎ（Twin Ring Motegi）。2022年に改名。

### 方法A: Content Manager 内検索

1. CM の **Content** → **Tracks** を開く
2. 検索で `Motegi` または `Twin Ring` を探す
3. **Download** をクリックしてインストール

### 方法B: RaceDepartment / Overtake.gg から手動入手

MOD の配布は [RaceDepartment](https://www.racedepartment.com) または後継サイト [Overtake.gg](https://www.overtake.gg) で行われています。  
いずれも**無料アカウント登録**が必要です。

1. サイトにログイン後、`Twin Ring Motegi` または `Motegi Oval` で検索
2. ダウンロードした `.zip` / `.rar` を展開して `content/tracks/` に配置

### 方法C: 手動インストール（推奨）

1. `tochigi_racing_ring.zip` をダウンロード
   入手先は[参考リンク](#参考リンク)を参照
2. 解凍して `assettocorsa/content/tracks/` に配置

```bash
# 解凍（zip が必要）
sudo apt install unzip -y
unzip tochigi_racing_ring.zip

# tracks フォルダへ配置
mv tochigi_racing_ring \
  ~/.steam/steam/steamapps/common/assettocorsa/content/tracks/
```

> **注意**: MOD によってフォルダ名が異なります（例: `twin_ring_motegi_oval`, `motegi_oval` など）。  
> `content/tracks/` 直下に `ui/` フォルダを含むディレクトリが存在することを確認してください。

---

## Step 9: 走行設定

Content Manager 起動後：

1. **Drive** → **Quick Race** を選択
2. **Track**: 走行するコースを選択
   - 鈴鹿東コース: `Suzuka East Course`
   - もてぎオーバル: `Twin Ring Motegi Oval` または `Motegi Oval`
3. **Car**: 低パワー・軽量な車両を選択（例: Abarth 500 など）
4. **View**: コックピット視点（`F1` キーで切替）
5. **Assists**: ライン表示 ON、TC/ABS は好みで設定

---

## Assetto Corsa Car Tuner の起動

AC の車両パラメータ（エンジン・サスペンション・タイヤ等の `.ini` ファイル）を GUI で編集するツール。

- ダウンロード: [Overtake.gg](https://www.overtake.gg/downloads/assetto-corsa-car-tuner.13946/)（要アカウント）

### Linux での起動方法

GE-Proton をターミナルから直接呼ぶと Ubuntu 22.04 の GLIBC 2.35 が不足してエラーになる。`protontricks-launch` を使うと Steam Linux Runtime コンテナ経由で正しく実行される：

```bash
protontricks-launch --appid 244210 \
  "CarTuner/Assetto Corsa Car Tuner/Assetto Corsa Car Tuner.exe"
```

> AC の Proton prefix（App ID: 244210）を共有するため、.NET 等の依存ランタイムがそのまま利用される。

### 車両ファイルの直接編集（ツール不要）

Car Tuner が編集する対象は AC の車両データ `.ini` ファイルであり、Linux から直接テキストエディタで編集できる：

```bash
# 例: Abarth 500 のエンジン設定
code ~/.local/share/Steam/steamapps/common/assettocorsa/content/cars/abarth500/data/engine.ini
```

主な編集対象ファイル：

| ファイル | 内容 |
| --- | --- |
| `engine.ini` | 最高出力・トルク特性 |
| `suspension.ini` | サスペンション剛性・ジオメトリ |
| `drivetrain.ini` | ギア比・デフ設定 |
| `tyres.ini` | タイヤグリップ・剛性 |

---

## Step 10: Formula Student UCM 2016 の導入

ホンダエコマイレッジチャレンジの車両調整のベースとして使用する電動 FSAE シングルシーター。  
University of Canterbury Motorsport の実車データを元にした AWD 電動 4 モーター単座（作者: Gary Paterson、無料）。

### 入手方法

1. [Overtake.gg](https://www.overtake.gg/downloads/formula-student-ucm-2016.19272/) にアクセス（無料アカウント登録が必要）
2. **Download** ボタンをクリックして `UCM 2016 V0.9.7z` をダウンロード
3. 解凍して `~/AssettoCorsaMod_Ubuntu/` に配置

```bash
sudo apt install p7zip-full -y   # 未導入の場合

7z x "UCM 2016 V0.9.7z" -o"UCM 2016 V0.9"
# → ~/AssettoCorsaMod_Ubuntu/UCM 2016 V0.9/ucm_2016/ が生成される
```

### 配置方法

```bash
# AC の cars フォルダへコピー
mv -r ~/AssettoCorsaMod_Ubuntu/UCM\ 2016\ V0.9/ucm_2016 \
  ~/.steam/steam/steamapps/common/assettocorsa/content/cars/
```

Content Manager 経由でインストールする場合は、CM の **Content** → **Cars** → **Install** からアーカイブを直接指定することもできる。

### 確認手順

1. CM の **Content** → **Cars** で `UCM 2016` が表示されること
2. **Drive** → **Quick Race** → 車両に `UCM 2016` を選択して走行確認

---

## Step 11: ホンダエコマイレッジチャレンジ向け物理調整

UCM 2016 の物理パラメータを、超軽量・超低出力・低空気抵抗というエコマイレッジ車両の特性に合わせる。

### 11-1. data.acd の解凍（ini 編集の前提）

`data.acd` は ini ファイルを圧縮したアーカイブ。編集するにはまず解凍が必要。

**Content Manager の dev mode で解凍（推奨）:**

```txt
CM → Settings → General → `Locate the version number` を10回ダブルクリック → Enable dev apps → ON
CM → Content → Cars → UCM 2016 → 右クリック → Unpack data
```

解凍後に以下のパスに `data/` フォルダが生成される：

```txt
~/.steam/steam/steamapps/common/assettocorsa/content/cars/ucm_2016/data/
```

> **注意**: 解凍後は `data.acd` よりも `data/` フォルダが優先して読み込まれる。元に戻すには `data/` フォルダを削除するか、CM で「Pack data」を実行する。

### 11-2. 各 ini ファイルの調整

| ファイル | パラメータ | 推奨値 | 理由 |
| --- | --- | --- | --- |
| `car.ini` | `[BASIC] TOTALMASS=` | `85` | ドライバー除き30〜35 kg + ドライバー50 kg前後 |
| `car.ini` | `[FUEL] CONSUMPTION=` | `0.001` | 低燃費（小さいほど燃費良、デフォルトは1前後） |
| `engine.ini` | `power.lut`（別ファイル） | 下記参照 | 50cc単気筒相当の超低トルク曲線 |
| `aero.ini` | `[WING_0] CD_GAIN=` | `0.15` | カウル付きプロトタイプの CD ≈ 0.10〜0.15 |
| `drivetrain.ini` | `FINAL_RATIO=` | `11.56` | 超ロングファイナル（低速巡航・高効率） |
| `drivetrain.ini` | `COAST=` | `0` | 空走時にデフロックなし（空走抵抗を最小化） |
| `drivetrain.ini` | `LOCK_N=` | `0` | ニュートラルへのシフトダウンを許可（1速→Nで空走可能） |
| `tyres.ini` | `RADIUS=` | `0.492` | 自転車用タイヤ相当の小径 |

**car.ini の編集例:**

```ini
[BASIC]
TOTALMASS=85        ; kg（ドライバー込み）

[FUEL]
CONSUMPTION=0.001   ; 消費 = rpm × gas × CONSUMPTION / 1000 [L/s]
```

**power.lut の書き換え例（ホンダ GX35 相当・最大出力 1 kW 級）:**

```txt
0|0
1000|0.5
2000|1.2
3000|1.8
4000|2.0
5000|1.9
6000|1.5
7000|0.8
```

左列: RPM、右列: 後輪トルク（Nm）。実車の測定値があればそれを優先して入力する。

```bash
# power.lut のパス
~/.steam/steam/steamapps/common/assettocorsa/content/cars/ucm_2016/data/power.lut
```

### 11-3. CSP 拡張物理（オプション）

CSP（Custom Shaders Patch）が導入済みで、負荷依存の燃料消費モデルが必要な場合：

`car.ini` の `[HEADER]` セクションに追加：

```ini
[HEADER]
VERSION=extended-2
```

`engine.ini` に追加：

```ini
[FUEL_CONSUMPTION]
THERMAL_EFFICIENCY=0.28     ; 熱効率（0.28〜0.35、高いほど燃費良）
FUEL_LHV=43                 ; 低位発熱量 MJ/kg（ガソリン）
```

`THERMAL_EFFICIENCY_LUT` を設定すれば運転点ごとの熱効率マップ（BSFC マップ相当）も再現できる。`LOG_FUEL_FLOW=1` を追加するとログファイルに瞬時流量が記録される。

### 11-4. 調整の確認手順

1. CM で UCM 2016 を選択し走行 → 極端に軽く・遅い挙動になることを確認
2. `TOTALMASS` が小さすぎるとサスペンションが暴れる → `suspensions.ini` の `SPRING_RATE` も合わせて下げる
3. `CD_GAIN` を変えてもスピードが変わらない場合は `aero.ini` の `WING_0` セクションの `CHORD` / `SPAN` も確認する

---

## UCM 2016 EMC MOD 適用済みパラメータ一覧

`ucm_2016_EMC_MOD` として適用した設定値の記録。設定ファイルのコピーはローカル限定で `~/AssettoCorsaMod_Ubuntu/ucm_2016_EMC_MOD_settings/` に保存済み。

> **注意**: Assetto Corsa の設定ファイル共有は禁止されているので、 GitHub では ini ファイルの内容を表形式で記録するに留める。

### car.ini

| パラメータ | 適用値 | 元の値 | 理由 |
| --- | --- | --- | --- |
| `TOTALMASS` | 85 kg | 288 kg | ドライバー込み実車重量 |
| `INERTIA` | 0.405, 0.354, 0.862 | 1.372, 1.200, 2.923 | 車重比（85/288=0.295）でスケール |
| `FUEL CONSUMPTION` | 0.0010 | 0.0010 | 低燃費設定 |

### drivetrain.ini

| パラメータ | 適用値 | 元の値 | 理由 |
| --- | --- | --- | --- |
| `FINAL` | 11.56 | 11.56 | 実車 RPM-速度データから 23.0 に変更予定 |
| `COAST` | 0 | 0.25 | 空走時のデフロック解除（空走抵抗最小化） |
| `LOCK_N` | 0 | 1 | ニュートラルへのシフトダウンを許可 |

> **実車 RPM-速度対応（参考）:**
>
> | RPM | 速度 |
> | --- | --- |
> | 2000 | 16.14 km/h |
> | 3000 | 24.21 km/h |
> | 4000 | 32.28 km/h |
> | 5000 | 40.34 km/h |
> | 6000（リミット） | 48.4 km/h |
>
> FINAL=23.0 にすると実車と一致する（現在は元の 11.56 のまま）。

### suspensions.ini（TOTALMASS=85kg 向け、スケール係数 0.295）

| パラメータ | 適用値 | 元の値 |
| --- | --- | --- |
| ARB FRONT | 36000 | 122400 |
| ARB REAR | 16000 | 54720 |
| FRONT SPRING_RATE | 11500 | 38800 |
| FRONT DAMP_BUMP | 740 | 2500 |
| FRONT DAMP_REBOUND | 860 | 2900 |
| FRONT BUMP_STOP_RATE | 27000 | 90000 |
| REAR SPRING_RATE | 17000 | 57300 |
| REAR DAMP_BUMP | 870 | 2950 |
| REAR DAMP_REBOUND | 1000 | 3400 |
| REAR BUMP_STOP_RATE | 30000 | 100000 |
| HUB_MASS（前後） | 7 | 24 |

### tyres.ini

| パラメータ | 適用値 | 元の値 | 理由 |
| --- | --- | --- | --- |
| `RATE` | 25000 | 112081 | タイヤ剛性を車重に合わせてスケール |
| `DAMP` | 1200 | 500 | アンスプラング系を過減衰（ζ≈1.4）に |
| `FZ0` | 210 | 1200 | 1輪あたり静荷重（85×9.81/4≈208 N） |
| `ANGULAR_INERTIA` | 0.05 | 0.16 | タイヤ回転慣性を縮小 |

### engine.ini

| パラメータ | 適用値 | 元の値 | 理由 |
| --- | --- | --- | --- |
| `LIMITER` | 6000 rpm | 1818 rpm | 実車レブリミット |
| `RPM_THRESHOLD` | 6200 rpm | 2000 rpm | ダメージ閾値を実車に合わせる |
| `COAST TORQUE` | 1 Nm | 10 Nm | エンジンブレーキをほぼゼロに |

### ERS（電動モーター）

UCM 2016 はERS（電動モーター）が唯一の動力源。エコマイレッジ向けに以下の方針で設定：

| ファイル | 変更内容 |
| --- | --- |
| `ers_torque_rear.lut` | 0〜6000 rpm で 35 Nm 一定（後輪のみ・1kW 相当） |
| `ers_torque_front.lut` | 全値 0（前輪モーター無効） |
| `ers_torque_rear_coast.lut` | 全値 0（コースト回生なし） |
| `ers_gas_front_0.lut` | 全値 0（前輪ERS無効） |
| `ers_gas_rear_0.lut` | GAS=0 → 0（回生なし）/ GAS=1 → 1.0 |
| `ctrl_ers_front_0.ini` | `DOWN_LIMIT=-1.0` → `0.0`（前輪回生禁止） |
| `ers.ini` | `MAX_KJ_PER_LAP=10000000000000`（バッテリー制限なし） |

### power.lut（エンジン補助トルク）

```txt
0|0
1000|0.5
2000|1.2
3000|1.8
4000|2.0
5000|1.9
6000|1.5
7000|0.8
```

実車のエンジントルク実測値があれば置き換える。

---

## スクリーンショット

CM（Content Manager）で撮影したスクリーンショットは、Proton の仮想ドライブ内に保存される。

**保存先（Ubuntu のパス）:**

```txt
~/.local/share/Steam/steamapps/compatdata/244210/pfx/drive_c/users/steamuser/Documents/Assetto Corsa/screens/
```

**CM 上のパス（参考）:**

```txt
C:\users\steamuser\Documents\Assetto Corsa\screens\
```

アクセスしやすくするため、`~/AssettoCorsaMod_Ubuntu/screens` にシンボリックリンクを作成済み：

```bash
ln -s "$HOME/.local/share/Steam/steamapps/compatdata/244210/pfx/drive_c/users/steamuser/Documents/Assetto Corsa/screens" \
  "$HOME/AssettoCorsaMod_Ubuntu/screens"
```

以降は `~/AssettoCorsaMod_Ubuntu/screens/` から直接ファイルマネージャやコマンドでアクセスできる。

---

## トラブルシューティング

### ゲームが起動しない

```bash
# compatdata プレフィックスを削除して再構築
rm -rf ~/.steam/steam/steamapps/compatdata/244210/pfx
# → Steamから再度起動して初期化させる
```

### launcher.ini を編集した後に起動しなくなった

```bash
# バックアップから復元
cp ~/.steam/steam/steamapps/common/assettocorsa/launcher.ini.bak \
   ~/.steam/steam/steamapps/common/assettocorsa/launcher.ini
```

> **重要**: `launcher.ini` を手動編集する場合は必ず事前にバックアップを取ること。

### Content Manager で画像が表示されない

CM の **Settings** → **Content** → **Use AC root to load files** を有効化する。

### ステアリングホイールが認識されない

```bash
# デバイス確認
ls /dev/input/js*

# udev ルール設定（Logicool G29の例）
sudo apt install joystick -y
jstest /dev/input/js0
```

---

## 参考リンク

| リソース | URL |
| --- | --- |
| ProtonDB (AC 動作報告) | https://www.protondb.com/app/244210 |
| Proton-GE GitHub | https://github.com/GloriousEggroll/proton-ge-custom |
| Content Manager | https://acstuff.club/app |
| shinのmodについてなんかかく 鈴鹿サーキット | https://www.shinacmod.com/assetto-corsa-track-mod-list-suzuka/ |
| 鈴鹿東コース MOD情報 | https://ac.totsugeki.com/post-17926/ |
| もてぎ MOD（Overtake.gg） | https://www.overtake.gg （要アカウント・`Motegi`で検索） |
| assettocorsamods.io Tochigi Racing Ring（モビリティリゾートもてぎ） | https://assettocorsamods.io/tracks/tochigi_racing_ring/ |
| AC Car Tuner | https://www.overtake.gg/downloads/assetto-corsa-car-tuner.13946/ |
| Linux向けセットアップスクリプト | https://github.com/sihawido/assettocorsa-linux-setup |

---

## 操作デバイス推奨

| デバイス | 備考 | 使用済み |
| --- | --- | :-: |
| Logicool G29 | コスパ良好、Linux対応実績あり | |
| Thrustmaster T300RS | FFB品質が高い | |
| ゲームパッド（DS4/Xbox） | とりあえず動作確認用に可 | &check; |
| キーボード | コースレイアウト把握のみなら可 | |

---

*作成日: 2026-06-28*
