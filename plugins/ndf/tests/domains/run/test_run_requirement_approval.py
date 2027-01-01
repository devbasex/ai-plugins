"""要求の承認（#7075）: 新しい機能・使い勝手の変更・オーナーの要望の Issue は、AI の見直しの後に承認の質問を 1 件だけ出し、承認されるまで作り始めない。

`ndf run` の工程と `ndf supervisor` の周を、同じ 1 つの Issue の本文でつないで流す。"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Optional

import pytest
from ndf.core import places
from ndf.domains.ask import store
from ndf.domains.queue import decisions, design_moves, observe, referee, shape
from ndf.domains.queue.owner_world import Taken
from ndf.domains.run import claims, issues, release_change, report, requirement_gate, start_conditions


from .test_run import drive
from .test_run_criteria_review import _Hub, _Issue

ROW = "decide: 要求の承認"
BODY = """## 何をしたいか

一覧に絞り込みを足す

## 受け入れ条件

- [ ] 名前を入れて絞り込むと、名前に語を含む行だけが出る
- [ ] 100 件まで出る
"""
MATERIAL = {
    "purpose": "一覧から目当ての行をすぐ見つけられる",
    "kept_as_is": ["一覧の並び順"],
    "to_decide": [{"ask": "絞り込みの履歴を残すか残さないか", "pick": "残さない", "why": "後から消せない"}],
    "mock": "[ 名前 ____ ]\n## 一覧\n| 山田 |",
}


@pytest.fixture(autouse=True)
def _keep_labels(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(issues.issues_gh, "add_labels", lambda hub, number, names: hub.labels.extend(names))


def _review(*edits: dict[str, Any], **material: Any) -> dict[str, Any]:
    return {"edits": list(edits), "questions": [], "material": {**MATERIAL, **material}}


def _edit(row: int, text: str, changes: bool) -> dict[str, Any]:
    return {"row": row, "text": text, "why": "表示が遅い", "changes_meaning": changes}


class Issues:
    """本文だけを持つ Issue の管理先。"""

    def __init__(self, body: str) -> None:
        self.bodies = {123: body}

    def link(self, number: int) -> str:
        return f"https://github.com/o/r/issues/{number}"

    def body(self, number: int) -> str:
        return self.bodies[number]

    def put_in_body(self, number: int, heading: str, section: str) -> None:
        self.bodies[number] = start_conditions.put_section(self.bodies[number], section, heading)

    def is_closed(self, number: int) -> bool:
        return False


class World:
    """条件待ちの Issue 123 を持つ `ndf supervisor` の外の口。質問と回答は本物の状態の保存先に残す。"""

    def __init__(self, body: str) -> None:
        self.issues = Issues(body)

    def waiting_rows(self, main: str) -> list[dict[str, Any]]:
        body = self.issues.bodies[123]
        return [{"number": 123, "updated_at": str(hash(body)), "body": body}]

    def unlabel_waiting(self, main: str, number: int) -> None:
        pass

    def take_owner(self, main: str, number: int) -> Taken:
        return Taken(True)  # ほかの計画は無い（#7902）

    def written_answer(self, main: str, number: int, condition: str) -> None:
        return None

    def ask_decision(self, main: str, number: int, condition: str, reason: Optional[str] = None) -> None:
        facts = decisions.Facts("絞り込み", self.issues.body(number), reason)
        decisions.keep_decision(
            main, decisions.decision_question(main, number, self.issues.link(number), condition, facts), self.issues.body(number)
        )

    def apply_decision(self, main: str, question: dict[str, Any]) -> dict[str, Any]:
        return decisions.apply_answer(question, self.issues)  # type: ignore[arg-type]


class _SharedHub(_Hub):
    """本文を `World` の Issue 123 と共有する GitHub の偽物。"""

    def __init__(self, world: World) -> None:
        self.world = world
        super().__init__(world.issues.bodies[123])

    @property  # type: ignore[override]
    def body(self) -> str:
        return self.world.issues.bodies[123]

    @body.setter
    def body(self, text: str) -> None:
        self.world.issues.bodies[123] = text


class _Run(_Issue):
    """`World` の Issue 123 の本文を読み書きする `ndf run`。"""

    __test__ = False

    def __init__(self, main: Path, world: World, kind: str, *answers: dict[str, Any]) -> None:
        with pytest.MonkeyPatch.context() as patch:
            super().__init__(main, "", *answers, monkeypatch=patch)
        self.github, self.kind, self.title = _SharedHub(world), kind, "絞り込み"

    def issue(self, number: int) -> dict:
        return {"title": self.title, "body": self.github.body}

    @property
    def coded(self) -> bool:
        return "ask" in self.calls


def _cycle(world: World, main: Path, entry: Optional[dict[str, Any]] = None) -> dict[str, Any]:
    entry = entry if entry is not None else {**shape.new_entry(), "authors": "all"}
    observe.apply_decisions(world, str(main), entry)  # type: ignore[arg-type]
    observe.read_waits(world, str(main), entry)  # type: ignore[arg-type]
    design_moves.replace_designs(world, str(main), entry)  # type: ignore[arg-type]
    observe.ask_decisions(world, str(main), entry)  # type: ignore[arg-type]
    return entry


def _asked(main: Path) -> list[dict[str, Any]]:
    return list(decisions.asked(str(main)).values())


def _answer(main: Path, option: str, note: Optional[str] = None) -> None:
    (waiting,) = [q for q in _asked(main) if q["state"] == store.WAITING]
    given = {"option": option, "note": note, "by": "オーナー"}
    store.settle(places.prepare("ndf-ask", main), waiting["id"], store.ANSWERED, given)


@pytest.mark.parametrize("kind", ["new_feature", "usability", "owner_wish"])
def test_承認の必要な_Issue_は見直しの後に承認の質問を_1_件だけ出し_承認されるまで作り始めない(repo: Path, kind: str) -> None:
    world = World(BODY)
    outside = _Run(repo, world, kind, _review(_edit(2, "50 件まで出る", True)), _review(_edit(2, "50 件まで出る", False)))
    data = drive(repo, outside)
    assert (data["status"], data["step"]) == ("stopped", "review_criteria") and claims.waits_added(data["reason"])
    entry = _cycle(world, repo)
    entry = _cycle(world, repo, entry)
    (asked,) = _asked(repo)  # 意味を変える直しと決めることも、承認の質問 1 件にまとまる
    assert (asked["decide"]["issue"], asked["decide"]["condition"]) == (123, ROW) and asked["evidence"][0]["excerpt"].startswith(ROW)
    assert asked["findings"] == [
        "何のために作るか: 一覧から目当ての行をすぐ見つけられる",
        "受け入れ条件: 名前を入れて絞り込むと、名前に語を含む行だけが出る",
        "受け入れ条件: 100 件まで出る",
        "変えないこと: 一覧の並び順",
        "決めること: 受け入れ条件「100 件まで出る」を「50 件まで出る」に変えるか → 推す案: 変える（理由: 表示が遅い）",
        "決めること: 絞り込みの履歴を残すか残さないか → 推す案: 残さない（理由: 後から消せない）",
        "画面のモック:\n[ 名前 ____ ]\n## 一覧\n| 山田 |",
    ]
    assert drive(repo, outside)["status"] == "stopped"  # 計画の外で流し直しても、回答の前は進まない
    assert entry["queue"] == [] and len(outside.criteria_read) == 1 and not outside.coded

    _answer(repo, decisions.APPROVE)
    entry = _cycle(world, repo, entry)
    assert entry["queue"] == [123]
    data = drive(repo, outside)
    assert data["status"] == "done", data["reason"]
    assert outside.coded and "- [ ] 50 件まで出る" in world.issues.bodies[123] and len(_asked(repo)) == 1


@pytest.mark.parametrize(
    "named",
    ["", f"- [ ] {ROW}\n"],
    ids=["AI が種類で求めた（設計書か画面モックを先に作るかの判定が Off）", "受け入れ条件に行がある"],
)
def test_要求の承認で止まった行に_停止理由の道筋が付く(repo: Path, named: str) -> None:
    outside = _Run(repo, World(BODY + named), "new_feature", _review(to_decide=[]))
    data = drive(repo, outside)
    route = report.status_row(data)["route"]
    assert (route["waits_for"], route["cause"]["kind"], route["changes"]) == ("gate", "issue", [])
    assert "変えても待ちは無くならない" in route["cause"]["text"]
    assert "route" not in report.status_row({**data, "reason": "ほかの理由"})  # 後で別の理由で止まれば出さない


def test_決めることの無い承認の後は_見直し直さずに作り始める(repo: Path) -> None:
    world = World(BODY)
    outside = _Run(repo, world, "new_feature", _review(to_decide=[]))
    drive(repo, outside)
    entry = _cycle(world, repo)
    _answer(repo, decisions.APPROVE)
    _cycle(world, repo, entry)
    assert drive(repo, outside)["status"] == "done" and len(outside.criteria_read) == 1


def test_変更要求は承認と読まず_直した要求を新しい質問_1_件で聞き直す(repo: Path) -> None:
    world = World(BODY)
    outside = _Run(repo, world, "new_feature", _review(to_decide=[]), _review(to_decide=[], purpose="直した目的"))
    drive(repo, outside)
    entry = _cycle(world, repo)
    _answer(repo, decisions.CHANGE, "目的を書き直す")
    entry = _cycle(world, repo, entry)
    assert entry["queue"] == [123]
    assert drive(repo, outside)["status"] == "stopped" and not outside.coded
    entry["queue"] = []
    entry = _cycle(world, repo, entry)
    first, second = _asked(repo)
    assert (first["state"], second["state"]) == (store.ANSWERED, store.WAITING)
    assert second["findings"][0] == "何のために作るか: 直した目的" and entry["queue"] == []
    _answer(repo, decisions.APPROVE)
    _cycle(world, repo, entry)
    assert drive(repo, outside)["status"] == "done" and outside.coded


def test_要求の承認の質問は_材料の設計と材料が挙げた_URL_を_1_回ずつリンクにする() -> None:
    """現状固定（#7844）: リンクの順と題。"""
    seen, issue, pull = "https://example.com/list", "https://github.com/o/r/issues/123", "https://github.com/o/r/pull/3"
    body = f"{BODY}- [ ] {seen} と {seen} の並びにそろえる\n- [ ] {ROW}（材料の設計: {pull}）\n"
    links = decisions.decision_question("/none", 123, issue, ROW, decisions.Facts("絞り込み", body))["links"]
    assert [(link["kind"], link["url"], link["title"]) for link in links] == [
        ("issue", issue, "Issue #123"),
        ("pr", pull, "材料の設計の PR"),
        ("doc", seen, seen),
    ]


@pytest.mark.parametrize(
    ("kind", "title", "body"),
    [
        ("bug", "落ちるのを直す", BODY),
        ("ai_improvement", "遅い所を直す", BODY),
        ("other", "依存を上げる", BODY),
        ("new_feature", "見張りを足す", f"{BODY}\n## 課題発見（ndf discover。観点: 設計）\n\n重なりがある\n"),
        (
            "new_feature",
            "リリースの変更要求",
            f"{BODY}\n{release_change.fix_body('#12', '1.3.0', 'https://github.com/o/r/pull/19', '色を直す')}",
        ),
        ("new_feature", "リファクタリング: 一覧", BODY),
    ],
)
def test_不具合の直しと_AI_が起票した改善では承認を求めない(repo: Path, kind: str, title: str, body: str) -> None:
    world = World(body)
    outside = _Run(repo, world, kind)
    outside.title = title
    data = drive(repo, outside)
    _cycle(world, repo)
    assert data["status"] == "done", data["reason"]
    assert ROW not in world.issues.bodies[123] and _asked(repo) == []


def test_取り返しのつかない操作の承認は_要求の承認があっても別に求める(repo: Path) -> None:
    irreversible = "decide: 取り返しのつかない操作: 古い表を消す"
    world = World(f"{BODY}\n## 着手の条件\n\n- [x] {ROW}（承認する: オーナー・2026-12-26）\n- {irreversible}\n")
    entry = _cycle(world, repo)
    (asked,) = _asked(repo)
    assert asked["decide"]["condition"] == irreversible and entry["queue"] == []
    assert requirement_gate.is_approved(world.issues.bodies[123])
    _answer(repo, decisions.APPROVE)
    assert _cycle(world, repo, entry)["queue"] == [123]


def test_レフェリーは要求の承認を代わりに決めない(repo: Path) -> None:
    world = World(f"{BODY}\n## 着手の条件\n\n- {ROW}\n")
    entry = _cycle(world, repo)
    given = {"decide": [{"issue": 123, "condition": ROW, "choice": decisions.APPROVE, "reason": "MVV"}]}
    errors: list[str] = []
    referee.settle_decisions(world, str(repo), entry, given, errors)  # type: ignore[arg-type]
    assert errors == [] and requirement_gate.open_condition(world.issues.bodies[123]) == ROW
    decided = start_conditions.check_condition(world.issues.bodies[123], ROW, f"{decisions.DECIDED}: {decisions.APPROVE}")
    assert not requirement_gate.is_approved(decided)
