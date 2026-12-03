"""並列開発計画の状況の報告（`ndf lanes report`）。

判定（`build` などの I/O を持たない部分）は手で組んだ状態から、読み取りの部分は偽の GitHub・Git から確かめる。
実ネットワーク・子プロセス・実時間の待ちを使わない。
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any, Optional

import pytest

from ndf.adapters import github
from ndf.adapters.git import GitError
from ndf.contracts import result
from ndf.progress import lane, plan, store
from ndf.progress.lane import liveness, machine
from ndf.progress.plan import report
from plan_decls import REPO, decl, doc
from plan_rows import run_sprint

NOW = datetime(2026, 12, 3, 5, 6, tzinfo=UTC)
GH_REPO = "o/r"


# --- 手で組む状態 --------------------------------------------------------------------------------------


def _row(key: str, state: str, issues: list[int], **extra: Any) -> dict[str, Any]:
    return {"row": key, "state": state, "input": {"kind": "sprint", "issues": issues}, "sprint_id": extra.pop("sprint_id", None), **extra}


def _lane(name: str, state: str, rows: list[dict[str, Any]], kind: Optional[str] = None, **extra: Any) -> dict[str, Any]:
    item: dict[str, Any] = {"lane": name, "state": state, "rows": rows, **extra}
    if kind is not None:
        item["liveness"] = {"kind": kind, "reason": f"{kind} の理由", "row": rows[0]["row"]}
    return item


def _status(items: list[dict[str, Any]], open_requests: Optional[list[dict[str, Any]]] = None) -> dict[str, Any]:
    metrics = {"plan_id": "pid", "plan": "p9", "state": "running", "open_requests": open_requests or []}
    return {"items": items, "metrics": metrics}


def _pull(number: int, head: str, mentions: tuple[int, ...] = ()) -> report.Pull:
    return report.Pull(number, f"PR {number}", "main", head, f"https://github.com/{GH_REPO}/pull/{number}", frozenset(mentions))


def _facts(items: list[dict[str, Any]], **kw: Any) -> report.Facts:
    base: dict[str, Any] = dict(
        status=_status(items),
        free={"free": 2, "lanes": 4, "cap": 6},
        sprints={},
        idle_lanes={},
        titles={},
        pulls=[],
        unreleased=None,
        now=NOW,
        warnings=[],
    )
    base.update(kw)
    return report.Facts(**base)


def _four_lanes() -> list[dict[str, Any]]:
    held = {"phase": ["implement"], "waiting": {"implement": ["a"]}, "stage": ["実装"], "since": "2026-12-03T00:00:00+00:00"}
    return [
        _lane("a", "running", [_row("r1", "running", [10], sprint_id="s-a", phase="implement")], "alive"),
        _lane("b", "running", [_row("r1", "running", [20], sprint_id="s-b", phase=None, held=held)], "held"),
        _lane("c", "pending", [_row("r1", "pending", [30])], "idle"),
        _lane("d", "running", [_row("r1", "running", [40], sprint_id="s-d", phase="design")], "stalled"),
        _lane("e", "completed", [_row("r1", "completed", [50])], "idle"),
        _lane("f", "cancelled", [_row("r1", "cancelled", [60])], "idle"),
    ]


# --- 判定 ---------------------------------------------------------------------------------------------


def test_build_groups_unfinished_lanes_and_counts_them():
    out = report.build_report(_facts(_four_lanes(), titles={10: "課題 10", 20: "課題 20"}))
    assert out["tool"] == "lanes" and out["status"] == result.OK
    groups = {i["lane"]: i["group"] for i in out["items"]}
    # 終わったレーン（completed・cancelled）は載せない
    assert groups == {"a": "running", "b": "held", "c": "pending", "d": "other"}
    m = out["metrics"]
    assert m["plan"] == "p9" and m["state"] == "running"
    assert m["counts"] == {"running": 1, "held": 1, "pending": 1, "other": 1}
    assert m["machine"] == {"free": 2, "lanes": 4, "cap": 6}
    assert m["generated_at"] == NOW.isoformat() and m["generated_at_jst"] == "2026-12-03 14:06 JST"
    a = next(i for i in out["items"] if i["lane"] == "a")
    assert a["row"] == "r1" and a["phase"] == "implement" and a["issues"] == [{"number": 10, "title": "課題 10"}]
    assert a["liveness"] == {"kind": "alive", "reason": "alive の理由"}


def test_build_shows_what_a_held_lane_waits_for():
    out = report.build_report(_facts(_four_lanes()))
    b = next(i for i in out["items"] if i["lane"] == "b")
    assert b["waiting"]["waiting"] == {"implement": ["a"]} and b["waiting"]["stage"] == ["実装"]
    # 題を読めなかった課題は題を空にする
    assert b["issues"] == [{"number": 20, "title": None}]


def test_build_a_pending_lane_uses_its_first_pending_row_and_marks_lanes_from_the_idle_list():
    items = [_lane("c", "pending", [_row("r1", "completed", [29]), _row("r2", "pending", [30]), _row("r3", "pending", [31])], "idle")]
    out = report.build_report(_facts(items, idle_lanes={"c": 30}))
    c = out["items"][0]
    assert c["row"] == "r2" and [i["number"] for i in c["issues"]] == [30] and c["from_idle"] == 30


def test_build_carries_open_requests_with_kind_lane_and_reason():
    reqs = [{"request": "q1", "lane": "a", "reason": "設計の承認", "kind": "gate"}, {"request": "q2", "lane": "b", "reason": "質問"}]
    out = report.build_report(_facts(_four_lanes(), status=_status(_four_lanes(), reqs)))
    assert out["metrics"]["open_requests"] == [
        {"request": "q1", "kind": "gate", "lane": "a", "reason": "設計の承認"},
        {"request": "q2", "kind": None, "lane": "b", "reason": "質問"},
    ]


def test_pulls_from_the_sprint_record_win_over_issue_mentions():
    sprints = {"s-a": report.Sprint(prs=(7,), branch="sprint/10-x"), "s-b": report.Sprint(prs=(), branch="sprint/20-y")}
    pulls = [
        _pull(7, "design/10-x"),  # 記録の番号
        _pull(8, "sprint/10-x"),  # 記録のブランチ
        _pull(9, "other", mentions=(10,)),  # 記録で見つかったレーンでは、課題の番号の言及を候補にしない
        _pull(11, "sprint/20-y"),
        _pull(12, "fix/40", mentions=(40,)),
    ]
    out = report.build_report(_facts(_four_lanes(), sprints=sprints, pulls=pulls))
    by = {i["lane"]: i["pulls"] for i in out["items"]}
    assert [(p["number"], p["found"]) for p in by["a"]] == [(7, "record"), (8, "record")]
    assert [(p["number"], p["found"]) for p in by["b"]] == [(11, "record")]
    assert [(p["number"], p["found"]) for p in by["d"]] == [(12, "issue_mention")]
    assert by["c"] == []
    assert by["a"][0] == {
        "number": 7,
        "title": "PR 7",
        "base": "main",
        "head": "design/10-x",
        "url": f"https://github.com/{GH_REPO}/pull/7",
        "found": "record",
    }


def test_build_keeps_warnings_and_the_unreleased_pulls():
    unreleased = {"tag": "ndf--v11.2.2", "version": "11.2.2", "ref": "origin/main", "pulls": [{"number": 5, "title": "t", "url": "u"}]}
    out = report.build_report(_facts(_four_lanes(), unreleased=unreleased, warnings=["GitHub を読めない"]))
    assert out["metrics"]["unreleased"] == unreleased and out["warnings"] == ["GitHub を読めない"]


def test_build_leaves_unreleased_empty_when_it_could_not_be_read():
    out = report.build_report(_facts(_four_lanes()))
    assert out["metrics"]["unreleased"] is None


def test_sprint_of_reads_the_pr_design_pr_and_branch_of_the_context():
    got = report.sprint_of({"pr": 5, "design_pr": 4, "branch": "sprint/1-x", "worktree": "/w"})
    assert got == report.Sprint(prs=(5, 4), branch="sprint/1-x")
    assert report.sprint_of({"pr": None, "branch": None}) == report.Sprint(prs=(), branch=None)


def test_pull_from_rest_collects_issue_mentions_in_title_and_body():
    raw = {
        "number": 3,
        "title": "Fix: 直す（#41）",
        "body": "Closes #42\n#43a は番号でない。 #44",
        "head": {"ref": "fix/x"},
        "base": {"ref": "main"},
    }
    got = report.Pull.from_rest(raw, GH_REPO)
    assert got.number == 3 and got.head == "fix/x" and got.base == "main" and got.mentions == frozenset({41, 42, 44})
    assert got.url == f"https://github.com/{GH_REPO}/pull/3"
    # 本文の無い PR は題だけを見る
    assert report.Pull.from_rest({**raw, "body": None}, GH_REPO).mentions == frozenset({41})


# --- リリースの後のマージ --------------------------------------------------------------------------------


def test_tag_glob_fills_the_plugin_and_reads_the_version_back():
    glob = report.tag_glob("{plugin}--v{version}", "ndf")
    assert glob == "ndf--v*" and report.version_of_tag(glob, "ndf--v11.2.2") == "11.2.2"
    assert report.tag_glob("v{version}", None) == "v*"
    with pytest.raises(report.ReportGap):
        report.tag_glob(None, "ndf")
    with pytest.raises(report.ReportGap):
        report.tag_glob("{plugin}--v{version}", None)


def test_parse_merges_reads_merge_commits_and_squashed_commits():
    log = (
        "Merge pull request #5189 from devbasex/sprint/5101-x\x1fDocs: 直す\n\n本文\x1e\n"
        "Add: 足す (#5190)\x1f\x1e\n"
        "Fix: 番号の無いコミット\x1f\x1e\n"
    )
    assert report.parse_merges(log) == [(5189, "Docs: 直す"), (5190, "Add: 足す")]


class FakeGit:
    def __init__(self, outputs: dict[tuple[str, ...], str], fail: bool = False) -> None:
        self.outputs = outputs
        self.fail = fail
        self.seen: list[tuple[str, ...]] = []

    def run(self, *args: str) -> str:
        self.seen.append(args)
        if self.fail:
            raise GitError("git が落ちた")
        return self.outputs[args[:2]]

    def log_of(self, rev: str, *options: str) -> str:
        return self.run("log", *options, rev)


REF = report.ReleaseRef(glob="ndf--v*", ref="origin/main", repo=GH_REPO)


def test_read_unreleased_lists_pulls_after_the_latest_tag():
    git = FakeGit(
        {
            ("tag", "--list"): "ndf--v11.2.2\nndf--v11.2.1\n",
            ("log", "--first-parent"): "Merge pull request #7 from o/b\x1fAdd: 七\x1e",
        }
    )
    got, warnings = report.read_unreleased(git, REF)
    assert warnings == []
    assert got == {
        "tag": "ndf--v11.2.2",
        "version": "11.2.2",
        "ref": "origin/main",
        "pulls": [{"number": 7, "title": "Add: 七", "url": f"https://github.com/{GH_REPO}/pull/7"}],
    }
    assert git.seen[1][-1] == "ndf--v11.2.2..origin/main"


def test_read_unreleased_turns_failures_into_warnings():
    got, warnings = report.read_unreleased(FakeGit({}, fail=True), REF)
    assert got is None and len(warnings) == 1 and "git が落ちた" in warnings[0]
    got, warnings = report.read_unreleased(FakeGit({("tag", "--list"): ""}), REF)
    assert got is None and "ndf--v*" in warnings[0]


# --- GitHub ------------------------------------------------------------------------------------------


class FakeHub:
    repo = GH_REPO

    def __init__(self, titles: dict[int, str], pulls: list[dict[str, Any]], fail: Optional[str] = None) -> None:
        self.titles = titles
        self.pulls = pulls
        self.fail = fail

    def nodes(self, numbers, node, fields):
        if self.fail == "nodes":
            raise github.GitHubError("課題を読めない")
        assert node == "issue" and "title" in fields
        return {n: ({"title": self.titles[n]} if n in self.titles else {}) for n in numbers}

    def pages(self, path, query=None):
        if self.fail == "pages":
            raise github.GitHubError("PR を読めない")
        assert path == f"/repos/{GH_REPO}/pulls" and query == {"state": "open"}
        return self.pulls


def _raw_pull(number: int, head: str, body: str = "") -> dict[str, Any]:
    return {
        "number": number,
        "title": f"PR {number}",
        "body": body,
        "head": {"ref": head},
        "base": {"ref": "main"},
    }


def test_read_github_reads_titles_and_open_pulls():
    got = report.read_github(lambda: FakeHub({1: "一"}, [_raw_pull(3, "x", "#1")]), [1, 2])
    assert got.titles == {1: "一"} and [p.number for p in got.pulls] == [3] and got.warnings == []


@pytest.mark.parametrize("fail", ["nodes", "pages", "make"])
def test_read_github_failures_become_warnings_and_empty_fields(fail):
    def make():
        if fail == "make":
            raise github.GitHubError("認証が無い")
        return FakeHub({1: "一"}, [_raw_pull(3, "x")], fail)

    got = report.read_github(make, [1])
    assert len(got.warnings) >= 1
    if fail in ("nodes", "make"):
        assert got.titles is None
    if fail in ("pages", "make"):
        assert got.pulls == []


# --- 計画から組む -----------------------------------------------------------------------------------------


def test_report_of_reads_the_plan_and_never_fails_on_github_or_git(opened, monkeypatch):
    # ほかの計画を探しに行かない（マシンの数は自分の計画だけで数える）
    monkeypatch.setattr(machine, "read_lanes", lambda *_a, **_k: None)
    with store.transaction(opened) as conn:
        pid = plan.create_plan(conn, REPO, doc(decl("a", [[1]]), decl("b", [[2]], touches=("src/b",))), True)
    sid = run_sprint(opened, pid, "a", "r1", "sa", outcome=None)
    with store.transaction(opened) as conn:
        view, rows = lane.read_view(conn, pid)
        sprints = report.sprint_records(conn, report.sprint_ids(rows))
    # 定義の無いスプリント（試験の作り）は記録を持たないとして扱い、理由を警告に出す
    assert sprints[0] == {} and len(sprints[1]) == 1 and sid in sprints[1][0]
    probes = liveness.Probes(wrapper_name=lambda n: f"w-{n}", wrappers=lambda: {"w-a": {"running": True}}, sprint=lambda _s: None)

    def broken_release() -> tuple[Any, report.ReleaseRef]:
        raise GitError("リモートが無い")

    hub = lambda: FakeHub({1: "一", 2: "二"}, [_raw_pull(9, "x", "Closes #1")])  # noqa: E731
    out = report.report_of(pid, view, rows, sprints, report.Sources(probes, hub, broken_release), NOW)
    assert out["status"] == result.OK and out["metrics"]["unreleased"] is None
    assert any("リモートが無い" in w for w in out["warnings"])
    by = {i["lane"]: i for i in out["items"]}
    assert by["a"]["sprint_id"] == sid and by["a"]["issues"] == [{"number": 1, "title": "一"}]
    assert [p["number"] for p in by["a"]["pulls"]] == [9] and by["b"]["group"] == "pending"
