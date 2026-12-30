"""公開の設定から外したキーが残るリポジトリを、`ndf supervisor` は扱い始めず、理由を状態に出し、直すと続ける（#7719）。"""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pytest
from gone_rows import DAYS, put_rows, write_settings

from ndf.domains.queue import observe, plan, shape, starts, status

from .test_queue_plan import Fake


@pytest.fixture
def main(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    put_rows(monkeypatch)
    (tmp_path / "repo" / ".git").mkdir(parents=True)
    return tmp_path / "repo"


def _look(main: Path, entry: dict[str, Any]) -> dict[str, Any]:
    return observe.look_repo(Fake([]), str(main), entry, ["出来事"], datetime.now(timezone.utc), False)  # type: ignore[arg-type]


def _starts(main: Path, entry: dict[str, Any]) -> list[Any]:
    return starts.plan_starts({**shape.initial(), "repos": {str(main): entry}}, Fake([]), False)  # type: ignore[arg-type]


def test_外したキーがある間は判断も起動も続きも止め_回答を残し_直すと始める(main: Path, capsys: pytest.CaptureFixture[str]) -> None:
    entry = {**shape.new_entry(), "queue": [7], "in_scope": [7], "again": [8], "running": [8]}
    path = write_settings(main / ".ndf" / "settings.json", {"queue": {"sample_days": 30}})
    seen = _look(main, entry)
    assert DAYS in seen["gone_keys"] and (seen["metrics"], seen["reasons"]) == (None, [])
    assert DAYS in capsys.readouterr().err
    stopped = {**entry, "gone_keys": seen["gone_keys"]}
    assert _starts(main, stopped) == [] and stopped["again"] == [8]
    assert "gone_keys" in starts.queue_holds(stopped, 7, set())
    _look(main, stopped)
    assert capsys.readouterr().err == ""  # 同じ理由を周ごとに書かない
    path.unlink()
    assert _look(main, stopped)["gone_keys"] is None
    assert {number for _main, number, _kind in _starts(main, entry)} == {7, 8}


def test_止めた理由が状態に出る(main: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    state = {**shape.initial(), "repos": {str(main): {**shape.new_entry(), "gone_keys": "理由"}}}
    monkeypatch.setattr(status.plan, "last_cycle", lambda _folder: plan.Cycle("queue-cycle-1", "PENDING", 1, state))
    items = status.state_result("supervisor", tmp_path, None)["items"]
    assert [(i["repo"], i["result"], i["reason"]) for i in items if i["kind"] == "gone_keys"] == [(str(main), "gone_keys_stopped", "理由")]
