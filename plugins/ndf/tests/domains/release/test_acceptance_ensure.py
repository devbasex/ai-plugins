"""管理先が Redmine のリポジトリの、リリースの対応の記録（#5418）。

キーを持たない CD は対応の記録を作らずにリリース記録を書き、キーを持つ会話で読むコマンドが足す。GitHub と Redmine は偽物で、外へつながない。
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

import pytest
from tickets_world import World, joined, without_key

from ndf.contracts import result
from ndf.core import issue_body
from ndf.domains.release import (
    acceptance_ensure,
    acceptance_record,
    approval_decide,
    record,
    record_decide,
    record_unversioned,
)
from ndf.domains.release import cli as release_cli
from ndf.domains.release.acceptance_record_decide import AcceptanceError

from ._fakes import HEAD, FakeHub, merged_node, pull, section
from .test_acceptance_record import CR1, CR2, CR3, COMMITS, MERGE, RELEASE, RUN, VERSION, _commit, _table
from .test_release_cd import _hub as cd_hub
from .test_release_cd import _lander, _shown, _user

TICKET_7 = "## 受け入れ条件の確認\n\n" + _table(
    "issues/7/requirements.md", f"| 1 | マージ前 | test_a | `{CR1}` |", f"| 2 | マージ前 | test_b | `{CR2}` |"
)
TICKET_9 = "## 受け入れ条件の確認\n\n" + _table("issues/9/requirements.md", f"| 1 | リリース後 | — | `{CR3}` |")
TRAILER = f"""## 通した工程

対象の Issue: redmine#7 redmine#9
確認の表: redmine#7 issues/7/requirements.md
確認の表: redmine#9 issues/9/requirements.md
実行: {RUN}
モード: standard
"""


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> World:
    w = joined(tmp_path, monkeypatch, version=1, branch_strategy=section("plugin"))
    w.fake.add(7, description="報告\n" + issue_body.encode_block(TICKET_7))
    w.fake.add(9, description="報告\n" + issue_body.encode_block(TICKET_9))
    return w


def _hub(**more: Any) -> FakeHub:
    """含めた PR #11・#12 のリリース。GitHub の Issue #7・#9 は、チケットと番号が同じだけの無関係な Issue。"""
    released = pull(RELEASE, head="r" * 40, base="main", ref=f"release/v{VERSION}", merged=True)._replace(merge_sha=MERGE)
    nodes = {
        11: merged_node(11, TRAILER),
        12: merged_node(12, "直した\n\nRefs redmine#8\n"),
        7: {"body": "別の Issue"},
        9: {"body": "別の Issue"},
    }
    return FakeHub(pulls={RELEASE: released}, commits_of={"r" * 40: list(COMMITS)}, node_data=nodes, **more)


def _run(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], world: World, hub: FakeHub, *argv: str) -> dict[str, Any]:
    monkeypatch.setattr(release_cli, "_hub", lambda args, remote=None: hub)
    monkeypatch.setattr(release_cli, "_main_dir", lambda args: world.main)
    release_cli.main([*argv, "--root", str(world.main)])
    out = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert result.errors(out) == []
    return out


def _records(hub: FakeHub, number: int) -> list[record_decide.Record]:
    return record_decide.records(c.body for c in hub.comments(number))


def _released(hub: FakeHub, world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    """キーの無い CD が書いたリリース記録を置く。キーは戻す。"""
    with monkeypatch.context() as m:
        without_key(m)
        record.write(hub, RELEASE, "main", acceptance_ensure.issue_source_of(world.main, hub))
    assert [r.acceptance for r in _records(hub, 11)] == [None]


def _issue_reads(hub: FakeHub) -> list[Any]:
    return [r for r in hub.node_reads if r[0] == "issue"]


# --- 書く側（CD。キーを持たない） ---


def test_record_without_a_key_writes_the_records_and_puts_off_the_acceptance(world, monkeypatch, capsys) -> None:
    without_key(monkeypatch)
    hub = _hub()
    out = _run(monkeypatch, capsys, world, hub, "record", "--pr", str(RELEASE), "--production", "main")
    assert out["status"] == "ok" and "next" not in out and acceptance_ensure.DEFERRED_NOTE in out["summary"]
    assert [len(_records(hub, n)) for n in (11, 12)] == [1, 1]
    assert world.fake.requests == [] and _issue_reads(hub) == []
    held, other = out["items"]
    assert held["acceptance_deferred"] is True and "acceptance_deferred" not in other
    argv = ["ndf", "release-steps", "record-acceptance", "--pr", "11", "--version", VERSION, "--commit", MERGE]
    assert held["acceptance_command"] == {"argv": [*argv, "--release-pr", "50", "--included", "11", "--included", "12"]}


def test_record_without_a_key_puts_off_each_unit(world, monkeypatch, capsys) -> None:
    without_key(monkeypatch)
    hub = _hub()
    lines = [
        record_decide.included_trailer([11, 12]),
        record_decide.unit_trailer("a", VERSION, [11]),
        record_decide.unit_trailer("b", "2.0.1", [12]),
    ]
    hub.commits_of["r" * 40] = [_commit("r" * 40, "Release: a v1.2.4\n\n" + "\n".join(lines) + "\n", "d2" * 20), *COMMITS[1:]]
    out = _run(monkeypatch, capsys, world, hub, "record", "--pr", str(RELEASE), "--production", "main")
    put_off = [i["acceptance_command"]["argv"] for i in out["items"] if i.get("acceptance_deferred")]
    assert [(a[a.index("--version") + 1], a[a.index("--unit") + 1]) for a in put_off] == [(VERSION, "a"), ("2.0.1", "b")]
    assert "next" not in out


def test_record_with_a_key_copies_the_tables_of_the_tickets(world, monkeypatch, capsys) -> None:
    hub = _hub()
    out = _run(monkeypatch, capsys, world, hub, "record", "--pr", str(RELEASE), "--production", "main")
    assert not [i for i in out["items"] if "acceptance_deferred" in i]
    made = _records(hub, 11)[0].acceptance
    assert made is not None and [r["issues"] for r in made["runs"]] == [[7, 9], [8]]
    assert [len(t["rows"]) for t in made["runs"][0]["tables"]] == [2, 1]
    assert _issue_reads(hub) == []


def test_unversioned_record_without_a_key_puts_off_with_the_landed_commit(world, monkeypatch) -> None:
    without_key(monkeypatch)
    hub = _hub()
    source = acceptance_ensure.issue_source_of(world.main, hub)
    shape = record_unversioned._Shape(hub.pull(RELEASE), MERGE, (11, 12), 11, None, ())  # type: ignore[arg-type]
    assert record_unversioned._holder_acceptance(hub, shape, "main abc1234", source) == (None, True)
    d = record_unversioned._deferred(shape, "main abc1234")
    assert (d.pr, d.commit, d.release_pr, d.included) == (11, MERGE, RELEASE, (11, 12))
    assert hub.node_reads == [] and world.fake.requests == []
    # 有効な対応の記録が既にあれば後回しにしない
    held = acceptance_record.record_acceptance(hub, _given(), lambda h: None, acceptance_record.github_issues(hub))
    assert held[0] == acceptance_record.WRITTEN
    assert record_unversioned._holder_acceptance(hub, shape, VERSION, source) == (None, False)


def _given() -> acceptance_record.Given:
    return acceptance_record.Given(11, VERSION, MERGE, RELEASE, (11, 12), None)


def test_unversioned_result_lists_the_command_of_the_put_off_record(world, monkeypatch, capsys) -> None:
    from ndf.domains.release.acceptance_record_decide import Deferred

    rep = record_decide.Record("main abc1234", RELEASE, (11, 12), None, (), ("web",), MERGE)
    put_off = Deferred(11, "main abc1234", None, MERGE, RELEASE, (11, 12))
    written = [record.Written(11, record.WRITTEN), record.Written(12, record.WRITTEN)]
    got = record_unversioned.Outcome(rep, ("web",), (), {}, {}, True, (), written, put_off)
    monkeypatch.setattr(record_unversioned, "write_unversioned", lambda *a: got)
    monkeypatch.setattr(release_cli, "_remote_name", lambda args: "origin")
    monkeypatch.setattr(release_cli, "_hub", lambda args, remote=None: _hub())
    monkeypatch.setattr(release_cli, "_main_dir", lambda args: world.main)
    args = argparse.Namespace(root=str(world.main), pr=RELEASE, production="main")
    strategy = release_cli._strategy(args)
    given = record_unversioned.Unversioned("main abc1234", ("web",), (), frozenset(), None, "")
    out = release_cli._unversioned_result(args, strategy, given)
    result.emit(out)
    capsys.readouterr()
    assert "next" not in out
    assert [i["number"] for i in out["items"] if i.get("acceptance_deferred")] == [11]
    assert out["items"][0]["acceptance_command"]["argv"][7:9] == ["--commit", MERGE]


def test_the_approved_merge_finishes_and_names_the_put_off_unit(world, monkeypatch, tmp_path) -> None:
    without_key(monkeypatch)
    hub = cd_hub([_shown(), _user()])
    hub.responses[("POST", "/repos/o/r/pulls")] = {"number": 8}
    rec = record_decide.Record(VERSION, 7, (11,))
    from ndf.domains.release.acceptance_record_decide import Deferred

    sources = []

    def write(hub: Any, number: int, production: str, source: Any, formats: Any, sha: Any) -> Any:
        sources.append(source)
        return (rec, [record.Written(11, record.WRITTEN)], [Deferred(11, VERSION, None, MERGE, 7, (11,))])

    monkeypatch.setattr(record, "write", write)
    lander = _lander(hub, approval=2, output=tmp_path / "out", run=(42, "u"), source=acceptance_ensure.issue_source_of(world.main, hub))
    done = lander.land(7)
    assert done.merged and done.kind is None and sources[0].defer
    assert f"#11 の値 {VERSION}" in done.detail and acceptance_ensure.DEFERRED_NOTE in done.detail
    assert len(approval_decide.merge_done_candidates(hub.comments(7), 7, HEAD, 2)) == 1


# --- 読む側（会話） ---


def test_reading_the_records_with_a_key_adds_the_missing_acceptance_once(world, monkeypatch, capsys) -> None:
    hub = _hub()
    _released(hub, world, monkeypatch)
    out = _run(monkeypatch, capsys, world, hub, "records", "--pr", "11", "--version", VERSION, "--bodies")
    assert out["outputs"]["issues"] == [7, 8, 9] and len(out["outputs"]["acceptance_targets"]) == 3
    assert len(hub.comments(11)) == 2 and _issue_reads(hub) == []
    again = _run(monkeypatch, capsys, world, hub, "records", "--pr", "11", "--version", VERSION, "--bodies")
    assert again["outputs"]["acceptance_targets"] == out["outputs"]["acceptance_targets"] and len(hub.comments(11)) == 2


def test_reading_the_records_without_a_key_stops_with_the_command(world, monkeypatch, capsys) -> None:
    hub = _hub()
    _released(hub, world, monkeypatch)
    without_key(monkeypatch)
    out = _run(monkeypatch, capsys, world, hub, "records", "--pr", "11", "--version", VERSION)
    assert out["cause"]["kind"] == "precondition" and "redmine-cli" in out["summary"]
    assert out["next"]["argv"][1:3] == ["release-steps", "record-acceptance"] and MERGE in out["next"]["argv"]
    assert len(hub.comments(11)) == 1 and world.fake.requests == []


def test_record_acceptance_without_a_key_stops_before_writing(world, monkeypatch, capsys) -> None:
    without_key(monkeypatch)
    hub = _hub()
    argv = ["record-acceptance", "--pr", "11", "--version", VERSION, "--commit", MERGE, "--included", "11"]
    out = _run(monkeypatch, capsys, world, hub, *argv)
    assert out["cause"]["kind"] == "precondition" and "redmine-cli" in out["summary"] and hub.comments_of == {}


def test_a_github_repository_reads_no_settings_and_adds_nothing(tmp_path: Path) -> None:
    hub = _hub()
    assert acceptance_ensure.ensure_of(tmp_path, hub) is None
    source = acceptance_ensure.issue_source_of(tmp_path, hub)
    assert (source.prefix, source.defer) == ("", False)
    assert source.read([7]) == {7: "別の Issue"} and hub.node_reads == [("issue", (7,))]


# --- 本番へ入れたコミットの求め方 ---


def test_the_commit_comes_from_the_record_or_the_merged_release_pull() -> None:
    hub = _hub()
    held = record_decide.Record("main abc", RELEASE, (11,), None, ("web",), ("web",), "c" * 40)
    hub.pulls = {}
    assert acceptance_ensure.deferred_of(hub, 11, held, "main").commit == "c" * 40
    assert acceptance_ensure.deferred_of(_hub(), 11, record_decide.Record(VERSION, RELEASE, (11,)), "main").commit == MERGE


def _squashed(**over: Any) -> FakeHub:
    """`strict` の squash で閉じたリリースの PR（マージ済みにならない）。本番ブランチの直近のコミットに正規の squash がある。"""
    hub = _hub()
    hub.pulls[RELEASE] = hub.pulls[RELEASE]._replace(merged=False, state="closed", merge_sha="b" * 40)
    message = f"Land #{RELEASE}\n\nNDF-Landed-PR: {RELEASE}\nNDF-Approved-Head: {'r' * 40}\n"
    hub.responses = {
        ("GET", "/repos/o/r/commits"): [_commit("f" * 40, "後のコミット"), _commit(MERGE, message)],
        ("GET", f"/repos/o/r/git/commits/{MERGE}"): {"message": message, "tree": {"sha": "t" * 40}},
        ("GET", f"/repos/o/r/git/commits/{'r' * 40}"): {"tree": {"sha": "t" * 40}},
        ("GET", f"/repos/o/r/compare/main...{MERGE}"): {"status": "behind"},
        **over,
    }
    return hub


def test_the_commit_of_a_strict_squash_is_the_checked_commit_on_production() -> None:
    assert acceptance_ensure.deferred_of(_squashed(), 11, record_decide.Record(VERSION, RELEASE, (11,)), "main").commit == MERGE


def test_an_unknown_commit_stops_and_asks_for_it(world) -> None:
    hub = _squashed()
    hub.responses[("GET", "/repos/o/r/commits")] = []
    ensure = acceptance_ensure.ensure_of(world.main, hub)
    assert ensure is not None
    with pytest.raises(AcceptanceError) as caught:
        ensure(11, record_decide.Record(VERSION, RELEASE, (11, 12)))
    command = caught.value.command
    assert command is not None and command["ask"] == ["commit"] and "--commit" not in command["argv"]
    assert hub.comments_of == {}
    # 木が違うコミットは正規の squash でないので使わない
    other = _squashed()
    other.responses[("GET", f"/repos/o/r/git/commits/{'r' * 40}")] = {"tree": {"sha": "u" * 40}}
    assert acceptance_ensure.deferred_of(other, 11, record_decide.Record(VERSION, RELEASE, (11,)), "main").commit is None


# --- 足す前に選ぶリリース記録（read_map） ---


# --- 読む側のコマンド（`ndf records`。リリース記録だけがある #11） ---


REQUIREMENTS = "元の Issue: redmine#7\n\n## 受け入れ条件\n\n- [ ] 1 つ目\n"
SHOW = ("requirements", "show", "--issue", "7", "--release", "11", "--version", VERSION)
