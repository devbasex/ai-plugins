"""上限で止まった後の開き直し（#5108）。

区分 A を実際の停止の経路で上限まで回して止め、区分 B の起動（工程の開き直し）で相手役が起動されるかを数える。
止まる経路は 3 つある（設計書の「今の姿」）。

- (a) この起動でラウンドを回した後、計画が次のラウンドを返さない（最後の記録は `changes_required`）
- (b) 最後のラウンドで critical が出たが、その修正を読む延長枠が残らないので修正の前に止める（最後の記録は `max_rounds`）
- (c) 起動の始めの計画で次のラウンドが無いので、ラウンドを足さずに止める（記録は前の起動のまま）

相手役と修正担当は偽物に差し替え、git は一時の origin で本物を打つ。
"""

from __future__ import annotations

from ._axes import axes

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from ndf.adapters import agents
from ndf.domains.crossreview import drive, drive_mvv, drive_reuse, drive_tests, fixer, journal, scope_decide, store
from ndf.domains.crossreview import finish_decide as fin
from ndf.domains.crossreview import rounds_decide as rd
from ndf.domains.crossreview.settings import DriveStopped
from ndf.domains.records import mvv_decide

from ._repos import BRANCH, Repos, commit, run_cli, sh
from .test_crossreview_max_rounds import CRITICAL, _declare
from .test_crossreview_run import IMPACT, PR, Fake, _state

POOL_A, POOL_B = "design-review.g0.r0", "design-review.g1.r0"
MAJOR = {**axes("major"), "impact": IMPACT}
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


# --- 新しい材料の無い開き直しは、前回の止まった結果を返す -------------------------------------------------------


def _reopen(capsys, monkeypatch, st: Path, wt: Path, *extra: str, pool: str = POOL_B) -> tuple[Fake, dict]:
    """区分 `pool` で開き直し、相手役の偽物と結果 JSON を返す。通常ラウンドの上限は 1。"""
    fake = Fake(st, {"codex": [[]], "kiro": [[]]})
    return fake, _launch(capsys, monkeypatch, fake, wt, "--max-rounds", "1", *_pool(pool), *extra)


def _returned(fake: Fake, got: dict, st: Path, rows: list) -> None:
    """相手役も修正担当も起動せず、ラウンドも足さずに、前回の結果を返したことと続け方を伝えた。"""
    assert (fake.calls, _state(st)["rounds"]) == ([], rows)
    told = [str(w) for w in got["warnings"] if str(w).startswith(rd.EXHAUSTED_REUSED)]
    assert len(told) == 1 and "`limits.extension_rounds` を 2 以上" in told[0]


@pytest.mark.parametrize("path", ["a", "b", "c"])
def test_a_limit_stop_is_returned_again_without_new_material(
    repos: Repos, wt: Path, tmp_path: Path, capsys, monkeypatch, path: str
) -> None:
    """受け入れ条件 1・2: (a)・(b)・(c) のどの経路で上限まで回して止まっても、同じ HEAD・同じ条件の区分 B の起動は相手役を起動せず、
    前回と同じ `incomplete` の結果を返す。ラウンドテストの設定のハッシュを別に書くのは、テストの前に止まる (b) の記録だけである。
    返した結果は何度開き直しても同じになる。"""
    st = tmp_path / "st"
    stopped = _stop(path, repos, wt, st, capsys, monkeypatch)
    rows = _state(st)["rounds"]
    assert [rd.STOPPED_TEST_SETTINGS in r for r in rows] == [False, path == "b"]
    for pool in (POOL_B, "design-review.g2.r0"):
        fake, got = _reopen(capsys, monkeypatch, st, wt, pool=pool)
        _returned(fake, got, st, rows)
        assert (got["status"], got["cause"]["kind"]) == (stopped["status"], stopped["cause"]["kind"])


def test_a_stop_for_a_lack_of_extension_rounds_keeps_its_gaps(repos: Repos, wt: Path, tmp_path: Path, capsys, monkeypatch) -> None:
    """受け入れ条件 1・2: 最後の critical の修正を読む延長ラウンドが残らない停止（通常枠は残る）は、同じ設定の区分 B でも相手役を
    起動せず、元の停止と同じ判定・欠け（延長枠切れの項目を含む）を返す。止まったときの head は、送った修正のコミットである。"""
    st = tmp_path / "st"
    _declare(repos.main, {"extension_rounds": 2})
    script = {"codex": [[{"text": "一つ目が消える", **CRITICAL}], [{"text": "二つ目が消える", **CRITICAL}]], "kiro": [[], []]}
    _launch(capsys, monkeypatch, Fake(st, script), wt, "--max-rounds", "1", *_pool(POOL_A))
    # 延長ラウンドの修正を送ったところで起動が終わった記録にして、延長枠を使った数まで下げる
    ref = store.state_pr(st, PR)
    data = store.read_object(ref.path)
    data["rounds"] = data["rounds"][:2]
    data["rounds"][-1]["verdict"] = rd.CHANGES_REQUIRED
    store.write_object(ref.path, data)
    sent = data["rounds"][-1]["fix"]["pushed"]
    assert sent == sh(wt, "rev-parse", "HEAD").strip() != data["rounds"][-1]["head"]
    _declare(repos.main, {"extension_rounds": 1})
    run = ("--max-rounds", "3")
    idle = Fake(st, {})
    stopped = _launch(capsys, monkeypatch, idle, wt, *run, *_pool(POOL_A))
    assert idle.calls == [] and fin.GAP_NO_EXTENSION in [g["kind"] for g in stopped["gaps"]]
    rows = _state(st)["rounds"]
    fake = Fake(st, {})
    got = _launch(capsys, monkeypatch, fake, wt, *run, *_pool(POOL_B))
    _returned(fake, got, st, rows)
    assert (got["status"], got["cause"]["kind"], got["gaps"]) == (stopped["status"], stopped["cause"]["kind"], stopped["gaps"])


def test_failed_round_tests_and_a_record_without_handed_given_do_not_force_a_rerun(
    repos: Repos, wt: Path, tmp_path: Path, capsys, monkeypatch
) -> None:
    """受け入れ条件 5・不変条件 I2: 止まったラウンドで実行したテストが失敗していても、`handed_given` を持たない記録でも、条件が同じなら
    前回の結果を返し、比べられない注意は載せない。MVV の根拠は返す前に、止まったときの head（今の HEAD）で確かめ直す。"""
    st = tmp_path / "st"
    _stop("a", repos, wt, st, capsys, monkeypatch)
    ref = store.state_pr(st, PR)
    data = store.read_object(ref.path)
    data["rounds"][-1].pop(rd.HANDED_GIVEN)
    data["rounds"][-1][fin.TESTS]["status"] = fin.TEST_FAILURE
    store.write_object(ref.path, data)
    checked: list[tuple[str, Any]] = []
    real = drive_mvv._check_final_head

    def check(run: Any, final: str, rounds: int, local: Any = None, *, reused: bool = False) -> Any:
        checked.append((final, local))
        return real(run, final, rounds, local, reused=reused)

    monkeypatch.setattr(drive_mvv, "_check_final_head", check)
    fake, got = _reopen(capsys, monkeypatch, st, wt)
    _returned(fake, got, st, data["rounds"])
    # 修正担当がコミットを進めない停止なので、止まったときの head は最後のラウンドの読んだ head である
    assert checked == [(fin.MAX_ROUNDS, data["rounds"][-1]["head"])]
    assert not any("比べられない" in str(w) for w in got["warnings"])


def test_a_gate_rejection_after_a_limit_stop_runs_the_new_pool(repos: Repos, wt: Path, tmp_path: Path, capsys, monkeypatch) -> None:
    """受け入れ条件 3: 状態より多い `--gate-rejections` の起動は区分 B の 1 回目から回る。ラウンドを保存する前に中断した起動は回数を
    書かないので、同じ引数で実行し直しても回る。回数はラウンドと一緒に状態へ書く。"""
    st = tmp_path / "st"
    _stop("a", repos, wt, st, capsys, monkeypatch)
    before = len(_state(st)["rounds"])

    class _Interrupted(BaseException):
        pass

    class _Killed(Fake):
        def __call__(self, spec: agents.Launch) -> agents.AgentStatus:
            raise _Interrupted

    with pytest.raises(_Interrupted):
        _launch(capsys, monkeypatch, _Killed(st, {}), wt, "--max-rounds", "1", *_pool(POOL_B), "--gate-rejections", "1")
    assert rd.GATE_REJECTIONS not in _state(st)
    fake, _ = _reopen(capsys, monkeypatch, st, wt, "--gate-rejections", "1")
    _ran_from_round_one(st, fake, before)
    assert _state(st)[rd.GATE_REJECTIONS] == 1


def _findings(tmp_path: Path, *items: str) -> tuple[str, str]:
    path = tmp_path / "findings.json"
    path.write_text(json.dumps({"items": list(items)}, ensure_ascii=False), encoding="utf-8")
    return "--findings", str(path)


def test_only_findings_not_given_to_the_stopped_round_run_again(repos: Repos, wt: Path, tmp_path: Path, capsys, monkeypatch) -> None:
    """受け入れ条件 1 の例外: 止まったラウンドで渡した足すべき内容をそのまま渡し直せば前回の結果を返し、同じ位置の本文を差し替えると
    回し直して、新しい本文を修正担当へ渡す。前の本文を直したとした後でも、同じ位置の別の本文は決めていないものとして渡す（PR 5584
    の r2-2）。渡し直さずに開き直しても、止まったラウンドで決めていなかった足すべき内容は、結果の判定で扱わなかった欠けとして
    残り、保存した要約を `finish --summary` で判定し直しても同じ欠けになる（r1-1・r2-1）。"""
    st = tmp_path / "st"
    _declare(repos.main, {"extension_rounds": 1})
    given = _findings(tmp_path, "見出しを直す")
    _launch(capsys, monkeypatch, _Unfixed(st, {}), wt, "--max-rounds", "1", *_pool(POOL_A), *given)
    rows = _state(st)["rounds"]
    assert rows[-1]["verdict"] == fin.MAX_ROUNDS
    assert rows[-1][rd.HANDED_GIVEN] == [{"id": "rebuild-1", "text": "見出しを直す"}]
    # 同じ足すべき内容を渡し直した開き直しも、渡し直さなかった開き直しも、保存した要約の判定し直しに欠けが残る（r3-4）
    for extra in (given, ()):
        fake, got = _reopen(capsys, monkeypatch, st, wt, *extra)
        _returned(fake, got, st, rows)
        assert got["status"] != "ok" and fin.GAP_UNHANDLED in [g["kind"] for g in got["gaps"]]
        _, again = run_cli(capsys, "finish", "--summary", str(st / drive.SUMMARY_NAME))
        assert again["status"] != "ok" and fin.GAP_UNHANDLED in [g["kind"] for g in again["gaps"]]
    # 前の本文を直したとした記録にしてから、同じ位置（rebuild-1）に別の本文を渡す（修正担当が決めなかったので行はまだ無い）
    ref = store.state_pr(st, PR)
    data = store.read_object(ref.path)
    assert all(f["id"] != "rebuild-1" for f in data["findings"])
    data["findings"].append(
        journal._journal_row("rebuild-1", 2, "見出しを直す", journal.BY_HANDED) | {"outcome": fin.FIXED, "reason": "直した"}
    )
    store.write_object(ref.path, data)
    fake, _ = _reopen(capsys, monkeypatch, st, wt, *_findings(tmp_path, "表を直す"))
    _ran_from_round_one(st, fake, len(rows))
    assert any("表を直す" in spec.argv[-1] for spec in fake.launches if spec.agent == "claude")
    row = next(f for f in _state(st)["findings"] if f["id"] == "rebuild-1")
    assert (row["text"], row["outcome"]) == ("表を直す", fin.FIXED)


def _broken(change: str, st: Path) -> None:
    """止まった記録から、比べるための値を欠けさせる。"""
    ref = store.state_pr(st, PR)
    data = store.read_object(ref.path)
    last = data["rounds"][-1]
    if change == "pool":
        last[rd.POOL] = 3
    elif change == "head":
        last.pop("head")
        last.pop("fix", None)
    elif change == "settings":
        last.pop(rd.STOPPED_TEST_SETTINGS)
    store.write_object(ref.path, data)


@pytest.mark.parametrize("change", ["pool", "head", "settings", "unreadable_settings"])
def test_a_record_that_cannot_be_compared_runs_again_with_a_warning(
    repos: Repos, wt: Path, tmp_path: Path, capsys, monkeypatch, change: str
) -> None:
    """不変条件 I2: 比べるための値が記録に欠けているか、今のラウンドテストの設定を読めなければ、注意を載せて回し直す
    （相手役の起動の前には止めない）。"""
    st = tmp_path / "st"
    _stop("b", repos, wt, st, capsys, monkeypatch)
    before = len(_state(st)["rounds"])
    _broken(change, st)
    if change == "unreadable_settings":
        real = drive_tests.test_settings
        failed: list[bool] = []

        def once(run: Any) -> str:
            if not failed:
                failed.append(True)
                raise DriveStopped("precondition", "設定が JSON でない")
            return real(run)

        monkeypatch.setattr(drive_tests, "test_settings", once)
    fake, got = _reopen(capsys, monkeypatch, st, wt)
    assert {"codex", "kiro"} <= set(fake.calls) and len(_state(st)["rounds"]) > before
    assert any("上限で止まった区分の記録を比べられないので回し直す" in str(w) for w in got["warnings"])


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


def test_carried_findings_are_matched_by_id_and_text() -> None:
    """PR 5584 の r3-3: 止まったときに決めていなかった B と同じ id の、決めた別の本文 A を渡し直しても、引き継いだ B は欠けに残る。
    同じ組の重なりは 1 件にする。"""
    a, b = fin.Handed("rebuild-1", "見出しを直す"), fin.Handed("rebuild-1", "表を直す")
    done = fin.Finding("rebuild-1", a.text, fin.FIXED, "直した")
    review = fin.Review(fin.MAX_ROUNDS, 2, (done,), carried=(b, a))
    got = fin.finish(review, (a,))
    assert [g["name"] for g in got.gaps if g["kind"] == fin.GAP_UNHANDLED] == ["rebuild-1"]
    assert len(got.decisions) == 1


def test_a_left_fix_result_is_taken_with_the_findings_given_to_that_fixer(monkeypatch) -> None:
    """PR 5584 の r3-1: 前の起動が残した修正の結果は、そのラウンドで修正担当へ渡した足すべき内容（`handed_given`）を候補に含めて
    読み込む（今回の `--findings` も候補に並べ、どちらへの決定かは `apply_fix` が決める）。記録に無ければ今回の `--findings` だけを使う。"""
    taken: list[Any] = []
    monkeypatch.setattr(drive.store, "pending_fix_result", lambda *a: Path("fix.json"))
    monkeypatch.setattr(drive.fixer, "take_fix", lambda run, path, n, mvv=None, handed=None: taken.append(handed) or {"commit": "c1"})
    monkeypatch.setattr(drive.fixer, "check_advanced", lambda *a: None)
    monkeypatch.setattr(drive.fixer, "consume", lambda *a: None)
    monkeypatch.setattr(drive, "_save", lambda run: None)
    new = fin.Handed("rebuild-1", "表を直す")
    cfg = SimpleNamespace(state_dir=None, handed=(new,))
    for given in (GIVEN, {}):
        last = {"round": 1, "head": "h1", "verdict": CR, rd.KIND: rd.NORMAL, rd.LAST: False, **given}
        drive._ingest_pending(SimpleNamespace(data={"rounds": [last]}, cfg=cfg, ref=None))
    assert taken == [(fin.Handed("rebuild-1", "見出しを直す"), new), cfg.handed]


def test_fixer_handed_lists_the_record_and_the_findings() -> None:
    """PR 5584 の r5-1・r6-1: 記録の `handed_given` と `--findings` を、id と本文の組の重なりを除いて並べる（空の記録を含む）。"""
    old, new, extra = fin.Handed("rebuild-1", "見出しを直す"), fin.Handed("rebuild-1", "表を直す"), fin.Handed("rebuild-2", "図を足す")
    assert rd.fixer_handed(GIVEN, (old, new, extra)) == (old, new, extra)
    assert rd.fixer_handed({rd.HANDED_GIVEN: []}, (new, extra)) == (new, extra)
    assert rd.fixer_handed({}, (new,)) == (new,)


NEW = (fin.Handed("rebuild-1", "表を直す"),)
# 結果の行の text・記録した本文・`--findings` から、記録される行（None はどの行も書き換えずに止まる）
MERGED = [
    (None, GIVEN, NEW, None),  # 同じ id に本文が 2 つあり、text が無いので決められない（r6-2・r7-1）
    ("表を直す", GIVEN, (), None),  # text の本文を渡していない（候補が 1 つでも当てない。r7-2）
    ("表を直す", GIVEN, NEW, [("rebuild-1", "表を直す", fin.FIXED)]),  # ホストが直した新しい本文（r6-1）
    ("見出しを直す", GIVEN, NEW, [("rebuild-1", "見出しを直す", fin.FIXED)]),  # 中断した run が直した前の本文（r4-1）
    (None, GIVEN, (), [("rebuild-1", "見出しを直す", fin.FIXED)]),  # 候補が 1 つで text が無い
    (None, {rd.HANDED_GIVEN: []}, NEW, [("rebuild-1", "表を直す", fin.FIXED)]),  # 空の記録でもホストの決定を記録する（r5-1）
    ("表を直す", {}, (), None),  # 記録にも --findings にも無い id へ text を書いた（照らす本文が無い。r8-3）
]


@pytest.mark.parametrize(("told", "given", "handed", "rows"), MERGED)
def test_merge_fix_records_only_a_decision_whose_text_is_known(tmp_path: Path, told: Any, given: dict, handed: tuple, rows: Any) -> None:
    """PR 5584 の r4-1・r5-1・r6-1・r6-2・r7-1・r7-2: `merge-fix` は、中断した `run` の修正担当へ渡した本文（`handed_given`）と
    `--findings` の本文のどちらへの決定かを id と本文の組で確かめる。決められなければ、どの行も書き換えずに止まり、結果ファイルを
    残す（text を直してマージし直せる）。"""
    ref = store.state_pr(tmp_path, PR)
    store.write_object(ref.path, {"pr": PR, "target_repo": "o/r", "rounds": [{"round": 1, "verdict": CR, **given}], "findings": []})
    path = store.fix_result_path(tmp_path, ref)
    item = {"id": "rebuild-1", "outcome": fin.FIXED, **({"text": told} if told else {})}
    path.write_text(json.dumps({"pr": PR, "commit": "c1", "findings": [item]}, ensure_ascii=False), encoding="utf-8")
    if rows is None:
        with pytest.raises(store.FixResultMismatch, match="rebuild-1"):
            fixer.merge_fix(tmp_path, PR, path, handed)
        assert path.is_file() and "fix" not in _state(tmp_path)["rounds"][0]
        return
    fixer.merge_fix(tmp_path, PR, path, handed)
    assert [(f["id"], f["text"], f["outcome"]) for f in _state(tmp_path)["findings"]] == rows


def test_merge_fix_stops_on_a_decision_for_an_older_handed_text_without_findings(tmp_path: Path) -> None:
    """PR 5584 の r8-3: `--findings` を渡さずに、前に記録した足すべき内容と同じ id の新しい本文への決定をマージすると、前の本文の
    行へ当てずに止まり、結果ファイルを残す。"""
    ref = store.state_pr(tmp_path, PR)
    old = {"id": "rebuild-1", "text": "見出しを直す", "round": 1, "outcome": fin.FIXED, "reason": None, "by": journal.BY_HANDED}
    store.write_object(ref.path, {"pr": PR, "target_repo": "o/r", "rounds": [{"round": 2, "verdict": CR}], "findings": [old]})
    path = store.fix_result_path(tmp_path, ref)
    item = {"id": "rebuild-1", "outcome": fin.SKIPPED, "text": "表を直す"}
    path.write_text(json.dumps({"pr": PR, "commit": "c1", "findings": [item]}, ensure_ascii=False), encoding="utf-8")
    with pytest.raises(store.FixResultMismatch, match="rebuild-1"):
        fixer.merge_fix(tmp_path, PR, path, ())
    assert path.is_file() and _state(tmp_path)["findings"] == [old]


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


def test_new_findings_are_compared_before_reading_the_head() -> None:
    """PR 5584 の r1-3: 止まったラウンドに渡していない足すべき内容があれば、HEAD を読まずに回し直す（Git を起動しない）。"""

    def unread(*_: Any) -> Any:
        raise AssertionError("HEAD を読んだ")

    cfg = SimpleNamespace(max_rounds=1, extension_rounds=1, gate_rejections=0, handed=(fin.Handed("rebuild-2", "表を直す"),))
    journal = SimpleNamespace(pending=lambda handed: ([], list(handed)))
    run = SimpleNamespace(data={"rounds": [dict(r) for r in ROWS_A]}, cfg=cfg, journal=journal, g=SimpleNamespace(rev_parse=unread))
    run.warnings = []
    assert drive_reuse.exhausted(run, POOL_B, None, unread) is None and run.warnings == []
