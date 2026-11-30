"""レーンのステートマシン（#3097 の受け入れ条件 1・2・3・5、P3-1、3346-5）。

DB を使うテストは `opened`（SQLite と PostgreSQL の両方）で流す。計画は `plan.create_plan` で作る。
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from ndf.progress import lane, model, plan, store
from ndf.progress.lane import fold, rules
from plan_decls import REPO
from plan_decls import decl as _decl
from plan_decls import doc as _doc


def _create(st, doc, start=True):
    with store.transaction(st) as conn:
        return plan.create_plan(conn, REPO, doc, start)


def _rows(st, pid):
    with store.transaction(st) as conn:
        return lane.read_view(conn, pid)


def _sprint(st, pid, lane_name, name):
    """レーンのステートマシンを親に持つスプリントのステートマシン（工程の行は持たない）。"""
    with store.transaction(st) as conn:
        view, _ = lane.read_plan(conn, pid)
        return store.create_machine(conn, ("sprint", REPO, name), view.lanes[lane_name].machine_id, None, [])


def _start(st, pid, lane_name, key, name):
    sid = _sprint(st, pid, lane_name, name)
    with store.transaction(st) as conn:
        warnings = lane.start_row(conn, pid, lane_name, key, sid)
    return sid, warnings


# --- 作成と計画の決まり --------------------------------------------------------------------------


def test_plan_and_lane_tables_hold_lanes_and_the_first_order(opened):
    pid = _create(opened, _doc(_decl("a", [[1], [2]]), _decl("b", [[3]], touches=("src/b",), after=("a/r1",))))
    view, rows = _rows(opened, pid)
    assert view.state == "running" and list(view.lanes) == ["a", "b"]
    assert [(r.key, r.state, sorted(r.issues())) for r in rows["a"]] == [("r1", "pending", [1]), ("r2", "pending", [2])]
    assert view.lanes["b"].after == ("a/r1",)
    assert lane.wakeable_lanes(view, rows) == [("a", "r1")]
    # スプリント実行計画を使わない計画の事象は、#4550 で足した欄を持たず、空として読む
    assert (view.source, view.lanes["a"].sprint_plan, view.lanes["a"].goal, rows["a"][0].work, rows["a"][0].touches) == (None,) * 5


@pytest.mark.parametrize(
    ("doc", "rule"),
    [
        (_doc(_decl("a", [[1]]), _decl("b", [[1]], touches=("src/b",))), "I19"),
        (_doc(_decl("a", [[1]], after=("b",)), _decl("b", [[2]], touches=("src/b",), after=("a",))), "I21"),
        # b は a の r1 の後に動くが、a の r2 と同時に動き得て、触る場所が重なる
        (_doc(_decl("a", [[1], [2]]), _decl("b", [[3]], after=("a/r1",))), "I13"),
    ],
)
def test_creation_that_breaks_a_cross_lane_rule_leaves_nothing(opened, doc, rule, refused):
    reason = refused(opened, lambda conn: plan.create_plan(conn, REPO, doc, True))
    assert rule in reason
    with store.transaction(opened) as conn:
        assert store.read_machine(conn, plan.plan_id(REPO, "p6")) is None


def test_lanes_waiting_on_after_are_not_counted_against_any_limit(opened):
    # #3989 の受け入れ条件 4: after で直列にした未着手のレーン 3 本は、上限 1 のマシンでも計画を作れる（I20 は無い）
    lanes = [_decl("a", [[1]]), _decl("b", [[2]], after=("a",)), _decl("c", [[3]], after=("b",))]
    pid = _create(opened, _doc(*lanes))
    view, rows = _rows(opened, pid)
    assert list(view.lanes) == ["a", "b", "c"] and lane.plan_errors(view, rows) == []


def test_rows_ordered_by_after_may_touch_the_same_location(opened):
    # b は a の全行の後に動くので、同じ場所を触ってよい（I13 は同時に動き得る組だけを見る）
    pid = _create(opened, _doc(_decl("a", [[1], [2]]), _decl("b", [[3]], after=("a",))))
    view, rows = _rows(opened, pid)
    assert lane.plan_errors(view, rows) == []


# --- スプリントの開始と終わり（受け入れ条件 2） ---------------------------------------------------


def test_sprint_end_completes_the_row_and_returns_the_next_row_of_the_same_lane(opened):
    pid = _create(opened, _doc(_decl("a", [[1], [2]]), _decl("b", [[3]], touches=("src/b",), after=("a/r1",))))
    sid, _ = _start(opened, pid, "a", "r1", "s1")
    view, rows = _rows(opened, pid)
    assert rows["a"][0].state == "running" and rows["a"][0].sprint_id == sid
    assert lane.wakeable_lanes(view, rows) == []

    with store.transaction(opened) as conn:
        nxt = lane.end_row(conn, sid, "completed", "workflow")
    assert nxt == {"lane": "a", "row": "r2", "input": {"kind": "sprint", "issues": [2]}, "waiting_after": []}
    view, rows = _rows(opened, pid)
    assert rows["a"][0].state == "completed"
    assert lane.wakeable_lanes(view, rows) == [("a", "r2"), ("b", "r1")]

    # 耐久ステップの流し直しで 2 度呼ばれても、row_ended は 1 度だけ残り、同じ結果を返す
    with store.transaction(opened) as conn:
        again = lane.end_row(conn, sid, "completed", "workflow")
        ended = [e for e in store.read_events(conn, view.lanes["a"].machine_id) if e.draft.kind == "row_ended"]
    assert again == nxt and len(ended) == 1


def test_sprint_outside_a_lane_has_no_row_to_end(opened):
    with store.transaction(opened) as conn:
        sid = store.create_machine(conn, ("sprint", REPO, "alone"), None, None, [])
        assert lane.end_row(conn, sid, "completed", "workflow") is None


def test_only_the_next_row_with_its_after_met_can_start(opened, refused):
    pid = _create(opened, _doc(_decl("a", [[1], [2]]), _decl("b", [[3]], touches=("src/b",), after=("a/r1",))))
    sid = _sprint(opened, pid, "a", "s2")
    assert "次に始める行でない" in refused(opened, lambda conn: lane.start_row(conn, pid, "a", "r2", sid))
    assert "after" in refused(opened, lambda conn: lane.start_row(conn, pid, "b", "r1", sid))


def test_rows_cannot_start_before_the_plan_starts(opened, refused):
    pid = _create(opened, _doc(_decl("a", [[1]])), start=False)
    sid = _sprint(opened, pid, "a", "s1")
    assert "未着手" in refused(opened, lambda conn: lane.start_row(conn, pid, "a", "r1", sid))


# --- レーンの中の組み換え（受け入れ条件 1・3） --------------------------------------------------------


def test_dropped_issues_go_to_the_next_row_of_the_same_lane(opened):
    pid = _create(opened, _doc(_decl("a", [[10, 11], [12]])))
    _start(opened, pid, "a", "r1", "s1")
    with store.transaction(opened) as conn:
        key = lane.carry_issues(conn, pid, "a", "r1", [11], "設計承認ゲートで外した")
    view, rows = _rows(opened, pid)
    assert [r.key for r in rows["a"]] == ["r1", key, "r2"]
    assert rows["a"][1].input["issues"] == [11] and rows["a"][1].state == "pending"
    assert list(view.lanes) == ["a"]  # after 付きの新しいレーンを作らない


def test_rows_are_not_placed_before_a_running_row(opened, refused):
    pid = _create(opened, _doc(_decl("a", [[1], [2]])))
    _start(opened, pid, "a", "r1", "s1")
    change = lane.RowChange("conductor", "前へ", 0)
    reason = refused(opened, lambda conn: lane.add_row(conn, pid, "a", {"kind": "sprint", "issues": [5]}, change))
    assert "I12a" in reason
    reason = refused(opened, lambda conn: lane.move_row(conn, pid, "a", "r2", change))
    assert "I12a" in reason


def test_running_rows_cannot_be_cancelled_by_the_order(opened, refused):
    pid = _create(opened, _doc(_decl("a", [[1]])))
    _start(opened, pid, "a", "r1", "s1")
    reason = refused(opened, lambda conn: lane.cancel_row(conn, pid, "a", "r1", lane.RowChange("conductor", "やめる")))
    assert "実行中" in reason


def test_a_row_another_lane_waits_for_is_kept_in_place(opened, refused):
    pid = _create(opened, _doc(_decl("a", [[1], [2], [3]]), _decl("b", [[4]], touches=("src/b",), after=("a/r2",))))
    change = lane.RowChange("conductor", "後ろへ", 2)
    assert "I18" in refused(opened, lambda conn: lane.move_row(conn, pid, "a", "r2", change))
    assert "I18" in refused(opened, lambda conn: lane.cancel_row(conn, pid, "a", "r2", lane.RowChange("conductor", "やめる")))
    with store.transaction(opened) as conn:
        lane.cancel_row(conn, pid, "a", "r3", lane.RowChange("conductor", "要らなくなった"))
    _, rows = _rows(opened, pid)
    assert [r.state for r in rows["a"]] == ["pending", "pending", "cancelled"]


def test_adding_an_issue_that_another_lane_has_is_refused(opened, refused):
    pid = _create(opened, _doc(_decl("a", [[1]]), _decl("b", [[2]], touches=("src/b",))))
    inp = {"kind": "sprint", "issues": [2]}
    reason = refused(opened, lambda conn: lane.add_row(conn, pid, "a", inp, lane.RowChange("conductor", "足す")))
    assert "I19" in reason


# --- 書き手（受け入れ条件 5） ------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("level", "kind", "actor"),
    [
        ("plan", "lane_added", "conductor"),
        ("plan", "plan_cancelled", "durable"),
        ("plan", "plan_completed", "organizer"),
        ("lane", "row_started", "organizer"),
        ("lane", "row_answered", "conductor"),
        ("lane", "row_ended", "organizer"),
        # 進行管理の事象（#4304）。定義に無い書き込み元は断る
        ("plan", "request_answered", "workflow"),
        ("plan", "answer_delivered", "organizer"),
        ("plan", "release_recorded", "organizer"),
        ("plan", "touches_released", "conductor"),
        ("plan", "touches_restored", "organizer"),
        ("plan", "lane_decided", "organizer"),
        ("plan", "release_assembly_started", "keeper"),
        ("plan", "release_dispatched", "organizer"),
        ("plan", "lane_changed", "keeper"),
        ("plan", "request_closed", "keeper"),
        ("lane", "row_answered", "keeper"),
    ],
)
def test_each_table_is_written_only_by_its_actors(level, kind, actor):
    with pytest.raises(model.Refused):
        model.check_writer(level, kind, actor)


# --- 形の番号（P3-1） ------------------------------------------------------------------------------


def test_lane_start_stops_when_the_recorded_format_differs(opened, monkeypatch):
    pid = _create(opened, _doc(_decl("a", [[1]])))
    sid = _sprint(opened, pid, "a", "s1")
    mine = lane.current_formats()
    monkeypatch.setattr(lane, "current_formats", lambda: {**mine, "format": mine["format"] + 1})
    with pytest.raises(lane.FormatMismatch), store.transaction(opened) as conn:
        lane.start_row(conn, pid, "a", "r1", sid)
    _, rows = _rows(opened, pid)
    assert rows["a"][0].state == "pending"


def test_only_the_ndf_version_differs_so_the_lane_starts_with_a_warning(opened, monkeypatch):
    pid = _create(opened, _doc(_decl("a", [[1]])))
    monkeypatch.setattr(lane, "ndf_version", lambda: "0.0.0-other")
    sid, warnings = _start(opened, pid, "a", "r1", "s1")
    assert len(warnings) == 1 and "0.0.0-other" in warnings[0]
    with store.transaction(opened) as conn:
        view, _ = lane.read_plan(conn, pid)
        started = [e for e in store.read_events(conn, view.lanes["a"].machine_id) if e.draft.kind == "row_started"]
    assert started[0].draft.payload["ndf_version_mismatch"]["self"] == "0.0.0-other"
    assert started[0].draft.payload["sprint_id"] == sid


# --- 回答の後の next（3346-5） -----------------------------------------------------------------------


def test_answer_without_a_following_next_is_read_as_a_stall(opened):
    pid = _create(opened, _doc(_decl("a", [[1]])))
    sid, _ = _start(opened, pid, "a", "r1", "s1")
    with store.transaction(opened) as conn:
        lane.record_answer(conn, sid, {"answer": "approved"})
    _, rows = _rows(opened, pid)
    assert rows["a"][0].awaiting_next

    later = datetime.now(UTC) + timedelta(seconds=plan.answer_next_grace() + 60)
    with store.transaction(opened) as conn:
        out = plan.status(conn, pid, later)
    waiting = out["items"][0]["rows"][0]["awaiting_next"]
    assert waiting["stalled"] and waiting["actor"] == "conductor"
    assert waiting["next"]["argv"][1:] == ["progress", "next", sid]
    assert out["metrics"]["stalled"] == 1 and len(out["warnings"]) == 1

    with store.transaction(opened) as conn:
        lane.record_resumed(conn, sid, "conductor")
        out = plan.status(conn, pid, later)
    assert "awaiting_next" not in out["items"][0]["rows"][0] and "warnings" not in out


def test_answer_just_recorded_is_not_yet_a_stall(opened):
    pid = _create(opened, _doc(_decl("a", [[1]])))
    sid, _ = _start(opened, pid, "a", "r1", "s1")
    with store.transaction(opened) as conn:
        lane.record_answer(conn, sid, {"answer": "approved"})
        out = plan.status(conn, pid, datetime.now(UTC))
    assert out["items"][0]["rows"][0]["awaiting_next"]["stalled"] is False and "warnings" not in out


# --- 純粋な判定 ------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("x", "y", "hit"),
    [
        ("src/a", "src/a/b.py", True),
        ("src/a/", "src/a", True),
        ("src/*.py", "src/x.py", True),
        ("src/a", "src/ab", False),
        ("src/*/foo.py", "src/bar/*.py", True),
        ("docs/*.md", "src/*.py", False),
    ],
)
def test_touch_hit(x, y, hit):
    assert lane.touch_hit(x, y) is hit


# --- 触る場所の重なり（I13）の現状固定（リファクタリングの前に今の出力を記録する） -----------------------


def _spec(name, touches=("src/a",), after=(), repo=None):
    return lane.LaneSpec(name=name, machine_id=f"t-{name}", kind="sprint", touches=tuple(touches), after=tuple(after), repo=repo)


def _view(*specs, repo=None):
    lanes = {s.name: s for s in specs}
    return lane.PlanView(machine_id="p", name="p6", state="running", rules=(), formats={}, ndf_version=None, lanes=lanes, repo=repo)


def _lane_rows(*states):
    return [lane.LaneRow(key=f"r{i + 1}", input={"kind": "sprint", "issues": []}, state=s) for i, s in enumerate(states)]


@pytest.mark.parametrize(
    ("view", "rows", "errors"),
    [
        # 同時に動き得る組をすべて並べ、重なる触る場所は整列して並べる
        (
            _view(_spec("a", ("src/a", "src/c/*.py")), _spec("b", ("src/a/x.py", "src/c/y.py"))),
            {"a": _lane_rows("pending", "pending"), "b": _lane_rows("pending")},
            ["同時に動き得る行 a/r1・b/r1, a/r2・b/r1 の触る場所が重なる（I13）: src/a・src/a/x.py, src/c/*.py・src/c/y.py"],
        ),
        # 別のリポジトリのレーンどうしは重ならない
        (_view(_spec("a"), _spec("b", repo="x")), {"a": _lane_rows("pending"), "b": _lane_rows("pending")}, []),
        # repo を書かないレーンは計画のリポジトリで動くので、計画のリポジトリを書いたレーンと重なる
        (
            _view(_spec("a"), _spec("b", repo="x"), repo="x"),
            {"a": _lane_rows("pending"), "b": _lane_rows("pending")},
            ["同時に動き得る行 a/r1・b/r1 の触る場所が重なる（I13）: src/a・src/a"],
        ),
        # 触る場所が重ならない
        (_view(_spec("a"), _spec("b", ("src/b",))), {"a": _lane_rows("pending"), "b": _lane_rows("pending")}, []),
        # 終わった行は組に入らない
        (
            _view(_spec("a"), _spec("b")),
            {"a": _lane_rows("completed", "running"), "b": _lane_rows("cancelled", "pending")},
            ["同時に動き得る行 a/r2・b/r2 の触る場所が重なる（I13）: src/a・src/a"],
        ),
        # 終わったレーンは数えない
        (_view(_spec("a"), _spec("b")), {"a": _lane_rows("completed"), "b": _lane_rows("pending")}, []),
        # 行を指す after より後ろの行は、後のレーンと同時に動き得る
        (
            _view(_spec("a"), _spec("b", after=("a/r2",))),
            {"a": _lane_rows("pending", "pending", "pending"), "b": _lane_rows("pending", "pending")},
            ["同時に動き得る行 a/r3・b/r1, a/r3・b/r2 の触る場所が重なる（I13）: src/a・src/a"],
        ),
        # 前後は向きによらない（a が b の全行の後）
        (_view(_spec("a", after=("b",)), _spec("b")), {"a": _lane_rows("pending"), "b": _lane_rows("pending", "pending")}, []),
        # レーン全体を指す after の後続が始まった後で先行に足した行は、始まった後続の行と同時に動き得る。
        # 後続のまだ始まっていない行は、足した行の後に始まる
        (
            _view(_spec("a"), _spec("b", after=("a",))),
            {"a": _lane_rows("completed", "pending"), "b": _lane_rows("running", "pending")},
            ["同時に動き得る行 a/r2・b/r1 の触る場所が重なる（I13）: src/a・src/a"],
        ),
        # 後続がまだ始まっていなければ、先行に足した行の後に始まる
        (_view(_spec("a"), _spec("b", after=("a",))), {"a": _lane_rows("completed", "pending"), "b": _lane_rows("pending")}, []),
        # レーンの組ごとに 1 件ずつ、計画の並びの順に出す
        (
            _view(_spec("a"), _spec("b"), _spec("c")),
            {"a": _lane_rows("pending"), "b": _lane_rows("pending"), "c": _lane_rows("pending")},
            [
                "同時に動き得る行 a/r1・b/r1 の触る場所が重なる（I13）: src/a・src/a",
                "同時に動き得る行 a/r1・c/r1 の触る場所が重なる（I13）: src/a・src/a",
                "同時に動き得る行 b/r1・c/r1 の触る場所が重なる（I13）: src/a・src/a",
            ],
        ),
    ],
)
def test_touch_overlap_errors_as_they_are_now(view, rows, errors):
    assert lane.plan_errors(view, rows) == errors


# --- 行の前後の鎖（レーンの中の並びと after）の現状固定 ------------------------------------------------


@pytest.mark.parametrize(
    ("view", "rows", "errors"),
    [
        # 鎖は after をたどって伝わる（c は b の後、b は a/r1 の後）。a/r2 は c と同時に動き得る
        (
            _view(_spec("a"), _spec("b", ("src/b",), after=("a/r1",)), _spec("c", after=("b",))),
            {"a": _lane_rows("pending", "pending"), "b": _lane_rows("pending"), "c": _lane_rows("pending")},
            ["同時に動き得る行 a/r2・c/r1 の触る場所が重なる（I13）: src/a・src/a"],
        ),
        # レーンを指す after はそのレーンの最後の行の後につなぐ
        (
            _view(_spec("a"), _spec("b", ("src/b",), after=("a",)), _spec("c", after=("b",))),
            {"a": _lane_rows("pending", "pending"), "b": _lane_rows("pending"), "c": _lane_rows("pending")},
            [],
        ),
        # 間のレーンに行が無いと、鎖はそこで切れる（現状の振る舞い。間のレーンの後の行は前のレーンと同時に動き得ると読む）
        (
            _view(_spec("a"), _spec("b", ("src/b",), after=("a",)), _spec("c", after=("b",))),
            {"a": _lane_rows("pending"), "b": [], "c": _lane_rows("pending")},
            ["同時に動き得る行 a/r1・c/r1 の触る場所が重なる（I13）: src/a・src/a"],
        ),
        # 間のレーンの行が渡されないときも同じ
        (
            _view(_spec("a"), _spec("b", ("src/b",), after=("a",)), _spec("c", after=("b",))),
            {"a": _lane_rows("pending"), "c": _lane_rows("pending")},
            ["同時に動き得る行 a/r1・c/r1 の触る場所が重なる（I13）: src/a・src/a"],
        ),
        # after を複数持つレーンは、それぞれの後につなぐ
        (
            _view(_spec("a"), _spec("b", ("src/b",)), _spec("c", after=("a", "b"))),
            {"a": _lane_rows("pending"), "b": _lane_rows("pending"), "c": _lane_rows("pending")},
            [],
        ),
        # 終わった行も鎖のセクションになる（a/r1 は完了でも b はその後で、a/r2 とは同時に動き得る）
        (
            _view(_spec("a"), _spec("b", after=("a/r1",))),
            {"a": _lane_rows("completed", "pending"), "b": _lane_rows("pending")},
            ["同時に動き得る行 a/r2・b/r1 の触る場所が重なる（I13）: src/a・src/a"],
        ),
        # 計画に無いレーンの行は鎖に入っても組には入らない
        (
            _view(_spec("a"), _spec("b")),
            {"a": _lane_rows("pending"), "b": _lane_rows("pending"), "z": _lane_rows("pending")},
            ["同時に動き得る行 a/r1・b/r1 の触る場所が重なる（I13）: src/a・src/a"],
        ),
    ],
)
def test_row_order_chain_as_it_is_now(view, rows, errors):
    assert lane.plan_errors(view, rows) == errors


# --- 触る場所の比較の回数（#4550: 旧い形の行だけのレーンでは、レーンの組につき 1 回だけ比べる） ----------------


def _counted(monkeypatch, name):
    """`rules` の関数 `name` の呼び出しを数える（振る舞いは元の関数のまま）。"""
    calls = []
    real = getattr(rules, name)
    monkeypatch.setattr(rules, name, lambda *a: calls.append(a) or real(*a))
    return calls


@pytest.mark.parametrize(("touches", "concurrent"), [(("src/a",), 9), (("src/b",), 0)], ids=["overlap", "apart"])
def test_old_rows_compare_touches_once_per_lane_pair(monkeypatch, touches, concurrent):
    hits, pairs = _counted(monkeypatch, "_touch_hits"), _counted(monkeypatch, "_concurrent")
    rows = {"a": _lane_rows("pending", "pending", "pending"), "b": _lane_rows("pending", "pending", "pending")}
    lane.plan_errors(_view(_spec("a"), _spec("b", touches)), rows)
    assert (len(hits), len(pairs)) == (1, concurrent)


# --- I13 を行の触る場所で判定する（#4550: 作業から作った行は作業の触る場所で比べる） -------------------------------


def _work_row(key, work, touches, state="pending"):
    return lane.LaneRow(key=key, input={"kind": "sprint", "issues": []}, state=state, work=work, touches=tuple(touches))


@pytest.mark.parametrize(
    ("b_touches", "errors"),
    [(("docs/",), []), (("src/",), ["同時に動き得る行 a/r2・b/r1 の触る場所が重なる（I13）: src/・src/"])],
    ids=["b-touches-docs", "b-touches-src"],
)
def test_rows_made_from_works_compare_the_touches_of_their_works(b_touches, errors):
    # 設計書の例: A1 が docs/、A2 が src/ を触り、B は A1 の後に動く。B と同時に動き得るのは A2 だけ
    view = _view(_spec("a", ("docs/", "src/")), _spec("b", b_touches, after=("a/r1",)))
    rows = {"a": [_work_row("r1", "a1", ("docs/",)), _work_row("r2", "a2", ("src/",))], "b": _lane_rows("pending")}
    assert lane.plan_errors(view, rows) == errors


def test_a_row_added_to_a_lane_of_works_compares_the_touches_of_the_lane():
    # row add で足した行は作業を持たないので、レーンの touches（docs/・src/）で比べる
    view = _view(_spec("a", ("docs/", "src/")), _spec("b", ("src/",), after=("a/r1",)))
    added = lane.LaneRow(key="r2", input={"kind": "sprint", "issues": []}, state="pending")
    rows = {"a": [_work_row("r1", "a1", ("docs/",)), added], "b": _lane_rows("pending")}
    assert lane.plan_errors(view, rows) == ["同時に動き得る行 a/r2・b/r1 の触る場所が重なる（I13）: src/・src/"]
    rows["a"][1] = _work_row("r2", "a2", ("docs/",))
    assert lane.plan_errors(view, rows) == []


def test_rows_of_works_compare_touches_once_per_pair_of_works(monkeypatch):
    # 比較は出どころ（作業か、レーンの touches）の組ごとに 1 回。終わった作業の行は数えない
    hits = _counted(monkeypatch, "_touch_hits")
    rows = {"a": [_work_row("r1", "a1", ("docs/",), "completed"), _work_row("r2", "a2", ("src/",))], "b": _lane_rows("pending", "pending")}
    lane.plan_errors(_view(_spec("a", ("docs/", "src/")), _spec("b", ("lib/",))), rows)
    assert len(hits) == 1


def test_touches_check_groups_each_lane_once_and_reuses_the_same_comparison_across_lane_pairs(monkeypatch):
    # 同じリポジトリの 3 レーンでも行のまとめはレーンごとに 1 回。作業が違っても触る場所が同じなら比較は 1 回にまとまり、
    # a・c と b・c の同じ触る場所の組は 1 回だけ比べて使い回す（a・b、a・c の 2 回）
    groups, hits = _counted(monkeypatch, "_origins"), _counted(monkeypatch, "_touch_hits")
    works = {n: [_work_row(f"r{i}", f"{n}{i}", ("src/x/",)) for i in (1, 2, 3)] for n in ("a", "b")}
    view = _view(_spec("a", ("src/x/",)), _spec("b", ("src/x/",), after=("a",)), _spec("c", ("lib/",), after=("b",)))
    lane.plan_errors(view, {**works, "c": _lane_rows("pending")})
    assert (len(groups), len(hits)) == (3, 2)


def test_cross_lane_writes_of_one_plan_wait_for_each_other_on_postgresql(pg_url, root):
    """PostgreSQL では、計画の決まりを確かめて書く操作が計画のキーで直列になる（別レーンへの同時の書き込みが互いを見る）。"""
    import sqlalchemy as sa

    with store.open_store(pg_url, root) as st, st.engine.connect() as first, st.engine.connect() as second:
        with first.begin():
            lane.lock_plan(first, "plan:r:p6")
            waiting = second.begin()
            second.execute(sa.text("SET LOCAL lock_timeout = '200ms'"))
            with pytest.raises(sa.exc.OperationalError, match="lock timeout"):
                lane.lock_plan(second, "plan:r:p6")
            waiting.rollback()
        # 先のトランザクションが終われば取れる
        with second.begin():
            lane.lock_plan(second, "plan:r:p6")


# --- 再開の指示（#4575 の Task 4・決定 1・不変条件 I1） ------------------------------------------------


def _recover(st, pid, actor="organizer"):
    with store.transaction(st) as conn:
        return lane.request_recovery(conn, pid, actor)


def test_4575_a_recovery_request_is_written_once_to_each_running_row(opened):
    """実行中の 3 レーンの作業に 1 件ずつ指示を書き、スプリントの ID を返す。未着手と終わった作業には書かない。"""
    pid = _create(opened, _doc(_decl("a", [[1], [2]]), _decl("b", [[3]], touches=("src/b",)), _decl("c", [[4]], touches=("src/c",))))
    sids = [_start(opened, pid, name, "r1", f"s-{name}")[0] for name in ("a", "b", "c")]
    with store.transaction(opened) as conn:
        lane.end_row(conn, sids[2], "completed", "conductor")
    assert _recover(opened, pid) == sids[:2]
    _, rows = _rows(opened, pid)
    # a の r2 は未着手、c の r1 は終わった作業
    assert [r.recovery_seq > 0 for r in rows["a"]] == [True, False]
    assert rows["b"][0].recovery_seq > 0 and rows["c"][0].recovery_seq == 0


def test_4575_a_second_recovery_request_carries_a_later_number(opened):
    pid = _create(opened, _doc(_decl("a", [[1]])))
    _start(opened, pid, "a", "r1", "s1")
    _recover(opened, pid)
    first = _rows(opened, pid)[1]["a"][0].recovery_seq
    assert _recover(opened, pid, "workflow") == [_rows(opened, pid)[1]["a"][0].sprint_id]
    assert _rows(opened, pid)[1]["a"][0].recovery_seq > first > 0


def test_4575_a_recovery_request_is_written_to_a_stopped_plan_but_not_without_running_rows(opened):
    """中止した計画でも実行中の作業へ書く。実行中の作業が無ければ何も書かず、空の並びを返す。"""
    pid = _create(opened, _doc(_decl("a", [[1], [2]])))
    assert _recover(opened, pid) == []
    sid, _ = _start(opened, pid, "a", "r1", "s1")
    with store.transaction(opened) as conn:
        plan.stop_plan(conn, pid, "放棄する")
    assert _recover(opened, pid) == [sid]
    view, rows = _rows(opened, pid)
    assert view.state == "cancelled" and rows["a"][0].recovery_seq > 0


def test_4575_a_recovery_request_on_a_row_not_running_is_refused_by_the_event_table(opened, refused):
    """不変条件 I1: 未着手の作業へ直に書くと、事象の表の検査が断る。書き手はオーガナイザーと耐久ワークフローだけ。"""
    pid = _create(opened, _doc(_decl("a", [[1]])))

    def write(conn):
        view, _ = lane.read_plan(conn, pid)
        machine = view.lanes["a"].machine_id
        last = store.read_events(conn, machine)[-1].seq
        store.append_events(conn, machine, [model.EventDraft("row_recovery_requested", "organizer", "r1")], last)

    assert refused(opened, write)
    with pytest.raises(model.Refused):
        model.check_writer("lane", "row_recovery_requested", "conductor")


def test_4575_the_fold_skips_an_unknown_event_and_keeps_the_last_recovery_number():
    """畳み込みは指示の番号を持ち、知らない種類の事象は読み飛ばす。指示の無い作業の番号は 0。"""
    at = datetime.now(UTC)

    def ev(seq, kind, state=None, payload=None):
        return model.Event(seq, at, model.EventDraft(kind, "organizer", "r1", state=state, payload=payload))

    events = [
        ev(1, "row_added", payload={"input": {"kind": "sprint", "issues": [1]}, "index": None}),
        ev(2, "row_started", "running", {"sprint_id": "s1"}),
        ev(3, "row_recovery_requested"),
        ev(4, "row_unknown_in_this_version"),
        ev(5, "row_recovery_requested"),
    ]
    assert lane.fold_lane(events[:2])[0].recovery_seq == 0
    row = lane.fold_lane(events)[0]
    assert row.recovery_seq == 5 and row.state == "running" and row.sprint_id == "s1"


def test_works_with_the_same_touches_share_one_error_with_the_paths_once():
    # 同じ触る場所を持つ作業の組が並んでも、重なるパスの一覧はレーンと触る場所の並びの組ごとに 1 回だけ載せ、作業の組は ` / ` で区切って残す
    # （https://github.com/devbasex/ai-plugins/pull/4852 のレビュー: 作業の組ごとに誤りを 1 件にすると、同じパスの一覧を繰り返して結果が大きくなる）
    view = _view(_spec("a", ("src/",)), _spec("b", ("src/",)))
    rows = {
        "a": [_work_row("r1", "a1", ("src/",)), _work_row("r2", "a2", ("src/",))],
        "b": [_work_row("r1", "b1", ("src/",)), _work_row("r2", "b2", ("src/",))],
    }
    assert lane.plan_errors(view, rows) == [
        "同時に動き得る行 a/r1・b/r1 / a/r1・b/r2 / a/r2・b/r1 / a/r2・b/r2 の触る場所が重なる（I13）: src/・src/"
    ]


def test_a_closed_request_that_has_only_the_release_is_read_as_it_is():
    """`request_closed` の payload が `release` だけの過去の記録を、閉じた理由と回答として読む（#4304 の退行テスト）。"""
    release = {"result": "released", "version": "10.28.0", "release": "https://github.com/o/r/pull/900", "batch": ["request-1"]}
    drafts = [
        model.EventDraft("created", "organizer", fold.PLAN_ROW, state="running", payload={"name": "p6", "rules": [], "formats": {}}),
        model.EventDraft(
            "request_opened", "workflow", "request-1", reason="リリースしたい", payload={"lane": "a", "body": {"kind": "release"}}
        ),
        model.EventDraft("request_closed", "organizer", "request-1", reason="出した", payload={"release": release}),
    ]
    at = datetime(2026, 11, 1, tzinfo=UTC)
    view = fold.fold_plan("m1", [model.Event(i, at, d) for i, d in enumerate(drafts, 1)])
    request = view.requests["request-1"]
    assert (request.lane, request.body, request.closed, request.release) == ("a", {"kind": "release"}, "出した", release)


def _fold_plan(*drafts):
    """計画の行とレーン a の後ろに `drafts` を書いた事象の並びを畳み込む。"""
    head = [
        model.EventDraft("created", "organizer", fold.PLAN_ROW, payload={"name": "p6", "rules": [], "formats": {}}),
        model.EventDraft("lane_added", "organizer", "a", payload={"machine_id": "m-a", "kind": "sprint", "touches": [], "after": []}),
    ]
    at = datetime(2026, 11, 1, tzinfo=UTC)
    return fold.fold_plan("m1", [model.Event(i, at, d) for i, d in enumerate([*head, *drafts], 1)])


def _opened(key, **body):
    return model.EventDraft("request_opened", "workflow", key, reason="知らせ", payload={"lane": "a", "body": body})


def _closed(key, **payload):
    return model.EventDraft("request_closed", "organizer", key, reason="閉じる", payload=payload or None)


def test_the_answer_and_the_delivery_of_a_request_are_folded():
    answer = {"result": "approved", "reason": "進める", "by": "human", "row": "r1", "sprint_id": "s1"}
    before = _fold_plan(_opened("request-1")).requests["request-1"]
    assert (before.answer, before.delivered, before.level, before.dispatched) == (None,) * 4
    request = _fold_plan(
        _opened("request-1"),
        model.EventDraft("request_answered", "organizer", "request-1", payload=answer),
        model.EventDraft("answer_delivered", "workflow", "request-1", payload={"via": "screen"}),
    ).requests["request-1"]
    assert (request.answer, request.delivered, request.closed) == (answer, "screen", None)


@pytest.mark.parametrize("payload", [{}, {"level": "minor"}])
def test_a_recorded_release_stays_after_a_close_without_a_release(payload):
    release = {"result": "released", "version": "10.28.0", "release": "https://github.com/o/r/pull/900", "batch": ["request-1"]}
    request = _fold_plan(
        _opened("request-1", kind="release"),
        model.EventDraft("release_recorded", "workflow", "request-1", payload=release),
        _closed("request-1", **payload),
    ).requests["request-1"]
    assert (request.release, request.closed, request.level) == (release, "閉じる", payload.get("level"))


def test_released_touches_are_restored_and_released_again():
    body = {"row": "r1", "sprint_id": "s1"}
    out = model.EventDraft("touches_released", "workflow", "a", payload=body)
    back = model.EventDraft("touches_restored", "workflow", "a", payload=body)
    assert _fold_plan().released == frozenset()
    assert _fold_plan(out).released == {("a", "r1")}
    assert _fold_plan(out, back).released == frozenset()
    assert _fold_plan(out, back, out).released == {("a", "r1")}


def test_decisions_of_lanes_and_assemblies_are_kept_in_order():
    decided = {"row": "r1", "questions": [{"question": "名前をどうするか"}], "choice": "A", "reason": "推奨"}
    first = {"generation": 1, "batch": ["request-1"], "level": ""}
    second = {"generation": 2, "batch": ["request-1"], "level": "minor"}
    view = _fold_plan(
        model.EventDraft("lane_decided", "conductor", "a", payload=decided),
        model.EventDraft("release_assembly_started", "workflow", "1", payload=first),
        model.EventDraft("release_assembly_started", "workflow", "2", payload=second),
    )
    assert view.decided == ({"lane": "a", **decided},)
    assert view.assemblies == (first, second)


def test_closing_a_stuck_release_forgets_the_dispatch_of_its_ready_request():
    dispatch = {"pr": 900, "head": "abc", "at": "2026-11-01T00:00:00+00:00"}
    drafts = [
        _opened("request-1", kind="release_ready"),
        model.EventDraft("release_dispatched", "workflow", "request-1", payload=dispatch),
        _opened("request-2", kind="release_stuck", ready="request-1"),
    ]
    assert _fold_plan(*drafts).requests["request-1"].dispatched == dispatch
    assert _fold_plan(*drafts, _closed("request-2")).requests["request-1"].dispatched is None


@pytest.mark.parametrize("stuck", [{"kind": "release_stuck"}, {"kind": "release_leftover", "ready": "request-1"}])
def test_closing_another_request_keeps_the_dispatch(stuck):
    dispatch = {"pr": 900, "head": "abc", "at": "2026-11-01T00:00:00+00:00"}
    view = _fold_plan(
        _opened("request-1", kind="release_ready"),
        model.EventDraft("release_dispatched", "workflow", "request-1", payload=dispatch),
        _opened("request-2", **stuck),
        _closed("request-2"),
    )
    assert view.requests["request-1"].dispatched == dispatch


def test_a_lane_change_added_by_a_rule_changes_the_lane():
    change = model.EventDraft("lane_changed", "workflow", "a", reason="重なり", payload={"after": ["b/r1"], "rule": "default_order"})
    assert _fold_plan(change).lanes["a"].after == ("b/r1",)
