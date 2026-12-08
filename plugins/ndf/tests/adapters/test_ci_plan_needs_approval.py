"""`method_check` が `--presentation`・`--approval` の欠けた呼び出しを断る振る舞い（`_NEEDS_APPROVAL`）を、方式ごと・欠け方ごとに固定する。

`direct` と `merge-queue` は規則を読む前に断り、規則のある `strict` は規則を読んで照らした後に断る（規則の食い違いが先に出る）。
規則の無い `strict` は早送りで、承認の値を問わない。`ndf ci merge` は片方だけの指定を引数の検査（`invalid`）で先に断るので、
片方だけの欠けは `method_check` を直接呼んで確かめる。偽物は `merge_hub.ReleaseHub`。"""

from __future__ import annotations

import argparse
from typing import Optional

import pytest

from ndf import ci_plan
from ndf.adapters.github_merge import FileAt
from ndf.core import merge_approval, release_config

import merge_hub

from .test_ci_cli_plain_merge import _approved
from .test_ci_cli_target import _bound, _bound_hub, _marks, _merge_cmd, _run, _section

NEEDS = "承認に結び付けるには --presentation と --approval も必要（--approved-config だけではマージしない）"
CLASSIC_STRICT = {
    "requiresStatusChecks": True,
    "requiresStrictStatusChecks": True,
    "requiredStatusChecks": [{"context": "pytest", "app": None}],
}
# 片方だけの欠けと両方の欠け（presentation, approval）
PARTIAL = {"no-presentation": (None, 22), "no-approval": (11, None), "neither": (None, None)}


def _only_config(cmd: list[str]) -> list[str]:
    """`--presentation` から後（`--presentation`・`--approval`）を外し、`--approved-config` だけを残したコマンド。"""
    return cmd[: cmd.index("--presentation")]


def _assert_nothing_sent(hub) -> None:  # type: ignore[no-untyped-def]
    assert hub.sent == [] and hub.merged == [] and hub.enqueued == [] and "merge" not in hub.calls
    assert _marks(hub, merge_approval.PLAIN_SEND_MARK) == []


# --- `ndf ci merge` から: `--approved-config` だけの呼び出し ----------------------------------------------------------


def test_direct_with_only_the_config_is_refused_before_reading_the_rules(monkeypatch, capsys, last_result) -> None:
    hub, cmd, _ = _approved(monkeypatch, "direct")
    hub.calls.clear()
    found = _run(_only_config(cmd), capsys, last_result)
    assert found["kind"] == "refused" and found["cause"]["detail"] == f"#7: {NEEDS}"
    assert "method_rules" not in hub.calls and "branch_rules" not in hub.calls
    _assert_nothing_sent(hub)


def test_queue_with_only_the_config_is_refused_before_reading_the_rules(monkeypatch, capsys, last_result) -> None:
    section = _section(deliveries="manual")
    hub = _bound_hub(monkeypatch, section)
    cmd = _merge_cmd(*_bound(hub, section))
    hub.calls.clear()
    found = _run(_only_config(cmd), capsys, last_result)
    assert found["kind"] == "refused" and found["cause"]["detail"] == f"#7: {NEEDS}"
    assert "method_rules" not in hub.calls and "branch_rules" not in hub.calls
    _assert_nothing_sent(hub)


def test_protected_strict_with_only_the_config_is_refused_after_reading_the_rules(monkeypatch, capsys, last_result) -> None:
    hub, cmd, _ = _approved(monkeypatch, "strict")
    hub.calls.clear()
    found = _run(_only_config(cmd), capsys, last_result)
    assert found["kind"] == "refused" and found["cause"]["detail"] == f"#7: {NEEDS}"
    assert "method_rules" in hub.calls
    _assert_nothing_sent(hub)


def test_protected_strict_reports_a_rule_mismatch_before_the_missing_approval(monkeypatch, capsys, last_result) -> None:
    """規則のある `strict` は規則の照らし合わせが先なので、最新化を求めない保護では承認の値の欠けより規則の食い違いで止まる。"""
    hub, cmd, _ = _approved(monkeypatch, "strict", classic={**CLASSIC_STRICT, "requiresStrictStatusChecks": False})
    found = _run(_only_config(cmd), capsys, last_result)
    assert found["kind"] == "refused" and NEEDS not in found["cause"]["detail"]
    _assert_nothing_sent(hub)


def test_unprotected_strict_fast_forwards_without_the_approval_values(monkeypatch, capsys, last_result) -> None:
    """規則の無い `strict` は早送りの経路で、承認の値の欠けでは断らず、送信の記録も書かない。"""
    hub, cmd, _ = _approved(monkeypatch, "strict", classic=None)
    found = _run(_only_config(cmd), capsys, last_result)
    assert NEEDS not in found.get("cause", {}).get("detail", "")
    assert _marks(hub, merge_approval.PLAIN_SEND_MARK) == []


@pytest.mark.parametrize("method", ["direct", "strict"])
def test_no_approved_config_is_not_refused_for_missing_approval(monkeypatch, capsys, last_result, method) -> None:
    """`--approved-config` の無い呼び出しは承認に結び付けないので、`_NEEDS_APPROVAL` では止めない。"""
    _approved(monkeypatch, method)
    found = _run(_merge_cmd(method="squash"), capsys, last_result)
    assert NEEDS not in found.get("cause", {}).get("detail", "")


# --- `method_check` を直接: 片方だけの欠けも同じ停止理由 -------------------------------------------------------------


def _pair(section: dict, strict_protected: bool = False, protected: bool = False) -> release_config.ConfigPair:
    text = merge_hub.project_text(section)
    state = release_config.PullState(7, "main", "sprint/x", merge_hub.HEAD, False, False, None, None)
    return release_config.ConfigPair(FileAt("o/r", text, "c1"), FileAt("o/r", text, "c1"), state, "main", strict_protected, protected)


def _args(presentation: Optional[int], approval: Optional[int], config: Optional[str] = "c1") -> argparse.Namespace:
    return argparse.Namespace(approved_config=config, presentation=presentation, approval=approval, require_method=False, method=None)


def _hub(**kwargs: object) -> merge_hub.ReleaseHub:
    hub = merge_hub.ReleaseHub()
    for key, value in kwargs.items():
        setattr(hub, key, value)
    return hub


@pytest.mark.parametrize("missing", list(PARTIAL), ids=list(PARTIAL))
@pytest.mark.parametrize("method", ["direct", "merge-queue"])
def test_method_check_refuses_direct_and_queue_without_reading_the_rules(missing, method) -> None:
    hub = _hub()
    plan, stopped = ci_plan.method_check(_args(*PARTIAL[missing]), hub, merge_hub.pull(), _pair(_section(method=method)))  # type: ignore[arg-type]
    assert plan == ci_plan.Plan() and stopped is not None
    assert stopped["cause"]["kind"] == "refused" and stopped["cause"]["detail"] == f"#7: {NEEDS}"
    assert "method_rules" not in hub.calls and "branch_rules" not in hub.calls


@pytest.mark.parametrize("missing", list(PARTIAL), ids=list(PARTIAL))
def test_method_check_refuses_protected_strict_after_reading_the_rules(missing) -> None:
    hub = _hub(classic=CLASSIC_STRICT)
    pair = _pair(_section(method="strict"), strict_protected=True, protected=True)
    plan, stopped = ci_plan.method_check(_args(*PARTIAL[missing]), hub, merge_hub.pull(), pair)  # type: ignore[arg-type]
    assert plan == ci_plan.Plan() and stopped is not None
    assert stopped["cause"]["kind"] == "refused" and stopped["cause"]["detail"] == f"#7: {NEEDS}"
    assert "method_rules" in hub.calls


@pytest.mark.parametrize("missing", list(PARTIAL), ids=list(PARTIAL))
def test_method_check_fast_forwards_unprotected_strict_regardless_of_the_approval_values(missing) -> None:
    hub = _hub()
    plan, stopped = ci_plan.method_check(_args(*PARTIAL[missing]), hub, merge_hub.pull(), _pair(_section(method="strict")))  # type: ignore[arg-type]
    assert stopped is None and plan.branch == "main" and not plan.bound and not plan.queue


@pytest.mark.parametrize("method", ["direct", "merge-queue", "strict"])
def test_method_check_with_all_approval_values_is_not_refused_for_missing_approval(method) -> None:
    hub = _hub(classic=CLASSIC_STRICT if method == "strict" else None)
    pair = _pair(_section(method=method), strict_protected=method == "strict", protected=method == "strict")
    _, stopped = ci_plan.method_check(_args(11, 22), hub, merge_hub.pull(), pair)  # type: ignore[arg-type]
    assert stopped is None or NEEDS not in stopped["cause"]["detail"]


@pytest.mark.parametrize("missing", list(PARTIAL), ids=list(PARTIAL))
@pytest.mark.parametrize("method", ["direct", "merge-queue", "strict"])
def test_method_check_without_approved_config_never_needs_approval(missing, method) -> None:
    hub = _hub(classic=CLASSIC_STRICT if method == "strict" else None)
    pair = _pair(_section(method=method), strict_protected=method == "strict", protected=method == "strict")
    _, stopped = ci_plan.method_check(_args(*PARTIAL[missing], config=None), hub, merge_hub.pull(), pair)  # type: ignore[arg-type]
    assert stopped is None or NEEDS not in stopped["cause"]["detail"]
