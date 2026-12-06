"""空いた時間にやることの一覧（#4050 の受け入れ条件 9・10、#4088 の 4・5 点目）。"""

from __future__ import annotations

import json
import os
import subprocess
from dataclasses import replace
from datetime import UTC, datetime, timedelta
import re
from collections.abc import Callable
from typing import Any, Optional

import httpx
import pytest
from githubkit import GitHub as Client

from ndf.adapters import github
from ndf.contracts import causes, limits
from ndf.progress import lane, model, plan, store
from ndf.progress.lane.types import BaseRef, IdleFold, Request
from ndf.progress.plan import cli as plan_cli
from ndf.progress.plan import idle
from plan_decls import REPO, decl, doc
from result_json import last_result

GH_REPO = "o/r"
PER_PAGE = 100
BASE = BaseRef("origin", "main", "origin/main")
MARKERS = ("NDF_RELAY_PLAN", "NDF_LANES_RUN", "NDF_AI_CHILD", "NDF_FACTORY_RUN", "NDF_ORGANIZER_DIR")


@pytest.fixture(autouse=True)
def _no_markers(monkeypatch):
    # この試験を流す会話が NDF の起動した子でも、書き手の判定を試験ごとに決める
    for name in MARKERS:
        monkeypatch.delenv(name, raising=False)


# --- 差し替えた GitHub・Git・時計 -------------------------------------------------------------------------


def _issue(number: int, milestone: Optional[tuple[int, str]], pull: bool = False) -> dict[str, Any]:
    row: dict[str, Any] = {"number": number, "title": f"課題 {number}"}
    row["milestone"] = None if milestone is None else {"number": milestone[0], "title": milestone[1]}
    if pull:
        row["pull_request"] = {"url": "x"}
    return row


def _paged(rows: list[dict]) -> list[list[dict]]:
    """REST の一覧のページ（100 件ずつ。最後のページが 100 件ちょうどなら空のページを足す）。"""
    pages = [rows[i : i + PER_PAGE] for i in range(0, len(rows), PER_PAGE)] or [[]]
    return pages + ([[]] if len(pages[-1]) == PER_PAGE else [])


class FakeHub:
    """GitHub の REST と GraphQL を回答する。`milestone_of` は課題 → 所属のマイルストーンの番号、`issues` はマイルストーン → Issue の一覧、
    `pulls` は開いた PR の一覧。`during` は最初の読み取りで 1 回打つ（作り直しの途中に計画が進む試験）。"""

    def __init__(self, milestone_of: dict[int, int], issues: dict[int, list[dict]], pulls: list[dict]) -> None:
        self.milestone_of = milestone_of
        self.issues = issues
        self.pulls = pulls
        self.seen: list[httpx.Request] = []
        self.fail = False
        self.during: Optional[Callable[[], None]] = None

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.seen.append(request)
        if self.during is not None:
            hook, self.during = self.during, None
            hook()
        if self.fail:
            return httpx.Response(500, json={"message": "boom"})
        if request.url.path == "/graphql":
            return httpx.Response(200, json={"data": {"repository": self._nodes(json.loads(request.content)["query"])}})
        page = int(request.url.params["page"]) - 1
        if request.url.path == f"/repos/{GH_REPO}/pulls":
            pages = _paged(self.pulls)
        elif request.url.path == f"/repos/{GH_REPO}/issues":
            pages = _paged(self.issues.get(int(request.url.params["milestone"]), []))
        else:
            return httpx.Response(404, json={"message": "no"})
        return httpx.Response(200, json=pages[page] if page < len(pages) else [])

    def _nodes(self, query: str) -> dict[str, Any]:
        out = {}
        for alias, number in _aliases(query):
            m = self.milestone_of.get(number)
            out[alias] = {"milestone": None if m is None else {"number": m}}
        return out

    def reads(self) -> int:
        return sum(1 for r in self.seen if r.method == "GET" or r.url.path == "/graphql")

    def writes(self) -> int:
        return sum(1 for r in self.seen if r.method != "GET" and r.url.path != "/graphql")


def _aliases(query: str) -> list[tuple[str, int]]:
    return [(a, int(n)) for a, n in re.findall(r"(a\d+): issue\(number: (\d+)\)", query)]


def _hub(fake: FakeHub) -> github.GitHub:
    return github.GitHub(GH_REPO, Client("t", transport=httpx.MockTransport(fake), http_cache=False, auto_retry=False))


class FakeGit:
    """取得と `git ls-tree` を回答する。`paths` は基のブランチの `issues/` のパス。"""

    def __init__(self, paths: list[str], code: int = 0, stderr: str = "fatal: no remote") -> None:
        self.paths = paths
        self.code = code
        self.stderr = stderr
        self.fetched: list[tuple[str, str]] = []
        self.listed: list[tuple[str, ...]] = []

    def fetch_branch(self, remote: str, name: str) -> subprocess.CompletedProcess:
        self.fetched.append((remote, name))
        return subprocess.CompletedProcess(["git", "fetch"], self.code, "", self.stderr if self.code else "")

    def run(self, *args: str) -> str:
        self.listed.append(args)
        return "".join(f"{p}\n" for p in self.paths)


class Clock:
    def __init__(self) -> None:
        self.at = datetime(2026, 11, 29, 3, 0, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.at


def _plan(st, lanes=None) -> str:
    lanes = lanes if lanes is not None else [decl("a", [[10]]), decl("b", [[11]], touches=("src/b",))]
    with store.transaction(st) as conn:
        return plan.create_plan(conn, REPO, doc(*lanes), True)


def _view(st, pid):
    with store.transaction(st) as conn:
        return lane.read_view(conn, pid)


def _refresh(st, pid, fake, git, clock=None, extra=(), base=BASE, actor="organizer"):
    return idle.relist(st, pid, lambda: idle.Source(_hub(fake), git, base), list(extra), actor, clock if clock is not None else Clock())


def _issues_of(out) -> list[int]:
    return [i["issue"] for i in out["items"]]


M63 = (63, "63 並列開発計画")
M01 = (1, "01 リファクタリング")
MB = (7, "backlog")


def _world() -> tuple[FakeHub, FakeGit]:
    """計画の行の課題 10・11 は 63 にあり、--milestone で 01 と連番の無い backlog を足す。"""
    issues = {
        63: [_issue(n, M63) for n in (10, 11, 4049, 4050, 9051, 4052, 2489, 4053, 4054, 4055, 900, 30)] + [_issue(31, M63, pull=True)],
        1: [_issue(5, M01), _issue(40, M01)],
        7: [_issue(3, MB)],
    }
    pulls = [{"number": n, "head": {"ref": h}} for n, h in enumerate(
        ["design/issue-2489", "design/4053-parallel-design-ahead", "design/4054-4055-x", "design/feature-x", "sprint/900-x"], 100
    )]  # fmt: skip
    paths = [
        "issues/issue-4049-4050-design.md",
        "issues/issue-9051-design-detail.md",
        "issues/issue-4052-x-design.md",
        "issues/issue-30-plan.md",
    ]
    return FakeHub({10: 63, 11: 63}, issues, pulls), FakeGit(paths)


# --- 並び・設計ブランチの番号・ページ送り -----------------------------------------------------------------------


def test_order_puts_numbered_milestones_first_then_names_then_issue_numbers():
    items = [
        idle.IdleItem(9, "", "backlog", None),
        idle.IdleItem(8, "", "63 並列", 63),
        idle.IdleItem(2, "", "63 並列", 63),
        idle.IdleItem(7, "", "01 構造", 1),
        idle.IdleItem(1, "", "alpha", None),
    ]
    assert [i.issue for i in idle.prioritized(items)] == [7, 2, 8, 1, 9]


@pytest.mark.parametrize(
    ("head", "found"),
    [("design/issue-2489", {2489}), ("design/4050-parallel-design-ahead", {4050}), ("design/4049-4050-x", {4049, 4050}),
     ("design/feature-x", set()), ("sprint/4050-x", set())],
)  # fmt: skip
def test_design_branch_issues_reads_the_leading_numbers(head, found):
    assert model.design_branch_issues(head) == frozenset(found)


def test_pages_stops_at_a_short_page_and_over_the_limit():
    one = {"n": 1}
    fake_rows = {"p": [httpx.Response(200, json=[one] * PER_PAGE), httpx.Response(200, json=[one] * 3)]}

    def handler(_request):
        queue = fake_rows["p"]
        return queue.pop(0) if len(queue) > 1 else queue[0]

    hub = github.GitHub(GH_REPO, Client("t", transport=httpx.MockTransport(handler), http_cache=False, auto_retry=False))
    assert len(hub.pages(f"/repos/{GH_REPO}/issues", {"state": "open"})) == PER_PAGE + 3
    fake_rows["p"] = [httpx.Response(200, json=[one] * PER_PAGE)]
    with pytest.raises(github.GitHubError, match="github.list-pages"):
        hub.pages(f"/repos/{GH_REPO}/issues")


# --- 作り直し（#4050 の 9） --------------------------------------------------------------------------


def test_refresh_lists_open_issues_without_plan_rows_or_designs_in_priority_order(opened):
    pid = _plan(opened)
    fake, git = _world()
    out = _refresh(opened, pid, fake, git, extra=(1, 7))
    # 計画の行（10・11）・設計文書（4049・4050・9051）・設計 PR（2489・4053・4054・4055）・混じった PR（31）を除く
    assert out["status"] == "ok" and out["metrics"]["reused"] is False
    assert _issues_of(out) == [5, 40, 30, 900, 4052, 3]
    assert fake.writes() == 0
    assert git.fetched == [("origin", "main")] and git.listed == [("ls-tree", "--name-only", "origin/main", "issues/")]
    view, _ = _view(opened, pid)
    assert view.idle.listed["milestones"] == [1, 7, 63]


def test_refresh_reads_in_bundles_not_per_row(opened):
    # 同じ課題を 3 行に持つ 12 行の計画・2 ページのマイルストーン・2 ページの PR の一覧で、束 1 + ページ 2 + ページ 2 の 5 回
    rows = [[1], [1], [1], [2], [3], [4]]
    pid = _plan(opened, [decl("a", rows), decl("b", [[n] for n in range(5, 11)], touches=("src/b",))])
    issues = {63: [_issue(n, M63) for n in range(1000, 1000 + PER_PAGE + 5)]}
    pulls = [{"number": n, "head": {"ref": f"sprint/{n}"}} for n in range(PER_PAGE + 2)]
    fake = FakeHub({n: 63 for n in range(1, 11)}, issues, pulls)
    out = _refresh(opened, pid, fake, FakeGit([]))
    assert len(out["items"]) == PER_PAGE + 5
    assert fake.reads() == 5 and fake.writes() == 0


def test_pin_and_exclude_survive_a_refresh_and_planned_issues_drop_out(opened):
    pid = _plan(opened)
    fake, git = _world()
    clock = Clock()
    _refresh(opened, pid, fake, git, clock, extra=(1, 7))
    with store.transaction(opened) as conn:
        idle.adjust(conn, pid, 3, "pin", "急ぐ", "organizer")
        idle.adjust(conn, pid, 900, "pin", "次に急ぐ", "organizer")
        idle.adjust(conn, pid, 40, "exclude", "やらない", "organizer")
    clock.at += timedelta(seconds=1)
    out = _refresh(opened, pid, *_world(), clock, extra=(1, 7))
    assert _issues_of(out) == [3, 900, 5, 30, 4052]
    assert [i["pinned"] for i in out["items"]] == [True, True, False, False, False]
    with store.transaction(opened) as conn:
        plan.add_lane(conn, pid, decl("c", [[3]], touches=("docs/",)))
        idle.adjust(conn, pid, 40, "clear", "戻す", "organizer")
        shown = idle.show(conn, pid)
    assert _issues_of(shown) == [900, 5, 40, 30, 4052] and shown["metrics"]["excluded"] == []


def test_show_reports_free_slots_and_the_listed_time(opened, monkeypatch):
    pid = _plan(opened)
    fake, git = _world()
    _refresh(opened, pid, fake, git, extra=(1,))
    monkeypatch.setattr(idle.machine, "cap", lambda: 6)
    with store.transaction(opened) as conn:
        view, rows = lane.read_view(conn, pid)
        sid = store.create_machine(conn, ("sprint", REPO, "s1"), view.lanes["a"].machine_id, None, [])
        lane.start_row(conn, pid, "a", "r1", sid)
        out = idle.show(conn, pid)
    assert out["metrics"]["free"] == 5 and out["metrics"]["lanes"] == 1 and out["metrics"]["cap"] == 6
    assert out["metrics"]["listed_at"] == Clock()().isoformat()
    assert [i["order"] for i in out["items"]] == list(range(1, len(out["items"]) + 1))


def test_show_without_a_readable_cap_reports_free_as_null(opened, monkeypatch):
    pid = _plan(opened)

    def broken():
        raise idle.named_cap.NamedCapError("壊れた")

    monkeypatch.setattr(idle.machine, "cap", broken)
    with store.transaction(opened) as conn:
        out = idle.show(conn, pid)
    assert out["metrics"]["free"] is None and out["warnings"]


# --- 使い回し（#4088 の 5 点目・I20） -------------------------------------------------------------------


def test_refresh_reuses_the_list_while_the_plan_is_unchanged_and_fresh(opened):
    pid = _plan(opened)
    fake, git = _world()
    clock = Clock()
    outs = [_refresh(opened, pid, fake, git, clock, extra=(1, 7)) for _ in range(5)]
    first_reads = fake.reads()
    assert first_reads == 1 + 3 + 1 and len(git.fetched) == 1
    assert [o["metrics"]["reused"] for o in outs] == [False, True, True, True, True]
    assert all(_issues_of(o) == _issues_of(outs[0]) for o in outs)
    _, events = _plan_events(opened, pid)
    assert [e.draft.kind for e in events].count("idle_listed") == 1
    # 秒を越えると作り直す
    clock.at += timedelta(seconds=limits.seconds(idle.REUSE) + 1)
    assert _refresh(opened, pid, fake, git, clock, extra=(1, 7))["metrics"]["reused"] is False
    assert len(git.fetched) == 2
    # 計画に事象が載ると、秒によらず作り直す
    with store.transaction(opened) as conn:
        plan.open_request(conn, pid, {"lane": "a", "kind": "x"}, "何か", "workflow")
    assert _refresh(opened, pid, fake, git, clock, extra=(1, 7))["metrics"]["reused"] is False
    assert len(git.fetched) == 3


def test_refresh_builds_the_source_only_when_it_rebuilds(opened):
    pid = _plan(opened)
    fake, git = _world()
    clock = Clock()
    built = []

    def source_of():
        built.append(1)
        return idle.Source(_hub(fake), git, BASE)

    outs = [idle.relist(opened, pid, source_of, [1, 7], "organizer", clock) for _ in range(3)]
    assert [o["metrics"]["reused"] for o in outs] == [False, True, True] and len(built) == 1


def test_refresh_reuses_the_list_after_only_adjustments_and_applies_them(opened):
    pid = _plan(opened)
    fake, git = _world()
    clock = Clock()
    first = _refresh(opened, pid, fake, git, clock, extra=(1, 7))
    # 調整（idle_adjusted）だけでは取得も GitHub の読み取りもやり直さず、表示のときに調整を当てる
    with store.transaction(opened) as conn:
        idle.adjust(conn, pid, 3, "pin", "急ぐ", "organizer")
        idle.adjust(conn, pid, 40, "exclude", "やらない", "organizer")
    reads = fake.reads()
    out = _refresh(opened, pid, fake, git, clock, extra=(1, 7))
    assert out["metrics"]["reused"] is True and fake.reads() == reads and len(git.fetched) == 1
    assert _issues_of(out) == [3] + [n for n in _issues_of(first) if n not in (3, 40)]
    # 調整の後にほかの事象が載れば作り直す
    with store.transaction(opened) as conn:
        idle.adjust(conn, pid, 40, "clear", "戻す", "organizer")
        plan.open_request(conn, pid, {"lane": "a", "kind": "x"}, "何か", "workflow")
        idle.adjust(conn, pid, 5, "pin", "次に急ぐ", "organizer")
    assert _refresh(opened, pid, fake, git, clock, extra=(1, 7))["metrics"]["reused"] is False
    assert len(git.fetched) == 2


def test_refresh_rebuilds_when_a_milestone_not_read_before_is_added(opened):
    pid = _plan(opened)
    fake, git = _world()
    clock = Clock()
    first = _refresh(opened, pid, fake, git, clock, extra=(1,))
    assert 3 not in _issues_of(first)
    added = _refresh(opened, pid, fake, git, clock, extra=(1, 7))
    assert added["metrics"]["reused"] is False and 3 in _issues_of(added) and len(git.fetched) == 2
    # 読んだマイルストーンの一部だけなら使い回す
    assert _refresh(opened, pid, fake, git, clock, extra=(7,))["metrics"]["reused"] is True


def _plan_events(st, pid):
    with store.transaction(st) as conn:
        return lane.read_plan(conn, pid)


# --- 失敗と前提 -----------------------------------------------------------------------------------


def test_refresh_stops_without_writing_when_github_or_the_fetch_fails(opened):
    pid = _plan(opened)
    fake, git = _world()
    fake.fail = True
    out = _refresh(opened, pid, fake, git, extra=(1,))
    assert out["status"] == "stopped" and out["cause"]["kind"] == "work_stopped"
    fake2, _ = _world()
    out = _refresh(opened, pid, fake2, FakeGit([], code=128), extra=(1,))
    assert out["status"] == "stopped" and out["cause"]["kind"] == "work_stopped"
    view, _ = _view(opened, pid)
    assert view.idle.listed is None


def test_refresh_masks_the_remote_credentials_in_a_failed_fetch(opened):
    pid = _plan(opened)
    fake, _ = _world()
    failing = FakeGit([], code=128, stderr="fatal: unable to access 'https://x-access-token:ghs_secret@github.com/o/r.git/'")
    out = _refresh(opened, pid, fake, failing, extra=(1,))
    assert out["status"] == "stopped" and "ghs_secret" not in json.dumps(out, ensure_ascii=False)


def test_refresh_reads_the_base_through_the_configured_remote(opened):
    pid = _plan(opened)
    fake, git = _world()
    _refresh(opened, pid, fake, git, extra=(1,), base=BaseRef("upstream", "main", "upstream/main"))
    assert git.fetched == [("upstream", "main")] and git.listed[0][2] == "upstream/main"


def test_refresh_without_any_milestone_needs_the_milestone_option(opened):
    pid = _plan(opened)
    fake, git = _world()
    fake.milestone_of = {}
    out = _refresh(opened, pid, fake, git)
    assert out["status"] == "stopped" and out["cause"]["kind"] == "precondition" and "--milestone" in out["summary"] + json.dumps(out)
    out = _refresh(opened, pid, fake, git, extra=(7,))
    assert out["status"] == "ok" and _issues_of(out) == [3]


def test_refresh_does_not_write_to_a_closed_plan(opened):
    pid = _plan(opened)
    with store.transaction(opened) as conn:
        plan.stop_plan(conn, pid, "やめる")
    fake, git = _world()
    out = _refresh(opened, pid, fake, git, extra=(1,))
    assert out["status"] == "stopped" and out["cause"]["kind"] == "precondition"


# --- 取得の世代（I7） ------------------------------------------------------------------------------


def test_an_older_fetch_does_not_replace_a_list_from_a_later_fetch(opened):
    pid = _plan(opened)
    fake_a, git_a = _world()
    clock = Clock()

    def later():
        # A が取得を始めた後に計画が進み、その後に始めた B が候補 4060 を含む一覧を書く
        with store.transaction(opened) as conn:
            plan.open_request(conn, pid, {"lane": "a", "kind": "x"}, "行が終わった", "workflow")
        fake_b, git_b = _world()
        fake_b.issues[1] = [*fake_b.issues[1], _issue(4060, M01)]
        clock.at += timedelta(seconds=5)
        _refresh(opened, pid, fake_b, git_b, clock, extra=(1,))

    fake_a.during = later
    out = _refresh(opened, pid, fake_a, git_a, clock, extra=(1,))
    assert out["status"] == "ok" and out["metrics"]["superseded"] is True
    with store.transaction(opened) as conn:
        shown = idle.show(conn, pid)
    assert 4060 in _issues_of(shown)


# --- 作り直しの待ち ------------------------------------------------------------------------------


def _with_idle(view, ended: int, listed_ended: Optional[int], requests=()):
    listed = None if listed_ended is None else {"items": [], "ended_seq": listed_ended}
    return replace(view, idle=IdleFold(listed=listed, listed_seq=1, ended_seq=ended), requests={r.key: r for r in requests})


def test_relist_pending_until_a_refresh_after_the_last_row_end_or_a_closed_notice(opened):
    pid = _plan(opened)
    view, _ = _view(opened, pid)
    assert idle.relist_pending(_with_idle(view, 9, None)) is False  # 一覧を使わない計画
    assert idle.relist_pending(_with_idle(view, 9, 3)) is True
    assert idle.relist_pending(_with_idle(view, 9, 9)) is False
    notice = Request("request-1", None, {"kind": idle.RELIST_KIND, "relist": "relist:9"}, "作り直しが済まない")
    assert idle.relist_pending(_with_idle(view, 9, 3, [notice])) is True
    assert idle.relist_pending(_with_idle(view, 9, 3, [replace(notice, closed="待たない")])) is False
    old = replace(notice, body={"kind": idle.RELIST_KIND, "relist": "relist:5"}, closed="済んだ")
    assert idle.relist_pending(_with_idle(view, 9, 3, [old])) is True
    assert idle.relist_after() == limits.seconds("parallel-run.answer-next")


# --- 書き手（#4050 の 10・#4088 の 4 点目・I18） -----------------------------------------------------------


@pytest.mark.parametrize("actor", ["conductor", "workflow"])
def test_only_the_organizer_writes_the_list(opened, refused, actor):
    pid = _plan(opened)
    for kind in ("idle_listed", "idle_adjusted"):
        draft = model.EventDraft(kind, actor, reason="r", payload={"issue": 1, "how": "pin"})
        assert "書けない" in refused(opened, lambda conn: plan._append(conn, pid, [draft]))
    with pytest.raises(model.Refused):
        _refresh(opened, pid, *_world(), actor=actor)
    assert "書けない" in refused(opened, lambda conn: idle.adjust(conn, pid, 1, "pin", "r", actor))


@pytest.mark.parametrize(
    ("environ", "actor"),
    [({}, "organizer"), ({"NDF_RELAY_PLAN": "p6"}, "conductor"), ({"NDF_LANES_RUN": "p6"}, "workflow"),
     ({"NDF_AI_CHILD": "1"}, "conductor"), ({"NDF_FACTORY_RUN": "1"}, "conductor"), ({"NDF_ORGANIZER_DIR": "/x"}, "conductor"),
     ({"NDF_LANES_RUN": "p6", "NDF_RELAY_PLAN": "p6"}, "conductor")],
)  # fmt: skip
def test_caller_actor_reads_the_markers_of_who_is_not_the_organizer(environ, actor):
    assert plan_cli.caller_actor(environ) == actor


@pytest.fixture
def where(root, tmp_path, monkeypatch):
    """CLI が使う計画の保存先。計画はプロセスの中で作り、`_where` を差し替えて git を起動しない。"""
    url = store.default_url(root)
    with store.open_store(url, root) as st:
        _plan(st, [decl("a", [[10]])])
    at = plan_cli.run.Where(root=root, url=url, repo=REPO, cwd=tmp_path)
    monkeypatch.setattr(plan_cli, "_where", lambda _cwd: at)
    # 動いている計画のサブコマンドの後に打つ見守りプロセスの確かめは、計画の記録の保存先を求めるために git を起動する
    monkeypatch.setattr(plan_cli.keep, "ensure", lambda *a: ("idle", None))
    return at


def _cli(capsys, *argv: str) -> tuple[int, dict]:
    capsys.readouterr()
    code = plan_cli.main(list(argv))
    return code, last_result(capsys.readouterr().out)


def test_cli_refuses_set_and_refresh_from_anyone_but_the_organizer(where, capsys, monkeypatch):
    # マーカーごとの書き手は test_caller_actor_reads_the_markers_of_who_is_not_the_organizer が確かめる。ここは CLI の経路だけ
    monkeypatch.setattr(idle, "relist", lambda *a, **k: pytest.fail("書き手を確かめる前に作り直した"))
    monkeypatch.setenv("NDF_RELAY_PLAN", "p6")
    for argv in (["idle", "set", "p6", "--pin", "5", "--reason", "急ぐ"], ["idle", "refresh", "p6"]):
        code, out = _cli(capsys, *argv)
        assert out["cause"]["kind"] == "refused" and code == causes.exit_code("refused")


def test_lanes_run_marks_itself_and_its_children_as_the_workflow(where, capsys, monkeypatch):
    # 目印の環境変数を消すクリーンアップを登録してから、起動の経路が置くかを見る
    monkeypatch.setenv("NDF_LANES_RUN", "")
    seen = []

    def fake_advance(where, name, pol, before=None):
        seen.append(plan_cli.caller_actor(os.environ))
        return {"outcome": "completed", "launched": [], "failed": [], "errors": []}

    monkeypatch.setattr(plan_cli.run, "advance", fake_advance)
    code, _ = _cli(capsys, "run", "p6")
    assert code == 0 and seen == ["workflow"] and os.environ["NDF_LANES_RUN"] == "p6"
    monkeypatch.setattr(idle, "relist", lambda *a, **k: pytest.fail("書き手を確かめる前に作り直した"))
    for argv in (["idle", "set", "p6", "--pin", "5", "--reason", "急ぐ"], ["idle", "refresh", "p6"]):
        code, out = _cli(capsys, *argv)
        assert out["cause"]["kind"] == "refused"


def test_relay_children_of_the_workflow_do_not_inherit_its_marker(tmp_path):
    # 耐久ワークフローの中から中継が起動するセッション（オーガナイザーのセッションなど）を workflow と扱わない
    from ndf.domains.relay import hub

    parent = {"NDF_LANES_RUN": "p6", "PATH": "/usr/bin"}
    organizer = hub.spawn_env(parent, tmp_path, "o1", {})
    assert "NDF_LANES_RUN" not in organizer and plan_cli.caller_actor(organizer) == "organizer"
    assert plan_cli.caller_actor(hub.spawn_env(parent, tmp_path, "a", {"plan": "p6"})) == "conductor"


def test_cli_lets_the_organizer_set_refresh_and_show(where, capsys, monkeypatch):
    seen = []

    def fake_refresh(st, pid, source, extra, actor, now):
        seen.append((extra, actor))
        return idle.result.result(idle.TOOL, idle.result.OK, "作り直した", metrics={"reused": False})

    monkeypatch.setattr(idle, "relist", fake_refresh)
    # 読む先は作り直すときだけ組む。使い回しの判定の前に git と gh を起動しない（I20）
    monkeypatch.setattr(plan_cli.lane, "base_ref_of", lambda cwd: pytest.fail("使い回しの判定の前に git を起動した"))
    monkeypatch.setattr(plan_cli.github, "client", lambda: pytest.fail("使い回しの判定の前に gh を起動した"))
    code, out = _cli(capsys, "idle", "set", "p6", "--exclude", "5", "--reason", "やらない")
    assert code == 0 and out["status"] == "ok"
    code, out = _cli(capsys, "idle", "refresh", "p6", "--milestone", "3", "--milestone", "4")
    assert code == 0 and seen == [([3, 4], "organizer")]
    monkeypatch.setattr(plan_cli.run, "probes", lambda repo, name: type("P", (), {"wrappers": staticmethod(dict)})())
    code, out = _cli(capsys, "idle", "show", "p6")
    assert code == 0 and out["metrics"]["excluded"] == [5]
