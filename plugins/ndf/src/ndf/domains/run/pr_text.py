"""`ndf run` が出す PR の本文を GitHub の上限（65,536 文字）に収める（#6111）。

本文はセクション（`Part`）の並びで組む。上限を超えたら、落とせないセクション（`Issue:`・`Refs`/`Closes`・満たしていない受け入れ条件・
`ndf-run:` の記録）を残し、長いセクションから縮めて、縮めたことを本文に書く。変えた文書が多いときは `Docs:` の行をディレクトリと数だけにする。

PR の題・本文とコミットのメッセージは `harmless` を通す（#6229）。AI の要約や写した条件に、その PR の Issue でない Issue を閉じる
closing keywords（`closed: #5778`）や、push と pull_request の workflow を起動しない、CI を飛ばすマーカー（`[skip ci]`）が入ると、
マージで未実装の Issue が閉じるか、必須チェックが来ないまま PR が止まるため。
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass
from typing import Optional

from ndf.adapters.github_pulls import issue_number_in
from ndf.contracts.closing import defuse

# GitHub の PR の本文の上限は 65,536 文字。数え方の差で断られないよう余裕を取る
LIMIT = 60_000
# 本文の先頭に置く、元の Issue へのリンクの行の頭（`ndf run` が出した PR と見分ける。#7045）
ISSUE_LINE = "Issue: "
# `Docs:` の行にパスを並べる件数の上限。超えたら先頭のディレクトリごとの数にする
DOCS_LISTED = 50
# 縮めたセクションの末尾に付けるマーカー
CUT = "\n…（PR の本文の上限に収めるため、ここから後を省いた）\n\n"
# 縮めたときに本文へ足す注記
SHRUNK = "PR の本文が GitHub の上限を超えるので、長いセクションを縮めた。\n\n"
# GitHub Actions が CI を飛ばすマーカー（https://docs.github.com/en/actions/managing-workflow-runs-and-deployments/managing-workflow-runs/skipping-workflow-runs）。
# 角かっこで囲んだ 5 通りと、メッセージの末尾の trailer の `skip-checks: true`
_SKIP_MARK = re.compile(r"\[((?:skip|no) ci|ci skip|skip actions|actions skip)\]", re.IGNORECASE)
_SKIP_TRAILER = re.compile(r"^[ \t]*skip-checks[ \t]*:[ \t]*true[ \t]*$\n?", re.IGNORECASE | re.MULTILINE)


@dataclass(frozen=True)
class Part:
    """本文のセクション。`keep` のセクションは縮めない。"""

    text: str
    keep: bool = False


def docs_line(docs: str) -> str:
    """記録の `docs`（`, ` で並べた変えた文書）を本文の `Docs:` の行の中身にする。多いときは先頭のディレクトリごとの数だけにする（例: `docs/ 2,327 件`）。"""
    paths = docs.split(", ")
    if len(paths) <= DOCS_LISTED:
        return docs
    places = Counter(p.split("/", 1)[0] + "/" if "/" in p else p for p in paths)
    return ", ".join(f"{place} {count:,} 件" for place, count in sorted(places.items()))


def within_limit(parts: list[Part], limit: int = LIMIT) -> str:
    """セクションをつないだ本文。`limit` を超えるなら、`keep` でないセクションを長いものから縮め、縮めたことを縮めるセクションの後（残す末尾のセクションの前）に書く。"""
    texts = [p.text for p in parts]
    if len("".join(texts)) <= limit:
        return "".join(texts)
    over = len("".join(texts)) + len(SHRUNK) - limit
    while over > 0:
        cuttable = [i for i, p in enumerate(parts) if not p.keep and len(texts[i]) > len(CUT)]
        if not cuttable:
            break
        i = max(cuttable, key=lambda j: len(texts[j]))
        kept = max(0, len(texts[i]) - len(CUT) - over)
        before = len(texts[i])
        texts[i] = texts[i][:kept].rstrip() + CUT
        over -= before - len(texts[i])
    at = max((i + 1 for i, p in enumerate(parts) if not p.keep), default=0)
    return "".join([*texts[:at], SHRUNK, *texts[at:]])


def harmless(text: str, repo: str, number: Optional[int]) -> str:
    """`ndf run` が書く PR の題・本文・コミットのメッセージ `text` から、リポジトリ `repo` の Issue `number` のほかを閉じる closing keywords の語と、
    CI を飛ばすマーカーを外す（`closed: #5778` → `#5778`、`[skip ci]` → `skip ci`。`skip-checks: true` の行は消す）。
    `number` が None（Issue の管理先が GitHub Issues でない。#6347）なら、closing keywords をすべて外す。"""
    kept = defuse(text, lambda ref: number is not None and issue_number_in(ref, repo) == number)
    return _SKIP_TRAILER.sub("", _SKIP_MARK.sub(lambda m: m.group(1), kept))
