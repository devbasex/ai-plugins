"""ラウンドの上限と、1 ラウンド目の範囲（#3780。`test_crossreview_run.py` の行数の上限のため分けた）と、PR を通した通常ラウンドと延長ラウンド（#4850）。"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from ndf.adapters import git
from ndf.domains.crossreview import changes, cli
from ndf.domains.crossreview import finish_decide as fin
from ndf.domains.crossreview import rounds_decide as rd

from ._repos import BRANCH, Repos, commit, run_cli, sh
from .test_crossreview_run import FAIL, IMPACT, Fake, Recording, _run, _state

CHANGES_REQUIRED = rd.CHANGES_REQUIRED


@pytest.mark.parametrize("purpose", ["code", "design"])
def test_passed_max_rounds_is_the_limit(wt: Path, tmp_path: Path, capsys, monkeypatch, purpose: str) -> None:
    """受け入れ条件 3: `--max-rounds` を渡せば、目的によらずその数で止まる。"""
    fake = Fake(tmp_path / "st", {"codex": [["一つ目"], ["二つ目"], ["三つ目"]], "kiro": [[], [], []]})
    _run(capsys, monkeypatch, fake, wt, "--purpose", purpose, "--max-rounds", "2")
    state = _state(fake.state_dir)
    assert len(state["rounds"]) == 2
    assert state["rounds"][-1]["verdict"] != fin.CONVERGED


@pytest.mark.parametrize("purpose", ["code", "design"])
def test_first_round_reads_the_full_diff(repos: Repos, wt: Path, tmp_path: Path, capsys, monkeypatch, purpose: str) -> None:
    """受け入れ条件 4: 1 ラウンド目は、相手役の全員へ比較基点から HEAD までの差分の全体を渡す。"""
    # PR のコミットを 2 つにして、最後のコミットだけの差分と全体の差分を区別する
    commit(repos.other, "second.txt", "二つ目\n", "二つ目のコミット")
    sh(repos.other, "push", "-q", "origin", f"HEAD:refs/heads/{BRANCH}")
    sh(repos.main, "fetch", "-q", "origin")
    fake = Recording(tmp_path / "st", {"codex": [[]], "kiro": [[]]})
    _run(capsys, monkeypatch, fake, wt, "--purpose", purpose)
    assert _state(fake.state_dir)["rounds"][0]["scope"] == "full"
    first = [prompt for _, name, prompt in fake.prompts if name.startswith("round1-")]
    assert len(first) == 2
    want = changes.review_diff(git.Git(wt), "origin/main", "HEAD")
    assert "+## セクション B" in want and "+二つ目" in want
    for prompt in first:
        found = re.search(r"差分は (\S+?)（範囲: full）", prompt)
        assert found is not None
        # 資料のディレクトリは実行の終わりに消えるので、偽物が起動の時に写した中身を読む
        assert fake.inputs[Path(found.group(1)).name] == want


@pytest.mark.parametrize(
    ("extra", "limit"),
    [
        ((), 4),
        (("--purpose", "code"), 4),
        (("--purpose", "design"), 3),
        (("--purpose", "design", "--max-rounds", "7"), 7),
        (("--max-rounds", "1"), 1),
    ],
)
def test_default_max_rounds_depends_on_the_purpose(tmp_path: Path, monkeypatch, extra: tuple[str, ...], limit: int) -> None:
    """受け入れ条件 3: `--max-rounds` を省けば設計の PR は 3、ほか（`code`・省略時）は 4。渡せばその値が勝つ。"""
    # 一時の場所は git の作業場所でないので、ランタイムの設定は無い扱いにする
    monkeypatch.setattr(cli, "_policy", lambda wt: cli.Policy(wt, None))
    argv = ["run", "--pr", "1", "--state-dir", str(tmp_path / "st"), "--worktree", str(tmp_path), "--branch", "b"]
    argv += ["--base", "origin/main", "--reviewer", "codex", "--reviewer", "kiro", *extra]
    assert cli._run_config(cli._parser().parse_args(argv)).max_rounds == limit


# --- PR を通した通常ラウンドと延長ラウンド（#4850 の決定 2・4） ---------------------------------------------

CRITICAL = {"severity": "critical", "impact": IMPACT}


def _kinds(state_dir: Path) -> list[tuple]:
    """ラウンドの番号・種類・延長の理由・最後か・範囲・判定。"""
    rows = _state(state_dir)["rounds"]
    return [(r["round"], r["kind"], r.get("extended"), r["last"], r["scope"], r["verdict"]) for r in rows]


def _fixes(fake: Fake) -> int:
    return sum(1 for spec in fake.launches if spec.agent == "claude" and "--restricted" not in spec.argv)


def test_issue_4850_1_rerun_after_the_limit_runs_only_the_next_round_on_the_fix_diff(wt: Path, tmp_path: Path, capsys, monkeypatch) -> None:
    """受け入れ条件 1・2: 上限で止まった PR に同じコマンドを打ち直すと、続きの番号の延長ラウンドが 1 つだけ回り、全差分を読まない。"""
    st = tmp_path / "st"
    _run(capsys, monkeypatch, Fake(st, {"codex": [["一つ目"], ["二つ目"]], "kiro": [[], []]}), wt, "--max-rounds", "2")
    assert [k[-1] for k in _kinds(st)] == [CHANGES_REQUIRED, fin.MAX_ROUNDS]
    again = Fake(st, {"codex": [["三つ目"], ["四つ目"]], "kiro": [[], []]})
    code, got = _run(capsys, monkeypatch, again, wt, "--max-rounds", "2")
    assert _kinds(st)[2:] == [(3, rd.EXTENSION, rd.RERUN, True, "since", fin.MAX_ROUNDS)]
    assert (got["metrics"]["rounds"], sorted(again.calls)) == (1, ["claude", "codex", "kiro"])


def test_issue_4850_3_commit_after_convergence_runs_one_extension_round_on_its_diff(
    repos: Repos, wt: Path, tmp_path: Path, capsys, monkeypatch
) -> None:
    """受け入れ条件 3: 収束した後に修正のコミットが足された PR は、通常ラウンドが残っていても延長ラウンド 1 つでその差分だけを読む。"""
    st = tmp_path / "st"
    _run(capsys, monkeypatch, Fake(st, {"codex": [[]], "kiro": [[]]}), wt)
    sh(repos.other, "pull", "-q", "--rebase", "origin", BRANCH)
    commit(repos.other, "later.txt", "後から\n", "後から足した修正")
    sh(repos.other, "push", "-q", "origin", f"HEAD:refs/heads/{BRANCH}")
    again = Recording(st, {"codex": [[]], "kiro": [[]]})
    _run(capsys, monkeypatch, again, wt)
    assert _kinds(st) == [(1, rd.NORMAL, None, False, "full", fin.CONVERGED), (2, rd.EXTENSION, rd.RERUN, True, "since", fin.CONVERGED)]
    prompts = [p for a, name, p in again.prompts if name.startswith("round2-")]
    assert prompts and all("（範囲: since" in p for p in prompts)


def test_issue_4850_4_critical_in_the_extension_round_continues_until_it_is_gone(wt: Path, tmp_path: Path, capsys, monkeypatch) -> None:
    """受け入れ条件 4: 掛け直しの延長ラウンドで critical が出れば、延長ラウンドを足して相手役にその修正を読ませ、0 件で収束する。"""
    st = tmp_path / "st"
    _run(capsys, monkeypatch, Fake(st, {"codex": [[]], "kiro": [[]]}), wt, "--max-rounds", "1")
    sh(wt, "commit", "-q", "--allow-empty", "-m", "足した")
    sh(wt, "push", "-q", "origin", f"HEAD:refs/heads/{BRANCH}")
    again = Fake(st, {"codex": [[{"text": "消える", **CRITICAL}], []], "kiro": [[], []]})
    code, got = _run(capsys, monkeypatch, again, wt, "--max-rounds", "1")
    assert [k[1:3] + (k[-1],) for k in _kinds(st)[1:]] == [
        (rd.EXTENSION, rd.RERUN, CHANGES_REQUIRED),
        (rd.EXTENSION, rd.CRITICAL_FIXED, fin.CONVERGED),
    ]
    assert (got["status"], got["metrics"]["rounds"]) == ("ok", 2)


def test_issue_4850_4_critical_left_without_reserve_goes_back_to_a_person(wt: Path, tmp_path: Path, capsys, monkeypatch) -> None:
    """決定 4・不変条件 I2: 予備延長枠の残らない最後のラウンドで critical が残れば、修正担当を起動せず incomplete で人へ戻す。"""
    st = tmp_path / "st"
    said = [[{"text": t, **CRITICAL}] for t in ("一つ目が消える", "二つ目が消える", "三つ目が消える")]
    fake = Fake(st, {"codex": said, "kiro": [[], [], []]})
    code, got = _run(capsys, monkeypatch, fake, wt, "--max-rounds", "1")
    assert [k[1:3] + (k[-1],) for k in _kinds(st)] == [
        (rd.NORMAL, None, CHANGES_REQUIRED),
        (rd.EXTENSION, rd.CRITICAL_FIXED, CHANGES_REQUIRED),
        (rd.EXTENSION, rd.CRITICAL_FIXED, fin.MAX_ROUNDS),
    ]
    assert _fixes(fake) == 2
    assert (got["status"], got["cause"]["kind"]) == ("stopped", "incomplete")
    assert [g["name"] for g in got["gaps"]] == ["r3-1"]


def test_issue_4850_9_rerun_after_an_error_starts_from_the_next_round(wt: Path, tmp_path: Path, capsys, monkeypatch) -> None:
    """受け入れ条件 9: 誤りで止まった実行の後は、記録の最後のラウンドの次の番号から、通常ラウンドの残りで始まる。"""
    st = tmp_path / "st"
    # 2 ラウンド目の kiro は起動し直しても読めず、席を埋めた claude も読めない（#3955）
    _run(capsys, monkeypatch, Fake(st, {"codex": [["一つ目"], []], "kiro": [[], FAIL, FAIL], "claude": [FAIL]}), wt)
    assert _kinds(st)[-1][-1] == fin.INCOMPLETE_REVIEWERS
    _run(capsys, monkeypatch, Fake(st, {"codex": [[]], "kiro": [[]], "claude": [[]]}), wt)
    assert _kinds(st)[2] == (3, rd.NORMAL, None, False, "since", fin.CONVERGED)


def test_rerun_without_reserve_launches_nobody_until_a_gate_rejection_adds_one(wt: Path, tmp_path: Path, capsys, monkeypatch) -> None:
    """決定 4: 予備延長枠（2）を使い切った PR の掛け直しは、誰も起動せずに incomplete で返す。変更要求の回数を渡せば 1 つ回る。"""
    st = tmp_path / "st"
    for n in range(3):
        _run(capsys, monkeypatch, Fake(st, {"codex": [[f"{n} つ目"]], "kiro": [[]]}), wt, "--max-rounds", "1")
    assert [k[1:3] for k in _kinds(st)] == [(rd.NORMAL, None), (rd.EXTENSION, rd.RERUN), (rd.EXTENSION, rd.RERUN)]
    idle = Fake(st, {})
    code, got = _run(capsys, monkeypatch, idle, wt, "--max-rounds", "1")
    assert (got["status"], got["cause"]["kind"], idle.calls, len(_kinds(st))) == ("stopped", "incomplete", [], 3)
    assert [g["kind"] for g in got["gaps"]] == [fin.GAP_NO_EXTENSION]
    _run(capsys, monkeypatch, Fake(st, {"codex": [[]], "kiro": [[]]}), wt, "--max-rounds", "1", "--gate-rejections", "1")
    assert _kinds(st)[-1][:3] == (4, rd.EXTENSION, rd.REJECTED_BY_GATE)
    assert _state(st)[rd.GATE_REJECTIONS] == 1


def test_negative_gate_rejections_is_invalid(wt: Path, tmp_path: Path, capsys, monkeypatch) -> None:
    monkeypatch.setattr(cli, "LAUNCH", Fake(tmp_path / "st", {}))
    argv = [
        "run",
        "--pr",
        "1",
        "--state-dir",
        str(tmp_path / "st"),
        "--base",
        "origin/main",
        "--worktree",
        str(wt),
        "--gate-rejections",
        "-1",
    ]
    code, got = run_cli(capsys, *argv, "--reviewer", "codex", "--reviewer", "kiro")
    assert (code != 0, got["cause"]["kind"]) == (True, "invalid")
