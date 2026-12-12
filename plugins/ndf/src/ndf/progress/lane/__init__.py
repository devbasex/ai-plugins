"""レーンのステートマシン（#3097）: レーンの中のスプリントの順番表と、書き込みが通る計画の決まり（レーンをまたぐ制約）。

ステートマシンは 3 ステップある。計画のステートマシン（オーガナイザーが持つ。`ndf.progress.plan`）→ レーンのステートマシン（レーンの conductor が
持つ。このモジュール）→ スプリントのステートマシン（`ndf progress`）。

- レーンのステートマシンの行はスプリント 1 つで、状態は 未着手・実行中（スプリントのステートマシンの ID を持つ）・完了・中止
- レーンのステートマシンへ事象を書くのはこのモジュールの関数だけで、書く前に計画の決まり（触る場所の重なり I13・
  別のレーンの `after` が指す行 I18・レーンの間の課題の重なり I19・`after` の輪 I21・行の位置 I12a）で確かめる
- 計画の決まりは計画のステートマシンの事象を畳み込んで読む（`fold_plan`）。畳み込み（`lane.fold`）と判定（`lane.rules`）は
  純粋な関数で、DB を読まない。型と状態の語は `lane.types` にあり、このモジュールが同じ名前で公開する
- 回答の事象（`row_answered`）の後に conductor が `ndf progress next` を打ったマーカー（`row_resumed`）が無い行は、
  「回答の後の next 待ち」として読める（`awaiting_next`）
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

import sqlalchemy as sa

from ndf import identity
from ndf.adapters.git import Git, GitError
from ndf.contracts import result
from ndf.core import durable
from ndf.progress import command, definition, model, stages, store
from ndf.progress.lane.fold import apply_merge_files as apply_merge_files
from ndf.progress.lane.fold import fold_lane as fold_lane
from ndf.progress.lane.fold import fold_plan as fold_plan
from ndf.progress.lane.fold import input_seq as input_seq
from ndf.progress.lane.machine_rows import MachineRow as MachineRow
from ndf.progress.lane.machine_rows import machines_by_id as machines_by_id
from ndf.progress.lane.machine_rows import machines_by_name as machines_by_name
from ndf.progress.lane import rules as rules
from ndf.progress.lane.rules import (
    DESIGN_STAGE as DESIGN_STAGE,
    after_met as after_met,
    row_touches as row_touches,
    row_scope as row_scope,
    touches_meet as touches_meet,
    Touch as Touch,
    change_errors as change_errors,
    Overlap as Overlap,
    PlanSide as PlanSide,
    RowRef as RowRef,
    final_seq as final_seq,
    seq_of as seq_of,
    ordered_since as ordered_since,
    overlap_pairs as overlap_pairs,
    touches_unsettled as touches_unsettled,
    plan_complete as plan_complete,
    plan_errors as plan_errors,
    touch_hit as touch_hit,
)
from ndf.progress.lane import waits as waits
from ndf.progress.lane.waits import (
    next_row as next_row,
    wakeable_lanes as wakeable_lanes,
    observation_urgent as observation_urgent,
    lane_state as lane_state,
    phase_of as phase_of,
    occupants as occupants,
    registered_phases as registered_phases,
    spec_overlaps as spec_overlaps,
    implementation_wait as implementation_wait,
    touches_wait as touches_wait,
    phase_wait as phase_wait,
    held_waits as held_waits,
)
from ndf.progress.lane.types import (
    CANCELLED as CANCELLED,
    COMPLETED as COMPLETED,
    DONE_STATES as DONE_STATES,
    LANE_HELD as LANE_HELD,
    LANE_ROW_ENDED as LANE_ROW_ENDED,
    ROW_ENTERED as ROW_ENTERED,
    ROW_DRIFT_REVIEWED as ROW_DRIFT_REVIEWED,
    ROW_HELD as ROW_HELD,
    BaseRef as BaseRef,
    HoldItem as HoldItem,
    HoldResult as HoldResult,
    PAUSED as PAUSED,
    PENDING as PENDING,
    PHASE_WAIT as PHASE_WAIT,
    PLAN_ROW as PLAN_ROW,
    RUNNING as RUNNING,
    WAITING_AFTER as WAITING_AFTER,
    Lanes as Lanes,
    LaneRow as LaneRow,
    LaneSpec as LaneSpec,
    OwnSprint as OwnSprint,
    PlanView as PlanView,
    Request as Request,
    RowSeed as RowSeed,
    RowTouches as RowTouches,
    ScopeChange as ScopeChange,
    TOUCHES_FOUND as TOUCHES_FOUND,
    FAILURES as FAILURES,
    UNVERIFIED as UNVERIFIED,
    MERGE_FILES_SET as MERGE_FILES_SET,
    TOUCHES_COMPARED as TOUCHES_COMPARED,
    TOUCHES_OVERLAP as TOUCHES_OVERLAP,
    TOUCHES_RETRY as TOUCHES_RETRY,
    Wait as Wait,
    foreign_repo as foreign_repo,
    new_sprint_args as new_sprint_args,
    row_mode as row_mode,
    sprint_name as sprint_name,
)

# 行のキーの接頭辞（r1・r2…）
ROW_PREFIX = "r"
# 計画が記録する形の番号のキー。違えばレーンを起動しない（docs/specifications/ndf-rebuild.md の決定 86）
FORMAT_KEYS = ("store_format", "format", "table_version")
# 計画の決まりを確かめて書く操作の排他のキーの接頭辞（store.run_lock のキーと値を分ける）
PLAN_LOCK_PREFIX = "plan-write:"


class FormatMismatch(Exception):
    """計画が記録した形の番号と自分のものが違う。"""

    kind = "format_mismatch"


def current_formats() -> dict[str, int]:
    """自分の形の番号（チェックアウトの保存先・耐久の記録の呼び出しの順・ステートマシンの表のバージョン）。"""
    return dict(zip(FORMAT_KEYS, (durable.STORE_FORMAT, durable.FORMAT, store.SCHEMA_VERSION), strict=True))


def ndf_version() -> Optional[str]:
    """自分の NDF のバージョン（plugin.json の version）。読めなければ None。"""
    manifest = identity.ROOT / ".claude-plugin" / "plugin.json"
    try:
        return str(json.loads(manifest.read_text(encoding="utf-8"))["version"])
    except (OSError, ValueError, KeyError):  # noqa: NDF401 ファイル: バージョンが読めなければバージョンの比べを飛ばす
        return None


def format_check(view: PlanView, now: Mapping[str, Any], version: Optional[str]) -> list[str]:
    """計画が記録した形の番号と自分のものを比べる。形が違えば `FormatMismatch`、NDF のバージョンだけが違えば警告の文を返す。"""
    diff = [f"{k}: 計画 {view.formats.get(k)}・自分 {now[k]}" for k in FORMAT_KEYS if view.formats.get(k) != now[k]]
    if diff:
        raise FormatMismatch(f"計画 {view.name} の形の番号が自分と違う: {'; '.join(diff)}")
    if view.ndf_version is not None and version is not None and view.ndf_version != version:
        return [
            f"計画 {view.name} を作った NDF のバージョン {view.ndf_version} と自分のバージョン {version} が違う（形は同じなので続ける）"
        ]
    return []


# --- DB の読み書き ---------------------------------------------------------------------------------


def lane_table_name(plan: str, lane: str) -> str:
    return f"{plan}/{lane}"


def read_plan(conn: sa.Connection, plan_id: str) -> tuple[PlanView, list[model.Event]]:
    meta = store.read_machine(conn, plan_id)
    if meta is None or meta["level"] != "plan":
        raise model.Refused(f"計画のステートマシン {plan_id} は無い")
    events = store.read_events(conn, plan_id)
    view = fold_plan(plan_id, events, meta["repo"])
    return replace(view, design_modes=definition.modes_with_stage(DESIGN_STAGE)), events


def read_lanes(conn: sa.Connection, view: PlanView) -> dict[str, list[model.Event]]:
    """計画のレーンごとの、レーンのステートマシンの事象。"""
    return {name: store.read_events(conn, spec.machine_id) for name, spec in view.lanes.items()}


def folded(events: Mapping[str, list[model.Event]]) -> dict[str, list[LaneRow]]:
    return {name: fold_lane(evs) for name, evs in events.items()}


def read_view(conn: sa.Connection, plan_id: str) -> tuple[PlanView, dict[str, list[LaneRow]]]:
    """計画のステートマシンの畳み込みと、レーンごとの順番表の行。

    設計の記録を持つ実装前のスプリントの行には、スプリントの文脈の今の `design_pr` を載せる（#4295 の決定 3）。
    判定の入力の番号（`input_seqs`）には、レーンのステートマシンの番号を足す（#5298）。"""
    view, _ = read_plan(conn, plan_id)
    events = read_lanes(conn, view)
    rows = folded(events)
    seqs = {**view.input_seqs, **{view.lanes[name].machine_id: input_seq(evs) for name, evs in events.items()}}
    # 同じ入力で断った組を設計 PR を読む行から除くので、レーンの番号を足した後の計画を渡す
    view = replace(view, input_seqs=seqs)
    return replace(view, current_design_prs=_current_design_prs(conn, view, rows)), rows


def sprint_context(conn: sa.Connection, sprint_id: str) -> dict[str, Any]:
    """スプリントの文脈（作成の時点の値に工程の出力を重ねたもの）。"""
    current = command.read_current(conn, sprint_id)
    return stages.compose_context(current.raw["context"], stages.recorded_outputs(current.events, current.rev))


def context_design_pr(context: Mapping[str, Any]) -> Optional[int]:
    """文脈の `design_pr`（無いか番号でなければ None）。"""
    got = str(context[stages.DESIGN_PR]) if stages.DESIGN_PR in context else ""
    return int(got) if got.isdigit() else None


def _current_design_prs(conn: sa.Connection, view: PlanView, rows: Mapping[str, list[LaneRow]]) -> dict[tuple[str, str], Optional[int]]:
    """設計の記録を持つ実行中のスプリントの行の、今の `design_pr`。設計中の行（`touches_wait` が使う）と、`Lift` が
    今の設計 PR と突き合わせる行（`rules.lift_rows`。実装に入った後で設計を開き直した行を含む。#5298）だけを読む。"""
    found: dict[tuple[str, str], Optional[int]] = {}
    paired = rules.lift_rows(view, rows)
    for name in view.lanes:
        for row in rows[name]:
            got = view.touches.get((name, row.key))
            if got is None or got.design_seq == 0 or row.state != RUNNING or not row.sprint_id:
                continue
            if not row.design_phase and (name, row.key) not in paired:
                continue
            try:
                found[(name, row.key)] = context_design_pr(sprint_context(conn, row.sprint_id))
            except command.STOPPABLE:  # noqa: S112 ファイル: 文脈を読めないスプリントの行は、今の番号が分からないので待たせない
                continue
    return found


def _new_key(events: list[model.Event]) -> str:
    added = [e.draft for e in events if e.draft.kind == "row_added"]
    return f"{ROW_PREFIX}{len(added) + 1}"


def _with(events: list[model.Event], draft: model.EventDraft) -> list[model.Event]:
    """確かめるために、下書きを書いた後の事象の並び（番号と時刻は仮）。"""
    last = events[-1] if events else None
    seq = last.seq + 1 if last is not None else 1
    at = last.at if last is not None else datetime.min
    return [*events, model.Event(seq, at, model.recorded("lane", draft))]


def lock_plan(conn: sa.Connection, plan_id: str) -> None:
    """計画の決まりを確かめて書く操作を、計画ごとにトランザクションの終わりまで直列にする。

    レーンをまたぐ決まり（I13・I19 など）は全レーンを読んで確かめるが、書くのは 1 つのレーンのステートマシンだけである。
    PostgreSQL では別のレーンへの同時の書き込みが互いの未確定の変更を見ずに検査を通るため、計画のキーの
    `pg_advisory_xact_lock` で待ち合わせる。SQLite は書き込みのトランザクションが 1 つに限られるので何もしない。
    取った計画は接続の記録（`store.PLAN_LOCKS_KEY`。接続を返すときに `store.borrow` が消す）に覚え、同じトランザクションの
    2 回目からは SQL を送らない。セーブポイントの中で初めて取った排他は、戻すと外れるので覚えない。
    """
    if conn.dialect.name != "postgresql":
        return
    taken = conn.info.setdefault(store.PLAN_LOCKS_KEY, set())
    if plan_id in taken:
        return
    key = int.from_bytes(hashlib.sha256(f"{PLAN_LOCK_PREFIX}{plan_id}".encode()).digest()[:4], "big", signed=True)
    conn.execute(sa.text("SELECT pg_advisory_xact_lock(:space, :key)"), {"space": store.PG_LOCK_SPACE, "key": key})
    if not conn.in_nested_transaction():
        taken.add(plan_id)


def checked_write(conn: sa.Connection, plan_id: str, lane: str, drafts: list[model.EventDraft]) -> list[int]:
    """レーンのステートマシンへ組み換えと状態の下書きを書く唯一の関数。1 件ずつ計画の決まりで確かめ、新しく当たる箇所があれば `Refused`。

    計画の決まりの判定は書く前の状態と比べ、書き込みで新しく生まれた違反だけを断る（前からある違反で
    無関係の組み換えを止めない）。読む前に計画の排他（`lock_plan`）を取る。
    """
    lock_plan(conn, plan_id)
    view, _ = read_plan(conn, plan_id)
    _require_lane(view, lane)
    events = read_lanes(conn, view)
    last = events[lane][-1].seq if events[lane] else 0
    for draft in drafts:
        rows = folded(events)
        before = set(plan_errors(view, rows))
        errs = change_errors(view, rows[lane], lane, draft)
        events = {**events, lane: _with(events[lane], draft)}
        errs += [e for e in plan_errors(view, folded(events)) if e not in before]
        if errs:
            raise model.Refused("; ".join(errs))
    return store.append_events(conn, view.lanes[lane].machine_id, drafts, last)


def _seed_payload(seed: RowSeed) -> dict[str, Any]:
    """最初の行の `row_added` の値。作業から作る行は作業の名前と触る場所も書く（#4550）。"""
    payload: dict[str, Any] = {"input": seed.input, "index": None}
    if seed.work is not None:
        payload.update(work=seed.work, touches=[] if seed.touches is None else list(seed.touches))
    return payload


def lane_key(repo: str, plan: str, lane: str) -> tuple[str, str, str]:
    """レーンのステートマシンの ID の組（種類・リポジトリ・表の名前）。"""
    return ("lane", repo, lane_table_name(plan, lane))


def create_lane(conn: sa.Connection, key: tuple[str, str, str], plan_id: str, seeds: Sequence[RowSeed]) -> str:
    """レーンのステートマシンを作り、最初の順番表の行を未着手で書く（作るのはオーガナイザー）。`key` は（リポジトリ, 計画, レーン）。

    計画の決まりの検査は、呼び手（計画のステートマシンの関数）が全レーンを作った後に 1 度だけ行う。
    """
    drafts = [
        model.EventDraft("row_added", "organizer", k, payload=_seed_payload(s)) for k, s in zip(first_keys(seeds), seeds, strict=True)
    ]
    return store.create_machine(conn, lane_key(*key), plan_id, None, drafts)


def first_keys(seeds: Sequence[RowSeed]) -> list[str]:
    """`create_lane` が最初の順番表の行に付けるキー（種の並びの順に r1・r2…）。"""
    return [f"{ROW_PREFIX}{i}" for i in range(1, len(seeds) + 1)]


def _require_lane(view: PlanView, lane: str) -> None:
    if lane not in view.lanes:
        raise model.Refused(f"計画 {view.name} にレーン {lane} は無い")


def _lane_rows(conn: sa.Connection, plan_id: str, lane: str) -> tuple[PlanView, dict[str, list[LaneRow]]]:
    view, rows = read_view(conn, plan_id)
    _require_lane(view, lane)
    return view, rows


def _row(rows: list[LaneRow], key: str, lane: str) -> LaneRow:
    found = next((r for r in rows if r.key == key), None)
    if found is None:
        raise model.Refused(f"レーン {lane} に行 {key} は無い")
    return found


@dataclass(frozen=True)
class RowChange:
    """順番表の 1 行の変更のリクエスト。`index` は並びの位置（0 が先頭。None なら末尾）。"""

    actor: str
    reason: Optional[str] = None
    index: Optional[int] = None


def add_row(conn: sa.Connection, plan_id: str, lane: str, inp: dict[str, Any], change: RowChange) -> str:
    """順番表へ行を足す（未着手）。足した行のキーを返す。"""
    view, _ = _lane_rows(conn, plan_id, lane)
    key = _new_key(store.read_events(conn, view.lanes[lane].machine_id))
    payload = {"input": inp, "index": change.index}
    checked_write(conn, plan_id, lane, [model.EventDraft("row_added", change.actor, key, reason=change.reason, payload=payload)])
    return key


def move_row(conn: sa.Connection, plan_id: str, lane: str, key: str, change: RowChange) -> None:
    _, rows = _lane_rows(conn, plan_id, lane)
    _row(rows[lane], key, lane)
    draft = model.EventDraft("row_moved", change.actor, key, reason=change.reason, payload={"index": change.index})
    checked_write(conn, plan_id, lane, [draft])


def cancel_row(conn: sa.Connection, plan_id: str, lane: str, key: str, change: RowChange) -> None:
    _, rows = _lane_rows(conn, plan_id, lane)
    _row(rows[lane], key, lane)
    checked_write(conn, plan_id, lane, [model.EventDraft("row_cancelled", change.actor, key, reason=change.reason)])


def carry_issues(conn: sa.Connection, plan_id: str, lane: str, from_row: str, issues: list[int], reason: str) -> str:
    """設計承認ゲートで外した課題を、同じレーンの順番表の次の行（外した行のすぐ後ろ）へ足す（受け入れ条件 3）。

    after 付きの新しいレーンを作らない。承認ゲートの回答からこの関数を呼ぶのは承認ゲートの子（#3295）である。
    すぐ後ろに終わった行（待ちへ戻した回答が取り消した行など）があれば、その後ろへ足す（I12a は終わった行より前を断る）。
    """
    _, rows = _lane_rows(conn, plan_id, lane)
    src = _row(rows[lane], from_row, lane)
    index = [r.key for r in rows[lane]].index(from_row) + 1
    while index < len(rows[lane]) and rows[lane][index].state != PENDING:
        index += 1
    inp = {"kind": "sprint", "issues": sorted(set(issues)), "args": src.args}
    return add_row(conn, plan_id, lane, inp, RowChange("conductor", reason, index))


def own_sprints(conn: sa.Connection, view: PlanView, refs: Sequence[tuple[str, str]]) -> dict[tuple[str, str], OwnSprint]:
    """（レーン, 行のキー）の並びの行のスプリント（レーンを親に持ち `sprint_name` の名前を持つもの）を 1 回の SQL で探す。"""
    pairs = {}
    for lane, key in refs:
        _require_lane(view, lane)
        pairs[(lane, key)] = (view.lanes[lane].machine_id, sprint_name(view.name, lane, key))
    found = machines_by_name(conn, list(pairs.values()))
    out = {}
    for ref, (parent, name) in pairs.items():
        machines = found[(parent, name)] if (parent, name) in found else []
        one = machines[0] if len(machines) == 1 else None
        out[ref] = OwnSprint(name, one, () if one else tuple(machines))
    return out


def _own_refusal(lane: str, key: str, own: OwnSprint, sprint_id: str) -> Optional[str]:
    """`sprint_id` が行 `<レーン>/<行>` のスプリントで終わっていなければ None、そうでなければ断る文。"""
    row = f"行 {lane}/{key}"
    if own.candidates:
        ids = ", ".join(f"`{m.id}`" for m in own.candidates)
        return f"{row} の行のスプリント `{own.name}` を 1 つに決められない（候補: {ids}）。利用者へ戻す"
    if own.found is None:
        return f"{row} の行のスプリント `{own.name}` が無い"
    if own.found.id != sprint_id:
        return f"`{sprint_id}` は {row} のスプリントでない。渡すべき ID: `{own.found.id}`"
    if model.is_terminal(own.found.state):
        return f"{row} のスプリント `{sprint_id}` は{model.label(own.found.state)}で、行を始められない"
    return None


def _missing_own(conn: sa.Connection, view: PlanView, lane: str, row: LaneRow, refusal: str) -> model.Refused:
    """行のスプリントが無いときの断り。作るコマンドを `next` に載せる。同じ ID のスプリントが別の親か親なしで既にあれば、
    作り直しても ID の重複で断られるので、コマンドの代わりに今の ID と親を示す。レーンが計画と別のリポジトリを定義していれば、
    作る作業場所を解決できず、計画の側に作ってしまうので、コマンドを示さない（起動の `launch.check_repo` と同じ断り）。"""
    foreign = foreign_repo(view, lane)
    if foreign is not None:
        return model.Refused(f"{refusal}。{foreign}。利用者へ戻す")
    taken = store.read_machine(conn, model.machine_id("sprint", str(view.repo), sprint_name(view.name, lane, row.key)))
    if taken is not None:
        parent = f"親は `{taken['parent_id']}`" if taken["parent_id"] else "親なし"
        table = view.lanes[lane].machine_id
        detail = f"同じ ID のスプリント `{taken['id']}` が既にあり（{parent}）、レーンの `{table}` を親にして作り直せない。利用者へ戻す"
        return model.Refused(f"{refusal}。{detail}", current_id=taken["id"])
    new = new_sprint_args(view.name, lane, view.lanes[lane].machine_id, row)
    if new is None or "" in new:  # 作れない種類の行か、空の引数が残ってコマンドを示せない行
        return model.Refused(refusal)
    return model.Refused(f"{refusal}。next のコマンドで作り、返った ID を渡す", next=result.command(*new))


def start_row(conn: sa.Connection, plan_id: str, lane: str, key: str, sprint_id: str) -> list[str]:
    """スプリントの開始: 行へスプリントのステートマシンの ID を書き、実行中にする（書くのはレーンの conductor）。

    ID は、行のスプリント（`own_sprints`）を指し終わっていないものだけを受け、ほかは `Refused`（#4685）。
    計画が記録した形の番号と自分のものを比べ、違えば `FormatMismatch`。NDF のバージョンだけが違えば止めずに、
    行の事象（`row_started` の `ndf_version_mismatch`）に残し、警告の文を返す（P3-1）。
    """
    lock_plan(conn, plan_id)
    view, rows = _lane_rows(conn, plan_id, lane)
    if view.state != RUNNING:
        raise model.Refused(f"計画 {view.name} は{model.label(view.state)}で、スプリントを始められない")
    nxt = next_row(view, rows, lane)
    if nxt is None or nxt["row"] != key:
        raise model.Refused(f"行 {lane}/{key} はレーンの次に始める行でない（次の行: {nxt['row'] if nxt else '無し'}）")
    if nxt["waiting_after"]:
        raise model.Refused(f"行 {lane}/{key} の after がまだ満たされていない: {', '.join(nxt['waiting_after'])}")
    version = ndf_version()
    warnings = format_check(view, current_formats(), version)
    own = own_sprints(conn, view, [(lane, key)])[(lane, key)]
    refusal = _own_refusal(lane, key, own, sprint_id)
    if refusal:
        if own.found is None and not own.candidates:
            raise _missing_own(conn, view, lane, _row(rows[lane], key, lane), refusal)
        raise model.Refused(refusal)
    # gated: フェーズの待ちを持つバージョンで始めた行（I13 のグラフが設計中の行と読む。決定 14）
    payload: dict[str, Any] = {"sprint_id": sprint_id, "gated": True}
    if warnings:
        payload["ndf_version_mismatch"] = {"plan": view.ndf_version, "self": version}
    checked_write(conn, plan_id, lane, [model.EventDraft("row_started", "conductor", key, payload=payload)])
    return warnings


def names_own_sprint(view: PlanView, lane: str, key: str, machine: Optional[Mapping[str, Any]]) -> bool:
    """読んだスプリントのステートマシンの記録が、行 `<レーン>/<行>` のスプリント（レーンを親に持ち `sprint_name` の名前を持つ）か。"""
    return (
        machine is not None
        and machine["level"] == "sprint"
        and machine["parent_id"] == view.lanes[lane].machine_id
        and machine["name"] == sprint_name(view.name, lane, key)
    )


def sprint_row(conn: sa.Connection, sprint_id: str, lock: bool = False) -> Optional[tuple[str, str, LaneRow]]:
    """スプリントの ID を記録し、その ID が行のスプリントを指すレーンの行（計画の ID, レーン, 行）。無ければ None（#4685）。

    レーンの外のスプリントと、行のスプリントでない ID を記録した行は当たらない。`lock` が真（書くトランザクションの中）なら、
    計画を特定した後に排他（`lock_plan`）を取ってからレーンを読む。
    """
    sprint = store.read_machine(conn, sprint_id)
    parent = store.read_machine(conn, sprint["parent_id"]) if sprint and sprint["parent_id"] else None
    if parent is None or parent["level"] != "lane" or parent["parent_id"] is None:
        return None
    if lock:
        lock_plan(conn, parent["parent_id"])
    view, _ = read_plan(conn, parent["parent_id"])
    lane = next((n for n, s in view.lanes.items() if s.machine_id == parent["id"]), None)
    if lane is None:
        return None
    rows = fold_lane(store.read_events(conn, parent["id"]))
    row = next((r for r in rows if r.sprint_id == sprint_id and names_own_sprint(view, lane, r.key, sprint)), None)
    return (view.machine_id, lane, row) if row else None


def end_row(conn: sa.Connection, sprint_id: str, outcome: str, actor: str) -> Optional[dict[str, Any]]:
    """スプリントの終わりをレーンの行へ写す（決定 17）。行を引いて `end_found` へ渡し、次に始める行を返す。

    スプリントのステートマシンの `completed` か `cancelled` を書いたのと同じトランザクションの中で呼ぶ。
    レーンの行が無ければ何も書かずに None（レーンの外のスプリント）。
    """
    found = sprint_row(conn, sprint_id, lock=True)
    if found is None:
        return None
    return end_found(conn, found, outcome, actor)


def end_found(
    conn: sa.Connection,
    found: tuple[str, str, LaneRow],
    outcome: str,
    actor: str,
    payload: Optional[dict[str, Any]] = None,
    reason: Optional[str] = None,
) -> Optional[dict[str, Any]]:
    """`sprint_row` で引いた行を終える、スプリントの終わりをレーンのステートマシンの行へ写す唯一の関数。次に始める行（無ければ None）を返す。

    `payload` は `row_ended` の中身に足し、`reason` は事象の理由の欄に入れる。
    同じスプリントの行が既に終わっていれば書かずに同じ結果を返す（冪等）。
    行を終えたら、計画へ知らせ `lane_row_ended`（レーン・行・終わり方）を同じトランザクションで書く（#4050）。
    終わった（完了か中止の）計画のステートマシンへは書けないので、知らせを書かない（中止した計画の実行中の行の終わり）。
    """
    plan_id, lane, row = found
    if row.state == RUNNING:
        body: dict[str, Any] = {"sprint_id": row.sprint_id}
        if payload is not None:
            body.update(payload)
        draft = model.EventDraft("row_ended", actor, row.key, state=outcome, reason=reason, payload=body)
        checked_write(conn, plan_id, lane, [draft])
        view, _ = read_plan(conn, plan_id)
        if view.state not in DONE_STATES:
            notice = {"lane": lane, "row": row.key, "outcome": outcome}
            store.append_latest(conn, plan_id, [model.EventDraft(LANE_ROW_ENDED, actor, lane, payload=notice)])
    view, rows = _lane_rows(conn, plan_id, lane)
    return next_row(view, rows, lane)


def record_answer_at(conn: sa.Connection, found: tuple[str, str, LaneRow], answer: dict[str, Any], actor: str = "organizer") -> int:
    """選んだ行へ回答（`row_answered`）を載せ、事象の番号を返す。行は選び直さない。`actor` は書き込み元。"""
    plan_id, lane, row = found
    return checked_write(conn, plan_id, lane, [model.EventDraft("row_answered", actor, row.key, payload={"answer": answer})])[0]


def record_answer(conn: sa.Connection, sprint_id: str, answer: dict[str, Any], actor: str = "organizer") -> Optional[int]:
    """回答を、スプリントを持つレーンの行へ載せる（3346-5）。`actor` は書き込み元（リリースの結果は耐久ワークフローが載せる）。

    載った時点が、そのレーンの conductor が次の `ndf progress next` を打つ契機になる。レーンの外なら None。
    """
    found = sprint_row(conn, sprint_id, lock=True)
    return None if found is None else record_answer_at(conn, found, answer, actor)


def _mark(conn: sa.Connection, sprint_id: str, build: Callable[[LaneRow], model.EventDraft]) -> Optional[int]:
    found = sprint_row(conn, sprint_id, lock=True)
    if found is None:
        return None
    plan_id, lane, row = found
    return checked_write(conn, plan_id, lane, [build(row)])[0]


def record_resumed(
    conn: sa.Connection, sprint_id: str, actor: str, act: Optional[str] = None, answered: Sequence[str] = ()
) -> Optional[int]:
    """conductor が回答の後の `ndf progress next` を打ったマーカー。レーンの外なら None。

    `act` があれば、待機を出る手の受領として中身に `act` と受け取った承認のキー `answered` を載せる（#5151 の決定 4）。
    `act` が無ければ中身を持たない今の事象。"""
    payload = {"act": act, "answered": list(answered)} if act is not None else None
    return _mark(conn, sprint_id, lambda r: model.EventDraft("row_resumed", actor, r.key, payload=payload))


# フェーズの境の事象の書き手（フェーズに入るのは、行の conductor が打つ `ndf progress next`・`work`）
PHASE_ACTOR = command.ACTOR


def _locked_row(conn: sa.Connection, sprint_id: str) -> Optional[tuple[PlanView, dict[str, list[LaneRow]], str, LaneRow]]:
    """計画の排他を取り、スプリントを持つレーンの行を最新の計画で読み直す。計画の外のスプリントなら None。

    排他の外の検索は計画の ID を知るためだけに使う。読み直した行がもうその ID を持たないか、ID が行のスプリントを指さなければ
    None（計画の外と同じ。#4685）。
    """
    found = sprint_row(conn, sprint_id)
    if found is None:
        return None
    plan_id, name, row = found
    lock_plan(conn, plan_id)
    view, rows = read_view(conn, plan_id)
    now = _row(rows[name], row.key, name)
    if now.sprint_id != sprint_id or not names_own_sprint(view, name, now.key, store.read_machine(conn, sprint_id)):
        return None
    return view, rows, name, now


def base_ref_of(cwd: Path) -> BaseRef:
    """基のブランチの参照: 作業場所のリモート名と、ブランチ戦略のスプリントの PR のマージ先（`origin` を決め打ちしない）。

    実装の待ち（`ndf.progress.gate.answering`）と空いた時間にやることの一覧（`ndf lanes idle refresh`）が読む。"""
    remote = Git(cwd).remote()
    try:
        branch = command.strategy(cwd).pr_target("sprint")
    except command.FactUnknown as exc:
        raise GitError(str(exc)) from exc
    return BaseRef(remote, branch, f"{remote}/{branch}")


@dataclass(frozen=True)
class GitReader:
    """実装の待ちが基のブランチを読む部品: 参照を組む `base` と、打つ作業場所の `git`。呼ばずに渡し、Git が要る行だけが呼ぶ。"""

    base: Callable[[], BaseRef]
    git: Callable[[], Git]


def enter_phase(
    conn: sa.Connection, sprint_id: str, stage: str, phase: str, paths: Optional[list[str]], reader: Optional[GitReader] = None
) -> Optional[HoldResult]:
    """行がフェーズの最初の工程を始める手前: 待つ先が無ければ `row_entered` を書いて入る。あれば書かずに候補を返す（#4050）。

    待ちの記録は、候補の全部が待つと決まったときに `hold_phases` だけが書く。既にそのフェーズを占める行は書かずに入る
    （打ち直しで増やさない）。実装のフェーズは `begin_implementation` へ委ねる（`reader` は Git が要るときだけ呼ぶ）。
    待ちの解けた行は、待機を出る手の予約に覆われていなければ入らずに今の待ちを返す（`_unreserved_release`。#5151）。
    計画の外のスプリントなら None。
    """
    if phase == definition.implementation_phase():
        return begin_implementation(conn, sprint_id, stage, reader)
    found = _locked_row(conn, sprint_id)
    if found is None:
        return None
    view, rows, name, row = found
    if row.state != RUNNING:
        return HoldResult(ended=row.state)
    if phase_of(row) == phase:
        return HoldResult(enter=True)
    registered = _registration(row, phase, paths)
    if registered is None and phase in registered_phases():
        return HoldResult(register=True)
    waiting = phase_wait(view, rows, name, row, phase, registered)
    if waiting:
        return HoldResult(held=HoldItem(stage, phase, tuple(waiting), registered))
    unreserved = _unreserved_release(view, name, row)
    if unreserved is not None:
        return _reregistered(conn, view, name, row, HoldItem(stage, phase, (), registered)) or unreserved
    payload: dict[str, Any] = {"phase": phase, "stage": stage, **({"paths": list(registered)} if registered is not None else {})}
    checked_write(conn, view.machine_id, name, [model.EventDraft(ROW_ENTERED, PHASE_ACTOR, row.key, payload=payload)])
    return HoldResult(enter=True)


# --- 実装の待ち（#4050 の決定 2・5・6） ---------------------------------------------------------------


def _impl_holding(row: LaneRow) -> bool:
    """実装の待ちが解けていない行か（最後の待ちが実装を含み、その後に実装へ入っていない）。"""
    return row.holding_for(definition.implementation_phase())


def _implementation_record(row: LaneRow) -> HoldResult:
    """実装の開始を記録済みの行の結果: 確認待ちなら確認、そうでなければ入った（記録の drift）。"""
    drift = None if row.drift is None else list(row.drift)
    return HoldResult(review=True, drift=drift) if row.awaiting_review else HoldResult(enter=True, drift=drift)


def _base_tip(base: BaseRef, git: Git) -> str:
    """基のブランチを、マージする追跡参照を明示した refspec で 1 回取得し、その追跡参照のコミットを読む。失敗は `GitError`。"""
    git.fetch_branch_or_raise(base.remote, base.branch)
    return git.rev_parse(base.ref)


def changed_since(git: Git, base_sha: str, head_sha: str) -> Optional[list[str]]:
    """`base_sha` から `head_sha` までに変わったパス（計画の排他の外で打つ）。読めなければ None。"""
    try:
        return git.changed_files(base_sha, head_sha)
    except GitError:  # noqa: NDF401 外部コマンド: 差分を読めなければ null で記録し、conductor の確認へ回す
        return None


def touched_changes(paths: Optional[Sequence[str]], touches: Sequence[Touch]) -> Optional[list[str]]:
    """変わったパス（リテラル）のうち、行の触る場所のどれかに当たるもの（昇順）。`paths` が None なら None。Git を読まない。"""
    if paths is None:
        return None
    return sorted({p for p in paths if any(touches_meet(t, Touch(p, True)) for t in touches)})


@dataclass(frozen=True)
class _Fetched:
    """排他の外で読んだ Git の値。`sha` は取得した基のブランチのコミット、`paths` は待ちが解けた行の変わったパス。"""

    base: Optional[BaseRef] = None
    sha: Optional[str] = None
    paths: Optional[list[str]] = None


def _read_base(row: LaneRow, waiting: list[str], reader: Optional[GitReader]) -> _Fetched:
    """手順 2: Git が要る行（新しく待つ行と、待ちが解けた行）だけ、排他の外で取得して読む。ほかの行は何も打たない。"""
    holding = _impl_holding(row)
    if (holding and waiting) or (not holding and not waiting):
        return _Fetched()
    if reader is None:
        raise GitError("基のブランチを読む部品が渡されていない")
    ref, g = reader.base(), reader.git()
    sha = _base_tip(ref, g)
    if holding and row.hold_base is not None:
        return _Fetched(ref, sha, changed_since(g, row.hold_base[1], sha))
    return _Fetched(ref, sha)


def begin_implementation(conn: sa.Connection, sprint_id: str, stage: str, reader: Optional[GitReader]) -> Optional[HoldResult]:
    """実装のフェーズの最初の工程の手前で、待つ先か実装の開始のどちらかを決める（#4050 の決定 2・5）。計画の外なら None。

    Git（取得・参照・差分）は計画の排他の外で読み、排他の中で最新の計画を読み直して開始を書く。待つときは書かずに
    `HoldItem`（基のブランチのコミット付き）を返し、待ちは `hold_phases` が書く。待ちが解けた行は、待ち始めてから基の
    ブランチで変わったファイルのうち行の触る場所（`row_scope`）に当たるものを `drift` に載せ、空でないか読めなければ確認待ちにする。
    """
    for _ in range(2):
        found = sprint_row(conn, sprint_id)
        if found is None:
            return None
        plan_id, name, row = found
        if row.state != RUNNING:
            return HoldResult(ended=row.state)
        if row.implementing:
            return _implementation_record(row)
        view, rows = read_view(conn, plan_id)
        waiting = implementation_wait(view, rows, name, row.key)
        # 待ちの解けた行に予約が無ければ、Git を読まずに今の待ちを返す（排他の中の確かめは `_begin_locked` に残す。#5151）
        unreserved = None if waiting else _unreserved_release(view, name, row)
        if unreserved is not None:
            return unreserved
        try:
            got = _read_base(row, waiting, reader)
        except GitError as exc:
            return HoldResult(failed=f"基のブランチを取得して読めず、実装の待ちも開始も書かなかった: {exc}")
        outcome = _begin_locked(conn, sprint_id, stage, got)
        if outcome is not None:
            return outcome
    raise model.Refused(f"スプリント {sprint_id} の実装の待つ先が、読み直すたびに変わる。next を打ち直す")


def _begin_locked(conn: sa.Connection, sprint_id: str, stage: str, got: _Fetched) -> Optional[HoldResult]:
    """手順 3〜5: 計画の排他の中で読み直し、待つか開始を書く。排他の外で読んだ値と食い違えば None（やり直す）。"""
    found = _locked_row(conn, sprint_id)
    if found is None:  # 排他の外で読んだ後に行の ID が変わった。読み直させる
        return None
    view, rows, name, row = found
    if row.state != RUNNING:
        return HoldResult(ended=row.state)
    if row.implementing:
        return _implementation_record(row)
    waiting = implementation_wait(view, rows, name, row.key)
    holding = _impl_holding(row)
    phase = definition.implementation_phase()
    if waiting:
        return _held_result(row, holding, got, HoldItem(stage, phase, tuple(waiting)))
    if not holding and got.sha is not None:
        return None
    payload: dict[str, Any] = {"phase": phase, "stage": stage, "review": False}
    found_drift: Optional[list[str]] = None
    if holding and got.sha is None:
        return None
    unreserved = _unreserved_release(view, name, row)
    if unreserved is not None:
        return unreserved
    if holding:
        found_drift = touched_changes(got.paths, row_scope(view, name, row))
        base_sha = row.hold_base[1] if row.hold_base is not None else None
        payload.update(drift=found_drift, base_sha=base_sha, review=found_drift is None or bool(found_drift))
    checked_write(conn, view.machine_id, name, [model.EventDraft(ROW_ENTERED, PHASE_ACTOR, row.key, payload=payload)])
    if payload["review"]:
        return HoldResult(review=True, drift=found_drift)
    return HoldResult(enter=True, drift=found_drift if holding else None)


def _held_result(row: LaneRow, holding: bool, got: _Fetched, item: HoldItem) -> Optional[HoldResult]:
    """待つときの結果。基準は、待っている行なら最初の待ちの値、新しく待つなら排他の外で読んだ値。読めていなければ None（やり直す）。"""
    if holding:
        first = row.hold_base
        base = row.held.get("base") if row.held is not None else None
        ref, base_sha = first if first else (None, None)
    elif got.sha is None or got.base is None:
        return None
    else:
        base, ref, base_sha = got.base.branch, got.base.ref, got.sha
    return HoldResult(held=replace(item, base=base, ref=ref, base_sha=base_sha))


def review_drift(conn: sa.Connection, sprint_id: str, reason: str) -> Optional[int]:
    """変わったファイルを読んで続けると判断した記録（`row_drift_reviewed`）。確認待ちの行にだけ 1 回書く。書かなければ None。"""
    found = sprint_row(conn, sprint_id)
    if found is None or not found[2].awaiting_review:
        return None
    plan_id, name, row = found
    draft = model.EventDraft(ROW_DRIFT_REVIEWED, PHASE_ACTOR, row.key, payload={"reason": reason})
    return checked_write(conn, plan_id, name, [draft])[0]


def _unreserved_release(view: PlanView, name: str, row: LaneRow) -> Optional[HoldResult]:
    """待ちの解けたスプリントの行が、待機を出る手の予約（`standby_left`）に覆われないまま次のフェーズへ入ろうとしたら、入らずに
    今の待ち（`row_held` の中身）を返す。覆われていれば None（入ってよい）（#5151）。

    待ちの行は待機レーンとして稼働中の数から外れる。予約を書かずに入ると、起動の許可を通らずに稼働中へ戻り、稼働上限を超える。
    消えた待機レーンを `/goal` の入れ直しで起動した後に待ちが解けた場合もここで止め、許可と予約を通す耐久ワークフローの待機を出る手へ戻す。"""
    if row.input.get("kind") != "sprint" or row.held_seq == 0 or row.entered_seq > row.held_seq or row.held is None:
        return None
    if waits.covering(view, name, Wait(PHASE_WAIT, str(row.held_seq))) is not None:
        return None
    return HoldResult(record={**row.held, "seq": row.held_seq})


def _reregistered(conn: sa.Connection, view: PlanView, name: str, row: LaneRow, item: HoldItem) -> Optional[HoldResult]:
    """予約を待つ行が、待ったフェーズ `item.phase` へ前と違う登録（`--spec-paths` の `item.paths`）で入ろうとしたら、新しい登録で
    待ちを書き直して返す（#5151）。

    新しい登録では待つ先が無いので、待ちは解けたまま記録される。耐久ワークフローは記録した登録で待ちを求め直すので、書き直さないと
    前の登録の競合相手が終わるまで待機を出る手を作れない。登録が同じか、そのフェーズを待っていなければ None（書かない）。"""
    if item.paths is None or not row.holding_for(item.phase) or row.held_paths == item.paths:
        return None
    payload: dict[str, Any] = {"phase": [item.phase], "waiting": {item.phase: []}, "stage": [item.stage], "paths": list(item.paths)}
    (seq,) = checked_write(conn, view.machine_id, name, [model.EventDraft(ROW_HELD, PHASE_ACTOR, row.key, payload=payload)])
    return HoldResult(record={**payload, "seq": seq})


def _registration(row: LaneRow, phase: str, paths: Optional[list[str]]) -> Optional[tuple[str, ...]]:
    """フェーズに入る登録: 引数（`--spec-paths`）、無ければ待ちの行がそのフェーズで保存した登録。どちらも無ければ None。"""
    if paths is not None:
        return tuple(paths)
    return row.held_paths if row.holding_for(phase) else None


def hold_phases(conn: sa.Connection, sprint_id: str, items: list[HoldItem]) -> HoldResult:
    """候補の全部が待つとき: 最新の計画で確かめ直し、`row_held` と計画の `lane_held` を 1 回だけ書く（I2。#4050）。

    待つ先が空いた候補があれば書かずに `retry`。同じフェーズの並びを同じ登録で待つ行は、書かずに今の待ちを返す。
    """
    found = _locked_row(conn, sprint_id)
    if found is None:
        raise model.Refused(f"スプリント {sprint_id} は計画のレーンの行に無く、待ちを書けない")
    view, rows, name, row = found
    if row.state != RUNNING:
        return HoldResult(ended=row.state)
    waiting: dict[str, list[str]] = {}
    for item in items:
        now = phase_wait(view, rows, name, row, item.phase, item.paths)
        if not now:
            return HoldResult(retry=item.stage)
        waiting[item.phase] = now
    phases = tuple(i.phase for i in items)
    paths = next((i.paths for i in items if i.paths is not None), None)
    # 待機を出る手の予約が覆った待ち（そのキーの最後の記録が `standby_left`）は再利用しない。起動の後に同じ待ちへ戻った行が、
    # 前の予約に覆われたまま稼働中と数えられ、空いたスロットを使えなくなるため（#5151）
    covered = waits.covering(view, name, Wait(PHASE_WAIT, str(row.held_seq))) is not None
    if row.holding and row.held is not None and row.held_phase == phases and row.held_paths == paths and not covered:
        return HoldResult(record={**row.held, "seq": row.held_seq})
    payload: dict[str, Any] = {"phase": list(phases), "waiting": waiting, "stage": [i.stage for i in items]}
    if paths is not None:
        payload["paths"] = list(paths)
    impl = next((i for i in items if i.base_sha is not None), None)
    if impl is not None:
        # 変わったファイルの基準は行の最初の実装の待ちの値で、2 回目以降の待ちはそれを写す
        ref, sha = row.hold_base if row.hold_base is not None else (impl.ref, impl.base_sha)
        payload.update(base=impl.base, ref=ref, base_sha=sha)
    (seq,) = checked_write(conn, view.machine_id, name, [model.EventDraft(ROW_HELD, PHASE_ACTOR, row.key, payload=payload)])
    notice = {"lane": name, "row": row.key, "phase": list(phases), "waiting": waiting, "held_seq": seq}
    store.append_latest(conn, view.machine_id, [model.EventDraft(LANE_HELD, PHASE_ACTOR, name, payload=notice)])
    return HoldResult(record={**payload, "seq": seq})


def peek_hold(conn: sa.Connection, sprint_id: str) -> Optional[HoldResult]:
    """書かずに今の待ちを読む。待ちの行で、待ったフェーズのどれもまだ待つ先を持てば、最新の計画で求め直した待つ先を返す。

    変わったファイルの確認待ちの行は、確認（`review`）を返す。"""
    found = sprint_row(conn, sprint_id)
    if found is None:
        return None
    plan_id, name, row = found
    if row.awaiting_review:
        return _implementation_record(row)
    if not row.holding or row.held is None:
        return None
    view, rows = read_view(conn, plan_id)
    waiting = held_waits(view, rows, name, row)
    if not all(waiting.values()):
        return None
    return HoldResult(record={**row.held, "waiting": waiting, "seq": row.held_seq})


def request_recovery(conn: sa.Connection, plan_id: str, actor: str) -> list[str]:
    """再開の指示: 実行中の作業すべてへ `row_recovery_requested` を書き、そのスプリントの ID を返す（#4575 の決定 1）。

    書き手は `start` がオーガナイザー、`run` が耐久ワークフロー（`actor`）。中止した計画でも書き、未着手と終わった作業には
    書かない。計画の状態は呼び手が確かめる。排他（`lock_plan`）を取ってから同じトランザクションで計画と順番表を読み直す。
    排他の前に読んだ内容は古い恐れがあり、作業が切り替わると終わった作業へ書いたり、いま動いている作業へ書き漏らしたりする。
    指示は組み換えでないので計画の決まり（`checked_write`）を通さない。
    """
    lock_plan(conn, plan_id)
    view, _ = read_plan(conn, plan_id)
    running = []
    for name, evs in read_lanes(conn, view).items():
        rows = [r for r in fold_lane(evs) if r.active]
        if rows:
            drafts = [model.EventDraft("row_recovery_requested", actor, r.key) for r in rows]
            store.append_events(conn, view.lanes[name].machine_id, drafts, evs[-1].seq)
        running += [r.sprint_id for r in rows]
    return running


def cancel_pending(conn: sa.Connection, view: PlanView, reason: str) -> list[str]:
    """計画の中止: 全レーンの未着手の行を中止にする（オーガナイザー）。実行中の行のスプリントの ID を返す。

    計画ごと止めるので、別のレーンの after が指す行（I18）の決まりは当てない。
    """
    lock_plan(conn, view.machine_id)
    running = []
    for name, evs in read_lanes(conn, view).items():
        rows = fold_lane(evs)
        drafts = [model.EventDraft("row_cancelled", "organizer", r.key, reason=reason) for r in rows if r.state == PENDING]
        running += [r.sprint_id for r in rows if r.active]
        if drafts:
            store.append_events(conn, view.lanes[name].machine_id, drafts, evs[-1].seq)
    return running
