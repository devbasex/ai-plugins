"""`ndf.progress.run` が再開のエントリポイントの移行と完了の後の完全な削除を呼ぶこと（#5300 の決定 3・5）。

工程の作業は偽物に差し替え（`lanes.py` の結果）、差し込んだ `issues_entry` の 2 つの口を代役にして、呼ぶ時機だけを確かめる。
"""

from __future__ import annotations

import importlib.util
from pathlib import Path
from types import SimpleNamespace

import pytest
from result_json import last_result

from ndf.contracts import result
from ndf.domains.records import issues_entry as issue_entry
from ndf.progress import command, records, run

pytestmark = pytest.mark.usefixtures("design_gate_in_the_design_stage")


@pytest.fixture(autouse=True)
def _issue_docs(monkeypatch):
    """一番上のエントリポイント（`ndf.__main__`）と同じく、`issues_entry` を差し込む。"""
    monkeypatch.setattr(command, "issue_docs", issue_entry)


ISSUE = 3092


def _load_lanes():
    spec = importlib.util.spec_from_file_location("lanes", Path(__file__).with_name("lanes.py"))
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


lanes = _load_lanes()


class _Records:
    def read(self, _number: int) -> str:
        return "本文\n"

    def write(self, _number: int, _body: str) -> None:
        pass


@pytest.fixture
def env(repo, monkeypatch):
    monkeypatch.setattr(records, "pr_tables", lambda v, cwd: [])
    values, calls, launched = lanes.values(repo, "sprint/s1"), [], []

    def invoker(r, _cwd, _work_dir, _answer):
        calls.append(r.step)
        return lanes.ok_result(r, values)

    e = run.Env(
        facts=lambda words, ctx, cwd: {w: True for w in words},
        launch=lambda st_, tid, cwd: launched.append(tid),
        invoker=invoker,
        prepare=lambda r, work_dir, cwd: None,
        records=lambda cwd: _Records(),
        sleep=lambda _s: None,
    )
    return SimpleNamespace(env=e, calls=calls, launched=launched)


def _new(capsys) -> str:
    assert command.main(["new", "s1", "--mode", "standard", "--issues", str(ISSUE)]) == 0
    return last_result(capsys.readouterr().out)["metrics"]["machine_id"]


def _approve(st, tid, stage):
    return lanes.answer(st, tid, stage, "approved", "人が回答した", None)


def test_completion_runs_the_purge_after_writing_completed_and_keeps_it_when_the_purge_stops(repo, st, env, capsys, monkeypatch):
    """#5300 の決定 5: 完了の事象を書いた後に完全な削除を打ち、止まっても完了は取り消さずに、もう一度実行するコマンドを next に入れる。"""
    seen: list[str] = []

    def purge(st_, _cwd, machine_id):
        seen.append(run.read(st_, machine_id).whole)
        return ["退避先に残した"], result.command("records", "issues", "cleanup", "--purge", "--machine", machine_id)

    monkeypatch.setattr(issue_entry, "purge_ended", purge)
    tid = _new(capsys)
    lanes.turn(st, tid, repo, env.env)
    _approve(st, tid, "設計")
    lanes.turn(st, tid, repo, env.env)
    _approve(st, tid, "デプロイ")
    done = lanes.turn(st, tid, repo, env.env)
    assert done["metrics"]["state"] == "completed" and seen == ["completed"]
    assert done["next"]["argv"][-2:] == ["--machine", tid] and "退避先に残した" in done["warnings"]


def test_next_and_work_return_migrate_before_running_a_stage(repo, st, env, capsys, monkeypatch):
    """#5300 の決定 3: 工程を動かす手の前に作業場所の移行の計画を見て、すぐ移せるなら migrate を返す（next と work の両方）。"""
    moves: list[str] = []

    def migration(tool, _context, _cwd, action, _cache, _warnings):
        moves.append(action)
        return result.result(tool, result.OK, "移す", next=result.command("records", "issues", "migrate"))

    monkeypatch.setattr(issue_entry, "migration_move", migration)
    tid = _new(capsys)
    for out in (run.advance(st, tid, repo, env.env), run.work(st, tid, repo, env.env)):
        assert out["next"]["argv"][-2:] == ["issues", "migrate"]
    assert moves == ["start", "start"] and env.launched == [] and env.calls == []
