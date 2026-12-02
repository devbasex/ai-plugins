"""マージ後の突き合わせ（#5099 の Task 7）: マージ直前の設定のバージョンと、承認の取り消しを、マージの後に読んで警告で知らせる。

設定は PR を適用する前のコミットの値で見るので、対象の PR 自身が設定を変えても、後から設定が承認時の値に戻っても、結果が変わらない。
中断の後に `ndf ci merge --pr` を打ち直した（既にマージ済みの）ときも、投入時の記録で同じ結果になる。偽の GitHub と偽の時計だけを使う。
"""

from __future__ import annotations

import pytest

from ndf import ci_queue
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


def _revoke(hub: merge_hub.MergeHub, section: dict, bound: list[str]) -> None:
    """承認した提示への回答として、承認を却下へ変える（回答の連なりで有効な最新の回答になる）。"""
    from ndf.core.merge_approval import REJECTED
    from ndf.core.branch_strategy import Strategy
    from ndf.domains.release import trail

    from .test_ci_cli_target import _material

    shown = trail.Shown(merge_hub.HEAD, trail.material_digest(_material()), int(bound[3]), int(bound[5]))
    trail.answer(hub, 7, REJECTED, "user", shown, Strategy(section))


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
    trail_publisher(hub).comment(7, merge_approval.render_enqueue(int(bound[5]), 1, "first", "self", "merge"))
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
    assert "commit_parents" not in hub.calls


def test_5099_a_complete_configuration_does_not_reconcile_after_the_merge(monkeypatch, capsys, last_result) -> None:
    """キューの検査が照らせる構成（`checked` の経路）は、マージ後に突き合わせしない（受け入れ条件 7 の退行を防ぐ）。"""
    section = _section()
    hub = _bound_hub(monkeypatch, section)
    found = _run_cli(_merge_cmd(*_bound(hub, section)), capsys, last_result)
    assert found["kind"] == "ok" and "outputs" not in found
    assert "commit_parents" not in hub.calls and "pull_commit_count" not in hub.calls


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
