"""退避した文書の完全な削除（`ndf records issues cleanup --purge`。#5300 の決定 5「完全な削除」）。"""

from __future__ import annotations

import errno
import fcntl
import hashlib
import os
from pathlib import Path
from typing import Any

import pytest
from issues_sandbox import OTHER_BLOB, SPEC, Sandbox, sandbox, valid  # noqa: F401

from ndf.domains.records import issues_cleanup, issues_purge, issues_quarantine
from ndf.progress import model, store

pytestmark = pytest.mark.skipif(not hasattr(fcntl, "F_SETLEASE"), reason="書き込みのリースを使えない OS では消さない")


def _quarantined(box: Sandbox, rel: str | None = None, **kw: Any) -> str:
    """承認して退避した一覧の識別子。"""
    list_id = box.approved(rel or box.memo(), **kw)
    got = issues_cleanup.cleanup_list(list_id, st=box.st, main_dir=box.root, hub=box.hub_of)
    assert got["items"][0]["category"] == "quarantined", got
    box.hub.calls = 0
    return list_id


def _purge(box: Sandbox, machine: str | None = None, **kw: Any) -> dict[str, Any]:
    return valid(issues_purge.purge(box.st, box.root, box.hub_of, machine, **kw))


def _categories(got: dict[str, Any]) -> list[str]:
    return [i["category"] for i in got["items"]]


def _purged_events(box: Sandbox) -> list[dict[str, Any]]:
    mid = model.repo_machine_id("https://github.com/o/r.git")
    with store.transaction(box.st) as conn:
        return [e.draft.payload for e in store.read_events(conn, mid) if e.draft.kind == "issues_purged" and e.draft.payload]


def _kinds(box: Sandbox) -> list[str]:
    return [e["kind"] for e in box.journal()]


def test_purge_deletes_nothing_before_the_sprint_is_completed_or_cancelled(sandbox: Sandbox) -> None:  # noqa: F811
    list_id = _quarantined(sandbox)
    got = _purge(sandbox, sandbox.sprint)
    assert (got["status"], got["cause"]["kind"]) == ("stopped", "precondition")
    assert _categories(_purge(sandbox)) == []  # --due も契機に達していない一覧に触れない
    assert sandbox.quarantined(list_id).is_file() and sandbox.hub.calls == 0


def test_purge_deletes_the_verified_file_records_it_and_removes_the_finished_list(sandbox: Sandbox) -> None:  # noqa: F811
    rel = sandbox.memo()
    list_id = _quarantined(sandbox, rel)
    sandbox.end()
    got = _purge(sandbox, sandbox.sprint)
    assert got["status"] == "ok" and _categories(got) == ["purged"]
    assert not sandbox.record_dir(list_id).exists() and not sandbox.list_file(list_id).exists()
    assert _kinds(sandbox) == ["planned", "done"]
    done = sandbox.journal()[-1]
    assert (done["id"], done["path"], done["machine_id"], done["destination"]) == (f"{list_id}:0", rel, sandbox.sprint, SPEC)
    assert done["sha256"] == hashlib.sha256(b"memo\n").hexdigest() and done["approval_seq"] > 0
    [event] = _purged_events(sandbox)
    assert (event["list_id"], event["records"]) == (list_id, {"done": [f"{list_id}:0"]})
    assert rel not in str(event) and (sandbox.root / ".ndf/var/issues-purged.jsonl").stat().st_mode & 0o777 == 0o600
    assert _categories(_purge(sandbox, sandbox.sprint)) == [] and len(_purged_events(sandbox)) == 1


def test_purge_removes_lists_that_never_moved_a_file_without_reading_github(sandbox: Sandbox) -> None:  # noqa: F811
    refused = sandbox.propose(sandbox.memo())
    sandbox.answer(refused, "refused")
    unanswered = sandbox.propose(sandbox.memo("issues/8/memo.md"))
    migration = sandbox.propose(operation="migrate") if sandbox.memo("issues/issue-9-memo.md") else {}
    sandbox.end()
    sandbox.hub.calls = 0
    got = _purge(sandbox, sandbox.sprint)
    assert got["status"] == "ok" and got["items"] == [] and sandbox.hub.calls == 0 and sandbox.journal() == []
    for listed in (refused, unanswered, migration):
        assert not sandbox.list_file(listed["metrics"]["list"]).exists()
    assert (sandbox.root / "issues/7/memo.md").is_file()


def test_purge_touches_only_the_given_sprint(sandbox: Sandbox) -> None:  # noqa: F811
    mine = _quarantined(sandbox)
    other_sprint = sandbox.new_sprint("s2")
    other = _quarantined(sandbox, sandbox.memo("issues/8/memo.md"), sprint=other_sprint)
    sandbox.end()
    sandbox.end(other_sprint)
    _purge(sandbox, sandbox.sprint)
    assert not sandbox.list_file(mine).exists() and sandbox.quarantined(other).is_file()


def test_purge_reads_github_once_for_all_lists_of_the_repository(sandbox: Sandbox) -> None:  # noqa: F811
    _quarantined(sandbox)
    _quarantined(sandbox, sandbox.memo("issues/8/memo.md"))
    sandbox.end()
    assert _categories(_purge(sandbox, sandbox.sprint)) == ["purged", "purged"]
    assert sandbox.hub.calls == 1


def _edited(path: Path) -> list[int]:
    path.write_text("edited\n", encoding="utf-8")
    return []


def _opened(path: Path) -> list[int]:
    return [os.open(path, os.O_RDONLY)]


def _hardlinked(path: Path) -> list[int]:
    os.link(path, path.parent.parent / "other-name")
    return []


@pytest.mark.parametrize("arrange", [_edited, _opened, _hardlinked])
def test_purge_preserves_a_file_that_changed_is_open_or_has_another_link(sandbox: Sandbox, arrange: Any) -> None:  # noqa: F811
    list_id = _quarantined(sandbox)
    path = sandbox.quarantined(list_id)
    held = arrange(path)
    sandbox.end()
    got = _purge(sandbox, sandbox.sprint)
    for fd in held:
        os.close(fd)
    assert got["status"] == "ok" and _categories(got) == ["preserved"]
    assert path.is_file() and sandbox.list_file(list_id).exists() and "done" not in _kinds(sandbox)
    assert str(path) in got["items"][0]["restore"]
    assert _categories(_purge(sandbox, sandbox.sprint)) == ["preserved"]  # 以後も消さない


def _hook_planned(monkeypatch: pytest.MonkeyPatch, act: Any) -> None:
    """「消す予定」を記録した直後（消す直前の確かめの前）に `act` を打つ。"""
    real = issues_quarantine.append_journal

    def hooked(main: Path, entry: dict[str, Any]) -> None:
        real(main, entry)
        if entry["kind"] == "planned":
            act(main)

    monkeypatch.setattr(issues_quarantine, "append_journal", hooked)


def test_purge_does_not_delete_a_file_swapped_just_before_the_unlink(sandbox: Sandbox, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    list_id = _quarantined(sandbox)
    folder = sandbox.quarantined(list_id).parent

    def swap(_main: Path) -> None:
        [name] = [p for p in folder.iterdir() if p.name.startswith(".purge-")]
        name.rename(folder.parent / "moved-away")
        name.write_text("another\n", encoding="utf-8")

    _hook_planned(monkeypatch, swap)
    sandbox.end()
    got = _purge(sandbox, sandbox.sprint)
    assert _categories(got) == ["preserved"]
    assert sandbox.quarantined(list_id).read_text(encoding="utf-8") == "another\n"


def test_purge_survives_a_lease_break_and_keeps_the_file(sandbox: Sandbox, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    list_id = _quarantined(sandbox)
    folder = sandbox.quarantined(list_id).parent

    def reader(_main: Path) -> None:
        [name] = [p for p in folder.iterdir() if p.name.startswith(".purge-")]
        with pytest.raises(BlockingIOError):
            os.open(name, os.O_RDONLY | os.O_NONBLOCK)

    _hook_planned(monkeypatch, reader)
    sandbox.end()
    got = _purge(sandbox, sandbox.sprint)
    assert got["status"] == "ok" and _categories(got) == ["quarantined"]
    assert sandbox.quarantined(list_id).is_file() and sandbox.record(list_id)[0]["state"] == "verified"
    monkeypatch.undo()
    assert _categories(_purge(sandbox, sandbox.sprint)) == ["purged"]
    assert _kinds(sandbox) == ["planned", "done"]  # もう一度実行しても「消す予定」は 1 つ


@pytest.mark.parametrize(
    "arrange",
    [
        lambda hub: hub.states.update({7: "OPEN"}),
        lambda hub: (hub.tip.pop(SPEC), hub.history.clear()),
        lambda hub: (hub.tip.update({SPEC: OTHER_BLOB}), hub.history.clear()),
    ],
)
def test_purge_holds_a_row_whose_condition_broke_after_the_move(sandbox: Sandbox, arrange: Any) -> None:  # noqa: F811
    list_id = _quarantined(sandbox)
    arrange(sandbox.hub)
    sandbox.end()
    got = _purge(sandbox, sandbox.sprint)
    assert got["status"] == "ok" and _categories(got) == ["held"]
    assert sandbox.quarantined(list_id).is_file() and sandbox.list_file(list_id).exists()
    assert issues_purge.due_lists(sandbox.st, sandbox.root) == []  # 保留だけの一覧は背景の起動の対象にしない


def test_purge_deletes_when_the_confirmed_version_stays_in_the_history(sandbox: Sandbox) -> None:  # noqa: F811
    _quarantined(sandbox)
    sandbox.hub.tip[SPEC] = OTHER_BLOB
    sandbox.end()
    assert _categories(_purge(sandbox, sandbox.sprint)) == ["purged"]


def test_purge_holds_a_row_whose_issue_body_changed(sandbox: Sandbox) -> None:  # noqa: F811
    sandbox.hub.bodies[3] = "本文\n"
    digest = hashlib.sha256("本文\n".encode()).hexdigest()
    _quarantined(sandbox, dest="https://github.com/o/r/issues/3", version=f"body-sha256:{digest}")
    sandbox.hub.bodies[3] = "書き換えた\n"
    sandbox.end()
    assert _categories(_purge(sandbox, sandbox.sprint)) == ["held"]


def test_purge_ignores_issue_state_for_a_file_without_an_issue_number(sandbox: Sandbox) -> None:  # noqa: F811
    rel = sandbox.memo("issues/ai-dev-guideline/memo.md")
    _quarantined(sandbox, rel)
    sandbox.hub.asked.clear()
    sandbox.end()
    assert _categories(_purge(sandbox, sandbox.sprint)) == ["purged"]
    assert not [s for s in sandbox.hub.asked if s.startswith("issue(")]


def test_purge_keeps_an_unreadable_row_and_a_later_sprint_end_checks_it_again(sandbox: Sandbox) -> None:  # noqa: F811
    list_id = _quarantined(sandbox)
    sandbox.end()
    sandbox.hub.failing = True
    got = _purge(sandbox, sandbox.sprint)
    assert got["status"] == "ok" and _categories(got) == ["quarantined"] and got["items"][0]["reason"] == "unreadable"
    assert sandbox.quarantined(list_id).is_file() and issues_purge.due_lists(sandbox.st, sandbox.root) == []
    sandbox.hub.failing = False
    later = sandbox.new_sprint("s2")
    sandbox.end(later)
    assert _categories(_purge(sandbox, later)) == []  # 指定したスプリントの再実行は、ほかのスプリントに触れない
    assert _categories(_purge(sandbox, later, include_retries=True)) == ["purged"]
    assert not sandbox.list_file(list_id).exists()


def test_purge_does_not_delete_a_row_refused_after_the_approval(sandbox: Sandbox) -> None:  # noqa: F811
    rel = sandbox.memo()
    got = sandbox.propose(rel)
    sandbox.answer(got)
    list_id = got["metrics"]["list"]
    issues_cleanup.cleanup_list(list_id, st=sandbox.st, main_dir=sandbox.root, hub=sandbox.hub_of)
    sandbox.answer(got, "refused", answer_id="q1")
    sandbox.end()
    assert issues_purge.due_lists(sandbox.st, sandbox.root) == []
    _purge(sandbox, sandbox.sprint)
    assert sandbox.quarantined(list_id).is_file() and sandbox.list_file(list_id).exists()


def _stop_at(monkeypatch: pytest.MonkeyPatch, point: str) -> None:
    """削除の途中の 1 点で 1 回だけ止める。"""
    stopped: list[bool] = []

    def once(real: Any, when: Any) -> Any:
        def wrapper(*args: Any, **kw: Any) -> Any:
            if not stopped and when(args, kw):
                stopped.append(True)
                raise OSError(errno.EIO, "stop")
            return real(*args, **kw)

        return wrapper

    journal = issues_quarantine.append_journal
    if point == "planned":
        monkeypatch.setattr(issues_quarantine, "append_journal", once(journal, lambda a, k: a[1]["kind"] == "planned"))
    elif point == "done":
        monkeypatch.setattr(issues_quarantine, "append_journal", once(journal, lambda a, k: a[1]["kind"] == "done"))
    elif point == "purged":
        save = issues_quarantine.save_record
        monkeypatch.setattr(issues_quarantine, "save_record", once(save, lambda a, k: any(r.state == "purged" for r in a[2].values())))
    elif point == "event":
        monkeypatch.setattr(issues_purge, "_record_purged", once(issues_purge._record_purged, lambda a, k: True))
    else:
        monkeypatch.setattr(issues_purge, "_dispose", once(issues_purge._dispose, lambda a, k: True))


@pytest.mark.parametrize(
    ("point", "kinds", "category"),
    [
        ("planned", ["planned", "done"], "purged"),
        ("done", ["planned", "unconfirmed"], "missing"),
        ("purged", ["planned", "done"], "purged"),
        ("event", ["planned", "done"], "purged"),
        ("dispose", ["planned", "done"], "purged"),
    ],
)
def test_purge_run_again_after_a_stop_does_not_duplicate_records(
    sandbox: Sandbox,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    point: str,
    kinds: list[str],
    category: str,
) -> None:
    list_id = _quarantined(sandbox)
    sandbox.end()
    _stop_at(monkeypatch, point)
    first = _purge(sandbox, sandbox.sprint)
    assert (first["status"], first["cause"]["kind"]) == ("stopped", "interrupted")
    assert first["next"]["argv"] == ["ndf", "records", "issues", "cleanup", "--purge", "--machine", sandbox.sprint]
    assert issues_purge.due_lists(sandbox.st, sandbox.root) == [sandbox.sprint]
    got = _purge(sandbox, sandbox.sprint)
    assert got["status"] == "ok" and _categories(got) in ([category], [])
    assert _kinds(sandbox) == kinds
    [event] = _purged_events(sandbox)
    assert event["records"] == {kinds[-1]: [f"{list_id}:0"]}
    assert not sandbox.list_file(list_id).exists() and not sandbox.record_dir(list_id).exists()


def test_purge_in_the_background_leaves_a_report_of_the_kept_rows(sandbox: Sandbox) -> None:  # noqa: F811
    rel = sandbox.memo()
    list_id = _quarantined(sandbox, rel)
    sandbox.hub.states[7] = "OPEN"
    sandbox.end()
    assert issues_purge.due_lists(sandbox.st, sandbox.root) == [sandbox.sprint]
    _purge(sandbox, report_file=True)
    [report] = sandbox.reports()
    [item] = report["items"]
    assert (item["category"], item["path"], item["target"]) == ("held", rel, str(sandbox.quarantined(list_id)))
    assert sandbox.record(list_id)[0]["unnotified"] is False


def test_purge_rebuilds_the_report_when_stopped_before_writing_it(sandbox: Sandbox, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    list_id = _quarantined(sandbox)
    sandbox.hub.states[7] = "OPEN"
    sandbox.end()

    def stop(*_a: Any) -> None:
        raise OSError(errno.EIO, "stop")

    monkeypatch.setattr(issues_quarantine, "write_purge_report", stop)
    assert _purge(sandbox, report_file=True)["status"] == "stopped"
    assert sandbox.record(list_id)[0]["unnotified"] is True and sandbox.reports() == []
    monkeypatch.undo()
    assert issues_purge.due_lists(sandbox.st, sandbox.root) == [sandbox.sprint]
    _purge(sandbox, report_file=True)
    assert [i["category"] for r in sandbox.reports() for i in r["items"]] == ["held"]
    assert issues_purge.due_lists(sandbox.st, sandbox.root) == []


def test_purge_writes_the_stop_and_the_retry_command_into_the_report(sandbox: Sandbox, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    _quarantined(sandbox)
    sandbox.end()
    _stop_at(monkeypatch, "planned")
    _purge(sandbox, report_file=True)
    [report] = sandbox.reports()
    assert (report["status"], report["cause"]["kind"], report["machine_id"]) == ("stopped", "interrupted", sandbox.sprint)
    assert report["retry"] == f"ndf records issues cleanup --purge --machine {sandbox.sprint}"


def test_purge_uses_the_inherited_lock_descriptor_only_for_the_list_lock(sandbox: Sandbox, tmp_path: Path) -> None:  # noqa: F811
    _quarantined(sandbox)
    sandbox.end()
    other = os.open(tmp_path / "other", os.O_CREAT | os.O_RDWR, 0o600)
    got = _purge(sandbox, lock_fd=other)
    os.close(other)
    assert (got["status"], got["cause"]["kind"]) == ("stopped", "precondition")
    held = os.open(sandbox.root / ".ndf/var/issues-lists/lock", os.O_RDWR)
    fcntl.flock(held, fcntl.LOCK_EX)
    assert _categories(_purge(sandbox, lock_fd=held)) == ["purged"]
    with pytest.raises(OSError):
        os.fstat(held)  # 終えるときに閉じる
