# 動画アップロード用ツールのプライバシーポリシー

対象: このリポジトリの `tools/upload_youtube.py`（OAuth クライアント「EMC Uploader」）と `tools/upload_onedrive.py`

## 取得する情報と使い道

- Google アカウントで許可された範囲（`youtube.upload`、`youtube.readonly`、`openid`、`email`）だけを使います。
- 使い道は 2 つだけです。
  - 許可したアカウントの ID・メールアドレスと、チャンネルの ID・名前を読み、投稿先として指定したチャンネルかを確かめる（読んだ値は利用者の画面に表示するだけで、保存も送信もしません）
  - 利用者が指定した動画を、そのチャンネルに投稿する
- 投稿した動画の公開設定を読み直して、指定どおりかを確かめます。

## 保存

- 更新用のトークンは、ツールを動かしている利用者自身の PC（`~/.config/emc_upload/`、本人だけが読める権限）にだけ保存します。
- 開発者や第三者のサーバーには、どの情報も送りません。収集・共有・販売もしません。

## 削除

- 保存したトークンは、`~/.config/emc_upload/youtube_token.json` を消すと削除できます。
- 許可は、Google アカウントの「サードパーティ製のアプリとサービス」からいつでも取り消せます。

## 連絡先

- GitHub の Issues: https://github.com/todateman/AssettoCorsaMod_Ubuntu/issues
