"""`ndf ci merge` が、工程の外の PR の承認を省く振る舞い（#5133 の決定 1〜5）。

初めの判定で今の設定だけで head が工程の名前に合えば工程の PR として証跡を求め、合わないときだけ PR を開いてからの履歴で見分ける。
送信の直前には、履歴の差分と確かめの照会に並べたバージョンの本文で見分け直し、工程の PR に変わっていれば証跡を探さずに止まる。
"""

from __future__ import annotations

from typing import Any, Optional

import pytest

from ndf import ci_cli
from ndf.domains.release import merge_rejudge
from ndf.adapters import github
from ndf.contracts import causes
from ndf.core import merge_approval

import merge_hub

AUTO = merge_hub.project_text(merge_hub.strategy(deliveries="auto"))
MANUAL = merge_hub.project_text(merge_hub.strategy(deliveries="manual"))
# 工程の PR の head の名前に合う設定（`branches.base` が head と同じ）
AUTO_BASE_DEVELOP = merge_hub.project_text(merge_hub.strategy(base="develop", production="main", deliveries="auto"))
OPENED = "2026-06-01T00:00:00Z"
BEFORE_OPENED = "2026-05-01T00:00:00Z"
AFTER_OPENED = "2026-06-02T00:00:00Z"
APPROVED = ["--approved-head", merge_hub.HEAD, "--approved-base", "main"]


def _item(ident: int, before: str, after: str, at: str) -> dict[str, Any]:
    return {"id": ident, "before": before, "after": after, "timestamp": at}


def _hub(monkeypatch: pytest.MonkeyPatch, ref: str = "fix/typo", text: str = AUTO, **kwargs: Any) -> merge_hub.MergeHub:
    """PR #7（head `ref`）が、PR を開く前の更新 1 件だけの履歴を持つマージ先 `main`（HEAD `t1`）へ向かう偽物。"""
    pull = merge_hub.pull(ref=ref)._replace(created_at=OPENED)
    hub = merge_hub.MergeHub(
        pulls_of={7: pull},
        files={"main": (text, "c1")},
        config_tip="t1",
        activity=[_item(1, "t0", "t1", BEFORE_OPENED)],
        texts_at={"t1": text},
        **kwargs,
    )
    monkeypatch.setattr(ci_cli, "_hub", lambda args: hub)
    return hub


def _approve(hub: merge_hub.MergeHub) -> None:
    target = merge_approval.MergeTarget(merge_hub.REPO, 7, "main", merge_hub.HEAD)
    body = merge_approval.render_merge_row(merge_approval.MergeRow("approved", "user", target, True, "r0"))
    hub.comments_of.setdefault(7, []).append(github.Authored(hub.login, "OWNER", body, author_id=hub.account_id))


def _run(capsys: Any, last_result: Any, *args: str) -> tuple[int, dict]:
    code = ci_cli.main(["merge", *args])
    return code, last_result(capsys.readouterr().out)


def test_5133_a_pull_outside_the_process_merges_without_a_trail(monkeypatch, capsys, last_result) -> None:
    """`fix/typo` の PR は、本番へ自動で届く設定でも、証跡なしでマージへ進む（受け入れ条件 4）。"""
    hub = _hub(monkeypatch)
    code, found = _run(capsys, last_result, "--pr", "7")
    assert code == 0 and hub.merged == [7]
    assert found["metrics"]["merge"] == "merged" and "approved_by" not in found["metrics"]
    assert "comments" not in hub.calls


def test_5133_a_pull_with_a_process_name_still_needs_a_trail(monkeypatch, capsys, last_result, tmp_path) -> None:
    """今の設定で head が工程の名前に合う PR は、履歴を読まずに工程の PR として、証跡が無ければ承認待ちで止まる。履歴の読み取りが失敗しても同じ。"""
    hub = _hub(monkeypatch, ref="sprint/x", activity_fails=True)
    code, found = _run(capsys, last_result, "--pr", "7", "--presented-out", str(tmp_path / "p.json"))
    assert code == 10 and found["status"] == "gate" and hub.merged == []
    assert "branch_activity" not in hub.calls


def test_5133_a_pull_whose_name_fits_the_current_settings_is_a_process_pull(monkeypatch, capsys, last_result, tmp_path) -> None:
    """`branches.base` と同じ名前の head も、今の設定だけで工程の PR とし、履歴を読まない。"""
    hub = _hub(monkeypatch, ref="develop", text=AUTO_BASE_DEVELOP, activity_fails=True)
    code, found = _run(capsys, last_result, "--pr", "7", "--presented-out", str(tmp_path / "p.json"))
    assert code == 10 and found["status"] == "gate" and hub.merged == []
    assert "branch_activity" not in hub.calls


def test_5133_a_pull_that_needs_a_trail_merges_with_the_trail_and_a_process_name(monkeypatch, capsys, last_result) -> None:
    hub = _hub(monkeypatch, ref="sprint/x")
    _approve(hub)
    code, found = _run(capsys, last_result, "--pr", "7")
    assert code == 0 and hub.merged == [7] and found["metrics"]["approved_by"] == "user"


def test_5133_unreadable_history_does_not_ask_for_approval(monkeypatch, capsys, last_result) -> None:
    """履歴を読めず、今の設定で head が工程の名前に合わない PR は、承認を求めずにマージへ進む（決定 5）。"""
    hub = _hub(monkeypatch, activity_fails=True)
    code, _ = _run(capsys, last_result, "--pr", "7")
    assert code == 0 and hub.merged == [7]
    # 送信の直前の履歴は、初めの判定で読めていないので読み直さない
    assert hub.calls.count("branch_activity") == 1


def test_5133_an_unreadable_config_does_not_ask_for_a_trail(monkeypatch, capsys, last_result) -> None:
    """判定が `unknown` なら、工程の PR かを見分けずに（履歴を読まずに）承認を求めない。"""
    hub = _hub(monkeypatch, ref="sprint/x", text="not json")
    code, found = _run(capsys, last_result, "--pr", "7")
    assert code == 0 and hub.merged == [7] and found["metrics"]["verdict"] == "unknown"
    assert "branch_activity" not in hub.calls


@pytest.mark.parametrize("same_blob", [False, True])
def test_5133_a_pull_that_became_a_process_pull_while_waiting_stops_without_a_trail_search(
    monkeypatch, capsys, last_result, same_blob
) -> None:
    """初めは工程の外だった PR が、待つ間の設定のバージョン（元へ戻って blob が同じでもよい）で工程の PR に当たれば、証跡を探さずに止まる。"""
    hub = _hub(monkeypatch, ref="develop")
    _approve(hub)
    middle = _item(2, "t1", "tb", AFTER_OPENED)
    back = _item(3, "tb", "t1", AFTER_OPENED)

    def changed(h: merge_hub.MergeHub) -> None:
        h.activity[:0] = [back, middle]
        h.texts_at["tb"] = AUTO_BASE_DEVELOP

    hub.before_verify = changed
    if not same_blob:
        hub.files_at_merge = {"main": (AUTO, "c2")}
    code, found = _run(capsys, last_result, "--pr", "7", "--production-gate", "defer")
    assert code == causes.exit_code("refused") and hub.merged == []
    assert "判定からやり直す" in found["cause"]["detail"]
    assert "comments" not in hub.calls
    # 差分の本文は、確かめの照会に並べて読む（別に読まない）
    assert hub.verified_commits == [("tb", "t1")] and "files_at" not in hub.calls


def test_5133_a_process_pull_found_with_unreadable_history_still_stops(monkeypatch, capsys, last_result) -> None:
    """送信の直前の履歴の読み取りだけが失敗しても、読み直した設定で head が工程の名前に合えば、`TARGET_MOVED` で止まる。"""
    hub = _hub(monkeypatch, ref="develop")

    def changed(h: merge_hub.MergeHub) -> None:
        h.activity_fails = True
        h.files_at_merge = {"main": (AUTO_BASE_DEVELOP, "c2")}

    hub.before_verify = changed
    code, found = _run(capsys, last_result, "--pr", "7")
    assert code == causes.exit_code("refused") and hub.merged == []
    assert "判定からやり直す" in found["cause"]["detail"]


def test_5133_a_target_updated_after_reading_the_history_stops(monkeypatch, capsys, last_result) -> None:
    """履歴を読んだ後にマージ先が更新された（確かめの照会のHEADが履歴の最も新しい更新後と違う）なら、送らずに止まる。"""
    hub = _hub(monkeypatch)
    hub.before_verify = lambda h: setattr(h, "config_tip", "t2")
    code, found = _run(capsys, last_result, "--pr", "7")
    assert code == causes.exit_code("refused") and hub.merged == []
    assert "更新された" in found["cause"]["detail"]


def test_5133_a_manual_pull_that_becomes_automatic_starts_over_without_a_trail_search(monkeypatch, capsys, last_result) -> None:
    """初めの判定が `manual` で証跡を探さなかった PR は、待つ間に `automatic` へ変われば、証跡を探さずに止まる。"""
    hub = _hub(monkeypatch, ref="sprint/x", text=MANUAL)
    _approve(hub)
    hub.files_at_merge = {"main": (AUTO, "c2")}
    code, found = _run(capsys, last_result, "--pr", "7")
    assert code == causes.exit_code("refused") and hub.merged == []
    assert "判定からやり直す" in found["cause"]["detail"]


def test_5133_the_same_send_reads_the_history_once(monkeypatch) -> None:
    """同じ送信で 2 回目に呼ばれても、履歴と本文を読み直さない。"""
    hub = _hub(monkeypatch)
    pull = hub.pulls_of[7]
    versions = ci_cli.release_config.Versions([], "t1", 1)
    held = merge_rejudge.Held(AUTO, None, None, True, versions)
    rejudge = merge_rejudge.Rejudge(
        hub, pull, merge_approval.MergeTarget(hub.repo, 7, "main", pull.head_sha), ci_cli.Verdict.AUTOMATIC, None, held
    )
    assert rejudge.before_verify() == () and rejudge.before_verify() == ()
    assert hub.calls.count("branch_activity") == 1


def test_5133_versions_beyond_the_batch_are_read_before_the_verification(monkeypatch) -> None:
    """確かめの照会に並べるのは `github.graphql-batch` 件まで。古い側の本文は先に `files_at` で読み、新しい側を並べる。"""
    from ndf.contracts import limits

    size = int(limits.value("github.graphql-batch", "count"))
    hub = _hub(monkeypatch)
    names = [f"c{i:04d}" for i in range(size + 2)]
    chain = ["t1", *names]
    hub.activity[:0] = [_item(10 + i, chain[i], chain[i + 1], AFTER_OPENED) for i in reversed(range(len(names)))]
    hub.config_tip = names[-1]
    pull = hub.pulls_of[7]
    versions = ci_cli.release_config.Versions([], "t1", 1)
    held = merge_rejudge.Held(AUTO, None, None, True, versions)
    rejudge = merge_rejudge.Rejudge(
        hub, pull, merge_approval.MergeTarget(hub.repo, 7, "main", pull.head_sha), ci_cli.Verdict.AUTOMATIC, None, held
    )
    assert rejudge.before_verify() == tuple(names[-size:])
    assert hub.calls.count("files_at") == 1


# --- `--pr-head` と `--match-head-commit` ---


def _pulls(hub: merge_hub.MergeHub, *pulls: Any) -> None:
    hub.pulls_of = {p.number: p for p in pulls}


def _fork(number: int, ref: str = "fix/typo") -> Any:
    return merge_hub.pull(number=number, ref=ref)._replace(cross_repository=True)


def test_5133_pr_head_picks_the_one_pull_of_the_same_repository(monkeypatch, capsys, last_result) -> None:
    hub = _hub(monkeypatch)
    code, _ = _run(capsys, last_result, "--pr-head", "fix/typo")
    assert code == 0 and hub.merged == [7]


@pytest.mark.parametrize(
    "others",
    [
        [],
        [merge_hub.pull(number=8, ref="fix/typo")],
        [_fork(8)],
    ],
    ids=["none", "two-same-repository", "same-repository-and-fork"],
)
def test_5133_pr_head_stops_when_it_cannot_pick_one(monkeypatch, capsys, last_result, others) -> None:
    hub = _hub(monkeypatch)
    pulls = [hub.pulls_of[7], *others] if others else []
    _pulls(hub, *pulls)
    code, found = _run(capsys, last_result, "--pr-head", "fix/typo")
    assert code == causes.exit_code("precondition") and hub.merged == []
    assert "--repo <所有者>/<リポジトリ> --pr <番号>" in found["cause"]["detail"]


def test_5133_pr_head_stops_for_a_fork_pull_only(monkeypatch, capsys, last_result) -> None:
    hub = _hub(monkeypatch)
    _pulls(hub, _fork(8))
    code, found = _run(capsys, last_result, "--pr-head", "fix/typo")
    assert code == causes.exit_code("precondition") and hub.merged == []
    assert "フォークの PR" in found["cause"]["detail"] and "--repo <所有者>/<リポジトリ> --pr <番号>" in found["cause"]["detail"]


@pytest.mark.parametrize(
    "args",
    [
        ["--pr-head", "x", "--pr", "7"],
        ["--pr-head", "x", "--branch", "x"],
        ["--pr-head", "owner:x"],
        ["--match-head-commit", "abcdef0", "--branch", "x"],
        ["--pr", "7", "--match-head-commit", "xyz"],
        ["--pr", "7", "--match-head-commit", "abc"],
    ],
)
def test_5133_invalid_combinations_are_stopped(monkeypatch, capsys, last_result, args) -> None:
    hub = _hub(monkeypatch)
    code, _ = _run(capsys, last_result, *args)
    assert code == causes.exit_code("invalid") and hub.merged == []


def test_5133_pr_head_checks_the_reviewed_head_against_the_selected_pull(monkeypatch, capsys, last_result) -> None:
    hub = _hub(monkeypatch)
    code, found = _run(capsys, last_result, "--pr-head", "fix/typo", "--reviewed", "e" * 40)
    assert code == causes.exit_code("refused") and hub.merged == []
    assert "レビューを経た HEAD" in found["cause"]["detail"]


def test_5133_a_match_head_commit_mismatch_keeps_the_queue_entry(monkeypatch, capsys, last_result) -> None:
    """`--match-head-commit` だけが合わないときは、マージキューの登録を外さずに止まる。承認した対象との不一致は、これまでどおり外す。"""
    hub = _hub(monkeypatch)
    hub.pulls_of[7], hub.entries[7] = hub.pulls_of[7]._replace(queued=True), merge_hub.QUEUED_AT  # 外す項目は追加時刻で特定する（#5099）
    code, found = _run(capsys, last_result, "--pr", "7", "--match-head-commit", "e" * 7)
    assert code == causes.exit_code("refused") and hub.merged == [] and hub.dequeued == []
    assert "--match-head-commit" in found["cause"]["detail"]
    # 承認した HEAD も合わないときも、`--match-head-commit` の不一致を先に返し、登録を外さない
    code, found = _run(
        capsys, last_result, "--pr", "7", "--match-head-commit", "e" * 7, "--approved-head", "f" * 40, "--approved-base", "main"
    )
    assert code == causes.exit_code("refused") and hub.dequeued == [] and "--match-head-commit" in found["cause"]["detail"]
    code, _ = _run(capsys, last_result, "--pr", "7", "--approved-head", "e" * 40, "--approved-base", "main")
    assert hub.dequeued == [7]


def test_5133_a_short_match_head_commit_sends_the_full_sha(monkeypatch) -> None:
    sent: list[Optional[str]] = []
    hub = _hub(monkeypatch)
    real = hub.merge

    def merge(number, expect_head=None, **kw):
        sent.append(expect_head)
        return real(number, expect_head=expect_head, **kw)

    hub.merge = merge  # type: ignore[method-assign]
    assert ci_cli.main(["merge", "--pr", "7", "--match-head-commit", merge_hub.HEAD[:7]]) == 0
    assert sent == [merge_hub.HEAD]


@pytest.mark.parametrize(("extra", "required"), [(["--method", "merge"], True), (["--default-method", "merge"], False), ([], False)])
def test_5133_an_explicit_method_is_required_of_the_queue(monkeypatch, extra, required) -> None:
    """利用者が指定した `--method` は、直接のマージが merge queue への追加に切り替わってもキューの方式と照らす（`require_method`）。
    `ndf route` が補った `--default-method` と、省いたときは、キューの方式に従う。どちらも方式の値は同じく送る。"""
    seen: list[tuple[Optional[str], bool]] = []
    hub = _hub(monkeypatch)
    real = hub.merge

    def merge(number, method=None, require_method=False, **kw):
        seen.append((method, require_method))
        return real(number, method=method, require_method=require_method, **kw)

    hub.merge = merge  # type: ignore[method-assign]
    ci_cli.main(["merge", "--pr", "7", *extra])
    assert seen == [(extra[1] if extra else None, required)]


def test_5133_method_and_default_method_are_not_given_together(monkeypatch, capsys, last_result) -> None:
    hub = _hub(monkeypatch)
    code, _ = _run(capsys, last_result, "--pr", "7", "--method", "merge", "--default-method", "squash")
    assert code == causes.exit_code("invalid") and hub.merged == []


def test_5133_a_merged_pull_is_checked_against_match_head_commit(monkeypatch, capsys, last_result) -> None:
    """マージ済みの PR でも、`--match-head-commit` が head と違えば成功を返さずに `refused` で止まる。合えば既にマージ済みの ok。"""
    hub = _hub(monkeypatch)
    hub.pulls_of[7] = merge_hub.pull(merged=True)
    code, found = _run(capsys, last_result, "--pr", "7", "--match-head-commit", "e" * 7)
    assert code == causes.exit_code("refused") and "--match-head-commit" in found["cause"]["detail"]
    code, found = _run(capsys, last_result, "--pr", "7", "--match-head-commit", merge_hub.HEAD[:7])
    assert code == 0 and found["metrics"]["merge"] == "already"


def test_5133_a_stale_approved_config_stops_before_reading_the_history(monkeypatch, capsys, last_result) -> None:
    """`--approved-config` が今の設定のバージョンと違えば、履歴を読まずに承認の取り直しで止まる。"""
    hub = _hub(monkeypatch)
    code, found = _run(capsys, last_result, "--pr", "7", "--approved-config", "c0")
    assert code == causes.exit_code("approval_stale") and hub.merged == []
    assert "branch_activity" not in hub.calls and "files_at" not in hub.calls


def _outside_rejudge(hub: merge_hub.MergeHub) -> merge_rejudge.Rejudge:
    pull = hub.pulls_of[7]
    held = merge_rejudge.Held(AUTO, None, None, True, ci_cli.release_config.Versions([], "t1", 1))
    target = merge_approval.MergeTarget(hub.repo, 7, "main", pull.head_sha)
    return merge_rejudge.Rejudge(hub, pull, target, ci_cli.Verdict.AUTOMATIC, None, held)


def test_5133_the_fast_forward_lines_up_only_what_fits_in_the_reread(monkeypatch) -> None:
    """早送りの読み直しの照会には、設定と既存の選択の後ろに収まる件数（`pair_room`）だけを並べ、超えた分は先に `files_at` で読む。"""
    room = ci_cli.release_config.pair_room()
    hub = _hub(monkeypatch)
    names = [f"c{i:04d}" for i in range(room + 1)]
    chain = ["t1", *names]
    hub.activity[:0] = [_item(10 + i, chain[i], chain[i + 1], AFTER_OPENED) for i in reversed(range(len(names)))]
    hub.config_tip = names[-1]
    assert _outside_rejudge(hub).before_verify(room) == tuple(names[-room:])
    assert hub.calls.count("files_at") == 1


def test_5133_bodies_read_in_the_verification_are_not_lined_up_again(monkeypatch) -> None:
    """確かめの照会で読めた本文は引き継ぎ、キューへ切り替えた 2 回目の確かめの照会には、読めなかったバージョンだけを並べ直す。"""
    hub = _hub(monkeypatch)
    hub.activity[:0] = [_item(3, "ta", "tb", AFTER_OPENED), _item(2, "t1", "ta", AFTER_OPENED)]
    rejudge = _outside_rejudge(hub)
    assert rejudge.before_verify() == ("ta", "tb")
    now = github.FileAt(merge_hub.REPO, AUTO, "c1", "tb")
    assert rejudge(now, (AUTO, None), unread=(1,)) is None
    assert rejudge.before_verify() == ("tb",)
    assert rejudge(now, (AUTO,)) is None
    assert rejudge.before_verify() == ()


def test_5133_a_version_still_unread_in_the_second_verification_counts_as_unreadable(monkeypatch) -> None:
    """2 回目の照会でも読めなかったバージョンは読めないバージョンとして数え、読めたバージョンで工程の PR と分かれば止まる。"""
    hub = _hub(monkeypatch, ref="develop")
    hub.activity[:0] = [_item(3, "ta", "tb", AFTER_OPENED), _item(2, "t1", "ta", AFTER_OPENED)]
    rejudge = _outside_rejudge(hub)
    rejudge.before_verify()
    now = github.FileAt(merge_hub.REPO, AUTO, "c1", "tb")
    assert rejudge(now, (AUTO, None), unread=(1,)) is None
    stop = rejudge(now, (AUTO_BASE_DEVELOP,))
    assert stop is not None and stop.kind == ci_cli.github_merge.TARGET_MOVED


def test_5133_a_target_moved_after_the_history_is_checked_against_the_current_settings_first(monkeypatch) -> None:
    """マージ先が進んだ停止でも、今の設定だけで工程の PR と分かれば、承認が要ると分かった停止として返す。"""
    hub = _hub(monkeypatch, ref="develop")
    rejudge = _outside_rejudge(hub)
    rejudge.before_verify()
    stop = rejudge(github.FileAt(merge_hub.REPO, AUTO_BASE_DEVELOP, "c2", "t2"))
    assert stop is not None and "承認が要ると分かった" in stop.detail
    moved = rejudge(github.FileAt(merge_hub.REPO, AUTO, "c1", "t2"))
    assert moved is not None and "更新された" in moved.detail


def test_5133_a_moved_stop_keeps_a_queue_entry_only_with_a_valid_approval(monkeypatch) -> None:
    """マージ先が進んだ停止では、キューの項目に結び付いた承認を、最終確認で読んだ設定のバージョンと項目の追加時刻で照らす（キューの検査と同じ確かめ方）。"""
    hub = _hub(monkeypatch)
    rejudge = _outside_rejudge(hub)
    rejudge.before_verify()
    asked: list[tuple[Optional[str], Optional[str]]] = []

    def approved(hub_: Any, seen: Any, pull: Any, oid: Optional[str], entry_at: Optional[str]) -> bool:
        asked.append((oid, entry_at))
        return entry_at == "e1"

    monkeypatch.setattr(merge_rejudge.ci_queue_check, "entry_approved", approved)
    stop = rejudge(github.FileAt(merge_hub.REPO, AUTO, "c1", "t2"))
    assert stop is not None and stop.keep_queue is not None
    assert stop.keep_queue("e0") is False and stop.keep_queue("e1") is True
    assert asked == [("c1", "e0"), ("c1", "e1")]
