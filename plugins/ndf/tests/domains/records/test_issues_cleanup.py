"""追跡していないファイルの退避（`ndf records issues cleanup --list`。#5300 の決定 5）。"""

from __future__ import annotations

import errno
import hashlib
import json
import os
from typing import Any

import git_sandbox
import pytest
from issues_sandbox import OTHER_BLOB, SPEC, Sandbox, sandbox, valid  # noqa: F401

from ndf.domains.records import issues_ask, issues_cleanup, issues_cmd, issues_migrate


def _run(box: Sandbox, list_id: str) -> dict[str, Any]:
    return valid(issues_cleanup.cleanup_list(list_id, st=box.st, main_dir=box.root, hub=box.hub_of))


def _rows(got: dict[str, Any]) -> list[tuple[str, str, str | None]]:
    return [(i["category"], i["path"], i.get("reason")) for i in got["items"]]


def test_cleanup_moves_the_approved_file_to_quarantine_and_removes_the_empty_issue_directory(sandbox: Sandbox) -> None:  # noqa: F811
    rel = sandbox.memo()
    list_id = sandbox.approved(rel)
    got = _run(sandbox, list_id)
    assert got["status"] == "ok" and _rows(got) == [("quarantined", rel, None)]
    moved = sandbox.quarantined(list_id)
    assert moved.read_text(encoding="utf-8") == "memo\n" and got["items"][0]["target"] == str(moved)
    assert not (sandbox.root / "issues" / "7").exists() and (sandbox.root / "issues").is_dir()
    assert sandbox.record_dir(list_id).stat().st_mode & 0o777 == 0o700
    [row] = sandbox.record(list_id)
    assert (row["state"], row["file_id"]) == ("verified", [moved.stat().st_dev, moved.stat().st_ino])
    assert row["sha256"] == hashlib.sha256(b"memo\n").hexdigest()


@pytest.mark.parametrize("answers", [[], ["refused"], ["approved", "refused"]])
def test_cleanup_moves_nothing_without_a_standing_approval(sandbox: Sandbox, answers: list[str]) -> None:  # noqa: F811
    rel = sandbox.memo()
    got = sandbox.propose(rel)
    for i, value in enumerate(answers):
        sandbox.answer(got, value, answer_id=f"q{i}")
    out = _run(sandbox, got["metrics"]["list"])
    assert (out["status"], out["cause"]["kind"]) == ("stopped", "precondition")
    assert (sandbox.root / rel).is_file()


def test_cleanup_ignores_the_approval_of_a_rewritten_list_and_of_another_list(sandbox: Sandbox) -> None:  # noqa: F811
    first = sandbox.approved(sandbox.memo())
    other = sandbox.propose(sandbox.memo("issues/8/memo.md"))["metrics"]["list"]
    assert _run(sandbox, other)["cause"]["kind"] == "precondition"
    path = sandbox.list_file(first)
    path.write_text(path.read_text(encoding="utf-8").replace('"o/r"', '"o/x"'), encoding="utf-8")
    assert _run(sandbox, first)["cause"]["kind"] == "precondition"
    assert (sandbox.root / "issues/7/memo.md").is_file()
    assert _run(sandbox, "0" * 32)["cause"]["kind"] == "precondition"


def test_cleanup_does_not_use_the_approval_for_a_row_refused_afterwards_in_another_list(sandbox: Sandbox) -> None:  # noqa: F811
    rel = sandbox.memo()
    first = sandbox.propose(rel)
    sandbox.answer(first)
    second = sandbox.propose(rel)  # 前の一覧に回答があるので別の識別子
    sandbox.answer(second, "refused")
    got = _run(sandbox, first["metrics"]["list"])
    assert _rows(got) == [("skipped", rel, "refused")] and (sandbox.root / rel).is_file()


def test_cleanup_serializes_answers_only_around_the_move_not_the_github_query(
    sandbox: Sandbox,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """拒否は、その一覧の行のロックの中で書く（承認は待たせない）。退避は GitHub の照会の間はロックを持たず、承認を読み直してから
    移し終えるまでの間だけ、移す行のロックを持つ。"""
    seen: dict[str, list[bool]] = {"answer": [], "query": [], "move": []}
    write, query, move = issues_ask._write_reply, sandbox.hub.aliased_partial, issues_cleanup._move_row
    monkeypatch.setattr(issues_ask, "_write_reply", lambda *a, **k: seen["answer"].append(sandbox.answer_locked()) or write(*a, **k))
    monkeypatch.setattr(sandbox.hub, "aliased_partial", lambda sel: seen["query"].append(sandbox.answer_locked()) or query(sel))
    monkeypatch.setattr(issues_cleanup, "_move_row", lambda *a, **k: seen["move"].append(sandbox.answer_locked()) or move(*a, **k))
    list_id = sandbox.approved(sandbox.memo())
    assert _rows(_run(sandbox, list_id))[0][0] == "quarantined"
    sandbox.answer(sandbox.propose(sandbox.memo("issues/8/memo.md")), "refused")
    assert seen == {"answer": [False, True], "query": [False], "move": [True]} and not sandbox.answer_locked()


def test_cleanup_moves_nothing_when_the_approval_is_withdrawn_during_the_github_query(sandbox: Sandbox) -> None:  # noqa: F811
    rel = sandbox.memo()
    got = sandbox.propose(rel)
    sandbox.answer(got)
    query = sandbox.hub.aliased_partial

    def refuse_then_query(sel: dict[str, str]) -> Any:
        sandbox.answer(got, "refused", answer_id="q1")  # 照会の間に拒否が届いた
        return query(sel)

    sandbox.hub.aliased_partial = refuse_then_query  # type: ignore[method-assign]
    out = _run(sandbox, got["metrics"]["list"])
    assert (out["status"], out["cause"]["kind"]) == ("stopped", "precondition") and (sandbox.root / rel).is_file()


def _track(box: Sandbox, rel: str) -> None:
    git_sandbox.sh(box.root, "add", "-f", rel)


def _edit(box: Sandbox, rel: str) -> None:
    (box.root / rel).write_text("edited\n", encoding="utf-8")


def _link_dir(box: Sandbox, rel: str) -> None:
    outside = box.root.parent / "outside"
    (box.root / "issues" / "7").rename(outside)
    (box.root / "issues" / "7").symlink_to(outside)


@pytest.mark.parametrize(
    ("arrange", "reason"),
    [
        (_track, "tracked"),
        (_edit, "changed"),
        (_link_dir, "unsafe"),
        (lambda box, rel: box.hub.states.update({7: "OPEN"}), "issue_open"),
        (lambda box, rel: (box.hub.tip.update({SPEC: OTHER_BLOB}), box.hub.history.clear()), "destination_changed"),
        (lambda box, rel: setattr(box.hub, "failing", True), "unreadable"),
    ],
)
def test_cleanup_leaves_a_row_whose_conditions_no_longer_hold(sandbox: Sandbox, arrange: Any, reason: str) -> None:  # noqa: F811
    rel = sandbox.memo()
    list_id = sandbox.approved(rel)
    arrange(sandbox, rel)
    got = _run(sandbox, list_id)
    assert got["status"] == "ok" and _rows(got) == [("skipped", rel, reason)]
    assert (sandbox.root / rel).is_file() and not sandbox.quarantined(list_id).exists()


def test_cleanup_leaves_a_file_that_a_glossary_term_still_points_to(sandbox: Sandbox) -> None:  # noqa: F811
    rel = sandbox.memo()
    list_id = sandbox.approved(rel)
    (sandbox.root / ".ndf" / "glossary.json").write_text(json.dumps({"source": "g.json", "document": "g.md"}), encoding="utf-8")
    term = {"term": "語", "pending_source": rel}
    (sandbox.root / "g.json").write_text(json.dumps({"version": 1, "contexts": [], "terms": [term]}), encoding="utf-8")
    got = _run(sandbox, list_id)
    assert _rows(got)[0][0] == "skipped" and (sandbox.root / rel).is_file()


@pytest.mark.parametrize("rel", ["issues/7-8/memo.md", "issues/issue-7-8-plan.md", "issues/8/sub/deep/memo.md"])
def test_cleanup_leaves_a_document_that_belongs_to_an_open_issue(sandbox: Sandbox, rel: str) -> None:  # noqa: F811
    """閉じた Issue と開いている Issue が共有する文書と、Issue のディレクトリの下の深い階層の文書は、移さない。"""
    sandbox.memo(rel)
    list_id = sandbox.approved(rel)
    sandbox.hub.states[8] = "OPEN"
    got = _run(sandbox, list_id)
    assert _rows(got) == [("skipped", rel, "issue_open")] and (sandbox.root / rel).is_file()


def test_cleanup_reads_github_once_for_all_rows_including_legacy_requirements(sandbox: Sandbox) -> None:  # noqa: F811
    paths = [sandbox.memo(), sandbox.memo("issues/8/memo.md"), sandbox.memo("issues/issue-4883-requirements.md")]
    list_id = sandbox.approved(*paths)
    sandbox.hub.states[4883] = "OPEN"
    got = _run(sandbox, list_id)
    assert sandbox.hub.calls == 1
    assert [c for c, _, _ in _rows(got)] == ["quarantined", "quarantined", "skipped"]


def test_cleanup_does_not_look_at_issue_state_for_a_file_without_an_issue_number(sandbox: Sandbox) -> None:  # noqa: F811
    rel = sandbox.memo("issues/ai-dev-guideline/x.md")
    got = _run(sandbox, sandbox.approved(rel))
    assert _rows(got) == [("quarantined", rel, None)]
    assert not [s for s in sandbox.hub.asked if s.startswith("issue(")]


@pytest.mark.parametrize(("code", "reason"), [(errno.EINVAL, "noreplace_unsupported"), (errno.EXDEV, "cross_device")])
def test_cleanup_keeps_the_original_when_it_cannot_rename_without_overwriting(
    sandbox: Sandbox,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    code: int,
    reason: str,
) -> None:
    rel = sandbox.memo()
    list_id = sandbox.approved(rel)
    monkeypatch.setattr(issues_migrate, "_renameat2", lambda *_a: code)
    got = _run(sandbox, list_id)
    assert _rows(got) == [("skipped", rel, reason)] and (sandbox.root / rel).is_file()


def _interrupted_after_move(box: Sandbox, monkeypatch: pytest.MonkeyPatch, list_id: str) -> None:
    """移した直後（中身を確かめる前）に止める。"""
    real = issues_cleanup._verify

    def stop(*_a: Any, **_k: Any) -> Any:
        raise OSError(errno.EIO, "stop")

    monkeypatch.setattr(issues_cleanup, "_verify", stop)
    out = _run(box, list_id)
    assert (out["status"], out["cause"]["kind"]) == ("stopped", "interrupted")
    monkeypatch.setattr(issues_cleanup, "_verify", real)


def test_cleanup_continues_from_the_record_after_an_interruption(sandbox: Sandbox, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    rel = sandbox.memo()
    list_id = sandbox.approved(rel)
    _interrupted_after_move(sandbox, monkeypatch, list_id)
    assert sandbox.record(list_id)[0]["state"] == "pending"
    assert _rows(_run(sandbox, list_id)) == [("quarantined", rel, None)]


def test_cleanup_does_not_move_a_file_recreated_after_the_move(sandbox: Sandbox, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    rel = sandbox.memo()
    list_id = sandbox.approved(rel)
    _interrupted_after_move(sandbox, monkeypatch, list_id)
    sandbox.memo(rel)
    got = _run(sandbox, list_id)
    assert _rows(got) == [("quarantined", rel, "origin_remains")] and (sandbox.root / rel).is_file()
    again = _run(sandbox, list_id)  # 確認済みの行に、古い承認をもう一度当てない
    assert [c for c, _, _ in _rows(again)] == ["quarantined"] and (sandbox.root / rel).is_file()


def test_cleanup_preserves_both_names_of_the_same_file(sandbox: Sandbox, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    rel = sandbox.memo()
    list_id = sandbox.approved(rel)
    _interrupted_after_move(sandbox, monkeypatch, list_id)
    (sandbox.root / rel).parent.mkdir(parents=True, exist_ok=True)
    os.link(sandbox.quarantined(list_id), sandbox.root / rel)
    got = _run(sandbox, list_id)
    assert _rows(got)[0][0] == "preserved" and (sandbox.root / rel).is_file() and sandbox.quarantined(list_id).is_file()


def test_cleanup_reports_a_file_missing_from_both_places(sandbox: Sandbox) -> None:  # noqa: F811
    rel = sandbox.memo()
    list_id = sandbox.approved(rel)
    (sandbox.root / rel).unlink()
    assert _rows(_run(sandbox, list_id))[0][0] == "missing"


@pytest.mark.parametrize(("recreate", "category"), [(False, "restored"), (True, "preserved")])
def test_cleanup_restores_a_file_swapped_during_the_move_without_overwriting(
    sandbox: Sandbox,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    recreate: bool,
    category: str,
) -> None:
    rel = sandbox.memo()
    list_id = sandbox.approved(rel)
    real = issues_cleanup._verify

    def swapped(*args: Any, **kw: Any) -> Any:
        sandbox.quarantined(list_id).write_text("other\n", encoding="utf-8")
        if recreate:
            sandbox.memo(rel, "new\n")
        return real(*args, **kw)

    monkeypatch.setattr(issues_cleanup, "_verify", swapped)
    got = _run(sandbox, list_id)
    assert _rows(got)[0][0] == category
    assert (sandbox.root / rel).read_text(encoding="utf-8") == ("new\n" if recreate else "other\n")
    assert sandbox.quarantined(list_id).exists() == recreate


_ORDER = issues_cleanup.RestoreOrder("利用者", "chat")


def _restore(box: Sandbox, list_id: str, index: int = 0, order: issues_cleanup.RestoreOrder = _ORDER) -> dict[str, Any]:
    return valid(issues_cleanup.restore_row(list_id, index, order, st=box.st, main_dir=box.root))


def _stopped(out: dict[str, Any]) -> bool:
    return (out["status"], out["cause"]["kind"]) == ("stopped", "precondition")


def test_restore_puts_the_file_back_recreating_the_removed_issue_directory_and_can_run_again(sandbox: Sandbox) -> None:  # noqa: F811
    rel = sandbox.memo()
    list_id = sandbox.approved(rel)
    got = _run(sandbox, list_id)
    assert (
        f"ndf records --cwd {sandbox.root} issues restore --list {list_id} --row 0 --via chat --by " in got["items"][0]["restore"]
        and not (sandbox.root / "issues" / "7").exists()
    )
    for _ in range(2):  # 戻した後にもう一度実行しても同じ結果
        out = _restore(sandbox, list_id)
        assert out["status"] == "ok" and _rows(out) == [("restored", rel, "restored_by_user")]
        assert (sandbox.root / rel).read_text(encoding="utf-8") == "memo\n" and not sandbox.quarantined(list_id).exists()


def test_restore_finishes_the_record_when_stopped_after_the_move(sandbox: Sandbox, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    rel = sandbox.memo()
    list_id = sandbox.approved(rel)
    _run(sandbox, list_id)

    def stop(*_a: Any, **_k: Any) -> Any:
        raise OSError(errno.EIO, "stop")

    real = issues_cleanup._put

    def stop_when_restored(run: Any, row: Any, state: str, *args: Any, **kw: Any) -> Any:
        return stop() if state == "restored" else real(run, row, state, *args, **kw)

    with monkeypatch.context() as m:
        m.setattr(issues_cleanup, "_put", stop_when_restored)  # 戻す予定を書いて移した後、戻した記録を書く前に止まった
        assert _restore(sandbox, list_id)["status"] == "stopped"
    [row] = sandbox.record(list_id)
    assert (sandbox.root / rel).is_file() and row["state"] == "verified" and row["restore_id"] is not None
    assert _rows(_restore(sandbox, list_id)) == [("restored", rel, "restored_by_user")]


def test_restore_does_not_count_a_copy_the_user_placed_at_the_original_path(sandbox: Sandbox) -> None:  # noqa: F811
    """退避先に文書が無く、戻す予定の記録も無ければ、元のパスに同じ内容のファイルがあっても戻したことにしない。"""
    rel = sandbox.memo()
    list_id = sandbox.approved(rel)
    _run(sandbox, list_id)
    sandbox.quarantined(list_id).unlink()
    sandbox.memo(rel)  # 利用者が同じ内容のコピーを置いた
    assert _stopped(_restore(sandbox, list_id)) and sandbox.record(list_id)[0]["state"] == "verified"


def test_restore_moves_only_the_file_identified_as_the_quarantined_document(sandbox: Sandbox) -> None:  # noqa: F811
    """退避した名前に別のファイルやリンクがあれば、文書と確かめられないので何も動かさない。"""
    rel = sandbox.memo()
    list_id = sandbox.approved(rel)
    _run(sandbox, list_id)
    held = sandbox.quarantined(list_id)
    held.unlink()
    held.write_text("memo\n", encoding="utf-8")  # 同じ内容でも、退避したときのファイルではない
    assert _stopped(_restore(sandbox, list_id)) and held.is_file() and not (sandbox.root / rel).exists()
    held.unlink()
    held.symlink_to(sandbox.root / "elsewhere")
    assert _stopped(_restore(sandbox, list_id)) and held.is_symlink() and not (sandbox.root / rel).exists()


def test_restore_needs_the_approved_list_and_a_routed_order(sandbox: Sandbox) -> None:  # noqa: F811
    """戻す先は人が承認した一覧の作業場所に限り、戻す指示は回答と同じ経路の決まりで確かめてから記録する。"""
    rel = sandbox.memo()
    list_id = sandbox.approved(rel)
    _run(sandbox, list_id)
    assert _stopped(_restore(sandbox, list_id, order=issues_cleanup.RestoreOrder("利用者", None)))
    assert _stopped(_restore(sandbox, list_id, order=issues_cleanup.RestoreOrder("利用者", "lane")))
    path = sandbox.list_file(list_id)
    text = path.read_text(encoding="utf-8")
    other = sandbox.root.parent / "other"
    other.mkdir()
    path.write_text(text.replace(json.dumps(str(sandbox.root)), json.dumps(str(other))), encoding="utf-8")
    assert _stopped(_restore(sandbox, list_id)) and not list(other.iterdir()) and sandbox.quarantined(list_id).is_file()
    path.write_text(text, encoding="utf-8")
    assert _rows(_restore(sandbox, list_id)) == [("restored", rel, "restored_by_user")]
    assert sandbox.restore_orders() == [{"list_id": list_id, "row": 0, "by": "利用者", "via": "chat", "answer_id": None}]


def test_restore_moves_nothing_onto_an_existing_file_or_through_a_link(sandbox: Sandbox) -> None:  # noqa: F811
    rel = sandbox.memo()
    list_id = sandbox.approved(rel)
    _run(sandbox, list_id)
    sandbox.memo(rel, "newer\n")
    out = _restore(sandbox, list_id)
    assert (out["status"], out["cause"]["kind"]) == ("stopped", "precondition")
    assert (sandbox.root / rel).read_text(encoding="utf-8") == "newer\n" and sandbox.quarantined(list_id).is_file()
    (sandbox.root / rel).unlink()
    (sandbox.root / "issues" / "7").rmdir()
    outside = sandbox.root.parent / "outside"
    outside.mkdir()
    (sandbox.root / "issues" / "7").symlink_to(outside)
    out = _restore(sandbox, list_id)
    assert (out["status"], out["cause"]["kind"]) == ("stopped", "precondition")
    assert not list(outside.iterdir()) and sandbox.quarantined(list_id).is_file()


def test_cleanup_command_runs_from_the_command_line(
    sandbox: Sandbox,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    last_result: Any,
) -> None:
    from ndf.domains.records import cli

    rel = sandbox.memo()
    list_id = sandbox.approved(rel)
    monkeypatch.setattr(issues_cmd, "named_hub", sandbox.hub_of)
    assert cli.main(["issues", "cleanup", "--list", list_id]) == 0
    assert last_result(capsys.readouterr().out)["items"][0]["category"] == "quarantined"
    assert cli.main(["issues", "cleanup", "--purge"]) != 0  # --machine か --due が必要
    assert last_result(capsys.readouterr().out)["cause"]["kind"] == "invalid"
    assert cli.main(["issues", "cleanup", "--purge", "--machine", sandbox.sprint]) != 0
    assert last_result(capsys.readouterr().out)["cause"]["kind"] == "precondition"
    sandbox.end()
    assert cli.main(["issues", "cleanup", "--purge", "--due"]) == 0
    assert last_result(capsys.readouterr().out)["items"][0]["category"] == "purged"


def test_restore_command_runs_from_the_command_line(
    sandbox: Sandbox,  # noqa: F811
    capsys: pytest.CaptureFixture[str],
    last_result: Any,
) -> None:
    from ndf.domains.records import cli

    list_id = sandbox.approved(sandbox.memo())
    _run(sandbox, list_id)
    assert cli.main(["issues", "restore", "--list", list_id, "--row", "0", "--by", "利用者", "--via", "chat"]) == 0
    assert last_result(capsys.readouterr().out)["items"][0]["category"] == "restored"
