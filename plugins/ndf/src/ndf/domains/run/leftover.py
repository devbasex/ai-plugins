"""マージした PR に残った受け入れ条件: PR の本文に載せるマーカーと、残りが確かめだけの Issue を流さないかの判定（#6059）。

マーカーは `ndf run` の PR の本文に置く。マージと同時にどのマシンからも読め、マージとマーカーの間に別のマシンが流す隙ができない。
マーカーは残りの条件の一覧と、HTML コメントの中の「残りにコードの作業があるか」「Issue の条件のハッシュ値」である。
本文の人が書いた所のハッシュ値（`authored_hash`）は、続きから始める Issue の本文が実装の後に人の手で変わったかを見分ける（#6252）。
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping, Sequence
from typing import Any, Optional

from ndf.core import issue_body, issue_sections
from ndf.domains.run import criteria_marks, design_first, design_gate, start_conditions
from ndf.domains.run.issues import NO_COMMENTS

# 記録と進み具合の行の項目の名前: 残りにコードの作業があるか・PR を書いた時点の Issue の条件のハッシュ値
CODE, CONDITIONS = "unmet_code", "conditions"
# 記録の項目の名前: 実装の工程が読んだ Issue の本文の、人が書いた所のハッシュ値（`authored_hash`。#6252）
AUTHORED = "authored"
# PR の本文の、残りの条件の一覧の前の 1 行
_HEAD = "満たしていない受け入れ条件（Issue は開いたまま残す）:"
# マージの後に確かめるだけの条件の行の頭（#6687）
_CHECKS = (f"{start_conditions.CHECK}:", f"{start_conditions.HUMAN}:")
_LIST = re.compile(rf"^{re.escape(_HEAD)}\n((?:- .*(?:\n|\Z))+)", re.MULTILINE)
_MARK = re.compile(r"<!-- ndf-run: code=(yes|no) conditions=([0-9a-f]+) -->")
# 進み具合を書く Issue の本文の見出し
PROGRESS_SECTION = issue_body.PROGRESS_HEADING
# 残りの確かめが済んだことを人か AI が書く、Issue の本文の見出し `## 進行` の中身（#5906）
# NDF が Issue の本文へ足す章の見出しの頭（追記・閉じた理由・再発・ロックの取り直し・着手の条件・進行・確かめの結果・先に作るかの判定）。人の書き換えと見分ける（#6544）
NDF_HEADINGS = (
    "## ndf supervisor",
    "## ndf run",
    "## 再発（",
    start_conditions.HEADING,
    PROGRESS_SECTION,
    start_conditions.RESULTS_HEADING,
    design_first.HEADING,
)
_PROGRESS = re.compile(rf"^{re.escape(PROGRESS_SECTION)}[ \t]*\n(.*?)(?=^## |\Z)", re.MULTILINE | re.DOTALL)


def progress_of(body: Optional[str]) -> Optional[str]:
    """本文の `## 進行` の中身（次の `## ` の見出しまで）。見出しが無ければ None。"""
    found = _PROGRESS.search(body) if body is not None else None
    return None if found is None else found[1].strip()


def conditions_hash(body: str) -> str:
    """Issue の本文の受け入れ条件と `## 進行` のハッシュ値。チェックの有無とほかの章の追記では変わらない。"""
    text = body.removesuffix(NO_COMMENTS)  # `Outside.issue` が足した決まりは Issue に書かれた文でない
    blocks = [" ".join(block.split()) for block in issue_sections.criteria_blocks(text)]
    return hashlib.sha256(json.dumps([blocks, progress_of(text)], ensure_ascii=False).encode()).hexdigest()[:16]


def authored_hash(body: str) -> str:
    """Issue の本文のうち人が書いた所（`authored_text`）のハッシュ値。空白の違いでは変わらない。

    実装の工程が読んだ本文と、続きから始める時の本文を比べ、人の手で変わったかを見分ける（#6252）。"""
    return hashlib.sha256(" ".join(authored_text(body).split()).encode()).hexdigest()[:16]


def authored_text(body: str) -> str:
    """Issue の本文のうち人が書いた所。NDF が足す章（`NDF_HEADINGS` で始まる見出しから次の `## ` まで）を除く。"""
    kept, ours = [], False
    for line in body.removesuffix(NO_COMMENTS).splitlines():
        if line.startswith("## "):
            ours = line.startswith(NDF_HEADINGS)
        if not ours:
            kept.append(line)
    return "\n".join(kept)


def code_left(left: Mapping[str, Any]) -> bool:
    """残り `left`（`unmet`・`unmet_code`）にコードの作業があるか。AI がコードの作業があると回答したか、条件の形
    （`after:`・`count:`・`human:`）で書かれていない行（「未実装」など）が 1 つでもあれば真（#6312）。
    ただし残りが `check:` と `human:` の行だけなら、AI の回答や環境の名前の書き方によらず偽（マージの後に確かめるだけ。#6687）。

    確かめ待ちは人の作業か名指しした Issue・検索を待つ状態なので、形の無い行を待たせると作られないまま残る。"""
    if only_checks(left["unmet"]):
        return False
    return bool(left.get(CODE)) or not all(start_conditions.typed(u) for u in left["unmet"])


def only_checks(unmet: Sequence[str]) -> bool:
    """満たせなかった条件 `unmet` が 1 行以上あり、どれも `check:` か `human:` で始まる（マージの後に環境か人が確かめるだけの）行か（#6687）。"""
    return bool(unmet) and all(" ".join(u.split()).startswith(_CHECKS) for u in unmet)


def waits(left: Mapping[str, Any], body: Optional[str]) -> bool:
    """残り `left`（`unmet`・`unmet_code`・`conditions`）のある Issue を流さずに確かめを待つか。`body` は今の Issue の本文。

    設計に「変更要求」の回答があれば、設計を直すので待たない（`criteria_marks.redesign_of`。#7192）。
    残りか受け入れ条件に決まっていない設計の承認があれば（`design_waits`）、コードの作業が残っていても待つ（#6551）。
    ほかは、残りにコードの作業があるか（`code_left`）、マージした後に受け入れ条件か `## 進行` が書き換えられていれば偽。
    条件のハッシュ値を持たない前のバージョンの残りは、`## 進行` が書かれるまで待つ。"""
    if criteria_marks.redesign_of(body) is not None:
        return False
    if design_waits(left["unmet"], body):
        return True
    if code_left(left):
        return False
    if left.get(CONDITIONS) is None:
        return not progress_of(body)
    return bool(left[CONDITIONS] == conditions_hash("" if body is None else body))


def design_waits(unmet: Sequence[str], body: Optional[str]) -> bool:
    """残り `unmet` か、今の Issue の本文 `body` の受け入れ条件に、まだ決まっていない設計の承認があるか（#6551）。
    本文を読めなければ（None）、残りの設計の承認だけで決める。"""
    headings = (PROGRESS_SECTION, criteria_marks.NOTES_HEADING)
    return criteria_marks.design_pending("" if body is None else body, unmet, headings)


def decision_waits(unmet: Sequence[str], body: Optional[str]) -> bool:
    """残り `unmet` か、今の Issue の本文 `body` の受け入れ条件に、回答の無い `decide:` の判断（設計の承認を含む）が残るか（#6779）。"""
    headings = (PROGRESS_SECTION, criteria_marks.NOTES_HEADING)
    return criteria_marks.decision_pending("" if body is None else body, unmet, headings)


def pull_note(data: Mapping[str, Any]) -> str:
    """PR の本文へ載せる、記録 `data` の残りの条件の一覧とマーカー。"""
    lines = "\n".join(f"- {' '.join(u.split())}" for u in data["unmet"])
    note = f"{_HEAD}\n{lines}"
    if data.get(CONDITIONS) is None:  # 前のバージョンが書き始めた記録
        return note
    return f"{note}\n\n<!-- ndf-run: code={'yes' if code_left(data) else 'no'} conditions={data[CONDITIONS]} -->"


def read_note(pull_body: str) -> Optional[dict[str, Any]]:
    """PR の本文の残りの条件（`unmet`・`unmet_code`・`conditions`）。一覧が無ければ None。"""
    text = pull_body.replace("\r\n", "\n")
    lists = list(_LIST.finditer(text))
    if not lists:
        return None
    found = lists[-1]  # 一覧は本文の終わりに置く。AI が書いた要約の中の同じ文は読まない
    mark = _MARK.search(text, found.end())
    return {
        "unmet": [line.removeprefix("- ") for line in found[1].splitlines()],
        CODE: mark is not None and mark[1] == "yes",
        CONDITIONS: mark[2] if mark is not None else None,
    }


def before_text(before: Optional[Mapping[str, Any]]) -> str:
    """続きから流す Issue の AI の指示で本文の後ろに足す、マージ済みの PR と残りの条件。無ければ空。"""
    if before is None:
        return ""
    lines = "\n".join(f"- {u}" for u in before["unmet"])
    return (
        f"\n\n## マージ済みの PR（ndf run）\n\nPR #{before['pr']} がマージ済みで、次の条件が残った。マージ済みの変更は作り直さず、"
        f"この残りと、PR の後に書き換えられた受け入れ条件だけを作る。\n\n{lines}"
    )


def redesign_text(body: str) -> str:
    """設計に「変更要求」の回答がある Issue の本文 `body` の後ろに足す、設計を直す指示（#7192）。回答が無ければ空。"""
    design = criteria_marks.redesign_of(body)
    if design is None:
        return ""
    return (
        f"\n\n## 設計への変更要求（ndf run）\n\nマージ済みの設計 {design} に、人が「{issue_body.CHANGE}」と回答した。この PR では、本文の `{issue_body.FIXES}` と "
        f"`{PROGRESS_SECTION}` の回答に沿って設計の文書を直す（マージ済みの変更でも、設計は直してよい）。作りは入れない。"
        f"前の回答を承認と数えない。\n\n{design_gate.ANSWERS}"
    )
