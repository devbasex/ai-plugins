"""`ndf ci merge` の提示に結び付いた merge queue のマージで、利用者が指定した方式と、送る直前の確かめの照会の失敗の扱い（#5133）。

偽の GitHub と偽の時計だけを使い、実際には待たない。
"""

from __future__ import annotations

from typing import Any, Optional

import pytest

from ndf.adapters import github_merge
from ndf.adapters.github import GitHubError, MergeOutcome
from ndf.adapters.github_merge import MergeExpect
from ndf.core import merge_approval

from .test_ci_cli_queue_self import MISSING, _rules_without
from .test_ci_cli_target import APPROVED, QUEUE_RULES, _bound, _bound_hub, _marks, _merge_cmd, _run, _section


@pytest.mark.parametrize(("flag", "code"), [(["--require-method"], "refused"), ([], "ok")])
def test_5133_a_queued_pull_is_checked_against_the_method_the_user_chose(monkeypatch, capsys, last_result, flag, code) -> None:
    """既にキューにある PR の再開でも、`--require-method` の方式がキューの方式と違えば、送らず・外さず・結び付けも書かずに止まる。
    付けない `--method`（`ndf route` が補った方式）は、これまでどおりキューの方式に従って待つ。"""
    section = _section(commit="squash")
    hub = _bound_hub(monkeypatch, section, queued=True)
    hub.rules_of = {
        "main": [{**QUEUE_RULES[0], "parameters": {**QUEUE_RULES[0]["parameters"], "merge_method": "SQUASH"}}, *QUEUE_RULES[1:]]
    }
    bound = _bound(hub, section)
    entries = _marks(hub, merge_approval.ENTRY_MARK)
    found = _run([*APPROVED, "--method", "merge", *flag, *bound], capsys, last_result)
    assert found["kind"] == code
    if code == "ok":
        assert hub.merged == [7]
        return
    assert "求めた merge と違う" in found["cause"]["detail"]
    assert "merge" not in hub.calls and hub.dequeued == [] and _marks(hub, merge_approval.ENTRY_MARK) == entries


def test_5133_a_failed_verification_reports_the_entry_it_could_not_take_out(monkeypatch, capsys, last_result) -> None:
    """送る直前の確かめの照会が失敗して項目を外せなかったとき、元の失敗の文面・承認と設定を確かめられなかったこと・外した結果を `transient` で返す
    （失敗を送出して結果を落とさない）。"""
    section = _section()
    hub = _bound_hub(monkeypatch, section)
    hub.rules_of = {"main": _rules_without(MISSING[1][1])}  # 検査のチェックだけを欠く（キューは残る）
    bound = _bound(hub, section)

    def merge(number: int, expect: Optional[MergeExpect] = None, **_: Any) -> MergeOutcome:
        assert expect is not None and expect.release is not None  # NDF だけで照らす経路は、照会の失敗でも項目の扱いを呼び手へ渡す
        expect.release(None)  # 部分応答に追加時刻が無い: 外す操作を試さない
        raise GitHubError("config not found")

    hub.merge = merge  # type: ignore[method-assign]
    found = _run(_merge_cmd(*bound), capsys, last_result)
    detail = found["cause"]["detail"]
    assert found["kind"] == "transient" and "config not found" in detail and "確かめられなかった" in detail
    assert "失効" not in detail  # 失効は見つけていないので、承認の取り直しを案内しない
    assert found["outputs"]["dequeue"] == github_merge.DEQUEUE_FAILED and "next" not in found and hub.dequeued == []
