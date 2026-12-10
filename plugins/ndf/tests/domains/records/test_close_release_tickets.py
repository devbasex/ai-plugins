"""管理先が Redmine のリポジトリの `ndf records close-release` と `cleanup-stage` のテスト（#5418）。

チケットは偽の Redmine に置く。GitHub の偽物は、同じ番号の Issue を読むか閉じれば落ちる。
"""

from __future__ import annotations

import json
import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fake_redmine import status
from tickets_world import World, joined, without_key

from ndf.adapters import launch_records
from ndf.contracts import result
from ndf.core import issue_body, tracker
from ndf.domains import tickets
from ndf.domains.records import cleanup_stage, close_release, requirements_cmd
from ndf.domains.records import cli as records_cli
from ndf.domains.records import close_decide as cd
from ndf.domains.release import acceptance_record_decide as ard
from ndf.domains.tickets import cli as tickets_cli
from ndf.domains.tickets import read as tickets_read
from ndf.domains.tickets import write as tickets_write

from .test_close_release import NOW, PR, RELEASED_AT, VERSION, _check, _FakeGit, _Hub, _map

PASSED = _check((7, "passed", NOW), (8, "passed", NOW))
DONE, OPEN = 5, 1


class _NoIssueHub(_Hub):
    """Issue の照会と書き込みを受けない GitHub（PR の読み書きだけ）。"""

    def nodes(self, numbers: Any, node: str, fields: str, batch: str = "") -> dict[int, dict]:
        if node == "issue":
            pytest.fail("GitHub の Issue を読んだ")
        self.calls.append(("nodes", fields))
        return {n: {"body": self.prs[n]} if n in self.prs else {} for n in numbers}

    def rest(self, method: str, path: str, payload: Any = None, params: Any = None) -> Any:
        if method != "GET":
            pytest.fail(f"GitHub へ書いた: {method} {path}")
        return super().rest(method, path, payload, params)

    prs: dict[int, str] = {}


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> World:
    w = joined(tmp_path, monkeypatch)
    subprocess.run(["git", "init", "-q", str(w.main)], check=True)
    for n in (7, 8):
        w.fake.add(n, description="報告")
    return w


@pytest.fixture
def run(world: World, monkeypatch: pytest.MonkeyPatch, capsys, last_result) -> Callable[..., dict]:
    for module in (records_cli, close_release):
        monkeypatch.setattr(module, "Git", _FakeGit)
    go_state: dict[str, Any] = {"hub": _NoIssueHub(ard.render_acceptance(_map(), PR), PASSED)}
    monkeypatch.setattr(requirements_cmd, "hub_of", lambda repo: go_state["hub"])

    def go(stage: str = cd.VERIFY) -> dict:
        records_cli.main(["--cwd", str(world.main), "close-release", "--pr", str(PR), "--version", VERSION, "--stage", stage])
        got = last_result(capsys.readouterr().out)
        assert result.errors(got) == []
        return got

    go.state = go_state  # type: ignore[attr-defined]
    go.path = close_release.state_path(world.main, PR, VERSION, None)  # type: ignore[attr-defined]
    return go


def _results(got: dict) -> dict[int, str]:
    return {i["issue"]: i["result"] for i in got["items"]}


def _statuses(world: World, *numbers: int) -> list[int]:
    return [world.fake.issues[n]["status_id"] for n in numbers]


def _status_updates(world: World) -> list[int]:
    """状態を変えた更新のチケット番号を、送った順に並べる。"""
    return [
        int(path.split("/")[2].removesuffix(".json")) for m, path, _, b in world.fake.requests if m == "PUT" and "status_id" in b["issue"]
    ]


def test_closable_tickets_become_done_with_the_reason_note(run, world) -> None:
    got = run()
    assert got["status"] == "ok" and _results(got) == {7: "closed", 8: "closed"} and _statuses(world, 7, 8) == [DONE, DONE]
    notes = [j["notes"] for j in world.fake.issues[7]["journals"]]
    assert len(notes) == 1 and f"https://github.com/o/r/pull/{PR}" in notes[0]
    assert not run.path.exists() and run.state["hub"].count("post") == 0


def test_a_ticket_that_is_not_closable_gets_no_update(run, world) -> None:
    run.state["hub"] = _NoIssueHub(ard.render_acceptance(_map(), PR), _check((7, "passed", NOW), (8, "failed", NOW)))
    assert _results(run()) == {7: "closed", 8: "not_closed"}
    assert _status_updates(world) == [7] and world.fake.issues[8]["journals"] == []


def test_a_ticket_a_person_closed_first_is_left_alone(run, world) -> None:
    world.fake.issues[8].update(status_id=6, closed_on="2026-11-01T00:00:00Z")
    assert _results(run()) == {7: "closed", 8: "already_closed"}
    assert _status_updates(world) == [7] and world.fake.issues[8]["journals"] == []


def test_a_ticket_that_left_the_targets_is_reopened_on_the_rerun(run, world) -> None:
    hub = run.state["hub"]
    real = hub.comments

    def fail_after_closing(number: int) -> Any:
        if _status_updates(world):
            hub.fail.add(("comments", PR))
        return real(number)

    hub.comments = fail_after_closing
    got = run()
    assert got["cause"]["kind"] == "incomplete" and [e.issue for e in close_release.read_closed(run.path)] == [7, 8]
    run.state["hub"] = _NoIssueHub(ard.render_acceptance(_map({7: NOW}), PR), PASSED)
    again = run()
    assert again["status"] == "ok" and _results(again) == {7: "closed", 8: "reopened"} and _statuses(world, 7, 8) == [DONE, 2]
    assert "再検証待ち" in world.fake.issues[8]["journals"][-1]["notes"]


def _lose_the_read_back(world: World, number: int, times: int = 1) -> None:
    """完了の更新は反映し、その後の読み直しを `times` 回 5xx にする。"""
    for _ in range(times):
        world.fake.rules.append(
            (lambda r: r.method == "GET" and r.url.path == f"/issues/{number}.json" and _closed(world, number), status(500))
        )


def _closed(world: World, number: int) -> bool:
    return _statuses(world, number) == [DONE]


def test_a_close_whose_read_back_failed_is_still_this_commands_close(run, world) -> None:
    _lose_the_read_back(world, 7)
    got = run()
    assert got["status"] == "ok" and _results(got) == {7: "closed", 8: "closed"} and _status_updates(world) == [7, 8]


def test_an_unconfirmed_close_is_settled_and_reopened_on_the_rerun(run, world) -> None:
    _lose_the_read_back(world, 7, times=2)
    got = run()
    assert got["cause"]["kind"] == "incomplete"
    assert {e.issue: bool(e.closed_at) for e in close_release.read_closed(run.path)} == {7: False, 8: True}
    run.state["hub"] = _NoIssueHub(ard.render_acceptance(_map({8: NOW}), PR), PASSED)
    again = run()
    assert again["status"] == "ok" and _results(again) == {7: "reopened", 8: "closed"} and _statuses(world, 7, 8) == [2, DONE]


def test_a_ticket_a_person_closed_after_a_refused_close_is_not_taken_over(run, world) -> None:
    def refuse_and_close(request: Any) -> Any:
        world.fake.issues[7].update(status_id=6, closed_on="2026-11-01T00:00:00Z")
        return status(422)(request)

    world.fake.rules.append((lambda r: r.method == "PUT" and r.url.path == "/issues/7.json", refuse_and_close))
    assert _results(run()) == {7: "already_closed", 8: "closed"} and _statuses(world, 7) == [6]


def test_without_a_key_nothing_is_closed_and_no_gh_command_is_shown(run, world, monkeypatch) -> None:
    without_key(monkeypatch)
    monkeypatch.setenv("NDF_RELAY_DIR", str(world.main))  # ndf relay run の会話（受け入れ条件 16）
    got = run()
    assert got["cause"]["kind"] == "precondition" and "REDMINE_API_KEY" in got["summary"] and "gh issue" not in json.dumps(got)
    assert "command claude" in got["summary"]
    assert world.fake.requests == [] and run.state["hub"].count("comments") == 1


def test_an_unreadable_ticket_stops_before_closing(run, world) -> None:
    world.fake.rules.append((lambda r: r.url.path == "/issues/8.json", status(403)))
    got = run()
    assert got["cause"]["kind"] == "precondition" and "何も閉じていない" in got["summary"] and _status_updates(world) == []


# --- 振り返りの注記 ---


def _retro(world: World, number: int, created_on: str, text: str) -> None:
    world.fake._journal(world.fake.issues[number], 7, text)
    world.fake.issues[number]["journals"][-1]["created_on"] = created_on


def _noted(kind: str, *, ident: bool = True) -> str:
    text = "振り返り: https://github.com/o/r/pull/21#issuecomment-1"
    return issue_body.encode_block(issue_body.with_id_line(text, "abc123") if ident else text, kind)


def test_a_retro_note_after_the_release_closes_the_ticket(run, world) -> None:
    _retro(world, 7, "2026-11-11T00:00:00Z", _noted("retro"))
    _retro(world, 8, "2026-11-09T23:59:59Z", _noted("retro"))
    got = run(cd.RETRO)
    assert _results(got) == {7: "closed", 8: "not_closed"} and got["items"][1]["reason"] == cd.NO_RETRO
    assert run.state["hub"].count("comment") == 0


@pytest.mark.parametrize(
    "text", [_noted("origin"), _noted("retro", ident=False), "振り返り: https://github.com/o/r/pull/21#issuecomment-1"]
)
def test_other_notes_are_not_a_retrospective(run, world, text: str) -> None:
    _retro(world, 7, "2026-11-11T00:00:00Z", text)
    assert _results(run(cd.RETRO))[7] == "not_closed"


def test_a_note_written_by_the_tickets_command_counts(world, tmp_path, monkeypatch, capsys, last_result) -> None:
    monkeypatch.setattr(tickets_cli, "open_context", lambda: world.ctx)
    (tmp_path / "retro.md").write_text("直すところ", encoding="utf-8")
    code = tickets_cli.main(["note", "7", "--kind", "retro", "--key", "pr21", "--file", str(tmp_path / "retro.md")])
    assert (code, last_result(capsys.readouterr().out)["status"]) == (0, "ok")
    notes = tickets_read.ticket(world.ctx, 7).notes
    state = close_release._Run(_NoIssueHub(), None, {}, tmp_path / "s", {}, ctx=world.ctx)  # type: ignore[arg-type]
    assert close_release._retro_after(state, "", RELEASED_AT, notes) is True
    assert close_release._retro_after(state, "", None, notes) is False


# --- まとめ用のチケット ---


def _umbrella(run, world: World, line: str = "まとめ: redmine#31 redmine#32") -> None:
    world.fake.issues[7]["description"] = f"{line}\n\n2 件をまとめた"
    for n in (31, 32):
        world.fake.add(n, description="元の報告")


def _sources(got: dict, umbrella: int = 7) -> list[int] | None:
    return next(i.get("numbers") for i in got["items"] if i["issue"] == umbrella)


@pytest.mark.parametrize("line", ["まとめ: redmine#31 redmine#32", "まとめ: #31 #32"])
def test_the_sources_are_listed_to_be_checked_and_stay_open(run, world, line: str) -> None:
    _umbrella(run, world, line)
    got = run()
    assert got["status"] == "ok" and _results(got) == {7: "closed", 8: "closed"} and _sources(got) == [31, 32]
    assert "redmine#31・redmine#32" in got["items"][0]["reason"] and "numbers" not in got["items"][1]
    assert _status_updates(world) == [7, 8] and _statuses(world, 31, 32) == [OPEN, OPEN] and world.fake.issues[31]["journals"] == []
    # もう一度実行しても一覧が残る
    again = run()
    assert again["status"] == "ok" and _results(again)[7] == "already_closed" and _sources(again) == [31, 32]


def test_an_umbrella_created_in_redmine_keeps_its_first_line_and_lists_the_sources(run, world) -> None:
    text = "まとめ: redmine#31 redmine#32\n\n2 件をまとめた\n"
    made = tickets_write.create(world.ctx, {"subject": "まとめ", "description": text}, "umbrella:31-32").number
    assert world.fake.issues[made]["description"].splitlines()[0] == "まとめ: redmine#31 redmine#32"
    record = ard.render_acceptance(_map({made: NOW}), PR)
    run.state["hub"] = _NoIssueHub(record, _check((made, "passed", NOW)))
    got = run()
    assert got["status"] == "ok" and _status_updates(world) == [made] and _sources(got, made) == [31, 32]


def test_the_sources_are_not_listed_while_the_umbrella_is_not_done(run, world) -> None:
    _umbrella(run, world)
    world.fake.rules.append((lambda r: r.method == "PUT" and r.url.path == "/issues/7.json", status(422)))
    got = run()
    assert got["cause"]["kind"] == "incomplete" and _results(got)[7] == "failed" and _sources(got) is None
    assert _statuses(world, 7) == [OPEN]
    # 次の実行で、まとめ用を閉じてから元を挙げる
    again = run()
    assert again["status"] == "ok" and _statuses(world, 7) == [DONE] and _sources(again) == [31, 32]


def test_an_unreadable_source_line_is_left_as_a_gap(run, world) -> None:
    _umbrella(run, world, "まとめ: redmine#31 とその他")
    got = run()
    assert got["cause"]["kind"] == "incomplete" and [g["kind"] for g in got["gaps"]] == ["sources"] and _statuses(world, 31) == [OPEN]


# --- クリーンアップの記録と後始末 ---

FLOW = "## 進行\n\n- [x] 完了判定\n- [ ] クリーンアップ\n"


@pytest.fixture
def cleanup(world: World, monkeypatch: pytest.MonkeyPatch, capsys, last_result) -> Callable[[], dict]:
    for n in (7, 9):
        world.fake.add(n, description="報告\n" + issue_body.encode_block(FLOW))
        tickets_read.ticket(world.ctx, n)
    hub = _NoIssueHub()
    hub.prs = {21: "直した\n\nRefs redmine#7\nRefs redmine#9\nRefs #8\n"}
    monkeypatch.setattr(records_cli, "_hub", lambda root: hub)
    monkeypatch.setattr(records_cli, "_root", lambda args: world.main, raising=False)

    def go() -> dict:
        records_cli.main(["--cwd", str(world.main), "cleanup-stage", "21"])
        got = last_result(capsys.readouterr().out)
        assert result.errors(got) == []
        return got

    go.hub = hub  # type: ignore[attr-defined]
    return go


def _copies(world: World) -> set[int]:
    return {int(p.stem) for p in (world.ctx.state / "copies").rglob("*.json")}


def test_cleanup_stage_records_on_the_tickets_the_pr_refers_to(cleanup, world) -> None:
    got = cleanup()
    assert got["status"] == "ok" and [(i["issue"], i["result"]) for i in got["items"]] == [(7, "recorded"), (9, "recorded")]
    for n in (7, 9):
        assert "- [x] クリーンアップ" in issue_body.split_body(world.fake.issues[n]["description"]).sections
    assert cleanup.hub.count("nodes") == 1 and _copies(world) == set()


def test_a_failed_record_keeps_the_copy_for_the_rerun(cleanup, world) -> None:
    world.fake.rules.append((lambda r: r.method == "PUT" and r.url.path == "/issues/9.json", status(422)))
    got = cleanup()
    assert got["cause"]["kind"] == "incomplete" and [i["result"] for i in got["items"]] == ["recorded", "failed"]
    assert _copies(world) == {9}


def _draft(world: World, ident: str, number: int, phase: tickets_write.Phase) -> None:
    tickets_write.save_draft(world.ctx, ident, {"op": "note", "target": number})
    tickets_write._log_write_row(world.ctx, tickets_write.Job(ident, tickets_write.Op.note, str(number), "", 7), phase, number)


def test_cleanup_deletes_applied_drafts_and_keeps_the_unsent(cleanup, world) -> None:
    applied, unsent, unknown, other = (c * 16 for c in "abcd")
    _draft(world, applied, 7, tickets_write.Phase.applied)
    tickets_write.save_draft(world.ctx, unsent, {"op": "note", "target": 7})
    _draft(world, unknown, 7, tickets_write.Phase.unknown)
    _draft(world, other, 8, tickets_write.Phase.applied)
    cleanup()
    assert set(tickets_write.drafts_of(world.ctx)) == {unsent, unknown, other}
    assert tickets_write.last_row(world.ctx, applied) is not None


def test_cleanup_keeps_a_ticket_with_records_on_hand(world) -> None:
    path = tickets_read.pending_path(world.ctx, 7)
    assert path is not None
    tickets_read.owner_only_dir(world.ctx, "acceptance", path.parent.name)
    launch_records.write_row(path, {"id": "x"})
    for n in (7, 8):
        tickets_read.ticket(world.ctx, n)
    assert cleanup_stage.cleanup_tickets(world.main, [7, 8]) == [] and _copies(world) == {7}


def test_cleanup_warns_and_goes_on_when_the_copy_stays(world, monkeypatch) -> None:
    def refuse(*a: Any) -> None:
        raise PermissionError("拒まれた")

    monkeypatch.setattr(tickets_read, "prune_copies", refuse)
    (warning,) = cleanup_stage.cleanup_tickets(world.main, [7])
    assert str(world.ctx.state) in warning


def test_cleanup_with_a_broken_setting_fails_each_ticket(cleanup, world) -> None:
    (world.main / ".ndf" / "project.json").write_text(json.dumps({"issues": {"primary": "redmine"}}), encoding="utf-8")
    broken = tracker.ConfigError("project が無い")

    def refuse(main: Path) -> Any:
        raise broken

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(tickets, "context_of", refuse)
        got = cleanup()
    assert got["cause"]["kind"] == "incomplete" and [i["result"] for i in got["items"]] == ["failed", "failed"]
    assert _copies(world) == {7, 9}


def test_cleanup_reports_an_edit_it_overwrote(cleanup, monkeypatch) -> None:
    real = cleanup_stage.issue_body.rewrite

    def overwrote(*a: Any, **k: Any) -> Any:
        return real(*a, **k)._replace(overwritten=(tracker.Overwrite(3, 8, "2026-12-09T00:00:00Z"),))

    monkeypatch.setattr(cleanup_stage.issue_body, "rewrite", overwrote)
    got = cleanup()
    assert [o["issue"] for o in got["outputs"]["overwritten"]] == [7, 9] and len(got["warnings"]) == 2
