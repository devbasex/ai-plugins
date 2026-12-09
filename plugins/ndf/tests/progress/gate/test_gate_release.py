"""レーンのリリースのリクエスト（リリース承認ゲート）: リクエストを出し、回答を承認ゲートの回答にし、変更要求でリクエストを閉じる（#3295・#3097）。"""

from __future__ import annotations

import argparse
import json
import os
from dataclasses import replace

import pytest

from ndf.contracts.lane_wait import TURN_END
from ndf.progress import gate, lane, model, plan, run, run_view, store
from ndf.progress.gate import answering, asking, release
from ndf.progress.plan import external

pytestmark = pytest.mark.usefixtures("design_gate_in_the_design_stage")

BY = "human:reviewer"


def _at_release(st, tid, flow):
    """設計承認ゲートを承認し、リリース承認ゲートの待ちまで流す。"""
    flow.turn(tid)
    q = gate.waiting(run.read(st, tid))
    gate.answer(st, tid, gate.Answer(q.id, "approved", "設計を承認", BY, "k-design"))
    assert flow.turn(tid)["status"] == "gate"
    q = gate.waiting(run.read(st, tid))
    assert q is not None and q.gate == "release"
    return q


def _requests(st, pid):
    with store.transaction(st) as conn:
        view, _ = lane.read_plan(conn, pid)
    return [r for r in view.requests.values() if r.body.get("kind") == gate.RELEASE_KIND]


def test_the_release_gate_of_a_lane_opens_one_request_on_the_plan(st, lane_sprint, flow):
    pid, tid = lane_sprint()
    q = _at_release(st, tid, flow)
    first = gate.request_release(st, run.read(st, tid), q, {})
    again = gate.request_release(st, run.read(st, tid), q, {})
    assert first == again and first["kind"] == "plan" and first["id"] == gate.request_id(q)
    (req,) = _requests(st, pid)
    assert req.lane == "a" and req.body["sprint_state"] == tid and req.body["prs"] == [8] and req.body["issues"] == [3092]


def test_a_rejection_at_the_release_gate_closes_the_request_with_the_rejection(st, lane_sprint, flow):
    pid, tid = lane_sprint()
    q = _at_release(st, tid, flow)
    gate.request_release(st, run.read(st, tid), q, {})
    out = gate.answer(st, tid, gate.Answer(q.id, "rejected", "バージョンが違う", BY, "k-release"))
    (req,) = _requests(st, pid)
    assert req.closed == "バージョンが違う" and req.release["result"] == plan.REJECTED
    assert out["status"] == "ok"
    ev = [e for e in run.read(st, tid).events if e.draft.kind == "answered"][-1]
    assert ev.draft.payload["release_request"] == req.key


def test_the_organizers_release_on_the_plan_becomes_the_gate_answer(st, lane_sprint, flow):
    pid, tid = lane_sprint()
    q = _at_release(st, tid, flow)
    sent = gate.request_release(st, run.read(st, tid), q, {})
    assert gate.take_reply(st, tid, {}) is None
    with store.transaction(st) as conn:
        plan.record_release(conn, pid, [sent["request"]], plan.ReleaseAnswer(plan.RELEASED, "出した", "11.0.0", "https://x/pull/9"))
    out = gate.take_reply(st, tid, {})
    assert out is not None and out["status"] == "ok"
    ev = [e for e in run.read(st, tid).events if e.draft.kind == "answered"][-1]
    assert ev.draft.actor == "organizer" and ev.draft.payload["answer"] == "approved" and ev.draft.payload["gate_id"] == q.id
    assert gate.take_reply(st, tid, {}) is None


def test_the_organizers_release_writes_the_version_and_the_record_pr_into_the_sprint_context(st, lane_sprint, flow):
    """まとめたリリースのバージョンとリリース記録の PR は、回答と同じ書き込みで文脈へ入り、閉じが PR を探さずに読める（#2783）。"""
    pid, tid = lane_sprint()
    q = _at_release(st, tid, flow)
    sent = gate.request_release(st, run.read(st, tid), q, {})
    with store.transaction(st) as conn:
        plan.record_release(conn, pid, [sent["request"]], plan.ReleaseAnswer(plan.RELEASED, "出した", "11.0.0", "https://x/pull/9"))
    gate.take_reply(st, tid, {})
    v = run.read(st, tid)
    assert v.context()["product_version"] == "11.0.0" and v.context()["release_pr"] == "https://x/pull/9"
    kinds = [e.draft.kind for e in v.events][-2:]
    assert kinds == ["answered", "outputs_recorded"]


def test_a_rejection_from_the_organizer_writes_no_release_into_the_context(st, new_table, flow, tmp_path):
    tid = new_table()
    q = _at_release(st, tid, flow)
    env = {"NDF_ORGANIZER_DIR": str(tmp_path / "org"), "NDF_ORGANIZER_LANE": "a", "NDF_VERSION": "11.0.0"}
    gate.request_release(st, run.read(st, tid), q, env)
    (tmp_path / "org" / "answers").mkdir()
    reply = {"result": "rejected", "version": "11.0.0", "release": "https://x/pull/9"}
    (tmp_path / "org" / "answers" / f"{gate.request_id(q)}.json").write_text(json.dumps(reply))
    gate.take_reply(st, tid, env)
    assert "release_pr" not in run.read(st, tid).context()


def test_an_answer_carrying_a_key_the_stage_does_not_output_is_refused(st, new_table, flow):
    tid = new_table()
    q = _at_release(st, tid, flow)
    with pytest.raises(model.Refused, match="outputs に無いキー"):
        gate.answer(st, tid, gate.Answer(q.id, "approved", "出した", BY, "k-x", outputs={"pr": 3}))
    assert run.decide(run.read(st, tid)).action == run.Action.GATE


def test_under_an_external_organizer_the_request_and_the_answer_are_files(st, new_table, flow, tmp_path):
    tid = new_table()
    q = _at_release(st, tid, flow)
    env = {"NDF_ORGANIZER_DIR": str(tmp_path / "org"), "NDF_ORGANIZER_LANE": "a", "NDF_VERSION": "11.0.0"}
    sent = gate.request_release(st, run.read(st, tid), q, env)
    body = json.loads((tmp_path / "org" / "requests" / f"{gate.request_id(q)}.json").read_text())
    assert sent["kind"] == "file" and body["lane"] == "a" and body["kind"] == "request" and body["ndf_version"] == "11.0.0"
    answers = tmp_path / "org" / "answers"
    answers.mkdir()
    (answers / f"{gate.request_id(q)}.json").write_text(json.dumps({"result": "rejected", "reason": "まとめから外す"}))
    out = gate.take_reply(st, tid, env)
    assert out is not None
    (got,) = [a for a in gate.answers(run.read(st, tid)) if a["gate"] == "release"]
    assert got["answer"] == "rejected" and got["reason"] == "まとめから外す" and got["by"] == "organizer"


def test_a_reply_to_a_request_whose_pr_head_moved_is_refused(st, new_table, flow, tmp_path):
    tid = new_table()
    q = replace(_at_release(st, tid, flow), target=gate.Target(head="old"))
    env = {"NDF_ORGANIZER_DIR": str(tmp_path / "org"), "NDF_ORGANIZER_LANE": "a", "NDF_VERSION": "11.0.0"}
    gate.request_release(st, run.read(st, tid), q, env)
    (tmp_path / "org" / "answers").mkdir()
    (tmp_path / "org" / "answers" / f"{gate.request_id(q)}.json").write_text(json.dumps({"result": "released", "version": "11.0.0"}))
    with pytest.raises(model.Refused, match="対象が変わった"):
        gate.take_reply(st, tid, env, observe=lambda _q: gate.Target(head="new"))
    assert run.decide(run.read(st, tid)).action == run.Action.GATE


def test_a_sprint_outside_a_lane_and_organizer_sends_no_request(st, new_table, flow):
    tid = new_table()
    q = _at_release(st, tid, flow)
    assert gate.request_release(st, run.read(st, tid), q, {}) is None


# --- 現状固定（I-019 の前に request_release の分岐ごとの出し先と副作用を固定する） ---------------------------

ORG_ENV = {"NDF_ORGANIZER_LANE": "a", "NDF_VERSION": "11.0.0"}
# 今の事象の表で answered を書ける書き手（BY の human:reviewer は今の表では断られ、_at_release を通れない）
WRITER = "conductor"


def _now_at_release(st, tid, flow):
    """設計承認ゲートを WRITER で承認し、リリース承認ゲートの待ちまで流して承認資料を置く。"""
    flow.turn(tid)
    q = gate.waiting(run.read(st, tid))
    gate.answer(st, tid, gate.Answer(q.id, "approved", "設計を承認", WRITER, "k-design"))
    assert flow.turn(tid)["status"] == "gate"
    v = run.read(st, tid)
    q = gate.waiting(v)
    assert q is not None and q.gate == "release"
    gate.write_material(st.root, v, q)  # 呼び出し元（gate.present）と同じく、リクエストの前に承認資料を置く
    return q


def _seen(st, q):
    return gate.material_path(st.root, q).with_name(q.id + ".seen.json")


def test_current_a_design_gate_sends_no_request_and_leaves_no_seen_file(st, lane_sprint, flow):
    pid, tid = lane_sprint()
    flow.turn(tid)
    q = gate.waiting(run.read(st, tid))
    assert q is not None and q.gate == "design"
    assert gate.request_release(st, run.read(st, tid), q, {}) is None
    assert not _seen(st, q).exists() and _requests(st, pid) == []


def test_current_the_seen_file_keeps_the_target_of_the_first_request(st, lane_sprint, flow):
    _pid, tid = lane_sprint()
    q = replace(_now_at_release(st, tid, flow), target=gate.Target(head="h1", material="m1"))
    gate.request_release(st, run.read(st, tid), q, {})
    gate.request_release(st, run.read(st, tid), replace(q, target=gate.Target(head="h2", material="m2")), {})
    assert json.loads(_seen(st, q).read_text(encoding="utf-8")) == {
        "head": "h1",
        "material_sha256": "m1",
        "body_sha256": None,
        "title_sha256": None,
    }


def test_current_the_plan_request_returns_where_it_was_sent_and_holds_the_request_fields(st, lane_sprint, flow):
    pid, tid = lane_sprint()
    q = _now_at_release(st, tid, flow)
    sent = gate.request_release(st, run.read(st, tid), q, {})
    (req,) = _requests(st, pid)
    assert sent == {"kind": "plan", "id": gate.request_id(q), "plan": pid, "request": req.key}
    assert set(req.body) == {"id", "lane", "prs", "issues", "sprint_state", "at", "kind"}
    assert req.body["id"] == gate.request_id(q) and req.body["lane"] == "a" and req.body["kind"] == gate.RELEASE_KIND


def test_current_a_sprint_outside_a_lane_still_leaves_the_seen_file(st, new_table, flow):
    tid = new_table()
    q = _now_at_release(st, tid, flow)
    assert gate.request_release(st, run.read(st, tid), q, {}) is None
    assert json.loads(_seen(st, q).read_text(encoding="utf-8")) == q.target.as_dict()


def test_current_the_file_request_returns_its_path_and_is_the_same_when_sent_again(st, new_table, flow, tmp_path):
    tid = new_table()
    q = _now_at_release(st, tid, flow)
    env = {"NDF_ORGANIZER_DIR": str(tmp_path / "org"), **ORG_ENV}
    first = gate.request_release(st, run.read(st, tid), q, env)
    path = tmp_path / "org" / "requests" / f"{gate.request_id(q)}.json"
    # 打ち直しが秒をまたいでも、書いた時刻だけの違いは同じリクエストとみなす
    path.write_text(json.dumps({**json.loads(path.read_text(encoding="utf-8")), "at": "2000-01-01T00:00:00+00:00"}), encoding="utf-8")
    again = gate.request_release(st, run.read(st, tid), q, env)
    assert first == {"kind": "file", "id": gate.request_id(q), "path": str(path)}
    assert again == first
    body = json.loads(path.read_text(encoding="utf-8"))
    assert body["id"] == gate.request_id(q) and body["sprint_state"] == tid and body["issues"] == [3092]


@pytest.mark.parametrize("given", [{}, {"NDF_VERSION": ""}])
def test_current_without_a_given_version_the_file_request_uses_the_plugin_version(st, new_table, flow, tmp_path, monkeypatch, given):
    monkeypatch.setattr(lane, "ndf_version", lambda: "9.9.9")
    tid = new_table()
    q = _now_at_release(st, tid, flow)
    env = {"NDF_ORGANIZER_DIR": str(tmp_path / "org"), "NDF_ORGANIZER_LANE": "a", **given}
    sent = gate.request_release(st, run.read(st, tid), q, env)
    assert json.loads(open(sent["path"], encoding="utf-8").read())["ndf_version"] == "9.9.9"


def test_current_an_unreadable_version_refuses_the_file_request_after_the_seen_file(st, new_table, flow, tmp_path, monkeypatch):
    monkeypatch.setattr(lane, "ndf_version", lambda: None)
    tid = new_table()
    q = _now_at_release(st, tid, flow)
    env = {"NDF_ORGANIZER_DIR": str(tmp_path / "org"), "NDF_ORGANIZER_LANE": "a"}
    with pytest.raises(model.Refused, match="NDF のバージョンが読めず"):
        gate.request_release(st, run.read(st, tid), q, env)
    assert _seen(st, q).exists() and not (tmp_path / "org" / "requests").exists()


def test_current_a_file_request_without_a_lane_name_is_refused_by_the_exchange(st, new_table, flow, tmp_path):
    from ndf.progress.plan import external

    tid = new_table()
    q = _now_at_release(st, tid, flow)
    env = {"NDF_ORGANIZER_DIR": str(tmp_path / "org"), "NDF_VERSION": "11.0.0"}
    with pytest.raises(external.ExchangeError, match="lane"):
        gate.request_release(st, run.read(st, tid), q, env)


# --- 現状固定: 計画のリクエストを引く 3 手（I-009。release._organizer_reply・answering._reject_release） -------------


def _rejection(q):
    return gate.Answer(q.id, run.REJECTED, "出さない", WRITER, "k-reject")


def test_current_the_organizer_reply_on_the_plan_is_none_until_the_release_is_recorded(st, lane_sprint, flow):
    pid, tid = lane_sprint()
    q = _now_at_release(st, tid, flow)
    gate.request_release(st, run.read(st, tid), q, {})
    assert release._organizer_reply(st, q, {}) is None
    (req,) = _requests(st, pid)
    with store.transaction(st) as conn:
        plan.record_release(
            conn, pid, [req.key], plan.ReleaseAnswer(plan.RELEASED, "出した", version="1.2.3", release="https://github.com/o/r/pull/9")
        )
    (req,) = _requests(st, pid)
    assert req.release is not None and release._organizer_reply(st, q, {}) == dict(req.release)


def test_current_outside_a_lane_there_is_no_organizer_reply_and_no_request_to_close(st, new_table, flow):
    tid = new_table()
    q = _now_at_release(st, tid, flow)
    assert release._organizer_reply(st, q, {}) is None
    with store.transaction(st) as conn:
        assert answering._reject_release(conn, q, _rejection(q)) is None


def test_current_a_rejection_closes_the_open_plan_request_once(st, lane_sprint, flow):
    pid, tid = lane_sprint()
    q = _now_at_release(st, tid, flow)
    with store.transaction(st) as conn:
        assert answering._reject_release(conn, q, _rejection(q)) is None  # リクエストがまだ無い
    gate.request_release(st, run.read(st, tid), q, {})
    with store.transaction(st) as conn:
        key = answering._reject_release(conn, q, _rejection(q))
    (req,) = _requests(st, pid)
    assert key == req.key and req.closed is not None
    with store.transaction(st) as conn:
        assert answering._reject_release(conn, q, _rejection(q)) is None  # 閉じたリクエストは閉じ直さない


# --- #5119 の Task 4: リクエストに提示の HEAD を保存し、耐久ワークフローの returned で出し直す ----------------------------


def _returned(st, pid, key, reason="#8 の HEAD が h1 から h2 へ動いた"):
    """耐久ワークフローが書く出し直しの回答（`release_recorded` の `returned`。リクエストは閉じない）。"""
    payload = {"result": plan.RETURNED, "reason": reason}
    with store.transaction(st) as conn:
        plan._append(conn, pid, [model.EventDraft("release_recorded", model.WORKFLOW_ACTOR, key, payload=payload)])


def _release_answers(st, tid):
    return [a for a in gate.answers(run.read(st, tid)) if a["gate"] == "release"]


def test_the_plan_request_holds_the_head_of_the_presented_target(st, lane_sprint, flow):
    pid, tid = lane_sprint()
    q = replace(_now_at_release(st, tid, flow), target=gate.Target(head="h1"))
    gate.request_release(st, run.read(st, tid), q, {})
    (req,) = _requests(st, pid)
    assert req.body["heads"] == {"8": "h1"}


def test_the_file_request_does_not_carry_the_heads(st, new_table, flow, tmp_path):
    tid = new_table()
    q = replace(_now_at_release(st, tid, flow), target=gate.Target(head="h1"))
    sent = gate.request_release(st, run.read(st, tid), q, {"NDF_ORGANIZER_DIR": str(tmp_path / "org"), **ORG_ENV})
    assert "heads" not in json.loads(open(sent["path"], encoding="utf-8").read())


def test_a_returned_reply_reissues_the_request_without_answering_the_gate(st, lane_sprint, flow):
    pid, tid = lane_sprint()
    q = _now_at_release(st, tid, flow)
    sent = gate.request_release(st, run.read(st, tid), q, {})
    _returned(st, pid, sent["request"])
    out = gate.take_reply(st, tid, {})
    assert out is not None and out["status"] == "ok"
    first, second = _requests(st, pid)
    assert first.key == sent["request"] and first.closed is not None and first.release["result"] == plan.RETURNED
    assert second.closed is None and second.release is None and second.body["id"] == gate.request_id(q)
    assert _release_answers(st, tid) == [] and run.decide(run.read(st, tid)).action == run.Action.GATE
    # 閉じた returned は読み直さない
    assert gate.take_reply(st, tid, {}) is None and len(_requests(st, pid)) == 2


def test_after_the_reissue_the_release_of_the_new_request_answers_the_gate(st, lane_sprint, flow):
    pid, tid = lane_sprint()
    q = _now_at_release(st, tid, flow)
    sent = gate.request_release(st, run.read(st, tid), q, {})
    _returned(st, pid, sent["request"])
    gate.take_reply(st, tid, {})
    # 出し直した後の発行は、今の試行のリクエストを返し、もう 1 本開かない
    again = gate.request_release(st, run.read(st, tid), q, {})
    _first, second = _requests(st, pid)
    assert again["request"] == second.key and len(_requests(st, pid)) == 2
    with store.transaction(st) as conn:
        plan.record_release(conn, pid, [second.key], plan.ReleaseAnswer(plan.RELEASED, "出した", "11.0.0", "https://x/pull/9"))
    out = gate.take_reply(st, tid, {})
    assert out is not None
    (got,) = _release_answers(st, tid)
    assert got["answer"] == "approved"
    assert run.read(st, tid).context()["product_version"] == "11.0.0"


def test_two_returned_replies_in_a_row_reissue_twice(st, lane_sprint, flow):
    pid, tid = lane_sprint()
    q = _now_at_release(st, tid, flow)
    sent = gate.request_release(st, run.read(st, tid), q, {})
    _returned(st, pid, sent["request"])
    gate.take_reply(st, tid, {})
    _returned(st, pid, _requests(st, pid)[-1].key)
    assert gate.take_reply(st, tid, {}) is not None
    reqs = _requests(st, pid)
    assert len(reqs) == 3 and [r.closed is None for r in reqs] == [False, False, True]
    assert _release_answers(st, tid) == []


def _bound(head, production=False):
    """承認の対象（PR 8・main 宛て）を持つ今の対象。提示の識別子が HEAD ごとに分かれる。"""
    return gate.Target(head, None, "o/r", 8, "main", production)


def _presented_at(st, tid, q, head, production=False):
    """承認資料と提示を `head` の対象で書き、その提示へリクエストを出す（`gate.present` と同じ順）。提示した質問を返す。"""
    shown, _path = asking.show_question(st.root, run.read(st, tid), q, lambda _q: _bound(head, production))
    gate.request_release(st, run.read(st, tid), shown, {})
    return shown


def _reissued_at_h2(st, pid, tid, flow, production=False):
    """h1 の提示へ出したリクエストに returned が届き、PR の HEAD が h2 へ動いた後に観測する。最初と出し直しのリクエストを返す。"""
    first = _presented_at(st, tid, _now_at_release(st, tid, flow), "h1", production)
    (req,) = _requests(st, pid)
    _returned(st, pid, req.key)
    out = gate.take_reply(st, tid, {}, observe=lambda _q, **_k: _bound("h2", production))
    assert out is not None and out["status"] == "ok"
    return first, _requests(st, pid)


def test_the_reissue_presents_the_moved_head_and_opens_the_request_for_it(st, lane_sprint, flow):
    pid, tid = lane_sprint()
    first, (old, new) = _reissued_at_h2(st, pid, tid, flow)
    assert old.body["heads"] == {"8": "h1"} and old.body["id"] == gate.request_id(first) and old.closed is not None
    now = release._as_presented(st.root, gate.waiting(run.read(st, tid)))
    assert now.target.head == "h2" and new.body["id"] == gate.request_id(now) != old.body["id"]
    assert new.body["heads"] == {"8": "h2"} and new.closed is None and new.release is None
    assert _release_answers(st, tid) == []


def test_after_a_stop_between_the_presentation_and_the_plan_the_next_issue_closes_the_returned_one(st, lane_sprint, flow):
    """`_reissue` が提示を h2 へ書き換えた後・計画へ書く前に止まっても、次の発行が古い提示の returned を閉じて h2 のリクエストを開く。"""
    pid, tid = lane_sprint()
    first = _presented_at(st, tid, _now_at_release(st, tid, flow), "h1")
    (old,) = _requests(st, pid)
    _returned(st, pid, old.key)
    # 止まった後の状態: 提示だけが h2 に変わり、計画には何も書かれていない
    now = _presented_at(st, tid, first, "h2")
    assert gate.take_reply(st, tid, {}, observe=lambda _q, **_k: _bound("h2")) is None
    old, new = _requests(st, pid)
    assert old.closed is not None and old.release["result"] == plan.RETURNED
    assert new.body["id"] == gate.request_id(now) != old.body["id"] and new.closed is None and new.body["heads"] == {"8": "h2"}
    assert _release_answers(st, tid) == []


def test_the_organizer_relays_the_release_of_the_reissued_request_to_a_production_merge(st, lane_sprint, flow):
    pid, tid = lane_sprint()
    _first, (_old, new) = _reissued_at_h2(st, pid, tid, flow, production=True)
    with store.transaction(st) as conn:
        plan.record_release(conn, pid, [new.key], plan.ReleaseAnswer(plan.RELEASED, "出した", "11.0.0", "https://x/pull/9"))
    now = release._as_presented(st.root, gate.waiting(run.read(st, tid)))
    assert now.target.production is True
    relayed = gate.Answer(now.id, "approved", "出した", "organizer", f"organizer:{gate.request_id(now)}")
    with store.transaction(st) as conn:
        assert answering._relayed_by_organizer(conn, now, relayed)


def test_a_rejection_after_the_reissue_closes_the_reissued_request(st, lane_sprint, flow):
    pid, tid = lane_sprint()
    _first, (old, new) = _reissued_at_h2(st, pid, tid, flow)
    now = release._as_presented(st.root, gate.waiting(run.read(st, tid)))
    with store.transaction(st) as conn:
        assert answering._reject_release(conn, now, _rejection(now)) == new.key
    _old, got = _requests(st, pid)
    assert got.closed is not None and got.release["result"] == plan.REJECTED


def test_under_an_external_organizer_a_returned_file_is_not_read(st, new_table, flow, tmp_path):
    tid = new_table()
    q = _now_at_release(st, tid, flow)
    env = {"NDF_ORGANIZER_DIR": str(tmp_path / "org"), **ORG_ENV}
    gate.request_release(st, run.read(st, tid), q, env)
    (tmp_path / "org" / "answers").mkdir()
    (tmp_path / "org" / "answers" / f"{gate.request_id(q)}.json").write_text(json.dumps({"result": "returned", "reason": "動いた"}))
    # 外のオーガナイザーの回答の語は released と rejected だけで、returned は形の違う回答として断る（出し直さない）
    with pytest.raises(external.ExchangeError, match="result"):
        gate.take_reply(st, tid, env)
    assert _release_answers(st, tid) == [] and len(os.listdir(tmp_path / "org" / "requests")) == 1


def test_the_current_try_skips_a_closed_returned_request_but_not_a_closed_release(st, lane_sprint, flow):
    pid, tid = lane_sprint()
    q = _now_at_release(st, tid, flow)
    sent = gate.request_release(st, run.read(st, tid), q, {})
    with store.transaction(st) as conn:
        plan.record_release(conn, pid, [sent["request"]], plan.ReleaseAnswer(plan.RELEASED, "出した", "11.0.0", "https://x/pull/9"))
        assert lane.read_plan(conn, pid)[0].requests[sent["request"]].closed is not None  # released の記録で閉じた
        assert asking.release_request_of(conn, q)[2].key == sent["request"]  # 閉じた released は飛ばさない


# --- #4513: バージョン番号を持たないリポジトリで、オーガナイザーの承認と一緒に届け先を記録し、デプロイの工程が worker を起動せずに終える ---


from ndf.contracts import result, worker_kinds  # noqa: E402
from ndf.core import branch_strategy  # noqa: E402
from ndf.progress import command, invoke  # noqa: E402
from ndf.progress.gate import entry  # noqa: E402
from ndf.progress.plan import cli as plan_cli  # noqa: E402
from result_json import last_result  # noqa: E402

from .conftest import lanes as gate_lanes  # noqa: E402

DIST = "main abc1234"
ROW = {"target": "本番", "kind": "manual", "trigger": "手で出す", "channel": "production", "versioned": False}
# channel を省いた自動の行（branch を足して、まとめの PR の届け先の照らし合わせを確かめる）
PREVIEW = {**ROW, "kind": "auto", "channel": None}


def _strategy(kind: str, rows=(ROW,)) -> branch_strategy.Strategy:
    return branch_strategy.Strategy({"release": {"version_store": {"kind": kind}, "deliveries": list(rows)}})


def _organizer_released(st, lane_sprint, flow, monkeypatch, strategy, version=DIST):
    """オーガナイザーが `version` を記録して承認するまで流す。リリースしたリポジトリの設定は `strategy`（例外なら読めない）。

    届け先と保存先の種類はオーガナイザーが記録の時点に決める。レーンが回答を受け取るときは設定を読まない（#4513）。
    """
    pid, tid = lane_sprint()
    q = _at_release(st, tid, flow)
    sent = gate.request_release(st, run.read(st, tid), q, {})
    store_kind, row = plan.released_where(None if isinstance(strategy, Exception) else strategy)
    answer = plan.ReleaseAnswer(plan.RELEASED, "出した", version, "https://x/pull/9", store_kind, row)
    with store.transaction(st) as conn:
        plan.record_release(conn, pid, [sent["request"]], answer)
    with monkeypatch.context() as m:
        m.setattr(branch_strategy, "load", lambda _root: pytest.fail("回答を受け取る時点の設定を読まない"))
        assert gate.take_reply(st, tid, {})["status"] == "ok"
    return tid


@pytest.mark.parametrize(
    ("found", "want"),
    [
        (_strategy("none"), ("none", ROW)),
        (_strategy("plugin_json"), ("versioned", None)),
        (command.FactUnknown("読めない"), ("unknown", None)),
    ],
)
def test_the_organizer_records_the_delivery_from_the_directory_it_released_from(monkeypatch, tmp_path, found, want):
    # ndf lanes release は打った作業ディレクトリの設定から決める（Git の保存先の位置から設定の場所を逆算しない）
    seen = []

    def strategy(cwd):
        seen.append(cwd)
        if isinstance(found, Exception):
            raise found
        return found

    monkeypatch.setattr(command, "strategy", strategy)
    a = argparse.Namespace(result=plan.RELEASED)
    plan_cli._read_delivered(a, tmp_path)
    assert a.delivered == want and seen == [tmp_path]


def test_the_organizers_approval_records_the_delivery_and_the_store_kind_without_a_version_number(st, lane_sprint, flow, monkeypatch):
    tid = _organizer_released(st, lane_sprint, flow, monkeypatch, _strategy("none"))
    v = run.read(st, tid)
    out = v.events[-1].draft.payload
    assert out["outputs"]["product_version"] == DIST and out["outputs"]["delivery"] == ROW and out["release_store"] == "none"
    assert run.released_answer(run.StageAnswers(v, "デプロイ")) == worker_kinds.Recorded(DIST, ROW, "none")


@pytest.mark.parametrize(
    ("strategy", "store_kind"),
    [
        (_strategy("plugin_json"), "versioned"),
        (_strategy("none", rows=()), "none"),
        (_strategy("none", rows=(ROW, {**ROW, "target": "別"})), "none"),
        (_strategy("none", rows=({**ROW, "target": ""},)), "none"),
        (branch_strategy.StrategyError("読めない"), "unknown"),
    ],
)
def test_the_delivery_is_not_recorded_when_it_is_not_one_row(st, lane_sprint, flow, monkeypatch, strategy, store_kind):
    # バージョン番号を持つ・本番の行が 0 か 2 つ・形に合わない・設定を読めない、のどれでも回答は書かれ、届け先だけが無い
    tid = _organizer_released(st, lane_sprint, flow, monkeypatch, strategy, "11.0.0" if store_kind == "versioned" else DIST)
    out = run.read(st, tid).events[-1].draft.payload
    assert "delivery" not in out["outputs"] and out["release_store"] == store_kind


def _deploy_env(flow_env_values, capsys, launched, ran):
    """デプロイの工程のステップ release を、記録済みの値を書いた values.json と ndf answer work で流す偽の作業（worker は起動しない）。"""

    def invoker(r, cwd, work_dir, answer):
        if r.step != "release":
            return gate_lanes.ok_result(r, flow_env_values)
        work_dir.mkdir(parents=True, exist_ok=True)
        ran.append(r.released())
        worker_kinds.write_values(work_dir, "release", {"repo": str(cwd)}, r.inputs, (True, False), r.released())
        code = entry._cmd_work(["--state-dir", str(work_dir), "release"], lambda exe, argv: launched.append(argv))
        out = last_result(capsys.readouterr().out)
        assert code == 0 and out["status"] == "ok", out
        return invoke.finished(r, result.result("plan", "ok", "release を終えた", outputs=out["outputs"]))

    return invoker


def test_the_deploy_stage_ends_with_the_recorded_value_and_launches_no_worker(st, lane_sprint, flow, monkeypatch, capsys, env):
    # #4513 の受け入れ条件 1・2: 判断の求めで止まらずに工程が終わり、product_version が記録した値のまま。worker を起動しない
    tid = _organizer_released(st, lane_sprint, flow, monkeypatch, _strategy("none"))
    monkeypatch.setattr(entry, "_strategy_at", lambda _w: pytest.fail("承認の時点の種類があるので作業の時点の設定を読まない"))
    launched: list = []
    ran: list = []
    values = gate_lanes.values(flow.repo, "sprint/s1")
    deploy = run.Env(**{**env.__dict__, "invoker": _deploy_env(values, capsys, launched, ran)})
    for _ in range(4):
        flow.turn(tid, deploy)
    v = run.read(st, tid)
    assert launched == [] and ran == [worker_kinds.Recorded(DIST, ROW, "none")]
    assert v.context()["product_version"] == DIST and v.context()["delivery"] == ROW
    assert any(e.draft.kind == "finished" and e.draft.row_key == "デプロイ" for e in v.events)


def test_the_released_reader_is_called_once_per_step(st, lane_sprint, flow, monkeypatch):
    # 記録済みの値を求める走査は 1 回のプランの呼び出しで 1 回だけ（prepare と plan_path の両方が呼んでも）
    tid = _organizer_released(st, lane_sprint, flow, monkeypatch, _strategy("none"))
    calls = []
    real = run.released_answer
    monkeypatch.setattr(run, "released_answer", lambda answers: calls.append(1) or real(answers))
    reader = run._released_reader(run.StageAnswers(run.read(st, tid), "デプロイ"))
    assert reader() == reader() == worker_kinds.Recorded(DIST, ROW, "none") and calls == [1]


def test_an_approval_without_the_value_fails_with_the_names_and_is_not_relaunched(st, new_table, flow, env):
    # #4513 の受け入れ条件 6・7: 承認の後に値が足りなければ、名前と worker の理由を示して失敗し、next で打ち直さない
    tid = new_table()
    q = _at_release(st, tid, flow)
    gate.answer(st, tid, gate.Answer(q.id, "approved", "出してよい", BY, "k-release"))
    calls: list = []
    waited = "ステップ release が承認ゲートで止まった: 作業 release の worker が判断を求めた: バージョンを返せない"
    values = gate_lanes.values(flow.repo, "sprint/s1")

    def invoker(r, cwd, work_dir, answer):
        if r.step != "release":
            return gate_lanes.ok_result(r, values)
        calls.append(r.step)
        return invoke.finished(r, result.result("plan", "ok", "最後の承認ゲートが承認された", metrics={"waited": waited}))

    deploy = run.Env(**{**env.__dict__, "invoker": invoker})
    for _ in range(3):
        flow.turn(tid, deploy)
    (failed,) = [e for e in run.read(st, tid).events if e.draft.kind == "failed"]
    detail = failed.draft.payload["cause"]["detail"]
    assert "足りない出力: product_version" in detail and "バージョンを返せない" in detail and "ndf progress retry" in detail
    flow.turn(tid, deploy)
    assert calls == ["release"]


@pytest.mark.parametrize(
    ("reply", "want"),
    [
        ({"store": "none", "delivery": ROW}, ("none", ROW)),
        ({"store": "none", "delivery": {**ROW, "channel": "base"}}, ("none", None)),
        ({"store": "versioned", "delivery": ROW}, ("versioned", None)),
        ({"store": "どれでもない", "delivery": ROW}, (None, None)),
        ({"delivery": ROW}, (None, None)),
        # まとめの PR で入った回答は worker を起動しないので、版数を持つ設定でも記録した届け先を使う（#5119 の r3-3）
        ({"store": "versioned", "delivery": {**ROW, "kind": "auto"}, "bundle": 900}, ("versioned", {**ROW, "kind": "auto"})),
        ({"store": "none", "delivery": {**ROW, "kind": "auto"}, "bundle": 900}, ("none", {**ROW, "kind": "auto"})),
        ({"store": "unknown", "delivery": {**ROW, "kind": "auto"}, "bundle": 900}, ("unknown", None)),
        # ただしマージで届いたと言えない手動の行は、まとめの PR の届け先にしない（r4-4）
        ({"store": "versioned", "delivery": ROW, "bundle": 900}, ("versioned", None)),
        ({"store": "none", "delivery": ROW, "bundle": 900}, ("none", None)),
        # branch を明示した行も、オーガナイザーが確認した届け先として申告どおり記録する（PR 5212 の r10-3）。本番でないブランチの行を
        # 返さないのは書き手の確認（計画は records --landed がマージ先で選ぶ。r5-4）で、回答を読む側は照らし直さない
        ({"store": "none", "delivery": {**PREVIEW, "branch": "main"}, "bundle": 900}, ("none", {**PREVIEW, "branch": "main"})),
        ({"store": "none", "delivery": {**PREVIEW, "branch": "preview"}, "bundle": 900}, ("none", {**PREVIEW, "branch": "preview"})),
    ],
)
def test_the_recorded_delivery_is_kept_only_when_it_reaches_production(reply, want):
    # 外のオーガナイザーがベースブランチ向けの行を書いても、リリースの実績にしない
    assert release._recorded_where({"result": "released", **reply}) == want


# --- 現状固定（I-003 の前に take_reply が承認・却下ごとに answer へ渡す出力と保存先を固定する） -----------------------


def _replied(st, new_table, flow, tmp_path, monkeypatch, reply):
    """外のオーガナイザーの回答ファイルに `reply` を置いて take_reply を通し、answer へ渡った Answer を返す（書き込みはしない）。"""
    tid = new_table()
    q = _now_at_release(st, tid, flow)
    env = {**ORG_ENV, "NDF_ORGANIZER_DIR": str(tmp_path / "org")}
    gate.request_release(st, run.read(st, tid), q, env)
    answers = tmp_path / "org" / "answers"
    answers.mkdir(parents=True, exist_ok=True)
    (answers / f"{gate.request_id(q)}.json").write_text(json.dumps(reply))
    given = []
    monkeypatch.setattr(release, "answer", lambda _st, _tid, a, _observe, _post: given.append(a) or {"status": "ok"})
    assert release.take_reply(st, tid, env) == {"status": "ok"}
    (a,) = given
    return a


FULL = {"version": DIST, "release": "https://x/pull/9", "store": "none", "delivery": ROW}


def test_current_an_approval_carries_the_version_the_record_pr_the_delivery_and_the_store(st, new_table, flow, tmp_path, monkeypatch):
    a = _replied(st, new_table, flow, tmp_path, monkeypatch, {"result": "released", **FULL})
    assert a.value == run.APPROVED and a.by == "organizer"
    assert a.outputs == {"product_version": DIST, "release_pr": "https://x/pull/9", "delivery": ROW}
    assert a.release_store == "none"


def test_5119_an_external_bundle_approval_carries_the_delivery_with_an_explicit_branch(st, new_table, flow, tmp_path, monkeypatch):
    """外のオーガナイザーの回答のファイルが返した、明示したブランチの届け先も、確認済みとしてそのまま出力へ写す（PR 5212 の r10-3）。"""
    row = {**PREVIEW, "branch": "main"}
    reply = {"result": "released", "version": "11.0.0", "bundle": 900, "store": "none", "delivery": row}
    a = _replied(st, new_table, flow, tmp_path, monkeypatch, reply)
    assert a.outputs == {"product_version": "11.0.0", "release_bundle": "900", "delivery": row} and a.release_store == "none"


def test_current_a_rejection_carries_no_outputs_and_no_store_even_with_them_in_the_reply(st, new_table, flow, tmp_path, monkeypatch):
    a = _replied(st, new_table, flow, tmp_path, monkeypatch, {"result": "rejected", **FULL})
    assert a.value == run.REJECTED and a.outputs == {} and a.release_store is None


def test_current_an_approval_without_the_record_pr_carries_the_version_and_the_store_alone(st, new_table, flow, tmp_path, monkeypatch):
    # 値の無いキーは書かず、届け先は種類が none でなければ残らない
    reply = {"result": "released", "version": "11.0.0", "release": None, "store": "versioned", "delivery": ROW}
    a = _replied(st, new_table, flow, tmp_path, monkeypatch, reply)
    assert a.outputs == {"product_version": "11.0.0"} and a.release_store == "versioned"


def test_current_an_approval_with_an_unknown_store_carries_the_version_without_the_delivery(st, new_table, flow, tmp_path, monkeypatch):
    a = _replied(st, new_table, flow, tmp_path, monkeypatch, {"result": "released", **FULL, "store": "どれでもない"})
    assert a.outputs == {"product_version": DIST, "release_pr": "https://x/pull/9"} and a.release_store is None


def test_current_an_approval_writes_the_outputs_and_the_store_in_one_recorded_event(st, new_table, flow, tmp_path):
    tid = new_table()
    q = _now_at_release(st, tid, flow)
    env = {**ORG_ENV, "NDF_ORGANIZER_DIR": str(tmp_path / "org")}
    gate.request_release(st, run.read(st, tid), q, env)
    (tmp_path / "org" / "answers").mkdir()
    (tmp_path / "org" / "answers" / f"{gate.request_id(q)}.json").write_text(json.dumps({"result": "released", **FULL}))
    assert gate.take_reply(st, tid, env)["status"] == "ok"
    v = run.read(st, tid)
    assert [e.draft.kind for e in v.events][-2:] == ["answered", "outputs_recorded"]
    payload = v.events[-1].draft.payload
    assert payload["release_store"] == "none" and payload["outputs"]["delivery"] == ROW
    assert v.context()["product_version"] == DIST and v.context()["release_pr"] == "https://x/pull/9"


def test_5119_a_bundle_approval_writes_the_bundle_pr_without_the_record_pr_into_the_context(st, new_table, flow, tmp_path):
    """まとめの PR で入った回答は `release_pr` を置かず、まとめの PR の番号を `release_bundle` に置く（決定 5）。"""
    tid = new_table()
    q = _now_at_release(st, tid, flow)
    env = {**ORG_ENV, "NDF_ORGANIZER_DIR": str(tmp_path / "org")}
    gate.request_release(st, run.read(st, tid), q, env)
    (tmp_path / "org" / "answers").mkdir()
    reply = {"result": "released", "version": "11.0.0", "bundle": 900, "store": "versioned"}
    (tmp_path / "org" / "answers" / f"{gate.request_id(q)}.json").write_text(json.dumps(reply))
    assert gate.take_reply(st, tid, env)["status"] == "ok"
    context = run.read(st, tid).context()
    assert context["release_bundle"] == "900" and "release_pr" not in context
    assert run_view.unrecorded_release(context)


# --- ターンを終える合図（#5350 の決定 4） ---------------------------------------------------------------


def _presented(st, tid, flow, monkeypatch, env):
    """リリース承認ゲートまで流し、`env` の下で `ndf progress next` と同じく提示した結果と質問を返す。"""
    for name in ("NDF_ORGANIZER_DIR", "NDF_ORGANIZER_LANE", "NDF_VERSION"):
        monkeypatch.delenv(name, raising=False)
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    q = _at_release(st, tid, flow)
    v = run.read(st, tid)
    return gate.present(st, tid, flow.repo, run.report(v, run.decide(v)), lambda _q, **_: gate.Target(head="h1")), q


def test_5350_a_release_gate_sent_to_the_plan_adds_the_turn_end_signal_to_the_summary_only(st, lane_sprint, flow, monkeypatch):
    """条件 2: 計画へリクエストを出したときだけ、要約の末尾に合図がある。質問の文（`gate_summary`）は変えない。"""
    _pid, tid = lane_sprint()
    out, q = _presented(st, tid, flow, monkeypatch, {})
    assert out["metrics"]["release_request"]["kind"] == "plan" and out["status"] == "gate"
    assert out["summary"].endswith(TURN_END) and out["summary"].startswith(asking.gate_summary(q))
    assert TURN_END not in asking.gate_summary(gate.waiting(run.read(st, tid))) and set(out["routes"]) == set(asking.routes(q))


@pytest.mark.parametrize("to_file", [True, False], ids=["file", "nowhere"])
def test_5350_a_release_gate_sent_to_a_file_or_nowhere_has_no_turn_end_signal(st, new_table, flow, monkeypatch, tmp_path, to_file):
    """条件 2 の補足: 外のオーガナイザーへファイルで出したときと、出し先が無いときは起動し直す主体が無いので足さない。"""
    env = {"NDF_ORGANIZER_DIR": str(tmp_path / "org"), "NDF_ORGANIZER_LANE": "a", "NDF_VERSION": "11.0.0"} if to_file else {}
    out, q = _presented(st, new_table(), flow, monkeypatch, env)
    sent = out["metrics"].get("release_request")
    assert (sent["kind"] == "file" if to_file else sent is None) and out["summary"] == asking.gate_summary(q)
