"""主リポジトリとサブリポジトリの Issue の間の参照から、対になる Issue の組の候補を集める（#7229）。AI を呼ばない。

候補にするのは、blocked by・`## 着手の条件` の `after:`・サブリポジトリの `必要な理由:`・本文の参照（`owner/repo#番号`・`repo#番号`・Issue の URL）
のどれかで、主リポジトリの Issue とサブリポジトリの Issue がつながるもの。流してよい範囲の外の Issue の本文は、外の人が書いた値なので読まない。
集めた行は計画に残し、判断の AI に見せるのは 1 回だけにする。
"""

from __future__ import annotations

import re
from collections.abc import Iterator, Mapping, Sequence
from typing import TYPE_CHECKING, Any, NamedTuple, Optional

from ndf.contracts import limits
from ndf.core import tracker
from ndf.domains.queue.pairs import DELIVERED, MAIN_SIDE, PROVIDER, SUB_SIDE, days_since, merged_only, place_of, ref_of, rows_of
from ndf.domains.queue.shape import BLOCKED_BY, FACTS, PAIR_CHECKED, PAIR_SIDE, PAIRS, TRACKER, outside_scope
from ndf.domains.run import need_reason, record, start_conditions

if TYPE_CHECKING:
    from ndf.domains.queue.world import World

# 組について NDF が書く本文の章。NDF が書いた参照を候補に数えないよう、集める前に除く
HEADING = "## ndf supervisor が見た対の Issue"
# 対の Issue が必要ない理由を書く本文の章
ALONE_HEADING = "## ndf supervisor が対の Issue は必要ないと見た理由"
# つながりの種類（ほかに `BLOCKED_BY`）。`MENTION` だけの組は、昔の経緯を書いただけのことが多い
AFTER, REASON, MENTION = "after", "reason", "mention"
# 本文の参照だけでつながる相手が、閉じてからこの方針の日数を過ぎていれば、候補にしない
OLD_DAYS = "queue.pair-mention-days"
# 参照のある行を材料に載せる文字数
_LINE = 160
_NAME = r"[A-Za-z0-9_.-]+"
_REF = re.compile(
    rf"(?<![A-Za-z0-9_./#-])(?:https://github\.com/)?(?:(?P<owner>{_NAME})/)?(?P<name>{_NAME})(?:#|/issues/)(?P<number>\d+)(?!\d)"
)


class Link(NamedTuple):
    """Issue `source` から、もう一方の種類のリポジトリの Issue `target` へのつながり。"""

    source: str
    target: str
    kind: str
    line: str


class _Source(NamedTuple):
    """開いている Issue 1 件。`trusted` は流してよい範囲の中か（本文を読んでよいか）。"""

    title: str
    body: str
    trusted: bool


def mark_sides(world: World, state: dict[str, Any]) -> bool:
    """リポジトリの種類を計画へ写し、主リポジトリとサブリポジトリの両方があるかを返す。GitHub の Issue でないもの・まだ判断していないものは除く。"""
    for main, entry in state["repos"].items():
        used = bool(entry["name"]) and not entry["leaving"] and entry[TRACKER] != tracker.REDMINE
        entry[PAIR_SIDE] = (SUB_SIDE if world.is_sub_repository(main) else MAIN_SIDE) if used else None
    return {MAIN_SIDE, SUB_SIDE} <= {e[PAIR_SIDE] for e in state["repos"].values()}


def _plan_names(state: Mapping[str, Any]) -> dict[str, str]:
    """本文に書かれるリポジトリの名前（小文字。`owner/repo` と、1 つに決まる `repo`）→ 計画の持つ `owner/repo`。"""
    full = [e["name"] for e in state["repos"].values() if e[PAIR_SIDE] is not None]
    short = [name.split("/")[1].lower() for name in full]
    return {name.lower(): name for name in full} | {s: n for s, n in zip(short, full, strict=True) if short.count(s) == 1}


def _mentions(body: str, names: Mapping[str, str]) -> Iterator[tuple[str, str]]:
    """本文が挙げる計画のリポジトリの Issue の参照と、その行。"""
    for line in body.splitlines():
        for found in _REF.finditer(line):
            written = f"{found['owner']}/{found['name']}" if found["owner"] else found["name"]
            if (repo := names.get(written.lower())) is not None:
                yield ref_of(repo, int(found["number"])), line.strip()[:_LINE]


def _body_links(source: str, repo: str, body: str, names: Mapping[str, str]) -> Iterator[Link]:
    """本文から読むつながり。"""
    afters = {ref_of(names[owner], n) for owner, n in start_conditions.after_refs(body, repo) if owner in names}
    reason = need_reason.reason_of(body)
    reasons = set() if reason is None else {ref for ref, _line in _mentions(reason, names)}
    for ref, line in _mentions(body, names):
        yield Link(source, ref, AFTER if ref in afters else REASON if ref in reasons else MENTION, line)


def _open_issues(world: World, state: Mapping[str, Any]) -> dict[str, _Source]:
    """組を作るリポジトリの開いている Issue。対の Issue が必要ない理由が本文にある Issue は、もう確かめたとして計画へ写す。"""
    out: dict[str, _Source] = {}
    for main, entry in state["repos"].items():
        if entry[PAIR_SIDE] is None:
            continue
        rows = world.pair_sources(main)
        outside = outside_scope(entry, [r["number"] for r in rows])
        bodies = {r["number"]: str(r["body"]) if r["body"] else "" for r in rows}  # 本文の無い Issue は None で届く
        checked = {n for n, body in bodies.items() if ALONE_HEADING in body}
        entry[PAIR_CHECKED] = sorted({*entry[PAIR_CHECKED], *checked} & bodies.keys())
        for r in rows:
            body = start_conditions.drop_section(bodies[r["number"]], HEADING)
            out[ref_of(entry["name"], r["number"])] = _Source(r["title"], body, r["number"] not in outside)
    return out


def _links(state: Mapping[str, Any], opened: Mapping[str, _Source]) -> list[Link]:
    """主リポジトリとサブリポジトリの Issue の間のつながりのすべて。"""
    names = _plan_names(state)
    sides = {e["name"]: e[PAIR_SIDE] for e in state["repos"].values() if e[PAIR_SIDE] is not None}
    found: list[Link] = []
    for ref, issue in opened.items():
        if issue.trusted:
            found += _body_links(ref, ref.rsplit("#", 1)[0], issue.body, names)
    for entry in (e for e in state["repos"].values() if e[PAIR_SIDE] is not None):
        for fact in entry[FACTS]:
            source = ref_of(entry["name"], fact["issue"])
            targets = [ref_of(names[b["repo"].lower()], b["number"]) for b in fact[BLOCKED_BY] if b["repo"].lower() in names]
            found += [Link(source, target, BLOCKED_BY, "") for target in targets if source in opened]
    return [k for k in found if sides[k.source.rsplit("#", 1)[0]] != sides[k.target.rsplit("#", 1)[0]]]


def new_row(main: str, sub: str) -> dict[str, Any]:
    """まだ判断していない組の行。

    `closed`・`merged` は Issue → 閉じた・マージした時刻、`kinds`・`lines` はつながりの種類と参照のある行、`mentions` は本文が相手を挙げる方、
    `waits` は相手を待つ（blocked by・`after:`）方、`reasonless` はサブリポジトリの Issue の本文に流す必要な理由が無いか。`judged` は判断の AI が
    見たか、`paired` は対か、`provider` は口を作る側、`early` は使う側を先に作ってよいか、`delivered` は口を作る側の変更を含むバージョンが
    出たか。`noted` は本文に書いたか、`told` は済んだことを判断へ渡したか、`overdue` は決めた日数を超えたか、`loop` は待ちが輪になるか。"""
    return {
        "main_issue": main, "sub_issue": sub, "titles": {}, "closed": {}, "merged": {}, "kinds": [], "lines": [], "mentions": [], "waits": [],
        "reasonless": False, "judged": False, "paired": False, PROVIDER: None, "early": False, "why": None, DELIVERED: False,
        "noted": False, "told": False, "overdue": False, "loop": False,
    }  # fmt: skip


def _relinked(row: dict[str, Any], links: Sequence[Link], opened: Mapping[str, _Source]) -> dict[str, Any]:
    """組 `row` のつながりを、今読んだ `links` に置き換えた行。閉じた blocked by は GitHub の開いた相手から消えるので、待つ方は消さない。"""
    waits = [k.source for k in links if k.kind in (BLOCKED_BY, AFTER)]
    sub = opened.get(row["sub_issue"])
    return {
        **row,
        "kinds": sorted({k.kind for k in links}),
        "lines": list(dict.fromkeys(k.line for k in links if k.line))[:2],
        "mentions": sorted({k.source for k in links if k.line}),
        "waits": sorted({*waits, *(row["waits"] if any(row["closed"].values()) else [])}),
        "reasonless": sub is not None and need_reason.reason_of(sub.body) is None,
    }


def _read_closed(world: World, state: Mapping[str, Any], refs: Sequence[str]) -> dict[str, dict[str, Any]]:
    """開いていない Issue `refs` の題と閉じた時刻。Issue でない番号（PR など）は入らない。"""
    wanted: dict[str, list[int]] = {}
    for ref in refs:
        if (place := place_of(state, ref)) is not None:
            wanted.setdefault(place.main, []).append(place.number)
    out: dict[str, dict[str, Any]] = {}
    for main, numbers in wanted.items():
        name = state["repos"][main]["name"]
        out |= {ref_of(name, n): found for n, found in world.closed_issues(main, sorted(set(numbers))).items()}
    return out


def _with_ends(row: dict[str, Any], state: Mapping[str, Any], opened: Mapping[str, _Source], closed: Mapping[str, Any]) -> None:
    """組の Issue の題と、閉じた・マージした時刻を写す。開き直した Issue の時刻は消す。"""
    for ref in (row["main_issue"], row["sub_issue"]):
        if ref in opened:
            row["titles"][ref], row["closed"][ref] = opened[ref].title, None
            place = place_of(state, ref)
            merged = place is not None and merged_only(place.entry, place.number)
            row["merged"][ref] = (row["merged"].get(ref) or record.now()) if merged else None
        elif ref in closed:
            row["titles"][ref], row["closed"][ref] = closed[ref]["title"], closed[ref]["at"]


def _worth_judging(row: Mapping[str, Any]) -> bool:
    """判断の AI に見せる候補か。相手が Issue でない・参照だけの相手がずっと前に閉じたものは見せない。"""
    ends = [row["closed"].get(ref) for ref in (row["main_issue"], row["sub_issue"])]
    if len(row["titles"]) < 2:
        return False
    return row["kinds"] != [MENTION] or all(at is None or days_since(at) <= limits.value(OLD_DAYS, "count") for at in ends)


def _links_by_ends(state: Mapping[str, Any], opened: Mapping[str, _Source]) -> dict[tuple[str, str], list[Link]]:
    """組の両端（主リポジトリの Issue, サブリポジトリの Issue）→ その間のつながり。"""
    sub_names = {e["name"] for e in state["repos"].values() if e[PAIR_SIDE] == SUB_SIDE}
    links: dict[tuple[str, str], list[Link]] = {}
    for k in _links(state, opened):
        ends = (k.target, k.source) if k.source.rsplit("#", 1)[0] in sub_names else (k.source, k.target)
        links.setdefault(ends, []).append(k)
    return links


def _kept_unlinked(row: Mapping[str, Any]) -> bool:
    """つながりが消えても残す組か。対と決めた組と、片方が閉じた判断前の組。"""
    return bool(row["paired"] or (not row["judged"] and any(row["closed"].values())))


def _unread_refs(
    rows: Mapping[tuple[str, str], Mapping[str, Any]], fresh: set[tuple[str, str]], opened: Mapping[str, _Source]
) -> list[str]:
    """組の Issue のうち、開いておらず、閉じた時刻をまだ読んでいないもの。"""
    unread = [ref for ends, r in rows.items() for ref in ends if ref not in opened and not r["closed"].get(ref)]
    return [ref for ref in dict.fromkeys(unread) if not _known_other(ref, rows, fresh)]


def collect_pairs(world: World, state: dict[str, Any]) -> None:
    """組を集め直して計画へ写す。判断の済んだ組は残し、両方が閉じた組と、つながりの消えた判断前の組は外す。"""
    opened = _open_issues(world, state)
    links = _links_by_ends(state, opened)
    known = {(r["main_issue"], r["sub_issue"]): r for r in rows_of(state)}
    fresh = links.keys() - known.keys()
    rows = {
        ends: _relinked(known.get(ends) or new_row(*ends), links[ends] if ends in links else [], opened)
        for ends in dict.fromkeys([*known, *links])
        if ends in links or _kept_unlinked(known[ends])
    }
    unread = _unread_refs(rows, fresh, opened)
    closed = _read_closed(world, state, unread) if unread else {}
    for ends, row in rows.items():
        _with_ends(row, state, opened, closed)
        if ends in fresh and not _worth_judging(row):  # 判断したとみなして残し、次の周で読み直さない
            row["judged"] = True
    state[PAIRS] = [r for ends, r in rows.items() if not all(r["closed"].get(ref) for ref in ends)]


def _known_other(ref: str, rows: Mapping[tuple[str, str], Mapping[str, Any]], fresh: set[tuple[str, str]]) -> bool:
    """前に読んで Issue でないと分かった参照か（組が残っていて、題が無い）。"""
    return any(ref in ends and ends not in fresh and row["judged"] and ref not in row["titles"] for ends, row in rows.items())


def written_ref(state: Mapping[str, Any], text: str) -> Optional[str]:
    """判断の AI が書いた参照を、計画の持つ参照の形にする。読めなければ None。"""
    return next((ref for ref, _line in _mentions(text, _plan_names(state))), None)


def plan_name(state: Mapping[str, Any], written: str) -> Optional[str]:
    """判断の AI が書いたリポジトリの名前を、計画の持つ名前にする。計画に無ければ None。"""
    return _plan_names(state).get(written.lower())
