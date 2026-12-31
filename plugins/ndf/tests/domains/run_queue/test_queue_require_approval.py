"""`ndf supervisor` の判断が、人の要望で承認の前にマージしないと決めた Issue（回答の `require_approval`）に指定のラベルを付ける（#6300）。
承認を版上げの PR で取る設定ではラベルが効かないので、受け入れ条件に要求の承認を求める行を足す（#6587・#7077）。"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any, Optional

import pytest
from ndf.domains.queue import authors, plan, settle, shape
from ndf.domains.queue import world as world_mod
from ndf.domains.run import approval_text, criteria_marks, issues, record, requirement_gate

from .test_queue_plan import MAIN, Fake, answer


@pytest.fixture(autouse=True)
def _close() -> Any:
    yield
    record.stop_dbos()


def test_要望が承認の前にマージしないと求めた_Issue_に指定のラベルを付けてから流す(tmp_path: Path) -> None:
    world = Fake([answer(queue=[1], require_approval=[1])], concurrency=1)
    plan.turn(tmp_path, world, [MAIN])
    assert world.calls[1:] == [("require_approval", 1), ("launch", 1)]  # ndf run が PR を出す前にラベルが付いている（#6300）


def test_範囲の外の_Issue_には承認の前にマージしない指定を付けない(tmp_path: Path) -> None:
    class Scoped(Fake):
        def in_scope(self, main: str, scope: Any) -> authors.Inside:
            return authors.Inside([2], {})

    world = Scoped([answer(require_approval=[1])], concurrency=1)
    world.scopes[MAIN] = {"kind": "label", "name": "now"}
    plan.turn(tmp_path, world, [MAIN])
    assert ("require_approval", 1) not in world.calls


BODY = "表を出す\n\n## 受け入れ条件\n\n- [ ] 一覧に出る\n\n## 補足\n\n幅は狭く\n"


class _Hub:
    """本文とラベルを持つ Issue 1 だけの GitHub。"""

    repo = "o/r"

    def __init__(self, body: str) -> None:
        self.body, self.labels = body, []

    def issue_body(self, number: int) -> Any:
        return SimpleNamespace(body=self.body)

    def rest(self, method: str, path: str, payload: Any = None) -> None:
        if path.endswith("/labels"):
            self.labels += payload["labels"]
        else:
            self.body = payload["body"]


def _settle(monkeypatch: pytest.MonkeyPatch, target: Optional[str], text: str, body: str = BODY) -> tuple[_Hub, list[str]]:
    """承認を取る PR が `target` のリポジトリで、承認の前にマージしないと求めた要望の回答を、本物の Issue の書き込みで行う。"""
    hub = _Hub(body)
    monkeypatch.setattr(world_mod.World, "_issues", lambda self, main: issues.GitHubIssues.of(hub))  # type: ignore[arg-type]
    real = object.__new__(world_mod.World)
    world = Fake([])
    for name in ("require_approval", "require_requirement", "append"):
        setattr(world, name, getattr(real, name))
    entry = {**shape.new_entry(), "authors": "all"}
    got = answer(queue=[1], require_approval=[1], append=[{"issue": 1, "text": text}])
    rules = {"phase": "production", "approval": {"production": True, "target": target, "via": "gate"}, "release": None}
    return hub, settle.settle_answer(world, MAIN, entry, {"answer": got, "rules": rules}, [])  # type: ignore[arg-type]


PROMISE = "表の列は 3 つ。設計の PR は下書きで出し、オーナーの承認の前にマージしない。"


def test_承認を版上げの_PR_で取る設定では_効かないラベルを付けず_要求の承認の行を足し_承認の前にマージしないと書かない(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    hub, errors = _settle(monkeypatch, "release_pr", PROMISE)
    assert (errors, hub.labels) == ([], [])
    assert criteria_marks.open_criteria(hub.body) == ["一覧に出る", requirement_gate.criterion()]
    assert approval_text.asking_line(hub.body, 1) is None
    assert "表の列は 3 つ。" in hub.body and "## 補足\n\n幅は狭く" in hub.body  # ほかの文は残す


@pytest.mark.parametrize("target", ["production_pr", None])
def test_承認を工程の_PR_で取る設定では_今までどおりラベルを付ける(monkeypatch: pytest.MonkeyPatch, target: Optional[str]) -> None:
    hub, errors = _settle(monkeypatch, target, PROMISE)
    assert (errors, hub.labels) == ([], [issues.APPROVAL_LABEL])
    assert criteria_marks.open_criteria(hub.body) == ["一覧に出る"] and PROMISE in hub.body


@pytest.mark.parametrize(
    "row",
    [
        "## 受け入れ条件\n\n- [ ] decide: 設計の承認（オーナー）: 仕分けの表\n",
        "## 受け入れ条件\n\n- [x] decide: 設計の承認: #12（承認する: オーナー）\n",
        "## 着手の条件\n\n- decide: 設計の承認: #12\n",
        "## 受け入れ条件\n\n- [ ] decide: 要求の承認\n",
        "## 着手の条件\n\n- [x] decide: 要求の承認（承認する: オーナー）\n",
    ],
)
def test_承認の行がもうあれば重ねて足さない(monkeypatch: pytest.MonkeyPatch, row: str) -> None:
    hub, _ = _settle(monkeypatch, "release_pr", "補足", row)
    assert hub.body.count("設計の承認") + hub.body.count("要求の承認") == 1


@pytest.mark.parametrize(
    ("text", "kept"),
    [
        ("幅は狭く\n列は 3 つ", "幅は狭く\n列は 3 つ"),
        ("- 幅は狭く\n- 承認を得てからマージする", "- 幅は狭く"),
        ("オーナーの承認を待つ。それまでマージしない。\n\n幅は狭く", "幅は狭く"),  # 文の境をまたぐ求めは行ごと除く
        ("オーナーの承認の前に\nマージしない。", ""),
    ],
)
def test_追記から承認の前にマージしないと求める文だけを除く(text: str, kept: str) -> None:
    assert approval_text.without_asks(text, 1) == kept
