"""自動の検査・計測ができなかった理由が、report.md と端末の要約に届くことの結合テスト (#7924)。

本物のプラグインを内側の pytest で動かし、ブラウザーと axe-core だけを偽物にする。
"""

from __future__ import annotations

import json
import textwrap

import pytest

_CONFTEST = """
import sys
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

AXE_VIOLATIONS = {axe_violations!r}  # None は未インストール

if AXE_VIOLATIONS is None:
    sys.modules["axe_playwright_python"] = None
else:
    axe = MagicMock()
    axe.Axe.return_value.run.return_value.response = {{"violations": AXE_VIOLATIONS}}
    sys.modules["axe_playwright_python"] = MagicMock(sync_playwright=axe)
    sys.modules["axe_playwright_python.sync_playwright"] = axe


@pytest.fixture
def context(request):
    ctx = MagicMock()
    if request.node.originalname == "test_trace_start":
        ctx.tracing.start.side_effect = RuntimeError("start boom")
    if request.node.originalname == "test_trace_stop":
        ctx.tracing.stop.side_effect = RuntimeError("stop boom")
    if request.node.originalname == "test_overlay":
        ctx.add_init_script.side_effect = RuntimeError("overlay boom")
    return ctx


@pytest.fixture
def page(request):
    page = MagicMock()
    handlers = {{}}

    def on(kind, handler):
        if kind == "response" and request.node.originalname == "test_attach":
            raise RuntimeError("attach boom")
        handlers[kind] = handler

    page.on = on
    page.respond = lambda **response: handlers["response"](SimpleNamespace(**response))
    page.is_closed.return_value = False
    page.evaluate.return_value = {{
        "lcp": 1000,
        "cls": 0,
        "ttfb": 100,
        "longest_task": 0,
        "supported": ["largest-contentful-paint", "layout-shift", "navigation", "longtask"],
    }}
    return page
"""


@pytest.fixture
def run(pytester):
    """内側の pytest を実行し、(結果, report.md) を返す。"""

    def _run(body: str, *args: str, axe_violations: list[dict] | None, **config):
        pytester.makeconftest(_CONFTEST.format(axe_violations=axe_violations))
        # JSON は YAML としても読める
        (pytester.path / "scenario.config.yaml").write_text(json.dumps({"target": {"base_url": "https://example.com"}, **config}))
        pytester.makepyfile(test_inner="import pytest\n" + textwrap.dedent(body))
        result = pytester.runpytest_subprocess("--pwk-out-dir=out", *args)
        return result, (pytester.path / "out" / "report.md").read_text(encoding="utf-8")

    return _run


def _reported(report: str, test: str) -> str:
    """report.md の、``test`` を見出しに持つ節の本文。"""
    return "\n".join(part for part in report.split("\n### ")[1:] if part.startswith(f"`test_inner.py::{test}["))


def _assert_unchecked(result, report: str, test: str, check: str, reason: str) -> None:
    line = f"未検査: {check} — "
    assert any(line in row and reason in row for row in _reported(report, test).splitlines()), report
    assert any(row.startswith(f"test_inner.py::{test}[") and line in row and reason in row for row in result.outlines)


def test_missing_axe_is_reported_as_unchecked(run):
    result, report = run(
        """
        @pytest.mark.page_role("form")
        def test_form(page):
            pass
        """,
        axe_violations=None,
    )

    result.assert_outcomes(passed=1)
    assert result.ret == 0
    _assert_unchecked(result, report, "test_form", "アクセシビリティ", "未インストール")


def test_failed_measurement_and_closed_page_are_reported_as_unchecked(run):
    result, report = run(
        """
        pytestmark = pytest.mark.page_role("list")

        def test_raises(page):
            page.evaluate.side_effect = RuntimeError("context\\ndestroyed")

        def test_unsupported(page):
            page.evaluate.return_value["supported"] = ["largest-contentful-paint", "navigation"]

        def test_closed(page):
            page.is_closed.return_value = True

        def test_checked(page):
            pass
        """,
        axe_violations=[],
        web_vitals={"fail_on_poor": True},
    )

    result.assert_outcomes(passed=4)
    assert result.ret == 0
    _assert_unchecked(result, report, "test_raises", "Web Vitals", "context destroyed")
    _assert_unchecked(result, report, "test_unsupported", "Web Vitals", "cls, longest_task_ms")
    _assert_unchecked(result, report, "test_closed", "Web Vitals", "閉じていた")
    _assert_unchecked(result, report, "test_closed", "アクセシビリティ", "閉じていた")
    assert _reported(report, "test_checked") == ""
    assert "未検査あり: 3 test" in report


def test_body_check_listener_failures_are_reported_as_unchecked(run):
    result, report = run(
        """
        def test_attach(page):
            pass

        def test_listener(page):
            page.respond(headers={"content-type": "text/html"}, text=lambda: "<p>", status=200)  # url が無い
        """,
        axe_violations=[],
    )

    result.assert_outcomes(passed=2)
    _assert_unchecked(result, report, "test_attach", "body_check", "attach boom")
    _assert_unchecked(result, report, "test_listener", "body_check", "url")


def test_trace_and_overlay_failures_are_reported_for_passed_tests(run):
    result, report = run(
        """
        def test_trace_start(page):
            pass

        def test_trace_stop(page):
            pass

        def test_overlay(page):
            pass
        """,
        "--pwk-overlay",
        axe_violations=[],
    )

    result.assert_outcomes(passed=3)
    assert "start boom" in _reported(report, "test_trace_start")
    assert "stop boom" in _reported(report, "test_trace_stop")
    assert "overlay boom" in _reported(report, "test_overlay")
    assert "未検査" not in report


_ROLE_TESTS = """
@pytest.mark.page_role("list")
def test_auto_role(page):
    page.respond(headers={"content-type": "text/html"}, text=lambda: "<p>", status=200, url="https://example.com/")

@pytest.mark.page_role("other")
def test_other_role(page):
    pass

def test_no_role(page):
    pass
"""


@pytest.mark.parametrize(
    ("axe_violations", "config"),
    [([], {}), (None, {"accessibility": {"enabled": False}, "web_vitals": {"enabled": False}})],
    ids=["checked", "disabled"],
)
def test_checked_or_untargeted_tests_are_not_reported(run, axe_violations, config):
    result, report = run(_ROLE_TESTS, axe_violations=axe_violations, **config)

    result.assert_outcomes(passed=3)
    assert "未検査" not in report
    assert "未検査" not in result.stdout.str()


def test_violation_and_poor_metric_still_fail(run):
    result, _ = run(
        """
        @pytest.mark.page_role("form")
        def test_violation(page):
            pass

        @pytest.mark.page_role("lp")
        def test_poor(page):
            page.evaluate.return_value["lcp"] = 9000
        """,
        axe_violations=[{"id": "image-alt", "impact": "critical"}],
        accessibility={"auto_roles": ["form"]},
        web_vitals={"fail_on_poor": True},
    )

    result.assert_outcomes(passed=2, errors=2)
    assert result.ret == 1
    result.stdout.fnmatch_lines(["*axe-core 違反*image-alt*", "*poor metric を検出*"])
