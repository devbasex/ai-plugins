"""要求仕様書の型と、読んだバイト列の解析、受け入れ条件のハッシュ値の計算（外部の I/O を持たない。#4735 の決定 2・決定 10）。

条件のハッシュ値は条件の文の SHA-256 の先頭 `DIGEST_CHARS` 桁で、チェックボックスの記号と先頭の番号は文に数えない。
条件の文は字下げした継続の行（`操作:`・`結果:` など）を含み、各行の前後の空白と空行は数えない。ただしコードブロックの中は、
コード本体の相対的な字下げと空行を数える。HTML コメントは数えない。
並べ替えとチェックの付け外しでは変わらず、文を直すと変わる。条件一覧のハッシュ値は、条件のハッシュ値を番号の順に
つないだもののハッシュ値である。
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Iterable, Sequence
from typing import Any, NamedTuple, Optional

from ndf.core import issue_docs, tracker
from ndf.core.plan import inputs_decide

# 条件と条件一覧のハッシュ値・実行を指す値・確認対象を指す値の桁数。ほかのモジュールはここを読む
DIGEST_CHARS = 12
# 行頭のチェックボックスの記号（`- [ ] `）。条件の本文の `[x]`・`[ ]` は記号でない
_CHECKBOX = re.compile(r"^\s*-\s+\[[ xX]\](?=\s|$)")
# 条件の先頭の番号（`1. `）。後ろに空白があるものだけ（`11.0` は文の一部）
_NUMBER = re.compile(r"^\d+\.(?:\s+|$)")
# 要求仕様書を持たないモード
_WITHOUT_REQUIREMENTS = "legacy-refactor"


class Criterion(NamedTuple):
    """受け入れ条件 1 つとそのハッシュ値。`number` は上から 1 始まり、`text` は記号と番号を除いた文。"""

    number: int
    text: str
    digest: str


def missing_gaps(numbers: Iterable[int], reason: str) -> list[dict[str, Any]]:
    """要求仕様書が無い番号ごとの欠け（結果 JSON の gaps の 1 件）。"""
    return [{"kind": "requirements", "name": f"#{n}", "reason": reason} for n in numbers]


class Doc(NamedTuple):
    """読んだ要求仕様書 1 本。`source` は読み先、`commit` は読んだコミット（作業場所なら None）。"""

    path: str
    source: str
    commit: Optional[str]
    issue: int
    body: str
    criteria: tuple[Criterion, ...]
    criteria_digest: str


class Lookup(NamedTuple):
    """番号ごとの要求仕様書と、見つからない番号。"""

    docs: dict[int, Doc]
    missing: tuple[int, ...]
    # 読み先を選ぶときに見つけた注意（移行で衝突して旧い形が新しい形と並んで残っていた、など）。結果の `warnings` へ入れる
    warnings: tuple[str, ...] = ()


class RequirementsError(Exception):
    """要求仕様書を読めない理由。`cause`・`detail`・`gaps` は結果 JSON の同じ名前の欄へ渡す。"""

    def __init__(self, cause: str, detail: str, gaps: Sequence[dict[str, str]] = ()) -> None:
        super().__init__(detail)
        self.cause = cause
        self.detail = detail
        self.gaps = list(gaps)


def _digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:DIGEST_CHARS]


def _sentence(text: str) -> str:
    """チェックボックスの記号より後ろの文を、条件の文にする。

    HTML コメントを除き、各行の前後の空白と空行を落とし、先頭の番号を除く。コードブロックの中の行は、
    リストに属する字下げだけを除いて残す。
    """
    first, *rest = inputs_decide.physical_lines(text) or [""]
    # 先頭の行は記号を除いてあるので、同じ字下げになるリスト項目の行にして、続きの行のコードブロックを読む
    marker = "- x "
    (head, _), *body = inputs_decide.uncommented([marker + first, *rest])
    head = head[len(marker) :].strip()
    lines = [head] if head else []
    for line, is_code in body:
        if is_code:
            lines.append(line)
        elif line.strip():
            lines.append(line.strip())
    return _NUMBER.sub("", "\n".join(lines), count=1)


def criterion_digest(block: str) -> str:
    """条件のハッシュ値。`block` は要求仕様書に書かれたままの、`- [ ] `・`- [x] `・`- [X] ` から始まる条件の行（続きの行を含めてよい）。

    除く記号は行頭の 1 つだけ。記号より後ろの文（`Criterion.text`）は受け取らない（文の先頭の `- [ ]` と区別できない）。
    行頭に記号が無ければ `ValueError`。
    """
    found = _CHECKBOX.match(block)
    if not found:
        raise ValueError(f"チェックボックスの行でない: {block!r}")
    return _digest(_sentence(block[found.end() :]))


def criteria_of(body: str) -> tuple[Criterion, ...]:
    """`## 受け入れ条件` のチェックボックスを上から番号を振って読む。同じ文の条件が 2 つあれば `RequirementsError`。"""
    sentences = [_sentence(c) for c in inputs_decide.criteria_blocks(body)]
    found = tuple(Criterion(n, text, _digest(text)) for n, text in enumerate(sentences, 1))
    numbers: dict[str, list[int]] = {}
    for c in found:
        numbers.setdefault(c.digest, []).append(c.number)
    repeated = ["・".join(str(n) for n in same) for same in numbers.values() if len(same) > 1]
    if repeated:
        raise RequirementsError("check_failed", f"受け入れ条件の文が重なる（条件の番号 {'、'.join(repeated)}）")
    return found


def criteria_list_digest(criteria: Sequence[Criterion]) -> str:
    """条件一覧のハッシュ値。条件を足す・消す・並べ替える・直すと変わる。"""
    return _digest("\n".join(c.digest for c in criteria))


def _issue_of(path: str) -> Optional[int]:
    """要求仕様書のパスの番号。新しい形（`issues/<番号>/requirements.md`）と旧い形（`issues/issue-<番号>-requirements.md`）のどちらも読む。

    旧い形は `current_path` で新しい形へ対応付けてから読むので、番号を複数持つ旧い名前（移す先が決まらない）は None になる。
    """
    current = issue_docs.current_path(path)
    numbers = issue_docs.dir_numbers(current)
    named = current.rpartition("/")[2] == issue_docs.KINDS[issue_docs.REQUIREMENTS_SUFFIX]
    return next(iter(numbers)) if named and len(numbers) == 1 else None


def parse_doc(path: str, raw: bytes, *, source: str, commit: Optional[str], repo: str) -> Doc:
    """バイト列を UTF-8 で読み、「元の Issue」の行と受け入れ条件を確かめて `Doc` にする。

    同じリポジトリの「元の Issue」の行は、ファイル名の番号 1 件だけと等しくなければならない（要求仕様書と Issue は 1 対 1。
    決定 11）。別のリポジトリの URL は数えない。欠け・ほかの番号・UTF-8 でない中身は `RequirementsError("check_failed")`。
    """
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise RequirementsError("check_failed", f"{path} を UTF-8 で読めない: {exc}") from None
    issue = _issue_of(path)
    if issue is None:
        raise ValueError(f"要求仕様書のパスでない: {path!r}")
    named = issue_docs.origin_issues(text, repo)
    if issue not in named:
        reason = (
            f"{path} の最初の ## より前に「元の Issue: https://github.com/{repo}/issues/{issue}」の行が無い"
            f"（Redmine のチケットなら「元の Issue: {tracker.github_ref(issue)}」）"
        )
        raise RequirementsError("check_failed", reason, [{"kind": "origin_issue", "name": f"#{issue}", "reason": reason}])
    others = sorted(named - {issue})
    if others:
        reason = f"{path} は #{issue} の要求仕様書で、ほかの Issue の要求を持たない。まとめ用の Issue の番号の要求仕様書に書き直す"
        gaps = [{"kind": "origin_issue", "name": f"#{n}", "reason": reason} for n in others]
        raise RequirementsError("check_failed", f"{reason}（#{'・#'.join(str(n) for n in others)}）", gaps)
    criteria = criteria_of(text)
    return Doc(path, source, commit, issue, text, criteria, criteria_list_digest(criteria))


def needs_requirements(mode: str) -> bool:
    """そのモードが要求仕様書を持つか。偽は `legacy-refactor` だけで、空の文字列は真。"""
    return mode != _WITHOUT_REQUIREMENTS
