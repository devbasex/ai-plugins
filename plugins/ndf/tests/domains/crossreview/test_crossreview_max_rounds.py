"""ラウンドの上限と、1 ラウンド目の範囲（#3780。`test_crossreview_run.py` の行数の上限のため分けた）と、PR を通した通常ラウンドと延長ラウンド（#4850）。"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from ndf.adapters import git
from ndf.contracts import limits as contract_limits
from ndf.domains.crossreview import changes, cli, cli_args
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
    assert cli._run_config(cli_args.review_parser(cli.TOOL).parse_args(argv)).max_rounds == limit


@pytest.mark.parametrize("purpose", ["code", "design"])
def test_issue_5120_9_max_rounds_argument_is_the_limit_of_the_run_config(tmp_path: Path, monkeypatch, purpose: str) -> None:
    """`--max-rounds` を渡した起動の `RunConfig.max_rounds` は、目的によらず引数の値になる。省いた起動はコントラクトの既定になる。"""
    monkeypatch.setattr(cli, "_policy", lambda wt: cli.Policy(wt, None))
    base = ["run", "--pr", "1", "--state-dir", str(tmp_path / "st"), "--worktree", str(tmp_path), "--branch", "b"]
    base += ["--base", "origin/main", "--reviewer", "codex", "--reviewer", "kiro", "--purpose", purpose]

    def config(*extra: str):
        return cli._run_config(cli_args.review_parser(cli.TOOL).parse_args([*base, *extra]))

    assert config("--max-rounds", "7").max_rounds == 7
    assert config("--max-rounds", "1").max_rounds == 1
    policy = "cross-review.max-rounds.design" if purpose == "design" else "cross-review.max-rounds"
    assert config().max_rounds == contract_limits.value(policy, "count")


# --- PR を通した通常ラウンドと延長ラウンド（#4850 の決定 2・4） ---------------------------------------------

CRITICAL = {"severity": "critical", "impact": IMPACT}


def _kinds(state_dir: Path) -> list[tuple]:
    """ラウンドの番号・種類・延長の理由・最後か・範囲・判定。"""
    rows = _state(state_dir)["rounds"]
    return [(r["round"], r["kind"], r.get("extended"), r["last"], r["scope"], r["verdict"]) for r in rows]


def _fixes(fake: Fake) -> int:
    return sum(1 for spec in fake.launches if spec.agent == "claude" and "--restricted" not in spec.argv)


def test_issue_4850_1_rerun_after_the_limit_runs_only_the_next_round_on_the_fix_diff(wt: Path, tmp_path: Path, capsys, monkeypatch) -> None:
    """受け入れ条件 1・2: 振動で止まった PR に同じコマンドを打ち直すと、続きの番号の延長ラウンドが 1 つだけ回り、全差分を読まない。
    最後のラウンドで critical の無い修正は責了で終わるので、コミットを足さずに続きを回すのは止まった終わり方である（決定 3）。"""
    st = tmp_path / "st"
    _run(capsys, monkeypatch, Fake(st, {"codex": [["一つ目"], ["二つ目"], ["一つ目"]], "kiro": [[], [], []]}), wt, "--max-rounds", "3")
    assert [k[-1] for k in _kinds(st)] == [CHANGES_REQUIRED, CHANGES_REQUIRED, fin.OSCILLATING]
    again = Fake(st, {"codex": [["三つ目"], ["四つ目"]], "kiro": [[], []]})
    code, got = _run(capsys, monkeypatch, again, wt, "--max-rounds", "3")
    assert _kinds(st)[3:] == [(4, rd.EXTENSION, rd.RERUN, True, "since", fin.SIGNED_OFF)]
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

    def add(name: str) -> None:
        # 責了で終わった PR の掛け直しは、コミットが足されたときだけラウンドを回す
        commit(wt, name, "後から\n", "後から足した")
        sh(wt, "push", "-q", "origin", f"HEAD:refs/heads/{BRANCH}")

    for n in range(3):
        add(f"later{n}.txt")
        _run(capsys, monkeypatch, Fake(st, {"codex": [[f"{n} つ目"]], "kiro": [[]]}), wt, "--max-rounds", "1")
    assert [k[1:3] for k in _kinds(st)] == [(rd.NORMAL, None), (rd.EXTENSION, rd.RERUN), (rd.EXTENSION, rd.RERUN)]
    add("later3.txt")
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


# --- 責了（#4850 の決定 3・不変条件 I4） ---------------------------------------------------------------


def _reviewers(fake: Fake) -> list[str]:
    return sorted(a for a in fake.calls if a != "claude")


def test_issue_4850_5_a_major_left_in_the_last_round_is_fixed_and_signed_off(wt: Path, tmp_path: Path, capsys, monkeypatch) -> None:
    """受け入れ条件 5・6・7: 最後のラウンドで major だけが残れば、修正担当が直して自己レビューを残し、相手役のラウンドを足さずに
    責了で終わる。結果 JSON に責了としたコミットとテストが載り、`--reviewed-out` は責了としたコミットになる。"""
    st, out = tmp_path / "st", tmp_path / "reviewed"
    fake = Fake(st, {"codex": [["一つ目"]], "kiro": [[]]})
    code, got = _run(capsys, monkeypatch, fake, wt, "--max-rounds", "1", "--reviewed-out", str(out))
    head = sh(wt, "rev-parse", "HEAD").strip()
    record = _state(st)["rounds"][-1]
    assert (record["verdict"], _fixes(fake), _reviewers(fake)) == (fin.SIGNED_OFF, 1, ["codex", "kiro"])
    assert record["signed_off"]["commit"] == head != record["head"]
    assert record["signed_off"]["self_review"] == fake.self_review and record["tests"]["head"] == head
    assert (got["status"], got["outputs"]["signed_off"]["commit"]) == ("ok", head)
    assert fake.self_review not in json.dumps(got, ensure_ascii=False)
    assert out.read_text().strip() == head
    # 修正担当へ示す結果の JSON の形にも自己レビューのキーがある
    assert '"self_review": "<' in fake.fix_argv[-1]


def test_issue_4850_a_sign_off_without_a_self_review_is_errored(wt: Path, tmp_path: Path, capsys, monkeypatch) -> None:
    """不変条件 I4: 修正担当が自己レビューを書かなければ責了にせず `errored` で残す（次の起動は再開する）。"""
    fake = Fake(tmp_path / "st", {"codex": [["一つ目"]], "kiro": [[]]})
    fake.self_review = None
    code, got = _run(capsys, monkeypatch, fake, wt, "--max-rounds", "1")
    record = _state(tmp_path / "st")["rounds"][-1]
    assert record["verdict"] == fin.ERROR and "signed_off" not in record
    assert (code, got["status"], got["cause"]["kind"]) == (1, "stopped", "work_stopped")


def test_issue_4850_8_a_critical_fixed_in_the_last_round_is_not_signed_off(wt: Path, tmp_path: Path, capsys, monkeypatch) -> None:
    """受け入れ条件 8: critical を直した修正は、修正の後に 0 件に見えても責了にせず、延長ラウンドで相手役が読む。"""
    fake = Fake(tmp_path / "st", {"codex": [[{"text": "消える", **CRITICAL}], []], "kiro": [[], []]})
    _run(capsys, monkeypatch, fake, wt, "--max-rounds", "1")
    assert [k[-1] for k in _kinds(tmp_path / "st")] == [CHANGES_REQUIRED, fin.CONVERGED]
    assert "自己レビュー" not in fake.fix_argv[-1] and "self_review" not in fake.fix_argv[-1]


def test_issue_4850_a_signed_off_head_is_not_reviewed_again(wt: Path, tmp_path: Path, capsys, monkeypatch) -> None:
    """前回の結果を返す条件の `signed_off` の列: 責了としたコミットのまま打ち直すと、相手役を起動せずに前回の結果を返す。"""
    st = tmp_path / "st"
    _run(capsys, monkeypatch, Fake(st, {"codex": [["一つ目"]], "kiro": [[]]}), wt, "--max-rounds", "1")
    idle = Fake(st, {})
    code, got = _run(capsys, monkeypatch, idle, wt, "--max-rounds", "1")
    assert (idle.calls, got["status"], len(_kinds(st))) == ([], "ok", 1)
    assert got["outputs"]["signed_off"]["commit"] == sh(wt, "rev-parse", "HEAD").strip()


def test_issue_4850_the_next_extension_round_reads_from_the_signed_off_commit(
    repos: Repos, wt: Path, tmp_path: Path, capsys, monkeypatch
) -> None:
    """決定 3・8: 責了の後にコミットが足されると、延長ラウンドは責了としたコミットからの差分だけを読む（責了の修正を読み直さない）。"""
    st = tmp_path / "st"
    _run(capsys, monkeypatch, Fake(st, {"codex": [["一つ目"]], "kiro": [[]]}), wt, "--max-rounds", "1")
    commit(wt, "later.txt", "後から\n", "後から足した")
    sh(wt, "push", "-q", "origin", f"HEAD:refs/heads/{BRANCH}")
    again = Recording(st, {"codex": [[]], "kiro": [[]]})
    _run(capsys, monkeypatch, again, wt, "--max-rounds", "1")
    assert _kinds(st)[-1][1:3] + _kinds(st)[-1][4:] == (rd.EXTENSION, rd.RERUN, "since", fin.CONVERGED)
    diffs = [v for k, v in again.inputs.items() if k.startswith("round2") and k.endswith(".diff")]
    assert diffs and all("later.txt" in d and "fix0.txt" not in d for d in diffs)


@pytest.mark.parametrize("name", ["a" * 65, "", "a b", "a/b", "日本語"])
def test_round_pool_with_a_bad_name_is_invalid(name: str) -> None:
    from ndf.domains.crossreview import cli

    with pytest.raises(ValueError):
        cli._round_pool(name)


def test_round_pool_accepts_a_name_and_defaults_to_empty() -> None:
    from ndf.domains.crossreview import cli

    assert cli._round_pool(None) == ""
    assert cli._round_pool("a" * 64) == "a" * 64
    assert cli._round_pool("design-review.g0.r1") == "design-review.g0.r1"
