"""承認した要求のスナップショット（#7076）: 着手のときとマージの前に今の本文を照らし、受け入れ条件の意味が変わったときだけ承認を取り直す。"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Optional

import pytest
from ndf.domains.run import flow, requirement_gate, requirement_snapshot, start_conditions, steps
from ndf.domains.run.outside import Outside

from .test_run_requirement_approval import BODY, World, _review, _Run, _turn_on
from .test_run_requirement_approval import _keep_labels as _keep_labels  # noqa: PLC0414 autouse の fixture

FIRST, SECOND = "decide: 要求の承認", "decide: 要求の承認: 2 回目"
OLD, NEW = "- [ ] 100 件まで出る", "- [ ] 50 件まで出る"


class _Edited(_Run):
    """PR を出した後に、人が本文の `swap` の 1 つめを 2 つめに書き換える `ndf run`。"""

    note_in_issue = Outside.note_in_issue
    swap: Optional[tuple[str, str]] = None

    def create_pr(self, *args: Any) -> int:
        self.rewrite()
        return super().create_pr(*args)

    def rewrite(self) -> None:
        if self.swap is not None:
            assert self.swap[0] in self.github.body
            self.github.body = self.github.body.replace(*self.swap, 1)
            self.swap = None

    @property
    def body(self) -> str:
        return self.github.body


def _drive(main: Path, outside: _Run, mode: str = "prototype") -> dict[str, Any]:
    folder = main / ".ndf/run"
    folder.mkdir(exist_ok=True)
    job = flow.Job.open(7, folder, main, outside)

    def choose(job: flow.Job, step: Any) -> str:
        job.save(mode_reason="決めた理由")
        return mode

    flow.run(job, choose, steps.ACTIONS)
    return job.data


def _approve(outside: _Edited, condition: str) -> None:
    ticked = start_conditions.check_condition(outside.body, condition, "承認する: オーナー・2026-12-26T00:00:00+00:00")
    assert ticked is not None
    outside.github.body = ticked


def _approved(main: Path, *more: dict[str, Any]) -> _Edited:
    """承認の質問で止まり、人が承認した Issue。"""
    outside = _Edited(main, World(BODY), "new_feature", _review(to_decide=[]), *more)
    assert _drive(main, outside)["status"] == "stopped"
    assert requirement_snapshot.snapshot_of(outside.body) == "- 名前を入れて絞り込むと、名前に語を含む行だけが出る\n- 100 件まで出る"
    _approve(outside, FIRST)
    return outside


@pytest.mark.parametrize("at_merge", [False, True])
@pytest.mark.parametrize("answer", ["changed", "unsure"])
def test_着手のときもマージの前も_意味が変わったか決められなければ_承認を取り直すまで進まない(
    repo: Path, at_merge: bool, answer: str
) -> None:
    _turn_on(repo)
    outside = _approved(repo, _review(to_decide=[]))
    outside.changed, outside.swap = answer, (OLD, NEW)
    if not at_merge:
        outside.rewrite()
    data = _drive(repo, outside)
    assert (data["status"], data["step"]) == ("stopped", "review_criteria")
    assert requirement_gate.open_condition(outside.body) == SECOND
    assert f"{requirement_gate.CHANGED}: 100 件が 50 件になった" in requirement_gate.question_points(outside.body)
    assert ("ask" in outside.calls, "merge" in outside.calls) == (at_merge, False)
    assert _drive(repo, outside)["status"] == "stopped" and "merge" not in outside.calls  # 承認の前は、流し直しても進まない

    _approve(outside, SECOND)
    data = _drive(repo, outside)
    assert data["status"] == "done", data["reason"]
    assert len(outside.changes_asked) == 1  # 見直しの工程は同じ回答を使い、取り直した後は照らして同じになる
    assert "50 件まで出る" in outside.prompts[-1] and outside.calls.count("ask") == 1 + at_merge  # 変わった条件で作り直す


@pytest.mark.parametrize("at_merge", [False, True])
@pytest.mark.parametrize(
    "new",
    [
        "- [x] 100 件まで出る",
        "- [x] 100 件まで出る（確かめた: test_limit・2026-12-26）",
        "- [x] 100 件まで出る（2026-12-26 に検証環境で確認）",
        "- [ ] 100 件まで出る\n  - 確かめた: 検証環境で 101 件を入れた",
        "- [ ]  100件まで 出る  \n",
    ],
)
def test_チェックの有無と確かめの記録と空白だけの違いは_AI_を呼ばずに同じとみなす(repo: Path, new: str, at_merge: bool) -> None:
    _turn_on(repo)
    outside = _approved(repo)
    outside.swap = (OLD, new)
    if not at_merge:
        outside.rewrite()
    data = _drive(repo, outside)
    assert data["status"] == "done", data["reason"]
    assert outside.changes_asked == [] and SECOND not in outside.body


def test_言い回しだけの違いと_AI_が回答すれば_取り直さず_マージの前に聞き直さない(repo: Path) -> None:
    _turn_on(repo)
    outside = _approved(repo)
    outside.swap = (OLD, "- [ ] 100 件まで表示する")
    outside.rewrite()
    data = _drive(repo, outside)
    assert data["status"] == "done", data["reason"]
    assert len(outside.changes_asked) == 1 and SECOND not in outside.body


def test_決めることが変わっても_照らす(repo: Path) -> None:
    _turn_on(repo)
    outside = _Edited(repo, World(BODY), "new_feature", _review(), _review())
    _drive(repo, outside)
    _approve(outside, FIRST)
    outside.changed, outside.swap = "changed", ("推す案: 残さない", "推す案: 残す")
    outside.rewrite()
    assert _drive(repo, outside)["status"] == "stopped" and requirement_gate.open_condition(outside.body) == SECOND


def test_承認で決まったとおりに直した条件は_変わったと数えない(repo: Path) -> None:
    _turn_on(repo)
    edit = {"row": 2, "text": "50 件まで出る", "why": "表示が遅い", "changes_meaning": True}
    outside = _Edited(repo, World(BODY), "new_feature", _review(edit), _review({**edit, "changes_meaning": False}))
    _drive(repo, outside)
    _approve(outside, FIRST)
    data = _drive(repo, outside)
    assert data["status"] == "done", data["reason"]
    assert NEW in outside.body and outside.changes_asked == []


def test_人が行を書いて承認した_Issue_は_着手のときの条件をスナップショットに残し_マージの前に照らす(repo: Path) -> None:
    _turn_on(repo)
    world = World(f"{BODY}\n## 着手の条件\n\n- [x] {FIRST}\n")
    outside = _Edited(repo, world, "new_feature", _review(to_decide=[]))
    outside.changed, outside.swap = "changed", (OLD, NEW)
    data = _drive(repo, outside)
    assert (data["status"], requirement_gate.open_condition(outside.body)) == ("stopped", SECOND)


def test_見直しの工程の無いモードでも_マージせずに_見直しのあるモードへ移って承認を取り直す(repo: Path) -> None:
    _turn_on(repo)
    kept = f"{requirement_snapshot.HEADING}\n\n{requirement_snapshot.snapshot_text(BODY)}\n"
    world = World(f"{BODY}\n## 着手の条件\n\n- [x] {FIRST}\n\n{kept}")
    outside = _Edited(repo, world, "new_feature", _review(to_decide=[]))
    outside.changed, outside.swap = "changed", (OLD, NEW)
    assert _drive(repo, outside, "light")["status"] == "waiting"  # 本番へのマージの承認
    flow.answer(flow.Job.open(7, repo / ".ndf/run", repo, outside), True)
    data = _drive(repo, outside)
    assert (data["status"], data["mode"], data["step"]) == ("stopped", "standard", "review_criteria")
    assert "merge" not in outside.calls and requirement_gate.open_condition(outside.body) == SECOND


@pytest.mark.parametrize("at_merge", [False, True])
def test_トグルが無効なら_条件が変わっていても照らさず止まらない(repo: Path, at_merge: bool) -> None:
    _turn_on(repo)
    outside = _approved(repo)
    _turn_on(repo, False)
    outside.changed, outside.swap = "changed", (OLD, NEW)
    if not at_merge:
        outside.rewrite()
    data = _drive(repo, outside)
    assert data["status"] == "done", data["reason"]
    assert outside.changes_asked == [] and SECOND not in outside.body
