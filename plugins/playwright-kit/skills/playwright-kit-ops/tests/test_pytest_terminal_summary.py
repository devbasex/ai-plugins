"""pytest_terminal_summary が report.md を正しく生成することを
terminalreporter mock で検証する (Playwright 実機不要) (Codex Major 5)。
"""

from __future__ import annotations

import datetime as _dt
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock


from playwright_kit.pytest_plugin import (
    _collect_entries,
    pytest_terminal_summary,
)


_PWK = ("pwk_target", True)


def _make_rep(
    nodeid: str = "tests/test_x.py::test_y",
    outcome: str = "passed",
    when: str = "call",
    duration: float = 0.5,
    user_properties: list | None = None,
    longrepr=None,
) -> Any:
    return SimpleNamespace(
        nodeid=nodeid,
        head_line=nodeid.split("::")[-1],
        outcome=outcome,
        when=when,
        duration=duration,
        user_properties=user_properties or [],
        longrepr=longrepr,
    )


def _make_terminalreporter(stats: dict, out_dir: Path | None = None) -> Any:
    tr = MagicMock()
    tr.stats = stats
    tr._sessionstarttime = _dt.datetime(2026, 4, 26, 12, 0, 0).timestamp()
    return tr


# ---------------------------------------------------------------------------
# _collect_entries のユニットテスト
# ---------------------------------------------------------------------------


def test_collect_entries_passed():
    tr = _make_terminalreporter(
        {
            "passed": [_make_rep(nodeid="t::ok", outcome="passed")],
        }
    )
    entries = _collect_entries(tr)
    assert len(entries) == 1
    assert entries[0].outcome == "passed"
    assert entries[0].nodeid == "t::ok"


def test_collect_entries_skips_teardown():
    """teardown phase の rep は集約しない。"""
    tr = _make_terminalreporter(
        {
            "failed": [
                _make_rep(nodeid="t::fail", outcome="failed", when="call"),
                _make_rep(nodeid="t::teardown", outcome="failed", when="teardown"),
            ],
        }
    )
    entries = _collect_entries(tr)
    assert len(entries) == 1
    assert entries[0].nodeid == "t::fail"


def test_collect_entries_includes_xfailed_xpassed():
    """xfailed / xpassed も集約されること (Codex Major 3)。"""
    tr = _make_terminalreporter(
        {
            "passed": [_make_rep(nodeid="t::ok")],
            "xfailed": [_make_rep(nodeid="t::xf", outcome="xfailed")],
            "xpassed": [_make_rep(nodeid="t::xp", outcome="xpassed")],
        }
    )
    entries = _collect_entries(tr)
    outcomes = {e.outcome for e in entries}
    assert "xfailed" in outcomes
    assert "xpassed" in outcomes


def test_collect_entries_promotes_teardown_failure_on_passed_call():
    """call=passed + teardown=failed (body_check fail) → outcome=failed に変える。"""
    tr = _make_terminalreporter(
        {
            "passed": [_make_rep(nodeid="t::bc", outcome="passed", when="call")],
            "": [
                _make_rep(
                    nodeid="t::bc",
                    outcome="failed",
                    when="teardown",
                    user_properties=[("pwk_body_check_violations", 2)],
                    longrepr="body_check teardown failure",
                )
            ],
        }
    )
    entries = _collect_entries(tr)
    assert len(entries) == 1
    assert entries[0].outcome == "failed"
    assert entries[0].body_check_violations == 2
    assert entries[0].error_message == "body_check teardown failure"


def test_collect_entries_promotes_teardown_failure_on_xfailed_call():
    """call=xfailed + teardown=failed → outcome=failed (xfail で隠さない)。

    旧実装では ``entry.outcome == 'passed'`` 限定のため xfail テストの
    teardown failure を拾い損ねていた (codex review Major #2)。
    """
    tr = _make_terminalreporter(
        {
            "xfailed": [_make_rep(nodeid="t::xf", outcome="xfailed", when="call")],
            "": [
                _make_rep(
                    nodeid="t::xf",
                    outcome="failed",
                    when="teardown",
                    user_properties=[("pwk_body_check_violations", 1)],
                    longrepr="body_check teardown failure on xfail",
                )
            ],
        }
    )
    entries = _collect_entries(tr)
    assert entries[0].outcome == "failed"
    assert entries[0].body_check_violations == 1


def test_collect_entries_promotes_teardown_error_with_error_outcome():
    """teardown=error は outcome=error に変える (failed と区別する)。"""
    tr = _make_terminalreporter(
        {
            "passed": [_make_rep(nodeid="t::e", outcome="passed", when="call")],
            "": [
                _make_rep(
                    nodeid="t::e",
                    outcome="error",
                    when="teardown",
                    user_properties=[("pwk_body_check_violations", 0)],
                    longrepr="teardown error",
                )
            ],
        }
    )
    entries = _collect_entries(tr)
    assert entries[0].outcome == "error"


def test_collect_entries_promotes_teardown_failure_on_xpassed_call():
    """call=xpassed + teardown=failed → outcome=failed に変える。"""
    tr = _make_terminalreporter(
        {
            "xpassed": [_make_rep(nodeid="t::xp", outcome="xpassed", when="call")],
            "": [
                _make_rep(
                    nodeid="t::xp",
                    outcome="failed",
                    when="teardown",
                    user_properties=[("pwk_body_check_violations", 1)],
                    longrepr="body_check teardown failure on xpass",
                )
            ],
        }
    )
    entries = _collect_entries(tr)
    assert entries[0].outcome == "failed"
    assert entries[0].body_check_violations == 1


def test_collect_entries_promotes_teardown_failure_on_skipped_call():
    """call=skipped + teardown=failed → outcome=failed に変える。"""
    tr = _make_terminalreporter(
        {
            "skipped": [_make_rep(nodeid="t::sk", outcome="skipped", when="call")],
            "": [
                _make_rep(
                    nodeid="t::sk",
                    outcome="failed",
                    when="teardown",
                    user_properties=[("pwk_body_check_violations", 3)],
                    longrepr="body_check teardown failure on skip",
                )
            ],
        }
    )
    entries = _collect_entries(tr)
    assert entries[0].outcome == "failed"
    assert entries[0].body_check_violations == 3


def test_collect_entries_does_not_overwrite_genuine_call_failure():
    """call phase の本物の failure は teardown failure で上書きしない。"""
    tr = _make_terminalreporter(
        {
            "failed": [
                _make_rep(
                    nodeid="t::f",
                    outcome="failed",
                    when="call",
                    longrepr="real call failure",
                )
            ],
            "": [
                _make_rep(
                    nodeid="t::f",
                    outcome="failed",
                    when="teardown",
                    longrepr="teardown also failed",
                )
            ],
        }
    )
    entries = _collect_entries(tr)
    assert entries[0].outcome == "failed"
    # error_message は call phase のものが残る
    assert entries[0].error_message == "real call failure"


def test_collect_entries_error_message_only_for_failed(tmp_path: Path):
    """failed のみ error_message が設定され、skipped は None になること (Amazon Q Critical-3)。"""
    tr = _make_terminalreporter(
        {
            "failed": [_make_rep(nodeid="t::fail", outcome="failed", longrepr="AssertionError: x")],
            "skipped": [_make_rep(nodeid="t::skip", outcome="skipped", longrepr=("file", 1, "skipped"))],
        }
    )
    entries = _collect_entries(tr)
    failed_entry = next(e for e in entries if e.outcome == "failed")
    skipped_entry = next(e for e in entries if e.outcome == "skipped")
    assert failed_entry.error_message == "AssertionError: x"
    assert skipped_entry.error_message is None


# ---------------------------------------------------------------------------
# pytest_terminal_summary が report.md を生成するテスト
# ---------------------------------------------------------------------------


def test_terminal_summary_generates_report_md(tmp_path: Path):
    """pytest_terminal_summary が report.md を out_dir に生成すること。"""
    tr = _make_terminalreporter(
        {
            "passed": [_make_rep(nodeid="t::ok", outcome="passed", duration=1.0, user_properties=[_PWK])],
            "failed": [
                _make_rep(
                    nodeid="t::fail",
                    outcome="failed",
                    duration=0.5,
                    longrepr="AssertionError: expected True got False",
                    user_properties=[_PWK],
                )
            ],
        }
    )

    config = MagicMock()
    config.getoption.return_value = str(tmp_path)
    config._pwk_config = None

    pytest_terminal_summary(tr, exitstatus=1, config=config)

    report_path = tmp_path / "report.md"
    assert report_path.exists(), "report.md が生成されていない"

    content = report_path.read_text(encoding="utf-8")
    assert "t::ok" in content
    assert "t::fail" in content
    assert "AssertionError" in content


def test_terminal_summary_skips_when_no_tests(tmp_path: Path):
    """テストが 1 件も無い場合は report.md を生成しない。"""
    tr = _make_terminalreporter({})
    config = MagicMock()
    config.getoption.return_value = str(tmp_path)
    config._pwk_config = None

    pytest_terminal_summary(tr, exitstatus=0, config=config)

    assert not (tmp_path / "report.md").exists()


def test_terminal_summary_skips_without_pwk_tests(tmp_path: Path):
    """playwright_kit を使った test が無い session では reports/ を作らない (#5765)。"""
    out_dir = tmp_path / "reports" / "20261213-120000"
    tr = _make_terminalreporter({"passed": [_make_rep(nodeid="t::unit")]})
    config = MagicMock()
    config.getoption.return_value = str(out_dir)
    config._pwk_config = None

    pytest_terminal_summary(tr, exitstatus=0, config=config)

    assert not (tmp_path / "reports").exists()


def test_terminal_summary_prunes_runs_older_than_7_days(tmp_path: Path):
    """結果を作るとき、7 日より古い実行のディレクトリを消す (#5765)。"""
    reports = tmp_path / "reports"
    now = _dt.datetime.now()
    old = reports / (now - _dt.timedelta(days=8)).strftime("%Y%m%d-%H%M%S")
    recent = reports / (now - _dt.timedelta(days=6)).strftime("%Y%m%d-%H%M%S")
    old_without_report = reports / (now - _dt.timedelta(days=9)).strftime("%Y%m%d-%H%M%S")
    other = reports / "keep-me"
    for d in (old, recent, other):
        d.mkdir(parents=True)
        (d / "report.md").write_text("x", encoding="utf-8")
    old_without_report.mkdir()

    out_dir = reports / now.strftime("%Y%m%d-%H%M%S")
    tr = _make_terminalreporter({"passed": [_make_rep(nodeid="t::e2e", user_properties=[_PWK])]})
    config = MagicMock()
    config.getoption.return_value = str(out_dir)
    config._pwk_config = None

    pytest_terminal_summary(tr, exitstatus=0, config=config)

    assert (out_dir / "report.md").exists()
    assert not old.exists()
    assert recent.exists()
    assert other.exists()
    assert old_without_report.exists()
