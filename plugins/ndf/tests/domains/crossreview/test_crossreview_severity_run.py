"""重さの表を起動で使う（`ndf cross-review run`）。#5271 の受け入れ条件 1 と、表を読めないときの止まり方。"""

from __future__ import annotations

from pathlib import Path

from ndf.domains.crossreview import cli, severity_decide

from ._repos import BRANCH, run_cli
from .test_crossreview_run import IMPACT, PR, Fake, Recording, _run, _state


def test_issue_5271_a_broken_severity_table_stops_before_any_agent(wt: Path, tmp_path: Path, capsys, monkeypatch) -> None:
    """#5271（決定 12）: 重さの表を読めないリリース対象は、相手役を起動せず `precondition` で止める。"""

    def broken():
        raise severity_decide.TableInvalid("data/review-severity.json の rules が空か並びでない")

    monkeypatch.setattr(severity_decide, "load_severity_table", broken)
    fake = Fake(tmp_path / "st", {"codex": [[]], "kiro": [[]]})
    monkeypatch.setattr(cli, "LAUNCH", fake)
    argv = ["run", "--pr", str(PR), "--state-dir", str(fake.state_dir), "--base", "origin/main", "--worktree", str(wt)]
    code, got = run_cli(capsys, *argv, "--branch", BRANCH, "--reviewer", "codex", "--reviewer", "kiro")
    assert (got["status"], got["cause"]["kind"]) == ("stopped", "precondition") and code != 0
    assert fake.calls == []


def test_issue_5271_the_reviewer_is_asked_for_the_axes_and_the_run_decides_the_severity(
    wt: Path, tmp_path: Path, capsys, monkeypatch
) -> None:
    """#5271（受け入れ条件 1）: 相手役への指示の返す形は 3 つの軸を持ち `severity` を持たない。相手役が `severity` だけを返した指摘は
    minor で、修正担当を起動しない。"""
    fake = Recording(tmp_path / "st", {"codex": [[{"text": "止まる", "severity": "critical", "impact": IMPACT}]], "kiro": [[]]})
    code, got = _run(capsys, monkeypatch, fake, wt)
    assert (code, got["status"]) == (0, "ok") and "claude" not in fake.calls
    review = next(p for a, _, p in fake.prompts if a == "codex")
    shape = review.splitlines()[-1]
    assert all(f'"{key}"' in shape for key in ("effect", "where", "defenses")) and '"severity"' not in shape
    [row] = _state(fake.state_dir)["findings"]
    assert (row["severity"], row["rule"]) == ("minor", "invalid_axes")
