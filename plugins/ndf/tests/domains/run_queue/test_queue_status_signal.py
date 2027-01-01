"""計画の状態の合図: 計画の見える状態が変わったときだけ、環境変数のフォルダーへ `plan.json` を置く（#7710）。"""

from __future__ import annotations

import json
import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Any, Optional

import pytest
from ndf import contracts
from ndf.domains.queue import cli as queue_cli
from ndf.domains.queue import pause, plan, plan_signal
from ndf.domains.queue.shape import initial, new_entry
from ndf.domains.run import status_signal

from .test_queue_plan import Fake, _close, _quick_rest, answer  # noqa: F401 フィクスチャも使う


@pytest.fixture(autouse=True)
def _registered(monkeypatch: pytest.MonkeyPatch) -> None:
    """CLI と同じく計画の見える状態を組み立てる関数を渡し、前のテストが覚えた見える状態を忘れる。"""
    monkeypatch.setattr(status_signal, "_readers", {status_signal.PLAN: plan_signal.read_plan_signal})
    monkeypatch.setattr(status_signal, "_placed", {})


@pytest.fixture
def main(tmp_path: Path) -> str:
    """計画に入れるリポジトリ（`--status` は、その `ndf run` の記録の保存先を git で求める）。"""
    subprocess.run(["git", "init", "-q", str(tmp_path / "main")], check=True)
    return str(tmp_path / "main")


@pytest.fixture
def folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("NDF_STATUS_SIGNAL_DIR", str(tmp_path / "signals"))
    return tmp_path / "signals"


Publish = Callable[[dict[str, Any]], Optional[dict[str, Any]]]


@pytest.fixture
def published(tmp_path: Path, folder: Path, monkeypatch: pytest.MonkeyPatch) -> Publish:
    """今の計画を書き（`plan._publish`）、置かれた `plan.json` の中身（置かれなければ None）を返す関数。"""
    monkeypatch.setitem(plan._ctx, "world", Fake([]))
    monkeypatch.setitem(plan._ctx, "folder", tmp_path)
    monkeypatch.setattr(plan.durable_calls, "set_event", lambda key, value: None)
    monkeypatch.setattr(plan.plan_decisions, "save_decisions", lambda folder, state: None)  # DB を作らないので、写しだけを残さない（#8065）

    def publish(state: dict[str, Any]) -> Optional[dict[str, Any]]:
        path = folder / status_signal.PLAN_FILE
        path.unlink(missing_ok=True)
        plan._publish(state)
        return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None

    return publish


def _state(*queue: int, **values: Any) -> dict[str, Any]:
    return {**initial(), "repos": {"/repo/a": {**new_entry(), "queue": list(queue), **values}}}


def test_見える状態が変わると_形のバージョンと時刻だけを置く(published: Publish) -> None:
    got = published(_state(1, 2))
    assert got is not None and set(got) == {"signal_version", "at"}
    assert contracts.schema_errors(got, "schemas/status-signal.schema.json") == []


@pytest.mark.parametrize(
    "changed",
    [
        _state(1, 2, 3),
        _state(2, 1),
        _state(2, stuck=[{"issue": 1, "reason": "検査が落ちた"}]),
    ],
    ids=["項目が増えた", "並び順が変わった", "状態が変わった"],
)
def test_項目の増減と並び順と状態の変化で置く(published: Publish, changed: dict[str, Any]) -> None:
    published(_state(1, 2))
    assert published(changed) is not None


def test_理由だけが変わっても置く(published: Publish) -> None:
    published(_state(stuck=[{"issue": 1, "reason": "検査が落ちた"}]))
    assert published(_state(stuck=[{"issue": 1, "reason": "CI が落ちた"}])) is not None


def test_周の番号と費用だけが変わっても置かない(published: Publish) -> None:
    published(_state(1, 2))
    assert published({**_state(1, 2), "cycle": 9, "usd": 3.5}) is None


def test_固まっている時間だけが延びても置かない(published: Publish, monkeypatch: pytest.MonkeyPatch) -> None:
    idle = iter(["12", "13"])
    facts = {"merge_phase": {}}
    monkeypatch.setattr(
        "ndf.domains.queue.status.running_facts",
        lambda main, entry: {**facts, "reason": {"#1": f"固まっている: 工程 build が {next(idle)} 分進んでいない"}},
    )
    assert published(_state(running=[1])) is not None
    assert published(_state(running=[1])) is None


def test_計画の停止と再開で置く(published: Publish, tmp_path: Path, main: str) -> None:
    state = {**_state(), "repos": {main: new_entry()}}
    published(state)
    pause.write_request(tmp_path, None)
    assert published(state) is not None
    assert published(state) is None
    (tmp_path / pause.PAUSE).unlink()
    assert published(state) is not None


def test_環境変数が無ければ何も置かず_計画を回すと置く(tmp_path: Path, main: str, monkeypatch: pytest.MonkeyPatch) -> None:
    signals = tmp_path / "signals"
    plan.turn(tmp_path, Fake([answer(queue=[1])]), [main])
    assert not signals.exists()
    monkeypatch.setenv("NDF_STATUS_SIGNAL_DIR", str(signals))
    plan.turn(tmp_path, Fake([answer(queue=[1, 2])], lines=1200))
    assert [p.name for p in signals.iterdir()] == ["plan.json"]


def test_置けなくても計画の周は最後まで進み_理由を知らせる(
    tmp_path: Path, main: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "file").write_text("フォルダーでない")
    monkeypatch.setenv("NDF_STATUS_SIGNAL_DIR", str(tmp_path / "file"))
    state = plan.turn(tmp_path, Fake([answer(queue=[1])]), [main])
    assert state["cycle"] == 1 and state["repos"][main]["last"] is not None
    assert "状態の合図を置けない" in capsys.readouterr().err


def test_ndf_supervisor_を打つと_計画の状態の合図が使えるようになる(main: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(status_signal, "_readers", {})
    monkeypatch.setenv("NDF_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.chdir(main)
    assert queue_cli.main(["--status"]) == 0
    assert status_signal.PLAN in status_signal._readers
