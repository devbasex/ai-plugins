"""Issue の本文をまとめて読む 3 つの呼び出し元の、今の振る舞いの固定（I-001: `GitHubBodies.read_many` へ寄せた後も保つ）。

`acceptance.read_bodies`・`units_criteria.read_units`（`legacy-refactor`）・`units_criteria.all_recorded` は、それぞれ
`GitHubBodies.read_many` で `GitHub.nodes(issues, "issueOrPullRequest", BODY_FIELDS)` を 1 回打ち、本文が読めない番号を別々に扱う。
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from ndf.adapters import github
from ndf.adapters.github import Authored, GitHubError
from ndf.core.plan import inputs_decide as inputs
from ndf.core.requirements_decide import parse_doc
from ndf.domains.loop import acceptance
from ndf.domains.loop import acceptance_decide as acc
from ndf.progress import units_criteria
from ndf.progress.plan_runs import UnitsStopped

RUN = "5d1c9e0a44b7"


class Hub:
    """本文を読む GitHub の偽。`nodes` の返す節点と、打った照会を残す。"""

    def __init__(self, got: dict[int, Any], single: dict[int, str] | None = None) -> None:
        self.got = got
        self.single = single or {}
        self.calls: list[tuple[str, Any]] = []
        self.repo = "o/r"

    def nodes(self, numbers: Any, node: str, fields: str, batch: str = "github.graphql-batch") -> dict[int, dict]:
        self.calls.append(("nodes", (list(numbers), node, fields)))
        return {int(n): self.got[int(n)] for n in numbers if int(n) in self.got}

    def issue_body(self, number: int) -> Authored:
        self.calls.append(("issue_body", number))
        if number not in self.single:
            raise GitHubError("読めない")
        return Authored("octocat", "OWNER", self.single[number])


# --- acceptance.read_bodies -----------------------------------------------------------------------


def _with_hub(monkeypatch: pytest.MonkeyPatch, hub: Hub) -> None:
    monkeypatch.setattr(acceptance, "_hub", lambda cwd: hub)


def test_one_issue_is_read_through_rest_and_not_through_the_batch(monkeypatch, tmp_path):
    hub = Hub({}, single={7: "本文"})
    _with_hub(monkeypatch, hub)

    assert acceptance.read_bodies(tmp_path, [7]) == {7: "本文"}
    assert hub.calls == [("issue_body", 7)]


def test_one_unreadable_issue_raises_the_github_error_as_is(monkeypatch, tmp_path):
    _with_hub(monkeypatch, Hub({}))

    with pytest.raises(GitHubError):
        acceptance.read_bodies(tmp_path, [7])


def test_many_issues_are_read_in_one_batch_in_the_given_order(monkeypatch, tmp_path):
    hub = Hub({7: {"body": "七"}, 3: {"body": "三"}})
    _with_hub(monkeypatch, hub)

    got = acceptance.read_bodies(tmp_path, [7, 3])

    assert got == {7: "七", 3: "三"} and list(got) == [7, 3]
    assert hub.calls == [("nodes", ([7, 3], "issueOrPullRequest", github.BODY_FIELDS))]


@pytest.mark.parametrize(
    "got",
    [{3: {"body": "三"}}, {3: {"body": "三"}, 9: {}, 7: {}}, {3: {"body": "三"}, 9: {"body": None}, 7: {"body": 1}}],
    ids=["載らない", "空の節点", "文字列でない本文"],
)
def test_unreadable_issues_in_a_batch_stop_with_the_numbers_in_order(monkeypatch, tmp_path, got):
    _with_hub(monkeypatch, Hub(got))

    with pytest.raises(acc.AcceptanceError) as raised:
        acceptance.read_bodies(tmp_path, [9, 3, 7])

    assert "#7, #9" in str(raised.value) and "#3" not in str(raised.value)


# --- units_criteria.read_units（legacy-refactor は Issue の本文から条件を数える） -------------------


@pytest.fixture
def hub(monkeypatch: pytest.MonkeyPatch) -> dict[str, Hub]:
    """`github.GitHub(repo, client)` が返す偽を差し替える。`held["hub"]` に入れた偽を返し、作った repo を残す。"""
    held: dict[str, Any] = {"repos": []}

    def make(repo: str, api: Any) -> Hub:
        held["repos"].append(repo)
        return held["hub"]

    monkeypatch.setattr(github, "GitHub", make)
    monkeypatch.setattr(github, "client", lambda *a, **k: None)
    return held


def test_legacy_units_count_the_criteria_of_each_body_and_count_unreadable_bodies_as_zero(monkeypatch, hub):
    hub["hub"] = Hub({3: {"body": "## 受け入れ条件\n\n- [ ] 1. 読める\n- [ ] 2. 書ける\n"}, 4: {}, 5: {"body": None}})
    seen: dict[str, Any] = {}

    def lineup(plans, counts, issues, digests):
        seen.update(counts=counts, digests=digests)
        return ()

    monkeypatch.setattr(units_criteria, "lineup", lineup)
    g = SimpleNamespace(remote_repo=lambda remote: f"o/{remote}")

    assert units_criteria.read_units(g, "r", (), [3, 4, 5], "legacy-refactor", Path(".")) == ()
    assert seen == {"counts": {3: 2, 4: 0, 5: 0}, "digests": None}
    assert hub["repos"] == ["o/r"]
    assert hub["hub"].calls == [("nodes", ([3, 4, 5], "issueOrPullRequest", github.BODY_FIELDS))]


def test_legacy_units_count_a_number_the_batch_does_not_return_as_zero(monkeypatch, hub):
    # `GitHub.nodes` は求めた番号を必ず載せるので起きないが、載らない番号も読めない本文と同じく 0 件に数える
    hub["hub"] = Hub({3: {"body": ""}})
    seen: dict[str, Any] = {}
    monkeypatch.setattr(units_criteria, "lineup", lambda plans, counts, issues, digests: seen.update(counts=counts) or ())

    units_criteria.read_units(SimpleNamespace(remote_repo=lambda remote: "o/r"), "r", (), [3, 4], "legacy-refactor", Path("."))

    assert seen == {"counts": {3: 0, 4: 0}}


def test_units_with_requirements_do_not_read_the_bodies(monkeypatch, hub):
    hub["hub"] = Hub({})
    doc = _doc(3, "読める")
    monkeypatch.setattr(units_criteria, "requirements", lambda g, remote, issues, root: {3: doc})
    monkeypatch.setattr(units_criteria, "lineup", lambda plans, counts, issues, digests: (counts, digests))

    got = units_criteria.read_units(SimpleNamespace(), "r", (), [3], "standard", Path("."))

    assert got == ({3: 1}, {3: doc.criteria_digest})
    assert hub["hub"].calls == []


# --- units_criteria.all_recorded（スプリントの PR の前の全件の確認） ------------------------------


def _doc(issue: int, *criteria: str) -> Any:
    text = f"元の Issue: https://github.com/o/r/issues/{issue}\n\n## 受け入れ条件\n\n" + "".join(f"- [ ] {c}\n" for c in criteria)
    return parse_doc(f"issues/issue-{issue}-requirements.md", text.encode(), source="worktree", commit=None, repo="o/r")


def _recorded(doc: Any) -> str:
    rows = tuple(inputs.TableRow("リリース後", "", c.digest, c.number) for c in doc.criteria)
    return f"## 報告\n\nx\n\n{inputs.CHECKS_HEADING}\n\n{acc.table_text(inputs.RunTable(RUN, doc.path, rows))}\n"


def _ctx(issues: list[Any], mode: str = "standard") -> Any:
    run = SimpleNamespace(inputs={"issues": issues, "mode": mode, "run": RUN})
    return SimpleNamespace(run=run, sprint=Path("."), remote="origin", repo="o/sprint")


def _all_recorded(ctx: Any) -> None:
    units_criteria.all_recorded(ctx.run, ctx.sprint, ctx.remote, ctx.repo)


DOCS = {3: _doc(3, "読める", "書ける"), 4: _doc(4, "動く"), 5: _doc(5, "止まる")}


@pytest.fixture
def docs(monkeypatch: pytest.MonkeyPatch) -> list[list[int]]:
    asked: list[list[int]] = []

    def requirements(g, remote, issues, root):
        asked.append(list(issues))
        return {n: DOCS[n] for n in issues}

    monkeypatch.setattr(units_criteria, "requirements", requirements)
    return asked


def test_all_recorded_reads_every_body_once_in_sorted_unique_order_and_passes(hub, docs):
    hub["hub"] = Hub({n: {"body": _recorded(DOCS[n])} for n in (3, 4)})

    _all_recorded(_ctx(["4", 3, 4]))

    assert docs == [[3, 4]] and hub["repos"] == ["o/sprint"]
    assert hub["hub"].calls == [("nodes", ([3, 4], "issueOrPullRequest", github.BODY_FIELDS))]


@pytest.mark.parametrize("node", [None, {}, {"body": None}], ids=["載らない", "空の節点", "文字列でない本文"])
def test_all_recorded_treats_an_unreadable_body_as_empty_and_lists_its_criteria(hub, docs, node):
    got: dict[int, Any] = {3: {"body": _recorded(DOCS[3])}, 5: {"body": _recorded(DOCS[5])}}
    if node is not None:
        got[4] = node
    hub["hub"] = Hub(got)

    with pytest.raises(UnitsStopped) as raised:
        _all_recorded(_ctx([3, 4, 5]))

    assert raised.value.kind == "incomplete"
    assert "#4:1" in raised.value.detail and "#3:" not in raised.value.detail and "#5:" not in raised.value.detail


def test_all_recorded_reads_nothing_in_legacy_refactor(hub, docs):
    hub["hub"] = Hub({})

    _all_recorded(_ctx([3], mode="legacy-refactor"))

    assert docs == [] and hub["hub"].calls == []
