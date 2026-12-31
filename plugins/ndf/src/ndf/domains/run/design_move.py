"""設計の承認を待つ Issue を、要求の承認へ 1 回だけ移し替える（#7077）。

`ndf supervisor` は条件待ちの Issue を（`queue.observe.replace_designs`）、`ndf run` は受け入れ条件の見直しに入った Issue を移し替える。
受け入れ条件の設計の承認の行を要求の承認の行に置き換え、着手の条件の設計の承認の行には、置き換えたと書いてチェックを付ける。
設計の PR は閉じず、要求の承認の行に書き残して、承認の材料をまとめる AI と、コードを書く AI が読む。
承認の済んだ設計は移し替えない。途中で落ちても、もう一度行えば同じ結果になる。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import date
from typing import Any, NamedTuple, Optional, Protocol

from ndf.adapters import github, github_queue
from ndf.adapters.github_pulls import pull_url
from ndf.core.issue_sections import HEADING as CRITERIA
from ndf.domains.run import criteria_marks, design_first, design_gate, leftover, remeasure, requirement_gate, start_conditions

REPLACED = requirement_gate.REPLACED
# 「変更要求」の回答の付いた行を置き換えたときの、回答者と時刻の前の文。設計の承認へ戻すときに、元の回答へ戻す（#7377）
_REPLACED_CHANGE = f"（{REPLACED}。{criteria_marks.CHANGED.removeprefix('（')}"
# AI の指示に入れる設計の文書の差分の文字数の上限。超えた分は PR で読む
TEXT_MAX = 60_000


class _Criteria(start_conditions.Sections, Protocol):
    """本文の章に加えて、受け入れ条件も足せるもの（`trackers.Tracker`）。"""

    def add_criterion(self, number: int, text: str) -> None: ...


class _Labeled(start_conditions.Sections, Protocol):
    """本文の章に加えて、ラベルも足せるもの（`trackers.Tracker`）。"""

    def add_label(self, number: int, name: str) -> None: ...


def ask_requirement(issues: _Criteria, number: int) -> None:
    """Issue `number` の受け入れ条件に、要求の承認を求める行を足す。もう設計か要求の承認の行があれば足さない（#6587・#7077）。"""
    body = issues.body(number)
    if not (criteria_marks.has_design(body) or criteria_marks.has_requirement(body)):
        issues.add_criterion(number, requirement_gate.criterion())


def unwritten_rows(left: Mapping[str, Any], body: str, pull: str) -> list[str]:
    """マージ済みの PR `pull`（URL）の残り `left`（`unmet`・`unmet_code`）のうち、本文 `body` の着手の条件へ書かれずに失われた行（#7801）。
    マージの直後の書き込みが届かなかったと読むのは、残りの設計の承認の行が本文に無く、承認も「変更要求」も記録に無いときだけで、ほかは空。
    コードの作業が残れば設計の承認の行だけ（`steps.wrap_up` と同じ）。設計の承認の行は最後に置く（途中まで書けても、次にまた失われたと読める）。"""
    unmet = start_conditions.with_design_pr(left["unmet"], pull)
    designs = start_conditions.design_approvals(unmet)
    if criteria_marks.redesign_of(body) is not None:  # 直す前の設計の行は足さない（直した設計の承認の行だけが失われうる。#7639）
        redesigned = criteria_marks.redesigned_row(body, unmet)
        designs = [] if redesigned is None else [redesigned]
    rows = start_conditions.read_conditions(body)
    written = {c["text"] for c in rows}
    asking = any("design" in c and not c["checked"] for c in rows)
    if asking or written.issuperset(designs) or not leftover.design_waits(designs, body):
        return []
    others = [] if leftover.code_left({**left, "unmet": unmet}) else [u for u in unmet if not start_conditions.design_approvals([u])]
    return [text for text in [*others, *designs] if text not in written]


def write_unwritten_rows(issues: _Labeled, number: int, left: Mapping[str, Any], pull: str, today: date) -> None:
    """Issue `number` の今の本文に、失われた行（`unwritten_rows`）を足して条件待ちにする。ほかの行は残す。もう書かれていれば何もしない。"""
    rows = unwritten_rows(left, issues.body(number), pull)
    if rows:
        issues.add_label(number, start_conditions.LABEL)
    for text in rows:
        row = start_conditions.rendered(remeasure.dated(text, today))
        start_conditions.add_line(issues, number, start_conditions.HEADING, row)


def is_waiting(body: str, unmet: Sequence[str] = ()) -> bool:
    """本文 `body` か、マージ済みの PR の残り `unmet` に、決まっていない設計の承認があるか。「変更要求」の回答も決まっていないと読む。"""
    rows = start_conditions.read_conditions(body)
    unanswered = any("design" in c and not c["checked"] for c in rows)
    return unanswered or criteria_marks.redesign_of(body) is not None or leftover.design_waits(unmet, body)


def design_approved(body: str) -> bool:
    """本文 `body` に、設計を承認した記録があるか。「変更要求」の回答と、要求の承認に置き換えた行・取り下げた行は承認と読まない（#7278）。"""
    records = criteria_marks.design_records(body, (leftover.PROGRESS_SECTION, criteria_marks.NOTES_HEADING))
    return any(not criteria_marks.asks_change(r) and REPLACED not in r and requirement_gate.WITHDRAWN_MARK not in r for r in records)


def replace_design(issues: start_conditions.Sections, number: int, unmet: Sequence[str] = ()) -> bool:
    """Issue `number` の決まっていない設計の承認を、要求の承認に置き換える。設計の承認を待っていなければ何も変えずに偽。"""
    body = issues.body(number)
    if not is_waiting(body, unmet):
        return False
    design = criteria_marks.redesign_of(body) or criteria_marks.waiting_design(body, unmet)
    moved = criteria_marks.with_requirement(body, requirement_gate.criterion(design))
    if moved != body:
        issues.put_in_body(number, CRITERIA, f"{CRITERIA}\n\n{start_conditions.section_text(moved, CRITERIA)}\n")
    section = start_conditions.conditions_text(body)
    if section is not None:  # 受け入れ条件の後に書く。途中で落ちても、この行が残っていればやり直せる
        heading = start_conditions.HEADING
        issues.put_in_body(number, heading, f"{heading}\n\n" + "\n".join(map(_replaced_row, section.strip("\n").splitlines())) + "\n")
    return True


class Approvals(NamedTuple):
    """作る前の承認（要求の承認・設計の承認）のうち、当てはまるもの。"""

    requirement: bool
    design: bool


def unneeded(body: str, first: Optional[bool], initial: bool) -> Approvals:
    """本文 `body` で待っている作る前の承認のうち、設計書か画面モックを先に作るかの判定 `first`（まだなら None）で必要でなくなったもの（#7278）。

    先に作る Issue は設計の承認だけを取る。初期開発のモード（`initial`）では、先に作らない Issue はどちらも取らない。判定がまだでも、
    どちらに決まっても要求の承認は必要ない。人が受け入れ条件で求めた要求の承認は、初期開発でも残す。一度取り下げた後にまた求めた承認も、
    初期開発で選ばないモードを人が指定した Issue なので残す（取り下げと質問を繰り返さない）。"""
    asked = criteria_marks.requirement_pending(body)
    spared = initial and not criteria_marks.requirement_named(body) and not requirement_gate.is_withdrawn(body)
    return Approvals(asked and (first is True or spared), initial and first is False and is_waiting(body))


def withdraw_approvals(issues: start_conditions.Sections, number: int, gone: Approvals) -> None:
    """Issue `number` の必要でなくなった承認 `gone` の行に、必要でなくなったと書いてチェックを付ける。

    設計の承認から移し替えた要求の承認なら、先に作らないと判定したときを除き、承認の済んでいない設計を先に設計の承認へ戻す。
    戻さないと、どちらの承認も無いまま実装へ進む。"""
    body = issues.body(number)
    design = criteria_marks.requirement_design(body)
    if gone.requirement and design is not None and design_first.first_in(body) is not False:
        _restore_design(issues, number, design)
    for heading in (CRITERIA, start_conditions.HEADING):
        section = start_conditions.section_text(issues.body(number), heading)
        rows = [] if section is None else section.splitlines()
        ticked = [_withdrawn_row(row, gone) for row in rows]
        if ticked != rows:
            issues.put_in_body(number, heading, f"{heading}\n\n" + "\n".join(ticked) + "\n")


def _restore_design(issues: start_conditions.Sections, number: int, design: str) -> None:
    """Issue `number` の着手の条件に、要求の承認に置き換えた設計の PR `design` の承認を待つ行を戻す。「変更要求」の回答があった行は、
    その回答を付けたまま戻す（#7377）。要求の承認の材料は、設計の承認の材料に写す。
    要求の承認の行を取り下げる前に書く。途中で落ちても、もう一度行えば同じ結果になる。"""
    body, material = issues.body(number), design_gate.MATERIAL_HEADING
    kept = requirement_gate.material_of(body)
    if kept and start_conditions.section_text(body, material) is None:
        issues.put_in_body(number, material, f"{material}\n\n{kept}\n")
    row = design_gate.condition(design)
    section = start_conditions.conditions_text(body)
    # 同じ設計の置き換えた行を残すと、チェックの付いた同じ条件と読まれて、承認を待たない
    lines = ("" if section is None else section).splitlines()
    rows = [line for line in lines if not _asks_design(line, row)]
    replaced = [line.replace(_REPLACED_CHANGE, criteria_marks.CHANGED) for line in lines if _asks_design(line, row)]
    restored = replaced[-1] if replaced and criteria_marks.asks_change(replaced[-1]) else f"- {row}"
    heading = start_conditions.HEADING
    issues.put_in_body(number, heading, f"{heading}\n\n" + "\n".join([*rows, restored]) + "\n")


def _asks_design(line: str, row: str) -> bool:
    found = start_conditions.condition_of(line)
    return found is not None and found["text"] == row


def _withdrawn_row(line: str, gone: Approvals) -> str:
    found = start_conditions.condition_of(line)
    if found is None or (found["checked"] and not criteria_marks.asks_change(line)) or requirement_gate.WITHDRAWN_MARK in line:
        return line
    requirement, design = requirement_gate.is_requirement(found["text"]), criteria_marks.mentions_design(found["text"])
    return f"- [x] {found['text']}（{requirement_gate.WITHDRAWN}）" if gone.requirement and requirement or gone.design and design else line


def _replaced_row(line: str) -> str:
    """着手の条件の行 `line` が決まっていない設計の承認なら、置き換えたと書いてチェックを付けた行。「変更要求」の回答は残す。
    ほかはそのまま。"""
    found = start_conditions.condition_of(line)
    if found is None or "design" not in found or (found["checked"] and not criteria_marks.asks_change(line)):
        return line
    if criteria_marks.asks_change(line):
        return line.replace(criteria_marks.CHANGED, _REPLACED_CHANGE)
    return f"- [x] {found['text']}（{REPLACED}）"


def design_text(repo: str, design: str) -> Optional[str]:
    """承認の材料をまとめる AI に読ませる、設計の PR `design` の題・本文・文書の差分。PR が無ければ None。
    `repo` は `#番号` だけの PR のリポジトリ。"""
    named = design_gate.pull_of(design_gate.link_of(design, pull_url(repo, 0)))
    if named is None:
        return None
    hub = github.GitHub(named[0], github.client())
    try:  # GitHub: 無い PR を指す行で止まり続けないよう、無いときだけ本文だけで材料をまとめさせる
        pull = hub.pull(named[1])
        rows = github_queue.pull_file_rows(hub, named[1])
    except github.GitHubError as exc:
        if exc.status == 404:
            return None
        raise
    docs = "\n\n".join(f"### {r['filename']}\n\n{r['patch']}" for r in rows if r["filename"].endswith(".md") and r.get("patch"))
    text = f"## {pull.title}\n\n{pull.body}\n\n{docs}"
    return text if len(text) <= TEXT_MAX else f"{text[:TEXT_MAX]}\n\n（長いので、ここで切った）"
