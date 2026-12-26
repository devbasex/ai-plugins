"""リリースの承認で一部の Issue だけに付いた変更要求（#7280）: 回答の文の読み方と、直しの Issue の題と本文。文を読んで文を返すだけの関数を置く。

起票する側（`domains.queue.release_fixes`）と、要求の承認の要否を見分ける側（`need_approval`）が同じ見出しを使うよう、ここに置く。
"""

from __future__ import annotations

import re
from typing import Any

from ndf.core import tracker

# 直しの Issue の本文の、変更要求の章の見出し。人が直す所を決めたので、`ndf run` は要求の承認を重ねて求めない
HEADING = "## リリースの承認で付いた変更要求"
# 回答の文の、1 件の変更要求の頭。文の途中で挙げただけの番号と読み違えないよう、番号のすぐ後にコロンがあるものだけを読む
_TARGET = re.compile(rf"(?:^|(?<=\s))(?:[-*・][ \t]*)?(?:{tracker.TICKET_MARK_FORMS}|#)(\d+)[ \t]*[:：]", re.MULTILINE)


def parse_changes(text: str) -> list[dict[str, Any]]:
    """回答の文から、変更要求の付いた Issue（`issue`）と直す所（`text`）を読む。1 件は `#<番号>: <直す所>` で、次の `#<番号>:` の前まで続く。

    直す所の無いものは読まない。同じ Issue が 2 度出たら 1 件にまとめる。1 件も無ければ空。"""
    heads = list(_TARGET.finditer(text))
    ends = [*(h.start() for h in heads[1:]), len(text)]
    return merge_changes([{"issue": int(h.group(1)), "text": text[h.end() : end]} for h, end in zip(heads, ends)])


def merge_changes(changes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """同じ Issue の直す所を 1 件にまとめ、直す所の無いものを除く。"""
    said: dict[int, list[str]] = {}
    for change in changes:
        if text := str(change["text"]).strip():
            said.setdefault(int(change["issue"]), []).append(text)
    return [{"issue": number, "text": "\n".join(texts)} for number, texts in said.items()]


def fix_title(name: str, release: str, head: str) -> str:
    """直しの Issue の題。`name` は変更要求の付いた Issue、`release` は承認を求めたリリース、`head` はその先頭。
    承認を求めるたびに違う題になるので、前の回の直しの Issue を使い回さない。"""
    return f"リリースの変更要求: {name} の直し（{release} の承認。先頭 {head[:12]}）"


def fix_body(name: str, release: str, where: str, text: str) -> str:
    """直しの Issue の本文。`where` は承認を求めた版上げの PR かコミットの URL。直す所は、本文の見出しと読まれないよう引用にする。"""
    quoted = "\n".join(f"> {line}".rstrip() for line in text.splitlines())
    return (
        f"{HEADING}\n\n"
        f"{release} のリリースの承認で、{name} に変更要求が付いた。この Issue が閉じるまで、そのリリースを出さない。"
        "閉じると、直しを含むリリースの承認をもう一度求める。\n\n"
        f"- 変更要求の付いた Issue: {name}\n"
        f"- 承認を求めたリリース: {where}\n\n"
        f"### 直す所\n\n{quoted}\n\n"
        f"## 受け入れ条件\n\n- [ ] {name} の、上の「直す所」に書かれたことが直っている（テスト）\n"
    )
