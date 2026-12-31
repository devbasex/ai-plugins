"""対話の Claude の入力欄だけを真似る偽の画面（#7893）。引数: 起動のマーカーのファイル・見えたことを書く JSON のファイル。

本物の Claude（2.1.358）の端末に直接書いて測った、次の受け取り方を真似る。

- 貼り付けの括り（bracketed paste）の中の文字は、そのまま入力欄に入る
- 括りの外で Enter だけが届けば送信、文字と Enter が 1 回で届けば全体を貼り付けと見なし、Enter は改行として入力欄に入る

起動の直後は忙しくて入力を読めない。そのため、起動のマーカーを書いてから、Enter が届くまでの入力を 1 回で届いたものとして扱う。
"""

from __future__ import annotations

import json
import os
import re
import sys
import tty
from pathlib import Path

PASTE = re.compile(r"\x1b\[200~(.*?)\x1b\[201~", re.S)


def main(started: Path, seen: Path) -> None:
    tty.setraw(0)
    started.touch()
    submitted, box = [], ""
    while True:
        data = b""
        while not data.endswith(b"\r"):
            data += os.read(0, 65536)
        text = data.decode()
        box += "".join(PASTE.findall(text))
        typed = PASTE.sub("", text)
        if typed == "\r":
            submitted.append(box)
            box = ""
        else:
            box += typed.replace("\r", "\n")
        part = seen.with_suffix(".part")
        part.write_text(json.dumps({"submitted": submitted, "box": box}), encoding="utf-8")
        part.replace(seen)


if __name__ == "__main__":
    main(Path(sys.argv[1]), Path(sys.argv[2]))
