"""マージ済みの PR へ同じ `ndf ci merge` をもう一度実行する（#4990 の Task 8。受け入れ条件 8・9）。

偽物は `merge_hub.ReleaseHub`。1 回目の実行でマージし、2 回目の実行が記録から結果を返すことを `ndf ci merge` から通して確かめる。"""

from __future__ import annotations

import pytest

from ndf import ci_plain_settle, ci_queue_merged
from ndf.adapters.github import GitHubError

import merge_hub

from .test_ci_cli_plain_merge import AUDIT, CHECK, SEND, _approved, _binding, _checks, _other_check, _pending, _reject
from .test_ci_cli_target import _marks, _run

UNRECONCILED = {"config_drift": "unknown", "approval_revoked": "unknown"}
FOUR = (*AUDIT, "stale_base")


def _again(hub, cmd: list[str], capsys, last_result) -> dict:  # type: ignore[no-untyped-def]
    """同じコマンドをもう一度実行する。マージの要求を送らず、`metrics.merge: already` の `ok` を返す。"""
    hub.calls.clear()
    sent = list(hub.sent)
    found = _run(cmd, capsys, last_result)
    assert found["status"] == "ok" and found["metrics"] == {"merge": "already"}, found
    assert found["items"] == [{"kind": "pr", "number": 7, "merge_sha": merge_hub.MERGE_SHA}]
    assert hub.sent == sent and "merge_request" not in hub.calls
    return found


def _sent_only(monkeypatch, capsys, last_result, method: str = "direct", while_merging=None, **hub_args):  # type: ignore[no-untyped-def]
    """マージはしたが突き合わせの記録を書けなかった PR（送信の記録だけがある）。`while_merging` はマージの要求の直前に実行する操作。"""
    hub, cmd, section = _approved(monkeypatch, method, failing_posts=(CHECK,), post_status=403, **hub_args)
    if while_merging is not None:
        hub.merge_replies = [lambda h: while_merging(h, section)]
    _run(cmd, capsys, last_result)
    assert hub.merged == [7] and _checks(hub) == [] and len(_marks(hub, SEND)) == 1
    hub.failing_posts = ()
    return hub, cmd, section


def _drop(hub, mark: str) -> None:  # type: ignore[no-untyped-def]
    hub.comments_of[7] = [c for c in hub.comments_of[7] if mark not in c.body]


def _redate(hub, mark: str, at: str) -> None:  # type: ignore[no-untyped-def]
    hub.comments_of[7] = [c._replace(created_at=at) if mark in c.body else c for c in hub.comments_of[7]]


# --- 受け入れ条件 8: 突き合わせの記録があれば、その値を返す ----------------------------------------------------------


@pytest.mark.parametrize("method", ["direct", "strict"])
def test_4990_a_merged_pull_returns_without_a_request(monkeypatch, capsys, last_result, method) -> None:
    """条件 1・3 でマージした PR は、違いが無ければ `outputs` の無い `ok`。履歴も承認した設定も読まず、記録を書き足さない。"""
    hub, cmd, _ = _approved(monkeypatch, method)
    first = _run(cmd, capsys, last_result)
    found = _again(hub, cmd, capsys, last_result)
    assert not first.get("outputs") and not found.get("outputs") and len(_checks(hub)) == 1
    assert "commit_history" not in hub.calls and "approved_blob" not in hub.calls and "post_comment" not in hub.calls
    assert hub.calls.count("comments") == 1


def test_4990_the_recorded_values_survive_edits_of_what_they_were_judged_from(monkeypatch, capsys, last_result) -> None:
    """初回の後に却下と送信の記録を消しても、突き合わせの記録の値が初回と同じ `outputs` で返る。"""
    hub, cmd, section = _approved(monkeypatch)
    made: list[int] = []

    def reject(h) -> None:  # type: ignore[no-untyped-def]
        made.append(h.made)
        _reject(h, section)
        made.append(h.made)

    hub.merge_replies = [reject]
    first = _run(cmd, capsys, last_result)
    assert first["outputs"] == {"approval_revoked": True}
    hub.comments_of[7] = [c for c in hub.comments_of[7] if not made[0] < c.comment_id <= made[1]]
    _drop(hub, SEND)
    found = _again(hub, cmd, capsys, last_result)
    assert found["outputs"] == first["outputs"] and "取り消されていた" in found["summary"]
    assert len(_checks(hub)) == 1


def test_4990_a_retargeted_pull_reports_the_drift_on_both_runs(monkeypatch, capsys, last_result) -> None:
    """承認側の値は引数から取るので、承認していないブランチへ入った PR は、初回ももう一度の実行も `base_drift` を返す。"""
    hub, cmd, _ = _approved(monkeypatch)
    hub.files["other"] = hub.files["main"]

    def retarget(h) -> None:  # type: ignore[no-untyped-def]
        h.pulls_of[7] = h.pulls_of[7]._replace(base_ref="other")

    hub.merge_replies = [retarget]
    first = _run(cmd, capsys, last_result)
    assert first["outputs"]["base_drift"] == "drift"
    assert _again(hub, cmd, capsys, last_result)["outputs"] == first["outputs"]
    _drop(hub, CHECK)
    assert _again(hub, cmd, capsys, last_result)["outputs"]["base_drift"] == "drift"


@pytest.mark.parametrize("given", ["rebase", None], ids=["other-method", "omitted"])
def test_4990_the_method_of_the_arguments_is_not_compared(monkeypatch, capsys, last_result, given) -> None:
    """`--require-method` の無い `--method` を設定と違う値で渡した・省いた呼び出しも、初回の `outputs` が返る。"""
    hub, cmd, section = _approved(monkeypatch)
    at = cmd.index("--method")
    other = [*cmd[:at], *(["--method", given] if given else []), *cmd[at + 2 :]]
    hub.merge_replies = [lambda h: _reject(h, section)]
    first = _run(other, capsys, last_result)
    assert first["outputs"] == {"approval_revoked": True} and hub.sent == [("squash", merge_hub.HEAD)]
    assert _again(hub, other, capsys, last_result)["outputs"] == first["outputs"]


def _without(cmd: list[str], flag: str) -> list[str]:
    at = cmd.index(flag)
    return [*cmd[:at], *cmd[at + 2 :]]


@pytest.mark.parametrize("form", ["short", "upper"])
def test_4990_a_short_or_upper_approved_head_finds_the_record(monkeypatch, capsys, last_result, form) -> None:
    """初回と同じ規則で HEAD を照らすので、短い・大文字の `--approved-head` でもう一度実行しても初回の `outputs` が返る（PR 5438 の r1-1）。"""
    hub, cmd, section = _approved(monkeypatch)
    at = cmd.index("--approved-head") + 1
    other = [*cmd[:at], merge_hub.HEAD[:12] if form == "short" else merge_hub.HEAD.upper(), *cmd[at + 1 :]]
    hub.merge_replies = [lambda h: _reject(h, section)]
    first = _run(other, capsys, last_result)
    assert first["outputs"] == {"approval_revoked": True}
    assert _again(hub, other, capsys, last_result)["outputs"] == first["outputs"]


def test_4990_a_merge_without_the_approved_head_and_base_finds_the_record(monkeypatch, capsys, last_result) -> None:
    """`--approved-head`・`--approved-base` を省いてマージした初回をもう一度実行しても、記録の値で初回の `outputs` が返る（PR 5438 の r1-2）。"""
    hub, cmd, section = _approved(monkeypatch)
    other = _without(_without(cmd, "--approved-head"), "--approved-base")
    hub.merge_replies = [lambda h: _reject(h, section)]
    first = _run(other, capsys, last_result)
    assert first["outputs"] == {"approval_revoked": True}
    assert _again(hub, other, capsys, last_result)["outputs"] == first["outputs"]


_MADE = ci_queue_merged.PlainBinding(1, 2, "c1", "squash", "main", merge_hub.HEAD)
_OMITTED = ci_queue_merged.PlainBinding(1, 2, "c1", "", "", "")


def test_4990_a_refused_send_to_another_base_does_not_hide_the_merged_check() -> None:
    """断られた送信の後にマージ先を変えて同じ承認でマージした PR は、引数を省いても、マージのコミットの突き合わせの記録を選ぶ
    （PR 5438 の r2-1）。マージ先を渡せば、その組の記録だけを照らす。"""
    moved = _MADE._replace(base="other")
    sends = (ci_queue_merged.PlainSend(10, None, _MADE), ci_queue_merged.PlainSend(20, None, moved))
    check = ci_queue_merged.PlainCheck(30, moved, merge_hub.MERGE_SHA, {"approval_revoked": True}, (), 20, True)
    old = ci_queue_merged.PlainCheck(5, _MADE, "9" * 40, {}, (), 10, True)
    records = ci_queue_merged.PlainRecords(sends, (check, old), 0)
    assert ci_queue_merged.pick_check(records, _OMITTED, merge_hub.MERGE_SHA) == check
    assert ci_queue_merged.pick_check(records, _OMITTED._replace(base="main"), merge_hub.MERGE_SHA) is None


@pytest.mark.parametrize("head", ["", merge_hub.HEAD[:12], merge_hub.HEAD.upper()], ids=["omitted", "short", "upper"])
def test_4990_a_send_after_the_merge_of_another_pair_does_not_hide_the_one_before(head) -> None:
    """送信の記録だけの PR は、組を先に決めずにマージの時刻で選ぶ。マージの後に書かれた別の組の記録があっても、マージより前の記録が
    選ばれる（PR 5438 の r3-1）。HEAD は初回と同じ規則で照らす。"""
    late = ci_queue_merged.PlainSend(20, "2026-01-02T00:00:00Z", _MADE._replace(base="other", head="b" * 40))
    early = ci_queue_merged.PlainSend(10, "2025-12-31T00:00:00Z", _MADE)
    records = ci_queue_merged.PlainRecords((early, late), (), 0)
    given = _OMITTED._replace(method="squash", head=head)
    assert ci_queue_merged.pick_send(records, given, "2026-01-01T00:00:00Z") == (early, 10)


def test_4990_the_record_of_the_attempt_that_merged_is_returned(monkeypatch, capsys, last_result) -> None:
    """1 回目が断られ、同じコマンドの 2 回目でマージできた PR は、2 回目の記録の値が返る。"""
    hub, cmd, section = _approved(monkeypatch)

    def refuse(_h) -> None:  # type: ignore[no-untyped-def]
        raise GitHubError("断る", status=409)

    hub.merge_replies = [refuse, lambda h: _reject(h, section)]
    _run(cmd, capsys, last_result)
    assert hub.merged == []
    approved_again = _run(cmd, capsys, last_result)
    assert approved_again["outputs"] == {"approval_revoked": True}
    assert _again(hub, cmd, capsys, last_result)["outputs"] == approved_again["outputs"]


def test_4990_a_record_of_another_merge_commit_is_not_returned(monkeypatch, capsys, last_result) -> None:
    hub, cmd, _ = _sent_only(monkeypatch, capsys, last_result)
    other = ci_queue_merged.PlainFound({"base_drift": "drift"}, [], ())
    body = ci_queue_merged.render_check(_binding(cmd), "9" * 40, other, None, True)
    hub.rest("POST", "/repos/o/r/issues/7/comments", {"body": body})
    assert _again(hub, cmd, capsys, last_result)["outputs"] == {"approval_revoked": "unknown"}
    assert len(_checks(hub)) == 2


def test_4990_a_check_whose_edits_are_unknown_holds_the_result(monkeypatch, capsys, last_result) -> None:
    hub, cmd, _ = _approved(monkeypatch)
    _run(cmd, capsys, last_result)
    hub.edit_unknown = {hub.made}
    outputs = _pending(_again(hub, cmd, capsys, last_result))
    assert outputs["pending_cause"] == "unverified" and outputs["provisional"] == dict.fromkeys(FOUR, "unknown")
    assert len(_checks(hub)) == 1 and "commit_history" not in hub.calls


# --- 受け入れ条件 8: 送信の記録だけなら、判定し直して保存した値を返す ------------------------------------------------


def test_4990_a_send_record_alone_is_judged_once_and_saved(monkeypatch, capsys, last_result) -> None:
    """履歴と承認した設定を 1 回ずつ読み、主体を確定しない記録を 1 件書く。取り消しが見つからなければ `unknown`。"""
    hub, cmd, _ = _sent_only(monkeypatch, capsys, last_result)
    found = _again(hub, cmd, capsys, last_result)
    assert found["outputs"] == {"approval_revoked": "unknown"} and "主体は確定していません" in found["summary"]
    assert len(_checks(hub)) == 1 and "確定していない" in _checks(hub)[0]
    counted = {name: hub.calls.count(name) for name in ("commit_history", "approved_blob", "comments", "comments_since", "post_comment")}
    assert counted == {"commit_history": 1, "approved_blob": 1, "comments": 1, "comments_since": 1, "post_comment": 1}


def test_4990_the_saved_judgement_survives_a_deleted_rejection(monkeypatch, capsys, last_result) -> None:
    made: list[int] = []

    def reject(h, section) -> None:  # type: ignore[no-untyped-def]
        made.append(h.made)
        _reject(h, section)
        made.append(h.made)

    hub, cmd, _ = _sent_only(monkeypatch, capsys, last_result, while_merging=reject)
    assert _again(hub, cmd, capsys, last_result)["outputs"] == {"approval_revoked": True}
    hub.comments_of[7] = [c for c in hub.comments_of[7] if not made[0] < c.comment_id <= made[1]]
    assert _again(hub, cmd, capsys, last_result)["outputs"] == {"approval_revoked": True}
    assert len(_checks(hub)) == 1 and "post_comment" not in hub.calls


def test_4990_a_strict_merge_is_judged_for_the_up_to_date_with_the_approved_config(monkeypatch, capsys, last_result) -> None:
    """`strict` かは承認した設定で決める。マージの後にマージ先の設定が変わっても、承認したバージョンを読む。"""
    hub, cmd, section = _sent_only(monkeypatch, capsys, last_result, "strict")
    hub.blobs = {"c1": hub.files["main"][0]}
    hub.files["main"] = (merge_hub.project_text({**section, "merge": {**section["merge"], "method": "direct"}}), "c9")
    hub.contains = False
    assert _again(hub, cmd, capsys, last_result)["outputs"]["stale_base"] is True


@pytest.mark.parametrize(
    ("where", "status", "cause"),
    [("write", 403, "write_failed"), ("write", 502, "save_unconfirmed"), ("read-back", 0, "save_unconfirmed")],
    ids=["refused", "5xx", "read-back"],
)
def test_4990_a_judgement_that_cannot_be_saved_is_pending(monkeypatch, capsys, last_result, where, status, cause) -> None:
    hub, cmd, _ = _sent_only(monkeypatch, capsys, last_result)
    if where == "write":
        hub.failing_posts, hub.post_status = (CHECK,), status
    else:

        def fail(_h, how: str) -> None:  # type: ignore[no-untyped-def]
            if how == "comments_since":
                raise GitHubError("読めない")

        hub.on_comments = fail
    outputs = _pending(_again(hub, cmd, capsys, last_result))
    assert outputs["pending_cause"] == cause and outputs["provisional"] == {"approval_revoked": "unknown"}


def test_4990_an_unreadable_approved_config_is_pending_without_a_record(monkeypatch, capsys, last_result) -> None:
    """読めない間の `unknown` は保存しない。読めるようになれば判定して保存する。"""
    hub, cmd, _ = _sent_only(monkeypatch, capsys, last_result)
    hub.blob_read_fails = True
    outputs = _pending(_again(hub, cmd, capsys, last_result), FOUR)
    assert outputs["provisional"] == dict.fromkeys(FOUR, "unknown") and "pending_cause" not in outputs and _checks(hub) == []
    hub.blob_read_fails = False
    assert _again(hub, cmd, capsys, last_result)["outputs"] == {"approval_revoked": "unknown"} and len(_checks(hub)) == 1


def test_4990_a_record_whose_method_is_not_the_approved_one_is_not_counted(monkeypatch, capsys, last_result) -> None:
    hub, cmd, section = _sent_only(monkeypatch, capsys, last_result)
    hub.blobs = {"c1": merge_hub.project_text({**section, "merge": {**section["merge"], "commit": "merge"}})}
    assert not _again(hub, cmd, capsys, last_result).get("outputs") and _checks(hub) == []


def test_4990_a_send_record_in_the_same_second_is_evidence(monkeypatch, capsys, last_result) -> None:
    hub, cmd, _ = _sent_only(monkeypatch, capsys, last_result)
    _redate(hub, SEND, hub.merged_at[7])
    assert _again(hub, cmd, capsys, last_result)["outputs"] == {"approval_revoked": "unknown"}
    assert hub.calls.count("approved_blob") == 1 and len(_checks(hub)) == 1


@pytest.mark.parametrize("unconfirmed", [False, True], ids=["confirmed", "edits-unknown"])
def test_4990_a_send_record_after_the_merge_is_not_audited(monkeypatch, capsys, last_result, unconfirmed) -> None:
    """マージより後の送信の記録しか無ければ突き合わせず、承認した設定を読みに行かない。"""
    hub, cmd, _ = _sent_only(monkeypatch, capsys, last_result)
    _redate(hub, SEND, merge_hub.iso(hub.now + 60))
    if unconfirmed:
        hub.edit_unknown = {c.comment_id for c in hub.comments_of[7] if SEND in c.body}
    hub.blob_read_fails = True
    found = _again(hub, cmd, capsys, last_result)
    assert not found.get("outputs") and "approved_blob" not in hub.calls and _checks(hub) == []


def test_4990_a_send_record_whose_edits_are_unknown_holds_the_result(monkeypatch, capsys, last_result) -> None:
    hub, cmd, _ = _sent_only(monkeypatch, capsys, last_result)
    hub.edit_unknown = {c.comment_id for c in hub.comments_of[7] if SEND in c.body}
    outputs = _pending(_again(hub, cmd, capsys, last_result), FOUR)
    assert outputs["pending_cause"] == "unverified" and _checks(hub) == [] and "approved_blob" not in hub.calls


def test_4990_an_unconfirmed_anchor_that_changes_the_judgement_is_not_saved(monkeypatch, capsys, last_result) -> None:
    """確かめていない送信の記録を経路の位置に採ると取り消しの判定が変わるなら、保存せずに判定を `provisional` に留める。"""
    hub, cmd, section = _sent_only(monkeypatch, capsys, last_result)
    merged_at, before, merged = hub.merged_at[7], hub.made, hub.pulls_of[7]
    hub.pulls_of[7] = merged._replace(merged=False, state="open", merge_sha="")  # マージ済みの PR への却下は打てない
    _reject(hub, section)
    hub.pulls_of[7] = merged
    hub.comments_of[7] = [c._replace(created_at=merged_at) if c.comment_id > before else c for c in hub.comments_of[7]]
    hub.rest("POST", "/repos/o/r/issues/7/comments", {"body": ci_queue_merged.render_send(_binding(cmd))})
    hub.comments_of[7][-1] = hub.comments_of[7][-1]._replace(created_at=merge_hub.iso(merge_hub.EPOCH))
    hub.edit_unknown = {hub.made}
    outputs = _pending(_again(hub, cmd, capsys, last_result))
    assert outputs["pending_cause"] == "unverified" and _checks(hub) == []


def test_4990_an_edited_check_is_told_with_the_new_judgement(monkeypatch, capsys, last_result) -> None:
    hub, cmd, _ = _sent_only(monkeypatch, capsys, last_result)
    _other_check(hub, cmd, {"config_drift": "drift"})
    hub.comments_of[7][-1] = hub.comments_of[7][-1]._replace(edited=True)
    assert _again(hub, cmd, capsys, last_result)["outputs"] == {"approval_revoked": "unknown", "record_edited": True}


@pytest.mark.parametrize(("strict", "keys"), [(False, AUDIT), (True, FOUR), (None, FOUR)], ids=["direct", "strict", "unknown"])
def test_4990_the_unreconciled_plain_result_is_pending(strict, keys) -> None:
    found = ci_plain_settle.plain_unreconciled(7, merge_hub.MERGE_SHA, strict)
    outputs = _pending(found, keys)
    assert set(outputs) == {*keys, "provisional"} and outputs["provisional"] == dict.fromkeys(keys, "unknown")
    assert found["metrics"] == {"merge": "already"}


# --- 受け入れ条件 8・9: 読めない・通常のマージの記録が無い ------------------------------------------------------------


@pytest.mark.parametrize("unreadable", ["comments", "viewer", "edits"])
def test_4990_an_unreadable_merged_pull_keeps_the_two_unknowns(monkeypatch, capsys, last_result, unreadable) -> None:
    """経路を決める前に読めなければ、キューの経路と同じ 2 項目の `unknown`（`base_drift`・`stale_base` を載せない）。"""
    hub, cmd, _ = _approved(monkeypatch, "strict")
    _run(cmd, capsys, last_result)

    def fail(*_a: object) -> object:
        raise GitHubError("読めない")

    if unreadable == "comments":
        hub.on_comments = fail  # type: ignore[assignment]
    elif unreadable == "viewer":
        hub.account_id = 0
    else:
        hub.graphql = fail  # type: ignore[method-assign]
    assert _again(hub, cmd, capsys, last_result)["outputs"] == UNRECONCILED


@pytest.mark.parametrize("how", ["merge", "squash", "rebase"])
@pytest.mark.parametrize("account", ["same", "other"])
def test_4990_a_merge_ndf_did_not_send_is_not_audited(monkeypatch, capsys, last_result, how, account) -> None:
    """送信の記録が無い PR（画面のマージ・規則の無い `strict` の早送り）と、別のアカウントの記録しか無い PR は、今と同じ `ok`。"""
    hub, cmd, _ = _approved(monkeypatch)
    if account == "other":
        hub.rest("POST", "/repos/o/r/issues/7/comments", {"body": ci_queue_merged.render_send(_binding(cmd))})
        hub.comments_of[7][-1] = hub.comments_of[7][-1]._replace(author_id=hub.account_id + 1)
    hub.land(7, how)
    found = _again(hub, cmd, capsys, last_result)
    assert not found.get("outputs") and found["summary"] == "#7 は既にマージ済み"
    assert "commit_history" not in hub.calls and "approved_blob" not in hub.calls and "post_comment" not in hub.calls


def test_4990_a_merged_pull_without_the_approval_values_is_unchanged(monkeypatch, capsys, last_result) -> None:
    hub, cmd, _ = _sent_only(monkeypatch, capsys, last_result)
    found = _again(hub, cmd[: cmd.index("--approved-config")], capsys, last_result)
    assert not found.get("outputs") and "comments" not in hub.calls
