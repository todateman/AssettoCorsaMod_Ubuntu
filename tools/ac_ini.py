#!/usr/bin/env python3
"""Assetto Corsa の ini（controls.ini / video.ini など）を、ほかの行を崩さずに書き換える。

AC・Content Manager が書いた ini は CRLF・コメント付きで、未知のキーも多い。
ここでは指定したキーの行だけを差し替え、ほかの行・順序・改行コードはそのまま残す。

使い方:
  ac_ini.py get   FILE SECTION.KEY ...        値を SECTION.KEY=VALUE の形で出力（無いキーは <delete>）
  ac_ini.py set   FILE SECTION.KEY=VALUE ...  値を設定（VALUE が <delete> ならキーを削除）
  ac_ini.py merge FILE OVERRIDES.ini          OVERRIDES.ini に書いたキーをすべて設定

`get` の出力はそのまま `set` に渡せるので、書き換える前の値の退避と復元に使える。

Content Manager は CSP の一部の設定を [__EXTRA_CM] の SYSTEM などに base64 で埋め込んでいる。
セクション名を `__EXTRA_CM.SYSTEM/SOFT_LOCK` のように書くと、その埋め込み ini の中を書き換える。
"""
import base64
import re
import sys

DELETE = "<delete>"
SECTION_RE = re.compile(r"^\s*\[(.+?)\]\s*$")
KEY_RE = re.compile(r"^\s*([^=;\s\[][^=]*?)\s*=")


class Ini:
    """行の並びを保ったまま、セクションとキーで値を読み書きする。"""

    def __init__(self, text):
        self.newline = "\r\n" if "\r\n" in text else "\n"
        self.bom = text.startswith("﻿")
        if self.bom:
            text = text[1:]
        self.lines = text.splitlines()

    def text(self):
        body = self.newline.join(self.lines)
        if self.lines:
            body += self.newline
        return ("﻿" if self.bom else "") + body

    def _section_range(self, section):
        """セクションの見出し行と、その次のセクションの見出し行（なければ末尾）の位置を返す。"""
        start = None
        for i, line in enumerate(self.lines):
            m = SECTION_RE.match(line)
            if not m:
                continue
            if start is not None:
                return start, i
            if m.group(1).strip().upper() == section.upper():
                start = i
        return (start, len(self.lines)) if start is not None else (None, None)

    def _find_key(self, section, key):
        start, end = self._section_range(section)
        if start is None:
            return None
        for i in range(start + 1, end):
            m = KEY_RE.match(self.lines[i])
            if m and m.group(1).strip().upper() == key.upper():
                return i
        return None

    def get(self, section, key):
        i = self._find_key(section, key)
        if i is None:
            return None
        value = self.lines[i].split("=", 1)[1]
        # 行末の「 ; 説明」は Content Manager が付ける注記なので値に含めない
        return re.split(r"\s;", value, maxsplit=1)[0].strip()

    def set(self, section, key, value):
        i = self._find_key(section, key)
        if value == DELETE:
            if i is not None:
                del self.lines[i]
            return
        line = f"{key}={value}"
        if i is not None:
            self.lines[i] = line
            return
        start, end = self._section_range(section)
        if start is None:
            # セクションが無ければ末尾に空行を挟んで追加する
            if self.lines and self.lines[-1].strip():
                self.lines.append("")
            self.lines += [f"[{section}]", line]
            return
        # セクション末尾の空行の手前に足す
        pos = end
        while pos - 1 > start and not self.lines[pos - 1].strip():
            pos -= 1
        self.lines.insert(pos, line)


def b64decode(s):
    return base64.b64decode(s + "=" * (-len(s) % 4)).decode("utf-8")


def b64encode(s):
    # Content Manager の書き方に合わせて末尾の = を付けない
    return base64.b64encode(s.encode("utf-8")).decode("ascii").rstrip("=")


def set_value(ini, section, key, value):
    if "/" in section:
        # 埋め込み ini（例: __EXTRA_CM.SYSTEM/SOFT_LOCK）
        outer, inner = section.split("/", 1)
        outer_section, outer_key = outer.rsplit(".", 1)
        inner_ini = Ini(b64decode(ini.get(outer_section, outer_key) or ""))
        inner_ini.newline = "\r\n"  # Content Manager は埋め込み ini も CRLF で書く
        inner_ini.set(inner, key, value)
        ini.set(outer_section, outer_key, b64encode(inner_ini.text()))
    else:
        ini.set(section, key, value)


def get_value(ini, section, key):
    if "/" in section:
        outer, inner = section.split("/", 1)
        outer_section, outer_key = outer.rsplit(".", 1)
        return Ini(b64decode(ini.get(outer_section, outer_key) or "")).get(inner, key)
    return ini.get(section, key)


def parse_assignment(arg):
    target, value = arg.split("=", 1)
    section, key = target.rsplit(".", 1)
    return section, key, value


def read_overrides(path):
    """上書き用 ini を (セクション, キー, 値) の並びとして読む。; と # で始まる行は注記として読み飛ばす。"""
    items, section = [], None
    with open(path, encoding="utf-8-sig") as f:
        for raw in f:
            line = raw.strip()
            if not line or line[0] in ";#":
                continue
            m = SECTION_RE.match(line)
            if m:
                section = m.group(1).strip()
                continue
            if "=" not in line or section is None:
                raise SystemExit(f"{path}: 読めない行です: {raw.rstrip()}")
            key, value = line.split("=", 1)
            items.append((section, key.strip(), value.strip()))
    return items


def main(argv):
    if len(argv) < 3 or argv[0] not in ("get", "set", "merge"):
        print(__doc__, file=sys.stderr)
        return 2
    cmd, path, args = argv[0], argv[1], argv[2:]
    with open(path, encoding="utf-8", newline="") as f:
        ini = Ini(f.read())

    if cmd == "get":
        for arg in args:
            section, key = arg.rsplit(".", 1)
            value = get_value(ini, section, key)
            print(f"{section}.{key}={DELETE if value is None else value}")
        return 0

    items = read_overrides(args[0]) if cmd == "merge" else [parse_assignment(a) for a in args]
    for section, key, value in items:
        set_value(ini, section, key, value)
    with open(path, "w", encoding="utf-8", newline="") as f:
        f.write(ini.text())
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
