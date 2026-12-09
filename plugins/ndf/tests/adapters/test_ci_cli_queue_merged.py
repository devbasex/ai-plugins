"""マージ後の突き合わせ（#5099 の Task 7）: マージ直前の設定のバージョンと、承認の取り消しを、マージの後に読んで警告で知らせる。

設定は PR を適用する前のコミットの値で見るので、対象の PR 自身が設定を変えても、後から設定が承認時の値に戻っても、結果が変わらない。
中断の後に `ndf ci merge --pr` を打ち直した（既にマージ済みの）ときも、投入時の記録で同じ結果になる。偽の GitHub と偽の時計だけを使う。
"""

from __future__ import annotations

import pytest

from ndf import ci_plan, ci_queue, ci_queue_merged
from ndf.adapters import github_merge, github_queue
from ndf.adapters.github import GitHubError

import merge_hub

from .test_ci_cli_queue_self import _rules_without, _setup, _waiting
from .test_ci_cli_target import QUEUE_RULES, _bound, _bound_hub, _merge_cmd, _section, trail_publisher
from .test_ci_cli_target import _run as _run_cli


# --- マージ後の突き合わせ（#5099 の Task 7: 設定の突き合わせ・承認の取り消しの突き合わせ・中断の後に既にマージ済みだった呼び出し） -----------------------------

PRE = merge_hub.BEFORE_SHA
MERGED_AT_OLD = "2026-11-29T00:00:00Z"


def _self_rules(*, method: str = "MERGE") -> list[dict]:
    """必須のチェックを欠いた（キューの検査が照らせない）規則。キューの方式は `method`。"""
    return _rules_without(lambda r: (r[1]["parameters"].update(required_status_checks=[]), r[0]["parameters"].update(merge_method=method)))


def _self_hub(monkeypatch: pytest.MonkeyPatch, method: str = "merge", **hub_args: object) -> tuple[merge_hub.MergeHub, list[str], dict]:
    section = _section(commit=method)
    hub = _bound_hub(monkeypatch, section, **hub_args)
    bound = _bound(hub, section)
    hub.rules_of = {"main": _self_rules(method=method.upper())}
    if method == "merge":  # merge commit は親が 2 つ（マージ前のコミットと PR の最後のコミット）
        hub.parents_of = {merge_hub.MERGE_SHA: [PRE, merge_hub.HEAD]}
    return hub, bound, section


def _cmd(bound: list[str], method: str = "merge") -> list[str]:
    return ["merge", "--pr", "7", "--approved-head", merge_hub.HEAD, "--approved-base", "main", "--method", method, *bound]


def _pre_config(hub: merge_hub.MergeHub, oid: str, sha: str = PRE) -> None:
    """マージする前のマージ先のコミット `sha` の設定のバージョンを `oid` にする。"""
    hub.head_files[sha] = (hub.files["main"][0], oid)


def test_5099_a_merge_on_the_self_route_with_the_same_config_carries_no_warning(monkeypatch, capsys, last_result) -> None:
    """通常の `ndf ci merge` が NDF だけで照らす経路に入り、マージ直前の設定が承認時と同じなら、設定・承認の警告を載せない。"""
    hub, bound, _ = _self_hub(monkeypatch)
    _pre_config(hub, "c1")
    found = _run_cli(_cmd(bound), capsys, last_result)
    assert found["kind"] == "ok" and found["outputs"] == {"queue_check": "self"}


def test_5099_a_config_that_differed_just_before_the_merge_is_reported_as_drift(monkeypatch, capsys, last_result) -> None:
    """承認した設定（c1）と違う設定（c2）のマージ先へ適用された（キューが先に別の PR の設定を入れた）ときは `drift`。マージは成功のまま。"""
    hub, bound, _ = _self_hub(monkeypatch)
    _pre_config(hub, "c2")
    found = _run_cli(_cmd(bound), capsys, last_result)
    assert found["kind"] == "ok" and found["outputs"]["config_drift"] == "drift" and "approval_revoked" not in found["outputs"]
    assert "承認時と違う" in found["summary"]


def test_5099_a_pull_that_changes_the_config_itself_is_not_reported(monkeypatch, capsys, last_result) -> None:
    """対象の PR 自身が設定を変えるマージは、マージ後の設定（c2）が承認時と違っても、適用前のコミットの設定（c1）で照らすので警告にしない。"""
    hub, bound, _ = _self_hub(monkeypatch)
    _pre_config(hub, "c1")

    def land_and_change(h: merge_hub.MergeHub) -> None:
        if h.pulls_of[7].queued:
            h.land_queue(7)
            h.files["main"] = (h.files["main"][0], "c2")

    hub.on_sleep = land_and_change
    found = _run_cli(_cmd(bound), capsys, last_result)
    assert found["kind"] == "ok" and "config_drift" not in found["outputs"]


def test_5099_an_already_merged_pull_is_reconciled_with_the_recorded_values(monkeypatch, capsys, last_result) -> None:
    """マージの後に設定が変わり（c2）、`merge.method` が変わり、チェックが導入されても、打ち直しの結果は投入時の記録で同じ警告になる。"""
    hub, bound, section = _self_hub(monkeypatch)
    _pre_config(hub, "c2")
    first = _run_cli(_cmd(bound), capsys, last_result)
    after_later_changes = merge_hub.project_text({**section, "merge": {**section["merge"], "method": "strict"}})
    hub.files["main"] = (after_later_changes, "c9")  # マージ後に設定が変わる
    hub.rules_of = {"main": QUEUE_RULES}  # マージ後にチェックが導入される
    again = _run_cli(_cmd(bound), capsys, last_result)
    assert first["outputs"] == again["outputs"] == {"queue_check": "self", "config_drift": "drift"}
    assert again["metrics"]["merge"] == "already"


def test_5099_a_config_that_returned_to_the_approved_value_is_still_drift(monkeypatch, capsys, last_result) -> None:
    """マージ直前は承認時と違った（c2）が、後から設定が承認時の値（c1）に戻っても、マージの時点の値で判定して `drift`。"""
    hub, bound, _ = _self_hub(monkeypatch)
    _pre_config(hub, "c2")
    _run_cli(_cmd(bound), capsys, last_result)
    hub.files["main"] = (hub.files["main"][0], "c1")  # 承認時の値に戻った
    again = _run_cli(_cmd(bound), capsys, last_result)
    assert again["outputs"]["config_drift"] == "drift"


@pytest.mark.parametrize(("in_pull", "before", "expected"), [("c2", "c1", None), ("c1", "c2", "drift")], ids=["ok", "drift"])
def test_5099_a_rebase_of_several_commits_reads_the_commit_before_the_first_one(
    monkeypatch, capsys, last_result, in_pull, before, expected
) -> None:
    """rebase は最後のコミットから PR のコミット数だけ第 1 親をたどる。第 1 親（PR 内のコミット）を使うと誤警告・見落としになる設定でも正しく判定する。"""
    hub, bound, _ = _self_hub(monkeypatch, method="rebase")
    tip, middle, first = merge_hub.MERGE_SHA, "e" * 40, "f" * 40
    hub.commit_count = 3
    hub.parents_of = {tip: [middle], middle: [first], first: [PRE]}
    _pre_config(hub, before)
    _pre_config(hub, in_pull, middle)
    _pre_config(hub, in_pull, first)
    found = _run_cli(_cmd(bound, "rebase"), capsys, last_result)
    assert found["kind"] == "ok" and found["outputs"].get("config_drift") == expected


def test_5099_the_commit_before_the_merge_is_not_identified_when_the_form_does_not_fit(monkeypatch) -> None:
    """方式を特定できない場合は、承認時と違うのに警告が出ない状態にせず `unknown`（突き合わせ不能）にする。"""
    hub, bound, _ = _setup(monkeypatch)
    hub.land_queue(7)
    _pre_config(hub, "c1")
    w = _waiting(hub, bound)
    merged = merge_hub.MERGE_SHA
    assert ci_queue.config_drift(w, 7, "squash") == "ok"
    assert ci_queue.config_drift(w, 7, None) == "unknown"  # 記録を読めない
    assert ci_queue.config_drift(w, 7, "merge") == "unknown"  # 方式が merge なのにマージのコミットの親が 1 つ
    hub.commit_count = 2
    assert ci_queue.config_drift(w, 7, "") == "unknown"  # 方式の記録が無く、PR のコミットが 2 つ以上で squash と rebase を区別できない
    hub.commit_count = 1
    assert ci_queue.config_drift(w, 7, "") == "ok"  # PR のコミットが 1 つなら squash と rebase は同じ
    hub.parents_of[merged] = [PRE, "e" * 40]
    assert ci_queue.config_drift(w, 7, "squash") == "unknown"  # 方式が squash なのにマージのコミットの親が 2 つ
    assert ci_queue.config_drift(w, 7, "") == "ok"  # 親が 2 つなら merge commit
    hub.parents_of = {}
    assert ci_queue.config_drift(w, 7, "squash") == "unknown"  # 親を読めない


def test_5099_a_rebase_whose_commits_are_not_in_a_line_is_not_identified(monkeypatch) -> None:
    """rebase でたどる途中のコミットの親が 1 つでなければ、適用前のコミットだと確かめられないので特定しない。"""
    hub, bound, _ = _setup(monkeypatch)
    hub.land_queue(7)
    hub.commit_count = 3
    hub.parents_of = {merge_hub.MERGE_SHA: ["e" * 40], "e" * 40: ["f" * 40, PRE]}
    assert ci_queue.config_drift(_waiting(hub, bound), 7, "rebase") == "unknown"


def _revoke(hub: merge_hub.MergeHub, section: dict, bound: list[str]) -> int:
    """承認した提示への回答として、承認を却下へ変え（回答の連なりで有効な最新の回答になる）、その回答のコメントの ID を返す。"""
    from ndf.core.merge_approval import REJECTED
    from ndf.core.branch_strategy import Strategy
    from ndf.domains.release import trail

    from .test_ci_cli_target import _material

    shown = trail.Shown(merge_hub.HEAD, trail.material_digest(_material()), int(bound[3]), int(bound[5]))
    return trail.answer(hub, 7, REJECTED, "user", shown, Strategy(section)).origin


def test_5099_the_revocation_before_the_merge_is_reported_and_after_the_merge_is_not(monkeypatch) -> None:
    """承認の取り消しは、マージされた時刻より前なら `yes`、後なら `no`。同一時刻・時刻を読めないときは取り消しと報告せず `unknown`。"""
    hub, bound, section = _setup(monkeypatch)
    w = _waiting(hub, bound)
    assert ci_queue.revoked_before(w, merge_hub.iso(hub.now)) == "no"  # 承認が今も有効
    hub.now += 10
    _revoke(hub, section, bound)
    at = merge_hub.iso(hub.now)
    later, earlier = merge_hub.iso(hub.now + 5), merge_hub.iso(hub.now - 5)
    assert ci_queue.revoked_before(w, later) == "yes"
    assert ci_queue.revoked_before(w, earlier) == "no"
    assert ci_queue.revoked_before(w, at) == "unknown"
    assert ci_queue.revoked_before(w, None) == "unknown"


def test_5099_an_approval_that_stopped_counting_for_another_reason_is_unknown(monkeypatch) -> None:
    """提示を出し直して承認が有効でなくなったのは、取り消しと区別できない証跡の不足なので、取り消しと報告せず `unknown`。"""
    hub, bound, section = _setup(monkeypatch)
    w = _waiting(hub, bound)
    _bound(hub, section, reask=True)
    assert ci_queue.revoked_before(w, merge_hub.iso(hub.now + 5)) == "unknown"


def test_5099_an_already_merged_pull_reports_a_revocation_before_the_merge(monkeypatch, capsys, last_result) -> None:
    """中断の後に既にマージ済みだった呼び出しでも、マージより前の取り消しは `approval_revoked`。マージより後の取り消しは載せない。"""
    from ndf.core import merge_approval

    hub, bound, section = _self_hub(monkeypatch)
    _pre_config(hub, "c1")
    sent = trail_publisher(hub).comment(7, merge_approval.render_enqueue(int(bound[5]), 1, "first", "self", "merge")).comment_id
    trail_publisher(hub).comment(7, merge_approval.render_entry(int(bound[5]), int(bound[3]), "c1", MERGED_AT_OLD, sent))
    hub.now += 10
    _revoke(hub, section, bound)
    hub.land_queue(7)
    hub.merged_at[7] = merge_hub.iso(hub.now + 5)
    before = _run_cli(_cmd(bound), capsys, last_result)
    hub.merged_at[7] = merge_hub.iso(hub.now - 5)
    after = _run_cli(_cmd(bound), capsys, last_result)
    assert before["outputs"] == {"queue_check": "self", "approval_revoked": True}
    assert after["outputs"] == {"queue_check": "self"}


def test_5099_an_already_merged_pull_without_a_self_record_returns_the_plain_ok(monkeypatch, capsys, last_result) -> None:
    """追加の記録が無い（キューの検査が照らせる構成で入れた・NDF が入れていない）マージ済みの PR は、突き合わせせずこれまでの `ok`。"""
    hub, bound, _ = _self_hub(monkeypatch)
    hub.land_queue(7)
    found = _run_cli(_cmd(bound), capsys, last_result)
    assert found["kind"] == "ok" and found["metrics"]["merge"] == "already" and "outputs" not in found
    assert "commit_history" not in hub.calls


def test_5099_a_complete_configuration_does_not_reconcile_after_the_merge(monkeypatch, capsys, last_result) -> None:
    """キューの検査が照らせる構成（`checked` の経路）は、マージ後に突き合わせしない（受け入れ条件 7 の退行を防ぐ）。"""
    section = _section()
    hub = _bound_hub(monkeypatch, section)
    found = _run_cli(_merge_cmd(*_bound(hub, section)), capsys, last_result)
    assert found["kind"] == "ok" and "outputs" not in found
    assert "commit_history" not in hub.calls


def test_5099_comments_that_cannot_be_read_after_the_merge_do_not_turn_the_success_into_a_failure(monkeypatch) -> None:
    """マージは済んでいるので、承認の取り消しを突き合わせできなくても成功のまま返し、突き合わせできなかったことを `summary` の末尾に書く。"""
    hub, bound, _ = _setup(monkeypatch)
    hub.land_queue(7)

    def unreadable(_number: int) -> list:
        raise GitHubError("コメントを読めない（偽の失敗）")

    hub.comments = unreadable  # type: ignore[method-assign]
    found = ci_queue.merged_result(_waiting(hub, bound), merge_hub.iso(hub.now), "マージされた")
    assert found["status"] == "ok" and found["outputs"]["config_drift"] == "unknown" and "approval_revoked" not in found["outputs"]
    assert "確かめられなかった" in found["summary"]


def test_5099_a_config_change_after_the_approval_stops_the_ndf_ci_merge_on_the_self_route(monkeypatch, capsys, last_result) -> None:
    """条件 6: 通常の `ndf ci merge` が NDF だけで照らす経路に入り、承認の後にマージ先の設定が変われば、マージされず `approval_stale` で止まる。"""
    hub, bound, _ = _self_hub(monkeypatch)

    def change_config(h: merge_hub.MergeHub) -> None:
        h.files["main"] = (h.files["main"][0], "c2")

    hub.on_sleep = change_config
    found = _run_cli(_cmd(bound), capsys, last_result)
    assert found["kind"] == "approval_stale" and found["outputs"]["dequeue"] == "removed" and hub.merged == []


# --- マージ後の突き合わせの指摘への対応（#5099 の Task 7 の r1） ---------------------------------------------------------------


def _enqueue_record(hub: merge_hub.MergeHub, bound: list[str], approval: int = 0) -> int:
    """投入を送った追加の記録を書き、そのコメントの ID を返す（結び付けが指す）。"""
    from ndf.core import merge_approval

    body = merge_approval.render_enqueue(approval or int(bound[5]), 1, "first", "self", "merge")
    return trail_publisher(hub).comment(7, body).comment_id


def _entry_record(hub: merge_hub.MergeHub, bound: list[str], enqueue: int, approval: int = 0) -> None:
    """追加の記録 `enqueue` の投入の結び付けを書く。"""
    from ndf.core import merge_approval

    body = merge_approval.render_entry(approval or int(bound[5]), int(bound[3]), "c1", MERGED_AT_OLD, enqueue)
    trail_publisher(hub).comment(7, body)


def test_5099_a_merge_without_a_binding_after_the_enqueue_record_is_not_reconciled_with_the_old_approval(
    monkeypatch, capsys, last_result
) -> None:
    """r1-2: 投入の記録の後に結び付けが無い（投入の要求が失敗し、PR が別の経路でマージされた）なら、古い承認と方式で照らし済みと報告せず、
    結び付けが無いことと、設定・承認のどちらも `unknown` を返す。"""
    hub, bound, _ = _self_hub(monkeypatch)
    _pre_config(hub, "c1")
    _enqueue_record(hub, bound)
    hub.land_queue(7)
    found = _run_cli(_cmd(bound), capsys, last_result)
    assert found["kind"] == "ok"
    assert found["outputs"] == {"queue_check": "self", "entry_unbound": True, "config_drift": "unknown", "approval_revoked": "unknown"}


def test_5099_a_merge_whose_latest_binding_is_another_approval_is_unknown(monkeypatch, capsys, last_result) -> None:
    """r1-2: マージされた項目の結び付けが別の承認のもの（同じ PR を別の承認で入れ直した）なら、古い承認の記録で照らさず `unknown`。"""
    hub, bound, _ = _self_hub(monkeypatch)
    _pre_config(hub, "c1")
    sent = _enqueue_record(hub, bound)
    _entry_record(hub, bound, sent)
    _entry_record(hub, bound, sent, approval=int(bound[5]) + 1000)
    hub.land_queue(7)
    found = _run_cli(_cmd(bound), capsys, last_result)
    assert found["outputs"] == {"queue_check": "self", "config_drift": "unknown", "approval_revoked": "unknown"}


def test_5099_a_rejection_of_another_presentation_is_not_reported_as_the_revocation(monkeypatch) -> None:
    """r1-3: 別の資料で新しく提示し、その提示への回答を却下にしても、マージに使った承認（前の提示への承認）の取り消しとして報告せず
    `unknown`。同じ資料の出し直しは最新の提示を返すだけなので、資料を変えて新しい提示を書く。"""
    from ndf.core.approval_words import REJECTED
    from ndf.core.branch_strategy import Strategy
    from ndf.domains.release import trail

    from .test_ci_cli_target import _material

    hub, bound, section = _setup(monkeypatch)
    w = _waiting(hub, bound)
    material = _material("資料を直した")
    other = trail.present(hub, 7, material, Strategy(section))
    assert other.presentation != int(bound[3])  # 前の提示と別の提示
    hub.now += 10
    shown = trail.Shown(merge_hub.HEAD, trail.material_digest(material), other.presentation, other.after)
    trail.answer(hub, 7, REJECTED, "user", shown, Strategy(section))
    assert ci_queue.revoked_before(w, merge_hub.iso(hub.now + 5)) == "unknown"


def test_5099_a_reapproval_after_the_merge_keeps_the_revocation_before_the_merge(monkeypatch) -> None:
    """r1-4: 承認 → 却下 → マージ → 再承認でも、マージより後の回答を判定に入れず、打ち直しても同じ `yes` を返す。"""
    from ndf.core.approval_words import APPROVED, REJECTED
    from ndf.core.branch_strategy import Strategy
    from ndf.domains.release import trail

    from .test_ci_cli_target import _material

    hub, bound, section = _setup(monkeypatch)
    w = _waiting(hub, bound)
    digest = trail.material_digest(_material())
    hub.now += 10
    shown = trail.Shown(merge_hub.HEAD, digest, int(bound[3]), int(bound[5]))
    rejected = trail.answer(hub, 7, REJECTED, "user", shown, Strategy(section))
    merged_at = merge_hub.iso(hub.now + 5)
    assert ci_queue.revoked_before(w, merged_at) == "yes"
    hub.now += 10
    again = trail.Shown(merge_hub.HEAD, digest, int(bound[3]), rejected.origin)
    trail.answer(hub, 7, APPROVED, "user", again, Strategy(section))
    assert ci_queue.revoked_before(w, merged_at) == "yes"


def test_5099_an_entry_merged_before_it_was_taken_out_unbound_gives_the_same_result_on_a_rerun(monkeypatch, capsys, last_result) -> None:
    """r1-5: 結び付けを書けず、外す前にマージされた項目は、初回も打ち直しも、結び付けが無いことと設定・承認の `unknown` を同じ値で返す。"""
    from ndf.core import merge_approval

    hub, bound, _ = _self_hub(monkeypatch)
    _pre_config(hub, "c1")
    hub.failing_posts = (merge_approval.ENTRY_MARK,)
    hub.before_post = lambda h, body: h.land_queue(7) if merge_approval.ENTRY_MARK in body else None
    first = _run_cli(_cmd(bound), capsys, last_result)
    hub.before_post = None
    again = _run_cli(_cmd(bound), capsys, last_result)
    assert first["kind"] == again["kind"] == "ok"
    expected = {"queue_check": "self", "entry_unbound": True, "config_drift": "unknown", "approval_revoked": "unknown"}
    assert first["outputs"] == again["outputs"] == expected


def test_5099_a_merge_while_taking_out_a_voided_entry_is_reconciled_in_the_command(monkeypatch) -> None:
    """r1-6: 承認の失効を読んで項目を外す途中でマージが確定したら（外す結果が `merged`）、マージ結果の確認を利用者に求めず、
    コマンドの中で突き合わせた成功を返す。"""
    from ndf.core import merge_approval

    hub, bound, section = _setup(monkeypatch)
    _pre_config(hub, "c1")
    entry_at = merge_hub.iso(hub.now)
    sent = trail_publisher(hub).comment(7, merge_approval.render_enqueue(int(bound[5]), 1, "first", "self", "squash")).comment_id
    trail_publisher(hub).comment(7, merge_approval.render_entry(int(bound[5]), int(bound[3]), "c1", entry_at, sent))
    hub.now += 10
    _revoke(hub, section, bound)
    hub.now += 5
    hub.land_queue(7)
    found = ci_queue.released_stop(
        _waiting(hub, bound), "承認が有効でなくなった", ci_queue.expiry_of(github_merge.DEQUEUE_MERGED, entry_at)
    )
    assert found["status"] == "ok" and found["outputs"]["queue_check"] == "self"
    assert found["outputs"].get("approval_revoked") is True and "config_drift" not in found["outputs"]


def test_5099_an_unreadable_merge_time_still_reconciles_the_config(monkeypatch, capsys, last_result) -> None:
    """r1-7: 記録を読んだ後にマージの時刻だけを読めなくても、設定はマージのコミットから照らし、警告を落とさない。"""
    from ndf.core import release_config

    hub, bound, _ = _self_hub(monkeypatch)
    _pre_config(hub, "c2")
    _entry_record(hub, bound, _enqueue_record(hub, bound))
    hub.land_queue(7)

    def unreadable(*_a: object, **_k: object) -> object:
        raise GitHubError("PR を読めない（偽の失敗）")

    monkeypatch.setattr(release_config, "read_pair_of", unreadable)
    found = ci_plan.reconcile_merged(_args(bound), hub, hub.pulls_of[7])
    assert found is not None and found["outputs"]["config_drift"] == "drift"


def test_5099_unreadable_records_are_reported_as_not_reconciled(monkeypatch) -> None:
    """r1-7: 投入の記録そのものを読めなければ、突き合わせできなかったことを結果に残す（警告の無い通常の `ok` に戻さない）。"""
    hub, bound, _ = _self_hub(monkeypatch)
    hub.land_queue(7)

    def unreadable(_number: int) -> list:
        raise GitHubError("コメントを読めない（偽の失敗）")

    hub.comments = unreadable  # type: ignore[method-assign]
    found = ci_plan.reconcile_merged(_args(bound), hub, hub.pulls_of[7])
    assert found is not None and found["outputs"] == {"config_drift": "unknown", "approval_revoked": "unknown"}


def test_5099_the_reconciliation_reads_the_comments_and_the_pull_once(monkeypatch) -> None:
    """r1-8: 打ち直しの突き合わせは、経路を決めたコメントの一覧とマージのコミットを使い回し、コメントと PR の詳細を読み直さない。"""
    hub, bound, _ = _self_hub(monkeypatch)
    _pre_config(hub, "c1")
    _entry_record(hub, bound, _enqueue_record(hub, bound))
    hub.land_queue(7)
    hub.calls.clear()
    found = ci_plan.reconcile_merged(_args(bound), hub, hub.pulls_of[7])
    assert found is not None and found["outputs"] == {"queue_check": "self"}
    assert hub.calls.count("comments") == 1 and "pulls" not in hub.calls


def test_5099_a_rebase_reads_the_history_in_one_request(monkeypatch) -> None:
    """r1-9: rebase の適用前のコミットは、PR のコミット数と履歴を 1 回の照会で読み、コミットごとの直列の要求を送らない。"""
    hub, bound, _ = _setup(monkeypatch)
    hub.land_queue(7)
    tip, middle, first = merge_hub.MERGE_SHA, "e" * 40, "f" * 40
    hub.commit_count = 3
    hub.parents_of = {tip: [middle], middle: [first], first: [PRE]}
    _pre_config(hub, "c1")
    hub.calls.clear()
    assert ci_queue.config_drift(_waiting(hub, bound), 7, "rebase") == "ok"
    assert hub.calls.count("commit_history") == 1


def _args(bound: list[str]) -> object:
    import argparse

    return argparse.Namespace(approved_config=bound[1], presentation=int(bound[3]), approval=int(bound[5]))


# --- マージ後の突き合わせの 2 回目の指摘への対応（#5099 の Task 7 の r2） ---------------------------------------------------------


def _record(hub: merge_hub.MergeHub, body: str) -> int:
    return trail_publisher(hub).comment(7, body).comment_id


def test_5099_a_watched_entry_that_was_taken_out_before_another_merge_is_unknown_on_both_entries(monkeypatch, capsys, last_result) -> None:
    """r2-3: 監視していた項目を外した記録があり、その後に別の経路でマージされたら、初回（キューを出たのを見届けた）も打ち直しも、
    古い承認で照らさず同じ `unknown` を返す。"""
    from ndf.core import merge_approval

    hub, bound, _ = _self_hub(monkeypatch)
    _pre_config(hub, "c1")
    _entry_record(hub, bound, _enqueue_record(hub, bound))
    intent = _record(hub, merge_approval.render_intent(MERGED_AT_OLD, int(bound[5]), "待ちの期限"))
    _record(hub, merge_approval.render_result(intent, github_merge.REMOVED, MERGED_AT_OLD))
    hub.land_queue(7)
    w = _waiting(hub, bound)
    first = ci_queue.merged_result(w, merge_hub.iso(hub.now), "マージされた", known=ci_queue.Known(merge_hub.MERGE_SHA))
    again = _run_cli(_cmd(bound), capsys, last_result)
    expected = {"queue_check": "self", "config_drift": "unknown", "approval_revoked": "unknown"}
    assert first["outputs"] == again["outputs"] == expected


def test_5099_a_merge_requeued_through_the_checked_queue_is_not_reconciled_as_self(monkeypatch, capsys, last_result) -> None:
    """r2-4: 同じ承認で、検査の導入後にキューの検査が照らす経路で入れ直してマージされたら、前の `self` の投入と組み合わせず、突き合わせない。"""
    from ndf.core import merge_approval

    hub, bound, _ = _self_hub(monkeypatch)
    _pre_config(hub, "c2")
    _entry_record(hub, bound, _enqueue_record(hub, bound))
    again = _record(hub, merge_approval.render_enqueue(int(bound[5]), 2, "requeue", "", "merge"))
    _record(hub, merge_approval.render_entry(int(bound[5]), int(bound[3]), "c1", MERGED_AT_OLD, again))
    hub.land_queue(7)
    found = _run_cli(_cmd(bound), capsys, last_result)
    assert found["kind"] == "ok" and "outputs" not in found


def test_5099_a_rejection_written_beside_the_approval_after_the_enqueue_is_a_revocation(monkeypatch) -> None:
    """r2-6: 投入の時点で有効だった承認に、同じ前の回答で並んで却下が書かれ（回答の連なりは却下を採り、承認を外す）、その後にマージされたら `yes`。"""
    from ndf.core import merge_approval, release_approval
    from ndf.core.approval_words import REJECTED
    from ndf.domains.release import approval_decide, trail

    from .test_ci_cli_target import _material

    hub, bound, _ = _setup(monkeypatch)
    anchor = _record(hub, merge_approval.render_enqueue(int(bound[5]), 1, "first", "self", "merge"))
    hub.now += 10
    answering = release_approval.Answering(int(bound[3]), 0)
    body = approval_decide.render_trail(REJECTED, merge_hub.HEAD, "user", trail.material_digest(_material()), answering)
    _record(hub, body)
    w = _waiting(hub, bound)
    assert ci_queue.revoked_before(w, merge_hub.iso(hub.now + 5), None, anchor) == "yes"


def test_5099_an_unbound_merge_with_unreadable_comments_keeps_the_unbound_fact(monkeypatch) -> None:
    """r2-7: 結び付けを書けずにマージされたと確かめた経路は、コメントを読めなくても `entry_unbound` と承認の `unknown` を残す。"""
    hub, bound, _ = _setup(monkeypatch, queued=True)
    hub.land_queue(7)

    def unreadable(_number: int) -> list:
        raise GitHubError("コメントを読めない（偽の失敗）")

    hub.comments = unreadable  # type: ignore[method-assign]
    found = ci_queue.merged_result(_waiting(hub, bound), merge_hub.iso(hub.now), "マージされた", known=ci_queue.Known(unbound=True))
    assert found["outputs"] == {"queue_check": "self", "entry_unbound": True, "config_drift": "unknown", "approval_revoked": "unknown"}


def test_5099_an_unrecorded_method_reads_only_the_tip_of_the_history(monkeypatch) -> None:
    """r2-8: 方式の記録が空なら、マージのコミットの親と PR のコミット数だけで決まるので、履歴を 1 件だけ読む。"""
    hub, bound, _ = _setup(monkeypatch)
    hub.land_queue(7)
    _pre_config(hub, "c1")
    asked: list[int] = []
    history = hub._commit_history

    def counted(variables: dict) -> dict:
        asked.append(variables["first"])
        return history(variables)

    monkeypatch.setattr(hub, "_commit_history", counted)
    assert ci_queue.config_drift(_waiting(hub, bound), 7, "") == "ok"
    assert asked == [1]


def test_5099_a_merge_found_while_taking_out_reuses_the_merge_commit(monkeypatch) -> None:
    """r2-9: 外す途中でマージを確かめた経路は、読み直した PR の状態のマージのコミットを使い、マージのコミットのために PR を読み直さない。"""
    from ndf.core import merge_approval

    hub, bound, _ = _setup(monkeypatch, queued=True)
    _pre_config(hub, "c1")
    sent = _record(hub, merge_approval.render_enqueue(int(bound[5]), 1, "first", "self", "squash"))
    _record(hub, merge_approval.render_entry(int(bound[5]), int(bound[3]), "c1", hub.entries[7], sent))
    hub.land_queue(7)
    hub.calls.clear()
    found = ci_queue.released_stop(_waiting(hub, bound), "承認が有効でなくなった", ci_queue.expiry_of(github_merge.DEQUEUE_MERGED))
    assert found["status"] == "ok" and found["items"][0]["merge_sha"] == merge_hub.MERGE_SHA
    assert "pulls" not in hub.calls


# --- マージ後の突き合わせの 3 回目の指摘への対応（#5099 の Task 7 の r3） ---------------------------------------------------------


def test_5099_an_entry_removed_by_github_before_another_merge_is_unknown_on_both_entries(monkeypatch, capsys, last_result) -> None:
    """r3-1・r4-1・r4-2: 結び付けた項目を GitHub が外し（NDF の外した記録は無い）、画面から入れ直した項目がマージされたら、初回（キューを
    出たのを見届けた）も打ち直しも、PR の除外の出来事で前の項目がマージされていないと分かるので、前の結び付けで照らさず同じ `unknown`。"""
    hub, bound, _ = _self_hub(monkeypatch)
    _pre_config(hub, "c1")
    _entry_record(hub, bound, _enqueue_record(hub, bound))
    hub.put_in_queue(7)  # 結び付けた項目（追加時刻 MERGED_AT_OLD）
    hub.now += 10
    hub.leave_queue(7)  # GitHub が外した
    hub.now += 10
    hub.put_in_queue(7)  # 利用者が画面から入れ直した
    hub.now += 10
    hub.land_queue(7)
    first = ci_queue.merged_result(_waiting(hub, bound), merge_hub.iso(hub.now), "マージされた", known=ci_queue.Known(merge_hub.MERGE_SHA))
    again = _run_cli(_cmd(bound), capsys, last_result)
    expected = {"queue_check": "self", "config_drift": "unknown", "approval_revoked": "unknown"}
    assert first["outputs"] == again["outputs"] == expected


def test_5099_an_enqueue_record_without_a_binding_is_unknown_whatever_its_route(monkeypatch, capsys, last_result) -> None:
    """r3-2: 最新の追加の記録に結び付けが無ければ、その記録の経路が `self` でなくても突き合わせを省かず、設定と承認を `unknown` にする。"""
    from ndf.core import merge_approval

    hub, bound, _ = _self_hub(monkeypatch)
    _pre_config(hub, "c1")
    _entry_record(hub, bound, _enqueue_record(hub, bound))
    _record(hub, merge_approval.render_enqueue(int(bound[5]), 2, "requeue", "", "merge"))  # 投入の要求が失敗した、検査付きの経路の記録
    hub.land_queue(7)
    found = _run_cli(_cmd(bound), capsys, last_result)
    assert found["outputs"] == {"queue_check": "self", "entry_unbound": True, "config_drift": "unknown", "approval_revoked": "unknown"}


def test_5099_a_binding_is_paired_with_the_enqueue_record_it_names(monkeypatch, capsys, last_result) -> None:
    """r3-2・r4-3: 結び付けの前に別の実行が追加の記録を書いても、結び付けが指す追加の記録と組む（コメントの順で後の記録と組まない）。"""
    from ndf.core import merge_approval

    hub, bound, _ = _self_hub(monkeypatch)
    _pre_config(hub, "c2")
    sent = _enqueue_record(hub, bound)
    _record(hub, merge_approval.render_enqueue(int(bound[5]), 2, "requeue", "", "merge"))  # 別の実行の、検査付きの経路の記録
    _entry_record(hub, bound, sent)  # 順番 1 の投入の結び付け
    hub.land_queue(7)
    found = _run_cli(_cmd(bound), capsys, last_result)
    assert found["outputs"] == {"queue_check": "self", "config_drift": "drift"}


def test_5099_a_rejection_before_the_enqueue_record_is_still_a_revocation(monkeypatch) -> None:
    """r3-5: 投入の直前の確かめの後、追加の記録を書く前に却下が入っても、承認を書いた時点で有効だったので、マージより前の取り消しは `yes`。"""
    from ndf.core import merge_approval

    hub, bound, section = _setup(monkeypatch)
    hub.now += 10
    _revoke(hub, section, bound)
    anchor = _record(hub, merge_approval.render_enqueue(int(bound[5]), 1, "first", "self", "merge"))
    w = _waiting(hub, bound)
    assert ci_queue.revoked_before(w, merge_hub.iso(hub.now + 5), None, anchor) == "yes"


def test_5099_a_release_without_the_entry_time_does_not_offer_a_rerun(monkeypatch) -> None:
    """r3-6: 外す項目の追加時刻を読めずに外さなかった停止は、`--queued-at` の無い同じコマンドを `next` に載せない（打ち直しが新しく投入し得る）。"""
    hub, bound, _ = _setup(monkeypatch, queued=True)
    found = ci_queue.released_stop(_waiting(hub, bound), "承認が有効でなくなった", ci_queue.expiry_of(github_merge.DEQUEUE_FAILED))
    assert found["status"] == "stopped" and found["cause"]["kind"] == "transient"
    assert "next" not in found and found["outputs"]["dequeue"] == "failed"
    assert "キューの画面" in found["cause"]["detail"]


def test_5099_a_merge_found_by_the_expiry_reuses_its_merge_time_and_commit(monkeypatch) -> None:
    """r3-7: 外す前の読み直しでマージ済みと分かったら、読んだマージの時刻とコミットを突き合わせへ渡し、PR を読み直さない。"""
    import argparse

    from ndf.core import release_config

    hub, bound, _ = _setup(monkeypatch, queued=True)
    _pre_config(hub, "c1")
    hub.land_queue(7)
    found = ci_plan.expire_now(argparse.Namespace(approval=int(bound[5]), queued_at=None), hub, hub.pulls_of[7], "承認が有効でなくなった")
    assert found.dequeue == github_merge.DEQUEUE_MERGED and found.merge_sha == merge_hub.MERGE_SHA and found.merged_at == hub.merged_at[7]

    def unexpected(*_a: object, **_k: object) -> object:
        raise AssertionError("マージの時刻とコミットを読み直した")

    monkeypatch.setattr(release_config, "read_pair_of", unexpected)
    stopped = ci_queue.released_stop(_waiting(hub, bound), "承認が有効でなくなった", found)
    assert stopped["status"] == "ok" and stopped["items"][0]["merge_sha"] == merge_hub.MERGE_SHA


def test_5099_an_unreadable_account_is_reported_as_not_reconciled(monkeypatch) -> None:
    """r3-8: 実行アカウントの ID が 0（読めない）なら、記録を数えられないので、突き合わせできなかったことを載せた `ok` を返す。"""
    hub, bound, _ = _self_hub(monkeypatch)
    _entry_record(hub, bound, _enqueue_record(hub, bound))
    hub.land_queue(7)
    hub.account_id = 0
    found = ci_plan.reconcile_merged(_args(bound), hub, hub.pulls_of[7])
    assert found is not None and found["outputs"] == {"config_drift": "unknown", "approval_revoked": "unknown"}


# --- マージ後の突き合わせの 4 回目の指摘への対応（#5099 の Task 7 の r4） ---------------------------------------------------------


def test_5099_a_binding_whose_sending_record_was_edited_is_unknown(monkeypatch, capsys, last_result) -> None:
    """r4-3: 結び付けが指す（投入を送った）追加の記録が編集されて数えられなくなったら、同じ順番の、投入を送っていない別の記録と組まず `unknown`。"""
    from ndf.core import merge_approval

    hub, bound, _ = _self_hub(monkeypatch)
    _pre_config(hub, "c1")
    sent = _enqueue_record(hub, bound)
    _record(hub, merge_approval.render_enqueue(int(bound[5]), 1, "first", "self", "merge"))  # 同じ順番で競って送らなかった記録
    _entry_record(hub, bound, sent)
    hub.comments_of[7] = [c._replace(edited=True) if c.comment_id == sent else c for c in hub.comments_of[7]]
    hub.land_queue(7)
    found = _run_cli(_cmd(bound), capsys, last_result)
    assert found["outputs"] == {"queue_check": "self", "config_drift": "unknown", "approval_revoked": "unknown"}


def test_5099_a_stale_command_that_cannot_identify_the_entry_does_not_offer_a_rerun(monkeypatch, capsys, last_result) -> None:
    """r4-4: エントリポイントの照らし合わせ（`bound_check`）で失効を見つけても、今の項目の追加時刻を読めず外せなければ、`--queued-at` の無い同じ
    コマンドを `next` に載せず（打ち直しが新しく投入し得る）、キューの画面での確かめを案内する。"""
    from .test_ci_cli_target import _bind_entry

    section = _section()
    hub = _bound_hub(monkeypatch, section, queued=True)
    old = _bound(hub, section)
    _bind_entry(hub, old)
    _bound(hub, section, reask=True)
    hub.entries.pop(7)  # 項目の追加時刻を読めない
    found = _run_cli(_merge_cmd(*old), capsys, last_result)
    assert found["kind"] == "transient" and found["outputs"]["dequeue"] == "failed" and "next" not in found
    assert "キューの画面" in found["cause"]["detail"] and hub.pulls_of[7].queued and hub.dequeued == []


# --- 通常のマージの後の突き合わせの部品（#4990 の Task 5。受け入れ条件 7） -------------------------------------------------------


def _plain(monkeypatch: pytest.MonkeyPatch, method: str = "squash") -> tuple[merge_hub.MergeHub, object, object, list[str], dict]:
    """マージ済みの PR と、突き合わせに使う待ちの値 `w`（承認した値の `BoundNow`）と記録の突き合わせの値。設定は承認時（c1）のまま。"""
    hub, bound, section = _setup(monkeypatch)
    w = _waiting(hub, bound)
    binding = ci_queue_merged.PlainBinding(int(bound[5]), int(bound[3]), "c1", method, "main", merge_hub.HEAD)
    hub.now += 100
    hub.land_queue(7)
    if method == "merge":
        hub.parents_of = {merge_hub.MERGE_SHA: [PRE, merge_hub.HEAD]}
    _pre_config(hub, "c1")
    hub.calls.clear()
    return hub, w, binding, bound, section


def _basis(hub: merge_hub.MergeHub, method: str = "squash") -> github_queue.MergedBasis:
    return github_queue.merged_basis(hub, 7, merge_hub.MERGE_SHA, method)


def _found(hub: merge_hub.MergeHub, w: object, binding: object, strict: bool = True) -> object:
    """マージの後の読み取りと突き合わせ（呼び手と同じく、履歴・コメントの順に読む）。"""
    basis = _basis(hub, binding.method)
    return ci_queue_merged.plain_warnings(w, basis, binding, strict, hub.comments(7), 0)


@pytest.mark.parametrize("method", ["merge", "squash", "rebase"])
def test_4990_the_merged_basis_reads_the_target_the_time_and_the_commit_before_in_one_request(monkeypatch, method) -> None:
    """適用前のコミットと、PR のマージ先・マージの時刻を、1 回の照会で返す。"""
    hub, *_ = _plain(monkeypatch, method)
    assert _basis(hub, method) == github_queue.MergedBasis(PRE, "main", hub.merged_at[7])
    assert hub.calls.count("commit_history") == 1 and "pulls" not in hub.calls


def _long_rebase(hub: merge_hub.MergeHub, count: int = 101) -> None:
    """`count` 個のコミットの rebase（履歴の 1 ページ 100 件を超える）。"""
    chain = [merge_hub.MERGE_SHA, *(f"{i:040x}" for i in range(1, count))]
    hub.commit_count = count
    hub.parents_of = {sha: [after] for sha, after in zip(chain, [*chain[1:], PRE])}


def test_4990_a_rebase_longer_than_a_page_follows_the_history(monkeypatch) -> None:
    """100 件を超える rebase は続きのページを読み、適用前の設定を拾う。最新化済みなら `stale_base` を載せない。"""
    hub, w, binding, *_ = _plain(monkeypatch, "rebase")
    _long_rebase(hub)
    _pre_config(hub, "c2")
    found = _found(hub, w, binding)
    assert found.outputs == {"config_drift": "drift"}
    assert hub.calls.count("commit_history") == 2


def test_4990_a_continuation_that_cannot_be_read_keeps_the_target_and_the_time(monkeypatch) -> None:
    """続きのページを読めなくても、最初のページで読んだマージ先と時刻は残し、適用前のコミットだけを None にする。"""
    hub, *_ = _plain(monkeypatch, "rebase")
    _long_rebase(hub)
    history = hub._commit_history

    def first_page_only(variables: dict) -> dict:
        if variables.get("after"):
            raise GitHubError("続きを読めない（偽の失敗）")
        return history(variables)

    monkeypatch.setattr(hub, "_commit_history", first_page_only)
    assert _basis(hub, "rebase") == github_queue.MergedBasis(None, "main", hub.merged_at[7])


def test_4990_a_history_that_does_not_fit_the_method_keeps_the_target_and_the_time(monkeypatch) -> None:
    """履歴が方式と合わない（rebase なのに線形でない・merge なのに親が 1 つ）ときは、適用前のコミットだけを None にする。"""
    hub, *_ = _plain(monkeypatch)
    expected = github_queue.MergedBasis(None, "main", hub.merged_at[7])
    assert _basis(hub, "merge") == expected
    hub.commit_count = 2
    hub.parents_of = {merge_hub.MERGE_SHA: ["e" * 40], "e" * 40: ["f" * 40, PRE]}
    assert _basis(hub, "rebase") == expected


def test_4990_an_unreadable_history_gives_no_basis(monkeypatch) -> None:
    """照会そのものを読めない・マージのコミットが無いときは、どの値も None。"""
    hub, *_ = _plain(monkeypatch)
    nothing = github_queue.MergedBasis(None, None, None)
    hub.parents_of = {}
    assert _basis(hub) == nothing
    assert github_queue.merged_basis(hub, 7, "", "squash") == nothing


def test_4990_the_config_just_before_the_merge_is_compared_with_the_approved_version(monkeypatch) -> None:
    """適用前のコミットの設定の oid が承認した値なら `ok`、違えば `drift`、決められなければ `unknown`。"""
    hub, *_ = _plain(monkeypatch)
    assert ci_queue_merged.config_drift_at(hub, "main", PRE, "c1") == "ok"
    assert ci_queue_merged.config_drift_at(hub, "main", PRE, "c2") == "drift"
    assert ci_queue_merged.config_drift_at(hub, "main", PRE, None) == "unknown"
    assert ci_queue_merged.config_drift_at(hub, "main", None, "c1") == "unknown"

    def unreadable(*_a: object, **_k: object) -> object:
        raise GitHubError("設定を読めない（偽の失敗）")

    hub.branch_file_with = unreadable  # type: ignore[method-assign]
    assert ci_queue_merged.config_drift_at(hub, "main", PRE, "c1") == "unknown"


def test_4990_the_base_is_stale_when_the_head_does_not_contain_the_commit_before_the_merge(monkeypatch) -> None:
    """適用前のコミットを head が含むかを比較の GET 1 回で照らす（含めば `ok`、含まなければ `true`、読めなければ `unknown`）。"""
    hub, *_ = _plain(monkeypatch)
    asked: list[tuple[str, str]] = []

    def compare(base: str, head: str) -> tuple[bool, str]:
        asked.append((base, head))
        return hub.contains, hub.tip

    monkeypatch.setattr(hub, "compare_tip", compare)
    assert ci_queue_merged.stale_base_of(hub, PRE, merge_hub.HEAD) == "ok"
    hub.contains = False
    assert ci_queue_merged.stale_base_of(hub, PRE, merge_hub.HEAD) == "true"
    assert asked == [(PRE, merge_hub.HEAD)] * 2
    hub.tip = ""  # 比べたコミットを応答から読めない
    assert ci_queue_merged.stale_base_of(hub, PRE, merge_hub.HEAD) == "unknown"
    assert ci_queue_merged.stale_base_of(hub, None, merge_hub.HEAD) == "unknown"

    def unreadable(_base: str, _head: str) -> object:
        raise GitHubError("比較を読めない（偽の失敗）")

    monkeypatch.setattr(hub, "compare_tip", unreadable)
    assert ci_queue_merged.stale_base_of(hub, PRE, merge_hub.HEAD) == "unknown"


@pytest.mark.parametrize("method", ["merge", "squash", "rebase"])
def test_4990_a_merge_as_approved_carries_no_difference(monkeypatch, method) -> None:
    """違いが無ければ、どのキーも載せない。読んだ一覧で判定した取り消しの値（無い）は、使い回すために持つ。適用前のコミットを求める
    履歴は 1 回だけ読む。"""
    hub, w, binding, *_ = _plain(monkeypatch, method)
    found = _found(hub, w, binding)
    assert found == ci_queue_merged.PlainFound({}, [], (), ci_queue_merged.Revocation(ci_queue_merged.NO, ()))
    assert hub.calls.count("commit_history") == 1 and hub.calls.count("compare_tip") == 1


def _retargeted(hub: merge_hub.MergeHub, section: dict, bound: list[str]) -> None:
    hub.pulls_of[7] = hub.pulls_of[7]._replace(base_ref="develop")


def _config_changed(hub: merge_hub.MergeHub, section: dict, bound: list[str]) -> None:
    _pre_config(hub, "c2")


def _rejected_before_the_merge(hub: merge_hub.MergeHub, section: dict, bound: list[str]) -> int:
    """マージの時刻の前に却下を書く（却下はマージ済みの PR へ書けないので、書く間だけ未マージに戻す）。"""
    merged = hub.pulls_of[7]
    hub.pulls_of[7] = merged._replace(merged=False, state="open")
    hub.now -= 10
    rejected = _revoke(hub, section, bound)
    hub.now += 10
    hub.pulls_of[7] = merged
    return rejected


def _production_moved(hub: merge_hub.MergeHub, section: dict, bound: list[str]) -> None:
    hub.contains = False


@pytest.mark.parametrize(
    ("happens", "expected"),
    [
        (_retargeted, {"base_drift": "drift"}),
        (_config_changed, {"config_drift": "drift"}),
        (_rejected_before_the_merge, {"approval_revoked": True}),
        (_production_moved, {"stale_base": True}),
    ],
    ids=["base", "config", "revoked", "stale"],
)
def test_4990_each_difference_after_the_merge_is_reported_alone(monkeypatch, happens, expected) -> None:
    """マージ先・直前の設定・承認・最新化の違いは、該当するキーだけを載せ、注意の文を 1 つ添える。"""
    hub, w, binding, bound, section = _plain(monkeypatch)
    happens(hub, section, bound)
    found = _found(hub, w, binding)
    assert found.outputs == expected and len(found.notes) == 1


def test_4990_the_rejection_used_for_the_revocation_is_named(monkeypatch) -> None:
    """取り消しと判定したときだけ、判定に使った却下のコメントの ID を返す。マージより後の却下は取り消しにしない。"""
    hub, w, binding, bound, section = _plain(monkeypatch)
    assert ci_queue_merged.revocation(w, hub.merged_at[7], hub.comments(7), 0).rejected_by == ()
    rejected = _rejected_before_the_merge(hub, section, bound)
    assert _found(hub, w, binding).revoked_by == (rejected,)
    earlier = merge_hub.iso(hub.now - 50)
    assert ci_queue_merged.revocation(w, earlier, hub.comments(7), 0).rejected_by == ()
    assert ci_queue_merged.revocation(w, None, hub.comments(7), 0).rejected_by == ()  # 時刻を読めなければ取り消しと言わない


def test_4990_a_direct_merge_does_not_check_the_up_to_date(monkeypatch) -> None:
    """`strict` でなければ、比較を読まず `stale_base` を載せない。"""
    hub, w, binding, *_ = _plain(monkeypatch)
    hub.contains = False
    assert _found(hub, w, binding, strict=False).outputs == {}
    assert "compare_tip" not in hub.calls


def test_4990_what_cannot_be_read_after_the_merge_is_unknown(monkeypatch) -> None:
    """どれも読めなければ 4 つとも `unknown`。コメントの一覧が無ければ読み直さず、承認を `unknown` にする。"""
    hub, w, binding, *_ = _plain(monkeypatch)
    nothing = github_queue.MergedBasis(None, None, None)
    found = ci_queue_merged.plain_warnings(w, nothing, binding, True, None, 0)
    assert found.outputs == dict.fromkeys(["base_drift", "config_drift", "approval_revoked", "stale_base"], "unknown")
    assert len(found.notes) == 4 and found.revoked_by == () and "comments" not in hub.calls


def test_4990_a_difference_keeps_the_result_ok(monkeypatch) -> None:
    """違いがあっても `ok` のまま、値を `outputs` に、注意の文と添え書きを `summary` の末尾に置く。"""
    found = ci_queue_merged.PlainFound({"config_drift": "drift"}, ["マージ直前の設定が承認時と違う"], ())
    got = ci_queue_merged.plain_result(7, merge_hub.MERGE_SHA, found, "merged", "添え書き")
    assert got["status"] == "ok" and got["metrics"] == {"merge": "merged"}
    assert got["items"] == [{"kind": "pr", "number": 7, "merge_sha": merge_hub.MERGE_SHA}]
    assert got["outputs"] == {"config_drift": "drift"}
    assert got["summary"].endswith("（マージ直前の設定が承認時と違う）。添え書き")


def test_4990_a_result_without_a_difference_has_no_outputs() -> None:
    """違いが無ければ `outputs` を置かない。もう一度実行すると `already` と返す。"""
    nothing = ci_queue_merged.PlainFound({}, [], ())
    got = ci_queue_merged.plain_result(7, merge_hub.MERGE_SHA, nothing, "already")
    assert got["status"] == "ok" and got["metrics"] == {"merge": "already"} and "outputs" not in got
    assert got["summary"] == "#7 は既にマージ済み"
