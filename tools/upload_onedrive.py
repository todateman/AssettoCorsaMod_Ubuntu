#!/usr/bin/env python3
"""OneDrive の共有フォルダへファイルを送る（rclone を使う）。

準備（最初に 1 回）: python3 upload_onedrive.py setup <共有フォルダのリンク>
  ブラウザが開くので、そのフォルダに書き込める Microsoft アカウントでログインして許可する。
  共有リンクから送り先のフォルダ（ドライブ ID・フォルダ ID）を調べ、rclone のリモート emc_onedrive として登録する
  （リモートの最上位 = 共有フォルダ）。トークンは rclone の設定ファイルにだけ保存し、画面には出さない。

送る: python3 upload_onedrive.py put ファイル... [--dir サブフォルダ]
  rclone は ~/.local/bin/rclone か PATH のもの。
"""
import argparse
import base64
import json
import os
import re
import shutil
import subprocess
import sys
import urllib.error
import urllib.request

REMOTE = "emc_onedrive"


def rclone():
    p = shutil.which("rclone") or os.path.expanduser("~/.local/bin/rclone")
    if not os.path.exists(p):
        sys.exit("rclone がありません（~/.local/bin/rclone に置いてください）")
    return p


def graph(url, token):
    req = urllib.request.Request(url, headers={"Authorization": "Bearer " + token, "Prefer": "redeemSharingLink"})
    with urllib.request.urlopen(req) as r:
        return json.load(r)


def resolve(link, token):
    """共有リンク → driveItem。短いリンク（1drv.ms）は、転送先の URL でも試す。"""
    cands = [link]
    try:
        with urllib.request.urlopen(urllib.request.Request(link, method="HEAD")) as r:
            if r.geturl() != link:
                cands.append(r.geturl())
    except Exception:
        pass
    err = None
    for u in cands:
        enc = "u!" + base64.urlsafe_b64encode(u.encode()).decode().rstrip("=")
        try:
            return graph("https://graph.microsoft.com/v1.0/shares/%s/driveItem" % enc, token)
        except urllib.error.HTTPError as e:
            err = "HTTP %d %s" % (e.code, e.read()[:300])
    sys.exit("共有リンクからフォルダを調べられませんでした: %s" % err)


def setup(link):
    print("ブラウザで Microsoft アカウントにログインして、rclone を許可してください", flush=True)
    out = subprocess.run([rclone(), "authorize", "onedrive"], capture_output=True, text=True).stdout
    m = re.search(r"--->\s*(\{.*?\})\s*<---", out, re.S)
    if not m:
        sys.exit("許可を受け取れませんでした")
    tok = m.group(1)
    item = resolve(link, json.loads(tok)["access_token"])
    if "folder" not in item:
        sys.exit("共有リンクの先がフォルダではありません: %s" % item.get("name"))
    ref = item["parentReference"]
    conf = subprocess.run([rclone(), "config", "file"], capture_output=True, text=True).stdout.strip().splitlines()[-1]
    text = open(conf).read() if os.path.exists(conf) else ""
    text = re.sub(r"(?ms)^\[%s\]\n.*?(?=^\[|\Z)" % REMOTE, "", text)
    text += "\n[%s]\ntype = onedrive\ntoken = %s\ndrive_id = %s\ndrive_type = %s\nroot_folder_id = %s\n" % (
        REMOTE, tok.replace("\n", ""), ref["driveId"], ref.get("driveType", "personal"), item["id"])
    os.makedirs(os.path.dirname(conf), exist_ok=True)
    fd = os.open(conf, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(text)
    print("送り先: 「%s」（%d 項目）をリモート %s: として登録しました" % (item["name"], item["folder"].get("childCount", 0), REMOTE))
    subprocess.run([rclone(), "lsf", REMOTE + ":", "--max-depth", "1"])


def put(files, sub):
    dst = REMOTE + ":" + (sub.strip("/") if sub else "")
    for f in files:
        print("送信: %s → %s" % (os.path.basename(f), dst), flush=True)
        r = subprocess.run([rclone(), "copy", f, dst, "--stats", "30s", "--stats-one-line", "-v"])
        if r.returncode:
            sys.exit("送信に失敗しました: %s" % f)
    subprocess.run([rclone(), "lsl", dst, "--max-depth", "1"])


def main():
    ap = argparse.ArgumentParser()
    s = ap.add_subparsers(dest="cmd", required=True)
    p = s.add_parser("setup")
    p.add_argument("link")
    p = s.add_parser("put")
    p.add_argument("files", nargs="+")
    p.add_argument("--dir", default="")
    a = ap.parse_args()
    setup(a.link) if a.cmd == "setup" else put(a.files, a.dir)


if __name__ == "__main__":
    main()
