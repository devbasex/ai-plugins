"""`ndf route lint` が作成元を確かめられないファイルを消さず、秘密を含みうる値のキーの無いハッシュを書かない（#5007、PR 5158 のレビュー r5-2・r5-4〜r5-6・r6-1・r7-1・r8-1・r9-6・r9-7）。"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from ndf.core.route import lint, lint_pending, lint_secret
from .test_lint import OWNER, Clock, Script, _left_by, configure, probe_of, run, suite


def stamp(work: SimpleNamespace) -> Path:
    """合格の記録のファイル（キーごとに 1 つ。無ければ存在しないパス）。"""
    found = sorted((work.logs / lint.STAMP_DIR).glob("*.json"))
    return found[0] if found else work.logs / lint.STAMP_DIR / "none.json"


def test_no_unkeyed_hash_of_a_suite_name_or_command_is_written(work, capsys, last_result):
    """suite の名前とコマンドの無鍵のハッシュを、結果・回の写し・合格の記録へ書かない（r5-2）。"""
    configure(work, [suite("lint-pw1", "check --password pw1")])
    code, found = run(work, Script(Clock(), {}), capsys, last_result, lambda _c: "t1")
    assert code == 0
    texts = [
        json.dumps(found),
        Path(work.args.result).read_text(),
        (work.logs / "001" / "lint.json").read_text(),
        stamp(work).read_text(),
    ]
    hashes = [hashlib.sha256(v.encode("utf-8")).hexdigest() for v in ("lint-pw1", "check --password pw1")]
    assert all(h not in t for h in hashes for t in texts)
    assert all("suite_id" not in i for i in found["items"]) and [i["position"] for i in found["items"]] == [1]


def test_the_stamp_key_is_private_and_a_stamp_made_with_another_key_is_not_reused(work, capsys, last_result):
    configure(work, [suite("a")])
    run(work, Script(Clock(), {}), capsys, last_result, lambda _c: "t1")
    key = work.logs / lint_secret.HMAC_KEY_FILE
    assert key.is_file() and key.stat().st_mode & 0o077 == 0
    key.unlink()
    again = Script(Clock(), {})
    code, found = run(work, again, capsys, last_result, lambda _c: "t1")
    assert code == 0 and again.commands == ["run-a"] and found["metrics"]["reused"] is False


def test_a_stamp_key_others_can_read_is_not_used(work, capsys, last_result):
    configure(work, [suite("a")])
    work.logs.mkdir()
    key = work.logs / lint_secret.HMAC_KEY_FILE
    key.write_bytes(b"k" * lint_secret.HMAC_KEY_BYTES)
    key.chmod(0o644)
    run(work, Script(Clock(), {}), capsys, last_result, lambda _c: "t1")
    again = Script(Clock(), {})
    run(work, again, capsys, last_result, lambda _c: "t1")
    assert again.commands == ["run-a"] and not stamp(work).exists() and key.read_bytes() == b"k" * lint_secret.HMAC_KEY_BYTES


def test_a_result_of_another_route_subcommand_is_neither_removed_nor_overwritten(work, capsys, last_result):
    """`--result` に `ndf route repeat` などほかのサブコマンドの結果があれば、消さず置き換えない（r5-4）。"""
    configure(work, [suite("a")])
    out = Path(work.args.result)
    out.parent.mkdir(parents=True)
    other = {"tool": "route", "status": "ok", "summary": "repeat", "items": [], "metrics": {"streak": 1}}
    out.write_text(json.dumps(other))
    script = Script(Clock(), {})
    code, found = run(work, script, capsys, last_result)
    assert code != 0 and found["cause"]["kind"] == "precondition" and script.calls == []
    assert json.loads(out.read_text()) == other


def test_every_result_lint_writes_is_marked_as_lint_s_and_is_replaced_next_time(work, capsys, last_result):
    configure(work, [suite("a")])
    code, found = run(work, Script(Clock(), {"run-a": [1]}), capsys, last_result)
    assert code != 0 and found["metrics"]["lint"] is True
    code, found = run(work, Script(Clock(), {}), capsys, last_result)
    assert code == 0 and found["metrics"]["lint"] is True and json.loads(Path(work.args.result).read_text())["status"] == "ok"


@pytest.mark.parametrize("content", [b"\xe5\x88\xa9\xe7\x94\xa8\xe8\x80\x85\n", b"\xff\xfe\n", b'{"key": 1}\n'])
def test_a_cause_log_that_is_not_ndf_s_is_kept_and_the_pass_is_not_reported(work, capsys, last_result, content):
    """合格でも、NDF の同じ原因の記録と確かめられない `--causes-log`（読めない・形が違う）は消さず、`ok` と言わない（r5-5）。"""
    configure(work, [suite("a")])
    log = Path(work.args.causes_log)
    log.write_bytes(content)
    code, found = run(work, Script(Clock(), {}), capsys, last_result, lambda _c: "t1")
    assert code != 0 and found["cause"]["kind"] == "precondition" and log.read_bytes() == content
    assert not stamp(work).exists()


@pytest.mark.parametrize("content", [b"", b" \n\n"])
def test_an_empty_cause_log_is_kept_and_read_as_no_history(work, capsys, last_result, content):
    """空か空白だけの `--causes-log` は `route repeat` と同じく記録なしとして読み、残したまま合格を出す（r9-7）。"""
    configure(work, [suite("a")])
    log = Path(work.args.causes_log)
    log.write_bytes(content)
    code, found = run(work, Script(Clock(), {}), capsys, last_result, lambda _c: "t1")
    assert code == 0 and found["status"] == "ok" and log.read_bytes() == content
    assert stamp(work).exists()


def test_a_key_half_written_by_a_stopped_run_never_blocks_reuse(work, monkeypatch, capsys, last_result):
    """キーを書く途中で止まった回の仮のファイルは最終名に見えず、次の回が回収してキーを作り直し、合格を使い回す（r9-6）。"""
    configure(work, [suite("a")])
    work.logs.mkdir()
    staging = lint_pending.staging_of(work.logs / lint_secret.HMAC_KEY_FILE)
    staging.mkdir(mode=0o700)
    half = _left_by(work.logs / lint_secret.HMAC_KEY_FILE, 999)
    monkeypatch.setattr(lint_pending, "owner_running", lambda _pid: False)
    run(work, Script(Clock(), {}), capsys, last_result, lambda _c: "t1")
    again = Script(Clock(), {})
    code, found = run(work, again, capsys, last_result, lambda _c: "t1")
    assert code == 0 and again.commands == [] and found["metrics"]["reused"] is True
    assert not half.exists() and len((work.logs / lint_secret.HMAC_KEY_FILE).read_bytes()) == lint_secret.HMAC_KEY_BYTES


def test_a_key_published_by_a_concurrent_run_is_not_replaced(work, monkeypatch):
    """並んで動く回が先にキーを公開していれば、置き換えずにそれを使い、この回の仮のファイルを残さない（r9-6）。"""
    work.logs.mkdir()
    key = work.logs / lint_secret.HMAC_KEY_FILE
    theirs = b"t" * lint_secret.HMAC_KEY_BYTES
    made = lint_pending.temp_for

    def raced(target: Path) -> lint_pending.Pending:
        key.write_bytes(theirs)
        key.chmod(0o600)
        return made(target)

    monkeypatch.setattr(lint_pending, "temp_for", raced)
    assert lint_secret.stamp_secret(work.logs) == theirs and key.read_bytes() == theirs
    assert not lint_pending.staging_of(key).exists()


@pytest.mark.parametrize("content", ["利用者のメモ\n", '{"pgid": 42', '{"pgid": "x"}\n', "[1]\n"])
def test_a_running_file_that_is_not_ndf_s_is_kept_and_stops_the_command(tmp_path, content):
    """`--log-dir` の `running.json` が NDF の追跡の記録と確かめられなければ、消さずに止める（r5-6）。"""
    (tmp_path / "001").mkdir()
    running = tmp_path / "001" / lint.RUNNING_FILE
    running.write_text(content)
    stopped: list[int] = []
    note = lint.stop_leftover(tmp_path, stop=stopped.append, probe=probe_of())
    assert note is not None and str(running) in note and running.read_text() == content and stopped == []


def test_a_running_file_that_is_a_link_is_kept(tmp_path):
    target = tmp_path / "users.json"
    target.write_text(json.dumps({"pgid": 4242, "group_owner": OWNER}))
    (tmp_path / "logs" / "001").mkdir(parents=True)
    (tmp_path / "logs" / "001" / lint.RUNNING_FILE).symlink_to(target)
    stopped: list[int] = []
    assert lint.stop_leftover(tmp_path / "logs", stop=stopped.append, probe=probe_of()) is not None
    assert (tmp_path / "logs" / "001" / lint.RUNNING_FILE).is_symlink() and target.exists() and stopped == []


def test_files_named_like_the_old_journal_or_pending_files_outside_the_staging_directory_are_kept(work, monkeypatch, capsys, last_result):
    """保存先の外のファイルは、名前の形が仮のファイルや旧いジャーナルと同じでも消さない（r6-1・r7-1・r8-1。今の実装で満たす）。"""
    configure(work, [suite("a")])
    monkeypatch.setattr(lint_pending, "owner_running", lambda _pid: False)
    out = Path(work.args.result)
    out.parent.mkdir(parents=True)
    work.logs.mkdir()
    kept = [
        work.logs / ".ndf-lint-pending",
        out.parent / ".ndf-lint-pending",
        work.logs / f"999.abcdefgh{lint_pending.PENDING_SUFFIX}",
        out.parent / f"999.abcdefgh{lint_pending.PENDING_SUFFIX}",
    ]
    for path in kept:
        path.write_text(json.dumps({"path": str(path), "tool": "route"}) + "\n")
    code, _ = run(work, Script(Clock(), {}), capsys, last_result, lambda _c: "t1")
    assert code == 0 and all(p.exists() for p in kept)


def test_reclaim_never_follows_a_link_and_keeps_names_ndf_does_not_make(tmp_path, monkeypatch):
    """回収は保存先の中の、NDF の名前の形の通常のファイルだけ。リンクの保存先・リンクのファイルはたどらない（r8-1。今の実装で満たす）。"""
    out = tmp_path / "result.json"
    monkeypatch.setattr(lint_pending, "owner_running", lambda _pid: False)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir(mode=0o700)
    outside = elsewhere / f"999.x999{lint_pending.PENDING_SUFFIX}"
    outside.write_text("利用者のファイル\n")
    lint_pending.staging_of(out).symlink_to(elsewhere)
    lint_pending.reclaim_stale(out)
    assert outside.exists()
    lint_pending.staging_of(out).unlink()
    staging = lint_pending.staging_of(out)
    staging.mkdir(mode=0o700)
    link = staging / f"998.x998{lint_pending.PENDING_SUFFIX}"
    link.symlink_to(outside)
    other = staging / "notes.txt"
    other.write_text("利用者のメモ\n")
    lint_pending.reclaim_stale(out)
    assert outside.exists() and link.is_symlink() and other.exists()


def test_a_staging_directory_owned_by_someone_else_is_neither_used_nor_cleaned(tmp_path, monkeypatch):
    out = tmp_path / "result.json"
    monkeypatch.setattr(lint_pending, "owner_running", lambda _pid: False)
    staging = lint_pending.staging_of(out)
    staging.mkdir(mode=0o700)
    kept = _left_by(out, 999, "他人のファイル\n")
    real = os.geteuid()
    monkeypatch.setattr(lint_pending.os, "geteuid", lambda: real + 1)
    lint_pending.reclaim_stale(out)
    assert kept.exists()
    with pytest.raises(FileExistsError):
        lint_pending.temp_for(out)
