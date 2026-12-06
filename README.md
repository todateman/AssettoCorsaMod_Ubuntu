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
mkdir -p ~/.local/bin
cp ~/AssettoCorsaMod_Ubuntu/ac_launch.sh ~/.local/bin/ac_launch.sh
chmod +x ~/.local/bin/ac_launch.sh
```

`ac_launch.sh` は起動のたびに次のことをしてから Content Manager を起動する。

- `AssettoCorsa.exe` のシンボリックリンクと `Content Manager Safe.exe` を復元する
- `video.ini` の表示モードを通常（`[CAMERA] MODE=DEFAULT`）に戻す。VR で遊んだ後は `MODE=OPENVR` が残り、そのままだと AC が VR の初期化で止まって走行画面に進まないため
- CSP の起動エラー対策の環境変数を付ける（トラブルシューティングの「起動時に「Custom Shaders Patch … Failed to patch Assetto Corsa」のウィンドウが出る」を参照）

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

## Step 12: HUROSIKI 専用車両 MOD（実走ログから生成）

UCM 2016 の流用ではなく、HUROSIKI の仕様書と、もてぎオーバルの実走ログから生成した専用車両 `emc_hurosiki` を使う方法。
前2輪・後1輪の寸法、加速・惰行・燃費（実測 1150 km/L）を再現する。

```bash
cd ~/AssettoCorsaMod_Ubuntu/hurosiki
./install.sh --build
```

Content Manager で車両 **HUROSIKI (Honda Eco Mileage Challenge)**、コース **Tochigi Oval** を選んで走行する。
同定方法・AC 内での合わせ込み手順・実車との違いは [hurosiki/README.md](hurosiki/README.md) を参照。

## Step 13: スーパーマイレッジカーチャレンジ広島のコース

```bash
cd ~/AssettoCorsaMod_Ubuntu/hiroshima
./install.sh --build
```

コースの根拠・仮定・TreCorsa での景観追加は [hiroshima/README.md](hiroshima/README.md) を参照。

## Step 14: ホンダエコマイレッジチャレンジ もてぎ 西コース・逆走

Step 8 のもてぎ MOD（`tochigi_racing_ring`）の西コースを、大会と同じ反時計回りにしたコース（`emc_motegi_west`）を作る。MOD のファイルは変更しない。

```bash
cd ~/AssettoCorsaMod_Ubuntu/motegi
./install.sh
```

Content Manager でコース **Motegi West Course - Reverse (Eco Mileage)** を選んで走行する。スタート・ゴールの位置の根拠、走行支援の設定、MOD の利用条件は [motegi/README.md](motegi/README.md) を参照。

## Step 15: ホンダエコマイレッジチャレンジ 鈴鹿 東コース

Step 7 の鈴鹿 MOD（`rt_suzuka`）の東コースに、大会と同じスタート（ピットレーンの中）・ゴール・燃費の良い走行ラインを付けたコース（`emc_suzuka_east`）を作る。MOD のファイルは変更しない。

```bash
cd ~/AssettoCorsaMod_Ubuntu/suzuka
./install.sh
```

Content Manager でコース **Suzuka East Course (Eco Mileage)** を選んで走行する。スタート・ゴールの位置の根拠、走行ライン、走行支援の設定、MOD の利用条件は [suzuka/README.md](suzuka/README.md) を参照。

もてぎ（Step 14）と鈴鹿の走行ライン（AI ライン）は、どちらも `tools/emc_line.py` で求める。縁石を踏まず、「1 周の距離 ＋ 旋回の抵抗」が最小になるラインで、公式の周長には合わせない。

規定周回数の確認走行を録画し、走行支援の表示を重ねた動画（全編・短縮版）を作って YouTube（限定公開）と OneDrive に送る手順は [docs/upload_videos.md](docs/upload_videos.md) を参照。認証情報と共有リンクはリポジトリに入れない。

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

## VR（Meta Quest 3S + WiVRn）での実行

WiVRn（Flatpak版、`io.github.wivrn.wivrn`）が Linux 側の OpenXR ランタイムとしてセットアップ済みであることを前提とした手順。  
Quest 3S 側は既に WiVRn アプリとペアリング済みであることを確認済み（`~/.var/app/io.github.wivrn.wivrn/config/wivrn/known_keys.json` に登録あり）。

### 仕組み

Assetto Corsa は 2014 年リリースのタイトルで、VR API は **OpenVR（SteamVR）または Oculus SDK のみ**に対応しており、OpenXR をネイティブにはサポートしていない。  
CSP（Custom Shaders Patch）を導入してもレンダラー自体のVR APIは変わらない。

そこで **xrizer**（WiVRn の Flatpak に公式同梱されている OpenVR 互換レイヤー）を挟み、AC の OpenVR 呼び出しを OpenXR ランタイム（WiVRn）へブリッジする。

```text
Assetto Corsa (OpenVR呼び出し)
   → xrizer (vrclient.so)
   → OpenXR ランタイム = WiVRn (libopenxr_wivrn.so)
   → Quest 3S（Wi-Fi または USB ケーブル経由でストリーミング表示）
```

Proton 側は GE-Proton に含まれる「wineopenvr」パッチ（VR_OVERRIDE 環境変数でSteamVRを介さず任意のOpenVRランタイムを指定できる機能）を利用する。  
動作確認済みバージョン: `GE-Proton11-1`。

> **サードパーティ製 OpenComposite は使っていない**: 当初 [OpenComposite](https://gitlab.com/znixian/OpenOVR)（GitLab CI の非公式ビルド）を試したが `Failed to enumerate XR extensions: -13` で初期化に失敗した。WiVRn の Flatpak には動作確認済みの xrizer が同梱されており（`~/.config/openvr/openvrpaths.vrpath` が自動でこれを指すよう設定される）、そちらに切り替えて解決した。

### セットアップ済みの内容

必要なファイルは次のとおり。xrizer と WiVRn ランタイムのバイナリは、WiVRn の配布物（GPL-3.0）の複製で、環境ごとのバージョンに合わせる必要があるため**リポジトリには含めていない**。クローンしたあと、下の「複製のコマンド」で用意する：

| 項目 | 内容 |
| --- | --- |
| xrizer本体 | `~/AssettoCorsaMod_Ubuntu/xrizer/`（WiVRn Flatpak 同梱版をホームディレクトリへコピー） |
| WiVRnランタイムのコピー | `~/AssettoCorsaMod_Ubuntu/wivrn_openxr_runtime/`（`libopenxr_wivrn.so` 等をFlatpak配下からホームディレクトリへコピー） |
| WiVRn絶対パスjson | `~/AssettoCorsaMod_Ubuntu/wivrn_absolute_runtime.json`（上記コピー先を絶対パスで指す） |
| VR専用起動ラッパー | `~/.local/bin/ac_launch_vr.sh`（`~/AssettoCorsaMod_Ubuntu/ac_launch_vr.sh` と同一内容） |

**なぜFlatpak配下のファイルを直接指さないか**: `library_path` を `/var/lib/flatpak/app/io.github.wivrn.wivrn/.../libopenxr_wivrn.so` に直接向けても、Steam Linux Runtime（pressure-vessel）のサンドボックス内でファイルの依存関係解決が不安定だったため、`libopenxr_wivrn.so` / `libmonado_wivrn.so` / `xrizer` 一式を `$HOME` 配下にコピーして使っている（依存関係はいずれも標準の共有ライブラリのみで、Flatpakランタイム固有の依存はないため単純コピーで動作する）。

**`wivrn_absolute_runtime.json` を `~/.config/openxr/1/` に置いてはいけない**: これが最大のハマりどころだった。`PRESSURE_VESSEL_IMPORT_OPENXR_1_RUNTIMES=1` を指定すると、pressure-vessel は `~/.config/openxr/1/` ディレクトリ全体を **空の tmpfs で置き換えて隠し**、その内容を元にコンテナ内の別の場所（`overrides/etc/xdg/openxr/1/`）へ絶対パス版のマニフェストを自動生成する。このため `XR_RUNTIME_JSON` で指すファイルを `~/.config/openxr/1/` の中に置くと、コンテナ内でそのディレクトリごと消えてしまい `failed to open ...active_runtime.json` エラーになる（実際に `PRESSURE_VESSEL_VERBOSE=1` でこの動作をログから確認した）。`~/AssettoCorsaMod_Ubuntu/` など `~/.config/openxr/1/` 以外の場所に置くこと。

**WiVRn が更新されたら複製し直す必要がある**: 古い複製のままだと新しい WiVRn サーバーにつながらず、xrizer のログに `ERROR_RUNTIME_UNAVAILABLE` が出て VR に映らない（2026-12 に Flatpak の自動更新で 26.11 になったときに実際に起きた）。`ac_launch_vr.sh` は起動のたびに Flatpak 側と1ファイルずつ比べ、違っていれば AC を起動する前に自動でコピーし直す（システム全体の Flatpak と `~/.local/share/flatpak` のどちらでもよい）。

複製のコマンド（クローン直後に実行する。WiVRn の更新後は上記のとおり `ac_launch_vr.sh` が自動で行う）：

```bash
mkdir -p "$HOME/AssettoCorsaMod_Ubuntu/wivrn_openxr_runtime" "$HOME/AssettoCorsaMod_Ubuntu/xrizer"
cp -aL "/var/lib/flatpak/app/io.github.wivrn.wivrn/x86_64/stable/active/files/lib/wivrn/." \
  "$HOME/AssettoCorsaMod_Ubuntu/wivrn_openxr_runtime/"
cp -aL "/var/lib/flatpak/app/io.github.wivrn.wivrn/x86_64/stable/active/files/xrizer/." \
  "$HOME/AssettoCorsaMod_Ubuntu/xrizer/"
```

### Step VR-1: WiVRnのセットアップ

<https://github.com/WiVRn/WiVRn> を参照

1. WiVRn をインストール

```bash
flatpak install flathub io.github.wivrn.wivrn
```

2. ファイアウォールの設定

```bash
# Avahi用ポート開放
sudo ufw allow 5353/udp
# WiVRn用ポート開放
sudo ufw allow 9757

# 設定の再読み込み（有効化）
sudo ufw reload
```

### Step VR-2: Steam 起動オプションを VR 用ラッパーに切り替える

VR でプレイする時だけ、Steam の起動オプションを通常用から VR 用に切り替える。

1. Steam ライブラリ → **Assetto Corsa** を右クリック → **プロパティ** → **一般**
2. 起動オプションを以下に変更：

```txt
~/.local/bin/ac_launch_vr.sh %command%
```

> **注意**: デスクトップでの通常プレイに戻す時は `~/.local/bin/ac_launch.sh %command%` に戻すこと。`ac_launch_vr.sh` は VR_OVERRIDE 等の環境変数を常時付与するため、VR を使わない時は通常版を使う。

`ac_launch_vr.sh` が設定する環境変数：

| 変数 | 役割 |
| --- | --- |
| `VR_OVERRIDE` | xrizer のパスを指定し、Proton の wineopenvr にSteamVRの代わりとして使わせる |
| `XR_RUNTIME_JSON` | xrizer が使う OpenXR ランタイム定義（WiVRnを絶対パスで指定。`~/.config/openxr/1/` 以外に置くこと） |
| `PRESSURE_VESSEL_FILESYSTEMS_RW` | Steam Linux Runtime（pressure-vessel）のサンドボックスに WiVRn の IPC ソケット（`/run/user/<uid>/wivrn/comp_ipc`）へのアクセスを許可 |
| `PRESSURE_VESSEL_IMPORT_OPENXR_1_RUNTIMES` | pressure-vessel に対しホストの OpenXR ランタイム定義を取り込むよう指示 |

### Step VR-3: Content Manager で VR レンダリングモードを設定

1. Content Manager → **Settings** → **Assetto Corsa** → **Video**
2. **Rendering Mode** を **OpenVR** に設定（`ac_launch_vr.sh` が起動のたびに `video.ini` を `[CAMERA] MODE=OPENVR` に書き換えるので、通常は手で切り替えなくてよい。`ac_launch.sh` は逆に `DEFAULT` へ戻す）
   > xrizer は OpenVR API をフックする仕組みのため、「Oculus Rift」ではなく「OpenVR」を選ぶ（Oculus Rift モードは Windows 版 Oculus Runtime 直結でLinuxでは機能しない）。

CSP の VR Tweaks（推奨設定）：

1. Content Manager → **Settings** → **Custom Shaders Patch** → **VR (Mode Tweaks)**
2. **Single Pass Stereo** を有効化（CPU負荷軽減、特に低スペックCPUで推奨）

### Step VR-4: WiVRn を起動し Quest 3S を接続

1. デスクトップで WiVRn ダッシュボードを起動（アプリランチャーから、または `flatpak run io.github.wivrn.wivrn`）
2. **Running** トグルが ON になっていることを確認（ダッシュボードを閉じるとサーバーも停止するので、プレイ中は開いたままにする）
3. Quest 3S を装着し WiVRn アプリを起動 → PC名を選んで接続（ペアリング済みなら PIN 入力は不要のはず）

Wi-Fi で映像がカクつく場合は、次の Step VR-4.5 の USB 有線接続に切り替える。

### Step VR-4.5: USB ケーブルで有線接続する（カクつき対策・推奨）

Wi-Fi 接続では、電波の混み具合で映像が時々カクつく。Windows では Meta Horizon Link（Link ケーブル）で有線接続できるが、Meta Horizon Link は Windows 専用で Ubuntu では使えない。代わりに **WiVRn の USB 接続**を使う。

#### USB 接続の仕組み

`adb reverse` で、ヘッドセットの `localhost:9757` を PC の WiVRn サーバー（ポート 9757）へ USB ケーブル越しに転送し、ヘッドセットの WiVRn アプリを `wivrn+tcp://127.0.0.1:9757` を接続先に指定して起動する。映像・トラッキング・音声はすべて USB ケーブルの中を通るので、Wi-Fi の影響を受けない。

```text
WiVRn サーバー (PC :9757)
   ⇄ adb reverse（USB ケーブル）
   ⇄ Quest 3S の localhost:9757 ← WiVRn アプリ（wivrn+tcp://127.0.0.1:9757）
```

WiVRn ダッシュボードの「USBで接続する」ボタンも同じ処理をしている。`quest_usb/connect.sh` はそれをコマンドで行い、つながらないときに原因（USB デバッグの未許可、udev ルールが無い、アプリが入っていない等）を表示する。

> WiVRn 26.9 以降には、adb を使わずに USB を仮想ネットワーク（USB Ethernet）として使う「Native USB mode」もある。ただし、ホスト側の NetworkManager の設定が必要なことと、Flatpak 版で使えるかがはっきりしないことから、ここでは公式 README に手順がある adb 方式を使っている。

#### 準備（最初に一度だけ）

1. **ヘッドセットの開発者モードを ON にする**（adb を使うために必要）
   1. <https://developers.meta.com/horizon/> に Meta アカウントでログインし、開発者の組織（Organization）を作る（無料）
   2. スマートフォンの **Meta Horizon アプリ** → **デバイス** → Quest 3S → **ヘッドセットの設定** → **開発者モード** を ON
   3. ヘッドセットを再起動する
2. **adb を入れる**

   ```bash
   sudo apt install adb
   ```

3. **Quest 用の udev ルールを入れる**: Ubuntu の `adb` パッケージに付いてくる udev ルール（`/lib/udev/rules.d/51-android.rules`）には Quest（USB ベンダー ID `2833`）が載っていない。このままだと `adb devices` に `no permissions` と出て使えないので、ルールを追加する（中身は [quest_usb/51-meta-quest.rules](quest_usb/51-meta-quest.rules)）。

   ```bash
   ~/AssettoCorsaMod_Ubuntu/quest_usb/connect.sh --install-udev
   ```

4. **USB ケーブルでつなぎ、USB デバッグを許可する**: データ通信ができる USB 3 のケーブル（Link ケーブルや USB-C 3.x のケーブル。充電専用は不可）で、PC の USB 3 ポート（青いポートや USB-C）とつなぐ。ヘッドセットをかぶると「USB デバッグを許可しますか？」と出るので、**「このコンピューターから常に許可」にチェックして「許可」**を押す。

   ```bash
   adb devices -l   # 「device」と出れば OK（「unauthorized」なら上の許可がまだ）
   lsusb -t         # Quest の行が 5000M 以上なら USB 3 でつながっている（480M なら USB 2）
   ```

#### 毎回の接続手順

1. WiVRn ダッシュボードを起動し、**Running** を ON にする（Step VR-4 と同じ）
2. Quest 3S を USB ケーブルで PC につなぐ
3. 次を実行する（またはダッシュボードの「**USBで接続する**」ボタンを押す）

   ```bash
   ~/AssettoCorsaMod_Ubuntu/quest_usb/connect.sh
   ```

   Wi-Fi でつながっていた場合は、いったん切ってから USB でつなぎ直す。「USB で接続しました」と出たら、Step VR-5 と同じように Assetto Corsa を起動する（起動オプションの `ac_launch_vr.sh` はそのままでよい）。

- ケーブルを挿すたびに自動でつなぎたい場合は、ダッシュボードの「**USBにて自動接続**」を ON にする。
- Wi-Fi の接続に戻すときは `~/AssettoCorsaMod_Ubuntu/quest_usb/connect.sh --off` を実行し、ヘッドセットの WiVRn アプリから PC を選んでつなぎ直す。
- USB 接続中も、ヘッドセットは USB から充電される（給電が消費に追いつかず、長時間だとバッテリーは減ることがある）。
- adb reverse の転送は PC 内の通信（127.0.0.1）なので、ファイアウォール（ufw）の設定は不要。

### Step VR-5: Assetto Corsa を起動

1. Steam の「プレイ」ボタンで起動（Step VR-1 の起動オプションが有効な状態で）
2. Content Manager が Quest 3S のヘッドセット内に表示されるはず。表示されない場合は一旦デスクトップ側の Content Manager 画面で **Drive** → コースと車両を選択 → VR 起動ボタンで開始
3. 初回は必ずシングルプレイ（Quick Race等）でVR表示とトラッキングが正常か確認してからサーバー等に進む

### Step VR-6: 視点の再センタリング

VR起動直後は視点の位置がコックピットとズレていることがある（例: 運転席の左右どちらかにオフセットした状態で表示される）。これは異常ではなく、単に視点の基準がリセットされていないだけ。

コックピットで正面を向いた状態で **Ctrl + Space** を押すと、その場でヘッドセットの位置・向きを基準としてビューが再センタリングされる。

- ホイールコントローラーを使っている場合、Content Manager の Controls 設定で任意のボタンに「recenter view in VR」を割り当てておくと、走行中いつでもワンボタンで再センタリングできて便利。
- それでもズレが残る場合は、VR内でマウスカーソルを画面右端に寄せて出てくるアプリ一覧からヘルメットアイコンのアプリを開き、座席位置（前後・左右・上下オフセット）を手動調整する。

### Step VR-7: 音声を Quest 3S から出力する

デフォルトのままだと AC の音声は PC 本体のスピーカーから出て、Quest 3S 側は無音になる。これは Wine が使う音声サーバーと WiVRn の音声出力（`wivrn.sink`）が別々のシステムに分かれていることが原因。

#### 背景: なぜ標準では鳴らないか

このマシンには**従来型の PulseAudio デーモン**と **PipeWire** が両方インストールされていた（`pipewire-pulse` が未導入で、`/run/user/<uid>/pulse/native` を本物の `pulseaudio` が握っていた）。Wine（AC）は PulseAudio 経由で音声を出すため、そのまま ALSA デバイス（USBスピーカー等）に出力される一方、WiVRn の `wivrn.sink` は PipeWire 側にしか存在せず、両者の間に音声データをやり取りする経路が無かった。

対処として `pipewire-pulse`（PipeWireがPulseAudio APIも肩代わりする互換パッケージ）を導入し、音声サーバーをPipeWireに一本化した。

```bash
sudo apt install -y pipewire-pulse
systemctl --user disable --now pulseaudio.socket pulseaudio.service
systemctl --user enable --now pipewire-pulse.socket pipewire-pulse.service
```

#### ハマりどころ: ALSAデバイスが検出されなくなる

上記切り替え後、`pactl list sinks short` に `auto_null` という仮想デバイスしか出ず、USBスピーカー等の物理デバイスも `wivrn.sink` も一切見えなくなる問題が発生した。

原因は、このシステムのセッションマネージャー（`pipewire-media-session`、Ubuntu 22.04 標準。wireplumber ではない）が、ALSAデバイス検出モジュール（`alsa-monitor`）を含む `with-pulseaudio` バンドルを有効化するために、**`/usr/share/pipewire/media-session.d/with-pulseaudio` という目印ファイルの存在**を要求する仕組みになっていたため（`~/.config/` 配下ではない。ソースコード `media-session.c` の `collect_modules()` で `MEDIA_SESSION_CONFDATADIR`（＝`/usr/share/pipewire`）配下を直接 `stat()` している）。`pipewire-pulse` パッケージにはこのファイル自体は含まれておらず、手動で作成する必要があった。

```bash
sudo touch /usr/share/pipewire/media-session.d/with-pulseaudio
systemctl --user restart pipewire-media-session.service
```

これで ALSA デバイスと `wivrn.sink` の両方が `pactl list sinks short` に表示されるようになる。`wivrn.sink` は WiVRn サーバーが起動しているだけでは現れず、**Quest 3S 側で実際に接続してVRセッションを開始した後に**動的に作成される点に注意。

#### 出力先の切り替え

```bash
# 一覧確認
pactl list sinks short

# USBスピーカー（PC本体）に戻す
pactl set-default-sink alsa_output.usb-C-Media_INC._USB_Sound_Device-00.analog-stereo

# WiVRn（Quest 3S）に切り替える
pactl set-default-sink wivrn.sink
```

#### 自動切り替え（`ac_launch_vr.sh` に組み込み済み）

手動切り替えの手間を無くすため、`ac_launch_vr.sh` に AC 起動時は自動で `wivrn.sink` へ切り替え、終了時は元のデバイスへ自動で戻す処理を組み込んでいる。

- 起動前のデフォルトsinkを `ORIGINAL_SINK` として記憶しておき、`trap restore_audio EXIT` でスクリプト終了時に必ず復元する
- `wivrn.sink` は Quest 3S 接続直後だとまだ存在しないことがあるため、最大10秒間リトライしてから起動を続行する（見つからなくてもAC自体は起動する）
- 後処理（音声デバイスの復元）を確実に実行するため、スクリプト末尾は `exec "$@"` ではなく `"$@"` で子プロセスの終了を待つ形にしている（`exec` するとシェルプロセス自体が置き換わり `trap` が発火しなくなるため）

GUIでも画面右上のクイック設定、または「設定」→「サウンド」→「出力」から同様に切り替え可能。

### 既知の制約・注意点

- **カーネルの ntsync 非対応**: 動作確認時点のカーネルは `6.8.0-134-generic`。ntsync（Proton/Wineの同期プリミティブ高速化、VRのフレームタイミング安定に寄与）は Linux 6.15+ が必要で、現状は未対応（`/dev/ntsync` なし）。GE-Proton は自動的に esync/fsync にフォールバックするため起動自体は可能だが、フレームジッターやパフォーマンス低下が出る場合はカーネル更新を検討する。
- **モーションスムージング非対応**: WiVRn には Windows版ソリューション（ALVR含む）にあるようなスペースワープ/モーションスムージングが無い。フレームレートが不足する場合はWiVRnアプリ側の「Stream resolution」を下げて対応する。
- **xrizer は開発中**: WiVRnのFAQでも「xrizerはまだ未成熟」と明記されている。ハンドコントローラーのモデル表示等の細部は未実装だが、AC自体はステアリングホイール/ゲームパッド操作が前提のため実害は小さい。
- **Wi-Fi で使う場合**: ルーターとPC間は必ず有線ギガビット接続にすること（無線ホットスポット経由は非対応）。それでも映像がカクつく場合は、Step VR-4.5 の USB 有線接続に切り替える。

### VR関連のトラブルシューティング

#### `Unable to init VR runtime: Interface Not Found` が AC の log.txt に出る / xrizerのログに `ERROR_RUNTIME_UNAVAILABLE` が出る

（xrizerのログは `~/.local/state/xrizer/xrizer.txt`）

原因切り分けの手順：

0. WiVRn が更新されていないか確認（`flatpak info io.github.wivrn.wivrn` の Date）。更新後は `wivrn_openxr_runtime/` と `xrizer/` の複製が古くなり、この症状になる。`ac_launch_vr.sh` が起動時に自動で複製し直すので、`~/.local/bin/ac_launch_vr.sh` がリポジトリの最新版と同じかを確認する
1. WiVRnダッシュボードが起動していて "Running" が ON か確認
2. Quest 3S 側で WiVRn アプリが接続済みか確認（`ss -tnp | grep wivrn` でホスト側から見て `ESTAB` になっているか）
3. `XR_RUNTIME_JSON` で指しているファイルが `~/.config/openxr/1/` の中に置かれていないか確認（上記「仕組み」章参照。ここに置くとpressure-vesselに隠されて必ず失敗する）
4. 詳細ログが欲しい場合、`ac_launch_vr.sh` に一時的に以下を追加してから再起動すると、pressure-vesselのファイルシステムマウント処理を含む詳細ログが得られる：

   ```bash
   export PRESSURE_VESSEL_VERBOSE=1
   export RUST_LOG=debug
   ```

   ただし標準出力への出力なので、`exec "$@" > /tmp/ac_vr_debug.log 2>&1` のように明示的にリダイレクトしないとログが流れて消えてしまう（Steamの起動オプション経由だと標準出力を直接確認できないため）。

#### USB 接続（`quest_usb/connect.sh`）でつながらない

| 表示 | 原因と対処 |
| --- | --- |
| `WiVRn サーバーが動いていません` | WiVRn ダッシュボードを起動し、Running を ON にする |
| `WiVRn サーバーが接続を待ち受けていません` | 別の接続が残っている。ダッシュボードで Disconnect してから再実行する |
| `USB の使用権限がありません`（`adb devices` に `no permissions`） | `quest_usb/connect.sh --install-udev` を実行し、ケーブルを挿し直す |
| `USB デバッグを許可しますか？` の案内が出たまま進まない（`unauthorized`） | ヘッドセットをかぶって許可を押す。ダイアログが出ないときはケーブルを挿し直す |
| `Quest が adb に見えません` | 開発者モードが ON か、データ通信ができるケーブルか確認する |
| `まだつながっていません` | ヘッドセットをかぶる（外したままだとアプリが動かないことがある）。初めての PC なら、ヘッドセットに出る PIN をダッシュボードで入力してペアリングする |

USB でつながっているのにカクつく場合は、`lsusb -t` で USB 2（480M）になっていないか確認する。USB 2 だと帯域が足りないことがある。

#### VR起動直後、視点の位置がコックピットとズレている

上記 Step VR-5 を参照。`Ctrl + Space` で再センタリングする。

---

## Thrustmaster T248 + 49インチディスプレイでの実行

ハンコン Thrustmaster T248 と 49インチの外部ディスプレイ（HDMI）でプレイするためのプリセット。手順と中身は [t248/README.md](t248/README.md)。

```bash
cd ~/AssettoCorsaMod_Ubuntu/t248
./install_ffb_driver.sh   # FFB ドライバ hid-tmff2（初回だけ、sudo が必要）
./install.sh              # 操作設定の適用と起動スクリプトの配置
```

Steam の起動オプションを `~/.local/bin/ac_launch_t248.sh %command%` にすると、起動中だけ 49インチが 4K の主ディスプレイになり、AC が全画面で表示される（終了時に元へ戻る）。

---

## トラブルシューティング

### ゲームが起動しない

```bash
# compatdata プレフィックスを削除して再構築
rm -rf ~/.steam/steam/steamapps/compatdata/244210/pfx
# → Steamから再度起動して初期化させる
```

### VR を使わずに起動すると、読み込みの途中で数分止まる

WiVRn のサーバーが動いたまま Quest がつながっていないと、PipeWire に Quest 用の音声出力（`wivrn.sink`）が応答しないまま残る。AC の音声エンジン（FMOD）は起動時に全ての音声出力を調べるので、ここで数分（実測で約 3 分 40 秒）止まる。`log.txt` が `[SETTINGS] MAX_CHANNELS: 256` で、`custom_shaders_patch.log` が `Created font wrapper` で止まっていれば、この状態。

- VR を使わないときは、WiVRn のダッシュボードを閉じ、`pactl list short sinks` に `wivrn.sink` が無いことを確かめてから起動する
- デスクトップのセッションが切れると、ダッシュボードが閉じても `wivrn-server` だけが残ることがある（2026-12 に実際に起きた）。その場合は `pkill wivrn-server` で終了させる
- `ac_launch.sh` は、起動時に `wivrn.sink` が残っていればデスクトップ通知で知らせる

### 起動時に「Custom Shaders Patch … Failed to patch Assetto Corsa」のウィンドウが出る

Wine 11 系（GE-Proton11-1 など）の新しい PDB 読み取りでは、CSP が AC の関数を見つけられない。対策は 2 つとも必要（片方だけだと、ウィンドウの代わりに AC が落ちる）。

1. 起動スクリプト（`ac_launch.sh` / `ac_launch_vr.sh`）で、`exec "$@"` や `"$@"` の前に次を設定する

   ```bash
   export WINE_DBGHELP_OLD_PDB=1
   ```

2. CSP が使う Windows のフォントが Proton には無いので、代わりのフォントを置く

   ```bash
   D="$HOME/.local/share/Steam/steamapps/common/assettocorsa/content/fonts/system"
   F=/usr/share/fonts/truetype/dejavu
   mkdir -p "$D"
   cp $F/DejaVuSans.ttf "$D/verdana.ttf"
   cp $F/DejaVuSans.ttf "$D/segoeui.ttf"
   cp $F/DejaVuSans-Oblique.ttf "$D/verdanai.ttf"
   cp $F/DejaVuSansMono.ttf "$D/consola.ttf"
   ```

CSP を使わずに起動したいときは、1 の行を `export WINEDLLOVERRIDES="dwrite=b" PROTONFIXES_DISABLE=1` に置き換える。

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
| Thrustmaster T248 | Linux の FFB には hid-tmff2 が必要（[t248/README.md](t248/README.md)） | &check; |
| ゲームパッド（DS4/Xbox） | とりあえず動作確認用に可 | &check; |
| キーボード | コースレイアウト把握のみなら可 | |

---

*作成日: 2026-06-28*
