# Assetto Corsa で燃費競技車（エコマイレッジ／Shell Eco-marathon プロトタイプ型）を扱う方法 — 調査まとめ

## TL;DR（結論3点）

- **完全一致するMODは存在しない。** Shell Eco-marathon Prototype 型やホンダエコマイレッジ型の「カウル付き1人乗り超軽量プロトタイプ」を再現したAssetto Corsa（無印）用MODは、RaceDepartment/OverTake.gg、AssettoLand、AssettoWorld、ac.totsugeki.com、GitHub、YouTube、日本語コミュニティ（みんカラ・note・X）のいずれにも見当たらなかった。  
  最も近い実在MODは Gary Paterson（garyjpaterson）製の電動FSAEカー「Formula Student UCM 2016」（無料、ニュージーランド・カンタベリー大学 University of Canterbury Motorsport の実車データを元にしたAWD電動4モーター単座、エネルギー消費システム付き）である。
- **推奨ルートは「ゼロから自作」。** 燃費競技車は超低出力・超軽量・低抵抗という極端な物理を持つため、既存車のチューニングでは形状（細長いカウル・極小タイヤ）が再現できない。  
  幸いAC車両MODは「タイヤすら無くても走る」ほど自由度が高く、3Dモデルさえ用意できれば data フォルダの ini 編集で物理は容易に表現できる。組み込みエンジニアであるユーザーには現実的な選択肢。
- **まず代用として Car Tuner で疑似体験 →本命は自作。** 「Assetto Corsa Car Tuner」（Victor_ 製 v1.52、RaceDepartment配布）や Content Manager + KsEditor を使い、軽量小型車（kei car やモペット系MOD）のpower.lut・車重・aero.iniのCD_GAINを書き換えれば挙動の感覚は短時間で得られる。  
  本格的な「見た目も含めた再現」は3Dモデル自作が必須。

## Key Findings（要点）

### 優先度1：実車に近い燃費競技車MOD — 存在しない

- 「Shell Eco-marathon」でのAC検索は、無関係なモバイルゲーム「Shell Eco-marathon: Next-Gen」（Nvizzio Creations製APK）しかヒットしない。AC用MODではない。
- AC界隈の「Prototype」カテゴリ（assettohub.com 等）はル・マン型レーシングプロトタイプ（Porsche 962、Jaguar XJR-9、Nissan NP35 など）を指し、燃費プロトタイプではない。
- ソーラーカー（World Solar Challenge型）の専用MODも確認できず。AC で「SOL」は天候MOD（Peter Boese作）を指す別物。

**最も近い実在MOD（代替候補）：**

1. **Formula Student UCM 2016**（作者: Gary Paterson / garyjpaterson、無料）— カンタベリー大学 University of Canterbury Motorsport（ucmotorsport.com）の実車データを元にしたAWD電動4モーター単座FSAEカー。  
   OverTake公式ページのタグは "awd electric formula student fsae gary paterson open wheel single seater ucm"、製作者談「The energy system serves 4 motors perfectly」。エネルギー消費システムを持ち、狭い駐車場サイズのコース向け。  
   URL: `https://www.overtake.gg/downloads/formula-student-ucm-2016.19272/` および `https://assettocorsamods.net/resources/formula-student-ucm-2016.122/`。OverTakeアカウント（無料）が必要。
2. **Piaggio ZIP SP**（作者: GA Modding、無料）— 1人乗り原付スクーター。  
   MediaFire: `https://www.mediafire.com/file/wn5x71obo3zc5ob/Piaggio+ZIP+v1.0.zip/file`。
3. **Kick Scooter**（作者: takeyoh、無料、フォルダ名 `tky_kick_scooter`）— エンジン無し・脚で蹴って進む1人乗り。  
   sharemods: `https://sharemods.com/hcer6q8hclhr/kick_scooter.7z.html`、紹介動画 `https://www.youtube.com/watch?v=YVPRkn1ZjcU`。
4. kei car各種（Suzuki Cappuccino 等、OverTakeの "kei car" タグ）、モペット系（Stable Moped: `https://www.overtake.gg/downloads/stable-moped.27272/`）。

これらは「超軽量・1人乗り・低出力」という素性が燃費競技車に近く、ベース車両やパーツ流用元として有用。

### 優先度2：ゼロからの車両自作 — 推奨ルート

**ワークフロー（日本語コミュニティで確立された手順）:**
3Dモデル製作（Blender） → FBX書き出し → Autodesk FBX Converter でASCII⇔バイナリ変換 → KsEditor（Steam無料SDK）でマテリアル/シェーダ設定 → kn5書き出し → data フォルダの ini 編集 → Content Manager で確認。

**必要ツール（すべて無料）:**

- Blender（`https://www.blender.org/`）  
  AC公式FBX読み込みはバイナリ形式のみ。FBXは2014/2015形式で書き出す（2016は非対応）
- KsEditor（= AC SDK / KUNOS SDK）：SteamでAssetto Corsa所有者は無料  
  改良版 Modded KsEditor (v6) も存在（ascobash.wordpress.com）
- Autodesk FBX Converter（`https://www.autodesk.com/developer-network/platform-technologies/fbx-converter-archives`、2013年版で更新停止だがWin10/11可）
- Content Manager + Custom Shaders Patch（CSP）
- KsEditor用Blenderエクスポートアドオン（ksanim出力用）

**ファイル構成（content/cars/車名/）:**

- `data/` … car.ini, engine.ini, drivetrain.ini, suspensions.ini, tyres.ini, aero.ini, brakes.ini, lods.ini など  
公開時は data.acd に圧縮
- `sfx/` … FMODの.bankサウンド（既存車から流用可）
- `skins/`, `texture/`, `ui/ui_car.json`, `車名.kn5`（本体）, `collider.kn5`（コリジョン）
- aero.iniは最低限 'body' wing と wing_body_AOA_CD.lut / wing_body_AOA_CL.lut が必須

**燃費競技車の物理表現（実車値の参考付き）:**

- **超低出力エンジン:** `power.lut`（左:RPM、右:後輪トルクNm）で低トルクのカーブを定義。  
  フライホイール換算は wheel torque ÷ drivetrain効率（約0.85）。  
  Shell Eco-marathon の実車は超低出力で、例えば Duke Electric Vehicles のバッテリーEVプロトタイプは公称モーター出力250W（"Nominal motor power: 250W"）、水素プロトタイプは公称75W。  
  AC では極小トルク値で表現する。
- **超軽量車体:** car.ini の `[BASIC] TOTALMASS=`（kg）。  
  実車のドライバーを除く車両重量は20～35kg級が一般的（Duke EVのバッテリーEVプロト "Vehicle Weight: 24 kg race ready"、水素プロト "35 kg race ready"）。  
  なお Shell Eco-marathon Prototype クラスの規則上限はドライバー除き140kg、ドライバー最低重量は50kg（UrbanConcept は70kg）。これらをそのまま TOTALMASS に入力可。重心は suspensions.ini の `CG_LOCATION`。
- **低空気抵抗:** aero.ini の `[WING_0] NAME=BODY` の CHORD×SPAN（前面投影面積）と `CD_GAIN`（抗力係数の倍率、微調整用）を小さく設定。  
  CD_GAIN を10%動かすだけで大きく変わる。実際の抗力 = 0.5·ρ·v²·C_D·A。参考として Duke EV プロトの実車値は Drag Coefficient 0.10／Frontal Area 0.35 m²。  
  Prototype カテゴリの寸法規則は前面断面130×100cm・最大全長350cm。
- **低転がり抵抗:** tyres.ini の `RR_`（rolling resistance）系パラメータと極小径タイヤの `RADIUS`/`WIDTH` を設定。
- **燃料消費:** car.ini の `[FUEL] CONSUMPTION=`（1秒あたり消費 = rpm·gas·CONSUMPTION/1000 リットル）。  
  CSP拡張物理を使うなら car.ini に `[HEADER] VERSION=extended-2`、engine.ini に `[FUEL_CONSUMPTION] THERMAL_EFFICIENCY=0.35`（小さいほど燃費悪化）、`FUEL_LHV=43`（MJ/kg）、`MECHANICAL_EFFICIENCY` を記述。これがBSFC相当のモデルにあたる。  
  AI用は別途 fuel_cons.ini（AIアプリの "SAVE CONS" で生成）。（実車の到達点の目安：ガソリン換算の世界記録は ETH Zürich の Pac-Car II による 1リットルあたり5,385 km。）

**3Dモデル難易度の率直な評価:**

- モデリング自体（細長いカウルの単純形状）は車のフルディテール再現より容易。  
  ただし **UV展開は必須**（未展開だとKsEditorがクラッシュ）。
- サスペンションのダミーオブジェクト配置・階層命名規則・コリジョンメッシュ（GLシェーダ）が初心者の最大の壁。
- 重要な発見：**ACの車両MODはタイヤやステアリングが無くても走行可能**。  
  takeyoh氏はチョコボ（鳥）の3Dモデルにアーマチュア＋アニメーションを付けただけで「タイヤもハンドルも無い」状態でcar modとして走らせている（blog: 「これで…assettocorsa内でcar modとして動作します。（タイヤもハンドルも無いですけど…）」「理論上はこの方法で、どんなモデルでも…car modとして動かすことが出来る」）。  
  つまり極端に簡素な1人乗りプロトタイプでも技術的に成立する。

**参考資料:**
- Your FIRST car in Assetto Corsa（assettocorsamods.net フォーラム、luchian氏）: `https://assettocorsamods.net/threads/your-first-car-in-assetto-corsa-basic-guide.1019/`
- AC Modding Manual 3.0（A&M著、無料PDF）: `https://assettocorsathemanual.blogspot.com` / OverTakeスレッド `https://www.overtake.gg/threads/ac-modding-manual-3-0.252064/`
- Assetto Corsa Physics Pipeline（公式PDF、sdk/dev フォルダ同梱）。
- 日本語：takeyohのおぼえがき `https://takeyoh.hatenablog.com/`（特に2023/01/31 アーマチュア＋アニメ記事）、みんカラ連載（userid/763936）、note「もんちゃん」kn5製作解説 `https://note.com/drift_monchan/n/nd91a7f8ed2ec`、趣味の備忘録（Blenderコース作成）`https://ameblo.jp/one-head/entry-12763583569.html`。
- GitHub：`https://github.com/gro-ove/ac-torque-helper`（power.lutからエンジンカーブ生成）、Formula K テンプレートのaero.ini `https://github.com/kumakiwi/formula_K_run_data`、`https://github.com/Lilicris12/assetto-corsa-car-mods`（フォルダ構成テンプレ）。

### 優先度3：Car Tuner による既存車チューニング（代用案）

- **正式名称:** 「Assetto Corsa Car Tuner」（作者 Victor_、バージョン v1.52、初回公開2017年2月18日）。配布元: `https://www.overtake.gg/downloads/assetto-corsa-car-tuner.13946/`（旧 racedepartment.com、無料アカウント要）。  
  仕組みは作者本人いわく「It uses quickbms to extract the data files from the data.acd file, and to remake the data.acd file with the modified data files」。
  .exe単体で動作し、改造車は「アップグレード」として選択可能（元車両は変更されない）。
- 別系統の簡易ツール「Assetto corsa quick car data tuner」（作者 krevett、Excel 2013マクロ製）: `https://www.overtake.gg/downloads/assetto-corsa-quick-car-data-tuner.42855/`。  
  v2.6で燃料消費（L/h推定）編集に対応。
- GitHub代替: `https://github.com/0danny/AssettoTools`（ACDの復号・ini編集）。
- 日本語解説: 突撃アセットコルサ `https://ac.totsugeki.com/post-870/`（導入）`https://ac.totsugeki.com/post-1231/`（使い方）、峠の茶屋 `https://tougeno-chaya.com/car-tuner-tutorial/`、NOVA-RACING（解説編1・2）。

**燃費競技車らしくするための調整項目:**

- **馬力/トルク:** Basic Tuningのtorque、または power.lut を直接低出力カーブに。
- **車重:** Car Tunerで weight を大幅減（kei carベースでも数十kgまで落とせる）。
- **空気抵抗:** Advanced Tuningで aero.ini の CD_GAIN を縮小。
- **ギア比:** drivetrain.ini の各ギア比＋ファイナル（final.rto）を超ロング化（低速巡航・高効率）。
- **燃料消費率:** car.ini の CONSUMPTION を小さく（＝燃費良）。CSP拡張なら THERMAL_EFFICIENCY を上げる（燃費良）。
- **転がり抵抗:** tyres.ini。

**注意点:** Car Tunerで作った改造車はオンラインでは弾かれる（各クライアントに同一改造が必要）。公式車両の改造データを再配布するのは規約違反（自己利用は可）。CSP 0.2.2以降で起動エラー報告あり。

**ベース車両候補:** Suzuki Cappuccino（kei、軽量）、Piaggio ZIPやモペット系（超軽量・低出力）、Formula Student UCM 2016（電動・低出力・軽量で素性が最も近い）。

## Details（詳細）

### なぜ「自作」が本命になるか

燃費競技車の本質は (a) 極端に細長いカウル形状、(b) 極小径タイヤ（多くは自転車用以下）、(c) 数十W～数百Wの超低出力（実車例で公称75～250W）、(d) 20～35kg級の超軽量。  
Car Tunerや ini 編集は (c)(d) と空力係数 (CD_GAIN) を自由に設定できるため**物理的な挙動は既存車ベースでも擬似再現可能**。しかし (a)(b) の見た目は3Dモデルを差し替えない限り不可能。ユーザーの目的が「ホンダエコマイレッジチャレンジの車両像の再現」であれば、形状再現＝3Dモデル自作が避けられない。

AC車両MODの自由度は極めて高く、takeyoh氏の実例（タイヤ無しのチョコボが走る）が示す通り、車として成立させる最低条件は「+Y正面・UV展開済みモデル・必要ダミー階層・最低限のini」だけである。  
組み込み／ロボティクス領域のエンジニアであれば、ini群（テキストの物理パラメータ）の理解は容易で、難所はBlenderでのモデリングとダミー配置・コリジョン設定に限られる。

### 燃料消費モデルの技術的整理（BSFC相当の有無）

- **レガシー（CSPなし）:** car.ini `[FUEL] CONSUMPTION` のみ。  
  消費 = (rpm × gas × CONSUMPTION) / 1000 [L/s]。負荷（トルク）依存性は無く、回転数とスロットル開度の線形モデルにすぎない。エコランの「特定運転点での高効率」は厳密には表現できない。
- **CSP拡張物理（extended-2）:** engine.ini `[FUEL_CONSUMPTION]` で THERMAL_EFFICIENCY（熱効率）、FUEL_LHV（低位発熱量 MJ/kg）、THERMAL_EFFICIENCY_LUT（torque_ratio→熱効率のテーブル）を指定。  
  これにより**運転点ごとの熱効率＝実質BSFCマップに近いモデリングが可能**。  
  LOG_FUEL_FLOW=1 で custom_shaders_patch.log に瞬時流量が記録され、データロギング派のユーザーに好適。  THERMAL_EFFICIENCY_LUTを使えば、エンジンの効率島（最良燃費点）を再現できる。CSP拡張物理の有効化手順は公式ドキュメント `https://cup.acstuff.club/docs/csp/cars/enabling-extended-physics` を参照。
- KERS/ERS：AC標準でKERS設定あり（Car Tunerにもkers/ers調整項目）。  
  電動エコランや回生を扱うならここを利用。

## Recommendations（推奨アクションと判断基準）

**ステップ1（即日・低コスト）— Car Tunerで挙動を体験する。**
Formula Student UCM 2016（無料）を導入し、Car Tunerまたは直接 ini 編集で車重・power.lut・CD_GAIN・ギア比を燃費競技車相当に振る。これで「超軽量・低出力・低抵抗車の運転感」を最短で得る。  
判断基準：見た目を問わず挙動だけ味わいたいならここで完了。

**ステップ2（本命・中コスト）— 簡易形状で自作1台を成立させる。**
細長いカウルの単純3Dモデル（押し出し＋削り出し、UV展開必須）をBlenderで作り、Formula KテンプレートまたはUCM 2016のdataフォルダを下敷きに ini を書き換え、KsEditorでkn5化。まず「走る箱」を成立させ、その後タイヤ径・ダミー位置・コリジョンを詰める。判断基準：KsEditorクラッシュ（UV未展開）やタイヤ位置ズレ（suspensions.ini の CG_LOCATION / BASEY）が出たら一つずつ潰す。

**ステップ3（高再現・高コスト）— 物理を作り込む。**
CSP extended-2を有効化し、engine.iniにTHERMAL_EFFICIENCY_LUTで実機のBSFCマップを移植、power.lutに実測トルク、tyres.iniに低転がり抵抗、aero.iniに実測CD（例 0.10）×前面積（例 0.35 m²）を入力。LOG_FUEL_FLOWでログを取り、実車のデータロギング結果と突き合わせる。ユーザーのカスタムEFI/データロギングの知見がそのまま活きる領域。

**撤退・代替の判断:** Blenderのモデリングで3日以上進捗が出ない場合は、ステップ1の既存軽量車チューニングに戻り、見た目はスキン（テクスチャ）でエコラン風に塗るに留めるのが現実的。

## Caveats（留意点）

- 「完全一致MODが無い」は主要サイト全網羅の確信度の高い否定だが、個人配布（X/Discord/限定公開）まで含めた絶対的不在は証明できない。  
  X で「アセットコルサ MOD製作」等で個人制作者に直接当たる価値はある。
- sharemods.com 等のファイルホストは広告・偽ダウンロードボタンに注意。Content Manager経由かウイルススキャン推奨。
- Car Tunerは CSP 新バージョン（0.2.2以降）で起動／走行エラーの報告があり、環境によっては Content Manager のdev mode＋手動ini編集の方が安定。
- レガシー燃料モデルは負荷非依存のためエコラン特有の「最適運転点」は表現に限界。厳密性を求めるならCSP拡張物理（要CSPかつオフライン/対応サーバー）が前提。
- FBXは2014/2015形式必須、Blenderのバージョンによりインポート/エクスポートでPythonエラーが出る（Win版は2.78c近辺が無難との報告）。
- 実車の数値（Duke EV の24kg/250W、Prototypeクラス上限140kg・ドライバー最低50kg、Pac-Car II の5,385km/L、CD 0.10 など）はチーム・年度・カテゴリにより異なる参考値。  
  自チームの実測値を優先して入力するのが最も正確。
- 改造・自作物理の再配布は元作者の許諾と Kunos 規約に従うこと（自己利用は自由）。
