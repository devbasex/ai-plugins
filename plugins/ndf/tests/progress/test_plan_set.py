"""`ndf lanes set` で複数のレーンを 1 回で変える（#5299 の受け入れ条件 1〜5・8）。"""

from __future__ import annotations

import json
import time
from pathlib import Path

import pytest

from ndf.contracts import causes, internal
from ndf.progress import lane, model, plan, store
from plan_cli_calls import run_cli as _cli
from plan_cli_calls import write_plan_file as _plan_file
from plan_decls import REPO, doc, sprint_decl, sprint_doc, work
from plan_decls import decl as _decl


def _doc(*lanes, **extra):
    return doc(*lanes, rules=["develop へ出す"], **extra)


def _view(st, pid):
    with store.transaction(st) as conn:
        return lane.read_view(conn, pid)


# 作業の名前で after を書くための、スプリント実行計画を指すレーンを持つ計画
_S1 = sprint_doc("s1", work("w1", [11], ("src/fac/a",)), work("w2", [12], ("src/fac/b",), after=("w1",)))
_WORKS_PLAN = _doc(
    {"name": "lroot", "input": {"kind": "loop", "loop": "lroot"}, "touches": ["src/root"]},
    sprint_decl("lfac", "s1", after=("lroot",)),
    {"name": "ldoc", "input": {"kind": "sprint", "issues": [20]}, "touches": ["README.md"], "after": ["lfac/w1"]},
)

# p9 の事象の形: lphase が lcrefac と i2884 を待ち、lphase と lcrefac の触る場所が重なる
_SHARED = "src/shared/commands"
_P9 = (
    _decl("lrelstuck", [[1]], touches=("src/relstuck",)),
    _decl("lcrefac", [[2]], touches=(_SHARED, "src/crefac")),
    _decl("i2884", [[3]], touches=("src/i2884",)),
    _decl("lphase", [[4]], touches=(_SHARED, "src/phase"), after=("lrelstuck", "lcrefac", "i2884")),
)
_SWAP = [("lphase", {"after": ["lrelstuck"]}), ("lcrefac", {"after": ["lphase"]}), ("i2884", {"after": ["lphase"]})]


def _p9(st):
    with store.transaction(st) as conn:
        return plan.create_plan(conn, REPO, _doc(*_P9), True)


def _lane_changes(st, pid):
    with store.transaction(st) as conn:
        return [e.draft for e in store.read_events(conn, pid) if e.draft.kind == "lane_changed"]


def test_lanes_are_swapped_in_one_change_without_touching_their_places(opened, refused):
    # 受け入れ条件 1・8: 1 本ずつでは途中が I13 か I21 に当たる入れ替えが、1 回で通り、触る場所は変わらない
    pid = _p9(opened)
    assert "I13" in refused(opened, lambda conn: plan.change_lane(conn, pid, "lphase", {"after": ["lrelstuck"]}, "先に"))
    assert "I21" in refused(opened, lambda conn: plan.change_lane(conn, pid, "lcrefac", {"after": ["lphase"]}, "後に"))
    before, _ = _view(opened, pid)
    with store.transaction(opened) as conn:
        plan.change_lanes(conn, pid, _SWAP, "lphase を先に動かす")
    view, _ = _view(opened, pid)
    assert {n: view.lanes[n].after for n in ("lphase", "lcrefac", "i2884")} == {
        "lphase": ("lrelstuck",),
        "lcrefac": ("lphase",),
        "i2884": ("lphase",),
    }
    assert {n: s.touches for n, s in view.lanes.items()} == {n: s.touches for n, s in before.lanes.items()}
    # 受け入れ条件 4: 変えたレーンごとに値と理由が残り、1 回の操作の事象は同じ batch を持つ
    drafts = _lane_changes(opened, pid)
    assert [(d.row_key, d.payload["after"], d.reason) for d in drafts] == [(n, c["after"], "lphase を先に動かす") for n, c in _SWAP]
    assert len({d.payload["batch"] for d in drafts}) == 1


def test_other_connections_read_either_the_old_or_the_swapped_lanes(opened, monkeypatch):
    # 受け入れ条件 2: 追記の後・検査の前に別の接続から読んでも、どのレーンも変わっていない
    pid = _p9(opened)
    seen = []
    real = plan._new_errors

    def peek(conn, pid_, before):
        view, _ = store.read_within(opened, lambda other: lane.read_view(other, pid_), time.monotonic() + 30)
        seen.append(tuple(view.lanes[n].after for n in ("lphase", "lcrefac", "i2884")))
        return real(conn, pid_, before)

    monkeypatch.setattr(plan, "_new_errors", peek)
    with store.transaction(opened) as conn:
        plan.change_lanes(conn, pid, _SWAP, "先に")
    assert seen == [(("lrelstuck", "lcrefac", "i2884"), (), ())]
    view, _ = _view(opened, pid)
    assert view.lanes["lphase"].after == ("lrelstuck",)


@pytest.mark.parametrize(
    ("changes", "rule", "words"),
    [
        # lphase の待ちを外すだけだと、lphase と lcrefac が同時に動き得て重なる
        ([("lphase", {"after": []}), ("i2884", {"after": ["lphase"]})], "I13", ["lphase/r1", "lcrefac/r1", _SHARED]),
        ([("lcrefac", {"after": ["lphase"]}), ("i2884", {"after": ["lphase"]})], "I21", ["lphase → lcrefac → lphase"]),
    ],
    ids=["I13", "I21"],
)
def test_lane_changes_that_break_a_rule_record_nothing(opened, refused, changes, rule, words):
    # 受け入れ条件 3: すべてを当てた後の状態が新しく当たれば、どのレーンも変わらず、断る理由に規則と箇所が載る
    pid = _p9(opened)
    before = _view(opened, pid)
    reason = refused(opened, lambda conn: plan.change_lanes(conn, pid, changes, "先に"))
    assert f"（{rule}）" in reason and all(w in reason for w in words)
    assert _view(opened, pid) == before and _lane_changes(opened, pid) == []


def test_errors_already_in_the_plan_do_not_refuse_lane_changes(opened):
    # 受け入れ条件 3: 変更と無関係な組が変更前から I13 に当たっていても、その組に触れない変更は通る
    pid = _p9(opened)
    with store.transaction(opened) as conn:
        plan._append(
            conn, pid, [model.EventDraft("lane_changed", "organizer", "i2884", reason="壊す", payload={"touches": ["src/relstuck"]})]
        )
        plan.change_lanes(conn, pid, _SWAP[:2], "先に")
    view, _ = _view(opened, pid)
    assert view.lanes["lcrefac"].after == ("lphase",)


@pytest.mark.parametrize(
    ("changes", "words"),
    [
        ([("lphase", {"after": ["lrelstuck"]}), ("nothing", {"after": []})], "レーン nothing は無い"),
        ([("lphase", {"after": ["lrelstuck"]}), ("lphase", {"after": []})], "lphase"),
        ([], "変えるレーンが無い"),
        ([("lphase", {"after": ["lrelstuck"]}), ("i2884", {})], "変える値が無い"),
    ],
    ids=["missing-lane", "same-lane-twice", "empty", "no-values"],
)
def test_lane_changes_with_a_bad_lane_record_nothing(opened, refused, changes, words):
    # 受け入れ条件 5: 計画に無いレーンが 1 本でもあれば、どのレーンも変わらない
    pid = _p9(opened)
    before = _view(opened, pid)
    assert words in refused(opened, lambda conn: plan.change_lanes(conn, pid, changes, "先に"))
    assert _view(opened, pid) == before


def test_lane_changes_close_the_request_once_or_leave_it_open(opened, refused):
    pid = _p9(opened)
    with store.transaction(opened) as conn:
        req = plan.open_request(conn, pid, {"lane": "lphase", "want": "先に動かす"}, "急ぐ", "workflow")
    bad = [("lcrefac", {"after": ["lphase"]})]
    assert "I21" in refused(opened, lambda conn: plan.change_lanes(conn, pid, bad, "先に", req))
    assert [r.key for r in _view(opened, pid)[0].open_requests()] == [req]
    with store.transaction(opened) as conn:
        plan.change_lanes(conn, pid, _SWAP, "先に", req)
        closes = [e for e in store.read_events(conn, pid) if e.draft.kind == "request_closed"]
    assert len(closes) == 1 and _view(opened, pid)[0].open_requests() == []


def test_one_lane_change_carries_no_batch(opened):
    pid = _p9(opened)
    with store.transaction(opened) as conn:
        plan.change_lanes(conn, pid, [("i2884", {"touches": ["src/other"]})], "広げる")
    [draft] = _lane_changes(opened, pid)
    assert draft.payload == {"touches": ["src/other"]}


def _set_from(tmp_path, body):
    path = tmp_path / "changes.json"
    path.write_text(json.dumps(body), encoding="utf-8")
    return str(path)


def test_cli_set_from_a_file_swaps_lanes_and_returns_the_input(repo, detached, capsys, tmp_path):
    # 結果の値: metrics.changes はレーンごとに入力した値（作業の名前のまま）、記録は行のキー
    _cli(capsys, "start", _plan_file(tmp_path / "p.json", _WORKS_PLAN), _plan_file(tmp_path / "s.json", _S1))
    body = {"changes": [{"lane": "ldoc", "after": ["lfac/w2"]}, {"lane": "lroot", "touches": ["src/root"]}]}
    code, out = _cli(capsys, "set", "p6", "--from", _set_from(tmp_path, body), "--reason", "後に回す")
    assert code == 0 and out["status"] == "ok" and "ldoc" in out["summary"] and "lroot" in out["summary"]
    assert out["metrics"]["changes"] == {"ldoc": {"after": ["lfac/w2"]}, "lroot": {"touches": ["src/root"]}}
    code, out = _cli(capsys, "status", "p6")
    assert {i["lane"]: i["after"] for i in out["items"]}["ldoc"] == ["lfac/r2"]
    # 位置引数の 1 本は、従来どおりレーンの名前の階層を持たない
    code, out = _cli(capsys, "set", "p6", "ldoc", "--after", "lfac/w1", "--reason", "戻す")
    assert code == 0 and out["metrics"]["changes"] == {"after": ["lfac/w1"]}


@pytest.mark.parametrize(
    "argv",
    [
        ["set", "p6", "a", "--from", "{file}", "--reason", "x"],
        ["set", "p6", "--reason", "x"],
        ["set", "p6", "--from", "{file}", "--after", "a", "--reason", "x"],
        ["set", "p6", "--from", "{file}", "--touches", "src/", "--reason", "x"],
    ],
    ids=["both", "neither", "from-and-after", "from-and-touches"],
)
def test_cli_set_takes_either_a_lane_or_a_file(repo, detached, capsys, tmp_path, argv):
    _cli(capsys, "start", _plan_file(tmp_path / "p.json", _doc(_decl("a", [[1]]))))
    path = _set_from(tmp_path, {"changes": [{"lane": "a", "after": []}]})
    code, out = _cli(capsys, *[path if v == "{file}" else v for v in argv])
    assert out["cause"]["kind"] == "invalid" and code == causes.exit_code("invalid")


@pytest.mark.parametrize(
    ("body", "kind"),
    [
        ({"changes": [{"lane": "a", "after": []}], "version": 1}, "invalid"),
        ({"changes": [{"lane": "a"}]}, "invalid"),
        ({"changes": []}, "invalid"),
        ({"changes": [{"lane": "a", "after": [], "rows": []}]}, "invalid"),
    ],
    ids=["version", "no-values", "empty", "unknown-field"],
)
def test_cli_set_refuses_a_bad_change_file_before_writing(repo, detached, capsys, tmp_path, body, kind):
    _cli(capsys, "start", _plan_file(tmp_path / "p.json", _doc(_decl("a", [[1]]))))
    code, out = _cli(capsys, "set", "p6", "--from", _set_from(tmp_path, body), "--reason", "x")
    assert out["cause"]["kind"] == kind and code == causes.exit_code(kind)


def test_cli_set_does_not_quote_a_wrong_file(no_git, capsys, tmp_path):
    # 取り違えたファイル（認証情報を含む JSON など）の値は、形の誤りの文に載せない。形は計画を読む前に断るので計画を作らない
    body = {"token": "s3cr3t-value", "changes": [{"lane": "a", "after": ["s3cr3t-after"], "password": "s3cr3t-pw"}]}
    code, out = _cli(capsys, "set", "p6", "--from", _set_from(tmp_path, body), "--reason", "x")
    assert out["cause"]["kind"] == "invalid" and "s3cr3t" not in json.dumps(out, ensure_ascii=False)


@pytest.mark.parametrize(
    ("change", "at"),
    [
        ({"lane": "s3cr3t-lane", "after": []}, "changes[0].lane"),
        ({"lane": "b", "after": ["a", "s3cr3t-after"]}, "changes[0].after[1]"),
        ({"lane": "b", "after": ["a/s3cr3t-row"]}, "changes[0].after[0]"),
    ],
    ids=["lane", "after-lane", "after-row"],
)
def test_cli_set_refuses_a_file_passing_the_schema_by_position_without_quoting(no_git, capsys, tmp_path, change, at):
    # 形を通ったファイルでも、計画に無いレーンと after の先は入力の値でなく位置と種類で断り、どのレーンも記録しない
    lanes = _doc(_decl("a", [[1]]), _decl("b", [[2]], touches=("src/b",)))
    assert _cli(capsys, "start", _plan_file(tmp_path / "p.json", lanes))[0] == 0
    code, out = _cli(capsys, "set", "p6", "--from", _set_from(tmp_path, {"changes": [change]}), "--reason", "x")
    text = json.dumps(out, ensure_ascii=False)
    assert code != 0 and at in text and "s3cr3t" not in text


@pytest.mark.parametrize("kind", [plan.RELEASE_KIND, plan.RELEASE_READY])
def test_a_release_request_is_not_closed_by_a_lane_change(opened, refused, kind):
    # リリース承認のリクエストは、回答を記録せずにレーンの変更で閉じない（一括のリリースの対象から外さない）
    pid = _p9(opened)
    with store.transaction(opened) as conn:
        key = plan.open_request(conn, pid, {"kind": kind}, "リリースの承認", "workflow")
    reason = refused(opened, lambda conn: plan.change_lanes(conn, pid, _SWAP, "入れ替え", request=key))
    assert "リリース承認" in reason
    view, _ = _view(opened, pid)
    assert view.requests[key].closed is None and _lane_changes(opened, pid) == []


def test_the_change_file_example_of_the_design_is_read(tmp_path):
    example = {
        "changes": [
            {"lane": "lphase", "after": ["lrelstuck", "lhookfree"]},
            {"lane": "lcrefac", "after": ["lmac", "lphase"]},
            {"lane": "i2884", "after": ["lphase"]},
        ]
    }
    assert plan.read_doc(Path(_set_from(tmp_path, example)), plan.LANE_CHANGES_SCHEMA, "レーンの変更") == example
    # 読めるバージョンより新しいバージョンを書いたファイルは、形を見る前に precondition で止まる
    with pytest.raises(internal.InternalError) as got:
        plan.read_doc(Path(_set_from(tmp_path, {**example, "version": 99})), plan.LANE_CHANGES_SCHEMA, "レーンの変更")
    assert got.value.kind == "precondition"
