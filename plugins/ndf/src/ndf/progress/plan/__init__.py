"""計画のステートマシン（#3097）: 開発計画のレーンの配列とレーンをまたぐ決まりを持つ。

ステートマシンは 3 ステップある。計画のステートマシン（このパッケージ。オーガナイザーが持つ）→ レーンのステートマシン（`ndf.progress.lane`。
レーンの conductor が持つ）→ スプリントのステートマシン（`ndf progress`）。

- 計画のステートマシンへ書くのはこのモジュールの関数だけである。書き手はオーガナイザー（作成・レーンをまたぐ変更・中止・
  リクエストを閉じる・回答の記録）と、耐久ワークフロー（完了。`ndf.progress.plan.run`）になる
- `plan.json` は入力として読むだけで、計画の状態は書かない
- サブコマンド `ndf lanes` は `ndf.progress.plan.cli`、計画を進める耐久ワークフローは `ndf.progress.plan.run`、
  オーガナイザーが計画の知らせを待つ `wait` は `ndf.progress.plan.wait` にある
- 外のオーガナイザー（`NDF_ORGANIZER_DIR`）とのファイルのやり取りは `ndf.progress.plan.external`、
  計画の記録の保存先（`.ndf/parallel/<計画>/`）は `ndf.progress.plan.run.record_dir` が決める
"""

from __future__ import annotations

import graphlib
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Optional

import semver
import sqlalchemy as sa

from ndf import cli as top
from ndf import contracts
from ndf.contracts import internal, limits, named_cap, result
from ndf.contracts.worker_kinds import PRODUCT_VERSION, store_kind_of
from ndf.core import approval_words, branch_strategy, production_delivery
from ndf.progress import lane, model, store
from ndf.progress.lane import launch, liveness, machine
from ndf.progress.plan.files import (
    LANE_SCHEMA as LANE_SCHEMA,
    PARALLEL_PLAN as PARALLEL_PLAN,
    PLAN_KINDS as PLAN_KINDS,
    PLAN_LABELS as PLAN_LABELS,
    PLAN_SCHEMA as PLAN_SCHEMA,
    SPRINT_PLAN as SPRINT_PLAN,
    SPRINT_PLAN_SCHEMA as SPRINT_PLAN_SCHEMA,
    PlanFile as PlanFile,
    PlanInputError as PlanInputError,
    PlanInputs as PlanInputs,
    _refuse_if as _refuse_if,
    plan_digest as plan_digest,
    plan_kind as plan_kind,
    read_doc as read_doc,
    read_inputs as read_inputs,
    read_plan_file as read_plan_file,
)
from ndf.progress.plan.run_decide import RELEASE_READY

# 組み直す `release_ready` を閉じるときに指定できる上げる桁（`ndf lanes request close --level`）
RELEASE_LEVELS = tuple(semver.Version.NAMES[:3])

# 結果 JSON の tool の名前（サブコマンドのモジュール `cli` の名前から引く）。`ndf.cli` を `cli` の名で束ねると、
# 副モジュール `ndf.progress.plan.cli` を読む前の `from ndf.progress.plan import cli` が `ndf.cli` を返す
TOOL = top.tool_of(f"{__name__}.cli")
# 回答が載ってから conductor が next を打たないまま、止まりとして知らせるまでの秒の方針（contracts/limits/）
ANSWER_NEXT = "parallel-run.answer-next"
# リクエストの行のキーの接頭辞（request-1・request-2…）
REQUEST_PREFIX = "request-"


def lane_inputs(decl: dict[str, Any]) -> list[dict[str, Any]]:
    """レーンの設定の最初の順番表（`rows`、`input` だけなら 1 行）。"""
    return list(decl["rows"]) if "rows" in decl else [decl["input"]]


def _lane_kind(decl: Mapping[str, Any]) -> str:
    """レーンの種類。スプリント実行計画を指すレーンは、作業がスプリント 1 つなので sprint。"""
    return "sprint" if "sprint_plan" in decl else lane_inputs(dict(decl))[0]["kind"]


def lane_payload(
    decl: Mapping[str, Any],
    machine_id: str,
    sprint_plan: Optional[Mapping[str, Any]] = None,
    seeds: Sequence[lane.RowSeed] = (),
) -> dict[str, Any]:
    """計画のステートマシンのレーンの行（`lane_added` の値）。

    スプリント実行計画 `sprint_plan` を指すレーンは、触る場所を、作業の順に並べ済みの行の種 `seeds`（`lane_seeds`）の触る場所の
    和にし、指した計画の名前と目標を足す（#4550）。作業の順は `lane_seeds` で 1 回だけ決め、ここでは計算し直さない。
    """
    touches = decl["touches"] if sprint_plan is None else list(dict.fromkeys(t for s in seeds if s.touches is not None for t in s.touches))
    body = {"machine_id": machine_id, "kind": _lane_kind(decl), "touches": touches}
    body["after"] = _after_of(decl)
    if "repo" in decl:
        body["repo"] = decl["repo"]
    if sprint_plan is not None:
        body.update(sprint_plan=sprint_plan["name"], goal=sprint_plan["goal"])
    return body


def plan_payload(doc: Mapping[str, Any], source: Optional[Mapping[str, Any]] = None) -> dict[str, Any]:
    """計画そのものの行（規則・形の番号・NDF のバージョン）。`source` は作成に渡した計画のファイルの種類と要約（#4550）。"""
    body = {
        "name": doc["name"],
        "rules": doc["rules"],
        "formats": lane.current_formats(),
        "ndf_version": lane.ndf_version(),
    }
    if source is not None:
        body["source"] = dict(source)
    return body


# --- 2 つの計画の検査と、作業から行への展開（#4550） ------------------------------------------------------------


def _values_held_twice(pairs: Iterable[tuple[Any, str]]) -> dict[Any, list[str]]:
    """（値, その値を持つもの）の組から、2 つ以上に現れた値と、その値を持つものの並び。"""
    found: dict[Any, list[str]] = {}
    for value, holder in pairs:
        found.setdefault(value, []).append(holder)
    return {k: v for k, v in found.items() if len(v) > 1}


def _after_of(item: Mapping[str, Any]) -> list[str]:
    """レーンか作業の `after`（任意の欄。書かなければ待たない）。"""
    return list(item["after"]) if "after" in item else []


def sprint_plan_errors(doc: Mapping[str, Any]) -> list[str]:
    """1 つのスプリント実行計画の I31（作業の名前の重なり）・I32（依存の先と輪）・I33（課題の重なり）に当たる箇所。"""
    head, works = f"スプリント実行計画 {doc['name']}", doc["works"]
    names = {w["name"] for w in works}
    errs = [f"{head} の作業の名前が重なる（I31）: {n}" for n in _values_held_twice((w["name"], w["name"]) for w in works)]
    errs += [
        f"{head} の作業 {w['name']} の after の先 {a} が計画の作業に無い（I32）" for w in works for a in _after_of(w) if a not in names
    ]
    try:
        graphlib.TopologicalSorter({w["name"]: set(_after_of(w)) & names for w in works}).prepare()
    except graphlib.CycleError as exc:
        errs.append(f"{head} の作業の after が輪になる（I32）: {' → '.join(exc.args[1])}")
    issues = _values_held_twice((n, w["name"]) for w in works for n in dict.fromkeys(w["issues"]))
    errs += [f"{head} の 2 つの作業 {'・'.join(ws)} に同じ課題 #{n} が入る（I33）" for n, ws in sorted(issues.items())]
    return errs


def link_errors(decls: Sequence[Mapping[str, Any]], given: Mapping[str, Mapping[str, Any]], existing: Collection[str] = ()) -> list[str]:
    """レーンと渡したスプリント実行計画の対応の I34 の (1)・(2)・(3) に当たる箇所。

    `existing` は計画に既にあるレーンが指すスプリント実行計画の名前で、(2) の数え上げにだけ使う。
    """
    pointing = [(d["sprint_plan"], d["name"]) for d in decls if "sprint_plan" in d]
    errs = [f"レーン {lane_name} が指すスプリント実行計画 {sp} が渡されていない（I34）" for sp, lane_name in pointing if sp not in given]
    twice = _values_held_twice([*((sp, "計画に既にあるレーン") for sp in existing), *pointing])
    errs += [f"スプリント実行計画 {sp} を 2 つのレーン {'・'.join(ls)} が指す（I34）" for sp, ls in twice.items()]
    pointed = {sp for sp, _ in pointing}
    errs += [f"渡したスプリント実行計画 {sp} をどのレーンも指さない（I34）" for sp in given if sp not in pointed]
    return errs


def single_plan_doc(sprint_plan: Mapping[str, Any]) -> dict[str, Any]:
    """単独のスプリント実行計画から組む、そのスプリント実行計画を指すレーン 1 つの並列開発計画（計画名とレーン名は同じ名前）。"""
    name = sprint_plan["name"]
    return {"version": 1, "name": name, "rules": [], "lanes": [{"name": name, "sprint_plan": name}]}


def work_order(works: Sequence[Mapping[str, Any]]) -> list[Mapping[str, Any]]:
    """作業を行の並びにする（I35）。依存の先がすべて並んだ作業のうち、ファイルの並びで最も前のものを 1 つずつ選ぶ。

    `static_order()` は並べられる作業どうしの順をファイルの並びに揃えると約束しないので使わない。輪と指す先の無い依存は
    `sprint_plan_errors` が先に断る。
    """
    rest, placed, done = list(works), [], set()
    while rest:
        nxt = rest.pop(next(i for i, w in enumerate(rest) if set(_after_of(w)) <= done))
        placed.append(nxt)
        done.add(nxt["name"])
    return placed


def _work_input(work: Mapping[str, Any]) -> dict[str, Any]:
    """作業から作る行の入力（今の 1 スプリントの行と同じ形）。"""
    inp: dict[str, Any] = {"kind": "sprint", "issues": list(work["issues"])}
    if "args" in work:
        inp["args"] = list(work["args"])
    return inp


def lane_seeds(decl: Mapping[str, Any], sprint_plans: Mapping[str, Mapping[str, Any]]) -> list[lane.RowSeed]:
    """レーンの最初の行の種。スプリント実行計画を指すレーンは作業を I35 の順に並べて作り、それ以外は `lane_inputs` から作る。"""
    if "sprint_plan" not in decl:
        return [lane.RowSeed(inp) for inp in lane_inputs(dict(decl))]
    works = work_order(sprint_plans[decl["sprint_plan"]]["works"])
    return [lane.RowSeed(_work_input(w), w["name"], tuple(w["touches"])) for w in works]


def plan_doc_of(inputs: PlanInputs) -> tuple[dict[str, Any], dict[str, dict[str, Any]]]:
    """作成に渡す並列開発計画とスプリント実行計画（名前 → 中身）。先頭がスプリント実行計画なら、レーン 1 つの計画を組む（決定 6）。"""
    head = inputs.head.doc
    if inputs.head.kind == SPRINT_PLAN:
        return single_plan_doc(head), {head["name"]: head}
    return head, {n: f.doc for n, f in inputs.sprint_plans.items()}


def source_of(inputs: PlanInputs) -> dict[str, Any]:
    """計画の `created` に書く、作成に渡した計画のファイル（先頭の種類と要約・続くスプリント実行計画の名前 → 要約）。"""
    return {"kind": inputs.head.kind, "digest": inputs.head.digest, "sprint_plans": {n: f.digest for n, f in inputs.sprint_plans.items()}}


def resolve_after(
    refs: Sequence[str], works: Mapping[str, Mapping[str, str]], gone: Optional[Mapping[str, Mapping[str, str]]] = None
) -> tuple[list[str], list[str]]:
    """`after` のうち作業のレーン（`works` のレーン → 作業の名前 → 行のキー）を指す `<レーン>/<作業の名前>` を行のキーへ置き換える。

    作業のレーンでは `/` の後ろを常に作業の名前として読む（行のキーでは指せない）。ほかのレーンを指す値とレーン全体を指す値は
    そのまま残す。`gone`（レーン → 中止した行の作業の名前 → 案内の文）に当たる値は、中止した行を指すので断り、案内を添える。
    置き換えた並びと誤りを返す。
    """
    out, errs = [], []
    for ref in refs:
        name, _, rest = ref.partition("/")
        key = works[name].get(rest) if rest and name in works else None
        hint = gone[name].get(rest) if rest and gone is not None and name in gone else None
        if hint is not None and key is None:
            errs.append(f"after の先 {ref} は中止した行を指す。{hint}（I21）")
        elif rest and name in works and key is None:
            errs.append(f"after の先 {ref} がレーンの作業に無い（I21）")
        out.append(ref if key is None else f"{name}/{key}")
    return out, errs


def _works_by_lane(view: lane.PlanView, rows: lane.Lanes) -> dict[str, dict[str, str]]:
    """保存済みの、スプリント実行計画を指すレーンごとの、中止していない行の作業の名前 → 行のキー。

    中止した行は after を満たしたとみなされるので、名前で指せる先から外す（`--replace` で移した作業を元のレーンの名前で
    指すと、移した先の作業を待たずに起動するため。#4550）。
    """
    pointing = [name for name, spec in view.lanes.items() if spec.sprint_plan is not None]
    return {name: {r.work: r.key for r in rows[name] if r.work is not None and r.state != lane.CANCELLED} for name in pointing}


def _gone_works(view: lane.PlanView, rows: lane.Lanes) -> dict[str, dict[str, str]]:
    """スプリント実行計画を指すレーンごとの、中止した行の作業の名前 → 案内の文。

    同じ課題の集まりを持つ終わっていない作業の行が別のレーンにあれば（`--replace` で移した先）、その `<レーン>/<作業の名前>` を案内する。
    """
    pointing = _pointing_lanes(view)
    out: dict[str, dict[str, str]] = {}
    for name in pointing:
        for r in rows[name]:
            if r.work is None or r.state != lane.CANCELLED:
                continue
            moved = _moved_to(r, name, pointing, rows)
            out.setdefault(name, {})[r.work] = f"作業は {', '.join(moved)} へ移したので、そちらを指す" if moved else "この作業は中止した"
    return out


def _pointing_lanes(view: lane.PlanView) -> list[str]:
    """スプリント実行計画を指すレーンの名前（計画の並びの順）。"""
    return [name for name, spec in view.lanes.items() if spec.sprint_plan is not None]


def _moved_to(row: lane.LaneRow, name: str, pointing: Sequence[str], rows: lane.Lanes) -> list[str]:
    """中止した行 `row`（レーン `name`）の作業の移し先。同じ課題の集まりを持つ終わっていない作業の行の `<レーン>/<作業の名前>`。"""
    return [f"{n}/{m.work}" for n in pointing if n != name for m in rows[n] if m.work is not None and m.live and m.issues() == row.issues()]


# --- 計画のステートマシンの読み書き（オーガナイザーと耐久ワークフロー） -----------------------------------------


def plan_id(repo: str, name: str) -> str:
    return model.machine_id("plan", repo, name)


def _append(conn: sa.Connection, pid: str, drafts: list[model.EventDraft]) -> list[int]:
    events = store.read_events(conn, pid)
    return store.append_events(conn, pid, drafts, events[-1].seq if events else 0)


def _plan_errors(conn: sa.Connection, pid: str) -> list[str]:
    view, rows = lane.read_view(conn, pid)
    return lane.plan_errors(view, rows)


def _new_errors(conn: sa.Connection, pid: str, before: set[str]) -> list[str]:
    return [e for e in _plan_errors(conn, pid) if e not in before]


def _errors_now(conn: sa.Connection, pid: str) -> set[str]:
    return set(_plan_errors(conn, pid))


def _work_keys(seeds: Sequence[lane.RowSeed]) -> dict[str, str]:
    """作業から作る行の種の、作業の名前 → `create_lane` が付ける行のキー。"""
    return {s.work: k for s, k in zip(seeds, lane.first_keys(seeds), strict=True) if s.work is not None}


def _pointed(decl: Mapping[str, Any], sprint_plans: Mapping[str, Mapping[str, Any]]) -> Optional[Mapping[str, Any]]:
    """レーンが指すスプリント実行計画の中身（指さないレーンは None）。"""
    return sprint_plans[decl["sprint_plan"]] if "sprint_plan" in decl else None


def _sprint_input_errors(
    decls: Sequence[Mapping[str, Any]], given: Mapping[str, Mapping[str, Any]], existing: Collection[str] = ()
) -> list[str]:
    """渡したスプリント実行計画の I31〜I33 と、レーンとの対応の I34 に当たる箇所（create_plan と add_lane で共通）。"""
    return [e for sp in given.values() for e in sprint_plan_errors(sp)] + link_errors(decls, given, existing)


def _lane_added(
    repo: str,
    plan_name: str,
    decl: Mapping[str, Any],
    after: list[str],
    given: Mapping[str, Mapping[str, Any]],
    seeds: Sequence[lane.RowSeed],
) -> tuple[str, model.EventDraft]:
    """レーンのステートマシンの ID と、計画へ書く `lane_added` の事象（create_plan と add_lane で共通）。"""
    tid = model.machine_id("lane", repo, lane.lane_table_name(plan_name, decl["name"]))
    body = lane_payload({**decl, "after": after}, tid, _pointed(decl, given), seeds)
    return tid, model.EventDraft("lane_added", "organizer", decl["name"], payload=body)


def create_plan(
    conn: sa.Connection,
    repo: str,
    doc: dict[str, Any],
    start: bool,
    sprint_plans: Optional[Mapping[str, Mapping[str, Any]]] = None,
    source: Optional[Mapping[str, Any]] = None,
) -> str:
    """計画のステートマシンと各レーンのステートマシン（最初の順番表）を 1 つのトランザクションで作る。決まりに当たれば何も残さない。

    スプリント実行計画を指すレーンは、`sprint_plans`（名前 → 中身）の作業から最初の順番表を作る。書く前に I31〜I34 と
    `after` の作業の名前の置き換えを確かめ、`source`（作成に渡したファイルの種類と要約）を計画の `created` に書く（#4550）。
    """
    given = {} if sprint_plans is None else dict(sprint_plans)
    name = doc["name"]
    pid = plan_id(repo, name)
    names = [d["name"] for d in doc["lanes"]]
    dup = sorted({n for n in names if names.count(n) > 1})
    _refuse_if([f"レーン名が重なる: {', '.join(dup)}"] if dup else [])
    _refuse_if(_sprint_input_errors(doc["lanes"], given))
    seeds = {d["name"]: lane_seeds(d, given) for d in doc["lanes"]}
    works = {d["name"]: _work_keys(seeds[d["name"]]) for d in doc["lanes"] if "sprint_plan" in d}
    resolved = {d["name"]: resolve_after(_after_of(d), works) for d in doc["lanes"]}
    _refuse_if([e for _, errs in resolved.values() for e in errs])
    drafts = [model.EventDraft("created", "organizer", lane.PLAN_ROW, payload=plan_payload(doc, source))]
    for d in doc["lanes"]:
        drafts.append(_lane_added(repo, name, d, resolved[d["name"]][0], given, seeds[d["name"]])[1])
    drafts += [model.EventDraft("plan_started", "organizer")] if start else []
    store.create_machine(conn, ("plan", repo, name), None, None, drafts)
    for d in doc["lanes"]:
        lane.create_lane(conn, (repo, name, d["name"]), pid, seeds[d["name"]])
    _refuse_if(_new_errors(conn, pid, set()))
    return pid


def start_plan(conn: sa.Connection, pid: str) -> str:
    """計画を始める（オーガナイザー）。区切りで止めた計画は、同じ名前のまま止めた所から再開する。前の状態を返す。

    実行中の計画は断らず、何も書かない（再開の指示は呼び手が書く。#4575 の決定 1）。排他（`lock_plan`）を状態を
    読むより前に取り、`stop --now`（`cancel_pending`）と追記の順をそろえる。読んでから書くと、PostgreSQL で 2 つが
    計画の同じ次の事象の番号を待ち合い、片方がデッドロックで落ちる。
    """
    lane.lock_plan(conn, pid)
    view, _ = lane.read_plan(conn, pid)
    if view.state not in (lane.PENDING, lane.PAUSED, lane.RUNNING):
        raise model.Refused(f"計画 {view.name} は{model.label(view.state)}で、始められない", current_id=pid)
    if view.state != lane.RUNNING:
        _append(conn, pid, [model.EventDraft("plan_started", "organizer")])
    return view.state


def source_mismatch(saved: Optional[Mapping[str, Any]], inputs: PlanInputs) -> Optional[str]:
    """保存済みの計画の `source` と、渡したファイルの要約が違えば理由の文を返す（#4550）。

    先頭は種類と要約を、続くスプリント実行計画は名前 → 要約の対応として比べる（渡した順は比べない）。同じ要約のときは None。
    `saved` が無い前のバージョンの計画は、渡したファイルが作成に使ったものと同じか確かめられないので、ファイルの形式によらず断り、
    保存済みの計画を名前で選ぶ `--resume` を案内する。ファイルの指定だけで保存済みの別の作業を起動しないためである。
    """
    if saved is not None and dict(saved) == source_of(inputs):
        return None
    name = inputs.head.doc["name"]
    made = "前のバージョンの NDF で並列開発計画" if saved is None else PLAN_LABELS[saved["kind"]]
    return (
        f"同じ名前の別の計画 {name} がある（保存済みの計画は{made}から作った）。"
        f"保存済みの計画を続けるときは ndf lanes start --resume {name} を打つ"
    )


def start_from(conn: sa.Connection, repo: str, inputs: PlanInputs) -> tuple[str, Optional[str]]:
    """渡したファイルから計画を始める。計画が無ければ作って始め、あれば要約を比べてから始めるか再開する（#4550）。

    計画の ID と前の状態（作ったときは None）を返す。
    """
    doc, sprint_plans = plan_doc_of(inputs)
    pid = plan_id(repo, doc["name"])
    if store.read_machine(conn, pid) is None:
        return create_plan(conn, repo, doc, True, sprint_plans, source_of(inputs)), None
    view, _ = lane.read_plan(conn, pid)
    reason = source_mismatch(view.source, inputs)
    if reason is not None:
        raise PlanInputError(reason)
    return pid, start_plan(conn, pid)


def missing_plan(name: str) -> model.Refused:
    """名前の計画が無いときの断り。作るときはファイルを渡すよう案内する（#4550）。"""
    return model.Refused(f"計画 {name} は無い。作るときはファイルを渡す")


def saved_plan(conn: sa.Connection, repo: str, name: str) -> tuple[str, lane.PlanView]:
    """保存済みの計画を名前で読む（書かない）。無ければ `model.Refused`（#4550）。"""
    pid = plan_id(repo, name)
    try:
        view, _ = lane.read_plan(conn, pid)
    except model.Refused:
        raise missing_plan(name) from None
    return pid, view


def resume_plan(conn: sa.Connection, repo: str, name: str) -> tuple[str, str]:
    """ファイルを読まずに、保存済みの計画を名前で選んで始めるか再開する。計画が無ければ作らずに断る（#4550）。

    計画の ID と前の状態を返す。
    """
    pid, _ = saved_plan(conn, repo, name)
    return pid, start_plan(conn, pid)


def _close_request(request: Optional[str], reason: str) -> list[model.EventDraft]:
    return [model.EventDraft("request_closed", "organizer", request, reason=reason)] if request else []


def _check_request(view: lane.PlanView, request: Optional[str]) -> None:
    if request is None:
        return
    found = view.requests.get(request)
    if found is None or found.closed is not None:
        raise model.Refused(f"計画 {view.name} に開いているリクエスト {request} は無い")


def _replace_target(
    view: lane.PlanView, rows: lane.Lanes, src: tuple[str, str], decl: Mapping[str, Any], sprint_plan: Optional[Mapping[str, Any]]
) -> lane.LaneRow:
    """`--replace` の手順 1・2: 指した行が未着手で、足すレーンが作業 1 つのスプリント実行計画を指し、作業の課題の集まりと
    実効のリポジトリが元の行と同じかを確かめ、元の行を返す（#4550）。当たった条件はまとめて断る。
    """
    from_lane, key = src
    row = next((r for r in rows[from_lane] if r.key == key), None) if from_lane in view.lanes else None
    if row is None:
        raise model.Refused(f"計画 {view.name} にレーン {from_lane} の行 {key} は無い")
    errs = [] if row.state == lane.PENDING else [f"行 {from_lane}/{key} は{model.label(row.state)}で、実行中か終わった行は移さない"]
    works = [] if sprint_plan is None else sprint_plan["works"]
    if "sprint_plan" not in decl:
        errs.append(f"--replace で足すレーン {decl['name']} はスプリント実行計画を指すレーンにする")
    elif len(works) != 1:
        errs.append(f"--replace で渡すスプリント実行計画 {decl['sprint_plan']} の作業はちょうど 1 つにする（{len(works)} ある）")
    elif set(works[0]["issues"]) != row.issues():
        errs.append(f"作業 {works[0]['name']} の課題の集まりが、行 {from_lane}/{key} の課題の集まりと違う")
    here = decl["repo"] if "repo" in decl else view.repo
    if here != view.lane_repo(from_lane):
        errs.append(f"足すレーン {decl['name']} のリポジトリ {here} が、元のレーン {from_lane} のリポジトリと違う")
    _refuse_if(errs)
    return row


def _replace_afters(view: lane.PlanView, rows: lane.Lanes, src: tuple[str, str], dest: str) -> tuple[list[str], dict[str, list[str]]]:
    """`--replace` の手順 3: 足すレーンへ加える `after` と、レーン → 書き直した後の `after` 全体（#4550）。
    足すレーンは、元のレーンで元の行より前にある終わっていない行と、元のレーンの満たされていない `after` を待つ。
    別のレーンの、元の行を指す `after` は移動先の行へ付け替え、元のレーン全体を指す `after` には移動先の行を加える。
    元の行より後ろに未着手の行があれば、元のレーンも移動先の行を待つ。値はどれも行のキーで書く。
    """
    from_lane, key = src
    # 移動先の行は、足すレーンの最初の行（作業がちょうど 1 つなので 1 行だけ。キーは create_lane が付ける r1）
    moved = f"{dest}/{lane.ROW_PREFIX}1"
    keys = [r.key for r in rows[from_lane]]
    at = keys.index(key)
    spec = view.lanes[from_lane]
    waits = [f"{from_lane}/{r.key}" for r in rows[from_lane][:at] if r.live]
    waits += [a for a in spec.after if not lane.after_met(a, rows)]
    changed: dict[str, list[str]] = {}
    for name, other in view.lanes.items():
        if name == from_lane:
            continue
        after = [moved if a == f"{from_lane}/{key}" else a for a in other.after]
        after += [moved] if from_lane in other.after else []
        if after != list(other.after):
            changed[name] = list(dict.fromkeys(after))
    if any(r.state == lane.PENDING for r in rows[from_lane][at + 1 :]):
        changed[from_lane] = [*spec.after, moved]
    return waits, changed


def add_lane(
    conn: sa.Connection,
    pid: str,
    decl: dict[str, Any],
    request: Optional[str] = None,
    sprint_plan: Optional[PlanFile] = None,
    replace: Optional[tuple[str, str]] = None,
) -> str:
    """動いている計画へレーンを足す（オーガナイザー）。応えたリクエストがあれば同じトランザクションで閉じる。

    スプリント実行計画を指すレーンは、渡したスプリント実行計画 `sprint_plan` の作業から行を作り、I34 を計画に既にあるレーンと
    合わせて確かめる。`after` の作業の名前は行のキーへ置き換える。`replace`（元のレーン, 行）があれば、元の行の中止・`after` の
    付け替えと待ち・レーンの追加を同じトランザクションで書き、どれかが決まりに当たればすべてを戻す（#4550）。
    """
    lane.lock_plan(conn, pid)
    view, rows = lane.read_view(conn, pid)
    meta = store.read_machine(conn, pid)
    if decl["name"] in view.lanes:
        raise model.Refused(f"計画 {view.name} にレーン {decl['name']} は既にある")
    _check_request(view, request)
    before = _errors_now(conn, pid)
    given = {} if sprint_plan is None else {sprint_plan.doc["name"]: sprint_plan.doc}
    existing = [spec.sprint_plan for spec in view.lanes.values() if spec.sprint_plan is not None]
    _refuse_if(_sprint_input_errors([decl], given, existing))
    after, errs = resolve_after(_after_of(decl), _works_by_lane(view, rows), _gone_works(view, rows))
    _refuse_if(errs)
    changed: dict[str, list[str]] = {}
    if replace is not None:
        _replace_target(view, rows, replace, decl, _pointed(decl, given))
        waits, changed = _replace_afters(view, rows, replace, decl["name"])
        after = list(dict.fromkeys([*after, *waits]))
    seeds = lane_seeds(decl, given)
    tid, added = _lane_added(meta["repo"], view.name, decl, after, given, seeds)
    drafts = [added]
    why = f"行 {replace[0]}/{replace[1]} をレーン {decl['name']} へ移す" if replace is not None else None
    drafts += [model.EventDraft("lane_changed", "organizer", n, reason=why, payload={"after": a}) for n, a in changed.items()]
    _append(conn, pid, drafts + _close_request(request, f"レーン {decl['name']} を足した"))
    lane.create_lane(conn, (meta["repo"], view.name, decl["name"]), pid, seeds)
    if replace is not None:
        # 行の状態は checked_write を通して書く。付け替えた後の after で、元の行を別のレーンが指さないこと（I18）も確かめる
        lane.cancel_row(conn, pid, replace[0], replace[1], lane.RowChange("organizer", why))
    _refuse_if(_new_errors(conn, pid, before))
    return tid


def change_lane(conn: sa.Connection, pid: str, name: str, changes: dict[str, Any], reason: str, request: Optional[str] = None) -> None:
    """レーンの触る場所・after を変える。after の作業の名前は行のキーへ置き換えて書く（#4550）。決まりで新しく当たれば断る。"""
    lane.lock_plan(conn, pid)
    view, rows = lane.read_view(conn, pid)
    if name not in view.lanes:
        raise model.Refused(f"計画 {view.name} にレーン {name} は無い")
    if not changes:
        raise model.Refused("変える値が無い")
    _check_request(view, request)
    if "after" in changes:
        after, errs = resolve_after(changes["after"], _works_by_lane(view, rows), _gone_works(view, rows))
        _refuse_if(errs)
        changes = {**changes, "after": after}
    before = _errors_now(conn, pid)
    drafts = [model.EventDraft("lane_changed", "organizer", name, reason=reason, payload=changes)]
    _append(conn, pid, drafts + _close_request(request, reason))
    _refuse_if(_new_errors(conn, pid, before))


def move_row(conn: sa.Connection, pid: str, src: tuple[str, str], dest: str, reason: str) -> str:
    """課題の行を別のレーンへ移す（オーガナイザー）。移す先へはレーンのステートマシンの関数で行を足す。足した行のキーを返す。"""
    from_lane, key = src
    view, rows = lane.read_view(conn, pid)
    if from_lane not in rows or dest not in rows:
        raise model.Refused(f"計画 {view.name} にレーン {from_lane} か {dest} は無い")
    row = next((r for r in rows[from_lane] if r.key == key), None)
    if row is None:
        raise model.Refused(f"レーン {from_lane} に行 {key} は無い")
    if row.work is not None:
        # I37: 移す先へ渡すのは入力だけで、作業の名前・触る場所と、この行を待つ after を移せない（#4550）
        raise model.Refused(
            f"レーン {from_lane} の行 {key} は作業 {row.work} から作った行で、移せない。"
            f"その作業を新しいスプリント実行計画にして lane add --replace {from_lane}/{key} で足す"
        )
    lane.cancel_row(conn, pid, from_lane, key, lane.RowChange("organizer", f"レーン {dest} へ移す: {reason}"))
    return lane.add_row(conn, pid, dest, row.input, lane.RowChange("organizer", f"レーン {from_lane} の行 {key} から移した: {reason}"))


def pause_plan(conn: sa.Connection, pid: str, reason: str) -> list[str]:
    """計画を区切りで止める（オーガナイザー）。実行中の行のスプリントの ID を返す。

    実行中の行は終わりまで流し、耐久ワークフローは次の行を起動しない。行は中止にせず順番表に残すので、
    `ndf lanes start` を打ち直せば同じ名前の計画が止めた所から続く。動いている計画だけを止められる。
    """
    view, rows = lane.read_view(conn, pid)
    if view.state != lane.RUNNING:
        raise model.Refused(f"計画 {view.name} は{model.label(view.state)}で、区切りで止められない（すぐ止めるのは --now）")
    _append(conn, pid, [model.EventDraft("plan_paused", "organizer", reason=reason)])
    return [r.sprint_id for name in view.lanes for r in rows[name] if r.active]


def stop_plan(conn: sa.Connection, pid: str, reason: str) -> list[str]:
    """計画を中止する（オーガナイザー）。未着手の行を中止にし、実行中の行のスプリントの ID を返す。

    実行中のスプリントはオーガナイザーが書かず、レーンの conductor が `ndf progress cancel` で中止にする。
    """
    view, _ = lane.read_plan(conn, pid)
    if model.is_terminal(view.state):
        raise model.Refused(f"計画 {view.name} は{model.label(view.state)}で、止められない")
    running = lane.cancel_pending(conn, view, reason)
    _append(conn, pid, [model.EventDraft("plan_cancelled", "organizer", reason=reason)])
    return running


def open_request(conn: sa.Connection, pid: str, body: dict[str, Any], reason: str, actor: str) -> str:
    """計画のステートマシンへリクエストを開く（`request_opened`）。リクエストのキーを返す。"""
    view, _ = lane.read_plan(conn, pid)
    key = f"{REQUEST_PREFIX}{len(view.requests) + 1}"
    payload = {"lane": body.get("lane"), "body": body}
    _append(conn, pid, [model.EventDraft("request_opened", actor, key, reason=reason, payload=payload)])
    return key


# レーンの質問（AskUserQuestion）のリクエストの種類（中継のラッパーが `ndf lanes question` で書く。#3035）
QUESTION_KIND = "lane_question"
# レーンのリリース承認のリクエストの種類（`ndf.progress.gate` が書く。リクエストの ID の頭にも使う）。再開の指示の分類も読むので、
# `progress.gate` から読む向きの輪を作らないようここに置く（#4575）
RELEASE_KIND = "lane-release"


def lane_of_wrapper(view: lane.PlanView, wrapper: str) -> Optional[str]:
    """ラッパーの名前（`launch.wrapper_name`）から計画のレーン名を引く。計画のレーンのラッパーでなければ None。"""
    return next((name for name in view.lanes if launch.wrapper_name(str(view.repo), view.name, name) == wrapper), None)


def _same_question(r: lane.Request, name: str, question: dict[str, Any]) -> bool:
    body = r.body
    return (
        body.get("kind") == QUESTION_KIND
        and r.lane == name
        and body.get("tool_use_id") == question.get("tool_use_id")
        and body.get("questions") == question.get("questions")
    )


def ask_request(conn: sa.Connection, pid: str, wrapper: str, question: dict[str, Any]) -> tuple[str, bool]:
    """レーンの質問（hook が書いた `question.json` の中身）を計画のリクエストとして開く。リクエストのキーと、新しく開いたかを返す。

    同じ質問（同じレーン・`tool_use_id`・質問の中身）の開いたリクエストがあれば使い直し、二重に載せない。
    計画のレーンのラッパーでなければ断る。リクエストはオーガナイザーが回答して `ndf lanes request close` で閉じる。
    """
    lane.lock_plan(conn, pid)
    view, _ = lane.read_plan(conn, pid)
    name = lane_of_wrapper(view, wrapper)
    if name is None:
        raise model.Refused(f"ラッパー {wrapper} は計画 {view.name} のレーンのものでない")
    held = next((r for r in view.open_requests() if _same_question(r, name, question)), None)
    if held is not None:
        return held.key, False
    fields = ("tool_use_id", "session_id", "questions", "cwd", "at", "source")
    body = {"kind": QUESTION_KIND, "lane": name, "wrapper": wrapper, **{k: question.get(k) for k in fields}}
    return open_request(conn, pid, body, f"レーン {name} の質問（AskUserQuestion）", model.WORKFLOW_ACTOR), True


def close_request(conn: sa.Connection, pid: str, key: str, reason: str, actor: str = "organizer", level: Optional[str] = None) -> None:
    """回答していないリクエストを採らずに閉じる（オーガナイザー。止まりの知らせはレーンが動き出したら耐久ワークフローが閉じる）。

    `level` は `release_ready` を閉じて組み直すときの上げる桁で、閉じる事象に載せる（省けば直前の桁を保つ。`release_assemble.level_of`）。
    """
    view, _ = lane.read_plan(conn, pid)
    _check_request(view, key)
    if level is not None:
        if view.requests[key].body.get("kind") != RELEASE_READY:
            raise model.Refused(f"--level を付けて閉じられるのは {RELEASE_READY} のリクエストだけで、{key} はそうでない")
        if level not in RELEASE_LEVELS:
            raise model.Refused(f"--level は {' / '.join(RELEASE_LEVELS)} のどれか（渡された値: {level}）")
    payload = {"level": level} if level is not None else None
    _append(conn, pid, [model.EventDraft("request_closed", actor, key, reason=reason, payload=payload)])


# --- リクエストへの回答（`ndf lanes answer`。#4304） ----------------------------------------------------------

# 利用者に問わずにレーンへ戻す回答の語と、回答した者の語
RETURNED = "returned"
BY_HUMAN, BY_ORGANIZER = "human", "organizer"


@dataclass(frozen=True)
class RequestAnswer:
    """開いたリクエストへの回答の記録 1 件。`by` は `human` か `organizer`。"""

    result: str
    reason: str
    by: str


def gate_question(request: lane.Request) -> bool:
    """承認ゲートの質問か。区分の接頭辞は guard `reading-check` の `params`（`contracts/hooks/guards.json`）が持つ。"""
    guards = contracts.load_json("hooks/guards.json")["guards"]
    prefix = next(g["params"]["gate_prefix"] for g in guards if "gate_prefix" in g["params"])
    source = request.body.get("source")
    return isinstance(source, str) and source.startswith(prefix)


def answerable_request(view: lane.PlanView, key: str, answer: RequestAnswer) -> lane.Request:
    """回答を記録できるリクエストかを確かめて返す（書かない）。当たれば `model.Refused`。

    - 利用者に問わずに記録できるのは、レーンへ戻す `returned` だけで、ほかの回答は `by` が `human` のときだけ記録する（I11）
    - `release_ready` は戻す先のレーンが無いので、`approved` か `rejected` だけを受ける
    - 回答の記録は 1 回だけで、違う回答の打ち直しは断る（I2）
    """
    _check_request(view, key)
    request = view.requests[key]
    if answer.by not in (BY_HUMAN, BY_ORGANIZER):
        raise model.Refused(f"回答した者 {answer.by} は {BY_HUMAN} か {BY_ORGANIZER} のどちらでもない")
    if answer.by != BY_HUMAN and answer.result != RETURNED:
        raise model.Refused(
            f"--by {answer.by} で記録できるのは、利用者に問わずに戻す {RETURNED} だけ。利用者の回答は --by {BY_HUMAN} で打つ"
        )
    if request.body.get("kind") == RELEASE_READY and answer.result not in approval_words.ANSWERS:
        raise model.Refused(
            f"{RELEASE_READY} の回答は {' か '.join(approval_words.ANSWERS)}。組み直すときは ndf lanes request close {view.name} {key} で閉じる"
        )
    if request.answer is not None and request.answer["result"] != answer.result:
        raise model.Refused(f"リクエスト {key} には回答 {request.answer['result']} を記録済みで、違う回答は記録できない")
    return request


# レーンのリリースのリクエストの中身で、スプリントのステートマシンの ID を持つ項目（回答を載せるレーンの作業を引く）
SPRINT_STATE = "sprint_state"


def answered_row(conn: sa.Connection, pid: str, rows: lane.Lanes, request: lane.Request) -> Optional[tuple[str, str]]:
    """回答を載せるレーンの作業（行のキー, スプリントの ID）。特定できなければ None。

    リクエストの中身の `sprint_state`（レーンのリリースのリクエストが持つ）があればその作業、無ければそのレーンの実行中の作業。
    `release_ready` は戻す先のレーンを持たない。
    """
    if request.body.get("kind") == RELEASE_READY:
        return None
    sprint_id = request.body.get(SPRINT_STATE)
    if sprint_id:
        found = lane.sprint_row(conn, sprint_id)
        return (found[2].key, sprint_id) if found is not None and found[0] == pid else None
    row = liveness.running_row(rows[request.lane]) if request.lane in rows else None
    return (row.key, str(row.sprint_id)) if row is not None else None


def answer_request(conn: sa.Connection, pid: str, key: str, answer: RequestAnswer) -> tuple[bool, bool]:
    """回答を計画（`request_answered`）とレーンの作業（`row_answered`）へ同じトランザクションで記録する。

    返りは（新しく書いたか, レーンの作業を特定できたか）。同じ回答の打ち直しは何も書かない。リクエストは閉じない
    （レーンが受け取った記録の後に閉じる。I1）。承認ゲートの回答と証跡は、呼ぶ前に書けていること。
    """
    lane.lock_plan(conn, pid)
    view, rows = lane.read_view(conn, pid)
    request = answerable_request(view, key, answer)
    if request.answer is not None:
        return False, request.answer.get("row") is not None
    found = answered_row(conn, pid, rows, request)
    row, sprint_id = found if found is not None else (None, None)
    payload = {"result": answer.result, "reason": answer.reason, "by": answer.by, "row": row, "sprint_id": sprint_id}
    _append(conn, pid, [model.EventDraft("request_answered", BY_ORGANIZER, key, reason=answer.reason, payload=payload)])
    if sprint_id is not None:
        lane.record_answer(conn, sprint_id, {"answer": answer.result, "request": key, "reason": answer.reason})
    return True, sprint_id is not None


# まとめたリリースの回答
RELEASED, REJECTED = "released", "rejected"
RELEASE_RESULTS = (RELEASED, REJECTED)


@dataclass(frozen=True)
class ReleaseAnswer:
    """まとめたリリースの回答。`result` は released か rejected、`version` と `release` は出したバージョンとリリース記録の PR。

    `store` と `delivery` は、オーガナイザーがリリースしたリポジトリの設定から記録の時点に決めた、バージョンの保存先の種類
    （`none`・`versioned`・`unknown`）と本番の届け先の 1 行（#4513）。レーンは回答を受け取る時点の設定で決め直さない。
    """

    result: str
    reason: str
    version: Optional[str] = None
    release: Optional[str] = None
    store: Optional[str] = None
    delivery: Optional[dict[str, Any]] = None


def released_where(strategy: Optional[branch_strategy.Strategy]) -> tuple[str, Optional[dict[str, Any]]]:
    """リリースしたリポジトリの設定 `strategy`（読めなければ None）から決まる、バージョンの保存先の種類と本番の届け先の 1 行（#4513）。

    届け先は種類が `none` で、本番に届く行が 1 つに決まるときだけ返す（`none` 以外は worker が `delivery` を返す）。
    """
    kind = store_kind_of(None if strategy is None else strategy.has_version_number)
    row = production_delivery.production_delivery(strategy.section) if strategy is not None and not strategy.has_version_number else None
    return kind, row


def release_answer_errors(result: str, version: Optional[str]) -> list[str]:
    """まとめたリリースの回答の `version` が、文脈の `product_version`（1 行のリリースの識別子）に合わない誤り（#4513）。

    `released` の回答だけを確かめる（`rejected` は `version` を持たなくてよい）。オーガナイザーの記録（`record_release`）と
    外のオーガナイザーの回答のファイル（`external.read_answer`）の 2 つの受け口で同じ規則を使う。
    """
    if result != RELEASED:
        return []
    return contracts.schema_errors({PRODUCT_VERSION: version}, internal.CONTEXT)


def record_release(conn: sa.Connection, pid: str, keys: list[str], answer: ReleaseAnswer) -> None:
    """まとめたリリースの回答を計画のステートマシンへ記録する（オーガナイザー）。

    まとめたリクエスト `keys` を同じトランザクションで閉じ、閉じる事象に回答（released か rejected・バージョン・リリース記録の PR・
    まとめたリクエストのキー）を載せる。各スプリントのリリース記録と変更要求の数はこの記録から読む
    （変更要求を承認ゲートの記録 gate-rejections へ写すのは承認ゲート P2 #3295）。
    """
    if answer.result not in RELEASE_RESULTS:
        raise model.Refused(f"まとめたリリースの回答 {answer.result} は {' / '.join(RELEASE_RESULTS)} のどれでもない")
    if not keys or len(set(keys)) != len(keys):
        raise model.Refused("まとめたリリースのリクエストが無いか、同じリクエストが重なっている")
    if answer.result == RELEASED and not (answer.version and answer.release):
        raise model.Refused("リリースした回答にはバージョンとリリース記録の PR が要る")
    if errs := release_answer_errors(answer.result, answer.version):
        raise model.Refused(f"まとめたリリースの --version は 1 行のリリースの識別子にする（product_version の形）: {'; '.join(errs)}")
    view, _ = lane.read_plan(conn, pid)
    for key in keys:
        _check_request(view, key)
    done: dict[str, Any] = {"result": answer.result, "version": answer.version, "release": answer.release, "batch": list(keys)}
    if answer.result == RELEASED:
        done.update({k: v for k, v in (("store", answer.store), ("delivery", answer.delivery)) if v is not None})
    drafts = [model.EventDraft("request_closed", "organizer", key, reason=answer.reason, payload={"release": done}) for key in keys]
    _append(conn, pid, drafts)


def release_counts(view: lane.PlanView) -> dict[str, int]:
    """まとめたリリースの回答の数（リクエストごと。released・rejected）。"""
    got = [r.release["result"] for r in view.requests.values() if r.release]
    return {k: got.count(k) for k in RELEASE_RESULTS}


def closed_requests(view: lane.PlanView) -> list[dict[str, Any]]:
    """閉じたリクエストと回答（#3128）。レーンはまとめたリリースの回答（バージョン・リリース記録の PR）をここから読み、自分で探さない。

    `closed` は閉じた理由、`release` はまとめたリリースの回答（採らずに閉じたリクエストは None）。
    """
    return [
        {"request": r.key, "lane": r.lane, "kind": r.body.get("kind"), "closed": r.closed, "release": r.release}
        for r in view.requests.values()
        if r.closed is not None
    ]


def complete_plan(conn: sa.Connection, pid: str) -> bool:
    """計画を完了にする（耐久ワークフロー）。全レーンの行が終わり、回答していないリクエストが無いときだけ書く（I16）。"""
    view, rows = lane.read_view(conn, pid)
    if view.state != lane.RUNNING or not lane.plan_complete(view, rows):
        return False
    _append(conn, pid, [model.EventDraft("plan_completed", "durable")])
    return True


# --- 状態の表示 -----------------------------------------------------------------------------------


def answer_next_grace() -> float:
    """回答が載ってから止まりとして知らせるまでの秒。"""
    return limits.seconds(ANSWER_NEXT)


def _row_item(row: lane.LaneRow, now: datetime) -> dict[str, Any]:
    item = {
        "row": row.key,
        "state": row.state,
        "label": model.label(row.state),
        "input": row.input,
        "sprint_id": row.sprint_id,
    }
    if row.work is not None:
        item["work"] = row.work
    if row.awaiting_next:
        item["awaiting_next"] = {
            "since": row.answered_at.isoformat() if row.answered_at else None,
            "stalled": row.stalled(now, answer_next_grace()),
            "actor": "conductor",
            "next": result.command("progress", "next", row.sprint_id) if row.sprint_id else None,
        }
    return item


def machine_waits(
    view: lane.PlanView, rows: dict[str, list[lane.LaneRow]], listed: Any, free: bool
) -> tuple[dict[str, dict[str, Any]], dict[str, Any]]:
    """起動できる行を持つのに起動を待つレーン（レーン → 待ちの理由と数）と、マシンの集計（#2999・#3989 の決定 5）。

    `listed` はラッパーの一覧（読めなければ None）、`free` はマシンの起動の排他を今取れたか。ほかの計画のステートマシンは、
    起動できるレーンがあるときだけ 1 回読み、集計とレーンごとの判定が同じ読み取りを使う。上限を読めなければ待ちを載せず、
    集計の `cap` を null・`error` に文を載せる（`status` を止めない）。
    """
    wakeable = lane.wakeable_lanes(view, rows)
    own = machine.lanes_of(view, rows)
    table = listed if listed is not None else {}
    # ほかの計画を読むのは、起動できるレーンがあり、一覧を読めたときだけ（読まなければ集計は自分の計画と一覧で数える）
    others = bool(wakeable) and listed is not None
    found = machine.machine_plans(own, table) if others else [own]
    total = machine.count(found, table, "")
    summary: dict[str, Any] = {"lanes": total.total, "cap": None, "unreadable": list(total.unreadable), "others": others}
    try:
        limit = machine.cap()
    except named_cap.NamedCapError as exc:
        return {}, {**summary, "error": str(exc)}
    summary = {**summary, "cap": limit, "error": None}
    if not free:
        return {name: machine.waiting(machine.LOCK, None, None)["waiting"] for name, _ in wakeable}, summary
    out = {}
    for name, _ in wakeable:
        got = machine.count(found, table, launch.wrapper_name(str(view.repo), view.name, name))
        held = machine.over_cap(got, limit, listed is not None)
        if held is not None:
            out[name] = held["waiting"]
    return out, summary


def _lane_items(view: lane.PlanView, rows: dict[str, list[lane.LaneRow]], now: datetime) -> list[dict[str, Any]]:
    """レーンごとの表示の基本の項目（生死とマシンの上限の待ちは呼び手が足す）。

    `goal` はスプリント実行計画を指すレーンだけに載せる。従来形式の計画で空の欄を毎回返さないため。
    """
    return [
        {
            "lane": name,
            "state": lane.lane_state(view, rows, name),
            **({"goal": spec.goal} if spec.goal is not None else {}),
            "after": list(spec.after),
            "rows": [_row_item(r, now) for r in rows[name]],
        }
        for name, spec in view.lanes.items()
    ]


def _stall_warnings(items: list[dict[str, Any]], verdicts: dict[str, Any]) -> list[str]:
    """止まりの警告（回答の後に next を打たない行 → 生死の判定で止まったレーンの順）。"""
    stalls = [
        f"レーン {i['lane']} の行 {r['row']}: 回答が載った後に conductor が next を打っていない（{r['awaiting_next']['since']} から）"
        for i in items
        for r in i["rows"]
        if "awaiting_next" in r and r["awaiting_next"]["stalled"]
    ]
    stalls += [f"レーン {name} の行 {v.row}: {v.reason}" for name, v in verdicts.items() if v.stall]
    return stalls


def _open_request_item(request: lane.Request) -> dict[str, Any]:
    """開いたリクエストの表示。回答と渡し方は、記録のあるリクエストだけに載せる。"""
    item = {"request": request.key, "lane": request.lane, "reason": request.reason}
    recorded = {"answer": request.answer, "delivered": request.delivered}
    return {**item, **{k: v for k, v in recorded.items() if v is not None}}


def _plan_metrics(
    pid: str, view: lane.PlanView, rows: dict[str, list[lane.LaneRow]], stalls: list[str], machine_sum: Optional[dict[str, Any]] = None
) -> dict[str, Any]:
    """計画全体の集計（結果 JSON の metrics）。`machine_sum` はマシンの稼働中の数と上限（生死を読んだときだけ）。"""
    body = {
        "plan_id": pid,
        "plan": view.name,
        "state": view.state,
        "wakeable": [list(w) for w in lane.wakeable_lanes(view, rows)],
        "open_requests": [_open_request_item(r) for r in view.open_requests()],
        "closed_requests": closed_requests(view),
        "decided": list(view.decided),
        "complete": lane.plan_complete(view, rows),
        "stalled": len(stalls),
        "releases": release_counts(view),
    }
    if machine_sum is not None:
        body["machine"] = machine_sum
    return body


def status(conn: sa.Connection, pid: str, now: datetime, probes: Optional[liveness.Probes] = None) -> dict[str, Any]:
    """計画の状態を、計画のステートマシンとレーンのステートマシンの 2 つから作る（受け入れ条件 4）。閉じたリクエストの回答も載せる（#3128）。

    `probes` があれば、実行中の行を持つレーンの生死（`liveness`）を載せ、止まり（`stalled`・`ended`・`idle_conductor`）を `warnings` に
    足す。承認ゲートや質問の回答を待つ行は正常な待ちで、止まりにしない。起動できるのに待つレーンには
    `machine_wait`（理由・数えた稼働中の数・上限）を、集計には `machine`（マシンの稼働中の数・上限）を載せる（#2999・#3989）。

    生死の材料は同じステートマシンの DB を開くサブコマンドを打つので、`probes` を渡すのはトランザクションの外で読む
    `status_of` を使う呼び手だけにする（CLI はステートマシンを読んでトランザクションを閉じてから `status_of` を呼ぶ）。
    """
    view, rows = lane.read_view(conn, pid)
    return status_of(pid, view, rows, now, probes)


def status_of(
    pid: str,
    view: lane.PlanView,
    rows: dict[str, list[lane.LaneRow]],
    now: datetime,
    probes: Optional[liveness.Probes] = None,
) -> dict[str, Any]:
    """読んだ計画とレーンのステートマシンから状態を作る（`status` の本体。生死とマシンの上限は `probes` で観測する）。"""
    verdicts = liveness.judge_lanes(rows, probes) if probes is not None else {}
    waits, machine_sum = machine_waits(view, rows, probes.wrappers(), machine.lock_free()) if probes is not None else ({}, None)
    items = _lane_items(view, rows, now)
    for item in items:
        name = item["lane"]
        if name in verdicts:
            item["liveness"] = verdicts[name].as_dict()
        if name in waits:
            item["machine_wait"] = waits[name]
    stalls = _stall_warnings(items, verdicts)
    metrics = _plan_metrics(pid, view, rows, stalls, machine_sum)
    summary = f"計画 {view.name} は{model.label(view.state)}（レーン {len(items)}・止まり {len(stalls)}）"
    return result.result(TOOL, result.OK, summary, items=items, metrics=metrics, warnings=stalls)
