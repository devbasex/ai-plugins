"""再開のエントリポイントの移行と、完了・中止の後の完全な削除（`ndf.domains.records.issues_entry`。#5300 の決定 3・5、詳細設計の「次の工程を決める処理」）。"""

from __future__ import annotations

import argparse
import dataclasses
import fcntl
import io
import os
import shlex
import types
from pathlib import Path
from collections.abc import Mapping
from typing import Any, Optional

import git_sandbox
import pytest
from issues_sandbox import Sandbox, sandbox  # noqa: F401

from ndf import contracts
from ndf.adapters.git import Git
from ndf.contracts import result, text_view
from ndf.domains.records import issues_ask, issues_cleanup, issues_cmd, issues_entry, issues_purge, issues_quarantine, issues_scan
from ndf.progress import command, store


@pytest.fixture(autouse=True)
def _issue_docs(monkeypatch: pytest.MonkeyPatch) -> None:
    """一番上のエントリポイント（`ndf.__main__`）と同じく、progress へこのモジュールを差し込む。"""
    monkeypatch.setattr(command, "issue_docs", issues_entry)


_LEASE = pytest.mark.skipif(not hasattr(fcntl, "F_SETLEASE"), reason="書き込みのリースを使えない OS では消さない")


def _quarantined(box: Sandbox, rel: str = "issues/7/memo.md") -> str:
    """承認して退避した一覧の識別子。"""
    list_id = box.approved(box.memo(rel))
    got = issues_cleanup.cleanup_list(list_id, st=box.st, main_dir=box.root, hub=box.hub_of)
    assert got["items"][0]["category"] == "quarantined", got
    box.hub.calls = 0
    return list_id


class Spawned:
    """背景の起動の代役。引き継いだロックの記述子を複製して持ち続け、子が動いている間と同じにする。"""

    def __init__(self, failing: bool = False) -> None:
        self.argv: list[list[str]] = []
        self.held: list[int] = []
        self.failing = failing

    def __call__(self, argv: list[str], lock_fd: Optional[int]) -> None:
        if self.failing:
            raise OSError("起動できない")
        self.argv.append(argv)
        if lock_fd is not None:  # 引き継がない起動は、子が自分でロックを待って取る
            self.held.append(os.dup(lock_fd))

    def finish(self) -> None:
        for fd in self.held:
            os.close(fd)
        self.held.clear()


@pytest.fixture
def spawned(monkeypatch: pytest.MonkeyPatch) -> Any:
    fake = Spawned()
    monkeypatch.setattr(issues_entry, "spawn_purge", fake)
    yield fake
    fake.finish()


# --- 完了・中止の後の完全な削除 ---------------------------------------------------------------------


@_LEASE
def test_cancel_purges_the_quarantined_file_and_removes_the_finished_list(sandbox: Sandbox) -> None:  # noqa: F811
    list_id = _quarantined(sandbox)
    out = sandbox.end(purge=True)
    assert out["status"] == "ok" and "next" not in out
    assert not sandbox.record_dir(list_id).exists() and not sandbox.list_file(list_id).exists()
    assert [e["kind"] for e in sandbox.journal()] == ["planned", "done"]


@_LEASE
def test_cancel_reports_a_held_row_with_its_path_and_quarantine(sandbox: Sandbox) -> None:  # noqa: F811
    list_id = _quarantined(sandbox)
    sandbox.hub.states[7] = "OPEN"  # 退避の後に Issue が開き直した
    out = sandbox.end(purge=True)
    assert out["status"] == "ok" and "next" not in out
    [line] = [w for w in out["warnings"] if "issues/7/memo.md" in w]
    assert str(sandbox.quarantined(list_id)) in line and sandbox.quarantined(list_id).is_file()


def test_cancel_keeps_the_cancellation_and_returns_the_retry_when_the_purge_stops(
    sandbox: Sandbox,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _quarantined(sandbox)
    monkeypatch.setattr(issues_cmd, "purge", lambda *_a, **_k: result.stopped("records", "interrupted", "止まった"))
    out = sandbox.end(purge=True)
    # もう一度実行するコマンドは、完了・中止の後の削除と同じ対象（ほかの終わったスプリントの行も扱う）
    assert out["status"] == "ok" and out["next"]["argv"][-4:] == ["--purge", "--machine", sandbox.sprint, "--with-retries"]
    assert any("止まった" in w and f"cleanup --purge --machine {sandbox.sprint} --with-retries" in w for w in out["warnings"])
    with store.transaction(sandbox.st) as conn:  # 中止は取り消されていない
        facts = issues_ask.sprint_facts(conn, sandbox.sprint)
    assert facts is not None and issues_ask.ended(facts)


def test_purge_ended_reads_only_the_list_folder_when_no_list_exists(sandbox: Sandbox, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    monkeypatch.setattr(issues_cmd, "purge", lambda *_a, **_k: pytest.fail("一覧が無いのに削除を打った"))
    out = sandbox.end(purge=True)
    assert out["status"] == "ok" and "next" not in out
    assert not (sandbox.root / ".ndf" / "var" / "issues-lists").exists()


def test_complete_purges_after_writing_completed(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    calls: list[str] = []
    monkeypatch.setattr(issues_entry, "purge_ended", lambda _st, _cwd, mid: (calls.append(mid) or ["残した"], {"argv": ["ndf", "x"]}))
    warnings: list[str] = []
    out = issues_entry.with_purge({"status": "ok"}, None, tmp_path, "m1", warnings)  # type: ignore[arg-type]
    assert calls == ["m1"] and warnings == ["残した"] and out["next"] == {"argv": ["ndf", "x"]}


def test_purge_after_the_end_names_the_earlier_sprint_whose_list_stopped(sandbox: Sandbox, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    _quarantined(sandbox)
    stopped = result.stopped("records", "interrupted", "止まった", metrics={"machine_id": "sprint:earlier"})
    monkeypatch.setattr(issues_cmd, "purge", lambda *_a, **_k: stopped)
    out = sandbox.end(purge=True)
    assert out["next"]["argv"][-3:] == ["--purge", "--machine", "sprint:earlier"]
    assert any("sprint:earlier" in w for w in out["warnings"])


def test_complete_does_not_wait_for_the_purge_launched_by_the_same_call(
    sandbox: Sandbox,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    spawned: Spawned,
) -> None:
    _quarantined(sandbox)
    sandbox.end()  # 中止の事象を書いた後に呼ばれる（終わったスプリントの一覧だけが対象になる）
    monkeypatch.setattr(issues_entry, "purge_ended", lambda *_a: pytest.fail("同じ呼び出しで起動した削除のロックを待った"))
    warnings: list[str] = []
    out = issues_entry.with_purge({"status": "ok"}, sandbox.st, sandbox.root, sandbox.sprint, warnings, launched=True)
    # 先の子は完了の事象の前に一覧を選んだかもしれないので、今回のスプリントだけの削除を、ロックを子が待つ形で背景に起動する
    [argv] = spawned.argv
    # 対象は完了時の削除と同じ（ほかの終わったスプリントの一時的に確かめられなかった行も確かめ直す）
    assert argv[-5:] == ["--purge", "--machine", sandbox.sprint, "--with-retries", "--report-file"]
    assert "--lock-fd" not in argv and "--cwd" in argv
    assert spawned.held == [] and "next" not in out and any("背景" in w for w in warnings)


def test_complete_launches_nothing_more_without_lists_the_first_child_leaves(sandbox: Sandbox, spawned: Spawned) -> None:  # noqa: F811
    _quarantined(sandbox)  # 一覧はほかのスプリントのもので、再試行の行も無い（先に起動した子が扱う）
    warnings: list[str] = []
    issues_entry.with_purge({"status": "ok"}, sandbox.st, sandbox.root, "sprint:other", warnings, launched=True)
    assert spawned.argv == [] and warnings == [] and sandbox.hub.calls == 0


def test_complete_after_a_failed_background_launch_returns_the_command_in_warnings(
    sandbox: Sandbox,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _quarantined(sandbox)
    sandbox.end()  # 中止の事象を書いた後に呼ばれる（終わったスプリントの一覧だけが対象になる）
    monkeypatch.setattr(issues_entry, "spawn_purge", Spawned(failing=True))
    warnings: list[str] = []
    out = issues_entry.with_purge({"status": "ok"}, sandbox.st, sandbox.root, sandbox.sprint, warnings, launched=True)
    assert "next" not in out and any(
        "起動できなかった" in w and f"--purge --machine {sandbox.sprint} --with-retries" in w for w in warnings
    )


def test_the_retry_after_a_failed_listing_keeps_the_same_targets(sandbox: Sandbox, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    # 子を起動する前に一覧を読めなくても、手で打つコマンドは起動する子と同じ対象（--with-retries）を扱う
    _quarantined(sandbox)
    sandbox.end()

    def broken(*_a: Any) -> bool:
        raise OSError("読めない")

    monkeypatch.setattr(issues_cmd, "ended_targets", broken)
    warnings: list[str] = []
    issues_entry.with_purge({"status": "ok"}, sandbox.st, sandbox.root, sandbox.sprint, warnings, launched=True)
    assert any(f"--purge --machine {sandbox.sprint} --with-retries" in w for w in warnings), warnings


def test_a_background_purge_with_retries_that_stops_before_its_lists_reports_the_same_targets(sandbox: Sandbox) -> None:  # noqa: F811
    # 完了・中止の後に起動した子（--with-retries）が一覧を選ぶ前に止まっても、報告のコマンドは元と同じ対象を扱う
    out = issues_purge.purge(sandbox.st, sandbox.root, sandbox.hub_of, sandbox.sprint, include_retries=True, report_file=True)
    assert out["status"] == "stopped"
    [report] = sandbox.reports()
    assert report["retry"].endswith(f"--machine {sandbox.sprint} --with-retries"), report


@_LEASE
def test_complete_hands_the_purge_to_the_background_while_another_holds_the_lock(
    sandbox: Sandbox,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    spawned: Spawned,
) -> None:
    # 前に起動した削除がロックを持つ間にエントリポイントを通った。完了の削除は同期でロックを待たず、ロックを子が待つ形で背景に回す
    _quarantined(sandbox)
    sandbox.end()
    with open(issues_ask.lists_dir(sandbox.root) / issues_ask.LOCK, "a+") as other:
        fcntl.flock(other, fcntl.LOCK_EX)
        warnings: list[str] = []
        launched = issues_entry.drive_entry(sandbox.st, sandbox.root, warnings)
        assert launched is True and spawned.argv == []
        monkeypatch.setattr(issues_entry, "purge_ended", lambda *_a: pytest.fail("ほかの処理が持つロックを同期で待った"))
        issues_entry.with_purge({"status": "ok"}, sandbox.st, sandbox.root, sandbox.sprint, warnings, launched=launched)
    [argv] = spawned.argv
    assert "--lock-fd" not in argv and argv[-2:] == ["--with-retries", "--report-file"]


def test_a_background_purge_that_stops_before_its_rows_still_reports_why(sandbox: Sandbox) -> None:  # noqa: F811
    # 子の標準出力は捨てるので、行を扱う前の前提で止まっても報告のファイルで次の next・work へ届ける
    out = issues_purge.purge(sandbox.st, sandbox.root, sandbox.hub_of, sandbox.sprint, report_file=True)
    assert out["status"] == "stopped"
    [report] = sandbox.reports()
    assert report["status"] == "stopped" and report["retry"].endswith(f"--machine {sandbox.sprint}")
    assert any(report["retry"] in w for w in issues_quarantine.report_warnings(report))


# --- エントリポイントの報告と背景の起動 ---------------------------------------------------------------------------


def _report(box: Sandbox, report: dict[str, Any]) -> Path:
    issues_quarantine.write_purge_report(box.root, report)
    [path] = sorted((box.root / ".ndf" / "var" / "issues-purge-reports").glob("*.json"))
    return path


_STOPPED = {
    "items": [],
    "status": "stopped",
    "cause": {"kind": "interrupted", "detail": "途中で止まった"},
    "machine_id": "sprint:x",
    "retry": "ndf records issues cleanup --purge --machine sprint:x",
}


def _main(box: Sandbox, out: dict[str, Any]) -> tuple[int, list[str]]:
    """`next` と同じ出口（`command.run_main`）で、エントリポイントが載せた警告を足した `out` を出す。"""

    def dispatch(_a: argparse.Namespace, cwd: Path) -> dict[str, Any]:
        warnings: list[str] = []
        issues_entry.drive_entry(box.st, cwd, warnings)
        return command.with_warnings(out, before=warnings)

    ap = argparse.ArgumentParser()
    code = command.run_main(ap, dispatch, [])
    return code, box._last(box._capsys.readouterr().out).get("warnings", [])


def test_entry_puts_a_stopped_background_purge_into_warnings_and_drops_the_report_after_output(sandbox: Sandbox) -> None:  # noqa: F811
    path = _report(sandbox, _STOPPED)
    code, warnings = _main(sandbox, result.result("progress", "ok", "流した"))
    assert code == 0 and not path.exists()
    assert any("途中で止まった" in w and _STOPPED["retry"] in w and "sprint:x" in w for w in warnings)


def test_entry_keeps_the_report_when_the_result_is_malformed(sandbox: Sandbox) -> None:  # noqa: F811
    path = _report(sandbox, _STOPPED)
    _main(sandbox, {"status": "ok"})  # 形の誤り: 代わりの stopped を出す
    assert path.exists()


def test_entry_keeps_the_report_when_the_stage_stops_with_an_exception(sandbox: Sandbox) -> None:  # noqa: F811
    path = _report(sandbox, _STOPPED)

    def dispatch(_a: argparse.Namespace, cwd: Path) -> dict[str, Any]:
        issues_entry.drive_entry(sandbox.st, cwd, [])
        raise contracts.ContractError("工程の前提が違う")  # 停止の結果は、読んだ報告の警告を持たない

    command.run_main(argparse.ArgumentParser(), dispatch, [])
    sandbox._capsys.readouterr()
    assert path.exists()


def test_stored_reports_skip_a_report_another_entry_already_removed(sandbox: Sandbox, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    path = _report(sandbox, _STOPPED)
    real = Path.glob
    monkeypatch.setattr(Path, "glob", lambda self, pattern: [self / "gone.json", *real(self, pattern)])  # 列挙の後に消えた報告
    assert [p for p, _ in issues_quarantine.stored_purge_reports(sandbox.root)] == [path]


def test_entry_keeps_the_report_when_stdout_is_cut(sandbox: Sandbox, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    path = _report(sandbox, _STOPPED)

    class Cut(io.StringIO):
        def flush(self) -> None:
            raise BrokenPipeError("切れた")

    monkeypatch.setattr("sys.stdout", Cut())
    with pytest.raises(BrokenPipeError):
        _main(sandbox, result.result("progress", "ok", "流した"))
    assert path.exists()


@_LEASE
def test_entry_launches_one_background_purge_after_the_sprint_ended_without_waiting(sandbox: Sandbox, spawned: Spawned) -> None:  # noqa: F811
    list_id = _quarantined(sandbox)
    sandbox.end()  # 中止の事象を書いた直後に止まった（完全な削除はまだ）
    warnings: list[str] = []
    assert issues_entry.drive_entry(sandbox.st, sandbox.root, warnings) is True
    # 続けて通った 2 つ目のエントリポイントは起動しないが、削除が動いているので真（同じ呼び出しの完了がロックを同期で待たない）
    assert issues_entry.drive_entry(sandbox.st, sandbox.root, warnings) is True
    [argv] = spawned.argv
    assert argv[-5:-1] == ["--purge", "--due", "--report-file", "--lock-fd"] and argv[-1].isdigit() and "--cwd" in argv
    assert sum("背景で起動した" in w for w in warnings) == 1 and sandbox.hub.calls == 0
    assert sandbox.quarantined(list_id).is_file()  # エントリポイントは削除を待たない


@_LEASE
def test_entry_releases_the_lock_when_the_launch_fails(sandbox: Sandbox, monkeypatch: pytest.MonkeyPatch, spawned: Spawned) -> None:  # noqa: F811
    _quarantined(sandbox)
    sandbox.end()
    monkeypatch.setattr(issues_entry, "spawn_purge", Spawned(failing=True))
    warnings: list[str] = []
    issues_entry.drive_entry(sandbox.st, sandbox.root, warnings)
    assert any("起動できなかった" in w for w in warnings)
    monkeypatch.setattr(issues_entry, "spawn_purge", spawned)
    issues_entry.drive_entry(sandbox.st, sandbox.root, warnings)
    assert len(spawned.argv) == 1


def test_entry_launches_nothing_and_reads_no_github_without_lists(sandbox: Sandbox, spawned: Spawned) -> None:  # noqa: F811
    sandbox.end()
    warnings: list[str] = []
    issues_entry.drive_entry(sandbox.st, sandbox.root, warnings)
    assert spawned.argv == [] and warnings == [] and sandbox.hub.calls == 0
    assert not (sandbox.root / ".ndf" / "var" / "issues-lists").exists()


@_LEASE
def test_entry_launches_nothing_when_only_held_rows_remain(sandbox: Sandbox, spawned: Spawned) -> None:  # noqa: F811
    _quarantined(sandbox)
    sandbox.hub.states[7] = "OPEN"
    sandbox.end(purge=True)  # 保留にした行だけが残る
    warnings: list[str] = []
    issues_entry.drive_entry(sandbox.st, sandbox.root, warnings)
    assert spawned.argv == [] and sandbox.hub.calls == 1  # 照会は中止のときの 1 回だけ


@_LEASE
def test_entry_reports_rows_the_background_purge_held(sandbox: Sandbox) -> None:  # noqa: F811
    list_id = _quarantined(sandbox)
    sandbox.end()
    sandbox.hub.states[7] = "OPEN"
    issues_purge.purge(sandbox.st, sandbox.root, sandbox.hub_of, None, report_file=True)  # 背景の処理と同じ打ち方
    code, warnings = _main(sandbox, result.result("progress", "ok", "流した"))
    [line] = [w for w in warnings if "issues/7/memo.md" in w]
    assert code == 0 and str(sandbox.quarantined(list_id)) in line
    assert sandbox.reports() == []  # 届けた報告は消えた


@_LEASE
def test_purge_after_the_end_retries_rows_left_unconfirmed_by_an_earlier_sprint(sandbox: Sandbox) -> None:  # noqa: F811
    list_id = _quarantined(sandbox)
    sandbox.end()
    sandbox.hub.failing = True
    issues_purge.purge(sandbox.st, sandbox.root, sandbox.hub_of, sandbox.sprint)  # 一時的に確かめられなかった
    assert sandbox.quarantined(list_id).is_file()
    sandbox.hub.failing = False
    other = sandbox.new_sprint("s2")
    sandbox.end(other, purge=True)
    assert not sandbox.quarantined(list_id).exists()


# --- 再開のエントリポイントの移行 ------------------------------------------------------------------------------------


def _git(root: Path, *args: str) -> str:
    return git_sandbox.sh(root, *args, strip=True, identity=True)


def _worktree(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, files: dict[str, str]) -> Path:
    git_sandbox.isolate_git(tmp_path, monkeypatch)
    main = tmp_path / "r"
    main.mkdir()
    git_sandbox.sh(main, "init", "-q", "-b", "main")
    files = {".gitignore": ".ndf/\n", "README.md": "x\n", **files}
    for rel, text in files.items():
        (main / rel).parent.mkdir(parents=True, exist_ok=True)
        (main / rel).write_text(text, encoding="utf-8")
    _git(main, "add", "-A")
    _git(main, "commit", "-qm", "docs")
    wt = tmp_path / "wt"
    _git(main, "worktree", "add", "-q", "-b", "feat", str(wt))
    return wt


def _move(
    wt: Path, action: str = "start", warnings: list[str] | None = None, cache: dict[Path, Any] | None = None, machine: str | None = None
) -> Any:
    drive = types.SimpleNamespace(
        st=None, machine_id=machine, cwd=wt, scans={} if cache is None else cache, warnings=warnings if warnings is not None else []
    )
    out = issues_entry.migration_move("progress", {"worktree": str(wt), "issues": [5]}, action, drive)
    if out is not None:
        assert result.errors(out, result.code_for(out)) == [], out
    return out


def test_migration_move_returns_migrate_when_tracked_legacy_files_can_move(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    wt = _worktree(tmp_path, monkeypatch, {"issues/issue-5-plan.md": "plan\n"})
    for action in ("start", "resume"):  # next と work のどちらの手でも通る
        out = _move(wt, action)
        assert out["status"] == "ok" and out["next"]["argv"][-3:] == ["migrate", "--root", str(wt)]


def test_migration_move_does_not_look_on_moves_that_do_not_run_a_stage(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    wt = _worktree(tmp_path, monkeypatch, {"issues/issue-5-plan.md": "plan\n"})
    monkeypatch.setattr(issues_cmd, "needs_scan", lambda _r: pytest.fail("工程を動かさない手で調べた"))
    for action in ("gate", "consume", "complete", "done"):
        assert _move(wt, action) is None


def test_migration_move_skips_ls_files_without_legacy_names(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    wt = _worktree(tmp_path, monkeypatch, {"issues/5/plan.md": "plan\n"})
    monkeypatch.setattr(issues_scan, "_git_entries", lambda *_a, **_k: pytest.fail("git ls-files を起動した"))
    warnings: list[str] = []
    assert _move(wt, warnings=warnings) is None and warnings == []


def test_migration_move_asks_a_human_when_the_sprint_document_awaits_approval(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    wt = _worktree(tmp_path, monkeypatch, {})
    (wt / "issues").mkdir()
    (wt / "issues" / "issue-5-design.md").write_text("draft\n", encoding="utf-8")  # 追跡していない
    out = _move(wt)
    assert (out["status"], out["cause"]["kind"]) == ("stopped", "needs_human")
    assert out["items"][0]["path"] == "issues/issue-5-design.md" and "propose" in out["next"]["argv"]


def test_migration_move_names_the_sprint_in_the_question_it_returns(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    wt = _worktree(tmp_path, monkeypatch, {})
    (wt / "issues").mkdir()
    (wt / "issues" / "issue-5-design.md").write_text("draft\n", encoding="utf-8")
    argv = _move(wt, machine="sprint:m")["next"]["argv"]
    assert argv[argv.index("--machine") + 1] == "sprint:m"  # propose は --machine か NDF_MACHINE_ID でスプリントを受ける


def test_migration_move_plans_with_the_same_approvals_as_migrate(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    wt = _worktree(tmp_path, monkeypatch, {"issues/issue-5-plan.md": "plan\n"})
    seen: list[tuple[Path, Any]] = []
    real = issues_cmd.approvals
    monkeypatch.setattr(
        issues_cmd, "approvals", lambda root, machine=None, opened=None: seen.append((root, machine)) or real(root, machine, opened)
    )
    out = _move(wt, machine="sprint:m")
    assert seen == [(wt, "sprint:m")] and out["next"]["argv"][-2:] == ["--machine", "sprint:m"]


def _planned(reason: str) -> Any:
    return lambda *_a, **_k: {"status": "ok", "items": [{"category": "left", "path": ".ndf/glossary.json", "reason": reason}]}


def test_migration_move_moves_the_settings_alone_and_asks_about_unapproved_settings(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    wt = _worktree(tmp_path, monkeypatch, {"issues/issue-5-plan.md": "plan\n"})
    monkeypatch.setattr(issues_cmd, "migrate", _planned("with_settings"))  # 文書は移し終え、設定だけを書ける
    argv = _move(wt, machine="sprint:m")["next"]["argv"]
    assert "--with-settings" in argv and argv[-2:] == ["--machine", "sprint:m"]
    monkeypatch.setattr(issues_cmd, "migrate", _planned("settings_unapproved"))
    warnings: list[str] = []
    assert _move(wt, warnings=warnings) is None
    assert any("--operation settings" in w and ".ndf/glossary.json" in w for w in warnings)


def test_migration_move_warns_and_continues_for_other_issues_awaiting_approval(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    wt = _worktree(tmp_path, monkeypatch, {})
    (wt / "issues").mkdir()
    (wt / "issues" / "issue-9-design.md").write_text("draft\n", encoding="utf-8")
    (wt / "issues" / "issue-5-telemetry.md").write_text("t\n", encoding="utf-8")  # 種類の表に無い名前はスプリントの文書に当てない
    warnings: list[str] = []
    assert _move(wt, warnings=warnings) is None
    [line] = warnings
    assert "issues/issue-9-design.md" in line and "issues/issue-5-telemetry.md" in line and "propose" in line


def test_migration_move_quotes_the_command_in_warnings_like_next(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """警告のコマンドも next の表示と同じ整形にし、空白を含むパスをそのまま貼り付けて打てる（PR 5403 の r1-15）。"""
    wt = _worktree(tmp_path, monkeypatch, {"issues/issue-5-plan.md": "plan\n"})
    path = "issues/issue-9-a b-design.md"
    monkeypatch.setattr(
        issues_cmd,
        "migrate",
        lambda *_a, **_k: {"status": "ok", "items": [{"category": "left", "path": path, "reason": "awaiting_approval"}]},
    )
    warnings: list[str] = []
    assert _move(wt, warnings=warnings, machine="sprint:m") is None
    [line] = warnings
    command = issues_cmd.propose_command(wt, [path], "sprint:m")
    assert line.endswith(text_view.command_line(command)) and shlex.split(line.rsplit(": ", 1)[1]) == command["argv"]


def test_migration_move_warns_but_continues_when_the_workplace_is_unreadable(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    wt = _worktree(tmp_path, monkeypatch, {"issues/issue-5-plan.md": "plan\n"})

    def broken(_root: Path) -> Any:
        raise issues_scan.ScanError("precondition", "読めない")

    monkeypatch.setattr(issues_cmd, "needs_scan", broken)
    warnings: list[str] = []
    assert _move(wt, warnings=warnings) is None and any("読めない" in w for w in warnings)


def test_migration_move_resumes_an_unfinished_migration_first(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    wt = _worktree(tmp_path, monkeypatch, {"issues/issue-5-plan.md": "plan\n"})

    class Unfinished:  # 段階が built の移行の記録（読み出しを差し替える）
        stage, settings = "built", True

    monkeypatch.setattr(issues_cmd, "load_migrate_record", lambda _root: Unfinished())
    monkeypatch.setattr(issues_cmd, "migrate", lambda *_a, **_k: pytest.fail("続きの前に新しい候補を調べた"))
    out = _move(wt)
    assert out["next"]["argv"][-4:] == ["migrate", "--root", str(wt), "--with-settings"]


def test_migration_move_reads_each_workplace_once_per_drive(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    wt = _worktree(tmp_path, monkeypatch, {"issues/5/plan.md": "plan\n"})
    calls: list[Path] = []
    real = issues_cmd.needs_scan
    monkeypatch.setattr(issues_cmd, "needs_scan", lambda r: calls.append(r) or real(r))
    cache: dict[Path, Any] = {}
    _move(wt, cache=cache)
    _move(wt, cache=cache)
    assert calls == [wt]


def test_has_lists_does_not_create_the_folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    wt = _worktree(tmp_path, monkeypatch, {})
    assert not issues_ask.has_lists(wt) and not (wt / ".ndf").exists()


# --- 承認した文書の同期の部品（未送信の移行） ------------------------------------------------------------------------------


@dataclasses.dataclass(frozen=True)
class _Record:
    """完了した移行の記録のうち、未送信の確かめが読む値。"""

    head: str
    renamed: str
    commit: str
    rewrite_base: str = ""


class _Counting(Git):
    """git の起動を数える。"""

    launches: list[str]

    def attempt(self, *args: str) -> Any:
        self.launches.append(args[0])
        return super().attempt(*args)

    def run_bytes(self, *args: str, stdin: Optional[bytes] = None, codes: Any = (0,)) -> bytes:
        self.launches.append(args[0])
        return super().run_bytes(*args, stdin=stdin, codes=codes)


def _history(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, dict[str, str]]:
    """元の HEAD・送り先が進めたコミット・rebase の前の移行・rebase の後の移行を持つリポジトリ。手元の HEAD は rebase の後の移行。"""
    git_sandbox.isolate_git(tmp_path, monkeypatch)
    root = tmp_path / "r"
    root.mkdir()
    _git(root, "init", "-q", "-b", "main")
    (root / "a.txt").write_text("a\n", encoding="utf-8")
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", "base")
    shas = {"base": _git(root, "rev-parse", "HEAD")}
    _git(root, "checkout", "-q", "-b", "old")
    (root / "m.txt").write_text("m\n", encoding="utf-8")
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", "移行")
    shas["old"] = _git(root, "rev-parse", "HEAD")
    _git(root, "checkout", "-q", "main")
    (root / "else.txt").write_text("x\n", encoding="utf-8")
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", "送り先のほかの変更")
    shas["tip"] = _git(root, "rev-parse", "HEAD")
    _git(root, "cherry-pick", shas["old"])
    shas["new"] = _git(root, "rev-parse", "HEAD")
    return root, shas


def _kept_record(monkeypatch: pytest.MonkeyPatch, first: Any) -> list[Any]:
    """`_done_record` が、最後に保存した記録（無ければ `first`）を返すようにする。保存した記録の一覧を返す。"""
    saved: list[Any] = []
    monkeypatch.setattr(issues_entry, "_done_record", lambda _root: saved[-1] if saved else first)
    monkeypatch.setattr(issues_entry, "save_migrate_record", lambda _root, record: saved.append(record))
    return saved


def _rewrites_pass(monkeypatch: pytest.MonkeyPatch, ok: Any = lambda _commit: True) -> list[str]:
    """名前の変更の確かめを通し、候補の確かめを `ok` が真の候補だけ通す（外れた候補は ScanError）。照らした候補の一覧を返す。"""
    tried: list[str] = []

    def check(_git: Any, _record: Any, _parent: str, commit: str, _rel: str) -> None:
        tried.append(commit)
        if not ok(commit):
            raise issues_scan.ScanError("precondition", "この候補の親では書き換えを求められない")

    renamed: list[Any] = []
    monkeypatch.setattr(issues_entry, "check_renamed", lambda _git, record: renamed.append(record))
    monkeypatch.setattr(issues_entry, "check_rewrite_on", check)
    return tried


def test_unsent_migration_sees_migration_commits_remade_by_a_rebase(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root, shas = _history(tmp_path, monkeypatch)
    saved = _kept_record(monkeypatch, _Record(shas["base"], shas["old"], shas["old"]))
    checked: list[Any] = []
    monkeypatch.setattr(issues_entry, "_verified", lambda _git, _root, record: checked.append(record))  # 照らすと通る
    # 文書が先に届いていても、rebase で作り直した移行のコミットが送り先に無ければ未送信
    assert issues_entry.unsent_migration(Git(root), root, shas["tip"]) is True
    assert checked == [_Record(shas["tip"], shas["new"], shas["new"])] and saved == checked
    # 作り直した移行も送り先に届いていれば、未送信は無い
    assert issues_entry.unsent_migration(Git(root), root, shas["new"]) is False


def test_a_rebased_commit_that_fails_the_check_is_not_taken_as_synced(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # 送り先に無いコミットを移行のコミットと確かめられなければ、同期済みとせず送る側へ進める（送る前の確かめが理由を示して止まる）
    root, shas = _history(tmp_path, monkeypatch)
    monkeypatch.setattr(issues_entry, "_done_record", lambda _root: _Record(shas["base"], shas["old"], shas["old"]))
    monkeypatch.setattr(issues_entry, "_verified", lambda *_a: "移動の組と合わない")
    monkeypatch.setattr(issues_entry, "save_migrate_record", lambda *_a: pytest.fail("照らして通らない記録を書いた"))
    assert issues_entry.unsent_migration(Git(root), root, shas["tip"]) is True
    commits, faults = issues_entry.migration_commits(Git(root), root, shas["tip"], "HEAD")
    assert commits == [] and faults


@dataclasses.dataclass(frozen=True)
class _TwoCommits(_Record):
    """名前の変更と参照の書き換えの 2 つのコミットを持つ移行の記録。"""

    legacy: bool = False
    settings: bool = False
    rewritten: Mapping[str, tuple[str, str, str]] = dataclasses.field(default_factory=lambda: {"m.txt": ("100644", "", "")})


def test_a_rewrite_remade_after_the_rename_arrived_is_recorded_and_unsent(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # 名前の変更だけが先に送り先へ届き、参照の書き換えだけが rebase で作り直されても、移行の全体で照らして未送信と判定し、
    # 作り直した書き換えとその親を記録に残す（送った後の同期も、手元の HEAD の履歴にある記録のコミットとして確かめられる）
    root, shas = _history(tmp_path, monkeypatch)
    saved = _kept_record(monkeypatch, _TwoCommits(shas["base"], shas["tip"], shas["old"]))  # 名前の変更（tip）だけが届いた
    monkeypatch.setattr(issues_entry, "_verified", lambda *_a: None)  # 送った後の記録の確かめは通る
    tried = _rewrites_pass(monkeypatch)
    git = _Counting(root)
    git.launches = []

    assert issues_entry.unsent_migration(git, root, shas["tip"]) is True
    remade = _TwoCommits(shas["base"], shas["tip"], shas["new"], rewrite_base=shas["tip"])
    assert tried == [shas["new"]] and saved == [remade]
    # 送り先に無いコミットの先頭が書き換えなら、送り先に無いコミットとその親を読む 1 回のほかに起動しない（照らす分を除き 4 回）
    assert git.launches == ["cat-file", "rev-list", "rev-list", "rev-list"]
    assert issues_entry.migration_commits(Git(root), root, shas["tip"], "HEAD") == ([shas["tip"], shas["new"]], [])
    # 作り直した書き換えが送り先に届いた後は、未送信は無い
    assert issues_entry.unsent_migration(Git(root), root, shas["new"]) is False


def test_a_rewrite_remade_and_pushed_outside_the_sync_is_found_on_the_destination(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # 案内どおり参照の書き換えを rebase して同期の外で送った後は、送り先に無いコミットが無くても、送り先の履歴から作り直した書き換えを
    # 見つけて照らし、記録を書き換えて送信済みとする
    root, shas = _history(tmp_path, monkeypatch)
    saved = _kept_record(monkeypatch, _TwoCommits(shas["base"], shas["tip"], shas["old"]))
    monkeypatch.setattr(issues_entry, "_verified", lambda *_a: None)  # 送った後の記録の確かめは通る
    tried = _rewrites_pass(monkeypatch)

    assert issues_entry.unsent_migration(Git(root), root, shas["new"]) is False
    assert tried == [shas["new"]]
    assert saved == [_TwoCommits(shas["base"], shas["tip"], shas["new"], rewrite_base=shas["tip"])]
    assert issues_entry.migration_commits(Git(root), root, shas["new"], "HEAD") == ([shas["tip"], shas["new"]], [])


def test_the_rewrite_is_taken_from_the_candidates_that_match_the_expected_rewrite(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # 送り先が書き換えるファイルを先に編集し、その上に参照の書き換えを載せ直して送った後も、期待する書き換えと一致した候補を採る
    root, shas = _history(tmp_path, monkeypatch)
    (root / "m.txt").write_text("書き換え\n", encoding="utf-8")
    _git(root, "commit", "-qam", "載せ直した参照の書き換え")
    rewrite = _git(root, "rev-parse", "HEAD")
    saved = _kept_record(monkeypatch, _TwoCommits(shas["base"], shas["tip"], shas["old"]))
    # 送り先の編集（new）の親では書き換えを求められなくても（ScanError）、その候補の不一致として続く候補を照らす
    tried = _rewrites_pass(monkeypatch, ok=lambda commit: commit == rewrite)

    assert issues_entry.unsent_migration(Git(root), root, rewrite) is False
    assert tried == [shas["new"], rewrite]
    assert saved == [_TwoCommits(shas["base"], shas["tip"], rewrite, rewrite_base=shas["new"])]


def test_a_rewrite_of_a_document_renamed_on_the_destination_is_found_by_its_blob(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # 送り先で文書を改名した後に載せ直した書き換えは、記録のパスに触れなくても、書き換えた後の blob で候補に入り、先に照らす
    root, shas = _history(tmp_path, monkeypatch)
    (root / "m.txt").write_text("送り先の編集\n", encoding="utf-8")
    _git(root, "commit", "-qam", "送り先の編集")
    (root / "moved.md").write_text("書き換えた後\n", encoding="utf-8")
    _git(root, "add", "moved.md")
    _git(root, "commit", "-qm", "改名した文書の上の参照の書き換え")
    rewrite = _git(root, "rev-parse", "HEAD")
    after = _git(root, "rev-parse", "HEAD:moved.md")
    record = _TwoCommits(shas["base"], shas["tip"], shas["old"], rewritten={"m.txt": ("100644", "", after)})
    _kept_record(monkeypatch, record)
    git = _Counting(root)
    git.launches = []
    tried = _rewrites_pass(monkeypatch, ok=lambda commit: commit == rewrite)

    assert issues_entry.unsent_migration(git, root, rewrite) is False
    assert tried == [rewrite]  # 記録のパスに触れただけの候補（new・送り先の編集）より先に照らし、照らすのは 1 回で済む
    assert git.launches.count("log") == 1


def test_an_empty_range_is_not_synced_until_the_rewrite_arrives(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # 名前の変更だけが届いた送り先と同じ HEAD から再開しても（送り先に無いコミットが無い）、参照の書き換えが送り先に無ければ同期済みとしない
    root, shas = _history(tmp_path, monkeypatch)
    _git(root, "reset", "-q", "--hard", shas["tip"])
    monkeypatch.setattr(issues_entry, "_done_record", lambda _root: _TwoCommits(shas["base"], shas["tip"], shas["old"]))
    monkeypatch.setattr(issues_entry, "save_migrate_record", lambda *_a: pytest.fail("確かめていない記録を書いた"))
    _rewrites_pass(monkeypatch)  # 名前の変更の確かめは通す（候補が無いので書き換えは照らさない）
    assert issues_entry.unsent_migration(Git(root), root, shas["tip"]) is True
    commits, faults = issues_entry.migration_commits(Git(root), root, shas["tip"], "HEAD")
    assert commits == [] and faults


def test_migration_commits_shares_the_presence_check_after_a_rebase(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # 記録のコミットが手元の HEAD にそろわないとき、送り先の包含は送り先に無いコミットの範囲から求め、手元にあるかの確かめを繰り返さない
    root, shas = _history(tmp_path, monkeypatch)
    monkeypatch.setattr(issues_entry, "_done_record", lambda _root: _Record(shas["base"], shas["old"], shas["old"]))
    monkeypatch.setattr(issues_entry, "_verified", lambda *_a: "移動の組と合わない")
    git = _Counting(root)
    git.launches = []
    issues_entry.migration_commits(git, root, shas["tip"], "HEAD")
    assert git.launches == ["cat-file", "rev-list", "rev-list"]  # 手元にあるか・手元の HEAD の包含・送り先に無いコミットとその親


def test_unsent_migration_shares_the_presence_check_between_both_sides(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root, shas = _history(tmp_path, monkeypatch)
    monkeypatch.setattr(issues_entry, "_done_record", lambda _root: _Record(shas["tip"], shas["new"], shas["new"]))
    git = _Counting(root)
    git.launches = []
    assert issues_entry.unsent_migration(git, root, shas["tip"]) is True
    assert git.launches == ["cat-file", "rev-list", "rev-list"]  # 手元にあるかは 1 回、手元と送り先に含まれるかを 1 回ずつ
