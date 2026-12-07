"""レーンの触る場所の観測の判断（#4295）: PR の振り分け・取得の順・最後の観測・失敗の数え方・重なりの知らせ。

どれも純粋な関数で、DB もプロセスも読まない。読み書きは `ndf.progress.plan.touches` が持つ。
"""

from __future__ import annotations

import dataclasses
from collections.abc import Collection, Mapping, Sequence
from datetime import datetime
from typing import Any, NamedTuple, Optional

from ndf.progress import lane
from ndf.progress.lane import Overlap, PlanView, RowRef, rules

# GitHub の PR の一覧の 1 ページの件数の上限（`per_page`）
PAGE_SIZE = 100

RowKey = tuple[str, str]


class Pull(NamedTuple):
    """PR の一覧の 1 件。`head_repo` は head のリポジトリ（消えたフォークは空）。"""

    repo: str
    number: int
    base: str
    head: str
    head_repo: str
    sha: str
    updated: datetime


@dataclasses.dataclass(frozen=True)
class RowTarget:
    """PR を振り分ける先の行。`pulls` は振り分け済みの（リポジトリ, PR）、`sprint_branch` はスプリントブランチ。"""

    repo: str
    pulls: frozenset[tuple[str, int]] = frozenset()
    design_pr: Optional[int] = None
    branch: Optional[str] = None
    sprint_branch: Optional[str] = None


@dataclasses.dataclass(frozen=True)
class Pending:
    """行へ振り分けて、まだファイルを読んでいない組。`ended` は行が終わっているか。"""

    row: RowKey
    pull: Pull
    ended: bool = False


def _ranks(pull: Pull, target: RowTarget) -> tuple[bool, bool, bool, bool]:
    """上の順位から順の、当たり: 振り分け済み・設計 PR・head のブランチ・base。"""
    same = pull.repo == target.repo
    return (
        (pull.repo, pull.number) in target.pulls,
        same and target.design_pr == pull.number,
        same and target.branch is not None and pull.head == target.branch and pull.head_repo == target.repo,
        same and target.sprint_branch is not None and pull.base == target.sprint_branch,
    )


def assign_pulls(pulls: Sequence[Pull], rows: Mapping[RowKey, RowTarget]) -> dict[RowKey, list[Pull]]:
    """PR ごとに 1 つの行を選ぶ（決定 6 の 4 つの順位。同じ順位は（レーン, 行）の辞書順で先の行）。"""
    out: dict[RowKey, list[Pull]] = {}
    for pull in pulls:
        found = {key: _ranks(pull, target) for key, target in rows.items()}
        for rank in range(4):
            hit = sorted(key for key, got in found.items() if got[rank])
            if hit:
                out.setdefault(hit[0], []).append(pull)
                break
    return out


def pick_unread(pending: Sequence[Pending], limit: int) -> list[Pending]:
    """終わった行の組を先に、残りは更新の古い順に、上限まで選ぶ。"""
    ordered = sorted(pending, key=lambda p: (not p.ended, p.pull.updated, p.pull.repo, p.pull.number))
    return ordered[:limit]


def relist_confirms(updated: Sequence[datetime], started: datetime) -> bool:
    """確認の読み直しの 1 ページ目で、走査の間に動いた PR を取りこぼさないと分かるか（I6 の 1）。"""
    return len(updated) < PAGE_SIZE or any(at < started for at in updated)


def is_final(listed: bool, since: Optional[datetime], ended_scan: Optional[datetime], remaining: int) -> bool:
    """最後の観測を書いてよいか（I6 の 3 条件）。時刻はどちらも GitHub の時計。"""
    return listed and ended_scan is not None and since is not None and since >= ended_scan and remaining == 0


def counted_failures(failures: int, failed: bool, attempts: int) -> tuple[Optional[int], bool]:
    """書く失敗の回数（書かなければ None）と、上限に届いたか（I9）。成功は、前に失敗があるときだけ 0 を書く。"""
    if failed:
        return failures + 1, failures + 1 >= attempts
    return (0 if failures else None), False


# 開いている知らせを作り直すときに、古い知らせを閉じる理由。重なるファイルか新しい待ちが増えたときと、表示値は同じまま
# 判定の材料（`design_pairs`。重なりを作った値の組）だけが変わったとき（#5298）とで分ける
CLOSE_GROWN = "重なるファイルが増えた"
CLOSE_REPAIRED = "重なるファイルは同じで、マージで解けるかの判定に使う値の組が変わった"
# 差分だけの知らせを、一覧から外れた設計の重なりを含む知らせに置き換えるときの理由（#5298 の「一覧が変わったときの見直し」）
CLOSE_RELISTED = "マージで解くファイルの一覧から外れた、設計の重なりを含めて知らせ直す"


@dataclasses.dataclass(frozen=True)
class Notices:
    """比較 1 回の知らせ。`close` は閉じるリクエストの（キー, 理由）、`open` は開く知らせの中身、`design_overlaps` は書く全件。"""

    close: tuple[tuple[str, str], ...] = ()
    open: tuple[dict[str, Any], ...] = ()
    design_overlaps: tuple[dict[str, Any], ...] = ()


Pair = tuple[RowRef, RowRef]


def _name_of(ref: RowRef, view: PlanView, names: Mapping[str, str]) -> str:
    if ref.plan == view.machine_id:
        return view.name
    return names[ref.plan] if ref.plan in names else ref.plan


def _body_key(body: Mapping[str, Any]) -> tuple[str, str, str, str, str]:
    """知らせと `design_overlaps` の 1 件の組のキー。"""
    other = body["with"]
    return (body["lane"], body["row"], other["plan"], other["lane"], other["row"])


def _with_of(key: tuple[str, str, str, str, str]) -> dict[str, str]:
    """組のキーから、知らせと `design_overlaps` の `with`（相手の計画・レーン・行）を作る。"""
    return {"plan": key[2], "lane": key[3], "row": key[4]}


def _overlap_key(view: PlanView, names: Mapping[str, str], overlap: Overlap) -> tuple[str, str, str, str, str]:
    own, other = overlap.own, overlap.other
    return (own.lane, own.row, _name_of(other, view, names), other.lane, other.row)


def _history(view: PlanView, ref: RowRef, since: int) -> list[tuple[lane.Touch, ...] | None]:
    """比較済みの事象番号より後の、行の触る場所の変更を事象の順に並べた値（None は設定へ戻る値）。"""
    out: list[tuple[lane.Touch, ...] | None] = []
    for change in view.scope_log:
        if change.seq <= since or change.lane != ref.lane:
            continue
        if change.row is None and change.files is not None:
            out.append(tuple(lane.Touch(v, False) for v in change.files))
        elif change.row == ref.row:
            out.append(None if change.files is None else tuple(lane.Touch(v, True) for v in change.files))
    return out


def _scope_holds(scope: tuple[lane.Touch, ...], label: str, declared: str) -> bool:
    if " & " in label:
        return any(rules._trimmed(t.value) == rules._trimmed(declared) for t in scope)
    return any(rules.touches_meet(t, lane.Touch(label, True)) for t in scope)


def _broken(view: PlanView, overlap: Overlap, item: Mapping[str, str], since: int) -> bool:
    """比較済みより後の変更のどこかで、触る場所どうしの重なりが途切れたか（行ごとに順に当てる。自分の計画の行だけ）。"""
    for ref, side in ((overlap.own, "own"), (overlap.other, "other")):
        if ref.plan != view.machine_id:
            continue
        if any(s is not None and not _scope_holds(s, item["label"], item[side]) for s in _history(view, ref, since)):
            return True
    return False


def _newly(view: PlanView, overlap: Overlap, before: Sequence[Mapping[str, str]], since: int, reordered: bool) -> set[str]:
    """触る場所どうしで新しく重なり始めたファイル。"""
    held = {item["label"] for item in before}
    return {item["label"] for item in overlap.scope_files if reordered or item["label"] not in held or _broken(view, overlap, item, since)}


@dataclasses.dataclass(frozen=True)
class Context:
    """知らせを決める文脈。`reorderable` は `after` で順序を付け直せる行、`reordered` は比較済みより後に前後の鎖があった組、
    `names` はほかの計画の ID → 名前、`since` はほかの計画の ID → その計画との組に使う比較済みの事象番号（読み損ねた計画の
    境界。無ければ `view.seen`）。"""

    reorderable: Mapping[RowRef, bool] = dataclasses.field(default_factory=dict)
    reordered: Collection[Pair] = ()
    names: Mapping[str, str] = dataclasses.field(default_factory=dict)
    since: Mapping[str, int] = dataclasses.field(default_factory=dict)


def _listed(body: Mapping[str, Any], key: str) -> set[str]:
    return set(body[key]) if key in body else set()


def _pair_key(pair: Mapping[str, Any]) -> tuple[Any, ...]:
    a, b = pair["a"], pair["b"]
    return pair["label"], a["value"], a["literal"], b["value"], b["literal"], pair["same_repo"]


def _saved_pairs(request: Optional[lane.Request]) -> list[dict[str, Any]]:
    """知らせに保存した `design_pairs`。知らせが無いか、`design_pairs` を持たない前の形なら空。"""
    if request is None or "design_pairs" not in request.body:
        return []
    return list(request.body["design_pairs"])


def _kept_pairs(current: Optional[lane.Request], overlap: Overlap, design: set[str]) -> list[dict[str, Any]]:
    """知らせに保存する `design_pairs`（#5298）。`design` の表示値ごとに、今回の観測にあれば今回の組で置き換え、
    無ければ開いている知らせ `current` の組を引き継ぐ。`design` に無い表示値の組は含めない。"""
    observed = {p["label"] for p in overlap.design_pairs}
    kept = [dict(p) for p in overlap.design_pairs if p["label"] in design]
    kept += [dict(p) for p in _saved_pairs(current) if p["label"] in design and p["label"] not in observed]
    return sorted(kept, key=_pair_key)


def _design_rule(held: Sequence[lane.Request]) -> Optional[str]:
    """設計の重なりを最後に扱った知らせ（`design_files` が空でない知らせ）の閉じた結果の語。無ければ None。

    差分だけの知らせ（`design_files` が空。`source: diff`）は設計の重なりを扱わないので飛ばす。飛ばさないと、`listed` で
    閉じた後に差分だけの知らせが `base_sync` で閉じたとき、設計の重なりを `listed` で閉じた事実が見えなくなる。"""
    for request in reversed(held):
        if _listed(request.body, "design_files"):
            return request.closed_rule
    return None


def _reopens(view: PlanView, overlap: Overlap, held: Sequence[lane.Request], current: Optional[lane.Request]) -> bool:
    """`listed` で閉じた組を開き直すか（#5298 の「一覧が変わったときの見直し」）。開いている知らせが無いか差分だけの知らせで、
    設計の重なりを最後に扱った知らせ（`_design_rule`）が `listed` で閉じ、今回の設計の重なりの材料に今の一覧で解けない組が
    あれば真。新しいファイルや新しい待ちの有無は見ない。

    開いている差分だけの知らせも対象にするのは、その知らせが後で `base_sync` で閉じても比べ直しのきっかけにならず、
    一覧の変更を通り過ぎた観測の後では、設計の重なりを見直す機会が無くなるためである。"""
    if (current is not None and _listed(current.body, "design_files")) or _design_rule(held) != rules.LISTED:
        return False
    return any(not rules.pair_solvable(view, p) for p in overlap.design_pairs)


def _overlap_notice(
    view: PlanView,
    key: tuple[str, str, str, str, str],
    overlap: Overlap,
    newly: set[str],
    held: Sequence[lane.Request],
    context: Context,
) -> tuple[Optional[tuple[str, str]], Optional[dict[str, Any]]]:
    """組 1 つの（閉じるリクエストの（キー, 理由）, 開く知らせの中身）。増えたファイルも新しい待ちも無ければ書かない（I4）。

    ただし、`listed` で閉じた組の材料が今の一覧で解けなくなったときは、ほかの分岐より先に、設計の全表示値で開き直す。
    差分だけの知らせが開いていれば、それを閉じて置き換える。
    開いている知らせの保存する組（`_kept_pairs`）が変わったときは、表示値が増えなくても作り直す（#5298）。
    """
    last = _listed(held[-1].body, "files") if held else set()
    fresh = set(overlap.files) - last
    current = next((r for r in held if r.closed is None), None)
    waiting = _listed(current.body, "design_files") if current is not None else set()
    reason = CLOSE_GROWN
    if _reopens(view, overlap, held, current):
        design, reason = {p["label"] for p in overlap.design_pairs} | newly, CLOSE_RELISTED
    elif fresh or newly - (waiting if held else set()):
        design = waiting | newly
    else:
        design, reason = waiting, CLOSE_REPAIRED
    pairs = _kept_pairs(current, overlap, design)
    if reason == CLOSE_REPAIRED and (current is None or pairs == _saved_pairs(current)):
        return None, None
    before = _listed(current.body, "files") if current is not None else {f for r in held for f in _listed(r.body, "files")}
    refs = (overlap.own, overlap.other) if overlap.own.plan == overlap.other.plan else ()
    body = {
        "kind": lane.TOUCHES_OVERLAP,
        "lane": key[0],
        "row": key[1],
        # 既定の順序（`rules.default_order`。#4304 の決定 10）が読む、重なった 2 つのレーンとそれぞれの行（自分が先）
        "lanes": [key[0], key[3]],
        "rows": [key[1], key[4]],
        "source": "design" if design else "diff",
        "files": sorted(before | set(overlap.files)),
        "added": sorted(fresh | newly),
        "design_files": sorted(design),
        "design_pairs": pairs,
        "with": _with_of(key),
        "reorderable": sorted({r.lane for r in refs if r in context.reorderable and context.reorderable[r]}),
    }
    return None if current is None else (current.key, reason), body


def overlap_notices(view: PlanView, overlaps: Sequence[Overlap], dirty: Collection[RowRef], context: Context = Context()) -> Notices:
    """I4 で閉じる知らせ・開く知らせの中身・`design_overlaps` を決める。"""
    previous = {_body_key(d): d for d in view.design_overlaps}
    requests = [r for r in view.requests.values() if "kind" in r.body and r.body["kind"] == lane.TOUCHES_OVERLAP]
    close: list[tuple[str, str]] = []
    opened: list[dict[str, Any]] = []
    designs: dict[tuple[str, str, str, str, str], dict[str, Any]] = {}
    for overlap in overlaps:
        key = _overlap_key(view, context.names, overlap)
        before = previous[key]["files"] if key in previous else []
        seen = lane.seq_of(view.seen, view.machine_id)
        since = context.since[overlap.other.plan] if overlap.other.plan in context.since else seen
        newly = _newly(view, overlap, before, since, (overlap.own, overlap.other) in context.reordered)
        if overlap.scope_files:
            designs[key] = {"lane": key[0], "row": key[1], "with": _with_of(key), "files": list(overlap.scope_files)}
        closing, body = _overlap_notice(view, key, overlap, newly, [r for r in requests if _body_key(r.body) == key], context)
        if closing is not None:
            close.append(closing)
        if body is not None:
            opened.append(body)
    return Notices(tuple(close), tuple(opened), _design_overlaps(view, context.names, previous, designs, dirty))


def _design_overlaps(
    view: PlanView,
    names: Mapping[str, str],
    previous: Mapping[tuple, Mapping[str, Any]],
    designs: Mapping[tuple, dict[str, Any]],
    dirty: Collection[RowRef],
) -> tuple[dict[str, Any], ...]:
    """書く `design_overlaps` の全件。比べ直さなかった組は引き継ぎ、重なりが無くなった組は `files: []` にする。"""
    redone = {(_name_of(ref, view, names), ref.lane, ref.row) for ref in dirty}
    out = dict(designs)
    for key, item in previous.items():
        if key in out:
            continue
        ends = {(view.name, key[0], key[1]), key[2:]}
        if ends & redone:
            if item["files"]:
                out[key] = {**item, "files": []}
        else:
            out[key] = dict(item)
    return tuple(out[k] for k in sorted(out))
