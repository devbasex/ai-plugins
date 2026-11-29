"""`approval_decide.revocations` の振る舞いの固定（I-005 の分割の前）。

証跡のある取り消し（承認の回答と、省くと決めた MVV 判定の記録）の集計と、回答の記録の無い投稿（`APPROVAL_POSTING`）の
併合が、どの対象へどの承認を束ね、どの取り消しの識別子を付けるかを、事象を組み立てて直接確かめる。
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from ndf.core.merge_approval import MergeTarget, Revocation
from ndf.progress import approval_decide, invoke, model
from ndf.progress.run_view import AFTER_RELEASE, ANSWERED, APPROVAL_POSTING, FINISH_HELD, NO_RELEASE, REJECTING_KEY, STEP_EVENT

MID = "sprint:abc:s1"
AT = datetime(2026, 11, 29, tzinfo=timezone.utc)
T1 = MergeTarget("o/r", 10, "main", "h1")
T2 = MergeTarget("o/r", 11, "main", "h2")


def ev(seq: int, kind: str, payload: dict[str, Any] | None, stage: str = "design") -> model.Event:
    return model.Event(seq, AT, model.EventDraft(kind, "conductor", stage, payload=payload))


def seen(t: MergeTarget, *, production: bool = True, presentation: str | None = None) -> dict[str, Any]:
    s: dict[str, Any] = {"repo": t.repo, "pr": t.number, "base": t.base, "head": t.head, "production": production}
    if presentation is not None:
        s["presentation"] = presentation
    return s


def answered(seq: int, t: MergeTarget, gate_id: str, *, answer: str = invoke.APPROVED, stage: str = "design", **extra: Any) -> model.Event:
    payload = {"answer": answer, "gate": "design", "gate_id": gate_id, "seen": seen(t, presentation=extra.pop("presentation", None))}
    payload["seen"]["production"] = extra.pop("production", True)
    payload.update(extra)
    return ev(seq, ANSWERED, payload, stage)


def posting(seq: int, t: MergeTarget, record: str, stage: str = "design") -> model.Event:
    return ev(seq, APPROVAL_POSTING, {"target": list(t), "record": record}, stage)


def mvv_skip(seq: int, t: MergeTarget, url: str | None, *, head: str | None = None, stage: str = "design") -> model.Event:
    held: dict[str, Any] = {"skip": True, "target": seen(t)}
    if head is not None:
        held["head"] = head
    if url is not None:
        held["note_url"] = url
    return ev(seq, STEP_EVENT, {"status": "done", "report": {"outputs": {model.MVV_KEY: held}}}, stage)


def run(rows: dict[str, list[model.Event]], names: list[str] | None = None) -> list[Revocation]:
    return approval_decide.revocations(rows, MID, names if names is not None else list(rows))


# --- 証跡のある取り消しの集計 -------------------------------------------------------------


def test_an_approved_production_answer_is_revoked_with_its_record_and_the_reopen_id_of_its_event():
    assert run({"design": [answered(3, T1, "g1", presentation="p1")]}) == [Revocation(T1, frozenset({"g1-p1"}), f"reopen:{MID}:design:3")]


def test_answers_that_write_no_trail_are_not_revoked():
    rows = [
        answered(1, T1, "g1", answer="rejected"),
        answered(2, T1, "g2", production=False),
        answered(3, T1, "g3", **{AFTER_RELEASE: True}),
        answered(4, T1, "g4", **{NO_RELEASE: True}),
        ev(5, STEP_EVENT, {"status": "done"}),
        ev(6, FINISH_HELD, {}),
    ]
    assert run({"design": rows}) == []


def test_approvals_on_one_target_are_bundled_and_the_reopen_id_follows_the_last_one_across_stages():
    rows = {"design": [answered(2, T1, "g1")], "impl": [answered(7, T1, "g2", stage="impl")]}
    assert run(rows) == [Revocation(T1, frozenset({"g1", "g2"}), f"reopen:{MID}:impl:7")]


def test_different_targets_are_kept_apart_in_the_order_first_seen():
    rows = [answered(1, T2, "a"), answered(2, T1, "b"), answered(3, T2, "c")]
    assert run({"design": rows}) == [
        Revocation(T2, frozenset({"a", "c"}), f"reopen:{MID}:design:3"),
        Revocation(T1, frozenset({"b"}), f"reopen:{MID}:design:2"),
    ]


def test_a_skipped_mvv_judgement_is_revoked_by_its_note_url_on_the_head_it_held():
    url = "https://github.com/o/r/pull/10#issuecomment-1"
    rows = [mvv_skip(4, T1._replace(head="old"), url, head="h1"), mvv_skip(5, T2, None)]
    assert run({"design": rows}) == [Revocation(T1, frozenset({url}), f"reopen:{MID}:design:4")]


def test_only_the_named_stages_are_read_in_the_given_order():
    rows = {"design": [answered(1, T1, "g1")], "impl": [answered(2, T1, "g2", stage="impl")]}
    assert run(rows, ["impl"]) == [Revocation(T1, frozenset({"g2"}), f"reopen:{MID}:impl:2")]
    assert run(rows, ["impl", "design"]) == [Revocation(T1, frozenset({"g1", "g2"}), f"reopen:{MID}:design:1")]


# --- 回答の記録の無い承認の併合 -----------------------------------------------------------


def test_a_posting_without_a_recorded_answer_is_an_unconfirmed_revocation_named_by_its_record():
    assert run({"design": [posting(2, T1, "g1-p1")]}) == [
        Revocation(T1, frozenset({"g1-p1"}), f"reopen:{MID}:design:g1-p1", unconfirmed=True)
    ]


def test_a_posting_whose_approval_was_recorded_is_not_added_again():
    rows = [posting(1, T1, "g1-p1"), answered(2, T1, "g1", presentation="p1")]
    assert run({"design": rows}) == [Revocation(T1, frozenset({"g1-p1"}), f"reopen:{MID}:design:2")]


def test_a_rejection_recorded_for_the_same_record_keeps_the_posting_counted():
    rows = [posting(1, T1, "g1"), answered(2, T1, "g1", answer="rejected")]
    assert run({"design": rows}) == [Revocation(T1, frozenset({"g1"}), f"reopen:{MID}:design:g1", unconfirmed=True)]


def test_rejecting_postings_are_not_approvals_to_revoke():
    assert run({"design": [ev(1, APPROVAL_POSTING, {REJECTING_KEY: "design", "record": "g1"})]}) == []


def test_postings_before_the_latest_approval_boundary_are_not_counted():
    rows = [posting(1, T1, "old"), ev(2, FINISH_HELD, {}), posting(3, T2, "new")]
    assert run({"design": rows}) == [Revocation(T2, frozenset({"new"}), f"reopen:{MID}:design:new", unconfirmed=True)]


def test_an_unrecorded_posting_joins_the_proven_revocation_of_the_same_target_and_keeps_it_confirmed():
    rows = [answered(1, T1, "g1"), posting(2, T1._replace(repo="O/R"), "g2")]
    assert run({"design": rows}) == [Revocation(T1, frozenset({"g1", "g2"}), f"reopen:{MID}:design:1")]


def test_unrecorded_postings_on_one_target_share_the_first_unconfirmed_revocation():
    rows = {"design": [posting(1, T1, "a"), posting(2, T2, "b")], "impl": [posting(3, T1, "c", stage="impl")]}
    assert run(rows) == [
        Revocation(T1, frozenset({"a", "c"}), f"reopen:{MID}:design:a", unconfirmed=True),
        Revocation(T2, frozenset({"b"}), f"reopen:{MID}:design:b", unconfirmed=True),
    ]


def test_unconfirmed_revocations_come_after_the_proven_ones():
    rows = {"design": [posting(1, T2, "p")], "impl": [answered(2, T1, "g", stage="impl")]}
    assert run(rows) == [
        Revocation(T1, frozenset({"g"}), f"reopen:{MID}:impl:2"),
        Revocation(T2, frozenset({"p"}), f"reopen:{MID}:design:p", unconfirmed=True),
    ]


def test_a_proven_revocation_keyed_by_exact_target_keeps_case_variants_apart_but_postings_merge_into_the_first():
    upper = T1._replace(repo="O/R")
    rows = [answered(1, T1, "a"), answered(2, upper, "b"), posting(3, upper, "c")]
    assert run({"design": rows}) == [
        Revocation(T1, frozenset({"a", "c"}), f"reopen:{MID}:design:1"),
        Revocation(upper, frozenset({"b"}), f"reopen:{MID}:design:2"),
    ]
