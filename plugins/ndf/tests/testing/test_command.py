from __future__ import annotations

import contextlib
import json
import signal
from contextlib import contextmanager

import pytest

from ndf.contracts import causes, result
from ndf.testing import check_kinds, command, records, slots


@pytest.fixture
def project(tmp_path):
    """設定の runner が `fakerun` のプロジェクトのディレクトリ。"""
    root = tmp_path / "project"
    (root / ".ndf").mkdir(parents=True)
    suites = [{"name": "fake", "runner": "fakerun", "command": "fakerun ."}]
    (root / ".ndf" / "project.json").write_text(json.dumps({"test": {"suites": suites}}))
    (root / ".ndf" / "resources.json").write_text(
        json.dumps({"test_slots": {"max_runs": 1, "memory_floor_mib": 1, "wait_limit_seconds": 120}})
    )
    return root


def _result(out: str, code: int) -> dict:
    """標準出力の 1 行の結果 JSON。コントラクト（形と終了コードの対応）に合うことも確かめる。"""
    obj = json.loads(out)
    assert result.errors(obj, code) == []
    return obj


def test_report_reads_no_records_as_zero_runs(monkeypatch, tmp_path, capsys):
    # 記録が無いスロットの保存先は 0 件として読み、ok の結果 JSON を出す
    monkeypatch.setenv(slots.SLOTS_DIR_ENV, str(tmp_path / "slots"))

    assert command.main(["report", "--since", "1d"]) == 0

    got = _result(capsys.readouterr().out, 0)
    assert got["status"] == result.OK
    assert got["metrics"]["waited_runs"] == got["metrics"]["memory_stopped"] == got["metrics"]["gave_up"] == 0


# --- 現状固定テスト（_run の経路: メモリで止める・中断） ---


def _gate_stopping_by_memory(command_text, cwd, *, options=None):
    """`slots.gate` の代わり。スロットを持たない実行を渡し、出るときにメモリで止めたとして `Stopped` を送る。"""

    @contextmanager
    def gate():
        yield slots.Held()
        raise slots.Stopped(records.MEMORY_STOPPED, 2.0, 100)

    return gate()


def test_memory_stop_exits_apart_from_a_failed_test(project, monkeypatch, capsys):
    # メモリで止めた実行は落ちたテストとして数えない（I9）。終了コードは落ちたテストの 1 と重ならない
    monkeypatch.chdir(project)
    monkeypatch.setattr(slots, "gate", _gate_stopping_by_memory)
    code = command.main(["run", "--", "true"])
    got = json.loads(capsys.readouterr().out)
    assert code == causes.exit_code("infra_wait") != causes.exit_code("test_failed")
    assert got["status"] == "stopped"
    assert got["cause"]["kind"] == "infra_wait" and got["cause"]["instance"] == records.MEMORY_STOPPED
    assert "next" not in got


def test_interrupted_run_exits_with_the_signal_code(monkeypatch, tmp_path):
    @contextlib.contextmanager
    def interrupted_gate(*_args, **_kwargs):
        raise KeyboardInterrupt
        yield  # pragma: no cover

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(slots, "gate", interrupted_gate)

    assert command._run("true", None) == 128 + signal.SIGINT


# --- 明示して流したコマンドは、軽いテストのほかは重いテストとして数える（#8106） ---


@pytest.mark.parametrize(
    ("text", "kind"),
    [
        ("fakerun . --durations=30", check_kinds.DIRECT),
        ("true ./wrapper.sh", check_kinds.DIRECT),  # 設定に無いコマンド
        ("true tests/test_a.py", check_kinds.DIRECT),  # 設定に無いコマンドは、ファイルを挙げても軽いテストと見分けられない
        ("fakerun tests/test_a.py", records.LIGHT),
        ("fakerun a.py b.py c.py d.py | tail", records.LIGHT),
        ("fakerun a.py b.py c.py d.py e.py", check_kinds.DIRECT),
        # つないだコマンドは、`cd` などを除くすべてが軽いテストのときだけ軽い（#8140）
        ("fakerun tests/test_a.py && ./all-tests.sh", check_kinds.DIRECT),
        ("./all-tests.sh; fakerun tests/test_a.py", check_kinds.DIRECT),
        ("fakerun tests/test_a.py | tail; ./all-tests.sh", check_kinds.DIRECT),
        ("fakerun tests/test_a.py || echo y | ./all-tests.sh", check_kinds.DIRECT),  # 受けるのは軽いテストの出力でない
        ("cd sub && fakerun tests/test_a.py", records.LIGHT),
        ("FOO=1; fakerun a.py && fakerun b.py 2>&1 | grep x | tail", records.LIGHT),
        ("(cd sub && fakerun tests/test_a.py) | tail", records.LIGHT),
    ],
)
def test_explicit_run_is_heavy_unless_it_is_a_light_test(project, monkeypatch, tmp_path, text, kind):
    monkeypatch.chdir(project)
    for name in (slots.HELD_ENV, slots.CI_ENV):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv(slots.SLOTS_DIR_ENV, str(tmp_path / "slots"))

    command.main(["run", "--", text])  # `fakerun` は無いコマンドなので、待ち方の記録だけを見る

    assert [row["kind"] for row in records.read_events(tmp_path / "slots")] == [kind]


@pytest.mark.parametrize(("text", "kind"), [("./x.sh && fakerun tests/test_a.py", records.LIGHT), ("fakerun .", check_kinds.DIRECT)])
def test_light_mark_of_the_hook_does_not_make_a_heavy_test_light(project, text, kind):
    assert check_kinds.explicit_kind(text, project, light=True) == kind


def test_used_cpu_is_recorded_but_not_guessed_for_a_container(project, monkeypatch, tmp_path):
    # コンテナの中で使った CPU は測れないので、0 でなく空にする（#8210）
    monkeypatch.chdir(project)
    for name in (slots.HELD_ENV, slots.CI_ENV):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv(slots.SLOTS_DIR_ENV, str(tmp_path / "slots"))
    monkeypatch.setenv("PATH", "/usr/bin:/bin")

    assert command.main(["run", "--", "true"]) == 0
    command.main(["run", "--", "podman --version"])

    host, container = records.read_events(tmp_path / "slots")
    assert host["cpu_seconds"] >= 0 and host["ran_seconds"] >= 0
    assert container["cpu_seconds"] is None
