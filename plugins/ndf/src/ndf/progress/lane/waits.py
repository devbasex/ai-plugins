"""待ちの判定（#3097・#4050・#4295）: 次に始める行・レーンの状態・フェーズの排他・触る場所の待ちと、観測の急ぎの判定。

`lane.rules` の基盤の関数（`after_met`・`touch_hit` など）を読む。依存は `waits` → `rules` の一方向で、`rules` はこのモジュールを読まない。
どれも計画のステートマシンとレーンのステートマシンの畳み込み（`ndf.progress.lane.types`）を受ける純粋な関数で、DB を読まない。
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from typing import Any, Literal, Optional

from ndf.contracts import limits
from ndf.progress import definition, stages
from ndf.progress.store import TOUCHES
from ndf.progress.lane.rules import (
    _observed_to_the_end,
    _rows_matching,
    _rows_of,
    _same_repo,
    target,
    _uses_design_touches,
    after_met,
    design_record_pending,
    final_seq,
    find_row,
    seq_of,
    touch_hit,
)
from ndf.progress.lane.types import (
    APPROVAL_WAIT,
    CANCELLED,
    COMPLETED,
    DONE_STATES,
    PENDING,
    PHASE_WAIT,
    QUESTION_KIND,
    RELEASE_KIND,
    RUNNING,
    TOUCHES_OVERLAP,
    WAITING_AFTER,
    Lanes,
    LaneRow,
    PlanView,
    Standby,
    MARK_LEFT,
    StandbyMark,
    Wait,
    gate_source,
)


def next_row(view: PlanView, lanes: Lanes, lane: str) -> Optional[dict[str, Any]]:
    """レーンの次に始める行（最初の未着手の行）と、満たされていない after。無ければ None。

    スプリントの行は `after` を見ずに始まる（`after` は実装のフェーズを始める条件。`implementation_wait`）ので、
    `waiting_after` は常に空である。開発ループの行は `after` を満たすまで始まらない（#4050）。
    """
    rows = _rows_of(lanes, lane)
    if any(r.state == RUNNING for r in rows):
        return None
    pending = [r for r in rows if r.state == PENDING]
    if not pending:
        return None
    row = pending[0]
    sprint = row.input.get("kind") == "sprint"
    waiting = [] if sprint else implementation_wait(view, lanes, lane, row.key)
    return {"lane": lane, "row": row.key, "input": row.input, "waiting_after": waiting}


def _after_depth(view: PlanView) -> dict[str, int]:
    """レーンの `after` の辺の深さ（起点の無いレーンが 0）。輪があっても止まる（輪は書き込みの検査 I21 が断る）。"""
    depth: dict[str, int] = {}

    def walk(name: str, seen: frozenset[str]) -> int:
        if name in depth:
            return depth[name]
        if name in seen or name not in view.lanes:
            return -1
        got = 1 + max((walk(target(a)[0], seen | {name}) for a in view.lanes[name].after), default=-1)
        depth[name] = got
        return got

    for name in view.lanes:
        walk(name, frozenset())
    return depth


def _source_pending(ref: str, lanes: Lanes) -> bool:
    """`after` の 1 つが指す起点に、まだ始めていない行が残るか。"""
    lane, row = target(ref)
    return any(r.state == PENDING for r in _rows_matching(_rows_of(lanes, lane), row))


def wakeable_lanes(view: PlanView, lanes: Lanes, free: Optional[int] = None) -> list[tuple[str, str]]:
    """始めてよい未着手の行を持つレーンを（レーン, 行のキー）で、`after` の起点が先に来る順（同じ順位は計画の並び）で返す。

    待つ行は席を返さないので、`after` の起点に未着手の行が残るスプリントの行は、マシンの空き `free` が 2 以上のときだけ返す
    （起点が始めるスロットを 1 つ残す）。`free` が None の呼び手は空きで絞らない（#4050 の決定 15）。
    """
    if view.state != RUNNING:
        return []
    depth = _after_depth(view)
    names = sorted(view.lanes, key=lambda n: depth[n])
    found = [n for n in (next_row(view, lanes, name) for name in names) if n is not None and not n["waiting_after"]]
    if free is not None and free < 2:
        found = [n for n in found if not any(_source_pending(a, lanes) for a in view.lanes[n["lane"]].after)]
    return [(n["lane"], n["row"]) for n in found]


def observation_urgent(view: PlanView, lanes: Lanes) -> bool:
    """触る場所の観測を、観測の間隔を待たずに読み直しのたびに打つか（#4295）。

    観測だけが先へ進める次のどれかがある間は真: 設計の記録か比較を待つ待ちの行・終わって最後の観測の無いスプリントの行・
    全行が終わった後の、完了に要る比較の残り。設計の記録を待つ行でも、取得の失敗が上限に届いた行は数えない。
    """
    rows = [(name, r) for name in view.lanes for r in _rows_of(lanes, name)]
    attempts = int(limits.value(TOUCHES, "attempts"))

    def waiting(name: str, row: LaneRow) -> set[str]:
        waits = {"touches_design", "touches_compare"} & set(touches_wait(view, lanes, name, row.key))
        held = view.retries.get((name, row.key, "design"))
        return waits - {"touches_design"} if held is not None and held[0] >= attempts else waits

    if any(r.holding and waiting(name, r) for name, r in rows):
        return True
    if any(
        r.input.get("kind") == "sprint" and r.started_seq > 0 and r.state in DONE_STATES and final_seq(view, name, r.key) is None
        for name, r in rows
    ):
        return True
    return all(r.state in DONE_STATES for _, r in rows) and not _observed_to_the_end(view, lanes)


def lane_state(view: PlanView, lanes: Lanes, lane: str) -> str:
    """レーンの状態（持たずに行から出す）: 実行中・未着手・after 待ち・完了・中止。"""
    rows = _rows_of(lanes, lane)
    if any(r.state == RUNNING for r in rows):
        return RUNNING
    nxt = next_row(view, lanes, lane)
    if nxt is not None:
        return WAITING_AFTER if nxt["waiting_after"] else PENDING
    return COMPLETED if any(r.state == COMPLETED for r in rows) else CANCELLED


# --- フェーズの排他（#4050） ---------------------------------------------------------------------------


def phase_of(row: LaneRow) -> Optional[str]:
    """行が占めるフェーズ。実行中で、最後の `row_entered` が最後の `row_held` より新しければそのフェーズ（I14）。"""
    if row.state != RUNNING or row.entered_seq <= row.held_seq:
        return None
    return row.phase


def occupants(view: PlanView, lanes: Lanes, lane: str, phase: str) -> list[str]:
    """同じリポジトリの別のレーンで、`phase` を占める実行中のスプリントの行（`<レーン>/<行>`）。開発ループの行は数えない。"""
    return [
        f"{name}/{r.key}"
        for name in view.lanes
        if name != lane and _same_repo(view, name, lane)
        for r in _rows_of(lanes, name)
        if r.input.get("kind") != "loop" and phase_of(r) == phase
    ]


def registered_phases() -> set[str]:
    """登録したパスの重なりで排他するフェーズ（確定仕様化）の id。入る前に登録が要る。"""
    return {p.id for p in definition.load_phases().values() if p.registered}


def spec_overlaps(view: PlanView, lanes: Lanes, lane: str, paths: Optional[Sequence[str]]) -> list[str]:
    """確定仕様化を占める別のレーンの行のうち、登録したパスが `paths` と重なる行（`touch_hit` の規則）。`paths` が空か None なら空。"""
    if paths is None:
        return []
    taken = {o for phase in registered_phases() for o in occupants(view, lanes, lane, phase)}
    return [
        f"{name}/{r.key}"
        for name in view.lanes
        for r in _rows_of(lanes, name)
        if f"{name}/{r.key}" in taken and any(touch_hit(p, q) for p in paths for q in r.spec_paths)
    ]


def implementation_wait(view: PlanView, lanes: Lanes, lane: str, key: str) -> list[str]:
    """実装のフェーズに入る前に待つ先: レーンの `after` のうち満たしていない値を設定の順に返し（#4050 の決定 2）、後ろに
    触る場所の待ち（`touches_wait`）を足す（#4295）。"""
    return [a for a in view.lanes[lane].after if not after_met(a, lanes)] + touches_wait(view, lanes, lane, key)


def _has_released_end(view: PlanView, notice: Mapping[str, Any]) -> bool:
    """重なりの知らせの端（自分の計画の行）に、比較から外した作業があるか（#4304 の I6）。"""
    other = notice["with"]
    ends = {(notice["lane"], notice["row"])}
    if other["plan"] == view.name:
        ends.add((other["lane"], other["row"]))
    return bool(view.released & ends)


def _notice_waits(view: PlanView, lane: str, key: str) -> list[str]:
    """行 `key` を待たせる、設計で確定した値どうしの重なりの開いた知らせ（`touches_overlap:<リクエストのキー>`）。"""
    waits: list[str] = []
    for request in view.open_requests():
        body = request.body
        if body.get("kind") != TOUCHES_OVERLAP or not body.get("design_files"):
            continue
        other = body["with"]
        if _has_released_end(view, body):
            continue
        mine = (body["lane"], body["row"]) == (lane, key)
        theirs = (other["plan"], other["lane"], other["row"]) == (view.name, lane, key)
        if mine or theirs:
            waits.append(f"{TOUCHES_OVERLAP}:{request.key}")
    return waits


def touches_wait(view: PlanView, lanes: Lanes, lane: str, key: str) -> list[str]:
    """行 `key` が実装のフェーズに入る前に触る場所のために待つ先（#4295 の I8・決定 3）。空なら待たない。

    `touches_design`（設計の記録が無い・開き直しで設計 PR が作り直された）、`touches_compare`（自分の比較が記録に届いて
    いない）、`touches_overlap:<リクエストのキー>`（設計で確定した値どうしの重なりの知らせが開いている）。
    """
    row = find_row(lanes, lane, key)
    if row is None:
        return []
    waits: list[str] = []
    got = view.touches.get((lane, key))
    if _uses_design_touches(view, lane, row):
        if design_record_pending(view, lane, row):
            waits.append("touches_design")
        if got is not None and got.design_seq != 0 and seq_of(view.seen, view.machine_id) < got.design_seq:
            waits.append("touches_compare")
    return waits + _notice_waits(view, lane, key)


PhaseWait = Callable[[PlanView, Lanes, str, LaneRow, str, Optional[tuple[str, ...]]], list[str]]


# 排他の規則（phases.json の exclusion）→ 待つ先を求める判定。表に無い規則（none・organizer_batch）は待たない
EXCLUSION_WAITS: dict[str, PhaseWait] = {
    stages.AFTER_TOUCHES: lambda view, lanes, lane, row, _phase, _paths: implementation_wait(view, lanes, lane, row.key),
    stages.REGISTERED_PATHS: lambda view, lanes, lane, _row, _phase, paths: spec_overlaps(view, lanes, lane, paths),
}


def phase_wait(view: PlanView, lanes: Lanes, lane: str, row: LaneRow, phase: str, paths: Optional[tuple[str, ...]]) -> list[str]:
    """行が `phase` に入る前に待つ先。フェーズの表の排他の規則から判定を引く。空なら入ってよい。"""
    return _rule_wait(definition.load_phases()[phase].exclusion, (view, lanes, lane, row, phase, paths))


def _rule_wait(rule: str, args: tuple[PlanView, Lanes, str, LaneRow, str, Optional[tuple[str, ...]]]) -> list[str]:
    """排他の規則 `rule` の待つ先（`phase_wait` の引数の組 `args` で引く）。表に無い規則は待たない。"""
    return EXCLUSION_WAITS[rule](*args) if rule in EXCLUSION_WAITS else []


def held_waits(
    view: PlanView, lanes: Lanes, lane: str, row: LaneRow, phases: Optional[Mapping[str, stages.PhaseDef]] = None
) -> dict[str, list[str]]:
    """待ちの行が待ったフェーズのそれぞれで、保存した登録のまま求め直した待つ先（フェーズ → 待つ先）。

    `phases` は呼び手が既に読んだフェーズの表（`definition.load_phases`）。省くと 1 回だけ読み、どのフェーズの判定にも同じ表を使う。"""
    known = definition.load_phases() if phases is None else phases
    return {p: _rule_wait(known[p].exclusion, (view, lanes, lane, row, p, row.held_paths)) for p in row.held_phase}


# --- 待機レーンの判定（#5151） -------------------------------------------------------------------------


PhaseWait = tuple[Wait, bool] | Literal["none", "unreadable"]


def _phase_wait(view: PlanView, lanes: Lanes, lane: str, row: LaneRow) -> PhaseWait:
    """行のフェーズの待ち。最後の `row_held` が最後の `row_entered` より新しければ、キーが `row_held` の番号の待ちと、解けたか
    （`held_waits` がどのフェーズでも空か）を返す。`row_held` を持たない行と、`row_entered` の方が新しい行は正常な待ちなしで `"none"`。
    `row_held` の中身（待ったフェーズ）を解釈できなければ `"unreadable"`。
    """
    if row.held_seq == 0 or row.entered_seq > row.held_seq:
        return "none"
    known = definition.load_phases()
    if not row.held_phase or any(p not in known for p in row.held_phase):
        return "unreadable"
    return Wait(PHASE_WAIT, str(row.held_seq)), not any(held_waits(view, lanes, lane, row, known).values())


def _approval_waits(view: PlanView, lane: str) -> list[tuple[Wait, bool]]:
    """レーンの閉じていない承認の待ちと、解けたか。承認ゲートの質問（区分が `ndf-gate:` で始まる `lane_question`）は回答の記録で、
    リリースのリクエスト（`lane-release`）は結果の記録（`Request.release`）で解けたとする。区分の無い質問は待ちに数えない。"""
    found: list[tuple[Wait, bool]] = []
    for r in view.open_requests():
        if r.lane != lane:
            continue
        kind = r.body.get("kind")
        if kind == QUESTION_KIND and gate_source(r.body):
            found.append((Wait(APPROVAL_WAIT, r.key), r.answer is not None))
        elif kind == RELEASE_KIND:
            found.append((Wait(APPROVAL_WAIT, r.key), r.release is not None))
    return found


def covering(view: PlanView, lane: str, wait: Wait) -> Optional[StandbyMark]:
    """レーン `lane` の待ち `wait` を覆う予約（そのキーの最後の記録が `standby_left` のとき、その記録）。覆われていなければ None。

    覆いの唯一の判定で、待機の判定（`standby_of`）とリクエストを閉じる判定（`deliver`）が使う。`standby_returned` が最後の
    キーは、待ちに戻ったので覆われていない。"""
    mark = view.standby_marks.get((lane, wait.reason, wait.key))
    return mark if mark is not None and mark.kind == MARK_LEFT else None


def acted(row: LaneRow, mark: StandbyMark, key: Optional[str] = None) -> bool:
    """行 `row` が予約 `mark` の手のキーを持つ `row_resumed` を記録したか。`key` を渡せば、`answered` にそのキーを含むものに限る。

    予約に覆われた待ちの受領の唯一の判定で、`wait_received` とリクエストを閉じる判定（`deliver`）が使う。行が予約の行でなければ偽。"""
    if row.key != mark.row:
        return False
    return any(act == mark.act and (key is None or key in keys) for act, keys in row.resumed_acts)


def wait_resumed(row: LaneRow, mark: StandbyMark, wait: Wait) -> bool:
    """予約 `mark` が覆った待ち `wait` について、予約の手のキーを持つ `row_resumed`（承認はそのキーを `answered` に含むもの）があるか。"""
    return acted(row, mark, None if wait.reason == PHASE_WAIT else wait.key)


def wait_received(view: PlanView, row: LaneRow, mark: StandbyMark, wait: Wait) -> bool:
    """予約 `mark` が覆った待ち `wait` をレーンが受け取ったか。承認は、予約の手のキーと承認のキーを持つ `row_resumed` か、予約より後の
    回答の渡しの記録（`answer_delivered`）。予約より前の渡しの記録は、前の予約や返送のもので、今の予約の受領に数えない（#5151 の r2-4）。
    フェーズの待ちは予約の手のキーを持つ `row_resumed`。"""
    return wait_resumed(row, mark, wait) or _delivered_after(view, mark, wait)


def _delivered_after(view: PlanView, mark: StandbyMark, wait: Wait) -> bool:
    """承認の待ち `wait` に、予約 `mark` より後の回答の渡しの記録（`answer_delivered`）があるか。フェーズの待ちは偽。"""
    request = view.requests.get(wait.key) if wait.reason != PHASE_WAIT else None
    return request is not None and request.delivered_seq > mark.seq


def standby_of(view: PlanView, lanes: Lanes, lane: str) -> Standby:
    """レーンの待機の判定（唯一の判定）。覆われていない待ちと、そのうち解けた待ち、未完了の予約を返す。待ちが空なら待機レーンでない。

    スプリントの行が実行中でないレーンと、開発ループの行のレーンは空。判定に必要な値を欠くレーン（フェーズの待ちを解釈できない）も
    空で返し、呼び手は 1 本と数える（多い側に倒す）。覆われたとは、そのキーの最後の記録が `standby_left` であること。
    未完了の予約 `reserved` は、実行中の行の最後の記録が `standby_left` のキーのうち受領の記録が無いものの `standby_left`（無ければ None）で、
    今の待ちの一覧とは独立に `standby_marks` から引く（`row_entered` で待ちが消えても、受領の前なら予約を返す）。
    `unresumed` は、受領したが予約の手のキーを持つ `row_resumed` が無いキー（画面へ返送した承認）を持つ `standby_left` で、`reserved` とは別に返す。
    """
    row = next((r for r in lanes[lane] if r.state == RUNNING), None) if lane in lanes else None
    if row is None or row.input.get("kind") != "sprint":
        return Standby()
    phase = _phase_wait(view, lanes, lane, row)
    if phase == "unreadable":
        return Standby()
    found = [phase] if isinstance(phase, tuple) else []
    found += _approval_waits(view, lane)
    open_ = [(w, done) for w, done in found if covering(view, lane, w) is None]
    left = [
        (m, Wait(reason, key))
        for (name, reason, key), m in view.standby_marks.items()
        if name == lane and m.kind == MARK_LEFT and m.row == row.key
    ]
    # 再開の有無をキーごとに 1 回だけ求め、渡しの記録と合わせて受領していない予約と、受領したが再開の無い予約に分ける（#5151 の r8-3）。
    # 同じ予約が覆うキーは同じ事象なので、受領していないキーを 1 つでも持つ予約は、事象の番号で `unresumed` から外す
    unreceived: list[StandbyMark] = []
    unresumed: list[StandbyMark] = []
    for m, w in left:
        if wait_resumed(row, m, w):
            continue
        (unresumed if _delivered_after(view, m, w) else unreceived).append(m)
    pending = {m.seq for m in unreceived}
    reserved = min(unreceived, key=lambda m: m.seq, default=None)
    waiting = min((m for m in unresumed if m.seq not in pending), key=lambda m: m.seq, default=None)
    return Standby(tuple(w for w, _ in open_), tuple(w for w, done in open_ if done), reserved, waiting)
