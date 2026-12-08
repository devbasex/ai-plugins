"""提示に結び付いたマージの merge queue の待ちと、却下でキューから外す（#4795 の Task 9。条件 5・7）。照らせない構成の経路（#5099）も含む。"""

from __future__ import annotations

from collections.abc import Callable

import pytest

import merge_hub

from .test_ci_cli_target import (
    FLOW_SHA,
    QUEUE_RULES,
    _bound,
    _bound_hub,
    _marks,
    _merge_cmd,
    _queued_and_bound,
    _run,
    _section,
    _template,
    trail_publisher,
)


def test_4795_a_bound_queue_merge_waits_until_the_queue_merges(monkeypatch, capsys, last_result) -> None:
    """条件 5: キューへ追加した後も終わらず、キューがマージした時点で `OK`。追加の記録と結び付けを 1 件ずつ書き、追加は 1 回。"""
    from ndf.core import merge_approval

    section = _section()
    hub = _bound_hub(monkeypatch, section)
    assert _run(_merge_cmd(*_bound(hub, section)), capsys, last_result)["kind"] == "ok"
    assert hub.merged == [7] and hub.enqueued == [7]
    assert len(_marks(hub, merge_approval.ENQUEUE_MARK)) == 1 and len(_marks(hub, merge_approval.ENTRY_MARK)) == 1
    assert "順番: 1" in _marks(hub, merge_approval.ENQUEUE_MARK)[0]


def test_4795_a_config_change_while_queued_dequeues_and_is_stale(monkeypatch, capsys, last_result) -> None:
    """キューへ追加した後の設定の変更: 待ちの次の読み取りで PR をキューから外し、`approval_stale` と `outputs.dequeue: removed`。"""
    section = _section()
    hub = _bound_hub(monkeypatch, section)
    bound = _bound(hub, section)
    hub.on_sleep = lambda h: h.files.update({"main": (merge_hub.project_text(section), "c2")})
    found = _run(_merge_cmd(*bound), capsys, last_result)
    assert found["kind"] == "approval_stale"
    assert found["outputs"]["dequeue"] == "removed" and hub.merged == [] and not hub.pulls_of[7].queued


def test_4795_the_queue_deadline_dequeues_and_returns_a_requeue_once(monkeypatch, capsys, last_result) -> None:
    """期限: 追加時刻から数える通算の期限に当たると、自分の項目を外し、1 回目だけ `--requeue` を返す。入れ直した後の期限では
    返さず、その後の打ち直しは `--requeue` の有無によらず追加しない（追加の要求は通算 2 回）。"""
    section = _section()
    hub = _bound_hub(monkeypatch, section, on_sleep=None)
    cmd = [*_merge_cmd(*_bound(hub, section)), "--budget", "60"]
    found = _run(cmd, capsys, last_result)
    assert found["kind"] == "ci_pending"
    assert found["outputs"]["dequeue"] == "removed" and "--requeue" in found["next"]["argv"]
    assert found["next"]["argv"][:3] == ["ndf", "ci", "merge"]
    found = _run(found["next"]["argv"][2:], capsys, last_result)
    assert found["kind"] == "ci_pending"
    assert hub.enqueued == [7, 7] and "next" not in found and "上限" in found["cause"]["detail"]
    for again in (cmd, [*cmd, "--requeue"]):
        found = _run(again, capsys, last_result)
        assert found["kind"] == "ci_pending" and "上限" in found["cause"]["detail"]
    assert hub.enqueued == [7, 7] and hub.merged == []


def test_4795_an_expired_entry_left_in_the_queue_stops_at_once(monkeypatch, capsys, last_result) -> None:
    """外す要求が失敗して期限切れの項目がキューに残ると、打ち直しても待ちへ戻らず直ちに止まる（期限を数え直さない）。"""
    section = _section()
    hub = _bound_hub(monkeypatch, section, on_sleep=None, dequeue_fails=True)
    cmd = [*_merge_cmd(*_bound(hub, section)), "--budget", "60"]
    found = _run(cmd, capsys, last_result)
    assert found["kind"] == "ci_pending"
    assert found["outputs"]["dequeue"] == "failed" and "next" not in found and hub.pulls_of[7].queued
    slept = hub.now
    assert _run(cmd, capsys, last_result)["kind"] == "ci_pending"
    assert hub.now == slept and hub.enqueued == [7]


def test_4795_a_requeue_waits_for_actions_to_recover(monkeypatch, capsys, last_result) -> None:
    """再投入は GitHub Actions の稼働状況が `operational` に戻るまで追加しない。"""
    section = _section()
    hub = _bound_hub(monkeypatch, section, on_sleep=None)
    cmd = [*_merge_cmd(*_bound(hub, section)), "--budget", "60"]
    assert _run(cmd, capsys, last_result)["kind"] == "ci_pending"
    capsys.readouterr()
    hub.statuses = ["major_outage", "major_outage", "operational"]
    hub.on_sleep = lambda h: h.land_queue(7) if h.pulls_of[7].queued else None
    assert _run([*cmd, "--requeue"], capsys, last_result)["kind"] == "ok"
    assert hub.calls.count("actions_status") == 3 and hub.enqueued == [7, 7] and hub.merged == [7]


def test_4795_two_commands_on_the_last_slot_send_one_enqueue(monkeypatch, capsys, last_result) -> None:
    """追加の 1 回ごとの確定: 同じ承認の 2 つのコマンドが同じ順番の記録を書くと、コメントの ID の小さい側だけが追加を送り、
    もう片方は送らずに現れた項目へ結び付けを書いて待つ。"""
    from ndf.core import merge_approval

    section = _section()
    hub = _bound_hub(monkeypatch, section, on_sleep=None)
    bound = _bound(hub, section)
    approval = int(bound[-1])

    def other_first(h: merge_hub.MergeHub, body: str) -> None:
        if merge_approval.ENQUEUE_MARK in body and not _marks(h, merge_approval.ENQUEUE_MARK):
            h.before_post = None
            trail_publisher(h).comment(7, merge_approval.render_enqueue(approval, 1))

    def other_enqueues(h: merge_hub.MergeHub) -> None:
        # もう片方のコマンドの追加（このコマンドの要求に数えないよう、`put_in_queue` を通さずにキューへ入れる）
        if not h.pulls_of[7].queued and not h.merged:
            h.pulls_of[7] = h.pulls_of[7]._replace(queued=True)
            h.entries[7] = merge_hub.iso(h.now)
        elif h.pulls_of[7].queued and len(_marks(h, merge_approval.ENTRY_MARK)) >= 1:
            h.land_queue(7)

    hub.before_post, hub.on_sleep = other_first, other_enqueues
    assert _run(_merge_cmd(*bound), capsys, last_result)["kind"] == "ok"
    # このコマンドは追加の要求を送らず、もう片方の追加の項目へ結び付けを書いて待った
    assert hub.enqueued == [] and hub.merged == [7] and len(_marks(hub, merge_approval.ENTRY_MARK)) == 1


@pytest.mark.parametrize(
    ("change", "missing"),
    [
        (lambda r: r[0]["parameters"].update(grouping_strategy="HEADGREEN"), "ALLGREEN"),
        (lambda r: r[1]["parameters"].update(required_status_checks=[]), "ndf-release-config"),
        (
            lambda r: r[1]["parameters"].update(required_status_checks=[{"context": "ndf-release-config", "integration_id": 1}]),
            "GitHub Actions",
        ),
        (lambda r: r[2]["parameters"]["workflows"][0].pop("sha"), "SHA を固定"),
        (lambda r: r.pop(2), "SHA を固定"),
    ],
)
def test_5099_a_queue_that_cannot_check_the_approval_is_enqueued_on_the_self_route(
    monkeypatch, capsys, last_result, change, missing
) -> None:
    """照らせない構成（#4795 では `refused`）: グループの方式・必須のチェックの発行元・定義の固定のどれかが欠けても、`ndf ci merge` は
    止めずに NDF だけで照らす経路で入れ、キューがマージするまで待つ。`outputs.queue_check` は `self`。"""
    import copy

    section = _section()
    hub = _bound_hub(monkeypatch, section)
    bound = _bound(hub, section)
    rules = copy.deepcopy(QUEUE_RULES)
    change(rules)
    hub.rules_of = {"main": rules}
    found = _run(_merge_cmd(*bound), capsys, last_result)
    assert found["kind"] == "ok" and found["outputs"]["queue_check"] == "self", missing
    assert hub.enqueued == [7] and hub.merged == [7]


def test_5099_a_complete_configuration_does_not_read_the_earlier_entries(monkeypatch, capsys, last_result) -> None:
    """照らせる構成がそろうとき、キューの検査が照らすので、前に並ぶ項目の確認（キューの項目と変更ファイルの読み取り）を足さない（退行しない）。"""
    section = _section()
    hub = _bound_hub(monkeypatch, section)
    hub.ahead, hub.changes = [(8, "b" * 40)], {8: [".ndf/project.json"]}
    assert _run(_merge_cmd(*_bound(hub, section)), capsys, last_result)["kind"] == "ok"
    assert hub.enqueued == [7] and "queue_items" not in hub.calls and "pull_files" not in hub.calls


def test_5099_approved_config_alone_is_refused_without_reading_the_rules(monkeypatch, capsys, last_result) -> None:
    """`--approved-config` だけで `--presentation` と `--approval` が無い呼び出しは、承認に結び付けられないので、アサーション違反で異常終了せず
    `refused` で止まる。停止理由に足りない引数を書く（届け先が手動だけなので承認の判定は通り、方式の確かめまで進む）。"""
    section = _section(deliveries="manual")
    hub = _bound_hub(monkeypatch, section)
    found = _run(_merge_cmd("--approved-config", "c1"), capsys, last_result)
    assert found["kind"] == "refused" and "--presentation" in found["cause"]["detail"] and "--approval" in found["cause"]["detail"]
    assert hub.enqueued == [] and hub.merged == [] and "branch_rules" not in hub.calls and "method_rules" not in hub.calls


def test_5099_a_pinned_definition_that_does_not_run_the_check_takes_the_self_route(monkeypatch, capsys, last_result) -> None:
    """規則の SHA の定義が、`merge_group` のときに `ndf ci queue-check` を打たなければ、キューの検査は照らせないので NDF だけで照らす経路に入る。"""
    section = _section()
    hub = _bound_hub(monkeypatch, section)
    bound = _bound(hub, section)
    hub.workflow_files = {FLOW_SHA: _template().replace("ndf ci queue-check", "true")}
    found = _run(_merge_cmd(*bound), capsys, last_result)
    assert found["kind"] == "ok" and found["outputs"]["queue_check"] == "self" and hub.enqueued == [7]


def test_4795_an_old_command_leaves_an_entry_bound_to_the_current_approval(monkeypatch, capsys, last_result) -> None:
    """古いコマンドで止まるとき、今の有効な承認 B に結び付いたキューの項目は外さず `superseded`。"""
    from ndf.core import merge_approval

    section = _section()
    hub = _bound_hub(monkeypatch, section, queued=True)
    old = _bound(hub, section)
    new = _bound(hub, section, reask=True)
    trail_publisher(hub).comment(7, merge_approval.render_entry(int(new[-1]), int(new[3]), "c1", hub.entries[7]))
    found = _run(_merge_cmd(*old), capsys, last_result)
    assert found["kind"] == "approval_stale" and found["outputs"]["dequeue"] == "superseded"
    assert hub.pulls_of[7].queued and hub.dequeued == []


def test_5099_an_old_command_leaves_an_entry_the_user_added_from_github(monkeypatch, capsys, last_result) -> None:
    """古いコマンドで止まるとき、追加時刻を読めても NDF の結び付けの記録が無い項目（利用者が GitHub から入れた項目かもしれない）は外さず、
    承認の取り直しでなく `transient` で、PR がキューに残ってマージされ得ることと確かめ方を返す。
    却下の回答は回答の側が PR を外すので、別の承認で出し直して古いコマンドを失効させる。"""
    section = _section()
    hub = _bound_hub(monkeypatch, section, queued=True)
    old = _bound(hub, section)
    _bound(hub, section, reask=True)
    found = _run(_merge_cmd(*old), capsys, last_result)
    assert found["kind"] == "transient" and found["outputs"]["dequeue"] == "origin_unknown"
    assert "マージされ得る" in found["cause"]["detail"] and "キューの画面" in found["cause"]["detail"]
    assert hub.pulls_of[7].queued and hub.dequeued == []


def test_4795_a_rejection_while_the_queue_waits_takes_the_pull_out(monkeypatch, capsys, last_result) -> None:
    """キューに入った後の却下: `answer` の却下が PR をキューから外し、待っている `ndf ci merge` は未マージのまま止まる。"""
    section = _section()
    hub = _bound_hub(monkeypatch, section, on_sleep=None)
    bound = _bound(hub, section)
    rejected: list[object] = []

    def reject(h: merge_hub.MergeHub) -> None:
        if not rejected:
            rejected.append(_bound(h, section, "rejected", reask=True))

    hub.on_sleep = reject
    assert _run(_merge_cmd(*bound), capsys, last_result)["kind"] == "refused"
    assert hub.merged == [] and not hub.pulls_of[7].queued and hub.dequeued == [7]


def test_4795_another_command_that_took_my_entry_out_lets_me_requeue_once(monkeypatch, capsys, last_result) -> None:
    """確かめた項目にだけ外す: 別の承認の後始末が自分の項目を外した結果の記録があれば、1 回だけ入れ直して待ちを続ける。"""
    from ndf.core import merge_approval

    section = _section()
    hub = _bound_hub(monkeypatch, section, on_sleep=None)
    bound = _bound(hub, section)

    def other_takes_out(h: merge_hub.MergeHub) -> None:
        if h.enqueued == [7] and h.pulls_of[7].queued:
            merge_approval.dequeue_recorded(h, 7, 12345, "別の承認の後始末", h.entries[7])  # type: ignore[arg-type]
        elif h.pulls_of[7].queued:
            h.land_queue(7)

    hub.on_sleep = other_takes_out
    assert _run(_merge_cmd(*bound), capsys, last_result)["kind"] == "ok"
    assert hub.enqueued == [7, 7] and hub.merged == [7]


def _take_out_in_two_steps(result_after: bool) -> Callable[[merge_hub.MergeHub], None]:
    """別の承認の後始末が、意図の記録を書いて自分の項目を外し、結果の記録は次の眠りの後で書く（`result_after` が偽なら書かない）。
    入れ直した後はキューがマージする。"""
    from ndf.core import merge_approval

    state: dict[str, object] = {}

    def step(h: merge_hub.MergeHub) -> None:
        if h.enqueued == [7] and h.pulls_of[7].queued:
            entry = h.entries[7]
            state["entry"] = entry
            state["intent"] = trail_publisher(h).comment(7, merge_approval.render_intent(entry, 12345, "別の承認の後始末")).comment_id
            h.leave_queue(7)
        elif "intent" in state and result_after and "result" not in state:
            state["result"] = True
            trail_publisher(h).comment(7, merge_approval.render_result(int(state["intent"]), "removed", str(state["entry"])))
        elif h.pulls_of[7].queued:
            h.land_queue(7)

    return step


def test_i002_a_result_recorded_while_waiting_after_leaving_is_read_again_and_requeues(monkeypatch, capsys, last_result) -> None:
    """キューを出たときに外す意図だけがあれば一度待ってコメントを読み直し、読み直した記録の結果（`removed`）で 1 回だけ入れ直す。"""
    section = _section()
    hub = _bound_hub(monkeypatch, section, on_sleep=None)
    bound = _bound(hub, section)
    hub.on_sleep = _take_out_in_two_steps(result_after=True)
    assert _run(_merge_cmd(*bound), capsys, last_result)["kind"] == "ok"
    assert hub.enqueued == [7, 7] and hub.merged == [7]


def test_i002_an_intent_without_a_result_after_reading_again_stops_without_requeueing(monkeypatch, capsys, last_result) -> None:
    """読み直しても外す意図に結果が無ければ入れ直さず、確かめられなかったことと打ち直しの案内を添えて `refused`。"""
    section = _section()
    hub = _bound_hub(monkeypatch, section, on_sleep=None)
    bound = _bound(hub, section)
    hub.on_sleep = _take_out_in_two_steps(result_after=False)
    found = _run(_merge_cmd(*bound), capsys, last_result)
    assert found["kind"] == "refused" and "確かめられなかった" in found["cause"]["detail"]
    assert "マージされずにマージキューから外れた" in found["cause"]["detail"]
    assert hub.enqueued == [7] and hub.merged == []


def test_i002_leaving_the_queue_without_any_record_stops_at_once(monkeypatch, capsys, last_result) -> None:
    """外した記録が 1 件も無くキューを出たら（キューの検査で外れた）、待たずに入れ直さず `refused`。確かめの案内は添えない。"""
    section = _section()
    hub = _bound_hub(monkeypatch, section, on_sleep=None)
    bound = _bound(hub, section)
    hub.on_sleep = lambda h: h.leave_queue(7)
    found = _run(_merge_cmd(*bound), capsys, last_result)
    assert found["kind"] == "refused" and "確かめられなかった" not in found["cause"]["detail"]
    assert hub.enqueued == [7] and hub.merged == []


def test_i002_an_entry_already_bound_to_the_approval_is_not_bound_again(monkeypatch, capsys, last_result) -> None:
    """キューに入った PR の項目が今の承認に結び付いていれば、結び付けを書き足さずに待ち、キューのマージで `OK`。"""
    from ndf.core import merge_approval

    hub, bound = _queued_and_bound(monkeypatch)
    assert _run(_merge_cmd(*bound), capsys, last_result)["kind"] == "ok"
    assert len(_marks(hub, merge_approval.ENTRY_MARK)) == 1 and hub.enqueued == [] and hub.merged == [7]


def test_i002_an_unbound_entry_in_the_queue_is_bound_once_and_awaited(monkeypatch, capsys, last_result) -> None:
    """キューに入った PR の項目に結び付けが無ければ 1 件だけ書き、追加の要求は送らずに待つ。"""
    from ndf.core import merge_approval

    section = _section()
    hub = _bound_hub(monkeypatch, section, queued=True)
    bound = _bound(hub, section)
    assert _run(_merge_cmd(*bound), capsys, last_result)["kind"] == "ok"
    entries = _marks(hub, merge_approval.ENTRY_MARK)
    assert len(entries) == 1 and hub.entries.get(7) is None and hub.enqueued == [] and hub.merged == [7]
