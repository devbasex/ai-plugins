"""棚卸しの AI を呼ぶ前に、呼ぶかと、渡す材料をスクリプトで決める（#8166）。

| 差分の起点とデフォルトブランチの先頭 | 承認した番号 | 呼び出し |
| --- | --- | --- |
| 同じ | 無い | 順位待ちの番号のうち見積の無い Issue だけを渡す、見積だけの呼び出し。見積を付けるものが無ければ呼ばない |
| 同じ | ある | 候補を渡す棚卸し（`human:` の行は渡さない） |
| 違う | 問わない | 候補を渡す棚卸し。候補が無ければ呼ばない |

候補は `ndf issues candidates` と同じ処理（`backlog.cli.gather_candidates`）で集める。Issue の本文は `ndf issues read` と同じ検証（`reading`）を通し、
確かめ待ちの Issue の本文と、ほかの人の承認の無い書き換えを入れない（#7674）。見直しと大整理の候補は、AI が Skill の手順で集める。

マイルストーンのあるリポジトリの差分の棚卸しでは、順位もここで算出し（`ndf issues rank` と同じ処理）、前倒し・後ろ倒しの候補だけを渡す（#8175）。
候補の収集より前に付いた見積で算出するので、この回に付けた見積は次の回の順位に効く。見直しでは、AI が全件に見積を付けてから順位を反映するので、
算出も AI の会話の中で行う。

前の棚卸しが見てから変わらず、差分にも当たらない Issue は候補から外す（`stocktake_seen`。#8167）。
"""

from __future__ import annotations

import sys
from collections.abc import Collection, Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any, NamedTuple, Optional

from ndf.adapters.git import Git
from ndf.core import tracker as tracker_numbers
from ndf.domains.backlog import charge, estimates_decide, estimates_keep, model, rank_decide, reading, state
from ndf.domains.backlog import cli as backlog_cli
from ndf.domains.backlog import selection_decide as sel
from ndf.domains.backlog.approval import Gate, waiting_faults
from ndf.domains.backlog.cli_input import ndf_settings
from ndf.domains.queue import base_span, stocktake_operations, stocktake_seen
from ndf.domains.run import operation
from ndf.domains.run.issues_cli import ApprovalGate
from ndf.domains.run.trackers import Tracker

# 候補の行のうち、AI に渡す項目。`updated_at` と `digest` は反映（`ndf issues apply`）が照らす
_CANDIDATE = ("routes", "updated_at", "digest")
# 前の棚卸しが見たままの Issue でも、候補から外さない経路: 番号を渡されたものと、差分に当たるもの
_ALWAYS = {sel.MANUAL, sel.DIFF_PATH, sel.DIFF_IDENTIFIER, sel.COMMIT_SUBJECT}
_HANDED = ("number", "title", "result", "body")
# 前倒し・後ろ倒しの候補のうち AI に渡す項目（`diff` は境界の Issue との遅延コストの差）
_MOVE = ("number", "from", "to", "cod", "boundary_cod", "diff", "higher_columns", "group")


class Desk(NamedTuple):
    """材料を読む口: メインディレクトリ・Issue の読み書き先・棚卸しの状態の保存先・管理先・承認の検証・見積の尺度・前の棚卸しの記録。"""

    main: Path
    source: backlog_cli.Source
    folder: Path
    tracker: Tracker
    gate: Gate
    config: model.Config
    memory: stocktake_seen.Memory


class Request(NamedTuple):
    """1 つの深さの求め。`ranks` は順位待ちの番号、`awaiting` は残りが確かめる行だけの Issue。"""

    depth: str
    since: str
    approved: Sequence[int] = ()
    ranks: Sequence[int] = ()
    awaiting: Collection[int] = ()


class Material(NamedTuple):
    """AI に渡す材料。

    `issues` は渡す Issue（深さが差分でなければ None）、`digests` は AI が `estimates` で返す見積を記録へ書く番号と要約値
    （順位を `ndf issues rank` で付けるなら空）、`is_filed` は差分が無く承認した番号も無いか（見積だけを求める）、`is_same` は差分が無いか、
    `has_milestones` は順位を付けるマイルストーンがあるか、`moves` はスクリプトが算出した前倒し・後ろ倒しの候補（算出を AI に任せるなら None）、`judged` は操作だけかの見分けが済んでいる番号 → 操作だけか
    （ラベルの付いているものと、前回の判定が使えるもの）、`unchanged` は前の棚卸しが見たままなので外した番号、`current` は棚卸しが見てよい Issue の
    今の要約値（`stocktake_seen.issue_digest`）、`head` はデフォルトブランチの先頭（差分の棚卸しだけ）。"""

    issues: Optional[list[dict[str, Any]]] = None
    digests: Mapping[int, str] = {}
    is_filed: bool = False
    is_same: bool = False
    has_milestones: bool = True
    moves: Optional[list[dict[str, Any]]] = None
    judged: Mapping[int, bool] = {}
    unchanged: Sequence[int] = ()
    current: Mapping[int, str] = {}
    head: Optional[str] = None


def open_material(main: Path, tracker: Tracker) -> Desk:
    """今の作業ディレクトリ（`ndf supervisor` がメインディレクトリで起動する）の材料を読む口。"""
    source = backlog_cli.source_of()
    config = model.config_from(ndf_settings(), None)
    folder = state.state_dir(main, source.repo)
    return Desk(main, source, folder, tracker, ApprovalGate(tracker), config, stocktake_seen.Memory(folder))


def read_material(desk: Desk, want: Request) -> Material:
    """`want` の深さの材料を読む。"""
    if want.depth != model.DIFF:
        return _deep_material(desk, want)
    git = Git(desk.main)
    head = base_span.refresh_base(git).head
    is_same = git.rev_parse(want.since) == head
    if is_same and not want.approved:
        return _filed_material(desk, want)
    return _diff_material(desk, want)._replace(is_same=is_same, head=head)


def _filed_material(desk: Desk, want: Request) -> Material:
    """順位待ちの番号のうち、見積の記録が無いか古く、承認の済んだ Issue。"""
    if not want.ranks:
        return Material([], is_filed=True, is_same=True)
    view = backlog_cli.visible_issues(desk.source)
    missing = _unestimated(desk, [i for i in view.issues if i["number"] in want.ranks])
    rows = [r for r in _handed_rows(desk, missing) if r["result"] == reading.READABLE]
    return Material(rows, _digests(missing, rows), is_filed=True, is_same=True)


def _candidate_digests(
    desk: Desk, want: Request, candidates: Sequence[dict[str, Any]], rows: list[dict[str, Any]], since: str
) -> dict[int, str]:
    """差分の棚卸しの候補のうち、AI に見積を付けさせる番号と要約値。起点より前に作られた Issue の見積は、見直しで付ける（`ndf issues rank` と同じ）。"""
    readable = {r["number"] for r in rows if r["result"] == reading.READABLE}
    due = [i for i in candidates if i["number"] in readable and (i["number"] in want.ranks or i["created_at"] > since)]
    return _digests(_unestimated(desk, due), rows)


def _diff_material(desk: Desk, want: Request) -> Material:
    """差分の棚卸しの候補。残りが確かめる行だけの Issue は、人が承認したもののほかは入れない。"""
    skip = frozenset(want.awaiting) - frozenset(want.approved)

    def is_seen(issue: dict[str, Any], routes: set[str]) -> bool:
        return not routes & _ALWAYS and desk.memory.is_unchanged(issue, lambda: _handed_rows(desk, [issue])[0])

    asked = backlog_cli.Gathering(want.since, sorted({*want.ranks, *want.approved}), skip=skip, is_seen=is_seen)
    got = backlog_cli.gather_candidates(desk.source, desk.folder, asked)
    found = {i["number"]: i for i in got.result["items"]}
    by_number = {i["number"]: i for i in got.view.issues}
    candidates = [by_number[n] for n in found]
    rows = [{**row, **{key: found[row["number"]][key] for key in _CANDIDATE}} for row in _handed_rows(desk, candidates)]
    has_milestones = _has_milestones(got.view)
    moves = _moves(desk, want) if has_milestones and (rows or got.seen) else None  # 候補が無ければ AI を呼ばない
    digests: dict[int, str] = {}
    if not has_milestones or moves is not None:
        digests = _candidate_digests(desk, want, candidates, rows, got.result["metrics"]["since"])
    current = _digests_now(got.view.issues)
    judged = _known_operations(desk, found, current)
    return Material(rows, digests, has_milestones=has_milestones, moves=moves, judged=judged, unchanged=got.seen, current=current)


def _moves(desk: Desk, want: Request) -> Optional[list[dict[str, Any]]]:
    """記録済みの見積で順位を算出して記録し、前倒し・後ろ倒しの候補を、前の順位の表での位置を添えて返す。

    算出できない（依存の輪など）か、承認の済んだ移動があれば None（移動の反映は、AI が見積を付けてから算出した順位の要約値が必要）。"""
    before = rank_decide.table_places(state.read(desk.folder, "backlog-rank", None))
    approved = ["--approved", ",".join(map(str, want.approved))] if want.approved else []
    asked = backlog_cli.build_parser().parse_args(["rank", "--depth", model.DIFF, "--since-ref", want.since, *approved])
    try:
        got = backlog_cli.cmd_rank(asked, lambda _source: desk.gate)
    except backlog_cli.Stop as exc:
        print(f"順位を先に算出できないので、棚卸しの AI に任せる: {exc}", file=sys.stderr, flush=True)
        return None
    metrics = got["metrics"]
    found = [(move, item) for move, key in rank_decide.MOVES for item in metrics[key]]
    if any(item["decision"] == model.APPROVED for _move, item in found):
        return None
    now = rank_decide.table_places(state.read(desk.folder, "backlog-rank", None))
    return [
        {
            "move": move,
            **{k: v for k, v in item.items() if k in _MOVE},
            "before": before.get(item["number"]),
            "now": now.get(item["number"]),
        }
        for move, item in found
    ]


def _deep_material(desk: Desk, want: Request) -> Material:
    """見直しと大整理の材料。候補は AI が集めるので、順位を付けるかと、見積の要る番号と、操作だけかの見分けが済んだ番号だけを決める。"""
    view = backlog_cli.visible_issues(desk.source)
    has_milestones = _has_milestones(view)
    missing = [] if has_milestones else _unestimated(desk, view.issues)
    waiting = waiting_faults(desk.gate, [i["number"] for i in missing])
    digests = {i["number"]: model.snapshot_digest(i) for i in missing if i["number"] not in waiting}
    current = _digests_now(view.issues)
    return Material(None, digests, has_milestones=has_milestones, judged=_known_operations(desk, current, current), current=current)


def _has_milestones(view: charge.View) -> bool:
    """順位を付けるマイルストーンがあるか（`ndf issues rank` と同じく、開いた Issue の付いたもの）。"""
    return bool(view.shared) or any(i["milestone"] for i in view.issues)


def _unestimated(desk: Desk, issues: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    """見積の記録が無いか、見積の後に書き換わった Issue。"""
    stored = estimates_keep.read_estimates(desk.folder)
    return [i for i in issues if not estimates_decide.matches_digest(stored.get(str(i["number"])), model.snapshot_digest(i))]


def _digests(issues: Iterable[dict[str, Any]], rows: Iterable[Mapping[str, Any]]) -> dict[int, str]:
    """`issues` のうち、渡す行 `rows` にあるものの要約値。"""
    handed = {r["number"] for r in rows}
    return {i["number"]: model.snapshot_digest(i) for i in issues if i["number"] in handed}


def _handed_rows(desk: Desk, issues: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    """Issue ごとの、AI に渡してよい番号・題・本文。確かめ待ちの Issue に本文は無い。"""
    page = reading.open_page(issues, desk.source.issues, desk.gate, 0, sys.maxsize)
    return [{key: row[key] for key in _HANDED if key in row} for row in page.items]


def _digests_now(issues: Iterable[dict[str, Any]]) -> dict[int, str]:
    """前の棚卸しと比べる、Issue ごとの今の要約値。"""
    return {i["number"]: stocktake_seen.issue_digest(i) for i in issues}


def _known_operations(desk: Desk, numbers: Collection[int], current: Mapping[int, str]) -> dict[int, bool]:
    """`numbers` のうち、操作だけかの見分けが済んでいるもの。トグルがオフなら読まない。"""
    if not operation.HANDS_OVER:
        return {}
    before = desk.memory.judged({n: current[n] for n in numbers})
    return {**before, **dict.fromkeys(stocktake_operations.labeled_among(desk.tracker, numbers), True)}


class Noted(NamedTuple):
    """見積を記録した件数と、件数・記録しなかった番号・理由の文。"""

    count: int
    note: str


def record_estimates(desk: Desk, material: Material, given: Iterable[Mapping[str, Any]]) -> Noted:
    """AI が返した見積 `given` のうち、材料が求めた番号のものを記録へ書く。"""
    shown = tracker_numbers.ref_in(desk.main)
    got = estimates_keep.keep_estimates(desk.folder, given, material.digests, desk.config, shown)
    left = [n for n in material.digests if n not in got.numbers]
    said = f"見積を {len(got.numbers)} 件記録した"
    if left:
        said += f"。見積を記録しなかった Issue: {' '.join(map(shown, left))}"
    return Noted(len(got.numbers), "。".join([said, *got.refused]))
