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
from ndf.domains.crossreview import scope_decide, store
from ndf.domains.crossreview import finish_decide as fin
from ndf.domains.crossreview import rounds_decide as rd
from ndf.domains.records import mvv_decide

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
        # 同じ区分でもう一度起動すると、次のラウンドが無いので相手役を起動せずに止まる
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


# 停止の経路ごとに結果が変わりうるのは、計画を今の上限で当て直す延長枠と `--max-rounds` だけである（設計書のテスト設計）。
# ほかの条件は経路 (a) の 1 回で実際の開き直しを確かめ、比べ方は下の `same_conditions`・`stopped_head` の単体テストで縛る。
# 経路と条件を直積にすると、リポジトリの準備で Git を起動する数がケースの数だけ増えるため。
CASES = [
    *(("extension_rounds", p) for p in ("a", "b", "c")),
    *(("max_rounds", p) for p in ("a", "b")),
    *((c, "a") for c in ("head", "base", "reviewers", "mvv", "test_settings")),
]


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


@pytest.mark.parametrize(("change", "path"), CASES)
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


# --- 上限で止まった区分の判定（rounds_decide）と、レビューの条件の比較（scope_decide）の単体テスト -------------------------

CR = rd.CHANGES_REQUIRED
UNMOVED = {"commit": "h1", "advanced": False}  # 修正担当がコミットを進めなかった修正


def _row(n: int, kind: str, verdict: str = CR, pool: Any = POOL_A, **extra: Any) -> dict[str, Any]:
    row: dict[str, Any] = {"round": n, "verdict": verdict, rd.KIND: kind, rd.LAST: True, "head": f"h{n}", rd.POOL: pool, **extra}
    if kind == rd.EXTENSION:
        row[rd.EXTENDED] = rd.CRITICAL_FIXED
    return row


# (a) 修正担当が直さないまま、通常ラウンド 1 と延長ラウンド 1 を使い切った区分
ROWS_A = [_row(1, rd.NORMAL, fix=dict(UNMOVED)), _row(2, rd.EXTENSION, fix={"commit": "h2", "advanced": False})]
# (b) 通常ラウンドで critical を直し、延長ラウンドでも critical が出たが、その修正を読む延長枠が残らないので止めた区分
FIXED = {"fix": {"commit": "c1", "pushed": "c1", "advanced": True}, rd.CRITICAL_KEY: True}
ROWS_B = [_row(1, rd.NORMAL, **FIXED), _row(2, rd.EXTENSION, fin.MAX_ROUNDS, head="c1", **{rd.CRITICAL_KEY: True})]
# (c) 通常枠を残したまま延長枠を下げたので、通常ラウンドで直した critical を読む延長ラウンドが残らない区分
ROWS_C = [_row(1, rd.NORMAL, **{**FIXED, rd.LAST: False})]


def _counts(max_rounds: int, reserve: int) -> rd.Counts:
    return rd.Counts(max_rounds, reserve, 0, 0)


@pytest.mark.parametrize("verdict", [CR, fin.MAX_ROUNDS])
def test_stopped_rows_returns_the_pool_of_the_last_round(verdict: str) -> None:
    """最後の記録が別の名前の区分の `changes_required` か `max_rounds` なら、その区分の記録だけを返す。"""
    older = _row(1, rd.NORMAL, fin.CONVERGED, pool="older")
    rows = [older, _row(2, rd.NORMAL), _row(3, rd.EXTENSION, verdict)]
    assert rd.stopped_rows(rows, None, POOL_B) == rows[1:]


@pytest.mark.parametrize(
    ("rows", "pending", "pool"),
    [
        (ROWS_A, None, POOL_A),  # 同じ区分
        ([_row(1, rd.NORMAL, fin.ERROR)], None, POOL_B),  # 誤りで止まった記録
        ([_row(1, rd.NORMAL, fin.CONVERGED)], None, POOL_B),
        (ROWS_A, {"round": 3, rd.KIND: rd.NORMAL, rd.POOL: POOL_B}, POOL_B),  # 判定待ちの記録がある
        (ROWS_A, None, ""),  # 今の区分が空
        ([], None, POOL_B),
    ],
)
def test_stopped_rows_is_none_outside_the_target(rows: list, pending: Any, pool: str) -> None:
    assert rd.stopped_rows(rows, pending, pool) is None


def test_stopped_rows_without_a_pool_key_is_none() -> None:
    """区分の名前の無い起動の記録は判定の対象にしない（不変条件 I2。注意も載せない）。"""
    row = _row(1, rd.NORMAL)
    row.pop(rd.POOL)
    assert rd.stopped_rows([row], None, POOL_B) is None


def test_stopped_rows_with_a_pool_that_is_not_a_string_is_unjudgeable() -> None:
    with pytest.raises(rd.Unjudgeable):
        rd.stopped_rows([_row(1, rd.NORMAL, pool=3)], None, POOL_B)


@pytest.mark.parametrize(
    ("rows", "counts"),
    [
        (ROWS_A, _counts(1, 1)),
        (ROWS_B, _counts(1, 1)),
        (ROWS_C, _counts(3, 0)),
        (ROWS_C, _counts(9, 0)),  # (c) の延長枠不足は --max-rounds を上げても解けない
    ],
)
def test_spent_returns_the_plan_when_no_round_is_left(rows: list, counts: rd.Counts) -> None:
    got = rd.spent_plan(rows, counts, POOL_A)
    assert got is not None and (got.normal_used, got.extension_used) == (rd._count(rows, rd.NORMAL), rd._count(rows, rd.EXTENSION))


@pytest.mark.parametrize(
    ("rows", "counts"),
    [
        ([_row(1, rd.NORMAL, fix=dict(UNMOVED), **{rd.LAST: False})], _counts(2, 1)),  # 通常ラウンドの途中
        (ROWS_A, _counts(1, 2)),  # 延長枠を上げた
        (ROWS_B, _counts(1, 2)),
        (ROWS_C, _counts(3, 1)),
        (ROWS_A, _counts(2, 1)),  # --max-rounds を上げた
        (ROWS_B, _counts(2, 1)),
    ],
)
def test_spent_is_none_when_a_round_is_left(rows: list, counts: rd.Counts) -> None:
    assert rd.spent_plan(rows, counts, POOL_A) is None


def test_spent_without_a_kind_is_unjudgeable() -> None:
    row = _row(1, rd.NORMAL)
    row.pop(rd.KIND)
    with pytest.raises(rd.Unjudgeable):
        rd.spent_plan([row], _counts(1, 1), POOL_A)


@pytest.mark.parametrize(
    ("last", "head"),
    [
        ({"head": "h1", "fix": {"commit": "p1", "pushed": "p1", "advanced": True}}, "p1"),
        ({"head": "h1", "fix": dict(UNMOVED)}, "h1"),  # 全件を見送り、何も送らなかった
        ({"head": "h1"}, "h1"),
        (
            {"head": "h1", "fix": {"pushed": "p1", "advanced": True}, rd.TEST_FIXES: [{"pushed": "p2", "advanced": True}]},
            "p2",
        ),
        ({"head": "h1", "fix": {"pushed": "p1", "advanced": True}, rd.TEST_FIXES: [{"commit": "h1", "advanced": False}]}, "p1"),
    ],
)
def test_stopped_head_is_the_last_sent_commit(last: dict, head: str) -> None:
    assert rd.stopped_head(last) == head


@pytest.mark.parametrize(
    "last",
    [
        {"fix": dict(UNMOVED)},  # head が無い
        {"head": "h1", "fix": {"commit": "p1", "advanced": True}},  # コミットを進めたのに送っていない
        # 後のテストの修正がコミットを進めたのに送る前に止まった（前の fix の pushed へは戻らない）
        {"head": "h1", "fix": {"pushed": "p1", "advanced": True}, rd.TEST_FIXES: [{"commit": "t2", "advanced": True}]},
    ],
)
def test_stopped_head_that_cannot_be_decided_is_unjudgeable(last: dict) -> None:
    with pytest.raises(rd.Unjudgeable):
        rd.stopped_head(last)


GIVEN = {rd.HANDED_GIVEN: [{"id": "rebuild-1", "text": "見出しを直す"}]}


@pytest.mark.parametrize(
    ("last", "undecided", "known"),
    [
        (GIVEN, [fin.Handed("rebuild-1", "見出しを直す")], True),
        (GIVEN, [], True),
        ({}, [], True),  # handed_given の無い記録は空の並び
        ({}, [fin.Handed("rebuild-1", "見出しを直す")], False),
        (GIVEN, [fin.Handed("rebuild-1", "表を直す")], False),  # 同じ id で本文が違う
        (GIVEN, [fin.Handed("rebuild-2", "見出しを直す")], False),
    ],
)
def test_handed_known(last: dict, undecided: list, known: bool) -> None:
    assert rd.handed_known(last, undecided) is known


@pytest.mark.parametrize("ignored", [False, True])
def test_exhausted_detail_puts_the_reuse_before_the_stop_detail(ignored: bool) -> None:
    """受け入れ条件 2: 前回の結果を返したことと回し直す手段の後に、止まった区分の延長枠切れの文（必要な値と続け方）が続く。"""
    plan_ = rd.spent_plan(ROWS_B, _counts(1, 1), POOL_A)
    assert plan_ is not None
    got = rd.exhausted_detail(plan_, POOL_A, ignored)
    assert got.startswith(rd.EXHAUSTED_REUSED) and got.endswith(rd.no_reserve_detail(plan_, POOL_A, ignored))


# --- レビューの条件の比較（scope_decide.same_conditions） -----------------------------------------------------

APPROVED_MVV = f"{mvv_decide.State.APPROVED}:abc"
BASIS = scope_decide.Basis(base="b0", reviewers=("codex", "kiro"), mvv=APPROVED_MVV, base_branch="main")
RECORD = {"base": "b0", "reviewers": ["codex", "kiro"], "mvv": {"id": APPROVED_MVV, "mvv_branch": "main"}}


@pytest.mark.parametrize(
    ("record", "same"),
    [
        ({**RECORD, fin.TESTS: {"settings": "d0"}}, True),
        ({**RECORD, rd.STOPPED_TEST_SETTINGS: "d0"}, True),  # (b) で止まった記録
        ({**RECORD, rd.STOPPED_TEST_SETTINGS: "d1"}, False),
        ({**RECORD, "base": "b1", fin.TESTS: {"settings": "d0"}}, False),  # 比較の起点が違う
        ({**RECORD, "reviewers": ["codex"], fin.TESTS: {"settings": "d0"}}, False),  # kiro が読んでいない
        ({**RECORD, "mvv": {"id": "draft:x", "mvv_branch": "main"}, fin.TESTS: {"settings": "d0"}}, False),
        ({**RECORD, "base": "b1"}, False),  # 条件が合わなければ、ハッシュが無くても偽
        (RECORD, None),  # ハッシュが無い
    ],
)
def test_same_conditions(record: dict, same: Any) -> None:
    assert scope_decide.same_conditions(record, BASIS, "d0") is same


def test_same_conditions_checks_the_mvv_evidence_only_when_asked() -> None:
    """MVV の根拠の確かめ（`mvv_checked`）は既定では見ず、`reusable_record` が渡す `checked=True` のときだけ見る。"""
    record = {**RECORD, fin.TESTS: {"settings": "d0"}}
    assert scope_decide.same_conditions(record, BASIS, "d0") is True
    assert scope_decide.same_conditions(record, BASIS, "d0", checked=True) is False
    assert scope_decide.same_conditions({**record, fin.MVV_CHECKED: True}, BASIS, "d0", checked=True) is True
