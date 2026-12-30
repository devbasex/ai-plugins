"""要求の承認と設計の承認の条件待ちで止まった Issue の行の `route`（#7649）。止まる流れの中での確かめは `test_run_requirement_approval`。"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from ndf.domains.run import condition_route, destination, need_approval

REASON = "揃うまで待つ"
ROW = "decide: 要求の承認"


def _stopped(monkeypatch: pytest.MonkeyPatch, body: str, *rows: str) -> dict[str, Any]:
    """AI が種類で要求の承認を求めた、フェーズの無いリポジトリの Issue が、行 `rows` を待って止まった記録。"""
    monkeypatch.setattr(destination, "base_phase", lambda job: None)
    data: dict[str, Any] = {"status": "stopped", "reason": REASON, need_approval.KEY: {"needed": True}}
    job: Any = SimpleNamespace(data=data, save=lambda **values: data.update(values), feature=lambda name: True)
    condition_route.keep_route(job, REASON, rows, body)
    return data


def test_AI_が種類で求めた要求の承認には_フェーズを替えたときの違いが付く(monkeypatch: pytest.MonkeyPatch) -> None:
    route = condition_route.route_item(_stopped(monkeypatch, "", ROW))["route"]
    assert [(c["key"], c["value"]) for c in route["changes"]] == [("project.phase", "initial")]


@pytest.mark.parametrize(
    ("body", "row"),
    [
        (f"## 受け入れ条件\n\n- [ ] {ROW}\n", ROW),
        (f"## 受け入れ条件\n\n- [ ] {ROW}（材料の設計: https://github.com/o/r/pull/3）\n", ROW),
        ("", "decide: 設計の承認: https://github.com/o/r/pull/3"),
    ],
)
def test_Issue_が求める承認では_設定の違いを出さない(monkeypatch: pytest.MonkeyPatch, body: str, row: str) -> None:
    route = condition_route.route_item(_stopped(monkeypatch, body, row))["route"]
    assert route["changes"] == [] and "変えても待ちは無くならない" in route["cause"]["text"]


def test_方針の選択を待つ行には_道筋を付けない(monkeypatch: pytest.MonkeyPatch) -> None:
    assert condition_route.route_item(_stopped(monkeypatch, "", "decide: 色を決める")) == {}


def test_設計の_PR_をマージして承認だけが残った行にも_道筋が付く() -> None:
    data = {"status": "done", "unmet": ["decide: 設計の承認: https://github.com/o/r/pull/3"]}
    assert condition_route.route_item(data)["route"]["cause"]["kind"] == "issue"
    assert condition_route.route_item({"status": "done", "unmet": ["check: sandbox-repo: 出る"]}) == {}
