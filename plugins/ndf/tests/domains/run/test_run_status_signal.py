"""実行の状態の合図: 見える状態が変わったときだけ、環境変数のフォルダーへ `--status` の 1 件と同じ形の項目を置く（#7710）。"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any

import pytest
from ndf import contracts, slot_pool
from ndf.domains.run import cli as run_cli
from ndf.domains.run import detach, flow, order, record, run_signal, status_signal, steps

from .test_run import Fake, _with_phase

SCHEMA = "schemas/status-signal.schema.json"
DAY = 24 * 60 * 60


@pytest.fixture(autouse=True)
def _registered(monkeypatch: pytest.MonkeyPatch) -> None:
    """CLI と同じく実行の項目を組み立てる関数を渡し、前のテストが覚えた見える状態を忘れる。"""
    monkeypatch.setattr(status_signal, "_readers", {status_signal.RUN: run_signal.read_run_signal})
    monkeypatch.setattr(status_signal, "_placed", {})


@pytest.fixture
def folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("NDF_STATUS_SIGNAL_DIR", str(tmp_path / "signals"))
    return tmp_path / "signals"


def _run(repo: Path, outside: Fake) -> dict[str, Any]:
    _with_phase(repo, "initial")
    records = repo / ".ndf/run"
    records.mkdir(exist_ok=True)
    job = flow.Job.open(7, records, repo, outside)
    flow.run(job, steps.choose_mode, steps.ACTIONS)
    return job.data


class Watching(Fake):
    """工程の外の操作のたびに、置かれている状態の合図を覚える。"""

    def __init__(self, repo: Path, folder: Path) -> None:
        super().__init__(repo)
        self.folder, self.seen = folder, []

    def ask(self, *args: Any, **named: Any) -> Any:
        self.seen.append(_only(self.folder))
        return super().ask(*args, **named)


def _only(folder: Path) -> dict[str, Any]:
    (path,) = folder.iterdir()
    return json.loads(path.read_text(encoding="utf-8"))


def _status(capsys: pytest.CaptureFixture[str]) -> dict[str, Any]:
    capsys.readouterr()
    assert run_cli.main(["--status", "7"]) == 0
    return json.loads(capsys.readouterr().out.strip().splitlines()[-1])["items"][0]


def test_実行の間と終わりに_status_の_1_件と同じ項目を_1_つのファイルへ上書きする(
    repo: Path, folder: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    outside = Watching(repo, folder)
    assert _run(repo, outside)["status"] == "done"
    during, ended = outside.seen[0], _only(folder)
    for got in (during, ended):
        assert contracts.schema_errors(got, SCHEMA) == []
    assert (during["item"]["result"], during["item"]["name"]) == ("running", "#7")
    assert during["item"]["step"] == next(s["id"] for s in during["item"]["step_progress"] if s["state"] == "running")
    assert ended["clone"] == str(repo)
    monkeypatch.chdir(repo)
    assert run_signal.visible(ended["item"]) == run_signal.visible(_status(capsys))
    (path,) = folder.iterdir()
    assert path.name.startswith("run-") and path.name.endswith("-7.json")


def test_環境変数が無ければ_何も読まず何も置かない(repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(*_args: Any) -> status_signal.Signal:
        raise AssertionError("状態の合図を組み立てた")

    monkeypatch.setattr(status_signal, "_readers", {status_signal.RUN: refuse})
    before = set(tmp_path.iterdir())
    assert _run(repo, Fake(repo))["status"] == "done"
    assert set(tmp_path.iterdir()) == before


@pytest.fixture
def written(repo: Path, folder: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    """記録 7 へ値を書き（`Job.save` と同じ `record.write_event`）、置かれたファイルの中身（置かれなければ None）を返す関数。"""
    records = repo / ".ndf/run"
    records.mkdir(exist_ok=True)
    data = {**flow.first_record(7), "mode": "prototype", "step": "build", "status": "running", "updated_at": record.now()}
    monkeypatch.setattr(record.durable, "current_id", lambda: "run-issue-7-1")
    monkeypatch.setattr(record.durable_calls, "set_event", lambda key, value: None)
    monkeypatch.setattr(record, "_opened", records)
    monkeypatch.setattr(record, "read_all", lambda at, numbers: {7: data})

    def write(**values: Any) -> Any:
        for path in folder.iterdir() if folder.is_dir() else ():
            path.unlink()
        data.update(values)
        record.write_event(data)
        return _only(folder) if folder.is_dir() and any(folder.iterdir()) else None

    return write


TIMES = [{"step": "build", "start": "2026-12-30T00:00:00+00:00", "end": None, "ok": False}]


def test_時刻と秒数と費用とトークンの量だけが変わっても置かず_工程が変われば置く(written: Any) -> None:
    assert written(times=TIMES) is not None
    tokens = {"input": 1, "output": 2, "cache_read": 3, "cache_write": 4}
    assert written(updated_at="2026-12-30T09:00:00+00:00", usd=1.5, tokens=tokens) is None
    assert written(step="check") is not None


def test_待った分だけが変わっても置かず_待つ相手が変われば置く(written: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("ndf.domains.run.report.owner_alive", lambda data: True)
    wait = {"kind": order.TURN, "issues": [3], "since": "2026-12-30T00:00:00+00:00"}
    first = written(times=TIMES, waiting=wait)
    assert "分" in first["item"]["reason"]
    assert written(waiting={**wait, "since": "2026-12-29T00:00:00+00:00"}) is None
    assert written(waiting={**wait, "issues": [3, 4]}) is not None


def test_記録を書く処理から戻ったときには_もう置いてある(written: Any) -> None:
    """別のスレッドや間隔に任せず、同じ呼び出しの中で置く（1 秒以内の決まり。本物の時間は測らない）。"""
    assert written(step="merge")["item"]["step"] == "merge"


def test_置けなくても実行は最後まで進み_理由を知らせる(
    repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "file").write_text("フォルダーでない")
    monkeypatch.setenv("NDF_STATUS_SIGNAL_DIR", str(tmp_path / "file"))
    assert _run(repo, Fake(repo))["status"] == "done"
    assert "状態の合図を置けない" in capsys.readouterr().err


def test_番号の無い記録を書いても止まらない(written: Any) -> None:
    record.write_event({"turns": 1})


def test_置き損ねた後は_見える状態が同じでも次の書き込みで置く(written: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    def full(path: Path, data: Any) -> None:
        raise OSError("空きが無い")

    with monkeypatch.context() as patch:
        patch.setattr(slot_pool, "write_json", full)
        assert written(step="merge") is None
    assert written() is not None


def test_書き終えた一時のファイルの名前を変えて置く(written: Any, folder: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    real, moves = os.replace, []

    def replaced(src: Any, dst: Any) -> None:
        moves.append((Path(src).parent, json.loads(Path(src).read_text(encoding="utf-8"))["item"]["step"], Path(dst).exists()))
        real(src, dst)

    monkeypatch.setattr(slot_pool.os, "replace", replaced)
    written(step="merge")
    assert moves == [(folder, "merge", False)]  # 名前を付ける前に、中身がそろっている


def test_1_日より古い状態の合図だけを_次に置くときに消す(written: Any, folder: Path) -> None:
    folder.mkdir()
    names = ("run-0123456789abcdef-3.json", "plan.json", "run-0123456789abcdef-4.json", "run-note.json", "memo.txt")
    kept: dict[str, float] = {name: DAY + 60 for name in names} | {"run-0123456789abcdef-4.json": DAY - 600}
    signal = status_signal.Signal("run-0123456789abcdef-9.json", "変わった", dict)
    for name, age in kept.items():
        (folder / name).write_text("{}")
        os.utime(folder / name, (time.time() - age,) * 2)
    status_signal.register_reader(status_signal.RUN, lambda *_args: signal)
    status_signal.tell_change(status_signal.RUN)
    assert {p.name for p in folder.iterdir()} == {signal.name, "run-0123456789abcdef-4.json", "run-note.json", "memo.txt"}


def test_分離して動かす実行には_つなぐ_tmux_のセッションも入る(written: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    session = detach.Session("ndf-run-1", [7])
    monkeypatch.setattr(detach, "sessions", lambda at, environ: [session])
    assert written(step="merge")["item"]["tmux"] == session.fields()


def test_ndf_run_を打つと_実行の状態の合図が使えるようになる(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(status_signal, "_readers", {})
    monkeypatch.chdir(repo)
    assert run_cli.main(["--status"]) == 0
    assert status_signal.RUN in status_signal._readers
