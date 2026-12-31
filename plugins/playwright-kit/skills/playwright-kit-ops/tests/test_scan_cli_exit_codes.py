"""run_a11y_scan.py と check_cwv.py の終了コードと出力を、ブラウザを起動せずに確かめる。"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from unittest.mock import MagicMock

import check_cwv
import pytest
import run_a11y_scan

NOT_CHECKED = 3

OK = "https://ok.example"
BAD = "https://bad.example"  # 違反と poor のある URL
DOWN = "http://127.0.0.1:1"  # 開けない URL
BROKEN = "https://broken.example"  # 開けるが、走査か計測に失敗する URL

NO_LCP = "https://no-lcp.example"  # LCP に対応していないブラウザーで開いた URL
NO_METRICS = "https://no-metrics.example"  # どの指標にも対応していないブラウザーで開いた URL

ENTRY_TYPES = ["largest-contentful-paint", "layout-shift", "navigation", "longtask"]
GOOD_METRICS = {"lcp": 1000, "cls": 0, "ttfb": 100, "longest_task": 0, "supported": ENTRY_TYPES}

CLIS = [(run_a11y_scan, "--fail-on-violations"), (check_cwv, "--fail-on-poor")]
IDS = ["a11y", "cwv"]


def fake_page() -> MagicMock:
    page = MagicMock()

    def goto(url: str, **_: object) -> None:
        if url == DOWN:
            raise RuntimeError("net::ERR_CONNECTION_REFUSED")
        page.url = url

    def evaluate(*_: object) -> dict[str, object]:
        if page.url == BROKEN:
            raise RuntimeError("Execution context was destroyed")
        if page.url == NO_LCP:
            return {**GOOD_METRICS, "lcp": None, "supported": ENTRY_TYPES[1:]}
        if page.url == NO_METRICS:
            return {**GOOD_METRICS, "supported": []}
        return {**GOOD_METRICS, "lcp": 9000} if page.url == BAD else GOOD_METRICS

    page.goto.side_effect = goto
    page.evaluate.side_effect = evaluate
    return page


def fake_scan_page(page: MagicMock, **_: object) -> list[dict[str, str]]:
    if page.url == BROKEN:
        raise RuntimeError("axe failed")
    return [{"id": "image-alt"}] if page.url == BAD else []


@pytest.fixture
def launch(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    """ブラウザと axe を偽物に替え、ブラウザの起動の偽物を返す。"""
    sync_playwright = MagicMock()
    launch = sync_playwright.return_value.__enter__.return_value.chromium.launch
    launch.return_value.new_context.return_value.new_page.side_effect = fake_page
    for module, _ in CLIS:
        monkeypatch.setattr(module, "sync_playwright", sync_playwright)
    monkeypatch.setattr(run_a11y_scan, "is_available", lambda: True)
    monkeypatch.setattr(run_a11y_scan, "scan_page", fake_scan_page)
    return launch


@pytest.fixture
def run(launch: MagicMock, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path):
    """URL の一覧で CLI を呼び、(終了コード, 標準出力の JSON, 標準エラー) を返す。"""

    def call(module, urls: list[str], *options: str):
        url_list = tmp_path / "urls.txt"
        url_list.write_text("\n".join(urls), encoding="utf-8")
        monkeypatch.setattr(sys, "argv", [module.__name__, "--url-list", str(url_list), *options])
        code = module.main()
        captured = capsys.readouterr()
        return code, json.loads(captured.out), captured.err

    return call


@pytest.mark.parametrize("with_flag", [False, True])
@pytest.mark.parametrize(("module", "flag"), CLIS, ids=IDS)
@pytest.mark.parametrize(("url", "reason"), [(DOWN, "ERR_CONNECTION_REFUSED"), (BROKEN, "")])
def test_unchecked_url_exits_not_checked_with_reason(run, module, flag, with_flag, url, reason):
    code, results, _ = run(module, [url], *([flag] if with_flag else []))

    assert code == NOT_CHECKED
    assert results[0]["url"] == url
    assert results[0]["error"]
    assert reason in results[0]["error"]


@pytest.mark.parametrize(("module", "flag"), CLIS, ids=IDS)
def test_browser_launch_failure_exits_not_checked(run, launch, module, flag):
    launch.side_effect = RuntimeError("Executable doesn't exist")

    code, results, _ = run(module, [OK], flag)

    assert code == NOT_CHECKED
    assert "Executable doesn't exist" in results[0]["error"]


@pytest.mark.parametrize(("module", "flag", "key"), [(*CLIS[0], "violations"), (*CLIS[1], "metrics")], ids=IDS)
def test_not_checked_wins_over_findings_and_keeps_results(run, module, flag, key):
    code, results, _ = run(module, [BAD, DOWN, OK], flag)

    assert code == NOT_CHECKED
    assert [r["url"] for r in results] == [BAD, DOWN, OK]
    assert [key in r for r in results] == [True, False, True]


@pytest.mark.parametrize(("module", "flag"), CLIS, ids=IDS)
def test_exit_code_when_all_urls_are_checked(run, module, flag):
    assert run(module, [OK], flag)[0] == 0
    assert run(module, [OK, BAD])[0] == 0
    assert run(module, [OK, BAD], flag)[0] == 1


@pytest.mark.parametrize("module", [run_a11y_scan, check_cwv], ids=IDS)
def test_argument_error_exits_2(module, monkeypatch):
    monkeypatch.setattr(sys, "argv", [module.__name__])
    with pytest.raises(SystemExit) as exc:
        module.main()
    assert exc.value.code == 2


@pytest.mark.parametrize(("module", "flag"), CLIS, ids=IDS)
def test_output_summary_has_reasons(run, tmp_path, module, flag):
    output = tmp_path / "result.json"

    code, summary, _ = run(module, [OK, DOWN], flag, "--output", str(output))

    assert code == NOT_CHECKED
    assert summary["count"] == 2
    assert [e["url"] for e in summary["errors"]] == [DOWN]
    assert json.loads(output.read_text(encoding="utf-8"))[1] == summary["errors"][0]


def test_cwv_shows_unsupported_metric_as_unknown(run):
    code, results, _ = run(check_cwv, [NO_LCP], "--fail-on-poor")

    assert code == 0
    assert results[0]["metrics"]["lcp_ms"] is None
    assert results[0]["judgement"]["lcp_ms"] == "unknown"
    assert results[0]["judgement"]["cls"] == "good"


def test_cwv_without_any_supported_metric_is_not_checked(run):
    code, results, _ = run(check_cwv, [NO_METRICS])

    assert code == NOT_CHECKED
    assert results[0]["error"]


def test_a11y_stderr_counts_unchecked_urls_apart_from_violations(run):
    _, _, err = run(run_a11y_scan, [BAD, DOWN, BROKEN])

    assert "violations: 1" in err
    assert "検査できなかった URL: 2" in err


def test_missing_axe_stops_with_install_command(run, launch, monkeypatch):
    monkeypatch.setattr(run_a11y_scan, "is_available", lambda: False)

    code, results, err = run(run_a11y_scan, [OK])

    assert code == NOT_CHECKED
    assert "axe-playwright-python" in results[0]["error"]
    assert "violations_count" not in results[0]
    assert "violations: 0" not in err
    assert "uv pip install" in err
    launch.assert_not_called()
