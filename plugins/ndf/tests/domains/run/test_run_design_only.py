"""設計を書けば終わる Issue は、承認の後に設計を作り直さず、残りだけを行うか閉じる（#7400）。

実例は devbasex/nd-factory#2791・#2816: 設計の PR がマージされて承認も済んだのに、`ndf supervisor` が実装からもう一度流した。
`ndf run` の工程と `ndf supervisor` の周を、同じ 1 つの Issue の本文でつないで流す。"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, Optional

import pytest
from ndf.domains.queue import decisions, start_waits, verify_plan, verify_results
from ndf.domains.run import claims, criteria_marks, design_only, leftover, operation, start_conditions
from ndf.domains.run.outside import Answer, Outside

from .test_run_design_ahead import DESIGN, FIRST, PR, Run, World, _cycle, _drive, _with, drawing
from .test_run_design_ahead import _design_first_off as _design_first_off  # noqa: PLC0414 autouse の fixture
from .test_run_design_ahead import main as main  # noqa: PLC0414 fixture
from .test_run_requirement_approval import _answer, _asked, _review
from .test_run_requirement_approval import _keep_labels as _keep_labels  # noqa: PLC0414 autouse の fixture

BODY = """## 受け入れ条件

- [ ] 設計書に、作り方と採らなかった案がある
- [ ] 作る順が設計書にある（オーナーの希望）
"""
MET = {
    "criterion": "設計書に、作り方と採らなかった案がある",
    "met": True,
    "test": "`docs/list.md` を読んで確認",
}
WAITING = {
    "criterion": "作る順が設計書にある",
    "met": False,
    "test": "書いた。設計の承認を待つ",
}
WAITING_ROW = "作る順が設計書にある（書いた。設計の承認を待つ）"
WORK = "check: github-actions: 設計書の表のとおりに #8 の本文を直し、表と一致することを確かめる"


class DesignRun(Run):
    """設計の文書だけを書き、受け入れ条件を `criteria`、残りを `left` と回答する `ndf run`。"""

    check_criteria = Outside.check_criteria
    criteria: Sequence[Mapping[str, Any]] = (MET, WAITING)
    left: tuple[str, ...] = (WAITING_ROW,)

    def ask(self, prompt: str, worktree: Path, step: Any, env: Optional[dict] = None) -> Answer:
        answer = super().ask(prompt, worktree, step, env)
        if not drawing(prompt) or answer.material is None:
            return answer
        self.unmet = self.left or ("設計の承認")  # PR の本文は、設計の承認の行があるのでいつも Refs になる
        return answer._replace(unmet=list(self.left), unmet_code=False, material={**answer.material, "criteria": list(self.criteria)})


class DesignWorld(World):
    """閉じた Issue と理由を覚える、`ndf supervisor` の外の口。"""

    def __init__(self, body: str) -> None:
        super().__init__(body)
        self.closed: list[tuple[int, str]] = []

    def close(self, main: str, number: int, why: str, evidence: str) -> None:
        self.closed.append((number, why))

    def built_issues(self, main: str, numbers: Sequence[int], fresh: Sequence[int] = ()) -> set[int]:
        return set(numbers)  # 設計の PR がマージ済み


def _drawn(main: Path, **answers: Any) -> tuple[DesignWorld, DesignRun, dict[str, Any], dict[str, Any]]:
    """設計の PR をマージし、承認の質問を出した所まで進める。"""
    world = DesignWorld(_with(FIRST, BODY))
    outside = DesignRun(main, world, "new_feature", *(_review(to_decide=[]) for _ in range(3)))
    for name, value in answers.items():
        setattr(outside, name, value)
    data = _drive(main, outside)
    assert data["status"] == "done", data["reason"]
    return world, outside, data, _cycle(world, main)


def test_満たした受け入れ条件はマージの後に_承認だけを待つ条件は承認の後にチェックが付く(main: Path) -> None:
    world, _, _, entry = _drawn(main)
    assert "- [x] 設計書に、作り方と採らなかった案がある" in world.body
    assert "- [ ] 作る順が設計書にある（オーナーの希望）" in world.body
    _answer(main, decisions.APPROVE)
    _cycle(world, main, entry)
    assert criteria_marks.open_criteria(world.body) == []


def test_設計の承認の行は_PR_の本文でも記録でも本物の_URL_の_1_行だけになる(main: Path) -> None:
    world, outside, data, _ = _drawn(main)
    [(pr, _, text)] = outside.updated
    note = leftover.read_note(text)
    assert (pr, note and note["unmet"], data["unmet"]) == (70, [DESIGN], [DESIGN])
    assert "<この設計の PR" not in text + world.body
    assert start_conditions.with_design_pr(["decide: 設計の承認: <この設計の PR の URL>", DESIGN], PR) == [DESIGN]


def test_承認された設計だけの_Issue_は_残りが無ければ流し直さずに閉じる(main: Path) -> None:
    world, outside, _, entry = _drawn(main)
    assert world.closed == [] and entry["queue"] == []
    _answer(main, decisions.APPROVE)
    entry = _cycle(world, main, entry)
    assert (world.closed, entry["queue"], outside.coded) == ([(123, start_waits.DESIGN_DONE)], [], False)


def test_残りが確かめだけなら_承認の前は確かめず_承認の後もそれだけを残して流さない(main: Path) -> None:
    unmade = {**WAITING, "test": "#8 の本文は承認の後に直す"}
    world, outside, data, entry = _drawn(main, criteria=(MET, unmade), left=(WORK,))
    assert [c["text"] for c in start_conditions.read_conditions(world.body)] == [DESIGN, WORK]
    assert verify_plan.checkable_rows(entry["waits"]) == []
    _answer(main, decisions.APPROVE)
    entry = _cycle(world, main, entry)
    assert [r["text"] for r in verify_plan.checkable_rows(entry["waits"])] == [WORK]
    assert (world.closed, entry["queue"]) == ([], [])
    outside.settled = False
    assert claims._checks_only(data, world.body)  # `ndf run` を直に流しても、設計を作り直さない

    changed = start_conditions.check_condition(world.body, WORK, "確かめた", (start_conditions.CHECK,))
    world.issues.bodies[123] = str(changed)
    entry = _cycle(world, main, entry)
    assert ([n for n, _ in world.closed], entry["queue"], outside.coded) == ([123], [], False)


class _Filing:
    """本文・ラベル・起票を覚える Issue の管理先。"""

    def __init__(self, body: str) -> None:
        self.text, self.labels, self.filed = body, set[str](), list[str]()

    def body(self, number: int) -> str:
        return self.text

    def link(self, number: int) -> str:
        return f"https://github.com/o/r/issues/{number}"

    def is_closed(self, number: int) -> bool:
        return False

    def close(self, number: int, note: str) -> None:
        raise AssertionError("作業が残るのに閉じた")

    def put_in_body(self, number: int, heading: str, section: str) -> None:
        self.text = start_conditions.put_section(self.text, section, heading)

    def put_steps(self, number: int, section: str) -> None:
        self.put_in_body(number, operation.HEADING, section)

    def add_label(self, number: int, name: str) -> None:
        self.labels.add(name)

    def file(self, title: str, *_: Any) -> str:
        self.filed.append(title)
        return self.link(900)


def _settled_body(*rows: str) -> str:
    waits = "".join(f"- {row}\n" for row in rows)
    return f"{BODY.replace('[ ]', '[x]')}\n{start_conditions.HEADING}\n\n- [x] {DESIGN}（承認する: 開発者・2026-12-27）\n{waits}\n{design_only.HEADING}\n\n- 実装: 無し\n"


def test_承認の後に残った作業は_別の_Issue_にせず_その_Issue_の手順にしてオーガナイザーへ渡す() -> None:
    look = "check: github-actions: 直した本文を読む"
    issues = _Filing(_settled_body(WORK, look))
    context = {"at": "2026-12-27", "version": "1", "since": "2026-12-27"}
    for row in verify_plan.checkable_rows(start_waits.refreshed_waits([{"number": 7, "updated_at": "1", "body": issues.text}], [])):
        verify_results.apply_sort(issues, row, {"sort": verify_plan.WORK, "reason": "本文を直す作業"}, context)  # type: ignore[arg-type]
    steps = operation.steps_of(issues.text)
    assert [(s.who, s.text) for s in steps] == [(operation.AI, row.split(": ", 2)[2]) for row in (WORK, look)]
    assert (issues.filed, issues.labels) == ([], {operation.LABEL})
    [row] = start_waits.refreshed_waits([{"number": 7, "updated_at": "2", "body": issues.text}], [])
    assert start_waits.unmet_of(row) == [] and not start_waits.verified(row)  # 閉じずに、運用の Issue としてキューへ入る


def test_変更要求を受けた設計だけの_Issue_は_設計を直して新しい承認を求め_承認の後に閉じる(main: Path) -> None:
    world, outside, _, entry = _drawn(main)
    _answer(main, decisions.CHANGE, "列を減らす")
    entry = _cycle(world, main, entry)
    assert (world.closed, entry["queue"]) == ([], [123])
    outside.next_pr = 71
    data = _drive(main, outside, merged=True)
    assert data["status"] == "done" and outside.calls.count("ask") == 2, data["reason"]
    entry["queue"] = []
    entry = _cycle(world, main, entry)
    assert len(_asked(main)) == 2 and world.closed == []
    _answer(main, decisions.APPROVE)
    entry = _cycle(world, main, entry)
    assert ([n for n, _ in world.closed], entry["queue"], outside.coded) == ([123], [], False)


@pytest.mark.parametrize(
    ("criteria", "unmet", "code", "builds"),
    [
        ((MET, WAITING), (), False, False),
        ((MET, WAITING), (WAITING_ROW,), True, False),
        ((MET,), (), False, True),  # 可否の回答が無い条件がある
        ((MET, {**WAITING, "test": "実装が必要"}), (), False, True),
        ((MET, {**WAITING, "test": "未実装。設計の承認を待つ"}), (WORK,), True, True),
        ((MET, {**WAITING, "test": "#8 を承認の後に直す"}), (WORK,), False, False),
        ((MET, WAITING), ("絞り込みが未実装",), False, True),
        ((MET, WAITING), ("after: #8",), False, True),
    ],
)
def test_実装が残らないとするのは_どの受け入れ条件も設計か確かめで済むと分かるときだけ(
    criteria: tuple[dict[str, Any], ...], unmet: tuple[str, ...], code: bool, builds: bool
) -> None:
    left = design_only.sort_left(BODY, criteria, [DESIGN, *unmet], code)
    assert left is not None and left.builds is builds
    assert design_only.sort_left(BODY, criteria, unmet, code) is None  # 設計の承認を求めない PR は、今までどおり


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("- [x] 作る順", "- [ ] 足した条件\n- [x] 作る順"),
        ("承認する:", "変更要求:"),
        (f"- [x] {DESIGN}", f"- [ ] {DESIGN}"),
        ("- 実装: 無し", "- 実装: 残る"),
    ],
)
def test_承認の前か_変更要求か_後から足した条件か_実装が残れば_済んだとしない(old: str, new: str) -> None:
    body = _settled_body()
    assert design_only.is_settled(body) and old in body
    assert not design_only.is_settled(body.replace(old, new))
