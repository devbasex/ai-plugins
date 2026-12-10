"""`ndf loop` のサブコマンド（開発ループ）。

    ndf loop start <名前> --session <S> [--row <ステートマシンの ID>]  # オーナーのキーを取る（持っていれば延ばす）。レーンの行に結び付ける（#3558）
    ndf loop select <名前> --session <S> --candidates <JSON> [--first <課題>...] [--size <N>]   # 選んで周を始める
    ndf loop sprint <名前> --session <S> --mode <M> --basis <根拠>   # 周のモードを根拠つきで決める（#2923）
    ndf loop exclude <名前> --session <S> --issue <N> --reason <理由>   # 周の途中で課題を外す（#2788）
    ndf loop created <名前> <課題>...                         # 周の中で起票した課題を記録する（#2132）
    ndf loop gate <名前> --pr <N>                             # 設計承認ゲートを出した時点の HEAD を記録する
    ndf loop answer <名前> --pr <N> --answer <回答> [--note <文>]   # ゲートの回答を記録する（#2400・#2714）
    ndf loop released <名前> --version <バージョン>                   # 周で出したバージョンを記録する
    ndf loop lap <名前> --session <S> [--failed] [--failure-key <キー>] [--version <バージョン>...] [--returned] [--unreadable <文>]
    ndf loop stop <名前> --by human|organizer [--reason <文>] [--now]   # 止める要求（#2820）・その場で止める（#2435）
    ndf loop get <名前> [--field <名前>]                      # 読むだけ。次の 1 手を next に返す
    ndf loop close-plan --pace <P> --route <ステップ>... [--mvv] [--record-pr <N>] [--retrospective-due] [--machine <ID>]
    ndf loop review-args --purpose design|code --pr <N> --state-dir <D> --base <B>
    ndf loop acceptance record|show|check|new-run --issue <N> --run <値> ...  # 受け入れ条件の確認の区分（#2144・#1682・#4735。`acceptance`）
    ndf loop design-tests (--issue <N>... | --design <パス>...)   # 設計に名前の出るテストが HEAD にあるか（#2118。`design_tests`）
    ndf loop check-trigger --base <B> [--head <H>] [--exclude <SHA>...] [--threshold <N>]   # 検査のトリガーの行数（#3087。`check_trigger`）

書き込むサブコマンドは、記録の排他の下で記録を読み、判断（`control_decide`）を受けて事象を追記する。断りと止まりは
停止理由の種類と、打てる次の 1 手（`next`）を返す（SF11）。
"""

from __future__ import annotations

import argparse
import json
import os
import time
from dataclasses import replace
from pathlib import Path
from typing import Any, Callable, Optional

from filelock import Timeout

from ndf import cli, contracts, identity
from ndf.adapters import git, github
from ndf.adapters.git import GitError
from ndf.contracts import facts, limits, result
from ndf.core import acceptance_port, places
from ndf.domains import tickets
from ndf.domains.loop import acceptance, acceptance_decide, check_trigger, design_tests
from ndf.domains.loop import control_decide as ctl
from ndf.domains.loop import lap_decide, select_decide, sprint_decide, store
from ndf.domains.loop import record_decide as rec
from ndf.domains.release.approval_decide import APPROVED, REJECTED
from ndf.progress import command, definition, model, run_view
from ndf.progress import store as store_db

TOOL = cli.tool_of(__name__)
# オーナーのキーの期限のコントラクトの名前
LEASE_POLICY = "loop.lease"
# 設計承認ゲートで受ける回答（事実の表 answers の行）
GATE_ANSWERS = (APPROVED, str(facts.row(result.ANSWERS, "request_changes")["id"]), REJECTED)


def _command(step: Optional[ctl.Step], session: Optional[str], cwd: Path) -> Optional[dict[str, Any]]:
    """次の 1 手のコマンド。打った記録と同じリポジトリ（`--cwd`）を引き継ぐ。

    セッションの要る 1 手で打ったセッションを知らない（get・stop など）ときは、`session` を打つ側が埋めるキーにする。
    """
    if step is None:
        return None
    if step.tool != ctl.LOOP_TOOL:
        return result.command(step.tool, *step.args, ask=step.ask)
    args = [TOOL, "--cwd", str(cwd), *step.args]
    ask = step.ask
    if step.session:
        if session is not None:
            args += ["--session", session]
        else:
            ask += ("session",)
    return result.command(*args, ask=ask)


def _outcome(d: ctl.Decision, session: Optional[str], cwd: Path) -> dict[str, Any]:
    nxt = _command(d.next, session, cwd)
    if d.refused:
        assert d.kind is not None
        return result.stopped(TOOL, d.kind, d.summary, next=nxt, metrics=dict(d.metrics))
    items = list(d.items) if d.items else None
    return result.result(TOOL, result.OK, d.summary, items, dict(d.metrics), next=nxt)


def _lap_dict(lap: rec.Lap) -> dict[str, Any]:
    return {
        "lap": lap.number, "issues": list(lap.issues), "remaining": list(lap.remaining),
        "excluded": [{"issue": n, "reason": r} for n, r in lap.excluded], "created": list(lap.created),
        "mode": lap.mode, "basis": lap.basis, "released": list(lap.released), "outcome": lap.outcome, "reason": lap.reason,
    }  # fmt: skip


def view(state: rec.LoopState) -> dict[str, Any]:
    """記録の読み取りの値（get が返す）。"""
    stop = state.stopped if state.stopped is not None else state.requested
    return {
        "status": state.status,
        "stop": {"by": stop.by, "reason": stop.reason} if stop is not None else None,
        "holder": state.holder,
        "row": state.row,
        "laps": [_lap_dict(lap) for lap in state.laps],
        "current": _lap_dict(state.current) if state.current is not None else None,
        "rejections": state.rejections(),
        "created": sorted({n for lap in state.laps for n in lap.created}),
    }


def _hub(cwd: Path) -> github.GitHub:
    return github.GitHub(git.Git(cwd).remote_repo(), github.client())


def head_of(cwd: Path, pr: int) -> str:
    """PR の今の HEAD（GitHub から 1 回だけ読む）。テストが差し替える。"""
    return _hub(cwd).pull(pr).head_sha


def _candidates(path: Path) -> list[select_decide.Row]:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise select_decide.CandidateError(f"候補のファイル {path} を読めない: {exc}") from None
    return select_decide.rows_of(raw)


def _select(state: rec.LoopState, c: ctl.Ctx, a: argparse.Namespace) -> ctl.Decision:
    rows = _candidates(a.candidates)
    chosen = select_decide.select(rows, select_decide.facts_of(state, a.first, a.size))
    return replace(ctl.open_lap(state, c, chosen.chosen), items=tuple(chosen.items()))


def _lap(state: rec.LoopState, c: ctl.Ctx, a: argparse.Namespace) -> ctl.Decision:
    facts = lap_decide.LapFacts(a.failed, a.failure_key, tuple(a.version), a.returned, unreadable=a.unreadable)
    return ctl.close_lap(state, c, facts, limits.seconds(LEASE_POLICY))


def _answer(state: rec.LoopState, c: ctl.Ctx, a: argparse.Namespace) -> ctl.Decision:
    # HEAD は 1 回だけ読み、比べる値と記録する値に同じものを使う（#2714）
    return ctl.answer(state, c, a.pr, a.answer, head_of(a.cwd, a.pr), a.note)


# 書き込むサブコマンドの判断の呼び出し（記録を畳んだ状態・文脈・引数 → 判断。選定は選んだ行を判断の items に持つ）
Write = Callable[[rec.LoopState, ctl.Ctx, argparse.Namespace], ctl.Decision]


def _write(a: argparse.Namespace) -> dict[str, Any]:
    loop = store.open_store(a.name, a.cwd)
    session = a.session if "session" in a else None
    with loop.locked():
        state = rec.fold(loop.read())
        decision = a.write(state, ctl.Ctx(a.name, session, time.time()), a)
        if not decision.refused:
            loop.append(decision.events)
    return _outcome(decision, session, a.cwd)


def _get(a: argparse.Namespace) -> dict[str, Any]:
    state = rec.fold(store.open_store(a.name, a.cwd).read())
    values = view(state)
    shown = {a.field: values[a.field]} if a.field is not None else values
    summary = f"ループ {a.name}: {state.status}（周 {len(state.laps)} 回）"
    return result.result(
        TOOL, result.OK, summary, [shown], {"status": state.status}, next=_command(ctl.next_step(state, a.name), None, a.cwd)
    )


def machine_bundle(cwd: Path, machine_id: Optional[str]) -> Optional[int]:
    """ステートマシン `machine_id` の文脈が、まとめの PR で入ったリリース（`run_view.unrecorded_release`）なら、まとめの PR の番号。
    ID が無ければ None（文脈を読まない）。番号が正の整数でなければ `model.Refused`（呼び手が停止の結果にする）。"""
    if machine_id is None:
        return None
    context = command.machine_context(command.read_own_current(cwd, machine_id))
    if not run_view.unrecorded_release(context):
        return None
    raw = str(context[run_view.RELEASE_BUNDLE])
    # 番号の形は文脈のスキーマ（`release_bundle`）で確かめる。スキーマが断る値は読めない文脈として止める
    if contracts.schema_errors({run_view.RELEASE_BUNDLE: raw}, definition.CONTEXT):
        raise model.Refused(f"文脈の {run_view.RELEASE_BUNDLE} {raw!r} が正の PR 番号でない")
    return int(raw)


def _close_plan(a: argparse.Namespace) -> dict[str, Any]:
    paces = [p for name in ("plain_pace", "mvv_pace") for p in contracts.schema_enum(definition.CONTEXT, f"/$defs/{name}")]
    try:
        bundle = machine_bundle(a.cwd, a.machine)
    except (model.Refused, store_db.StoreNotReady) as exc:
        return result.stopped(TOOL, "precondition", f"ステートマシン {a.machine} の文脈を読めない: {exc}")
    facts = sprint_decide.CloseFacts(a.pace, tuple(a.route), a.mvv, a.record_pr, a.retrospective_due, bundle)
    plan = sprint_decide.close_plan(facts, paces)
    metrics = {"record_pr": plan.record_pr, "verify": plan.verify, "pace": plan.pace}
    if plan.bundle is not None:
        metrics["bundle"] = plan.bundle
    return result.result(TOOL, result.OK, f"閉じの手順 {len(plan.steps)} 件", [{"steps": list(plan.steps)}], metrics)


def review_args(purpose: str, pr: int, state_dir: str, base: str) -> list[str]:
    """設計のプラン（design）と検査のプラン（code）の差し込み `{{review}}` の値。"""
    entry = identity.FIXED_WORDS["entrypoint"]
    return [entry, "cross-review", "run", "--pr", str(pr), "--state-dir", state_dir, "--base", base, "--purpose", purpose]


def _review_args(a: argparse.Namespace) -> dict[str, Any]:
    args = review_args(a.purpose, a.pr, a.state_dir, a.base)
    return result.result(TOOL, result.OK, f"{a.purpose} のレビューの起動の引数", [{"review": args}])


def _named(sub: Any, cmd: str, help_text: str, write: Optional[Write] = None, session: bool = False) -> argparse.ArgumentParser:
    p = sub.add_parser(cmd, help=help_text)
    p.add_argument("name")
    p.set_defaults(write=write, handler=_get if write is None else _write)
    if session:
        p.add_argument("--session", required=True, help="打ったセッションの識別子")
    return p


def _add_writes(sub: Any) -> None:
    t = _named(sub, "start", "オーナーのキーを取る", lambda s, c, a: ctl.start(s, c, limits.seconds(LEASE_POLICY), a.row, a.takeover), True)
    t.add_argument("--row", default=None, help="結び付けるレーンの行のステートマシンの ID（`ndf progress new --loop` の結果）")
    t.add_argument(
        "--takeover", action="store_true", help="同じ作業のループなら、ほかのセッションの期限内のキーも引き継ぐ（--row が要る。#4575）"
    )
    s = _named(sub, "select", "候補から課題を選んで周を始める", _select, True)
    s.add_argument("--candidates", type=Path, required=True, help="候補の行の JSON の配列のファイル")
    s.add_argument("--first", type=int, nargs="*", default=[], help="先頭に選ぶ課題（直して出し直すと回答した課題）")
    s.add_argument("--size", type=int, default=1, help="周に入れる課題の数")
    m = _named(
        sub, "sprint", "周のモードを根拠つきで決める", lambda s, c, a: ctl.decide_mode(s, c, a.mode, a.basis, definition.modes()), True
    )
    m.add_argument("--mode", required=True)
    m.add_argument("--basis", required=True, help="モードの判定の根拠")
    x = _named(sub, "exclude", "周の途中で課題を外す", lambda s, c, a: ctl.exclude(s, c, a.issue, a.reason), True)
    x.add_argument("--issue", type=int, required=True)
    x.add_argument("--reason", required=True)
    made = _named(sub, "created", "周の中で起票した課題を記録する", lambda s, c, a: ctl.created(s, c, a.issues))
    made.add_argument("issues", type=int, nargs="+")
    g = _named(sub, "gate", "設計承認ゲートを出した時点の HEAD を記録する", lambda s, c, a: ctl.gate(s, c, a.pr, head_of(a.cwd, a.pr)))
    g.add_argument("--pr", type=int, required=True)
    w = _named(sub, "answer", "設計承認ゲートの回答を記録する", _answer)
    w.add_argument("--pr", type=int, required=True)
    w.add_argument("--answer", required=True, choices=GATE_ANSWERS)
    w.add_argument("--note", default="", help="変更要求の理由など")
    v = _named(sub, "released", "周で出したバージョンを記録する", lambda s, c, a: ctl.released(s, c, a.version))
    v.add_argument("--version", required=True)
    lp = _named(sub, "lap", "周を締める", _lap, True)
    lp.add_argument("--failed", action="store_true", help="手順の失敗のマーカー")
    lp.add_argument("--failure-key", default=None)
    lp.add_argument("--version", action="append", default=[], help="この周で出したバージョン（記録に無いもの）")
    lp.add_argument("--returned", action="store_true", help="リリースを承認されずに人へ戻した")
    lp.add_argument("--unreadable", default=None, help="バージョンの記録を読めなかった理由")
    st = _named(sub, "stop", "止める要求を置く", lambda s, c, a: ctl.stop(s, c, a.by, a.reason, a.now))
    st.add_argument("--by", required=True, choices=ctl.STOP_BY)
    st.add_argument("--reason", default="")
    st.add_argument("--now", action="store_true", help="周の境を待たずにその場で止める")


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog=f"{identity.FIXED_WORDS['entrypoint']} {TOOL}")
    p.add_argument("--cwd", type=Path, default=None, help="対象のリポジトリの中の位置（既定はカレントディレクトリ）")
    sub = p.add_subparsers(dest="command", required=True)
    _add_writes(sub)
    _named(sub, "get", "記録を読む").add_argument("--field", choices=tuple(view(rec.LoopState())), default=None)
    c = sub.add_parser("close-plan", help="スプリントの閉じの手順と要否を決める")
    c.set_defaults(handler=_close_plan)
    c.add_argument("--pace", required=True)
    c.add_argument("--route", nargs="+", required=True, choices=sprint_decide.ROUTE_STAGES)
    c.add_argument("--mvv", action="store_true", help="MVV の判定がある")
    c.add_argument("--record-pr", type=int, default=None, help="リリース記録の PR の番号（0 は記録なし）")
    c.add_argument("--retrospective-due", action="store_true")
    c.add_argument(
        model.MACHINE_FLAG,
        default=None,
        help="スプリントのステートマシンの ID。文脈がまとめの PR で入ったリリース（release_bundle があり release_pr が無い）なら、"
        "記録なしで組み、まとめの PR の番号を metrics の bundle に載せる",
    )
    r = sub.add_parser("review-args", help="レビューの起動の引数を組む")
    r.set_defaults(handler=_review_args)
    r.add_argument("--purpose", required=True, choices=("design", "code"), help="cross-review run の --purpose")
    r.add_argument("--pr", type=int, required=True)
    r.add_argument("--state-dir", required=True)
    r.add_argument("--base", required=True)
    acceptance.add_parsers(sub)
    design_tests.add_parser(sub)
    check_trigger.add_parser(sub)
    return p


def _run(a: argparse.Namespace) -> dict[str, Any]:
    a.cwd = Path(os.path.realpath(a.cwd if a.cwd is not None else Path.cwd()))
    try:
        return a.handler(a)
    except (
        select_decide.CandidateError,
        sprint_decide.SprintError,
        store.StoreError,
        rec.RecordError,
        acceptance_decide.AcceptanceError,
    ) as exc:
        return result.stopped(TOOL, ctl.INVALID, str(exc))
    except Timeout as exc:
        return result.stopped(TOOL, "store_in_use", f"開発ループの記録の排他を取れない: {exc}")
    except GitError as exc:
        return result.stopped(TOOL, ctl.PRECONDITION, f"git のリポジトリの中で打つ: {exc}")
    except places.PlaceError as exc:
        return result.stopped(TOOL, exc.kind, exc.detail)
    except tickets.FAILURES as exc:
        return result.stopped(TOOL, ctl.PRECONDITION, str(exc))
    except github.GitHubError as exc:
        kind = "infra_wait" if exc.retry_after is not None else "unknown"
        return result.stopped(TOOL, kind, str(exc), retry_after=exc.retry_after)


def main(argv: list[str]) -> int:
    return result.emit(acceptance_port.with_overwrites(_run(_parser().parse_args(argv))))
