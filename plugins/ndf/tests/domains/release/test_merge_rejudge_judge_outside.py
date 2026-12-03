"""`judge_outside` の今の振る舞いを固定する（I-005 の前）。

今の設定だけで head が工程の名前に合えば、履歴を読まずに工程の PR とし、バージョンは None。合わなければ履歴（`config_versions`）を
1 回だけ読み、読めたバージョンを第 2 要素に返す。読めなければ（None）承認を省き、バージョンは None。
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Optional

import pytest

from ndf.adapters import github
from ndf.core import release_config
from ndf.domains.release import merge_rejudge

import merge_hub

OUTSIDE = merge_hub.project_text(merge_hub.strategy(base="main", production="main"))
# `branches.base` が `develop` で、head `develop` が工程の名前に合う設定
DEVELOP = merge_hub.project_text(merge_hub.strategy(base="develop", production="main"))


def _now(text: Optional[str], tip: str = "t1") -> github.FileAt:
    return github.FileAt(merge_hub.REPO, text, "c1", tip)


def _stub(monkeypatch: pytest.MonkeyPatch, result: Optional[release_config.Versions]) -> list[tuple[Any, ...]]:
    calls: list[tuple[Any, ...]] = []

    def fake(
        hub: Any, base_ref: str, created_at: str, tip: Optional[str], known: Mapping[str, Optional[str]] = release_config.NOTHING_KNOWN
    ) -> Optional[release_config.Versions]:
        calls.append((hub, base_ref, created_at, tip, known))
        return result

    monkeypatch.setattr(release_config, "config_versions", fake)
    return calls


def test_process_by_current_config_skips_history(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = _stub(monkeypatch, release_config.Versions([OUTSIDE], "t1", 1))
    hub = merge_hub.MergeHub()
    assert merge_rejudge.judge_outside(hub, merge_hub.pull(ref="develop"), _now(DEVELOP)) == (False, None)  # type: ignore[arg-type]
    assert calls == []


def test_outside_returns_versions_read_once(monkeypatch: pytest.MonkeyPatch) -> None:
    versions = release_config.Versions([OUTSIDE], "t9", 3)
    calls = _stub(monkeypatch, versions)
    hub = merge_hub.MergeHub()
    pull = merge_hub.pull(ref="develop", base="main")
    outside, found = merge_rejudge.judge_outside(hub, pull, _now(OUTSIDE, tip="t9"))  # type: ignore[arg-type]
    assert outside is True
    assert found is versions
    # 履歴はマージ先・PR を開いた時刻・今の設定の tip で 1 回だけ読み、tip の本文は読み済みの値を渡す（選び直さない）
    assert calls == [(hub, "main", pull.created_at, "t9", {"t9": OUTSIDE})]


def test_history_turns_into_process(monkeypatch: pytest.MonkeyPatch) -> None:
    versions = release_config.Versions([DEVELOP], "t1", 2)
    calls = _stub(monkeypatch, versions)
    outside, found = merge_rejudge.judge_outside(merge_hub.MergeHub(), merge_hub.pull(ref="develop"), _now(OUTSIDE))  # type: ignore[arg-type]
    assert outside is False
    # 工程の PR と決まっても、読んだバージョンは返す
    assert found is versions
    assert len(calls) == 1


def test_unreadable_history_skips_approval(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = _stub(monkeypatch, None)
    assert merge_rejudge.judge_outside(merge_hub.MergeHub(), merge_hub.pull(ref="develop"), _now(OUTSIDE)) == (True, None)  # type: ignore[arg-type]
    assert len(calls) == 1


def test_unreadable_current_config_uses_history(monkeypatch: pytest.MonkeyPatch) -> None:
    versions = release_config.Versions([DEVELOP], "t1", 1)
    _stub(monkeypatch, versions)
    outside, found = merge_rejudge.judge_outside(merge_hub.MergeHub(), merge_hub.pull(ref="develop"), _now(None))  # type: ignore[arg-type]
    assert (outside, found) == (False, versions)


def test_unreadable_current_and_history(monkeypatch: pytest.MonkeyPatch) -> None:
    _stub(monkeypatch, None)
    assert merge_rejudge.judge_outside(merge_hub.MergeHub(), merge_hub.pull(ref="develop"), _now(None)) == (True, None)  # type: ignore[arg-type]
