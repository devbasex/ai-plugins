"""前のバージョンの保存先（`.git/ndf/state`）に作ったスプリントを、移し替えの後の `ndf progress` で読む（#4244）。"""

from __future__ import annotations

import subprocess
from pathlib import Path

from ndf.core import durable, places
from ndf.progress import command, model, store
from ndf.progress.gate import finishing


def _run(capsys, last_result, *argv: str) -> tuple[int, dict]:
    code = finishing.main(list(argv))
    return code, last_result(capsys.readouterr().out)


def test_a_sprint_recorded_by_the_previous_version_reads_the_same_after_the_move(repo, capsys, monkeypatch, last_result):
    """入れ替えの前に始めたスプリントが同じ状態で読め、先へ進められる。旧位置に残るのは目印だけである。"""
    old = repo.resolve() / ".git" / "ndf" / "state"
    with monkeypatch.context() as previous:
        previous.setattr(command, "store_root_of", lambda _cwd: old)
        previous.setattr(places, "read_pair", lambda _cwd: None)
        previous.setattr(places, "checkout_id", lambda _cwd: "0" * 32)  # 前のバージョンはチェックアウトの識別を作らない（#5300）
        _, made = _run(capsys, last_result, "new", "s1", "--mode", "standard", "--issues", "3369")
        tid = made["metrics"]["machine_id"]
        with store.open_store(store.default_url(old), old) as st, store.transaction(st) as conn:
            last = store.read_events(conn, tid)[-1].seq
            store.append_events(conn, tid, [model.EventDraft("started", "workflow", "実装", rev=1)], last)
        _, before = _run(capsys, last_result, "show", tid)
        durable.release_store(old)
    places.forget()
    code, after = _run(capsys, last_result, "show", tid)
    assert code == 0 and (after["items"], after["metrics"]) == (before["items"], before["metrics"])
    assert command.store_root_of(Path.cwd()) == repo.resolve() / ".ndf" / "var" / "state"
    assert sorted(p.name for p in old.iterdir()) == ["format.json"]
    status = subprocess.run(["git", "status", "--porcelain", "-uall"], cwd=repo, capture_output=True, text=True, check=True)
    assert status.stdout == ""
    code, _ = _run(capsys, last_result, "cancel", tid, "--reason", "先へ進める")
    assert code == 0
