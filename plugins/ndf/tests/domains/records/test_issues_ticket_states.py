"""管理先が Redmine のリポジトリで、`issues/` の文書の片付けが Issue の開閉をチケットから読むこと（#5418）。

同じ番号の GitHub の Issue は無関係な Issue なので、読めば落とす。チケットは偽の Redmine に置く。
"""

from __future__ import annotations

import ast
import fcntl
import json
from pathlib import Path
from typing import Any

import git_sandbox
import pytest
import tickets_world
from fake_redmine import status
from issues_sandbox import Sandbox, sandbox  # noqa: F401
from tickets_world import World, without_key

from ndf.contracts import result
from ndf.domains.records import issues_cleanup, issues_cmd, issues_conditions, issues_entry, issues_purge, issues_quarantine

from .test_issues_cmd import FakeHub, _repo, _rows, _write

_LEASE = pytest.mark.skipif(not hasattr(fcntl, "F_SETLEASE"), reason="書き込みのリースを使えない OS では消さない")
OPEN, DONE = 1, 5


def _join(main: Path, root: Path, monkeypatch: pytest.MonkeyPatch) -> World:
    """`main` のリポジトリの管理先を Redmine にし、偽物につなぐ。"""
    w = tickets_world.joined(root / "redmine", monkeypatch)
    w.main = main
    tickets_world.project(main)
    return w


def _lists_read(w: World) -> list[str]:
    """開閉を読む一覧の照会で渡した番号。"""
    return [q["issue_id"][0] for m, path, q, _ in w.fake.requests if (m, path) == ("GET", "/issues.json")]


# --- check ---


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    git_sandbox.isolate_git(tmp_path, monkeypatch)
    return _repo(tmp_path)


@pytest.fixture
def world(repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> World:
    return _join(repo, tmp_path, monkeypatch)


def _no_github(root: Path) -> Any:
    pytest.fail(f"GitHub を読もうとした: {root}")


def _check(roots: list[Path], hub: Any = _no_github) -> dict[str, Any]:
    got = issues_cmd.check(roots, hub)
    assert result.errors(got, result.code_for(got)) == []
    return got


def test_check_reads_the_tickets_and_not_the_issues_of_github(repo, world) -> None:
    for n, state in ((7, DONE), (8, OPEN)):
        world.fake.add(n, status=state)
        _write(repo, f"issues/{n}/requirements.md")
    got = _check([repo])
    assert [r["path"] for r in _rows(got, "stale_docs")] == ["issues/7"] and got["cause"]["kind"] == "check_failed"
    assert _lists_read(world) == ["7,8"] and world.fake.count("GET", r"/issues/\d+\.json") == 0


def test_check_decides_the_tracker_of_a_worktree_by_its_main_directory(repo, world, tmp_path) -> None:
    world.fake.add(7, status=DONE)
    world.fake.add(9, status=OPEN)
    wt = tmp_path / "wt"
    git_sandbox.sh(repo, "worktree", "add", "-q", "-b", "work", str(wt))
    assert not (wt / ".ndf" / "project.json").exists()
    _write(repo, "issues/7/requirements.md")
    _write(wt, "issues/9/requirements.md")
    got = _check([repo, wt])
    assert [r["path"] for r in _rows(got, "stale_docs")] == ["issues/7"] and _rows(got, "unreadable") == []
    assert _lists_read(world) == ["7,9"]


@pytest.mark.parametrize("redmine_first", [True, False])
def test_check_does_not_mix_the_trackers_of_two_repositories(repo, world, tmp_path, redmine_first: bool) -> None:
    other = _repo(tmp_path, "other")
    for root in (repo, other):
        _write(root, "issues/7/requirements.md")
        _write(root, "issues/8/requirements.md")
    world.fake.add(7, status=DONE)
    world.fake.add(8, status=OPEN)
    hub = FakeHub("o/other", {7: "OPEN", 8: "CLOSED"})
    roots = [repo, other] if redmine_first else [other, repo]
    got = _check(roots, lambda root: hub if root == other else _no_github(root))
    assert {(r["root"], r["path"]) for r in _rows(got, "stale_docs")} == {(str(repo), "issues/7"), (str(other), "issues/8")}
    assert hub.calls == [[7, 8]] and _lists_read(world) == ["7,8"]


def test_check_without_a_key_says_redmine_and_how_to_give_the_key(repo, world, monkeypatch) -> None:
    without_key(monkeypatch)
    _write(repo, "issues/7/requirements.md")
    got = _check([repo])
    assert got["status"] == "stopped" and "Redmine から読めなかった" in got["summary"] and "REDMINE_API_KEY" in got["summary"]
    assert "GitHub から" not in got["summary"] and [r["path"] for r in _rows(got, "unreadable")] == ["issues/7"]
    assert world.fake.requests == []


def test_a_broken_setting_leaves_every_number_unread(repo, monkeypatch) -> None:
    (repo / ".ndf").mkdir()
    (repo / ".ndf" / "project.json").write_text(json.dumps({"issues": {"primary": "redmine"}}), encoding="utf-8")
    states = issues_conditions.states_of(repo)
    assert states is not None
    got = states([7])
    assert got.closed == {} and got.unread == {7} and got.reason


def test_states_of_is_none_for_other_trackers(repo) -> None:
    assert issues_conditions.states_of(repo) is None


# --- 完全な削除の前の確かめと、エントリポイント ---


@pytest.fixture
def box(sandbox: Sandbox, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Sandbox:  # noqa: F811
    """管理先が Redmine の作業場所。チケット #7 は閉じていて、同じ番号の GitHub の Issue は開いている。背景の起動は落とす。"""
    sandbox.world = _join(sandbox.root, tmp_path, monkeypatch)  # type: ignore[attr-defined]
    sandbox.world.fake.add(7, status=DONE)  # type: ignore[attr-defined]
    sandbox.hub.states[7] = "OPEN"
    monkeypatch.setattr(issues_entry, "hub_of", sandbox.hub_of)
    monkeypatch.setattr(issues_entry, "spawn_purge", lambda *_a: pytest.fail("背景の削除を起動した"))
    return sandbox


def _quarantined(box: Sandbox) -> str:
    list_id = box.approved(box.memo("issues/7/memo.md"))
    got = issues_cleanup.cleanup_list(list_id, st=box.st, main_dir=box.root, hub=box.hub_of)
    assert got["items"][0]["category"] == "quarantined", got
    _forget(box)
    return list_id


def _forget(box: Sandbox) -> None:
    box.hub.calls, box.hub.asked = 0, []
    box.world.fake.requests.clear()  # type: ignore[attr-defined]


def _with_retries(box: Sandbox) -> str:
    return f"cleanup --purge --machine {box.sprint} --with-retries"


def test_cleanup_keeps_the_document_of_an_open_ticket(box) -> None:
    box.world.fake.issues[7]["status_id"] = OPEN
    box.hub.states[7] = "CLOSED"
    list_id = box.approved(box.memo("issues/7/memo.md"))
    got = issues_cleanup.cleanup_list(list_id, st=box.st, main_dir=box.root, hub=box.hub_of)
    assert got["items"][0]["category"] != "quarantined" and (box.root / "issues/7/memo.md").is_file()
    assert not any("issue(number" in sel for sel in box.hub.asked)


@_LEASE
def test_the_next_entry_deletes_in_the_same_process(box) -> None:
    list_id = _quarantined(box)
    box.end()
    warnings: list[str] = []
    assert issues_entry.drive_entry(box.st, box.root, warnings) is False
    assert not box.quarantined(list_id).exists() and warnings == []
    # 開閉は Redmine を 1 回、移した先は GitHub を 1 回だけ読む
    assert _lists_read(box.world) == ["7"] and box.hub.calls == 1 and not any("issue(number" in sel for sel in box.hub.asked)


@_LEASE
def test_an_unreadable_ticket_keeps_the_document_and_shows_how_to_go_on(box) -> None:
    list_id = _quarantined(box)
    box.end()
    box.world.fake.rules.append((lambda r: r.url.path == "/issues.json", status(403)))
    warnings: list[str] = []
    issues_entry.drive_entry(box.st, box.root, warnings)
    assert box.quarantined(list_id).is_file() and box.record(list_id)[0]["reason"] == issues_conditions.UNREADABLE
    [line] = [w for w in warnings if "issues/7/memo.md" in w]
    assert "403" in line and any(_with_retries(box) in w for w in warnings)
    # 確かめられなかった行だけなら、次のエントリポイントは何も読まない
    _forget(box)
    again: list[str] = []
    issues_entry.drive_entry(box.st, box.root, again)
    assert box.world.fake.requests == [] and box.hub.calls == 0 and again == []
    # 載せたコマンドと同じ対象の削除なら、読めた時点で消す
    got = issues_purge.purge(box.st, box.root, box.hub_of, box.sprint, include_retries=True)
    assert got["status"] == "ok" and not box.quarantined(list_id).exists()


@_LEASE
def test_a_reopened_ticket_is_held(box) -> None:
    list_id = _quarantined(box)
    box.world.fake.issues[7]["status_id"] = OPEN
    box.end()
    issues_entry.drive_entry(box.st, box.root, [])
    assert box.quarantined(list_id).is_file() and box.record(list_id)[0]["reason"] == issues_conditions.ISSUE_OPEN


@_LEASE
def test_a_process_without_a_key_leaves_the_command(box, monkeypatch) -> None:
    list_id = _quarantined(box)
    without_key(monkeypatch)
    monkeypatch.setenv("NDF_RELAY_DIR", str(box.root))  # ndf relay run の会話（受け入れ条件 16）
    box.end()
    warnings: list[str] = []
    assert issues_entry.drive_entry(box.st, box.root, warnings) is False and warnings == []
    out = issues_entry.with_purge({"status": "ok"}, box.st, box.root, box.sprint, warnings)
    assert out["next"]["argv"][-4:] == ["--purge", "--machine", box.sprint, "--with-retries"]
    assert len(warnings) == 1 and _with_retries(box) in warnings[0] and "REDMINE_API_KEY" in warnings[0]
    assert "command claude" in warnings[0]
    assert box.quarantined(list_id).is_file() and box.world.fake.requests == [] and box.hub.calls == 0


def test_a_process_without_a_key_and_without_lists_adds_nothing(box, monkeypatch) -> None:
    without_key(monkeypatch)
    warnings: list[str] = []
    assert issues_entry.with_purge({"status": "ok"}, box.st, box.root, box.sprint, warnings) == {"status": "ok"} and warnings == []


@_LEASE
def test_the_end_of_a_sprint_with_a_key_deletes_in_the_same_process(box) -> None:
    list_id = _quarantined(box)
    out = box.end(purge=True)
    assert out["status"] == "ok" and "next" not in out and not box.quarantined(list_id).exists()


def test_report_warnings_puts_the_reason_after_the_row() -> None:
    row = {"category": "quarantined", "path": "issues/7/memo.md", "target": "/q/memo.md", "reason": issues_conditions.UNREADABLE}
    (plain,) = issues_quarantine.report_warnings({"items": [row]})
    (line,) = issues_quarantine.report_warnings({"items": [{**row, "detail": "キーが無い"}]})
    assert line == f"{plain}。キーが無い"


@pytest.mark.parametrize("module", [issues_cleanup, issues_purge, issues_conditions])
def test_the_lower_modules_do_not_import_the_command(module: Any) -> None:
    tree = ast.parse(Path(module.__file__).read_text(encoding="utf-8"))
    names = {a.name for node in ast.walk(tree) if isinstance(node, ast.Import | ast.ImportFrom) for a in node.names}
    assert "issues_cmd" not in names
