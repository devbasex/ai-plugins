"""退避した文書の完全な削除（`ndf records issues cleanup --purge`。#5300 の決定 5「完全な削除」）。"""

from __future__ import annotations

import errno
import fcntl
import hashlib
import json
import os
import shlex
from pathlib import Path
from typing import Any

import pytest
from issues_sandbox import OTHER_BLOB, SPEC, Sandbox, sandbox, valid  # noqa: F401

from ndf.contracts import worker_paths
from ndf.domains.records import issues_ask, issues_cleanup, issues_purge, issues_quarantine
from ndf.progress import model, store

_ORDER = issues_cleanup.RestoreOrder("利用者", "chat")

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
    assert got["items"][0]["target"] == str(path) and f"restore --list {list_id} --row 0" in got["items"][0]["restore"]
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


@pytest.mark.parametrize("before", [True, False])
def test_purge_deletes_only_the_checked_file_when_the_recorded_name_is_swapped_at_the_last_step(
    sandbox: Sandbox,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    before: bool,
) -> None:
    """消す直前の最後の名前の変更の前後で、記録に残る削除用の名前へ別の文書を置いても、その文書は消えない。"""
    list_id = _quarantined(sandbox)
    folder = sandbox.quarantined(list_id).parent
    real = issues_purge.rename_noreplace

    def hooked(src: Any, name: str, dst: Any, new: str) -> None:
        last = new.startswith(".unlink-")
        if last and before:
            (folder / name).rename(folder.parent / "moved-away")
            (folder / name).write_text("another\n", encoding="utf-8")
        real(src, name, dst, new)
        if last and not before:
            (folder / name).write_text("another\n", encoding="utf-8")

    monkeypatch.setattr(issues_purge, "rename_noreplace", hooked)
    sandbox.end()
    got = _purge(sandbox, sandbox.sprint)
    if before:
        assert _categories(got) == ["preserved"] and "done" not in _kinds(sandbox)
        assert sandbox.quarantined(list_id).read_text(encoding="utf-8") == "another\n"
        assert (folder.parent / "moved-away").read_text(encoding="utf-8") == "memo\n"
    else:
        assert _categories(got) == ["purged"] and _kinds(sandbox) == ["planned", "done"]
        [kept] = [p for p in folder.iterdir() if p.name.startswith(".purge-")]
        assert kept.read_text(encoding="utf-8") == "another\n" and sandbox.list_file(list_id).exists()
    assert not [p for p in folder.iterdir() if p.name.startswith(".unlink-")]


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


@pytest.mark.parametrize("stopped_while_purging", [False, True])
def test_purge_holds_a_row_refused_in_another_list_after_the_approval(
    sandbox: Sandbox,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    stopped_while_purging: bool,
) -> None:
    """退避の後に、同じパス・同じ中身の文書を別の一覧で拒否したら、最初の一覧の承認では消さない（「削除中」の行も）。"""
    rel = sandbox.memo()
    list_id = _quarantined(sandbox, rel)
    sandbox.end()
    if stopped_while_purging:
        with monkeypatch.context() as m:
            _stop_at(m, "planned")
            assert _purge(sandbox, sandbox.sprint)["status"] == "stopped"
        assert sandbox.record(list_id)[0]["state"] == "purging"
    # 拒否は終わったスプリントには書けないので、同じ作業場所の次のスプリントの一覧で拒否する
    later = sandbox.new_sprint("s2")
    sandbox.memo(rel)
    sandbox.answer(sandbox.propose(rel, sprint=later), "refused")
    got = _purge(sandbox, sandbox.sprint)
    assert [(i["category"], i.get("reason")) for i in got["items"]] == [("held", "refused")]
    assert sandbox.quarantined(list_id).read_text(encoding="utf-8") == "memo\n"
    assert "done" not in _kinds(sandbox) and sandbox.list_file(list_id).exists()


@pytest.mark.parametrize(
    "tamper",
    [
        {"state": "purging", "purge_name": "../../../victim.md"},
        {"path": "victim.md"},
        {"sha256": "0" * 64},
        {"index": 3},
        {"root": "/elsewhere"},
    ],
)
def test_purge_does_not_use_a_record_that_disagrees_with_the_approved_list(sandbox: Sandbox, tamper: dict[str, Any]) -> None:  # noqa: F811
    list_id = _quarantined(sandbox)
    record = sandbox.record_dir(list_id) / "record.json"
    data = json.loads(record.read_text(encoding="utf-8"))
    data["rows"][0].update(tamper)
    record.write_text(json.dumps(data), encoding="utf-8")
    victim = sandbox.root / ".ndf" / "victim.md"
    victim.write_text("keep\n", encoding="utf-8")
    sandbox.end()
    got = _purge(sandbox, sandbox.sprint)
    assert got["status"] == "ok" and got["items"] == [] and sandbox.journal() == []
    assert victim.is_file() and sandbox.quarantined(list_id).is_file() and sandbox.list_file(list_id).exists()


def test_purge_does_not_read_a_record_through_a_link(sandbox: Sandbox, tmp_path: Path) -> None:  # noqa: F811
    list_id = _quarantined(sandbox)
    record = sandbox.record_dir(list_id) / "record.json"
    elsewhere = tmp_path / "record.json"
    record.rename(elsewhere)
    record.symlink_to(elsewhere)
    sandbox.end()
    assert _purge(sandbox, sandbox.sprint)["items"] == []
    assert sandbox.quarantined(list_id).is_file() and sandbox.journal() == []


def test_purge_keeps_a_list_whose_folder_holds_a_name_ndf_did_not_make(sandbox: Sandbox) -> None:  # noqa: F811
    list_id = _quarantined(sandbox)
    kept = sandbox.record_dir(list_id) / "saved-by-me.md"
    kept.write_text("mine\n", encoding="utf-8")
    sandbox.end()
    got = _purge(sandbox, sandbox.sprint)
    assert _categories(got) == ["purged", "preserved"]
    assert (got["items"][1]["target"], got["items"][1]["reason"]) == (str(kept), "unknown_entry")
    assert kept.read_text(encoding="utf-8") == "mine\n" and sandbox.list_file(list_id).exists()


def test_purge_reports_a_file_moved_just_before_the_cleanup_stopped(sandbox: Sandbox, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    rel = sandbox.memo()
    list_id = sandbox.approved(rel)

    def stop(*_a: Any, **_k: Any) -> Any:
        raise OSError(errno.EIO, "stop")

    with monkeypatch.context() as m:
        m.setattr(issues_cleanup, "_verify", stop)
        stopped = issues_cleanup.cleanup_list(list_id, st=sandbox.st, main_dir=sandbox.root, hub=sandbox.hub_of)
    assert stopped["status"] == "stopped" and sandbox.record(list_id)[0]["state"] == "pending"
    sandbox.end()
    assert issues_purge.due_lists(sandbox.st, sandbox.root) == [sandbox.sprint]  # --due で起動しても届ける
    _purge(sandbox, report_file=True)
    [report] = sandbox.reports()
    got = _purge(sandbox)
    held = str(sandbox.quarantined(list_id))
    for item in (report["items"][0], got["items"][0]):
        assert (item["category"], item["target"]) == ("quarantined", held)
        assert shlex.split(item["restore"].rsplit(": ", 1)[1])[-8:-4] == ["--list", list_id, "--row", "0"]
    assert sandbox.quarantined(list_id).is_file() and sandbox.list_file(list_id).exists()
    restored = issues_cleanup.restore_row(list_id, 0, _ORDER, st=sandbox.st, main_dir=sandbox.root)
    assert restored["items"][0]["category"] == "restored" and (sandbox.root / rel).read_text(encoding="utf-8") == "memo\n"


def test_purge_does_not_delete_when_other_users_could_replace_names_in_the_folder(sandbox: Sandbox) -> None:  # noqa: F811
    """名前を確かめてから消すまでの間に、ほかの利用者が名前を差し替えられるディレクトリでは消さない。"""
    list_id = _quarantined(sandbox)
    folder = sandbox.quarantined(list_id).parent
    folder.chmod(0o707)
    sandbox.end()
    got = _purge(sandbox, sandbox.sprint)
    folder.chmod(0o700)
    assert [(i["category"], i.get("reason")) for i in got["items"]] == [("preserved", "shared_directory")]
    assert sandbox.quarantined(list_id).read_text(encoding="utf-8") == "memo\n" and "done" not in _kinds(sandbox)


def test_purge_keeps_the_file_when_the_folder_turns_shared_after_the_last_check(sandbox: Sandbox, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    """消す直前の名前へ移して記述子と突き合わせた後に境界が崩れたら、消さずに元の名前へ戻す。"""
    list_id = _quarantined(sandbox)
    folder = sandbox.quarantined(list_id).parent
    real = issues_purge._hide_for_unlink

    def then_shared(*args: Any) -> bool:
        moved = real(*args)
        folder.chmod(0o707)
        return moved

    monkeypatch.setattr(issues_purge, "_hide_for_unlink", then_shared)
    sandbox.end()
    got = _purge(sandbox, sandbox.sprint)
    folder.chmod(0o700)
    assert [(i["category"], i.get("reason")) for i in got["items"]] == [("preserved", "shared_directory")]
    assert sandbox.quarantined(list_id).read_text(encoding="utf-8") == "memo\n"
    assert not [p for p in folder.iterdir() if p.name.startswith(".unlink-")]


def test_purge_reports_the_final_name_when_it_cannot_put_the_file_back_after_the_folder_turned_shared(
    sandbox: Sandbox,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """境界が崩れた後に元の名前へ戻せなければ、文書が今ある場所（消す直前の名前）を結果に載せる。"""
    list_id = _quarantined(sandbox)
    folder = sandbox.quarantined(list_id).parent
    real = issues_purge._hide_for_unlink

    def then_shared(*args: Any) -> bool:
        moved = real(*args)
        [row] = sandbox.record(list_id)
        (folder / row["purge_name"]).write_text("another\n", encoding="utf-8")  # 戻す先の名前が埋まった
        folder.chmod(0o707)
        return moved

    monkeypatch.setattr(issues_purge, "_hide_for_unlink", then_shared)
    sandbox.end()
    got = _purge(sandbox, sandbox.sprint)
    folder.chmod(0o700)
    [row] = sandbox.record(list_id)
    final = folder / row["final_name"]
    [item] = got["items"]
    assert (item["category"], item["reason"], item["target"]) == ("preserved", "final_name_kept", str(final))
    assert final.read_text(encoding="utf-8") == "memo\n" and "done" not in _kinds(sandbox)


@pytest.mark.parametrize("blocked", [False, True])
def test_purge_resumes_a_row_stopped_after_the_last_rename_by_its_recorded_name(
    sandbox: Sandbox,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    blocked: bool,
) -> None:
    """消す直前の名前へ移した後に止まっても、記録した名前で突き合わせて続ける。削除用の名前が埋まっていれば、両方を残して文書の場所を載せる。"""
    list_id = _quarantined(sandbox)
    folder = sandbox.quarantined(list_id).parent
    decoy = folder / ".unlink-0123456789abcdef"
    decoy.write_text("decoy\n", encoding="utf-8")  # 同じ形の名前のファイルがほかにあっても、記録した名前だけを見る
    real = issues_purge._hide_for_unlink

    def stop_after(*args: Any) -> bool:
        real(*args)
        raise OSError(errno.EIO, "stop")

    sandbox.end()
    with monkeypatch.context() as m:
        m.setattr(issues_purge, "_hide_for_unlink", stop_after)
        assert _purge(sandbox, sandbox.sprint)["status"] == "stopped"
    [row] = sandbox.record(list_id)
    final = folder / row["final_name"]
    assert final.read_text(encoding="utf-8") == "memo\n"
    if blocked:
        (folder / row["purge_name"]).write_text("another\n", encoding="utf-8")
    got = _purge(sandbox, sandbox.sprint)
    if blocked:
        [item] = got["items"]
        assert (item["category"], item["reason"], item["target"]) == ("preserved", "final_name_kept", str(final))
        assert final.read_text(encoding="utf-8") == "memo\n" and sandbox.list_file(list_id).exists()
        # 結果の restore の手順で、今ある場所から戻る（削除用の名前の別のファイルは識別が合わないので動かさない）
        restored = issues_cleanup.restore_row(list_id, 0, _ORDER, st=sandbox.st, main_dir=sandbox.root)
        assert restored["items"][0]["category"] == "restored" and not final.exists()
        assert (sandbox.root / "issues/7/memo.md").read_text(encoding="utf-8") == "memo\n"
    else:
        assert _categories(got) == ["purged"] and _kinds(sandbox) == ["planned", "done"] and not final.exists()
    assert decoy.read_text(encoding="utf-8") == "decoy\n"


def test_purge_keeps_a_folder_shaped_like_a_write_leftover_whose_data_ndf_did_not_write(sandbox: Sandbox) -> None:  # noqa: F811
    list_id = _quarantined(sandbox)
    kept = sandbox.record_dir(list_id) / ".ndf-0123456789abcdef"
    kept.mkdir(mode=0o700)
    (kept / "data").write_text("mine\n", encoding="utf-8")
    sandbox.end()
    got = _purge(sandbox, sandbox.sprint)
    assert _categories(got) == ["purged", "preserved"] and got["items"][1]["target"] == str(kept)
    assert (kept / "data").read_text(encoding="utf-8") == "mine\n" and sandbox.list_file(list_id).exists()


def test_purge_serializes_answers_only_around_the_deletion_of_each_list(
    sandbox: Sandbox,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """GitHub の照会の間は回答のロックを持たず、一覧を消している間だけ、その一覧の行の区画を持つ。後の一覧の区画を先に取らない。
    承認と拒否は、一覧ごとにロックを取った後に読む（2 つ目の一覧は、後から足された事象だけを読み足す）。"""
    _quarantined(sandbox)
    _quarantined(sandbox, sandbox.memo("issues/8/memo.md"))
    sandbox.end()
    seen: dict[str, list[Any]] = {"query": [], "delete": []}
    reads: list[set[str]] = []
    query, delete, stand = sandbox.hub.aliased_partial, issues_purge._delete_row, issues_ask.read_standing
    monkeypatch.setattr(sandbox.hub, "aliased_partial", lambda sel: seen["query"].append(sandbox.answer_locked()) or query(sel))
    # 一覧ごとに 1 行なので、消している間に持つ区画は、その行の 1 つだけ
    monkeypatch.setattr(issues_purge, "_delete_row", lambda *a: seen["delete"].append(sandbox.answer_locks_held()) or delete(*a))
    monkeypatch.setattr(
        issues_ask, "read_standing", lambda st, ids, base=None: reads.append((set(ids), base is None)) or stand(st, ids, base)
    )
    assert _categories(_purge(sandbox, sandbox.sprint)) == ["purged", "purged"]
    assert seen == {"query": [False], "delete": [1, 1]} and reads == [({sandbox.sprint}, True), ({sandbox.sprint}, False)]


def test_purge_does_not_delete_a_row_refused_while_github_was_being_asked(sandbox: Sandbox) -> None:  # noqa: F811
    rel = sandbox.memo()
    got = sandbox.propose(rel)
    sandbox.answer(got)
    list_id = got["metrics"]["list"]
    issues_cleanup.cleanup_list(list_id, st=sandbox.st, main_dir=sandbox.root, hub=sandbox.hub_of)
    later = sandbox.new_sprint("s2")
    sandbox.memo(rel)
    other = sandbox.propose(rel, sprint=later)  # 同じパス・同じ中身の文書を、次のスプリントの一覧に載せた
    (sandbox.root / rel).unlink()
    sandbox.end()
    query = sandbox.hub.aliased_partial

    def refuse_then_query(sel: dict[str, str]) -> Any:
        sandbox.answer(other, "refused")  # 照会の間に、その一覧で拒否した
        return query(sel)

    sandbox.hub.aliased_partial = refuse_then_query  # type: ignore[method-assign]
    out = _purge(sandbox, sandbox.sprint)
    assert [(i["category"], i.get("reason")) for i in out["items"]] == [("held", "refused")]
    assert sandbox.quarantined(list_id).is_file() and "done" not in _kinds(sandbox)


def test_purge_continues_after_a_stop_that_left_a_half_written_record(sandbox: Sandbox, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    """退避の記録を書く途中でプロセスが止まり、書き込み用の一時ディレクトリが残っても、もう一度実行すると続けられる。

    残った一時ディレクトリは NDF が作ったと確かめられないので消さず、結果に載せて一覧を残す。"""
    list_id = _quarantined(sandbox)
    sandbox.end()
    real = issues_quarantine.save_record

    def stop(*_a: Any, **_k: Any) -> Any:
        raise OSError(errno.EIO, "stop")

    def killed(main: Path, lid: str, rows: Any) -> None:
        if not any(r.state == "purged" for r in rows.values()):
            real(main, lid, rows)
            return
        # 中身を書いた後、名前を付ける前に止まり、後始末も走らない（プロセスの終了と同じ）
        with monkeypatch.context() as m:
            m.setattr(worker_paths, "_retire_all", stop)
            m.setattr(worker_paths, "_clean_tmp", lambda _wd, fd, *_a, **_k: os.close(fd))
            real(main, lid, rows)

    with monkeypatch.context() as m:
        m.setattr(issues_quarantine, "save_record", killed)
        assert _purge(sandbox, sandbox.sprint)["status"] == "stopped"
    [left] = [p for p in sandbox.record_dir(list_id).iterdir() if p.name.startswith(".ndf-")]
    assert (left / "data").is_file()
    got = _purge(sandbox, sandbox.sprint)
    assert got["status"] == "ok" and _kinds(sandbox) == ["planned", "done"]
    assert _categories(got) == ["purged", "preserved"] and got["items"][1]["target"] == str(left)
    assert (left / "data").is_file() and sandbox.list_file(list_id).exists()


class _ShortWrites:
    """`os.write` が 1 回に 5 バイトだけ書く `os`（`wrote` を 0 にすると何も書かない）。"""

    def __init__(self, wrote: int) -> None:
        self.wrote = wrote

    def __getattr__(self, name: str) -> Any:
        return getattr(os, name)

    def write(self, fd: int, data: Any) -> int:
        return os.write(fd, bytes(data)[: self.wrote]) if self.wrote else 0


def test_purge_journal_writes_the_whole_line_even_when_the_os_writes_part_of_it(
    sandbox: Sandbox,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(issues_quarantine, "os", _ShortWrites(5))
    issues_quarantine.append_journal(sandbox.root, {"id": "x:0", "kind": "planned"})
    assert sandbox.journal() == [{"id": "x:0", "kind": "planned"}]
    monkeypatch.setattr(issues_quarantine, "os", _ShortWrites(0))
    with pytest.raises(OSError):
        issues_quarantine.append_journal(sandbox.root, {"id": "x:1", "kind": "planned"})


def test_purge_of_one_sprint_reads_only_its_lists_and_its_answers_once(sandbox: Sandbox, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    _quarantined(sandbox)
    sandbox.approved(sandbox.memo("issues/9/memo.md"))  # 同じスプリントの 2 つ目の一覧（退避していない）
    other_sprint = sandbox.new_sprint("s2")
    _quarantined(sandbox, sandbox.memo("issues/8/memo.md"), sprint=other_sprint)
    sandbox.end()
    sandbox.end(other_sprint)
    asked: list[str] = []
    loaded: list[str] = []
    built: list[int] = []
    answers, record, rows = issues_ask.recorded_answers, issues_quarantine.load_record, issues_ask.listed_rows
    monkeypatch.setattr(issues_ask, "recorded_answers", lambda st, mid: asked.append(mid) or answers(st, mid))
    monkeypatch.setattr(issues_quarantine, "load_record", lambda main, lid, src, root: loaded.append(lid) or record(main, lid, src, root))
    monkeypatch.setattr(issues_ask, "listed_rows", lambda data: built.append(1) or rows(data))
    _purge(sandbox, sandbox.sprint)
    assert asked == [sandbox.sprint] and len(loaded) == 2 and len(built) == 2


def _empty(wd: worker_paths.WorkDir) -> bool:
    with issues_quarantine.readable_dir(wd) as fd:
        return not os.listdir(fd)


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
    elif point == "sync":
        # 消した直後の、空になった退避先のディレクトリの同期で止める（「消した」は記録しない）
        monkeypatch.setattr(issues_quarantine, "sync_dir", once(issues_quarantine.sync_dir, lambda a, k: _empty(a[0])))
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
        ("sync", ["planned", "unconfirmed"], "missing"),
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
    assert first["next"]["argv"] == [
        "ndf",
        "records",
        "--cwd",
        str(sandbox.root),
        "issues",
        "cleanup",
        "--purge",
        "--machine",
        sandbox.sprint,
    ]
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
    # 別のディレクトリから貼り付けても、止まったリポジトリを指す
    assert report["retry"] == f"ndf records --cwd {sandbox.root} issues cleanup --purge --machine {sandbox.sprint}"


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


def test_restore_stopped_before_syncing_the_move_reports_the_row_and_finishes_on_the_next_restore(
    sandbox: Sandbox,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """元のパスへ移した後、ディレクトリの同期の前に止まった行は「戻した」と記録せず、削除の結果と背景の報告に続きのコマンドを載せる。"""
    rel = sandbox.memo()
    list_id = _quarantined(sandbox, rel)
    origin = sandbox.root / rel
    real = issues_quarantine.sync_dir

    def fail_at_origin(wd: worker_paths.WorkDir) -> None:
        if origin.exists() and os.fstat(wd.fd).st_ino == os.stat(origin.parent).st_ino:
            raise OSError(errno.EIO, "stop")
        real(wd)

    with monkeypatch.context() as m:
        m.setattr(issues_quarantine, "sync_dir", fail_at_origin)
        stopped = issues_cleanup.restore_row(list_id, 0, _ORDER, st=sandbox.st, main_dir=sandbox.root)
    assert stopped["status"] == "stopped" and origin.read_text(encoding="utf-8") == "memo\n"
    [row] = sandbox.record(list_id)
    assert row["state"] != "restored" and row.get("restore_id") is not None
    sandbox.end()
    assert issues_purge.due_lists(sandbox.st, sandbox.root) == [sandbox.sprint]
    _purge(sandbox, report_file=True)
    [report] = sandbox.reports()
    got = _purge(sandbox, sandbox.sprint)
    for item in (report["items"][0], got["items"][0]):
        assert (item["category"], item["reason"]) == ("restoring", "restore_unfinished")
        assert shlex.split(item["restore"].rsplit(": ", 1)[1])[-8:-4] == ["--list", list_id, "--row", "0"]
    assert sandbox.list_file(list_id).exists()
    restored = issues_cleanup.restore_row(list_id, 0, _ORDER, st=sandbox.st, main_dir=sandbox.root)
    assert restored["items"][0]["category"] == "restored" and sandbox.record(list_id)[0]["state"] == "restored"
