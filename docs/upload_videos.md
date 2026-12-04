# 確認走行の動画を YouTube と OneDrive に送る手順

規定周回数の自動走行（`hiroshima/autodrive/run_ac.py --record --emc-logger`）の録画から、走行支援の表示を重ねた動画を作り、YouTube に限定公開で投稿して、OneDrive の共有フォルダにも保存する手順です。

## 認証情報について

**認証情報と共有リンクは、リポジトリに入れません。** すべて利用者の PC の、本人だけが読める場所に置きます。

| もの | 置き場所 | 作り方 |
| --- | --- | --- |
| Google の OAuth クライアント（JSON） | `~/.config/emc_upload/client_secret.json` | Google Cloud Console からダウンロード（下の手順） |
| YouTube の更新用トークン | `~/.config/emc_upload/youtube_token.json`（権限 600） | `tools/upload_youtube.py auth` |
| OneDrive のトークンと送り先のフォルダ | rclone の設定ファイル（`~/.config/rclone/rclone.conf`）のリモート `emc_onedrive`（権限 600） | `tools/upload_onedrive.py setup` |

- OneDrive の共有フォルダのリンクは、`setup` のときにコマンドの引数で渡すだけです。ファイルにもリポジトリにも書きません。
- ツールは、トークンを画面にもログにも出しません。

## 1. YouTube の準備（最初に 1 回）

1. [Google Cloud Console](https://console.cloud.google.com/) でプロジェクトを作り、「YouTube Data API v3」を有効にします。
2. 「Google Auth Platform」で、次の設定をします。
   - ブランディング: アプリ名、サポート用のメールアドレス、ホームページの URL、プライバシーポリシーの URL。プライバシーポリシーには、[upload_privacy.md](upload_privacy.md) を公開したもの（Gist など）を使えます。
   - 対象: 「外部」。テストのままだと、テストユーザーに登録したアカウントでしか許可できません。「本番環境」にすると、確認を受けていないアプリとして警告が出ますが、自分のアカウントで許可できます。
3. 「クライアント」で種類「デスクトップ アプリ」の OAuth クライアントを作ります。JSON をダウンロードして、`~/.config/emc_upload/client_secret.json` に置きます。
4. 許可します。

   ```bash
   python3 tools/upload_youtube.py auth
   ```

   ブラウザが開きます。次の順に選んでください。
   - 投稿するチャンネルを持っている Google アカウントを選びます。
   - 「チャンネルを選択」の画面では、**動画が入っているチャンネルの持ち主**を選びます。チャンネルと同じ名前のブランドアカウントがあっても、持ち主は個人のアカウントのことがあります。ブランドアカウントの方を選ぶと、投稿のときに `youtubeSignupRequired` で失敗します。
   - 許可が終わると「許可したチャンネル: 名前（UC…）」が表示されます。投稿したいチャンネルの ID と同じかを確かめます。

## 2. OneDrive の準備（最初に 1 回）

1. rclone を `~/.local/bin/rclone` に置きます（[rclone の配布ページ](https://rclone.org/downloads/)。`SHA256SUMS` でファイルを確かめる）。
2. 共有フォルダのリンクを渡して、登録します。

   ```bash
   python3 tools/upload_onedrive.py setup '<共有フォルダのリンク>'
   ```

   ブラウザが開くので、そのフォルダに書き込める Microsoft アカウントでログインして許可します。リンクから送り先のドライブとフォルダを調べ、rclone のリモート `emc_onedrive` として登録します。リモートの最上位が、共有フォルダになります。

## 3. 動画を作って送る（走行ごと）

```bash
cd ~/AssettoCorsaMod_Ubuntu/hiroshima/autodrive
# 規定周回数を録画つきで走らせる（例: 鈴鹿 東コース）
python3 run_ac.py ../../suzuka/build/drive_plan.json runs/suzuka_rec --record --emc-logger --report 120
# 全編と短縮版を作る（全編を作り直さずに短縮版だけ作るときは --digest-only）
.venv/bin/python -E make_emc_videos.py runs/suzuka_rec ~/Videos/emc_suzuka_east --workers 8
# YouTube 用のタイトル・説明文（チャプターつき）・タグを作る
.venv/bin/python -E make_yt_text.py runs/suzuka_rec ~/Videos/emc_suzuka_east ~/Videos/emc_suzuka_east/yt
cd ~/AssettoCorsaMod_Ubuntu
Y=~/Videos/emc_suzuka_east/yt
for k in digest full; do
  python3 tools/upload_youtube.py put ~/Videos/emc_suzuka_east/suzuka_east_$k.mp4 \
    --title "$(cat $Y/suzuka_east_$k.title)" --description-file $Y/suzuka_east_$k.txt \
    --tags "$(cat $Y/suzuka_east.tags)" --privacy unlisted --channel <投稿先のチャンネル ID>
done
python3 tools/upload_onedrive.py put ~/Videos/emc_suzuka_east/suzuka_east_{full,digest}.mp4 --dir '<共有フォルダの中のフォルダ>'
```

- `--channel` を付けると、許可したアカウントのチャンネルが違うときは投稿しません。
- 投稿のあと、YouTube 側の動画のチャンネルと公開設定を読み直して表示します。指定と違えば注意を出します。最初の 1 本で確かめてから、残りを送ると安全です。
- 全編は 1 本 3.5 GB 前後あり、送るのに 10 分前後かかります。
- OneDrive は、大会ごとのフォルダに分けて置いています。`put` が送ったあとに、送り先のファイルの一覧（大きさ）を表示します。

## 許可の取り消し

- YouTube: `~/.config/emc_upload/youtube_token.json` を消し、Google アカウントの「サードパーティ製のアプリとサービス」からも取り消します。
- OneDrive: `rclone config delete emc_onedrive` を実行し、Microsoft アカウントの「アプリとサービス」からも取り消します。
