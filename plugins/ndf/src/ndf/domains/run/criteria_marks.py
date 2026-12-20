"""Issue の受け入れ条件の行のチェック（#6457）: 確かめたと回答した条件を本文の `- [x]` に写し、AI が何も変えなかった Issue を閉じてよいかを決める。

確かめた条件とテストは、コードを書く工程の回答の承認の材料の受け入れ条件（`material.answered_criteria` の `met`・`test`）から読む。
PR の本文の「確かめたこと」は、同じ回答が受け入れ条件ごとに書く。条件の文は、空白・句読点・末尾の括弧書きの違いを除いて照らす。
見るのは本文の `## 受け入れ条件` の章のチェックボックスの行だけで、ほかの章（`## 着手の条件` など）の行は変えない。

確かめた根拠（回答の `test`）は 3 種類（#6491）: テストの名前、ファイルの場所（パスと、`#セクション` か `の「セクション」` を添えたセクション）、Issue・PR の URL。
ファイルの場所は、そのファイルが既定のブランチにあると確かめたものだけを認める（`without_files`）。

`decide:` の行（設計の承認・方針の選択）は、人かレフェリーの承認で満たす（#6524）。承認の回答を Issue に書くときは、着手の条件の行と一緒に
受け入れ条件の同じ判断の行にも、回答者と時刻を添えてチェックを付ける（`decided_body`）。チェックの無い行も、本文の `## 進行` か
`## ndf supervisor の追記` に同じ判断の承認の記録があるか、着手の条件の同じ判断の行が承認で済んでいれば満たされたとする（`approved_decisions`）。
設計の承認は、文の書き方（`設計の承認: <PR>`・`設計の承認（オーナー）`）が違っても 1 つの Issue に 1 つの判断として照らす。
"""

from __future__ import annotations

import re
from collections.abc import Collection, Mapping, Sequence
from typing import Any, Optional

from ndf.core.issue_sections import HEADING
from ndf.domains.run import design_gate, start_conditions

# 受け入れ条件の章の、チェックの付いていない行（字下げなし）
_OPEN = re.compile(r"^- \[ \](?=\s)\s*(\S.*?)\s*$")
# 受け入れ条件の章の、チェックの付いた行（字下げなし）
_CHECKED = re.compile(r"^- \[[xX]\](?=\s)\s*(\S.*?)\s*$")
_BOX = re.compile(r"^\s*(?:[-*]\s+)?(?:\[[ xX]\]\s*)?")
# 照らすときに除く、末尾の括弧書き（「（単体テスト）」など）と、空白・記号
_TAIL = re.compile(r"\s*[（(][^（）()]*[）)]\s*$")
_NOISE = re.compile(r"[\s`*_、。，．,.・:：;；!！?？「」『』（）()]+")
# 根拠の種類（#6491）。Issue・PR の URL と、ファイルの場所（拡張子のあるパスに、セクションを `#セクション` か `の「セクション」` で添えてよい）。ほかはテストの名前
TEST, FILE, LINK = "テスト", "ファイル", "Issue・PR"
# `decide:` の行を満たした根拠の種類（#6524）。根拠の文はこの語で始める
RECORD = "承認の記録"
# `decide:` の行を承認で満たした記録を書く章の見出しの頭（`ndf supervisor` の判断の追記）
NOTES_HEADING = "## ndf supervisor の追記"
# レフェリーが決めたことを本文の `## 進行` と行のチェックに残すときの頭（#6488）
REFEREE_DECIDED = "レフェリーが決めた"
# 承認の記録とみなす語（人の回答の「承認する」と、レフェリーが決めたこと）
_APPROVED = ("承認", REFEREE_DECIDED)
_DECIDE = f"{start_conditions.DECIDE}:"
_LINK = re.compile(r"^<?https?://\S+/(?:issues|pull)/\d+\S*?>?$")
_FILE = re.compile(r"^`?(?P<path>[\w.-]+(?:/[\w.-]+)*\.\w+)`?(?:#\S.*|\s*の?\s*「[^」]+」.*)?$")


def _comparable(text: str) -> str:
    """条件の文を照らす形。行頭のチェックボックスと、末尾の括弧書き・空白・記号を除く。"""
    return _NOISE.sub("", _TAIL.sub("", _BOX.sub("", text.strip())))


def tested_criteria(rows: Sequence[Mapping[str, Any]]) -> dict[str, str]:
    """受け入れ条件ごとの可否 `rows`（`material.answered_criteria`）のうち、満たしたと回答して根拠（`kind`）のあるもの（照らす形 → 根拠）。"""
    return {_comparable(r["criterion"]): r["test"] for r in rows if r["met"] and r["test"]}


def kind(evidence: str) -> str:
    """根拠 `evidence` の種類（`TEST`・`FILE`・`LINK`）。"""
    text = evidence.strip()
    if text.startswith(RECORD):
        return RECORD
    if _LINK.match(text):
        return LINK
    return FILE if _FILE.match(text) else TEST


def file_paths(done: Mapping[str, str]) -> dict[str, str]:
    """確かめた条件 `done` のうち、根拠がファイルの場所のもの（照らす形 → パス）。"""
    found = {key: _FILE.match(evidence.strip()) for key, evidence in done.items()}
    return {key: hit["path"] for key, hit in found.items() if hit}


def without_files(done: Mapping[str, str], missing: Collection[str]) -> dict[str, str]:
    """確かめた条件 `done` から、根拠のファイル（`file_paths`）が既定のブランチに無い `missing` ものを除いた条件。"""
    gone = {key for key, path in file_paths(done).items() if path in missing}
    return {key: evidence for key, evidence in done.items() if key not in gone}


def _open_rows(lines: Sequence[str], row: re.Pattern[str] = _OPEN) -> list[tuple[int, str]]:
    """本文の行 `lines` のうち、`## 受け入れ条件` の章の `row` に当たる行（既定はチェックの付いていない行）の (添字, 文)。"""
    rows, inside = [], False
    for i, line in enumerate(lines):
        if line.startswith(("# ", "## ")):
            inside = line.strip() == HEADING
            continue
        found = row.match(line) if inside else None
        if found:
            rows.append((i, found[1]))
    return rows


def open_criteria(body: str) -> list[str]:
    """本文の `## 受け入れ条件` の章の、チェックの付いていない条件の文（上から）。"""
    return [text for _, text in _open_rows(body.split("\n"))]


def checked_body(body: str, done: Mapping[str, str]) -> Optional[str]:
    """本文の受け入れ条件のうち、確かめた条件 `done`（`tested_criteria`）に当たる行の先頭を `- [x]` にした本文。変える行が無ければ None。"""
    lines = body.split("\n")
    hits = [i for i, text in _open_rows(lines) if _comparable(text) in done]
    for i in hits:
        lines[i] = lines[i].replace("- [ ]", "- [x]", 1)
    return "\n".join(lines) if hits else None


def left_criteria(body: str, done: Mapping[str, str], unmet: Sequence[str]) -> list[str]:
    """確かめた条件 `done` で満たされない条件: 本文のチェックの無い条件のうち `done` に無いものと、AI が満たせないと回答した `unmet`。"""
    return [*(text for text in open_criteria(body) if _comparable(text) not in done), *unmet]


def grounds(body: str, done: Mapping[str, str], pull: str) -> str:
    """AI が何も変えなかった Issue を閉じる根拠の章。マージ済みの PR `pull` と、チェックを付けた条件ごとの根拠とその種類（`kind`）。"""
    keys = [(text, done[_comparable(text)]) for text in open_criteria(body) if _comparable(text) in done]
    rows = "\n".join(f"- {text}: {evidence}（{kind(evidence)}）" for text, evidence in keys)
    return (
        "## ndf run が閉じた理由（受け入れ条件が実装と根拠で満たされている）\n\n"
        f"流し直した ndf run の AI は何も変えなかった。実装はマージ済みの {pull} にあり、"
        f"受け入れ条件は次の根拠（種類は {TEST}・{FILE}・{LINK}）で確かめた:\n\n{rows}"
    )


def _judgement(text: str, anywhere: bool = False) -> Optional[str]:
    """`decide:` で始まる文 `text` が指す判断の照らす形。設計の承認は書き方によらず 1 つ。当たらなければ None（#6524）。
    `anywhere` なら、記録の行のように `decide:` が文の途中にあってもよい。"""
    text = _BOX.sub("", text.strip())
    found = text.find(_DECIDE)
    if found < 0 or (found > 0 and not anywhere):
        return None
    rest = text[found + len(_DECIDE) :].strip()
    return design_gate.NAME if rest.startswith(design_gate.NAME) else _comparable(rest)


def _same_judgement(want: str, text: str) -> bool:
    """判断の照らす形 `want` と、文 `text` の `decide:` の後ろが同じ判断を指すか。記録は後ろに回答者・時刻・理由が続いてよい。"""
    got = _judgement(text, anywhere=True)
    if got is None or not want:
        return False
    return got == want if want == design_gate.NAME else got.startswith(want)


def decided_body(body: str, condition: str, note: str) -> Optional[str]:
    """本文の受け入れ条件のうち、`decide:` の行 `condition` と同じ判断のチェックの無い行を `- [x]` にし、末尾に `note`（回答者と時刻）を
    足した本文。変える行が無ければ None（#6524）。"""
    want = _judgement(condition)
    if want is None:
        return None
    lines = body.split("\n")
    hits = [(i, text) for i, text in _open_rows(lines) if _judgement(text) is not None and _same_judgement(want, text)]
    for i, text in hits:
        lines[i] = f"- [x] {text}（{note}）"
    return "\n".join(lines) if hits else None


def _approval_lines(lines: Sequence[str], headings: Sequence[str]) -> list[str]:
    """承認の記録の行: 見出しの頭が `headings` の章の行と、`## 着手の条件` のチェックの付いた行。"""
    found, inside, checked_only = [], False, False
    for line in lines:
        if line.startswith(("# ", "## ")):
            head = line.strip()
            checked_only = head == start_conditions.HEADING
            inside = checked_only or head.startswith(tuple(headings))
            continue
        if inside and line.strip() and (not checked_only or re.match(r"^\s*[-*]\s+\[[xX]\]", line)):
            found.append(line.strip())
    return found


def _approves(record: str, criterion: str) -> bool:
    """記録の行 `record` が承認を表すか。判断の文 `criterion` が含む語（「設計の承認」など）は数えない。"""
    return any(record.count(word) > criterion.count(word) for word in _APPROVED)


def approved_decisions(body: str, headings: Sequence[str]) -> dict[str, str]:
    """本文の受け入れ条件のチェックの無い `decide:` の行のうち、同じ判断の承認の記録があるもの（照らす形 → 根拠）。
    記録を読むのは、見出しの頭が `headings` の章（`## 進行`・`## ndf supervisor の追記`）と、`## 着手の条件` のチェックの付いた行（#6524）。"""
    lines = body.split("\n")
    records = _approval_lines(lines, headings)
    done: dict[str, str] = {}
    for _, text in _open_rows(lines):
        want = _judgement(text)
        hit = None if want is None else next((r for r in records if _same_judgement(want, r) and _approves(r, text)), None)
        if hit is not None:
            done[_comparable(text)] = f"{RECORD}: {hit}"
    return done


def design_pending(body: str, unmet: Sequence[str], headings: Sequence[str]) -> bool:
    """設計の承認が決まっていないか（#6551）。本文の受け入れ条件のチェックの無い行か、残り `unmet` に設計の承認があり、
    同じ判断の決まった記録が無ければ真。決まった記録は、`## 着手の条件` と `## 受け入れ条件` のチェックの付いた行（承認・変更要求の
    どの回答でも。受け入れ条件は #6554）と、見出しの頭が `headings` の章（`## 進行`・`## ndf supervisor の追記`）の承認の記録である。"""
    lines = body.split("\n")
    asked = [*(text for _, text in _open_rows(lines)), *unmet]
    if not any(_judgement(text) == design_gate.NAME for text in asked):
        return False
    if any(_judgement(text) == design_gate.NAME for _, text in _open_rows(lines, _CHECKED)):
        return False
    criterion = f"{_DECIDE} {design_gate.NAME}"
    decided = (
        r
        for r in _approval_lines(lines, headings)
        if _same_judgement(design_gate.NAME, r) and (re.match(r"^[-*]\s+\[[xX]\]", r) or _approves(r, criterion))
    )
    return next(decided, None) is None


def has_design(body: str) -> bool:
    """本文の受け入れ条件か `## 着手の条件` に、設計の承認の行がもうあるか（チェックの有無によらない。#6587）。"""
    lines = body.split("\n")
    rows = [text for _, text in (*_open_rows(lines), *_open_rows(lines, _CHECKED))]
    return any(_judgement(text) == design_gate.NAME for text in rows) or any("design" in c for c in start_conditions.read_conditions(body))


def waiting_design(body: str, unmet: Sequence[str]) -> Optional[str]:
    """待っている設計の PR（#6554）。`## 着手の条件` の設計の承認の行、受け入れ条件のチェックの無い行、残り `unmet` の順に、
    設計の承認の文が持つ PR を探す。どれにも無ければ None。"""
    starts = [c["design"] for c in start_conditions.read_conditions(body) if "design" in c and not c["checked"]]
    texts = [*(text for _, text in _open_rows(body.split("\n"))), *unmet]
    found = (design_gate.pr_in(text) for text in texts if _judgement(text) == design_gate.NAME)
    return next(iter([*starts, *(pr for pr in found if pr is not None)]), None)
