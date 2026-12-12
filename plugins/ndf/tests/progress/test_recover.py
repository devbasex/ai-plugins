"""延長枠切れで止まった工程の続け方（#5120 の受け入れ条件 12）。

失敗の事象・工程のプランの保存先の記録（`run.json`・`values.json`）・元の clone の設定を、一時ディレクトリの本物の SQLite の DB と
ファイルで組む。git も GitHub も子のプロセスも使わない（元の clone の求め方は差し替える）。
"""

from __future__ import annotations

import json
import os
import shlex
import sqlite3
import stat
from argparse import Namespace

import pytest
from result_json import last_result

from ndf.checks import spec_model
from ndf.contracts import causes, result, text_view
from ndf.contracts.worker_kinds import write_values
from ndf.core import durable
from ndf.core.route import launch_scripts
from ndf.progress import command, definition, invoke, model, plan_runs, recover, run, run_failed, stages, store
from ndf.progress.gate import finishing
from ndf.progress.run_view import RECOVERY_ANSWERED, RECOVERY_APPLIED, RECOVERY_APPLYING, work_root

STAGE = "ドキュメントレビュー"
REPO = "https://github.com/o/r.git"
DESIGN_PR = 77
NO_EXT = {"kind": "no_extension_round", "name": "extension_rounds>=3", "reason": "延長ラウンドを使い切った"}
UNREVIEWED = {"kind": "unreviewed_fix", "name": "last_round", "reason": "最後の修正をまだ読んでいない"}
MAJOR = {"kind": "unresolved_finding", "name": "r5-1", "reason": "読みにくい", "severity": "major"}
UNRATED = {"kind": "unresolved_finding", "name": "r5-2", "reason": "重要度が無い"}
UNHANDLED = {"kind": "unhandled_finding", "name": "h1", "reason": "直すか見送るかを決めていない"}
CHECKS = [
    {"kind": "mvv_unresolved", "name": "citation_check", "reason": "確かめられなかった"},
    {"kind": "mvv_unresolved", "name": "unsent_citations", "reason": "PR に届いていない誤りが 1 件"},
]


@pytest.fixture
def st(tmp_path, monkeypatch):
    root = durable.prepare_store(tmp_path / "state").root
    monkeypatch.setattr(command, "store_root_of", lambda _cwd: root)
    with store.open_store(store.default_url(root), root) as opened:
        yield opened
    durable.release_store(root)


@pytest.fixture
def main(tmp_path, monkeypatch):
    """元の clone（設定を置く主 worktree）。"""
    path = tmp_path / "clone"
    path.mkdir()
    monkeypatch.setattr(recover, "clone_root", lambda _root: path)
    return path


def _append(st, tid, *drafts):
    command._append(
        st, tid, lambda rev, _snap, _events: [model.EventDraft(k, a, s, payload=p, reason=r, rev=rev) for k, a, s, p, r in drafts]
    )


# 止まったプランが保存先に残した、既定のレビューの起動（`values.json` の差し込み `review`）
# 工程から組むときは、実際の組み立て（`plan_runs.pool_values`）が区分の引数 `--round-pool <区分の名前> --gate-rejections <回数>` を後ろに足す
BARE_REVIEW = launch_scripts.review_launch("design-pr-review", str(DESIGN_PR), "main", "main")
_RUN = plan_runs.StageRun(invoke.PLAN, "design-pr-review", {}, (), "none", "design-pr-review", stage_id="document-review")
DEFAULT_REVIEW = plan_runs.pool_values(_RUN, {"review": BARE_REVIEW}, by_default=True)["review"]


def _stopped(st, gaps, *, mode="standard", step="design-pr-review", plan_record=True, start=None, review=None) -> tuple[str, int]:
    """ドキュメントレビューが `gaps` で止まったステートマシン（前の工程は終了）。（ID, 失敗の事象の番号）を返す。

    `plan_record` が真なら、プランの保存先に前の回の記録と、レビューの起動 `review`（省けば既定の起動）の `values.json` を置く。"""
    snap = definition.load_definition(mode)
    enabled = stages.resolve_enabled(snap, None, {}, {})
    ctx = {"issues": [5120], "mode": mode, "pace": "normal", "mvv_ref": None, "run": "9ecbd71b6622", "design_pr": DESIGN_PR}
    with store.transaction(st) as conn:
        tid = store.create_machine(
            conn, ("sprint", REPO, "s1"), None, command._new_doc(snap, ctx, enabled), command._new_drafts(snap, enabled, [])
        )
    names = [s.name for s in snap.stages]
    for name in names[: names.index(STAGE)]:
        _append(st, tid, ("started", "workflow", name, None, None), ("finished", "workflow", name, None, None))
    cause = {"kind": "incomplete", "detail": "延長ラウンドを使い切った"}
    _append(
        st,
        tid,
        ("started", "workflow", STAGE, None, None),
        ("failed", "workflow", STAGE, {"cause": cause, "step": step, "gaps": gaps}, None),
    )
    if plan_record:
        work = work_root(st.root, tid) / "document-review" / f"{step}-g0"
        work.mkdir(parents=True)
        (work / "run.json").write_text(json.dumps({"key": "k1", "start": start}), encoding="utf-8")
        write_values(work, "design-pr-review", {"review": DEFAULT_REVIEW if review is None else review}, {}, (False, False))
    v = run.read(st, tid)
    return tid, v.events[-1].seq


def _failed(st, tid) -> dict:
    v = run.read(st, tid)
    m = run.decide(v)
    assert m.action == run.Action.FAILED
    out = run.report(v, m, st)
    assert result.errors(out) == [] and list(spec_model.result_validator("progress").iter_errors(out)) == []
    return out


def _recovery(st, tid) -> dict:
    return _failed(st, tid)["metrics"]["recovery"]


# --- (a) 結果に載せる続け方 -------------------------------------------------------------------


def test_a_stopped_design_review_offers_extend_reopen_and_cancel(st, main):
    tid, stop = _stopped(st, [NO_EXT, MAJOR, UNRATED, *CHECKS])
    rec = _recovery(st, tid)
    assert (rec["stop"], rec["required"], rec["recommended"]) == (stop, 3, 3) and "ask_source" not in rec
    kinds = [c["choice"] for c in rec["choices"]]
    assert kinds[0] == "extend" and rec["choices"][0]["recommended"] and kinds[-1] == "cancel" and "reopen" in kinds
    assert not any(c["recommended"] for c in rec["choices"][1:])
    assert "4" in rec["explanation"] and "1 回だけ" in rec["explanation"]
    for words in ("critical", "重要度が無い", "決まっていない変更要求"):
        assert words in rec["explanation"]
    assert "まだ読んでいません" not in rec["explanation"]
    cancel = rec["choices"][-1]
    assert cancel["label"].endswith("このスプリント全体を中止する") and "開き直せません" in cancel["text"]
    assert rec["pr"] == f"https://github.com/o/r/pull/{DESIGN_PR}"
    assert rec["findings"] == {"by_severity": {"major": 1, "unrated": 1}, "unhandled": 0}
    assert [c["name"] for c in rec["checks"]] == ["citation_check", "unsent_citations"]


def test_unreviewed_fix_and_unhandled_change_the_explanation_and_the_recommendation(st, main):
    tid, _ = _stopped(st, [NO_EXT, UNREVIEWED, UNHANDLED])
    rec = _recovery(st, tid)
    assert "まだ読んでいません" in rec["explanation"]
    assert (rec["required"], rec["recommended"], rec["findings"]["unhandled"]) == (3, 4, 1)


def test_only_check_gaps_count_no_findings(st, main):
    tid, _ = _stopped(st, [NO_EXT, *CHECKS])
    rec = _recovery(st, tid)
    assert rec["findings"] == {"by_severity": {}, "unhandled": 0} and len(rec["checks"]) == 2


@pytest.mark.parametrize(
    ("gaps", "sign_off"),
    [
        ([NO_EXT], True),
        ([NO_EXT, UNREVIEWED], True),
        ([NO_EXT, MAJOR], False),
        ([NO_EXT, UNRATED], False),
        ([NO_EXT, UNHANDLED], False),
        ([NO_EXT, *CHECKS], False),
    ],
)
def test_sign_off_is_decided_before_the_question_from_what_is_left_on_the_pr(st, main, gaps, sign_off):
    """r1-11: 未解決の指摘・決まっていない変更要求・未完了の検査が 0 件なら、設定を変えずに AI が責了にできる停止として `sign_off` を
    真にする（質問の選択肢は、責了にできなかったときのために残す）。1 件でも残れば偽。"""
    tid, _ = _stopped(st, gaps)
    rec = _recovery(st, tid)
    assert (rec["sign_off"], bool(rec["choices"])) == (sign_off, True)


def test_a_stop_restarting_from_review_fixed_offers_extend(st, main):
    tid, _ = _stopped(st, [NO_EXT], start="review-fixed")
    rec = _recovery(st, tid)
    assert rec["restart"] == "review-fixed" and rec["passes_review"] and rec["choices"]


@pytest.mark.parametrize("case", ["fix-push", "no_record", "linked", "replaced_launch"])
def test_stops_without_extend_are_reported_without_asking(st, main, monkeypatch, case):
    if case == "linked":
        (main / ".ndf").symlink_to(main.parent)
    review = [*DEFAULT_REVIEW, "--base", "x"] if case == "replaced_launch" else None
    tid, _ = _stopped(st, [NO_EXT], plan_record=case != "no_record", start="fix-push" if case == "fix-push" else None, review=review)
    rec = _recovery(st, tid)
    assert rec["choices"] == []


@pytest.mark.parametrize(
    ("step", "gaps"),
    [
        ("design-pr-review", [{"kind": "fix_limit", "name": "design-check", "reason": "反復の上限"}]),
        ("design-pr-review", [{"kind": "unresolved_finding", "name": "r3-1", "reason": "max_rounds で残った"}]),
        ("units-check", [NO_EXT]),
    ],
)
def test_other_stops_carry_no_recovery_and_read_nothing(st, main, monkeypatch, step, gaps):
    def refuse(*_a, **_k):
        raise AssertionError("対象外の停止で読んだ")

    for name in ("restart_of", "clone_root", "settings_state", "machine_repo", "launched_by_default"):
        monkeypatch.setattr(recover, name, refuse)
    tid, _ = _stopped(st, gaps, step=step)
    assert "recovery" not in _failed(st, tid)["metrics"]


def test_recovery_target_is_decided_by_the_template_and_the_gaps():
    assert run_failed.recovery_target("design-pr-review", [NO_EXT])
    assert not run_failed.recovery_target("cross-review", [NO_EXT])
    assert not run_failed.recovery_target("impl", [{"kind": "step", "name": "resolved", "reason": "未解決が残った"}])
    assert not run_failed.recovery_target("design-pr-review", [{"kind": "step", "name": "implement", "reason": "補った欠け"}])


def test_wait_and_next_return_the_same_recovery(st, main, tmp_path):
    tid, _ = _stopped(st, [NO_EXT])
    waited = run.wait(st, tid, 0.0)
    env = run.Env(facts=lambda words, ctx, cwd: {w: True for w in words}, launch=lambda *_a: None, sleep=lambda _s: None)
    nexted = run.advance(st, tid, tmp_path, env)
    assert waited["metrics"]["recovery"] == nexted["metrics"]["recovery"] == _recovery(st, tid)


@pytest.mark.usefixtures("no_lock_wait")
def test_cli_wait_returns_the_recovery_while_another_connection_holds_the_write_lock(st, main, capsys):
    """`ndf progress wait --timeout 0` は、別の接続が書き込みの排他を持ったままでも、続け方を載せた結果を返す（#5550）。"""
    tid, _ = _stopped(st, [NO_EXT])
    want = _recovery(st, tid)
    writer = sqlite3.connect(st.path, isolation_level=None)
    writer.execute("BEGIN IMMEDIATE")
    try:
        run.main(["wait", tid, "--timeout", "0"])
    finally:
        writer.rollback()
        writer.close()
    out = last_result(capsys.readouterr().out)
    assert out["metrics"]["recovery"] == want, out


# --- (b) 選択肢のコマンド ------------------------------------------------------------------------

FILLED = {"value": "4", "answer": "上げて続けて", "by": "user", "via": "chat", "answer-id": "q1"}


def _parse(cmd: dict, **fill) -> Namespace:
    argv = [*cmd["argv"][2:]]
    for key in cmd.get("ask", []):
        argv += [f"--{key}", fill[key] if key in fill else FILLED[key]]
    return command.parser(extra=(recover.add_parser,)).parse_args(argv)


def test_every_choice_command_parses_with_the_real_parser(st, main):
    tid, stop = _stopped(st, [NO_EXT])
    rec = _recovery(st, tid)
    reopen = [c for c in rec["choices"] if c["choice"] == "reopen"]
    assert len(reopen) >= 2  # 戻せる工程ごとにコマンドが 1 つ
    for c in rec["choices"]:
        a = _parse(c["command"])
        assert (a.action, a.machine_id, a.stage, a.stop, a.choice) == ("recover", tid, STAGE, stop, c["choice"])
    back = reopen[0]
    a = _parse(back["command"])
    assert (a.stage, a.to) == (STAGE, back["to"]) and a.to != STAGE


def test_cwd_is_carried_to_the_choices_and_the_pending_command(st, main):
    tid, stop = _stopped(st, [NO_EXT])
    answered = {
        "stop": stop,
        "choice": "cancel",
        "value": None,
        "to": None,
        "answer": "やめる",
        "by": "user",
        "via": "chat",
        "answer_id": None,
    }
    _append(st, tid, (RECOVERY_ANSWERED, "conductor", STAGE, answered, None))
    out = _failed(st, tid)
    result.carry_cwd(out, "/elsewhere", ("progress", "answer"))
    rec = out["metrics"]["recovery"]
    assert all(c["command"]["argv"][-2:] == ["--cwd", "/elsewhere"] for c in rec["choices"])
    assert rec["pending"]["argv"][-2:] == ["--cwd", "/elsewhere"]
    assert _parse(rec["pending"]).choice == "cancel"


def test_metrics_without_recovery_are_left_as_they_are():
    out = result.stopped("progress", "incomplete", "d", metrics={"machine_id": "m"}, gaps=[NO_EXT])
    before = json.dumps(out)
    result.carry_cwd(out, "/x", ("progress",))
    assert json.dumps(out) == before


# --- (c)(d) ndf progress recover ---------------------------------------------------------------


def _args(tid, stop, choice, **kw) -> Namespace:
    base = {"machine_id": tid, "stage": STAGE, "stop": stop, "choice": choice, "value": None, "to": None}
    return Namespace(**{**base, "answer": "回答", "by": "user", "via": "chat", "answer_id": None, **kw})


class Moves:
    """工程を動かす操作の記録係（本物の `retry`・`cancel` の代わりに、理由を持つ事象 `retry` か `cancelled` を書く）。"""

    def __init__(self, st, fail: int = 0, warnings=()):
        self.st, self.fail, self.calls, self.warnings = st, fail, [], list(warnings)

    def _move(self, kind):
        def move(a, _cwd, st):
            self.calls.append((kind, vars(a)))
            if self.fail:
                self.fail -= 1
                raise RuntimeError("中断")
            target = STAGE if kind == "cancelled" else a.stage
            # 本物の開き直しと同じく、返す警告を戻した工程の事象 `reopened` に残す（`finishing._append_reopen`）
            held = {"warnings": self.warnings} if kind == "reopened" and self.warnings else None
            _append(st, a.machine_id, (kind, "conductor", target, held, a.reason))
            return result.result("progress", result.OK, "動かした", **({"warnings": self.warnings} if self.warnings else {}))

        return move

    def table(self):
        return {"extend": self._move("retry"), "reopen": self._move("reopened"), "cancel": self._move("cancelled")}


def _kinds(st, tid, *kinds) -> list:
    return [ev for ev in run.read(st, tid).events if ev.draft.kind in kinds]


def _review(main) -> dict:
    return json.loads((main / ".ndf" / "review.json").read_text(encoding="utf-8"))


def test_extend_records_applies_and_retries_once(st, main, tmp_path):
    tid, stop = _stopped(st, [NO_EXT])
    moves = Moves(st)
    out = recover.run_recover(st, _args(tid, stop, "extend", value="4"), tmp_path, moves.table())
    assert out["status"] == "ok" and out["next"]["argv"] == ["ndf", "progress", "next", tid]
    answered, applying, applied = (_kinds(st, tid, k) for k in (RECOVERY_ANSWERED, RECOVERY_APPLYING, RECOVERY_APPLIED))
    assert len(answered) == len(applying) == len(applied) == 1
    assert answered[0].draft.payload == {
        "stop": stop,
        "choice": "extend",
        "value": 4,
        "to": None,
        "answer": "回答",
        "by": "user",
        "via": "chat",
        "answer_id": None,
    }
    assert (applied[0].draft.payload["before"], applied[0].draft.payload["after"], applied[0].draft.payload["confirmed"]) == (None, 4, True)
    assert _review(main) == {"version": 1, "focus": [], "limits": {"extension_rounds": 4}}
    ((kind, a),) = moves.calls
    assert kind == "retry" and a["stage"] == STAGE and a["later"] is None
    assert a["reason"] == "recovery: stop=%d choice=extend value=4 by=user via=chat" % stop
    # 動かした後の同じコマンドの再送は、何も書かずに同じ成功の結果を返す
    seqs = len(run.read(st, tid).events)
    again = recover.run_recover(st, _args(tid, stop, "extend", value="4"), tmp_path, moves.table())
    assert again == out and len(run.read(st, tid).events) == seqs and len(moves.calls) == 1


def test_extend_without_value_records_the_recommended_value_and_its_resend_is_accepted(st, main, tmp_path):
    tid, stop = _stopped(st, [NO_EXT, UNHANDLED])
    moves = Moves(st)
    first = recover.run_recover(st, _args(tid, stop, "extend"), tmp_path, moves.table())
    assert _kinds(st, tid, RECOVERY_ANSWERED)[0].draft.payload["value"] == 4
    assert recover.run_recover(st, _args(tid, stop, "extend"), tmp_path, moves.table()) == first


def test_reopen_and_cancel_record_every_argument(st, main, tmp_path):
    tid, stop = _stopped(st, [NO_EXT])
    to = next(c["to"] for c in _recovery(st, tid)["choices"] if c["choice"] == "reopen")
    moves = Moves(st)
    recover.run_recover(st, _args(tid, stop, "reopen", to=to, via="lane", answer_id="q9"), tmp_path, moves.table())
    (ev,) = _kinds(st, tid, RECOVERY_ANSWERED)
    assert ev.draft.payload == {
        "stop": stop,
        "choice": "reopen",
        "value": None,
        "to": to,
        "answer": "回答",
        "by": "user",
        "via": "lane",
        "answer_id": "q9",
    }
    ((kind, a),) = moves.calls
    assert (kind, a["stage"], a["later"]) == ("reopened", to, "reopen") and not (main / ".ndf").exists()


def test_cancel_runs_the_real_cancel_through_the_cli(st, main, tmp_path, capsys):
    tid, stop = _stopped(st, [NO_EXT])
    code = finishing.main(
        ["recover", tid, STAGE, "--stop", str(stop), "--choice", "cancel", "--answer", "やめる", "--by", "user", "--via", "chat"]
    )
    out = last_result(capsys.readouterr().out)
    assert code == 0 and out["status"] == "ok", out
    assert run.read(st, tid).whole == "cancelled"
    reason = f"recovery: stop={stop} choice=cancel by=user via=chat"
    assert any(ev.draft.reason == reason for ev in _kinds(st, tid, "cancelled"))


def test_ai_picks_the_recommended_extend_without_asking_through_the_cli(st, main, capsys):
    """問わずに AI が推奨の選択肢を推奨の値で打つ（`--via ai`・`--value` なし）と、設定を上げて打ち直す。"""
    tid, stop = _stopped(st, [NO_EXT])
    rec = _recovery(st, tid)
    picked = next(c for c in rec["choices"] if c["recommended"])
    argv = ["recover", tid, STAGE, "--stop", str(stop), "--choice", picked["choice"], "--answer", "推奨を選んだ", "--by", "conductor"]
    assert finishing.main([*argv, "--via", "ai"]) == 0, capsys.readouterr().out
    assert _review(main)["limits"]["extension_rounds"] == rec["recommended"]
    assert _kinds(st, tid, RECOVERY_ANSWERED)[0].draft.payload["via"] == "ai"


def test_extend_runs_the_real_retry_through_the_cli(st, main, tmp_path, capsys):
    tid, stop = _stopped(st, [NO_EXT])
    argv = ["recover", tid, STAGE, "--stop", str(stop), "--choice", "extend", "--value", "3", "--answer", "a", "--by", "u", "--via", "chat"]
    assert finishing.main(argv) == 0, capsys.readouterr().out
    assert run.read(st, tid).rows[STAGE].state == "pending" and _review(main)["limits"]["extension_rounds"] == 3


def test_a_recorded_answer_leaves_a_pending_command(st, main, tmp_path):
    tid, stop = _stopped(st, [NO_EXT])
    with pytest.raises(RuntimeError):
        recover.run_recover(st, _args(tid, stop, "extend", value="5"), tmp_path, Moves(st, fail=1).table())
    pending = _recovery(st, tid)["pending"]
    a = _parse(pending)
    assert (a.choice, a.value, a.answer, a.by, a.via) == ("extend", "5", "回答", "user", "chat") and "ask" not in pending
    moves = Moves(st)
    assert recover.run_recover(st, a, tmp_path, moves.table())["status"] == "ok"
    assert len(_kinds(st, tid, RECOVERY_APPLIED)) == 1 and len(moves.calls) == 1


def test_an_interrupted_record_continues_from_the_settings(st, main, tmp_path, monkeypatch):
    tid, stop = _stopped(st, [NO_EXT])
    real = recover.write_extension_rounds

    def broken(*_a, **_k):
        raise KeyboardInterrupt

    monkeypatch.setattr(recover, "write_extension_rounds", broken)
    with pytest.raises(KeyboardInterrupt):
        recover.run_recover(st, _args(tid, stop, "extend", value="4"), tmp_path, Moves(st).table())
    monkeypatch.setattr(recover, "write_extension_rounds", real)
    recover.run_recover(st, _args(tid, stop, "extend", value="4"), tmp_path, Moves(st).table())
    assert [len(_kinds(st, tid, k)) for k in (RECOVERY_ANSWERED, RECOVERY_APPLYING, RECOVERY_APPLIED)] == [1, 1, 1]


def _interrupt_after_applying(st, tid, stop, tmp_path, monkeypatch):
    def broken(*_a, **_k):
        raise KeyboardInterrupt

    monkeypatch.setattr(recover.os, "replace", broken)
    with pytest.raises(KeyboardInterrupt):
        recover.run_recover(st, _args(tid, stop, "extend", value="4"), tmp_path, Moves(st).table())
    monkeypatch.undo()
    # 置き換えの前に中断しても、一時ファイルは残らない
    assert [n for n in os.listdir(tmp_path / "clone" / ".ndf") if n != "review.json"] == []


def test_a_resume_after_applying_replaces_from_the_value_read_again(st, main, tmp_path, monkeypatch):
    (main / ".ndf").mkdir()
    (main / ".ndf" / "review.json").write_text(json.dumps({"version": 1, "focus": [], "limits": {"extension_rounds": 2}}), encoding="utf-8")
    tid, stop = _stopped(st, [NO_EXT])
    _interrupt_after_applying(st, tid, stop, tmp_path, monkeypatch)
    monkeypatch.setattr(recover, "clone_root", lambda _root: main)
    (applying,) = _kinds(st, tid, RECOVERY_APPLYING)
    assert (applying.draft.payload["before"], applying.draft.payload["after"]) == (2, 4)
    (main / ".ndf" / "review.json").write_text(json.dumps({"version": 1, "focus": [], "limits": {"extension_rounds": 3}}), encoding="utf-8")
    recover.run_recover(st, _args(tid, stop, "extend", value="4"), tmp_path, Moves(st).table())
    (applied,) = _kinds(st, tid, RECOVERY_APPLIED)
    assert {k: applied.draft.payload[k] for k in ("before", "after", "confirmed")} == {"before": 3, "after": 4, "confirmed": True}
    assert len(_kinds(st, tid, RECOVERY_APPLYING)) == 1 and _review(main)["limits"]["extension_rounds"] == 4


def test_a_resume_after_applying_finding_the_target_does_not_claim_the_write(st, main, tmp_path, monkeypatch):
    tid, stop = _stopped(st, [NO_EXT])
    _interrupt_after_applying(st, tid, stop, tmp_path, monkeypatch)
    monkeypatch.setattr(recover, "clone_root", lambda _root: main)
    # 別のレーンが同じ内容を書いた
    (main / ".ndf" / "review.json").write_text(json.dumps({"version": 1, "focus": [], "limits": {"extension_rounds": 4}}), encoding="utf-8")
    recover.run_recover(st, _args(tid, stop, "extend", value="4"), tmp_path, Moves(st).table())
    (applied,) = _kinds(st, tid, RECOVERY_APPLIED)
    want = {"before": None, "after": 4, "observed": 4, "confirmed": False}
    assert {k: applied.draft.payload[k] for k in want} == want


def test_link_after_the_answer_stops_extend_but_not_reopen_or_cancel(st, main, tmp_path):
    tid, stop = _stopped(st, [NO_EXT])
    to = next(c["to"] for c in _recovery(st, tid)["choices"] if c["choice"] == "reopen")
    (main / ".ndf").symlink_to(main.parent)
    refused = recover.run_recover(st, _args(tid, stop, "extend", value="4"), tmp_path, Moves(st).table())
    assert (refused["status"], refused["cause"]["kind"]) == ("stopped", "invalid") and not _kinds(st, tid, RECOVERY_ANSWERED)
    assert recover.run_recover(st, _args(tid, stop, "reopen", to=to), tmp_path, Moves(st).table())["status"] == "ok"


def test_link_after_recording_extend_stops_at_the_write(st, main, tmp_path, monkeypatch):
    tid, stop = _stopped(st, [NO_EXT])
    monkeypatch.setattr(recover, "write_extension_rounds", lambda *_a, **_k: (_ for _ in ()).throw(KeyboardInterrupt))
    with pytest.raises(KeyboardInterrupt):
        recover.run_recover(st, _args(tid, stop, "extend", value="4"), tmp_path, Moves(st).table())
    (main / ".ndf").symlink_to(main.parent)
    out = recover.run_recover(st, _args(tid, stop, "extend", value="4"), tmp_path, Moves(st).table())
    assert out["cause"]["kind"] == "invalid" and len(_kinds(st, tid, RECOVERY_ANSWERED)) == 1 and not _kinds(st, tid, RECOVERY_APPLYING)


@pytest.mark.parametrize(
    ("kw", "kind"),
    [
        ({"choice": "extend", "value": "2"}, "invalid"),
        ({"choice": "extend", "value": "four"}, "invalid"),
        ({"choice": "reopen", "to": "デプロイ"}, "invalid"),
        ({"choice": "cancel", "stop": 1}, "precondition"),
    ],
)
def test_bad_answers_are_refused_without_writing(st, main, tmp_path, kw, kind):
    tid, stop = _stopped(st, [NO_EXT])
    seqs = len(run.read(st, tid).events)
    args = _args(tid, kw.pop("stop", stop), kw.pop("choice"), **kw)
    out = recover.run_recover(st, args, tmp_path, Moves(st).table())
    assert (out["status"], out["cause"]["kind"]) == ("stopped", kind) and len(run.read(st, tid).events) == seqs
    if kw.get("value") == "2":
        assert "3 以上" in out["summary"]


@pytest.mark.parametrize("kw", [{"choice": "cancel"}, {"choice": "extend", "value": "5"}, {"choice": "reopen", "to": "設計"}])
def test_a_different_answer_to_a_recorded_stop_is_refused(st, main, tmp_path, kw):
    tid, stop = _stopped(st, [NO_EXT])
    with pytest.raises(RuntimeError):
        recover.run_recover(st, _args(tid, stop, "extend", value="4"), tmp_path, Moves(st, fail=1).table())
    seqs = len(run.read(st, tid).events)
    out = recover.run_recover(st, _args(tid, stop, **kw), tmp_path, Moves(st).table())
    assert out["cause"]["kind"] == "precondition" and "value=4" in out["summary"] and len(run.read(st, tid).events) == seqs


def test_recovery_events_are_written_by_the_real_append_only_on_failed_rows(st, main):
    tid, stop = _stopped(st, [NO_EXT])
    for kind in (RECOVERY_ANSWERED, RECOVERY_APPLYING, RECOVERY_APPLIED):
        _append(st, tid, (kind, "conductor", STAGE, {"stop": stop}, None))
    with pytest.raises(model.Refused):
        _append(st, tid, (RECOVERY_ANSWERED, "conductor", "設計", {"stop": stop}, None))


# --- (e) 設定の書き換え ---------------------------------------------------------------------------


def _write(main, doc):
    (main / ".ndf").mkdir(exist_ok=True)
    (main / ".ndf" / "review.json").write_text(json.dumps(doc), encoding="utf-8")


@pytest.mark.parametrize(
    ("doc", "want"),
    [
        (None, {"version": 1, "focus": [], "limits": {"extension_rounds": 4}}),
        ({"version": 1, "focus": ["読みやすさ"]}, {"version": 1, "focus": ["読みやすさ"], "limits": {"extension_rounds": 4}}),
        ({"version": 1, "focus": [], "limits": {}}, {"version": 1, "focus": [], "limits": {"extension_rounds": 4}}),
        (
            {"version": 1, "focus": [], "limits": {"seconds": 60, "extension_rounds": 2}},
            {"version": 1, "focus": [], "limits": {"seconds": 60, "extension_rounds": 4}},
        ),
    ],
)
def test_write_extension_rounds_keeps_other_settings(main, tmp_path, doc, want):
    if doc is not None:
        _write(main, doc)
    assert recover.write_extension_rounds(main, 4, tmp_path / "lock")[1] == 4
    assert _review(main) == want


def test_a_larger_value_is_not_lowered(main, tmp_path):
    _write(main, {"version": 1, "focus": [], "limits": {"extension_rounds": 6}})
    assert recover.write_extension_rounds(main, 4, tmp_path / "lock") == (6, 6)
    assert _review(main)["limits"]["extension_rounds"] == 6


def test_a_change_after_the_temp_file_is_written_is_kept(main, tmp_path):
    _write(main, {"version": 1, "focus": [], "limits": {"extension_rounds": 2}})
    path = main / ".ndf" / "review.json"
    edited = json.dumps({"version": 1, "focus": ["速さ"], "limits": {"extension_rounds": 2}}).encode()
    reads = iter([path.read_bytes(), edited, edited])

    def read(_p):
        return next(reads)

    assert recover.write_extension_rounds(main, 4, tmp_path / "lock", read=read) == (2, 4)
    assert _review(main) == {"version": 1, "focus": ["速さ"], "limits": {"extension_rounds": 4}}


@pytest.mark.parametrize(
    ("setup", "state"),
    [
        (lambda m: None, "absent"),
        (lambda m: _write(m, {"version": 1, "focus": []}), "writable"),
        (lambda m: (m / ".ndf").symlink_to(m.parent), "linked"),
        (lambda m: _write(m, {"version": 1, "limits": {"rounds": 3}}), "legacy"),
        (lambda m: (m / ".ndf").mkdir() or (m / ".ndf" / "review.json").write_text("{", encoding="utf-8"), "invalid"),
        (lambda m: _write(m, {"version": 2, "profile": "p"}), "invalid"),
        (lambda m: _write(m, {"version": 3, "profiles": {}}), "invalid"),
    ],
)
def test_settings_state(main, setup, state):
    setup(main)
    assert recover.settings_state(main) == state


def test_recovery_reason_has_the_value_only_for_extend():
    assert run_failed.recovery_reason(9, "extend", 4, "u", "chat") == "recovery: stop=9 choice=extend value=4 by=u via=chat"
    assert run_failed.recovery_reason(9, "cancel", None, "u", "lane") == "recovery: stop=9 choice=cancel by=u via=lane"


def test_the_main_clone_path_is_used_for_the_settings(main):
    assert recover.review_path(main) == main / ".ndf" / "review.json"


# --- 見直しで足した確かめ（回答の扱い・今の停止の確かめ・設定の書き換え） ---------------------------------------------------


def test_a_store_not_limited_to_the_user_keeps_no_answer_text(st, main, tmp_path, monkeypatch):
    monkeypatch.setattr(st, "private", False)
    tid, stop = _stopped(st, [NO_EXT])
    with pytest.raises(RuntimeError):
        recover.run_recover(st, _args(tid, stop, "cancel", answer="秘密を含む回答"), tmp_path, Moves(st, fail=1).table())
    (ev,) = _kinds(st, tid, RECOVERY_ANSWERED)
    assert ev.draft.payload["answer"] is None and "秘密" not in json.dumps(ev.draft.payload, ensure_ascii=False)
    pending = _recovery(st, tid)["pending"]
    assert "ask" not in pending and "--answer" not in pending["argv"]
    a = _parse(pending)
    assert a.answer is None and recover.run_recover(st, a, tmp_path, Moves(st).table())["status"] == "ok"


def test_the_first_answer_needs_the_answer_text(st, main, tmp_path):
    tid, stop = _stopped(st, [NO_EXT])
    out = recover.run_recover(st, _args(tid, stop, "cancel", answer=None), tmp_path, Moves(st).table())
    assert (out["status"], out["cause"]["kind"]) == ("stopped", "invalid") and not _kinds(st, tid, RECOVERY_ANSWERED)


def test_a_resent_reopen_returns_the_first_warnings_and_a_quoted_resync(st, main, tmp_path):
    tid, stop = _stopped(st, [NO_EXT])
    to = next(c["to"] for c in _recovery(st, tid)["choices"] if c["choice"] == "reopen")
    left = ["リクエスト q1（/o/q1.json） は未取り下げ: 中身が出したときと違うので消していない"]
    moves = Moves(st, warnings=left)
    first = recover.run_recover(st, _args(tid, stop, "reopen", to=to), tmp_path, moves.table())
    again = recover.run_recover(st, _args(tid, stop, "reopen", to=to), tmp_path, moves.table())
    assert again["status"] == "ok" and len(moves.calls) == 1
    assert first["warnings"] == left and again["warnings"][:-1] == left
    assert run_failed.shell(run_failed.cmd("resync", tid, "--cwd", str(tmp_path))) in again["warnings"][-1]
    # 端末の表示でも、警告の ID・パス・理由と同期のコマンドが切れずに出る
    shown = text_view.render_text(again)
    assert all(f"警告: {w}" in shown.splitlines() for w in again["warnings"])


def test_the_shell_text_quotes_each_argument():
    tid = "sprint:abc:s 1;touch x"
    assert shlex.split(run_failed.shell(run_failed.cmd("resync", tid))) == ["ndf", "progress", "resync", tid]


def test_a_reopen_records_its_warnings_on_the_reopened_stage(st, main):
    tid, _stop = _stopped(st, [NO_EXT])
    to = next(c["to"] for c in _recovery(st, tid)["choices"] if c["choice"] == "reopen")
    a = Namespace(machine_id=tid, stage=to, later="reopen", reason="戻す")
    planned, _seqs = finishing._append_reopen(a, st, lambda _r: None)
    (ev,) = [e for e in _kinds(st, tid, "reopened") if e.draft.row_key == to]
    assert ev.draft.payload["warnings"] == planned.warnings


def test_a_busy_recover_returns_an_unapplied_stop_without_writing(st, main, tmp_path):
    tid, stop = _stopped(st, [NO_EXT])
    moves = Moves(st)
    with recover._recover_lock(st, tid):
        out = recover.run_recover(st, _args(tid, stop, "cancel", answer="--やめる; rm x"), tmp_path, moves.table())
    assert (out["status"], out["cause"]["kind"]) == ("stopped", "store_in_use") and causes.exit_code("store_in_use") != 0
    assert moves.calls == [] and not _kinds(st, tid, RECOVERY_ANSWERED) and result.errors(out) == []
    # 返したコマンドは実物の解析器で元の回答に戻り、端末の表示を貼り付けても同じ引数の並びになる
    again = _parse(out["next"])
    assert (again.choice, again.answer) == ("cancel", "--やめる; rm x")
    shown = next(line for line in text_view.render_text(out).splitlines() if line.startswith("次: "))
    assert shlex.split(shown.removeprefix("次: ")) == out["next"]["argv"]


def test_a_busy_recover_with_a_recorded_answer_omits_the_answer_text(st, main, tmp_path):
    tid, stop = _stopped(st, [NO_EXT])
    with pytest.raises(RuntimeError):
        recover.run_recover(st, _args(tid, stop, "cancel"), tmp_path, Moves(st, fail=1).table())
    with recover._recover_lock(st, tid):
        out = recover.run_recover(st, _args(tid, stop, "cancel"), tmp_path, Moves(st).table())
    assert out["status"] == "stopped" and _parse(out["next"]).answer is None


def test_a_busy_recover_reads_without_waiting_for_a_writer(st, main, tmp_path):
    tid, stop = _stopped(st, [NO_EXT])
    writer = sqlite3.connect(st.path, isolation_level=None)
    writer.execute("BEGIN IMMEDIATE")
    try:
        with recover._recover_lock(st, tid):
            out = recover.run_recover(st, _args(tid, stop, "cancel"), tmp_path, Moves(st).table())
    finally:
        writer.rollback()
        writer.close()
    assert (out["status"], out["cause"]["kind"]) == ("stopped", "store_in_use")


def test_a_busy_resend_after_the_move_succeeds(st, main, tmp_path):
    tid, stop = _stopped(st, [NO_EXT])
    moves = Moves(st)
    first = recover.run_recover(st, _args(tid, stop, "cancel"), tmp_path, moves.table())
    with recover._recover_lock(st, tid):
        again = recover.run_recover(st, _args(tid, stop, "cancel", answer=None), tmp_path, moves.table())
    assert again == first and len(moves.calls) == 1


@pytest.mark.parametrize("key", ["{}#recover", "{}"])
def test_the_run_locks_do_not_follow_a_link(st, tmp_path, key):
    """復旧の排他も、開き直し・打ち直し・中止が取る作業の排他も、ロックのファイルのリンク先にファイルを作らない。"""
    target = tmp_path / "elsewhere"
    store._run_lock_path(st.path, key.format("m1")).symlink_to(target)
    with pytest.raises(durable.StoreConfigBroken), store.run_lock(st, key.format("m1")):
        pass
    assert not target.exists()


def test_a_second_answer_to_the_same_stop_is_not_appended(st, main):
    tid, stop = _stopped(st, [NO_EXT])
    first = {"stop": stop, "choice": "extend", "value": 3, "to": None, "answer": "a", "by": "u", "via": "chat", "answer_id": None}
    recover._append_answer(st, tid, STAGE, first)
    recover._append_answer(st, tid, STAGE, {**first, "choice": "cancel", "value": None})
    (ev,) = _kinds(st, tid, RECOVERY_ANSWERED)
    assert ev.draft.payload["choice"] == "extend"


def test_a_resent_answer_is_not_applied_to_a_later_stop(st, main, tmp_path):
    tid, stop = _stopped(st, [NO_EXT])
    with pytest.raises(RuntimeError):
        recover.run_recover(st, _args(tid, stop, "cancel"), tmp_path, Moves(st, fail=1).table())
    cause = {"kind": "incomplete", "detail": "別の失敗"}
    _append(
        st,
        tid,
        ("retry", "conductor", STAGE, None, "手で打ち直した"),
        ("started", "workflow", STAGE, None, None),
        ("failed", "workflow", STAGE, {"cause": cause, "step": "design-pr-review", "gaps": [NO_EXT]}, None),
    )
    moves = Moves(st)
    out = recover.run_recover(st, _args(tid, stop, "cancel"), tmp_path, moves.table())
    assert (out["status"], out["cause"]["kind"]) == ("stopped", "precondition") and moves.calls == []


def test_the_warnings_of_the_move_are_returned(st, main, tmp_path):
    tid, stop = _stopped(st, [NO_EXT])
    to = next(c["to"] for c in _recovery(st, tid)["choices"] if c["choice"] == "reopen")
    warned = Moves(st, warnings=["GitHub の進捗を同期できない（ndf progress resync で揃える）"])
    out = recover.run_recover(st, _args(tid, stop, "reopen", to=to), tmp_path, warned.table())
    assert out["status"] == "ok" and out["warnings"] == warned.warnings


def test_is_default_review_matches_only_the_default_launch():
    assert DEFAULT_REVIEW[-4] == "--round-pool" and recover.is_default_review("design-pr-review", DEFAULT_REVIEW)
    assert recover.is_default_review("design-pr-review", BARE_REVIEW)
    assert not recover.is_default_review("design-pr-review", [*BARE_REVIEW, "--round-pool"])
    assert recover.is_default_review("design-pr-review", launch_scripts.review_launch("design-pr-review", "5", "develop", "develop"))
    assert not recover.is_default_review("design-pr-review", [*DEFAULT_REVIEW, "--base", "x"])
    assert not recover.is_default_review("design-pr-review", ["my-review", "--pr", "5"])
    assert not recover.is_default_review("design-pr-review", None)


def test_is_default_review_accepts_the_rejections_after_the_round_pool():
    # #5108 の決定 2: 工程から組んだ既定の起動は --round-pool に続けて --gate-rejections <回数> を持つ。前に保存した --round-pool だけの並びも既定
    pooled = [*BARE_REVIEW, "--round-pool", "document-review.g1.r0"]
    assert DEFAULT_REVIEW[-2] == "--gate-rejections" and recover.is_default_review("design-pr-review", DEFAULT_REVIEW)
    assert recover.is_default_review("design-pr-review", [*pooled, "--gate-rejections", "2"])
    assert recover.is_default_review("design-pr-review", pooled)
    assert not recover.is_default_review("design-pr-review", [*pooled, "--gate-rejections", "x"])
    assert not recover.is_default_review("design-pr-review", [*pooled, "--gate-rejections", "-1"])
    assert not recover.is_default_review("design-pr-review", [*pooled, "--gate-rejections"])
    rejections_first = [*BARE_REVIEW, "--gate-rejections", "1", "--round-pool", "document-review.g1.r0"]
    assert not recover.is_default_review("design-pr-review", rejections_first)


def test_is_default_review_also_matches_the_launch_of_the_previous_version():
    # #4716: 版上げの前に保存した起動も既定の起動とみなす（再実行が今の形に組み直す）
    command_of = launch_scripts.review_command("cross-review", "develop")
    legacy = ["sh", "-c", launch_scripts.LEGACY_REVIEW_WITH_PR, "sprint/s1", *command_of]
    assert recover.is_default_review("cross-review", legacy)
    assert recover.is_default_review("cross-review", [*legacy, "--round-pool", "code-review.g0.r0"])
    assert not recover.is_default_review("cross-review", [*legacy, "--base", "x"])


def test_an_edit_while_recording_applying_is_kept(main, tmp_path):
    _write(main, {"version": 1, "focus": [], "limits": {"extension_rounds": 2}})

    def edit(_before, _after):
        _write(main, {"version": 1, "focus": ["速さ"], "limits": {"extension_rounds": 2}})

    assert recover.write_extension_rounds(main, 4, tmp_path / "lock", on_replace=edit) == (2, 4)
    assert _review(main) == {"version": 1, "focus": ["速さ"], "limits": {"extension_rounds": 4}}
    assert os.listdir(main / ".ndf") == ["review.json"]


def test_the_checks_under_the_lock_refuse_a_link_and_another_version(main, tmp_path):
    other = tmp_path / "other"
    other.mkdir()
    (main / ".ndf").symlink_to(other)
    with pytest.raises(recover.Blocked) as linked:
        recover.write_extension_rounds(main, 4, tmp_path / "lock")
    assert linked.value.state == "linked" and os.listdir(other) == []
    (main / ".ndf").unlink()
    _write(main, {"version": 2, "profile": "p"})
    with pytest.raises(recover.Blocked) as versioned:
        recover.write_extension_rounds(main, 4, tmp_path / "lock")
    assert versioned.value.state == "invalid" and _review(main) == {"version": 2, "profile": "p"}


def test_the_mode_of_the_settings_is_kept(main, tmp_path):
    _write(main, {"version": 1, "focus": []})
    path = main / ".ndf" / "review.json"
    path.chmod(0o640)
    recover.write_extension_rounds(main, 4, tmp_path / "lock")
    assert stat.S_IMODE(path.stat().st_mode) == 0o640


def test_a_directory_that_cannot_be_written_is_read_only(main, monkeypatch):
    monkeypatch.setattr(recover.os, "access", lambda *_a, **_k: False)
    assert recover.settings_state(main) == "read_only"
    assert "書き込めず" in recover.blocked_detail(main, "read_only")
