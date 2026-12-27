"""承認済みの Issue から分けた Issue は、元の Issue の承認を引き継ぎ、要求の承認を聞き直さずに作り始める（#7253）。

Issue の操作は本物の `GitHubIssues` を通し、GitHub だけをメモリの上の偽物にする。"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from ndf.domains.run import inherited_approval, issues, requirement_gate, start_conditions
from ndf.domains.run.outside import NO_COMMENTS, Outside
from tickets_world import joined

from .test_run import drive
from .test_run_redmine_marks import _tracker
from .test_run_requirement_approval import World, _asked, _cycle, _review
from .test_run_split import _answer, _code
from .test_run_split_waiters import FIRST, LAST, GitHub, Splits

CHILD = 20
OWNER, OUTSIDER = {"login": "owner"}, {"login": "outsider"}
AT, LATER = "2026-12-26T07:00:00+00:00", "2026-12-27T07:00:00+00:00"
DESIGN = "decide: 設計の承認: https://github.com/o/r/pull/12"
REQUIREMENT = "decide: 要求の承認"
CRITERIA = "## 受け入れ条件\n\n- [ ] 名前で絞り込める\n"
LISTED = f"## 作りの Issue\n\n- [ ] #{CHILD} 一覧\n- [ ] #21 詳細（#{CHILD} の後）\n"


class _Hub(GitHub):
    """Issue の作者を持ち、`OWNER` だけが書き込める GitHub。"""

    def of_repo(self, repo: str) -> GitHub:
        return _Hub(repo, self.rows, self.closed_to)

    def add(self, number: int, body: str = "", repo: str = "o/r", **more: Any) -> dict[str, Any]:
        return super().add(number, body, repo, **{"user": OWNER, "author_association": "OWNER", **more})

    def permission(self, login: str) -> str:
        return "write" if login == OWNER["login"] else "none"


class _Run(Splits):
    """偽の GitHub の Issue を読み書きする `ndf run`。Issue の種類は、いつも要求の承認が必要な新しい機能にする。"""

    note_in_issue = Outside.note_in_issue
    naming_issues = Outside.naming_issues
    revise_criteria = Outside.revise_criteria

    def __init__(self, main: Path, *answers: dict[str, Any]) -> None:
        super().__init__(main)
        self.hub = _Hub()
        self.kind, self.criteria_answers = "new_feature", list(answers)
        self.split_answer = _answer(["a.txt"])

    def issue(self, number: int) -> dict[str, Any]:
        row = self.hub.rows["o/r", number]
        return {"title": row["title"], "body": f"{row['body']}\n\n{NO_COMMENTS}"}

    def body(self, number: int) -> str:
        return str(self.hub.rows["o/r", number]["body"])


def _approved(condition: str, option: str = "承認する", at: str = AT) -> str:
    """人が `condition` に回答した後の、元の Issue の章。"""
    return f"## 着手の条件\n\n- [x] {condition}（{option}: 大浜・{at}）\n\n## 進行\n\n- {option}: {condition}（大浜・{at}） 補足\n"


def _split_into(repo: Path, outside: _Run, rest: int) -> None:
    """Issue 7 を残り `rest` 件に分けて最後まで流す。"""
    outside.split_answer = _answer(_code(26), rest=rest)
    data = drive(repo, outside)
    assert data["status"] == "done", data["reason"]
    outside.split_answer = _answer(["a.txt"])


def _assert_starts(repo: Path, outside: _Run, number: int = CHILD) -> None:
    """Issue の種類も聞かずに作り始める。"""
    outside.calls.clear()
    data = drive(repo, outside, number)
    assert data["status"] == "done", data["reason"]
    assert "ask" in outside.calls and requirement_gate.open_condition(outside.body(number)) is None


def _assert_asks(repo: Path, outside: _Run) -> None:
    """要求の承認の行を足して、作らずに止まる。"""
    data = drive(repo, outside, CHILD)
    assert (data["status"], data["step"]) == ("stopped", "review_criteria"), data["reason"]
    assert requirement_gate.open_condition(outside.body(CHILD)) is not None and "ask" not in outside.calls
    assert inherited_approval.HEADING not in outside.body(CHILD)


@pytest.mark.parametrize(("condition", "name"), [(REQUIREMENT, "要求の承認"), (DESIGN, "設計の承認")])
def test_承認済みの_Issue_を_ndf_run_が分けると_残りは要求の承認を聞かずに作り始め_元の_Issue_と承認の日時が残る(
    repo: Path, condition: str, name: str
) -> None:
    outside = _Run(repo)
    outside.hub.add(7, f"{CRITERIA}\n{_approved(condition)}")
    _split_into(repo, outside, 2)
    for number in (FIRST, LAST):
        _assert_starts(repo, outside, number)
        section = start_conditions.section_text(outside.body(number), inherited_approval.HEADING)
        assert section is not None and "o/r#7\n" in section and f"{name}（大浜・{AT}）" in section


def test_もう一度分けても_前に分けた_Issue_も承認を引き継ぐ(repo: Path) -> None:
    outside = _Run(repo)
    before = f"## ndf run が分けた理由\n\n大きいので分けた: https://github.com/o/r/issues/{CHILD}"
    outside.hub.add(7, f"{CRITERIA}\n{_approved(REQUIREMENT)}\n{before}\n")
    outside.hub.add(CHILD, CRITERIA)
    _split_into(repo, outside, 1)
    _assert_starts(repo, outside, CHILD)
    _assert_starts(repo, outside, FIRST)


@pytest.mark.parametrize("condition", [REQUIREMENT, DESIGN])
@pytest.mark.parametrize(
    ("owner", "listed"),
    [
        ("o/r", LISTED),
        ("o/r", f"- 作りの子（#19・#{CHILD}）を見直す\n"),
        ("o/other", f"### 作りの Issue の分け方\n\n| 1 | 一覧 | o/r#{CHILD} |\n"),
        ("o/other", f"作りの Issue: https://github.com/o/r/issues/{CHILD}\n"),
    ],
)
def test_承認済みの_Issue_が作りの_Issue_として挙げた_Issue_は_どのリポジトリでも聞かずに作り始める(
    repo: Path, condition: str, owner: str, listed: str
) -> None:
    outside = _Run(repo)
    outside.hub.add(CHILD, CRITERIA)
    outside.hub.add(5, f"{listed}\n{_approved(condition)}", repo=owner, state="closed")
    _assert_starts(repo, outside)
    assert f"{owner}#5\n" in outside.body(CHILD) and AT in outside.body(CHILD)


@pytest.mark.parametrize(
    "origin",
    [
        pytest.param(LISTED, id="not-asked"),
        pytest.param(f"{LISTED}\n## 着手の条件\n\n- {REQUIREMENT}\n", id="waiting"),
        pytest.param(f"{LISTED}\n{_approved(REQUIREMENT, '変更要求')}", id="requirement-change"),
        pytest.param(f"{LISTED}\n{_approved(DESIGN, '変更要求')}", id="design-change"),
        pytest.param(f"{LISTED}\n{_approved(DESIGN, '作らない')}", id="drop"),
        pytest.param(f"{LISTED}\n{_approved(DESIGN)}- 変更要求: {DESIGN}（大浜・{LATER}） 直す\n", id="change-after-approval"),
        pytest.param(f"{LISTED}\n{_approved(REQUIREMENT, 'レフェリーが決めた')}", id="referee"),
        pytest.param(f"{LISTED}\n{_approved('decide: 取り返しのつかない操作: 表を消す')}", id="other-approval"),
        pytest.param(f"#{CHILD} の話\n\n- after: #{CHILD}\n\n{_approved(REQUIREMENT)}", id="only-mentioned"),
        pytest.param(f"## 作りの Issue\n\n- #21（#{CHILD} の後）\n\n{_approved(REQUIREMENT)}", id="other-build"),
    ],
)
def test_元の_Issue_が承認されていないか_作りの_Issue_に挙げていなければ_今までどおり聞く(repo: Path, origin: str) -> None:
    outside = _Run(repo, _review(to_decide=[]))
    outside.hub.add(CHILD, f"承認済みの #5 から分けた。\n\n{CRITERIA}")
    outside.hub.add(5, origin)
    _assert_asks(repo, outside)


def test_書き込めない人の_Issue_が承認済みを名乗って挙げても_引き継がない(repo: Path) -> None:
    outside = _Run(repo, _review(to_decide=[]))
    outside.hub.add(CHILD, CRITERIA)
    outside.hub.add(5, f"作りの Issue: o/r#{CHILD}\n\n{_approved(REQUIREMENT)}", repo="outsider/fake", user=OUTSIDER)
    _assert_asks(repo, outside)


def test_変更要求の後に承認された設計は引き継ぎ_着手の条件が書き直されていても_進行の章の回答から読む(repo: Path) -> None:
    outside = _Run(repo)
    outside.hub.add(CHILD, CRITERIA)
    outside.hub.add(5, f"{LISTED}\n## 進行\n\n- 変更要求: {DESIGN}（大浜・{AT}） 直す\n- 承認する: {DESIGN}（大浜・{LATER}）\n")
    _assert_starts(repo, outside)
    assert LATER in outside.body(CHILD)


def test_引き継いだ_Issue_から分けた_Issue_も_最初の承認を引き継ぐ(repo: Path) -> None:
    outside = _Run(repo)
    outside.hub.add(5, f"作りの Issue: #7\n\n{_approved(REQUIREMENT)}")
    outside.hub.add(7, CRITERIA)
    _split_into(repo, outside, 1)
    _assert_starts(repo, outside, FIRST)
    assert "o/r#5\n" in outside.body(FIRST) and AT in outside.body(FIRST)


def test_引き継いだ_Issue_でも_新しく決めることが出れば_人に聞いて止まる(repo: Path) -> None:
    outside = _Run(repo, {"edits": [], "questions": [{"ask": "履歴を残すか残さないか", "why": "後から消せない"}]})
    outside.hub.add(CHILD, CRITERIA)
    outside.hub.add(5, f"{LISTED}\n{_approved(REQUIREMENT)}")
    data = drive(repo, outside, CHILD)
    assert (data["status"], data["step"]) == ("stopped", "review_criteria") and "ask" not in outside.calls
    (row,) = start_conditions.read_conditions(outside.body(CHILD))
    assert row["kind"] == "decide" and "履歴を残すか残さないか" in row["text"] and not row["checked"]


def test_引き継いだ_Issue_では_設計を先に作るかを判定し直さない(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NDF_FEATURE_DESIGN_FIRST", "true")
    outside = _Run(repo)
    outside.design_answer = {"screen_mock": True, "design_document": False, "row": "画面", "reason": "画面が変わる"}
    outside.hub.add(CHILD, CRITERIA)
    outside.hub.add(5, f"{LISTED}\n{_approved(DESIGN)}")
    _assert_starts(repo, outside)
    assert outside.design_asked == []


def test_引き継いだ_Issue_でも_取り返しのつかない操作とリリースの承認は_人に聞く(repo: Path) -> None:
    irreversible, release = "decide: 取り返しのつかない操作: 古い表を消す", "decide: リリースの承認: 1.3.0 を出す"
    outside = _Run(repo)
    outside.hub.add(CHILD, CRITERIA)
    passed = f"- 承認する: {irreversible}（大浜・{AT}）\n- 承認する: {release}（大浜・{AT}）\n"
    outside.hub.add(5, f"{LISTED}\n{_approved(REQUIREMENT)}{passed}")
    _assert_starts(repo, outside)
    world = World(f"{outside.body(CHILD)}\n\n## 着手の条件\n\n- {irreversible}\n- {release}\n")
    entry = _cycle(world, repo)
    assert {q["decide"]["condition"] for q in _asked(repo)} == {irreversible, release} and entry["queue"] == []


def test_Redmine_では_分けた側が挙げたチケットのうち_作りの_Issue_に挙げたものだけを元とする(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "main/.git").mkdir(parents=True, exist_ok=True)
    world = joined(tmp_path, monkeypatch)
    world.fake.add(CHILD, description="#R5 から分けた。#R6 も読む")
    world.fake.add(5, description=f"作りの Issue: #R{CHILD}\n")
    world.fake.add(6, description="関係の無い話")
    named: list[issues.Naming] = _tracker(world).naming_issues(CHILD)
    assert [(n.name, inherited_approval.lists_build(n.body, n.forms)) for n in named] == [("#R5", True), ("#R6", False)]
