"""順序の比較の実験版（#6042）の主な流れを、偽の claude とテストの実行で確かめる。"""

from __future__ import annotations

import argparse
import importlib.util
import json
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "experimental" / "ndf" / "order_experiment.py"
spec = importlib.util.spec_from_file_location("order_experiment", SCRIPT)
assert spec and spec.loader
oe = importlib.util.module_from_spec(spec)
spec.loader.exec_module(oe)

CODE, TEST = "plugins/ndf/src/ndf/a.py", "plugins/ndf/tests/test_a.py"
GIT = ("git", "-c", "user.name=t", "-c", "user.email=t@example.invalid")
DESIGN_FIRST = (("Write", oe.DESIGN), ("Write", TEST), ("Write", CODE), ("Bash", "uv run pytest"), ("Edit", CODE), ("Edit", oe.DESIGN))


def _stream(*uses: tuple[str, str], **result: object) -> str:
    """`(Tool, パスかコマンド)` を順に呼んだ stream-json。"""
    rows: list[dict] = [{"type": "system", "subtype": "init"}]
    for tool, value in uses:
        key = "command" if tool == "Bash" else "file_path"
        rows.append({"type": "assistant", "message": {"content": [{"type": "tool_use", "name": tool, "input": {key: value}}]}})
    done = {"type": "result", "subtype": "success", "result": "済み", "total_cost_usd": 2.0, "modelUsage": {"m": {"outputTokens": 5}}}
    return "\n".join(json.dumps(r) for r in [*rows, {**done, **result}])


def test_count_edits_reads_order_rework_and_design_rewrites() -> None:
    stream = _stream(*DESIGN_FIRST)
    assert oe.count_edits(stream, "A") == {"order_kept": True, "reworks": 1, "design_rewrites": 1}
    assert oe.count_edits(stream, "B") == {"order_kept": False, "reworks": 1, "design_rewrites": None}


def test_checkout_has_only_the_start_commit(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """AI が後のコミット（答え）を読めない。"""
    source = tmp_path / "source"
    source.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=source, check=True)
    for text in ("前", "答え"):
        (source / "a.txt").write_text(text, encoding="utf-8")
        subprocess.run(["git", "add", "-A"], cwd=source, check=True)
        subprocess.run([*GIT, "commit", "-qm", text], cwd=source, check=True)
    monkeypatch.setattr(oe, "REPO", source)
    oe.checkout("HEAD^1", tmp_path / "place")
    assert (tmp_path / "place" / "a.txt").read_text(encoding="utf-8") == "前"
    assert oe._out("git", "log", "--all", "--format=%s", cwd=tmp_path / "place") == "start\n"


def _trial(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stream: str) -> dict:
    """偽の claude で条件 A の試行を 1 つ流す。1 回目の起動が実装、2 回目がレビュー。"""

    def checkout(_commit: str, place: Path) -> None:
        place.mkdir(parents=True)
        subprocess.run(["git", "init", "-q"], cwd=place, check=True)
        subprocess.run([*GIT, "commit", "-q", "--allow-empty", "-m", "start"], cwd=place, check=True)

    def call_claude(argv: list[str], prompt: str, _seconds: float, cwd: Path, _options: object) -> object:
        if "--json-schema" in argv:
            assert "設計の中身" in prompt, "レビューへ差分を渡す"
            answer = {"mismatches": [{"claim": "c", "actual": "a"}], "criteria": [{"text": "x", "met": True}, {"text": "y", "met": False}]}
            return oe.claude.parse_reply(json.dumps({"type": "result", "structured_output": answer, "total_cost_usd": 0.5}))
        (cwd / oe.DESIGN).write_text("設計の中身", encoding="utf-8")
        return oe.claude.parse_reply(stream)._replace(launched=True, seconds=120.0)

    monkeypatch.setattr(oe, "checkout", checkout)
    monkeypatch.setattr(oe.claude, "call_claude", call_claude)
    monkeypatch.setattr(oe, "passed_tests", lambda _place, _merge: {"t::new", "t::old"})
    args = argparse.Namespace(work=tmp_path, model="m", effort="high", budget=10, review_budget=2)
    ref = {"merge": "abc", "title": "題", "body": "本文 {波括弧}", "wanted": ["t::new", "t::new2"], "kept": ["t::old", "t::old2"]}
    return oe.trial({"issue": 1, "impact": "通常", "lines": 10}, ref, "A", args, tmp_path / "saved")


def test_trial_measures_and_table_shows_it(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    row = _trial(tmp_path, monkeypatch, _stream(*DESIGN_FIRST))
    assert (row["seconds"], row["usd"], row["tokens"], row["finished"]) == (120.0, 2.0, 5, True)
    assert (row["wanted_passed"], row["wanted"], row["broken"]) == (1, 2, 1)
    assert (row["mismatches"], row["criteria_met"], row["criteria"]) == (1, 1, 2)
    assert (tmp_path / "saved" / oe.DESIGN).exists(), "人が読んで確かめる設計書を残す"
    line = next(x for x in oe.table([row]).splitlines() if x.startswith("| 通常 | A |"))
    assert "| 1 / 1 | 1 / 1 | 2.0（2.0〜2.0） | 2.0（2.0〜2.0） |" in line
    assert "| 50.0（50.0〜50.0） | 1 | 50.0（50.0〜50.0） |" in line


def test_budget_stop_is_a_result_but_usage_limit_is_not(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    row = _trial(tmp_path, monkeypatch, _stream(is_error=True, subtype="error_max_budget_usd"))
    assert row["finished"] is False
    assert "mismatches" not in row
    with pytest.raises(SystemExit, match="同じコマンドで続ける"):
        _trial(tmp_path, monkeypatch, _stream(is_error=True, subtype="success", api_error_status=429))


def test_estimate_multiplies_cases_conditions_and_times() -> None:
    assert "= 約 18 ドル" in oe.estimate([{"usd": 1.0}, {"usd": 2.0}], 2, 10, 2)
