"""別の接続が書き込みの排他（`BEGIN IMMEDIATE`）を持ったままでも、読むだけのコマンドは `store_busy` にならず結果を返す（#5550 の条件 1〜3）。

競合は本物の接続で作り、対象の接続のロック待ちは 0 にする（`no_lock_wait`）。`BEGIN IMMEDIATE` に戻る回帰は待たずに落ちる。"""

from __future__ import annotations

import functools
import sqlite3
import sys

import pytest
from plan_cli_calls import run_cli as _cli
from plan_cli_calls import write_plan_file as _plan_file
from plan_decls import doc
from plan_decls import decl as _decl
from result_json import last_result

from ndf.core import durable
from ndf.progress import command, run, store
from ndf.progress.lane import launch, liveness
from ndf.progress.plan import keep
from ndf.progress.plan import run as plan_run

pytestmark = pytest.mark.usefixtures("no_lock_wait")


@pytest.fixture
def writer(repo):
    """計画の DB へ別の接続を開き、書き込みの排他を持たせる（接続は終わりに閉じる）。"""
    holders: list[sqlite3.Connection] = []

    def hold() -> None:
        path = durable.prepare_store(command.store_root_of(repo)).root / store.DB_NAME
        conn = sqlite3.connect(path, timeout=0, isolation_level=None)
        conn.execute("BEGIN IMMEDIATE")
        holders.append(conn)

    yield hold
    for conn in holders:
        conn.close()


def _init(capsys, tmp_path) -> str:
    code, out = _cli(capsys, "init", _plan_file(tmp_path / "plan.json", doc(_decl("a", [[1]]), rules=["develop へ出す"])))
    assert code == 0, out
    return out["metrics"]["plan"]


def test_lanes_status_reads_while_another_connection_holds_the_write_lock(repo, capsys, tmp_path, writer, monkeypatch):
    name = _init(capsys, tmp_path)
    # 生死の材料（ラッパーの一覧）は `ndf relay ls` を打たず、同じプロセスの中で空の一覧を返す（DB の読みだけを確かめる）
    monkeypatch.setattr(
        plan_run, "probes", lambda r, n: liveness.Probes(functools.partial(launch.wrapper_name, r, n), lambda: {}, lambda _sid: None)
    )
    writer()
    code, out = _cli(capsys, "status", name)
    assert code == 0 and out["status"] == "ok", out


def test_lanes_wait_reads_while_another_connection_holds_the_write_lock(repo, capsys, tmp_path, writer, monkeypatch):
    name = _init(capsys, tmp_path)
    # 見守りプロセスが居ない結果にして、待ちが最初の読みで返るようにする（DB の読みが排他に止められないことだけを確かめる）
    monkeypatch.setattr(keep, "ensure", lambda *_a, **_k: ("down", None))
    writer()
    code, out = _cli(capsys, "wait", name)
    assert code == 0 and out["status"] == "ok", out


def test_lanes_wait_does_not_open_the_db_again_after_the_wait(repo, capsys, tmp_path, monkeypatch):
    name = _init(capsys, tmp_path)
    monkeypatch.setattr(keep, "ensure", lambda *_a, **_k: ("down", None))
    opened: list[str] = []
    real = store.open_store

    def spy(*a, **k):
        opened.append(sys._getframe(1).f_code.co_name)
        return real(*a, **k)

    monkeypatch.setattr(store, "open_store", spy)
    code, out = _cli(capsys, "wait", name)
    assert code == 0, out
    assert "_ensure_keeper" not in opened


def test_progress_wait_with_timeout_zero_reads_while_another_connection_holds_the_write_lock(repo, st, capsys, writer):
    assert command.main(["new", "s1", "--mode", "standard", "--issues", "5550"]) == 0
    tid = last_result(capsys.readouterr().out)["metrics"]["machine_id"]
    writer()
    out = run.wait(st, tid, 0)
    assert out["status"] != "stopped" or out["cause"]["kind"] != "store_busy", out
