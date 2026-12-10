"""上限で止まった後の開き直し（#5108）。

区分 A を実際の停止の経路で上限まで回して止め、区分 B の起動（工程の開き直し）で相手役が起動されるかを数える。
止まる経路は 3 つある（設計書の「今の姿」）。

- (a) この起動でラウンドを回した後、計画が次のラウンドを返さない（最後の記録は `changes_required`）
- (b) 最後のラウンドで critical が出たが、その修正を読む延長枠が残らないので修正の前に止める（最後の記録は `max_rounds`）
- (c) 起動の始めの計画で次のラウンドが無いので、ラウンドを足さずに止める（記録は前の起動のまま）

相手役と修正担当は偽物に差し替え、git は一時の origin で本物を打つ。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from ndf.adapters import agents
from ndf.domains.crossreview import store
from ndf.domains.crossreview import finish_decide as fin
from ndf.domains.crossreview import rounds_decide as rd

from ._repos import BRANCH, Repos, commit, run_cli, sh
from .test_crossreview_max_rounds import CRITICAL, _declare
from .test_crossreview_run import IMPACT, PR, Fake, _state

POOL_A, POOL_B = "design-review.g0.r0", "design-review.g1.r0"
MAJOR = {"severity": "major", "impact": IMPACT}
REVIEWERS = ("codex", "kiro")


class _Unfixed(Fake):
    """コミットを作らず、どの指摘も決めない修正担当（指摘は未解決のまま残る）。ラウンドは確かめ直すものを残して次へ進む。"""

    def _fix(self, spec: agents.Launch) -> agents.AgentStatus:
        head = sh(spec.cwd, "rev-parse", "HEAD").strip()
        ref = store.state_pr(self.state_dir, PR)
        out = {"pr": ref.origin_pr, "commit": head, "findings": []}
        store.fix_result_path(self.state_dir, ref).write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")
        spec.paths.out.write_text("{}", encoding="utf-8")
        return agents.AgentStatus(spec.agent, agents.AgentState.DONE, 0, "", ())


def _launch(capsys, monkeypatch, fake: Fake, wt: Path, *extra: str, reviewers: tuple[str, ...] = REVIEWERS) -> dict:
    """`ndf cross-review run` を打ち、結果 JSON を返す。"""
    from ndf.domains.crossreview import cli

    monkeypatch.setattr(cli, "LAUNCH", fake)
    argv = ["run", "--pr", str(PR), "--state-dir", str(fake.state_dir), "--base", "origin/main", "--worktree", str(wt)]
    argv += ["--branch", BRANCH, *(a for r in reviewers for a in ("--reviewer", r)), *extra]
    _, got = run_cli(capsys, *argv)
    return got


def _pool(name: str) -> tuple[str, ...]:
    return ("--round-pool", name) if name else ()


def _stop(
    path: str, repos: Repos, wt: Path, st: Path, capsys, monkeypatch, pool: str = POOL_A, reviewers: tuple[str, ...] = REVIEWERS
) -> dict:
    """区分 `pool` を経路 `path` で上限まで回して止め、止まった起動の結果 JSON を返す。通常ラウンドの上限は 1、延長枠は 1。"""
    _declare(repos.main, {"extension_rounds": 1})
    if path == "b":
        # 通常ラウンドの critical を直し、延長ラウンドでも critical が出るが、その修正を読む延長枠が残らない
        fake = Fake(st, {"codex": [[{"text": "一つ目が消える", **CRITICAL}], [{"text": "二つ目が消える", **CRITICAL}]], "kiro": [[], []]})
        got = _launch(capsys, monkeypatch, fake, wt, "--max-rounds", "1", *_pool(pool), reviewers=reviewers)
        assert _state(st)["rounds"][-1]["verdict"] == fin.MAX_ROUNDS
    else:
        # 修正担当が直さないので、確かめ直すものを残したまま通常ラウンドと延長ラウンドを使い切る
        fake = _Unfixed(st, {"codex": [[{"text": "直らない", **MAJOR}], []], "kiro": [[], []]})
        got = _launch(capsys, monkeypatch, fake, wt, "--max-rounds", "1", *_pool(pool), reviewers=reviewers)
        assert [r["verdict"] for r in _state(st)["rounds"]] == [rd.CHANGES_REQUIRED, rd.CHANGES_REQUIRED]
    if path == "c":
        # 同じ区分の打ち直しは、次のラウンドが無いので誰も起動せずに止まる
        idle = Fake(st, {})
        got = _launch(capsys, monkeypatch, idle, wt, "--max-rounds", "1", *_pool(pool), reviewers=reviewers)
        assert idle.calls == [] and fin.GAP_NO_EXTENSION in [g["kind"] for g in got["gaps"]]
    assert (got["status"], got["cause"]["kind"]) == ("stopped", "incomplete")
    return got


def _last_record(st: Path, update: dict[str, Any]) -> None:
    """状態ファイルの最後のラウンドの記録を書き換える（記録したときと今とで条件が違う状態を作る）。"""
    ref = store.state_pr(st, PR)
    data = store.read_object(ref.path)
    data["rounds"][-1].update(update)
    store.write_object(ref.path, data)


def _ran_from_round_one(st: Path, fake: Fake, before: int, pool: str = POOL_B) -> None:
    """相手役が起動され、区分 `pool` の通常ラウンドの 1 回目が、記録の続きの番号で足された。"""
    rows = _state(st)["rounds"]
    assert {"codex", "kiro"} <= set(fake.calls)
    added = rows[before]
    assert (added["round"], added.get(rd.POOL), added[rd.KIND], added.get(rd.EXTENDED)) == (before + 1, pool, rd.NORMAL, None)


CHANGES = ["head", "base", "reviewers", "mvv", "extension_rounds", "max_rounds", "test_settings"]


def _change(change: str, repos: Repos, wt: Path, st: Path) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """`change` の条件を変え、区分 B の起動に足す引数と相手役を返す。"""
    if change == "head":
        commit(wt, "later.txt", "後から\n", "後から足した")
        sh(wt, "push", "-q", "origin", f"HEAD:refs/heads/{BRANCH}")
    elif change == "base":
        _last_record(st, {"base": "0" * 40})  # 記録の比較の起点を、今の merge-base と違うコミットにする
    elif change == "mvv":
        _last_record(st, {"mvv": {"id": "approved:sha256:" + "0" * 64, "mvv_branch": "main"}})
    elif change == "extension_rounds":
        _declare(repos.main, {"extension_rounds": 3})
    elif change == "max_rounds":
        return ("--max-rounds", "3"), REVIEWERS
    elif change == "test_settings":
        # マージ先のラウンドテストの設定（子のプロセスへ渡す環境変数の名前）を変える
        sh(repos.other, "fetch", "-q", "origin")
        sh(repos.other, "checkout", "-q", "-B", "base", "origin/main")
        commit(repos.other, ".ndf/project.json", json.dumps({"test": {"env_allow": ["SAMPLE_HOME"]}}), "ラウンドテストの設定")
        sh(repos.other, "push", "-q", "origin", "HEAD:refs/heads/main")
        sh(repos.other, "checkout", "-q", BRANCH)
        sh(wt, "fetch", "-q", "origin")
    elif change == "reviewers":
        return ("--max-rounds", "1"), REVIEWERS  # 止めた起動は codex だけで、kiro は止まった区分を読んでいない
    return ("--max-rounds", "1"), REVIEWERS


@pytest.mark.parametrize("path", ["a", "b", "c"])
@pytest.mark.parametrize("change", CHANGES)
def test_a_changed_condition_after_a_limit_stop_runs_the_new_pool_from_round_one(
    repos: Repos, wt: Path, tmp_path: Path, capsys, monkeypatch, path: str, change: str
) -> None:
    """受け入れ条件 4・5: 上限で止まった後に head・比較の起点・相手役・MVV・延長枠・`--max-rounds`・ラウンドテストの設定のどれかを
    変えた区分 B の起動は、相手役を起動して区分 B の通常ラウンドの 1 回目から回す。"""
    st = tmp_path / "st"
    _stop(path, repos, wt, st, capsys, monkeypatch, reviewers=("codex",) if change == "reviewers" else REVIEWERS)
    before = len(_state(st)["rounds"])
    extra, reviewers = _change(change, repos, wt, st)
    fake = Fake(st, {"codex": [[]], "kiro": [[]]})
    _launch(capsys, monkeypatch, fake, wt, *extra, *_pool(POOL_B), reviewers=reviewers)
    _ran_from_round_one(st, fake, before)


@pytest.mark.parametrize(
    ("script", "verdict"),
    [({"codex": [[]], "kiro": [[]]}, fin.CONVERGED), ({"codex": [["一つ目"]], "kiro": [[]]}, fin.SIGNED_OFF)],
)
def test_a_reviewed_head_is_returned_again_in_a_new_pool(wt: Path, tmp_path: Path, capsys, monkeypatch, script: dict, verdict: str) -> None:
    """受け入れ条件 7: 区分 A で収束か責了で終わった同じ head を区分 B で開き直すと、相手役を起動せずに前回の結果を返す。"""
    st = tmp_path / "st"
    _launch(capsys, monkeypatch, Fake(st, script), wt, "--max-rounds", "1", *_pool(POOL_A))
    rows = _state(st)["rounds"]
    assert rows[-1]["verdict"] == verdict
    idle = Fake(st, {})
    got = _launch(capsys, monkeypatch, idle, wt, "--max-rounds", "1", *_pool(POOL_B))
    assert (idle.calls, got["status"], _state(st)["rounds"]) == ([], "ok", rows)


@pytest.mark.parametrize("path", ["a", "b", "c"])
def test_a_stop_recorded_without_a_pool_is_not_judged(repos: Repos, wt: Path, tmp_path: Path, capsys, monkeypatch, path: str) -> None:
    """不変条件 I2: 区分の名前の無い起動で上限まで回して止めた記録（`pool` キーが無い）の後は、同じ HEAD・同じ条件でも、区分 B の
    起動はこれまでどおり区分 B の 1 回目から回り、記録を比べられない注意も載らない。"""
    st = tmp_path / "st"
    _stop(path, repos, wt, st, capsys, monkeypatch, pool="")
    rows = _state(st)["rounds"]
    assert all(rd.POOL not in r for r in rows)
    fake = Fake(st, {"codex": [[]], "kiro": [[]]})
    got = _launch(capsys, monkeypatch, fake, wt, "--max-rounds", "1", *_pool(POOL_B))
    _ran_from_round_one(st, fake, len(rows))
    assert not any("上限で止まった" in str(w) for w in got["warnings"])
