"""設計の承認を待つ Issue を、要求の承認へ 1 回だけ移し替える（#7077）。

`ndf supervisor` は条件待ちの Issue を（`queue.observe.replace_designs`）、`ndf run` は受け入れ条件の見直しに入った Issue を移し替える。
受け入れ条件の設計の承認の行を要求の承認の行に置き換え、着手の条件の設計の承認の行には、置き換えたと書いてチェックを付ける。
設計の PR は閉じず、要求の承認の行に書き残して、承認の材料をまとめる AI と、コードを書く AI が読む。
承認の済んだ設計は移し替えない。途中で落ちても、もう一度行えば同じ結果になる。
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Optional, Protocol

from ndf.adapters import github, github_queue
from ndf.adapters.github_pulls import pull_url
from ndf.core.issue_sections import HEADING as CRITERIA
from ndf.domains.run import criteria_marks, design_gate, leftover, requirement_gate, start_conditions

# 着手の条件の設計の承認の行に、チェックと一緒に足す文
REPLACED = "要求の承認に置き換えた"
# AI の指示に入れる設計の文書の差分の文字数の上限。超えた分は PR で読む
TEXT_MAX = 60_000


class _Criteria(start_conditions.Sections, Protocol):
    """本文の章に加えて、受け入れ条件も足せるもの（`trackers.Tracker`）。"""

    def add_criterion(self, number: int, text: str) -> None: ...


def ask_requirement(issues: _Criteria, number: int) -> None:
    """Issue `number` の受け入れ条件に、要求の承認を求める行を足す。もう設計か要求の承認の行があれば足さない（#6587・#7077）。"""
    body = issues.body(number)
    if not (criteria_marks.has_design(body) or criteria_marks.has_requirement(body)):
        issues.add_criterion(number, requirement_gate.criterion())


def is_waiting(body: str, unmet: Sequence[str] = ()) -> bool:
    """本文 `body` か、マージ済みの PR の残り `unmet` に、決まっていない設計の承認があるか。「変更要求」の回答も決まっていないと読む。"""
    rows = start_conditions.read_conditions(body)
    unanswered = any("design" in c and not c["checked"] for c in rows)
    return unanswered or criteria_marks.redesign_of(body) is not None or leftover.design_waits(unmet, body)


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


def _replaced_row(line: str) -> str:
    """着手の条件の行 `line` が決まっていない設計の承認なら、置き換えたと書いてチェックを付けた行。ほかはそのまま。"""
    found = start_conditions.condition_of(line)
    if found is None or "design" not in found or (found["checked"] and not criteria_marks.asks_change(line)):
        return line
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
