"""バージョンを出す質問の材料（#5996）: `ndf supervisor --status` に、利用者への影響・含む PR・バージョン種別の理由・元に戻す方法が出る。"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from ndf import contracts
from ndf.contracts import result
from ndf.domains.queue import plan, status
from result_json import last_result

from .test_queue_plan import MAIN, Fake, _close, _quick_rest, answer  # noqa: F401 自動で使う fixture も持ち込む

TOLD = {
    "user_impact": {"features": ["絞り込み"], "fixes": [], "compatibility": "壊れる使い方は無い"},
    "level_reason": "機能の追加に当たる",
    "rollback": {"steps": "前のバージョンを入れ直す", "minutes": 5, "data_change": False},
}


def _asked(folder: Path, world: Any, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> dict[str, Any]:
    plan.turn(folder, world, [MAIN])
    monkeypatch.setattr(status, "stopping_runs", lambda main, entry: 0)
    capsys.readouterr()
    result.emit(status.state_result("queue", folder, None))  # 出力は fixture `_checked_emit` がコントラクトのスキーマと照らす
    return next(i for i in last_result(capsys.readouterr().out)["items"] if i["kind"] == "release")


def test_バージョンを出す質問の_status_に材料が出て_今の項目も残る(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    given = answer(release="minor", release_material=TOLD)
    assert contracts.schema_errors(given, "workflow/queue/judge.schema.json") == []
    got = _asked(tmp_path, Fake([given]), monkeypatch, capsys)
    pulls = [{"number": 70, "title": "直した"}]
    assert (got["name"], got["result"], got["since"], got["lines"], got["pulls"]) == ("minor", "asking", "v12.2.0", 1500, pulls)
    assert got["user_impact"] == {"state": "known", **TOLD["user_impact"]}  # type: ignore[dict-item]
    assert got["included_pulls"] == {"state": "known", "items": pulls}
    assert got["level_reason"] == {"state": "known", "text": "機能の追加に当たる"}
    assert got["rollback"] == {"state": "known", **TOLD["rollback"]}  # type: ignore[dict-item]


def test_質問の材料も_取れなかったものと無いものを見分けられる(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    world = Fake([answer(release="minor")])
    monkeypatch.setattr(world, "release_scope", lambda main: {"since": "v1", "lines": 3, "pulls": []})
    got = _asked(tmp_path / "a", world, monkeypatch, capsys)
    assert got["included_pulls"] == {"state": "none", "detail": "前のバージョンの後に入った PR は無い"}
    assert {got[k]["state"] for k in ("user_impact", "level_reason", "rollback")} == {"unavailable"}

    def broken(main: str) -> Any:
        raise RuntimeError("届かない")

    world = Fake([answer(release="minor")])
    monkeypatch.setattr(world, "release_scope", broken)
    assert _asked(tmp_path / "b", world, monkeypatch, capsys)["included_pulls"]["state"] == "unavailable"
