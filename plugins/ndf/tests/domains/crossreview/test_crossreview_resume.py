"""修正担当が前のラウンドの会話を続けるかの判断 `resume_decide`（#4013。純粋な関数）と、11.0.54 から移した状態の続き（#4850）。"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Optional

import pytest

from ndf.domains.crossreview import cli, store
from ndf.domains.crossreview import finish_decide as fin
from ndf.domains.crossreview import resume_decide as rd
from ndf.domains.crossreview import rounds_decide

from ._repos import BRANCH, Repos, run_cli
from .test_crossreview_run import PR, Fake, _run

MARGIN = 50000


def _prev(
    context: Optional[int] = 244412,
    window: Optional[int] = 1000000,
    finished: bool = True,
    taken: bool = True,
    compacted: bool = False,
) -> rd.Previous:
    return rd.Previous("s1", finished, taken, compacted, context, window)


def test_continues_when_the_last_fixer_finished_and_the_context_fits() -> None:
    assert rd.choose(_prev(), 244412, MARGIN) == rd.Choice(True, None)


def test_a_context_that_does_not_fit_the_window_starts_a_new_conversation() -> None:
    assert rd.choose(_prev(131115, 200000), 131115, MARGIN) == rd.Choice(False, rd.LARGE)


def test_the_sum_equal_to_the_window_continues_and_one_more_does_not() -> None:
    assert rd.choose(_prev(400000), 550000, MARGIN) == rd.Choice(True, None)
    assert rd.choose(_prev(400001), 550000, MARGIN) == rd.Choice(False, rd.LARGE)
    assert rd.choose(_prev(0), 0, MARGIN) == rd.Choice(True, None)


@pytest.mark.parametrize(
    ("previous", "reason"),
    [
        (None, rd.FIRST),
        (_prev(finished=False), rd.FAILED),
        (_prev(taken=False), rd.NOT_TAKEN),
        (_prev(compacted=True), rd.COMPACTED),
        (_prev(context=None), rd.UNREAD),
        (_prev(window=None), rd.UNREAD),
        # 上の行が先に当たる
        (_prev(finished=False, taken=False), rd.FAILED),
    ],
)
def test_each_condition_starts_a_new_conversation_with_its_reason(previous: Optional[rd.Previous], reason: str) -> None:
    assert rd.choose(previous, 0, MARGIN) == rd.Choice(False, reason)


def test_growth_of_a_new_conversation_is_its_context() -> None:
    assert rd.grown(244412, None, False, 1000000) == 244412


def test_growth_of_a_continued_conversation_is_the_difference() -> None:
    assert rd.grown(300000, 131115, False, 1000000) == 168885
    assert rd.grown(100000, 131115, False, 1000000) == 0


def test_growth_after_an_automatic_summary_is_the_whole_window() -> None:
    assert rd.grown(1000, None, True, 1000000) == 1000000
    assert rd.grown(1000, None, True, None) == 0


def test_growth_without_a_readable_context_is_zero() -> None:
    assert rd.grown(None, None, False, 1000000) == 0
    assert rd.grown(None, 131115, False, 1000000) == 0


# --- 11.0.54 から移した状態の続き（#4850 の決定 13） ---------------------------------------------

SLUG = "octo/repo"


def _as_11_0_54(capsys, monkeypatch, repos: Repos, wt: Path, script: dict, *extra: str) -> Path:
    """11.0.54 の保存先（プランの作業場所の下）で回し、後で足したキー（`kind`・`last` など）を持たない形にする。"""
    old = repos.main / ".git" / "ndf" / "state" / "progress-work" / "m1" / "g0" / "cross-review"
    _run(capsys, monkeypatch, Fake(old, script), wt, *extra)
    path = old / store.STATE_NAME.format(pr=PR)
    data = store.read_object(path)
    for row in data["rounds"]:
        for key in ("kind", "last", "extended", "tests", "critical_like"):
            row.pop(key, None)
    store.write_object(path, {**data, "target_repo": SLUG})
    return old


def _run_default(capsys, monkeypatch, repos: Repos, wt: Path, script: dict) -> tuple[dict, list[dict], Fake]:
    """`--state-dir` を省いた起動。返すのは結果・新しい保存先のラウンド・偽物。"""
    layout = store.layout_for(None, SLUG, repos.main)
    fake = Fake(layout.pr_dir(PR), script)
    monkeypatch.setattr(cli, "LAUNCH", fake)
    argv = ["run", "--pr", str(PR), "--repo", SLUG, "--base", "origin/main", "--worktree", str(wt), "--branch", BRANCH]
    _, got = run_cli(capsys, *argv, "--reviewer", "codex", "--reviewer", "kiro")
    return got, store.read_object(store.resolve(layout, PR).path)["rounds"], fake


def test_issue_4850_10_a_migrated_fix_gets_one_extension_round(repos: Repos, wt: Path, capsys, monkeypatch) -> None:
    _as_11_0_54(capsys, monkeypatch, repos, wt, {"codex": [["一つ目"], ["二つ目"], ["一つ目"]], "kiro": [[], [], []]})
    old = repos.main / ".git" / "ndf" / "state" / "progress-work" / "m1" / "g0" / "cross-review" / store.STATE_NAME.format(pr=PR)
    data = store.read_object(old)
    data["rounds"][-1] |= {"verdict": rounds_decide.CHANGES_REQUIRED, "fix": data["rounds"][0]["fix"]}
    store.write_object(old, data)
    got, rounds, _ = _run_default(capsys, monkeypatch, repos, wt, {"codex": [["x"]] * 3 + [[]], "kiro": [[]] * 4})
    assert [(r["kind"], r.get("extended")) for r in rounds] == [("normal", None)] * 3 + [("extension", "rerun")]
    assert any("移した" in w for w in got["warnings"])


def test_issue_4850_10_a_migrated_error_resumes_with_the_remaining_normal_rounds(repos: Repos, wt: Path, capsys, monkeypatch) -> None:
    _as_11_0_54(capsys, monkeypatch, repos, wt, {"codex": [["一つ目"], []], "kiro": [[], []]})
    old = repos.main / ".git" / "ndf" / "state" / "progress-work" / "m1" / "g0" / "cross-review" / store.STATE_NAME.format(pr=PR)
    data = store.read_object(old)
    data["rounds"][-1]["verdict"] = fin.ERROR
    store.write_object(old, data)
    _, rounds, _ = _run_default(capsys, monkeypatch, repos, wt, {"codex": [[]] * 3, "kiro": [[]] * 3})
    assert [(r["round"], r["kind"]) for r in rounds] == [(1, "normal"), (2, "normal"), (3, "normal")]


def test_issue_4850_10_a_migrated_fix_result_is_taken_in_once(repos: Repos, wt: Path, capsys, monkeypatch) -> None:
    old = _as_11_0_54(capsys, monkeypatch, repos, wt, {"codex": [["一つ目"], []], "kiro": [[], []]})
    path = old / store.STATE_NAME.format(pr=PR)
    data = store.read_object(path)
    # 1 ラウンド目の修正担当が結果を書いた直後に止まった形
    fix = data["rounds"][0].pop("fix")
    data["rounds"] = data["rounds"][:1]
    for row in data["findings"]:
        row |= {"outcome": fin.UNRESOLVED}
    store.write_object(path, data)
    result_file = old / store.FIX_RESULT_NAME.format(pr=PR)
    body = {"pr": PR, "commit": fix["commit"], "findings": [{"id": data["findings"][0]["id"], "outcome": fin.FIXED}]}
    store.write_object(result_file, body)
    _, rounds, _ = _run_default(capsys, monkeypatch, repos, wt, {"codex": [[]] * 3, "kiro": [[]] * 3})
    taken = rounds[0]["fix"]
    assert taken["commit"] == fix["commit"]
    _, again, fake = _run_default(capsys, monkeypatch, repos, wt, {"codex": [[]] * 3, "kiro": [[]] * 3})
    assert again[0]["fix"] == taken and "claude" not in fake.calls


def test_run_sweeps_old_state_of_closed_prs_at_the_start(repos: Repos, wt: Path, capsys, monkeypatch) -> None:
    """`run` は始めに、30 日を過ぎて PR が閉じた保存先を消す（#4850 の決定 1）。"""
    layout = store.layout_for(None, SLUG, repos.main)
    stale = layout.pr_dir(7) / store.STATE_NAME.format(pr=7)
    store.write_object(stale, {"pr": 7})
    os.utime(stale, (0, 0))
    asked: list[int] = []
    real = cli.HUB
    monkeypatch.setattr(cli, "HUB", lambda *a: real(*a)._replace(closed=lambda pr: asked.append(pr) or True))
    _run_default(capsys, monkeypatch, repos, wt, {"codex": [[]], "kiro": [[]]})
    assert asked == [7] and not stale.parent.exists()
