"""新しい指摘の出所の記録（#4850 の受け入れ条件 11・決定 10）。相手役は偽物に差し替え、git は一時の origin で本物を打つ。"""

from __future__ import annotations

from ._axes import axes

from pathlib import Path
from types import SimpleNamespace
from typing import Optional

import pytest

from ndf.adapters import git
from ndf.domains.crossreview import changes, drive_origins, report_decide
from ndf.domains.crossreview import finish_decide as fin

from ._repos import BRANCH, Repos, commit, count_git, sh
from .test_crossreview_report import _state
from .test_crossreview_run import FAIL, IMPACT, Fake, _run
from .test_crossreview_run import _state as _saved


def test_blame_lines_reads_every_line_of_a_file_with_one_blame(repos: Repos, monkeypatch) -> None:
    start = commit(repos.main, "f.py", "a\nb\nc\n", "起点")
    changed = commit(repos.main, "f.py", "a\nB\nc\n", "2 行目を変える")
    added = commit(repos.main, "f.py", "a\nB\nc\nd\n", "4 行目を足す")
    g = git.Git(repos.main)
    calls = count_git(monkeypatch)
    # 範囲の境界の行は None、ファイルの行数を超える行は無い
    assert changes.blame_lines(g, start, added, "f.py", [4, 2, 1, 2, 9]) == {1: None, 2: changed, 4: added}
    assert sum("blame" in args for args in calls) == 1


@pytest.mark.parametrize(
    ("path", "lines"),
    [("nope.py", [1]), ("../outside.py", [1]), ("/etc/hostname", [1]), ("f.py", [9]), ("f.py", []), ("empty.py", [1]), ("a\nb", [1])],
)
def test_blame_lines_is_empty_for_a_line_it_cannot_read(repos: Repos, path: str, lines: list[int]) -> None:
    start = commit(repos.main, "f.py", "a\n", "起点")
    head = commit(repos.main, "empty.py", "", "空のファイル")
    assert changes.blame_lines(git.Git(repos.main), start, head, path, lines) == {}


def _at(text: str, path: str, line: Optional[int] = None) -> dict:
    place = {"path": path} | ({} if line is None else {"line": line})
    return {"text": text, **axes("minor"), "impact": IMPACT, **place}


def _origins(state: dict) -> dict[str, str]:
    return {f["text"]: f["origin"] for f in state["findings"] if "origin" in f}


def test_issue_4850_11_new_findings_are_counted_by_where_their_line_came_from(
    repos: Repos, wt: Path, tmp_path: Path, capsys, monkeypatch, hub
) -> None:
    """修正のコミットが変えた行は fix、ほかのコミットは change、変わっていない行は earlier、行の無い指摘は unknown と記録し、
    ラウンドの記録の数と合う。送信で下に入った別の書き手のコミットは、修正のコミットに数えない。"""
    said = [
        _at("修正の行", "fix0.txt", 1),
        _at("ほかの人の行", "other.txt", 1),
        _at("前からある行", "doc.md", 1),
        _at("行が無い", "doc.md"),
        _at("今のファイルに無い行", "doc.md", 999),
    ]
    fake = Fake(tmp_path / "st", {"codex": [["一つ目"], said], "kiro": [[], []]})

    def other_push() -> None:
        sh(repos.other, "pull", "-q", "--rebase", "origin", BRANCH)
        commit(repos.other, "other.txt", "別の書き手\n", "別の push")
        sh(repos.other, "push", "-q", "origin", f"HEAD:refs/heads/{BRANCH}")

    fake.after_commit = other_push
    code, got = _run(capsys, monkeypatch, fake, wt)
    assert (code, got["status"]) == (0, "ok")
    state = _saved(fake.state_dir)
    first, second = state["rounds"]
    assert first["fixes"] == [first["fix"]["pushed"]]
    assert "origins" not in first and second["scope"] == "since"
    assert second["origins"] == {"fix": 1, "change": 1, "earlier": 1, "unknown": 2}
    assert _origins(state) == {
        "修正の行": "fix",
        "ほかの人の行": "change",
        "前からある行": "earlier",
        "行が無い": "unknown",
        "今のファイルに無い行": "unknown",
    }
    assert "| fix 1・change 1・earlier 1・unknown 2 |" in hub.comments[-1][2]


def test_issue_4850_11_a_line_changed_again_after_the_fix_is_a_change(repos: Repos, wt: Path, tmp_path: Path, capsys, monkeypatch) -> None:
    """前のラウンドの修正の行を、後から人のコミットが変えれば change。変えていない修正の行は fix のまま。"""
    state_dir = tmp_path / "st"
    stopped = Fake(state_dir, {"codex": [["一つ目", "二つ目"], FAIL, FAIL], "kiro": [[], FAIL, FAIL]})
    _run(capsys, monkeypatch, stopped, wt)
    sh(repos.other, "pull", "-q", "--rebase", "origin", BRANCH)
    lines = (repos.other / "fix0.txt").read_text(encoding="utf-8").splitlines()
    assert len(lines) == 2
    commit(repos.other, "fix0.txt", f"人が直した\n{lines[1]}", "同じ行を直す")
    sh(repos.other, "push", "-q", "origin", f"HEAD:refs/heads/{BRANCH}")
    fake = Fake(state_dir, {"codex": [[_at("直し直した行", "fix0.txt", 1), _at("修正のままの行", "fix0.txt", 2)]], "kiro": [[]]})
    code, got = _run(capsys, monkeypatch, fake, wt)
    assert (code, got["status"]) == (0, "ok")
    state = _saved(state_dir)
    assert state["rounds"][1]["origins"] == {"fix": 1, "change": 1, "earlier": 0, "unknown": 0}
    assert _origins(state) == {"直し直した行": "change", "修正のままの行": "fix"}


def test_issue_4850_11_a_resent_fix_is_recorded_as_the_fix_of_its_round(
    repos: Repos, wt: Path, tmp_path: Path, capsys, monkeypatch
) -> None:
    """前の起動が送れなかった修正を次の起動が送り直しても、そのラウンドの修正のコミットに数える。"""
    state_dir = tmp_path / "st"
    hook = repos.origin / "hooks" / "pre-receive"
    hook.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
    hook.chmod(0o755)
    _run(capsys, monkeypatch, Fake(state_dir, {"codex": [["一つ目"]], "kiro": [[]]}), wt)
    assert "fixes" not in _saved(state_dir)["rounds"][0]
    hook.unlink()
    fake = Fake(state_dir, {"codex": [[_at("修正の行", "fix0.txt", 1)]], "kiro": [[]]})
    code, got = _run(capsys, monkeypatch, fake, wt)
    assert (code, got["status"]) == (0, "ok")
    state = _saved(state_dir)
    assert state["rounds"][0]["fixes"] == [state["rounds"][0]["fix"]["pushed"]]
    assert state["rounds"][1]["origins"]["fix"] == 1


def test_issue_4850_11_a_fix_before_an_unread_round_is_still_a_fix(monkeypatch) -> None:
    """相手役が読めずに止まったラウンドを挟むと差分の起点はその前のラウンドになるので、起点のラウンドの修正の行は fix。"""
    rounds = [{"round": 1, "fixes": ["c1"]}, {"round": 2, "verdict": fin.INCOMPLETE_REVIEWERS}, {"round": 3}]
    marked: dict[str, str] = {}
    journal = SimpleNamespace(rows={"r3-1": {"path": "f.py", "line": 1}}, arrived=["r3-1"], mark_origins=marked.update)
    run = SimpleNamespace(data={"rounds": rounds}, journal=journal, g=None)
    prep = SimpleNamespace(scope=SimpleNamespace(base="read1"), head="c1")
    monkeypatch.setattr(changes, "blame_lines", lambda *_: {1: "c1"})
    drive_origins.record_origins(run, rounds[-1], prep)
    assert marked == {"r3-1": "fix"}
    assert rounds[-1]["origins"] == {"fix": 1, "change": 0, "earlier": 0, "unknown": 0}


def test_comment_counts_the_origins_of_the_new_findings() -> None:
    data = _state()
    data["rounds"][1]["origins"] = {"fix": 2, "change": 0, "earlier": 1, "unknown": 0}
    body = report_decide.comment(7, data, fin.MAX_ROUNDS)
    assert "| 直した指摘 | 新しい指摘の出所 |" in body
    assert "| r1-1 | — |" in body
    assert "| fix 2・change 0・earlier 1・unknown 0 |" in body
