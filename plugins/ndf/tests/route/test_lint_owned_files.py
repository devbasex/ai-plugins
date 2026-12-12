"""`ndf route lint` が作成元を確かめられないファイルを消さず、秘密を含みうる値のキーの無いハッシュを書かない（#5007、PR 5158 のレビュー r5-2・r5-4〜r5-6・r6-1・r7-1・r8-1・r9-6・r9-7）。"""

from __future__ import annotations

import hashlib
import json
import os
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import psutil
import pytest

from ndf.core.route import lint, lint_group, lint_pending, lint_secret
from .test_lint import OWNER, Clock, Script, _left_by, configure, made, probe_of, run, suite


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
    made(tmp_path / "001")
    running = tmp_path / "001" / lint.RUNNING_FILE
    running.write_text(content)
    stopped: list[int] = []
    note = lint.stop_leftover(tmp_path, cwd=tmp_path, stop=stopped.append, probe=probe_of())
    assert note is not None and str(running) in note and running.read_text() == content and stopped == []


def test_a_running_file_that_is_a_link_is_kept(tmp_path):
    target = tmp_path / "users.json"
    target.write_text(json.dumps({"pgid": 4242, "group_owner": OWNER}))
    made(tmp_path / "logs" / "001")
    (tmp_path / "logs" / "001" / lint.RUNNING_FILE).symlink_to(target)
    stopped: list[int] = []
    assert lint.stop_leftover(tmp_path / "logs", cwd=tmp_path, stop=stopped.append, probe=probe_of()) is not None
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


def _record(path: Path, cwd: Path, **more: object) -> Path:
    body = {"pgid": 4242, "group_owner": OWNER, "owner": {"cwd": str(cwd.resolve()), "pid": 1, "start": "x"}, **more}
    path.write_text(json.dumps(body))
    return path


def test_a_record_in_a_directory_ndf_did_not_make_is_never_used_to_stop_a_group(tmp_path):
    """`RUN_MARK` の無い番号のディレクトリと、ディレクトリへのリンクの中の記録は、形が同じでも読まない。"""
    logs, elsewhere = tmp_path / "logs", tmp_path / "elsewhere"
    (logs / "001").mkdir(parents=True)
    made(elsewhere)
    (logs / "002").symlink_to(elsewhere)
    kept = [_record(logs / "001" / lint.RUNNING_FILE, tmp_path), _record(elsewhere / lint.RUNNING_FILE, tmp_path)]
    stopped: list[int] = []
    assert lint.stop_leftover(logs, cwd=tmp_path, stop=stopped.append, probe=probe_of()) is None
    assert stopped == [] and all(p.exists() for p in kept)


@pytest.mark.parametrize("owner", [None, {"pid": 1, "start": "x"}])
def test_a_record_without_an_owner_is_kept_and_never_stopped(tmp_path, owner):
    made(tmp_path / "001")
    running = _record(tmp_path / "001" / lint.RUNNING_FILE, tmp_path, owner=owner)
    stopped: list[int] = []
    assert lint.stop_leftover(tmp_path, cwd=tmp_path, stop=stopped.append, probe=probe_of()) is not None
    assert stopped == [] and running.exists()


def test_a_group_whose_parent_cannot_be_confirmed_to_have_ended_is_not_stopped(tmp_path):
    made(tmp_path / "001")
    running = _record(tmp_path / "001" / lint.RUNNING_FILE, tmp_path, owner={"cwd": str(tmp_path.resolve()), "pid": 1, "start": None})
    stopped: list[int] = []
    unsure = replace(probe_of(), parent=lint_group.parent_running)
    assert lint.stop_leftover(tmp_path, cwd=tmp_path, stop=stopped.append, probe=unsure) is not None
    assert stopped == [] and running.exists()


def test_the_old_version_s_record_blocks_until_its_group_is_gone(tmp_path):
    """旧版が `--log-dir` の直下に残した記録は、組が残る間は止めず消さずに理由を返し、組が無くなれば消す。"""
    old = tmp_path / lint.RUNNING_FILE
    old.write_text(json.dumps({"pgid": 4242, "group_owner": OWNER}))
    stopped: list[int] = []
    note = lint.stop_leftover(tmp_path, cwd=tmp_path, stop=stopped.append, probe=probe_of())
    assert note is not None and str(old) in note and old.exists() and stopped == []
    assert lint.stop_leftover(tmp_path, cwd=tmp_path, stop=stopped.append, probe=probe_of(alive=False)) is None
    assert not old.exists() and stopped == []


def test_a_run_whose_group_may_remain_is_not_pruned(tmp_path, monkeypatch):
    made(tmp_path / "001")
    _record(tmp_path / "001" / lint.RUNNING_FILE, tmp_path / "other")
    assert lint.run_protected(tmp_path / "001", probe_of()) is True
    assert lint.run_protected(tmp_path / "001", probe_of(alive=False)) is False
    monkeypatch.setattr(lint, "run_protected", lambda path: lint_group.run_protected(path, probe_of()))
    lint.prune_runs(tmp_path, [], limit=None)
    assert (tmp_path / "001" / lint.RUNNING_FILE).exists()


def test_a_json_that_only_looks_like_a_stamp_is_neither_counted_nor_pruned(work, capsys, last_result):
    """合格の記録と同じ形でも、ファイル名が中身のキーと合わない JSON は利用者のものとして残す。"""
    configure(work, [suite("a")])
    run(work, Script(Clock(), {}), capsys, last_result, lambda _c: "t1")
    ours = stamp(work)
    users = [ours.with_name(f"notes-{n}.json") for n in range(lint.keep_runs() + 1)]
    for path in users:
        path.write_text(ours.read_text().replace(str(work.logs), str(work.root / "gone")))
    lint.prune_runs(work.logs, [], limit=None)
    assert ours.exists() and all(p.exists() for p in users)


def test_a_linked_stamp_directory_is_neither_read_nor_written_nor_pruned(work, tmp_path, capsys, last_result):
    configure(work, [suite("a")])
    run(work, Script(Clock(), {}), capsys, last_result, lambda _c: "t1")
    elsewhere = tmp_path / "elsewhere"
    (work.logs / lint.STAMP_DIR).rename(elsewhere)
    (work.logs / lint.STAMP_DIR).symlink_to(elsewhere)
    before = {p.name: p.read_text() for p in elsewhere.iterdir()}
    for tree in ("t1", "t2"):
        script = Script(Clock(), {})
        code, _ = run(work, script, capsys, last_result, lambda _c, t=tree: t)
        assert code == 0 and script.commands == ["run-a"]
    assert {p.name: p.read_text() for p in elsewhere.iterdir()} == before


def test_a_pass_under_another_environment_policy_is_not_reused(work, capsys, last_result):
    """渡してよい環境変数の設定が変われば、前の合格を使わず実行し直す。"""
    configure(work, [suite("a")])
    run(work, Script(Clock(), {}), capsys, last_result, lambda _c: "t1")
    script = Script(Clock(), {})
    lint.cmd_lint(work.args, runner=script, clock=script.clock, probe=lambda _c: "t1", allow=lambda _c: ("EXTRA",))
    assert script.commands == ["run-a"]
    assert lint.env_policy(("A", "B")) == lint.env_policy(("B", "A", "A")) != lint.env_policy(())


def _leftover(tmp_path: Path) -> Path:
    made(tmp_path / "001")
    return _record(tmp_path / "001" / lint.RUNNING_FILE, tmp_path)


def test_a_group_that_can_no_longer_be_confirmed_right_before_stopping_blocks(tmp_path):
    """調べた後、止める直前の確かめで分からなくなった組は、止めず記録を残し、起動してはいけない理由を返す。"""
    running = _leftover(tmp_path)
    starts = iter([OWNER["start"], OWNER["start"]])  # 調べる 2 回だけ読め、止める直前には読めない
    unsure = replace(probe_of(), start=lambda _p: next(starts, lint.UNREADABLE))
    stopped: list[int] = []
    note = lint.stop_leftover(tmp_path, cwd=tmp_path, stop=stopped.append, probe=unsure)
    assert note is not None and "4242" in note and stopped == [] and running.exists()
    assert [p.name for p in lint.owned_run_dirs(tmp_path)] == ["001"]  # 登録に使った空の回は残らない


def test_a_group_is_neither_signalled_without_time_left_nor_forgotten_when_it_survives(tmp_path):
    running = _leftover(tmp_path)
    stopped: list[int] = []
    note = lint.stop_leftover(tmp_path, cwd=tmp_path, left=lambda: 0.0, stop=stopped.append, probe=probe_of())
    assert note is not None and stopped == [] and running.exists()
    note = lint.stop_leftover(tmp_path, cwd=tmp_path, stop=lambda _p: False, probe=probe_of())
    assert note is not None and running.exists()


def test_only_the_registered_run_stops_the_leftover(tmp_path):
    """suite を打たない回収でも作業場所を登録してから止めるので、並んだ起動は同じ組へ二重に送らない。"""
    running = _leftover(tmp_path)
    second: list[object] = []
    signalled: list[int] = []

    def stop(pgid: int) -> None:
        signalled.append(pgid)
        second.append(lint.stop_leftover(tmp_path, cwd=tmp_path, stop=signalled.append, probe=replace(probe_of(), parent=alive)))

    def alive(owner: object) -> bool:
        return isinstance(owner, dict) and owner.get("pid") == os.getpid()

    assert lint.stop_leftover(tmp_path, cwd=tmp_path, stop=stop, probe=replace(probe_of(), parent=alive)) is None
    assert signalled == [4242] and second[0] is not None and not running.exists()


@pytest.mark.parametrize("stopped", [True, False])
def test_a_run_number_reused_after_the_reclaim_keeps_its_registration(tmp_path, monkeypatch, stopped):
    """回収に使ったディレクトリを消した直後に別の起動が同じ番号を使っても、その登録を消さない（回収の成否によらない）。"""
    _leftover(tmp_path)
    remove = lint.shutil.rmtree
    reused: list[Path] = []

    def removed_then_reused(path: Path, **kwargs: bool) -> None:
        remove(path, **kwargs)
        made(path)
        (path / lint_group.ACTIVE_FILE).touch()
        reused.append(path)

    monkeypatch.setattr(lint.shutil, "rmtree", removed_then_reused)
    note = lint.stop_leftover(tmp_path, cwd=tmp_path, stop=lambda _p: stopped, probe=probe_of())
    assert (note is None) is stopped
    assert [p.name for p in reused] == ["002"] and (reused[0] / lint_group.ACTIVE_FILE).exists()


@pytest.mark.parametrize(
    ("status", "remains"),
    [
        (psutil.AccessDenied(7), True),
        (PermissionError(), True),
        (psutil.NoSuchProcess(7), False),
        (psutil.STATUS_ZOMBIE, False),
        (psutil.STATUS_SLEEPING, True),
    ],
)
def test_a_member_whose_status_cannot_be_read_counts_as_remaining(monkeypatch, status, remains):
    def read() -> str:
        if isinstance(status, Exception):
            raise status
        return status

    monkeypatch.setattr(lint_group.process_group, "group_alive", lambda _p: True)
    monkeypatch.setattr(lint_group.os, "getpgid", lambda _p: 4242)
    monkeypatch.setattr(lint_group.psutil, "process_iter", lambda: [SimpleNamespace(pid=7, status=read)])
    assert lint_group._members_remain(4242) is remains


def test_the_wait_for_a_stopped_group_does_not_pass_the_deadline(monkeypatch):
    """止めた組の終わりを待つ間隔を、期限までの残り時間に縮める。"""
    now, naps = [0.0], []

    def sleep(seconds: float) -> None:
        naps.append(seconds)
        now[0] += seconds

    monkeypatch.setattr(lint_group, "time", SimpleNamespace(monotonic=lambda: now[0], sleep=sleep))
    monkeypatch.setattr(lint_group.process_group, "stop_detached_group", lambda _p, **_k: None)
    monkeypatch.setattr(lint_group, "_members_remain", lambda _p: True)
    left = lint_group.limits.value(lint_group.process_group.STOP_TREE, "interval") / 2
    assert lint_group._stop_confirmed(4242, lambda: left - now[0]) is False
    assert naps == [left]
