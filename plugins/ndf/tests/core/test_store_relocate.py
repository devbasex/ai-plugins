"""前のバージョンの記録（`<git の共通ディレクトリ>/ndf/`）の移し替えと読み替え（`ndf.core.store_relocate`。#4244）。"""

from __future__ import annotations

import fcntl
import json
import os
import shutil
import sqlite3
from collections import namedtuple
from pathlib import Path

import pytest

from ndf.core import durable, store_relocate
from ndf.core import durable_locks as locks
from ndf.progress import model, store

SPRINT = ("sprint", "devbasex/ai-plugins", "4244-r1")


class Stopped(BaseException):
    """プロセスがそこで止まったことの代わり（移し替えの後始末を通らない）。"""


@pytest.fixture
def dirs(tmp_path):
    """旧位置 `<共通ディレクトリ>/ndf` と、用意の済んだ移し先 `.ndf/var`。"""
    legacy = tmp_path / "repo" / ".git" / "ndf"
    var_dir = tmp_path / "repo" / ".ndf" / "var"
    legacy.mkdir(parents=True)
    var_dir.mkdir(parents=True)
    (var_dir / ".gitignore").write_text("*\n")
    return legacy, var_dir


@durable.workflow
def _old_move_waiting() -> None:
    """移し替えの前に待ちのまま残る耐久ワークフロー（遅らせてキューへ入れるので、テストの間は流れない）。"""


def _leave_a_pending_run(state: Path) -> None:
    with durable.session(state, "sprint-4244"):
        durable.enqueue(durable.queue("legacy-move"), _old_move_waiting, "wf-sprint-4244", delay_seconds=3600)
    durable.release_store(state)


def _write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _db(path: Path, rows: list[str]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    with conn:
        conn.execute("CREATE TABLE IF NOT EXISTS t (v TEXT)")
        conn.executemany("INSERT INTO t VALUES (?)", [(r,) for r in rows])
    conn.close()
    return path


def _rows(path: Path) -> list[str]:
    conn = sqlite3.connect(path)
    try:
        return [v for (v,) in conn.execute("SELECT v FROM t ORDER BY rowid")]
    finally:
        conn.close()


def _old_state(legacy: Path) -> Path:
    """前のバージョンの形の小さな `state/`。"""
    state = legacy / "state"
    _write(state / "format.json", '{"format": 2}\n')
    _db(state / "progress.sqlite", ["a", "b"])
    _db(state / "dbos" / "run-1.sqlite", ["c"])
    _write(state / "progress-work" / "x" / "values.json", '{"n": 1}')
    return state


def _read_machine(state: Path) -> tuple:
    durable.prepare_store(state)
    try:
        with store.open_store(store.default_url(state), state) as opened, store.transaction(opened) as conn:
            tid = model.machine_id(*SPRINT)
            return store.read_machine(conn, tid)["name"], store.read_events(conn, tid)
    finally:
        durable.release_store(state)


def _pending_runs(state: Path) -> list[tuple]:
    return [(r.workflow_id, r.status, r.run_name) for r in durable.pending(state)]


def test_a_running_sprint_reads_the_same_after_the_move_and_can_go_on(dirs):
    legacy, var_dir = dirs
    state = legacy / "state"
    durable.prepare_store(state)
    with store.open_store(store.default_url(state), state) as opened, store.transaction(opened) as conn:
        store.create_machine(conn, SPRINT, None, {"stages": []}, [])
    durable.release_store(state)
    _leave_a_pending_run(state)
    before = _read_machine(state), _pending_runs(state)
    assert before[1]  # 途中の耐久ワークフローがある
    assert store_relocate.pending(legacy)

    assert store_relocate.migrate(legacy, var_dir) == ("state",)

    new = var_dir / "state"
    assert (_read_machine(new), _pending_runs(new)) == before
    assert store_relocate.moved(legacy) and not store_relocate.pending(legacy)
    marker = json.loads((state / "format.json").read_text())
    assert marker == {"format": 100, "moved_to": str(new.resolve())}
    assert os.listdir(state) == ["format.json"]
    assert not list(legacy.glob("*.removing")) and not list(var_dir.glob("*.migrating"))
    # 前のバージョンは目印の番号で止まり、旧位置に保存先を作り直せない
    with pytest.raises(durable.StoreFormatNewer):
        durable.prepare_store(state)
    # 次の工程へ進められる（移した先へ書ける）
    durable.prepare_store(new)
    try:
        with store.open_store(store.default_url(new), new) as opened, store.transaction(opened) as conn:
            store.create_machine(conn, ("sprint", SPRINT[1], "next"), None, None, [])
    finally:
        durable.release_store(new)


def test_all_four_targets_move_with_the_same_contents_and_report_one_line(dirs, capsys):
    legacy, var_dir = dirs
    state = _old_state(legacy)
    odd = {
        "progress-work/x/uv.lock": "lock",
        "progress-work/x/plan.lock": "p",
        "dbos/run-1.lock": '{"host": "h", "pid": 1}',
        "dbos/broken/run-2.sqlite": "壊れた DB",
        "backup/progress-1.sqlite": "バックアップはそのまま写す",
    }
    for rel, text in odd.items():
        _write(state / rel, text)
    os.chmod(state / "progress.sqlite", 0o600)
    _write(legacy / "worktree-registry.json", "{}")
    trash = legacy / "worktree-trash"
    kept = {"b/uv.lock": "u", "b/data.sqlite": "DB でない", "b/app-wal": "w", "b/.env": "e"}
    for rel, text in kept.items():
        _write(trash / rel, text)
    _write(trash / "b" / "ro" / "f", "r")
    os.chmod(trash / "b" / "ro", 0o500)
    links = {"dir-link": "b", "relative": "b/.env", "broken": "/nowhere/at/all"}
    for name, target in links.items():
        os.symlink(target, trash / name)
    os.chmod(trash, 0o755)
    _write(legacy / "release-record" / "12.json", "{}")

    assert store_relocate.migrate(legacy, var_dir) == store_relocate.TARGETS

    for rel, text in odd.items():
        assert (var_dir / "state" / rel).read_text(encoding="utf-8") == text
    assert (var_dir / "state" / "progress.sqlite").stat().st_mode & 0o777 == 0o600
    assert _rows(var_dir / "state" / "progress.sqlite") == ["a", "b"]
    moved_trash = var_dir / "worktree-trash"
    assert moved_trash.stat().st_mode & 0o777 == 0o700
    for rel, text in kept.items():
        assert (moved_trash / rel).read_text(encoding="utf-8") == text
    assert {n: os.readlink(moved_trash / n) for n in links} == links
    assert all((moved_trash / n).is_symlink() for n in links)
    assert (var_dir / "worktree-registry.json").read_text() == "{}"
    assert (var_dir / "release-record" / "12.json").read_text() == "{}"
    assert sorted(os.listdir(legacy)) == ["state", "state.lock", "worktree-registry.json.lock"]
    err = capsys.readouterr().err.splitlines()
    assert len(err) == 1 and str(var_dir) in err[0] and "worktree-trash" in err[0]
    os.chmod(moved_trash / "b" / "ro", 0o700)


def test_a_database_left_with_a_wal_moves_with_its_rows(dirs):
    legacy, var_dir = dirs
    path = _old_state(legacy) / "progress.sqlite"
    writer = sqlite3.connect(path)
    writer.execute("PRAGMA journal_mode=WAL")
    writer.execute("PRAGMA wal_autocheckpoint=0")
    with writer:
        writer.execute("INSERT INTO t VALUES ('in-wal')")
    try:
        assert Path(f"{path}-wal").stat().st_size > 0
        store_relocate.migrate(legacy, var_dir)
    finally:
        writer.close()
    assert _rows(var_dir / "state" / "progress.sqlite") == ["a", "b", "in-wal"]


def test_a_state_without_the_progress_database_moves(dirs):
    legacy, var_dir = dirs
    _write(legacy / "state" / "progress-work" / "log", "l")
    assert store_relocate.migrate(legacy, var_dir) == ("state",)
    assert (var_dir / "state" / "progress-work" / "log").read_text() == "l"


@pytest.mark.parametrize("make", ["nothing", "empty-state", "marker"])
def test_nothing_to_move_creates_and_locks_nothing(dirs, make):
    legacy, var_dir = dirs
    if make != "nothing":
        (legacy / "state").mkdir()
    if make == "marker":
        _write(legacy / "state" / "format.json", '{"format": 100, "moved_to": "/x"}')
    before = sorted(p.name for p in legacy.rglob("*"))
    assert not store_relocate.pending(legacy)
    assert store_relocate.migrate(legacy, var_dir) == ()
    assert sorted(p.name for p in legacy.rglob("*")) == before
    assert os.listdir(var_dir) == [".gitignore"]


@pytest.mark.parametrize("body, expected", [('{"format": 100, "moved_to": "/x"}', True), ('{"format": 2}', False), ("{壊れた", False)])
def test_moved_reads_the_marker(dirs, body, expected):
    legacy, _ = dirs
    assert not store_relocate.moved(legacy)
    _write(legacy / "state" / "format.json", body)
    assert store_relocate.moved(legacy) is expected


# --- 中断と再開 -----------------------------------------------------------------------------


def _stop(*_args, **_kwargs):
    raise Stopped


def _stop_on_rename(monkeypatch, matches):
    real = os.rename
    monkeypatch.setattr(os, "rename", lambda src, dst: _stop() if matches(Path(src), Path(dst)) else real(src, dst))


@pytest.mark.parametrize("point", ["copy", "verify", "before-final-rename"])
def test_stopping_before_the_final_name_keeps_the_source_and_a_rerun_finishes(dirs, monkeypatch, point):
    legacy, var_dir = dirs
    state = _old_state(legacy)
    with monkeypatch.context() as patch:
        if point == "copy":
            patch.setattr(shutil, "copytree", lambda src, dst, **_k: (Path(dst).mkdir(), _stop()))
        elif point == "verify":
            patch.setattr(store_relocate, "_difference", _stop)
        else:
            _stop_on_rename(patch, lambda src, _dst: src.name == "state.migrating")
        with pytest.raises(Stopped):
            store_relocate.migrate(legacy, var_dir)
    assert _rows(state / "progress.sqlite") == ["a", "b"]
    assert not (var_dir / "state").exists() and (var_dir / "state.migrating").exists()

    assert store_relocate.migrate(legacy, var_dir) == ("state",)
    assert _rows(var_dir / "state" / "progress.sqlite") == ["a", "b"]
    assert not (var_dir / "state.migrating").exists() and store_relocate.moved(legacy)


def test_stopping_after_the_final_rename_resumes_by_removing_the_source(dirs, monkeypatch):
    legacy, var_dir = dirs
    state = _old_state(legacy)
    with monkeypatch.context() as patch:
        _stop_on_rename(patch, lambda src, _dst: src == state)
        with pytest.raises(Stopped):
            store_relocate.migrate(legacy, var_dir)
    assert state.exists() and (var_dir / "state").exists()

    assert store_relocate.migrate(legacy, var_dir) == ("state",)
    assert os.listdir(state) == ["format.json"] and store_relocate.moved(legacy)


@pytest.mark.parametrize("point", ["before-marker", "mid-delete"])
def test_stopping_while_removing_the_source_is_finished_by_a_rerun(dirs, monkeypatch, point):
    legacy, var_dir = dirs
    _old_state(legacy)
    _write(legacy / "worktree-registry.json", "{}")
    removing = legacy / "state.removing"

    def partial(path, *_args, **_kwargs):
        (Path(path) / "progress.sqlite").unlink()
        _stop()

    with monkeypatch.context() as patch:
        if point == "before-marker":
            patch.setattr(store_relocate, "_write_marker", _stop)
        else:
            patch.setattr(shutil, "rmtree", partial)
        with pytest.raises(Stopped):
            store_relocate.migrate(legacy, var_dir)
    assert removing.exists() and store_relocate.pending(legacy)

    # state の削除を続け、残りの対象も移る
    assert store_relocate.migrate(legacy, var_dir) == ("worktree-registry.json",)
    assert not removing.exists() and store_relocate.moved(legacy)
    assert _rows(var_dir / "state" / "progress.sqlite") == ["a", "b"]


def test_a_leftover_removing_alone_is_swept(dirs):
    legacy, var_dir = dirs
    _write(legacy / "release-record.removing" / "1.json", "{}")
    assert store_relocate.pending(legacy)
    assert store_relocate.migrate(legacy, var_dir) == ()
    assert not (legacy / "release-record.removing").exists()


# --- 検証 -----------------------------------------------------------------------------------


def _tamper_copy(monkeypatch, change):
    real = store_relocate._copy

    def copy(src, dst, name):
        real(src, dst, name)
        change(Path(dst))

    monkeypatch.setattr(store_relocate, "_copy", copy)


def _sql(path: Path, statement: str) -> None:
    conn = sqlite3.connect(path)
    with conn:
        conn.execute(statement)
    conn.close()


@pytest.mark.parametrize(
    "change, named",
    [
        (lambda dst: _sql(dst / "progress.sqlite", "DELETE FROM t WHERE v = 'a'"), "progress.sqlite"),
        (lambda dst: _sql(dst / "dbos" / "run-1.sqlite", "UPDATE t SET v = 'z'"), "dbos/run-1.sqlite"),
        (lambda dst: (dst / "progress-work" / "x" / "values.json").write_text('{"n": 2}'), "progress-work/x/values.json"),
        (lambda dst: (dst / "format.json").unlink(), "format.json"),
    ],
    ids=["row-removed", "row-changed", "same-size-file", "file-missing"],
)
def test_a_copy_that_differs_is_discarded_and_the_source_stays(dirs, monkeypatch, change, named):
    legacy, var_dir = dirs
    state = _old_state(legacy)
    _tamper_copy(monkeypatch, change)
    with pytest.raises(store_relocate.LegacyError) as err:
        store_relocate.migrate(legacy, var_dir)
    assert named in str(err.value)
    assert _rows(state / "progress.sqlite") == ["a", "b"] and not store_relocate.moved(legacy)
    assert os.listdir(var_dir) == [".gitignore"]


@pytest.mark.parametrize("failure", ["not-a-database", "os-error"])
def test_a_failed_copy_is_discarded_and_the_source_stays(dirs, monkeypatch, failure):
    legacy, var_dir = dirs
    state = _old_state(legacy)
    if failure == "not-a-database":
        (state / "progress.sqlite").write_bytes(b"not a database" * 100)
    else:

        def full(src, dst, **_kwargs):
            Path(dst).mkdir()
            raise OSError("空きが無い")

        monkeypatch.setattr(shutil, "copytree", full)
    with pytest.raises(store_relocate.LegacyError) as err:
        store_relocate.migrate(legacy, var_dir)
    assert state in err.value.paths
    assert (state / "progress.sqlite").exists() and os.listdir(var_dir) == [".gitignore"]


@pytest.mark.parametrize("differs", ["same-size-file", "database-row"])
def test_both_sides_with_different_contents_stop_and_keep_both(dirs, differs):
    legacy, var_dir = dirs
    state = _old_state(legacy)
    new = var_dir / "state"
    shutil.copytree(state, new)
    if differs == "same-size-file":
        (new / "progress-work" / "x" / "values.json").write_text('{"n": 2}')
    else:
        _sql(new / "progress.sqlite", "UPDATE t SET v = 'z' WHERE v = 'a'")
    with pytest.raises(store_relocate.LegacyError) as err:
        store_relocate.migrate(legacy, var_dir)
    assert err.value.paths == (state, new)
    assert _rows(state / "progress.sqlite") == ["a", "b"] and new.exists()


# --- 前のバージョンの書き込み ---------------------------------------------------------------


@pytest.mark.parametrize("name", ["worktree-registry.json", "worktree-trash", "release-record"])
def test_what_an_old_session_writes_during_the_move_is_not_deleted(dirs, monkeypatch, name):
    legacy, var_dir = dirs
    single = name.endswith(".json")
    written = legacy / name if single else legacy / name / "late" / ".env"
    _write(legacy / name if single else legacy / name / "b" / "f", "before")
    # 比べを通った直後に、前のバージョンが旧位置へ書く
    real = store_relocate._difference

    def difference(source, copied, target):
        found = real(source, copied, target)
        _write(written, "late")
        return found

    with monkeypatch.context() as patch:
        patch.setattr(store_relocate, "_difference", difference)
        assert store_relocate.migrate(legacy, var_dir) == (name,)

    assert written.read_text() == "late"
    with pytest.raises(store_relocate.LegacyError):
        store_relocate.migrate(legacy, var_dir)
    assert written.read_text() == "late"


def test_stopping_with_a_detached_source_is_finished_by_a_rerun(dirs, monkeypatch):
    legacy, var_dir = dirs
    _write(legacy / "worktree-trash" / "b" / ".env", "e")
    with monkeypatch.context() as patch:
        patch.setattr(store_relocate, "_difference", _stop)
        with pytest.raises(Stopped):
            store_relocate.migrate(legacy, var_dir)
    assert (legacy / "worktree-trash.moving" / "b" / ".env").exists() and store_relocate.pending(legacy)

    assert store_relocate.migrate(legacy, var_dir) == ("worktree-trash",)
    assert (var_dir / "worktree-trash" / "b" / ".env").read_text() == "e"
    assert os.listdir(legacy) == ["state.lock"]


def test_a_failed_move_puts_the_detached_source_back(dirs, monkeypatch):
    legacy, var_dir = dirs
    _write(legacy / "release-record" / "1.json", "{}")
    _tamper_copy(monkeypatch, lambda dst: (dst / "1.json").unlink())
    with pytest.raises(store_relocate.LegacyError) as err:
        store_relocate.migrate(legacy, var_dir)
    assert err.value.paths == (legacy / "release-record",)
    assert (legacy / "release-record" / "1.json").read_text() == "{}"
    assert not (legacy / "release-record.moving").exists()


def test_the_registry_lock_held_by_an_old_session_stops_the_move(dirs, clock):
    legacy, var_dir = dirs
    _write(legacy / "worktree-registry.json", "{}")
    with open(legacy / "worktree-registry.json.lock", "a") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        with pytest.raises(store_relocate.LegacyError):
            store_relocate.migrate(legacy, var_dir)
    assert (legacy / "worktree-registry.json").read_text() == "{}"
    assert os.listdir(var_dir) == [".gitignore"]


# --- 排他 -----------------------------------------------------------------------------------


@pytest.fixture
def old_session(dirs):
    """前のバージョンのセッションが共有で持つ旧 `state.lock`。"""
    legacy, var_dir = dirs
    _old_state(legacy)
    _write(var_dir / "state.migrating" / "half", "h")
    with open(legacy / "state.lock", "a") as handle:
        fcntl.flock(handle, fcntl.LOCK_SH)
        yield handle


def test_a_lock_held_past_the_limit_stops_without_touching_anything(dirs, old_session, clock):
    legacy, var_dir = dirs
    started = clock.now
    with pytest.raises(store_relocate.LegacyError) as err:
        store_relocate.migrate(legacy, var_dir)
    assert clock.now - started >= locks.lock_wait_seconds()
    assert err.value.paths == (legacy / "state.lock",) and "オーナー" in str(err.value)
    assert (var_dir / "state.migrating" / "half").exists()
    assert _rows(legacy / "state" / "progress.sqlite") == ["a", "b"] and not (var_dir / "state").exists()


def test_a_lock_released_while_waiting_lets_the_move_go_on(dirs, old_session, clock):
    legacy, var_dir = dirs
    clock.on_sleep = lambda: fcntl.flock(old_session, fcntl.LOCK_UN)
    assert store_relocate.migrate(legacy, var_dir) == ("state",)
    assert clock.sleeps and not (var_dir / "state.migrating").exists()


def test_the_move_holds_the_lock_while_it_copies(dirs, monkeypatch):
    legacy, var_dir = dirs
    _old_state(legacy)
    taken = []

    def probe(_dst):
        with open(legacy / "state.lock", "a") as other:
            taken.append(locks.try_flock(other, fcntl.LOCK_SH))

    _tamper_copy(monkeypatch, probe)
    store_relocate.migrate(legacy, var_dir)
    assert taken == [False]


# --- 読み替え -------------------------------------------------------------------------------

PAIR = store_relocate.Pair(old="/r/.git/ndf/state", new="/r/.ndf/var/state")
Call = namedtuple("Call", "path count")


def test_relocate_replaces_the_old_path_in_nested_values_and_original_restores_it():
    value = {
        "url": "sqlite:////r/.git/ndf/state/progress.sqlite",
        "root": "/r/.git/ndf/state",
        "steps": [{"run": "ndf plan next --state-dir /r/.git/ndf/state/progress-work/a '/r/.git/ndf/state'"}],
        "pair": ("/r/.git/ndf/state/x", 3, None),
        "call": Call("/r/.git/ndf/state\n次", 1),
    }
    got = store_relocate.relocate(value, PAIR)
    assert got == {
        "url": "sqlite:////r/.ndf/var/state/progress.sqlite",
        "root": "/r/.ndf/var/state",
        "steps": [{"run": "ndf plan next --state-dir /r/.ndf/var/state/progress-work/a '/r/.ndf/var/state'"}],
        "pair": ("/r/.ndf/var/state/x", 3, None),
        "call": Call("/r/.ndf/var/state\n次", 1),
    }
    assert type(got["call"]) is Call and value["root"] == PAIR.old
    assert store_relocate.original(got, PAIR) == value


@pytest.mark.parametrize("suffix", [".lock", ".v10-x", "-old", "_2", "2"])
def test_relocate_leaves_names_that_only_start_with_the_path(suffix):
    for fn, text in ((store_relocate.relocate, PAIR.old + suffix), (store_relocate.original, PAIR.new + suffix)):
        value = {"a": [text, (text,)], "n": 1}
        assert fn(value, PAIR) is value


@pytest.mark.parametrize("value", [3, None, 1.5, True, "", []])
def test_relocate_returns_other_values_as_they_are(value):
    assert store_relocate.relocate(value, PAIR) is value
    assert store_relocate.original(value, PAIR) is value
