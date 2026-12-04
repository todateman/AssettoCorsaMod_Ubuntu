#!/usr/bin/env python3
"""動画を YouTube に投稿する（YouTube Data API v3。標準ライブラリだけで動く）。

準備（最初に 1 回）:
  1. Google Cloud Console でプロジェクトを作り、「YouTube Data API v3」を有効にする
  2. 「OAuth 同意画面」を作る（外部・テスト中で可。テストユーザーに自分の Google アカウントを追加）
  3. 「認証情報」→「OAuth クライアント ID」→ 種類「デスクトップ アプリ」を作り、JSON をダウンロードして
     ~/.config/emc_upload/client_secret.json に置く
  4. python3 upload_youtube.py auth   … ブラウザが開くので、投稿するチャンネルのアカウントで許可する
     （更新用のトークンを ~/.config/emc_upload/youtube_token.json に保存。他人に渡さないこと）
     「チャンネルを選択」の画面では、動画が入っているチャンネルの持ち主を選ぶ。チャンネル名と同じ名前の
     ブランドアカウントがあっても、チャンネルの持ち主が個人のアカウントのことがある（そのときは個人名を選ぶ）。
     許可のあとに表示されるチャンネル ID が、投稿したいチャンネルの ID と同じかを確かめる

投稿: python3 upload_youtube.py put 動画.mp4 --title "..." --description-file 説明.txt [--privacy unlisted] [--channel UC...]
  --channel を付けると、許可したアカウントのチャンネルがそれと違うときは投稿しない。
  投稿のあと、YouTube 側の動画のチャンネルと公開設定を読み直して表示する。
"""
import argparse
import base64
import hashlib
import http.server
import json
import os
import secrets
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser

CONF = os.path.expanduser("~/.config/emc_upload")
SECRET = os.path.join(CONF, "client_secret.json")
TOKEN = os.path.join(CONF, "youtube_token.json")
SCOPES = "openid email https://www.googleapis.com/auth/youtube.upload https://www.googleapis.com/auth/youtube.readonly"
CHUNK = 32 * 1024 * 1024
NO_CHANNEL = ("許可したアカウントには YouTube チャンネルがありません。python3 upload_youtube.py auth をやり直し、"
              "「チャンネルを選択」で動画が入っているチャンネルの持ち主（同じ名前のブランドアカウントではなく、個人名のことがある）を選んでください")


def client():
    if not os.path.exists(SECRET):
        sys.exit("OAuth クライアントの JSON がありません: %s（このファイルの先頭の「準備」を参照）" % SECRET)
    c = json.load(open(SECRET))
    return c.get("installed") or c.get("web")


def post_form(url, data):
    req = urllib.request.Request(url, urllib.parse.urlencode(data).encode(), {"Content-Type": "application/x-www-form-urlencoded"})
    with urllib.request.urlopen(req) as r:
        return json.load(r)


def auth():
    """ブラウザで許可してもらい、更新用のトークンを保存する（ループバック ＋ PKCE）。"""
    c = client()
    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    state = secrets.token_urlsafe(16)
    got = {}

    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            if q.get("state", [""])[0] == state:
                got.update({k: v[0] for k, v in q.items()})
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write("許可を受け取りました。このタブは閉じてかまいません。".encode())

        def log_message(self, *a):
            pass

    srv = http.server.HTTPServer(("127.0.0.1", 0), H)
    redirect = "http://127.0.0.1:%d" % srv.server_port
    url = c["auth_uri"] + "?" + urllib.parse.urlencode({
        "client_id": c["client_id"], "redirect_uri": redirect, "response_type": "code", "scope": SCOPES,
        "access_type": "offline", "prompt": "select_account consent", "state": state,
        "code_challenge": challenge, "code_challenge_method": "S256"})
    print("ブラウザで許可してください（開かないときは次の URL を開く）:\n" + url, flush=True)
    webbrowser.open(url)
    while "code" not in got and "error" not in got:
        srv.handle_request()
    if "error" in got:
        sys.exit("許可されませんでした: %s" % got["error"])
    tok = post_form(c["token_uri"], {"code": got["code"], "client_id": c["client_id"], "client_secret": c.get("client_secret", ""),
                                     "redirect_uri": redirect, "grant_type": "authorization_code", "code_verifier": verifier})
    if "refresh_token" not in tok:
        sys.exit("更新用のトークンが返りませんでした")
    os.makedirs(CONF, exist_ok=True)
    fd = os.open(TOKEN, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump({"refresh_token": tok["refresh_token"]}, f)
    print("トークンを保存しました: %s" % TOKEN)
    if tok.get("id_token"):            # どのアカウントとして許可されたか（署名の検証はしない。表示するだけ）
        body = tok["id_token"].split(".")[1]
        claims = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
        print("許可したアカウント: %s" % claims.get("email", "（メールアドレスなし）"))
    ch = my_channel(tok["access_token"])
    print("許可したチャンネル: %s（%s）" % (ch[1], ch[0]) if ch[0] else NO_CHANNEL)


def access_token():
    if not os.path.exists(TOKEN):
        sys.exit("まだ許可されていません。先に python3 upload_youtube.py auth を実行してください")
    c = client()
    tok = post_form(c["token_uri"], {"client_id": c["client_id"], "client_secret": c.get("client_secret", ""),
                                     "refresh_token": json.load(open(TOKEN))["refresh_token"], "grant_type": "refresh_token"})
    return tok["access_token"]


def api(method, url, token, body=None, headers=None):
    h = {"Authorization": "Bearer " + token}
    h.update(headers or {})
    data = None
    if body is not None:
        data = json.dumps(body).encode()
        h["Content-Type"] = "application/json; charset=UTF-8"
    return urllib.request.urlopen(urllib.request.Request(url, data, h, method=method))


def my_channel(token):
    with api("GET", "https://www.googleapis.com/youtube/v3/channels?part=snippet&mine=true", token) as r:
        items = json.load(r).get("items", [])
    if not items:
        return None, None
    return items[0]["id"], items[0]["snippet"]["title"]


def put(path, title, description, privacy, channel, tags):
    token = access_token()
    cid, cname = my_channel(token)
    if cid is None:
        sys.exit(NO_CHANNEL)
    if channel and cid != channel:
        sys.exit("許可したアカウントのチャンネル（%s %s）が指定（%s）と違うので、投稿しません" % (cname, cid, channel))
    size = os.path.getsize(path)
    meta = {"snippet": {"title": title[:100], "description": description[:5000], "tags": tags, "categoryId": "2",
                        "defaultLanguage": "ja", "defaultAudioLanguage": "ja"},
            "status": {"privacyStatus": privacy, "selfDeclaredMadeForKids": False, "embeddable": True}}
    url = "https://www.googleapis.com/upload/youtube/v3/videos?uploadType=resumable&part=snippet,status"
    with api("POST", url, token, meta, {"X-Upload-Content-Length": str(size), "X-Upload-Content-Type": "video/mp4"}) as r:
        session = r.headers["Location"]
    print("投稿先: %s（%s）  %s  %.0f MB" % (cname, cid, os.path.basename(path), size / 1e6), flush=True)
    sent, tries, video = 0, 0, None
    with open(path, "rb") as f:
        while video is None:
            f.seek(sent)
            chunk = f.read(CHUNK)
            end = sent + len(chunk) - 1
            req = urllib.request.Request(session, chunk, {"Authorization": "Bearer " + token, "Content-Length": str(len(chunk)),
                                                          "Content-Range": "bytes %d-%d/%d" % (sent, end, size)}, method="PUT")
            try:
                with urllib.request.urlopen(req) as r:
                    video = json.load(r)
            except urllib.error.HTTPError as e:
                if e.code == 308:                  # 途中まで受け取った
                    rng = e.headers.get("Range")
                    sent = int(rng.split("-")[1]) + 1 if rng else 0
                    tries = 0
                    print("  %5.1f%%" % (sent * 100.0 / size), flush=True)
                    continue
                if e.code in (500, 502, 503, 504) and tries < 8:
                    tries += 1
                    time.sleep(2 ** tries)
                    continue
                if e.code == 401 and tries < 3:        # アクセス用のトークンの期限切れ
                    tries += 1
                    token = access_token()
                    continue
                sys.exit("投稿に失敗しました: HTTP %d %s" % (e.code, e.read()[:500]))
    vid = video["id"]
    with api("GET", "https://www.googleapis.com/youtube/v3/videos?part=status,snippet&id=" + vid, token) as r:
        item = json.load(r)["items"][0]
    st, got = item["status"], item["snippet"]["channelId"]
    print("投稿しました: https://youtu.be/%s  チャンネル %s  公開設定 %s（アップロードの状態 %s）" % (
        vid, got, st.get("privacyStatus"), st.get("uploadStatus")))
    if channel and got != channel:
        print("注意: 投稿先のチャンネルが指定（%s）と違います。YouTube Studio で確認してください" % channel)
    if st.get("privacyStatus") != privacy:
        print("注意: 公開設定が指定（%s）と違います。YouTube Studio で確認してください" % privacy)
    return vid


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("auth")
    p = sub.add_parser("put")
    p.add_argument("video")
    p.add_argument("--title", required=True)
    p.add_argument("--description-file")
    p.add_argument("--privacy", default="unlisted", choices=("unlisted", "private", "public"))
    p.add_argument("--channel", help="投稿してよいチャンネル ID（違えば投稿しない）")
    p.add_argument("--tags", default="", help="カンマ区切り")
    a = ap.parse_args()
    if a.cmd == "auth":
        auth()
    else:
        desc = open(a.description_file, encoding="utf-8").read() if a.description_file else ""
        put(a.video, a.title, desc, a.privacy, a.channel, [t for t in a.tags.split(",") if t])


if __name__ == "__main__":
    main()
