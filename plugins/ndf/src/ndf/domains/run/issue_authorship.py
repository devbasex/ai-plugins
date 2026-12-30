"""Issue の題と本文のバージョンの列から、基準の内容を作り、今の内容との違いを分ける（#7580）。

基準の内容は、本人が書いたか承認した題・本文と、取り入れたメンバーの文だけから成る。題と本文を別々に、始まりのバージョンから順にたどり、本人の編集と、
取り入れたバージョンの、変わった行だけを積む。ほかの人の編集は積まないので、その後ろに NDF の追記が続いても、間に挟まった文は入らない。

- 積む編集が、ほかの人の変えた行と同じ行を変えていれば、そのまとまりは積まない（隣の行は重なりとしない）
- 積む編集が、ほかの人の行を別の所へ移すか写していても、その行は積まない
- 積むのに必要なバージョンの中身が消されていれば、基準の内容は作れない（None）

純粋な判定で、管理先は読まない。
"""

from __future__ import annotations

import difflib
import re
from collections.abc import Callable, Sequence
from datetime import datetime
from enum import StrEnum
from typing import NamedTuple, Optional

from ndf.domains.run import criteria_marks, issue_trail, start_conditions
from ndf.domains.run.issue_history import Authorship, Version
from ndf.domains.run.issue_members import Members, Role
from ndf.domains.run.issue_trail import BODY, TITLE, Kept, Part, Trail

# 2 つの文の違いの 1 か所（`difflib` の opcode）: 種類・前の始まりと終わり・後の始まりと終わり
_Span = tuple[str, int, int, int, int]
_SAME = "equal"
# 行を移すときに変わる、行頭の箇条書きの記号・番号・チェックボックス
_MARKER = re.compile(r"^(?:(?:[-*+]|\d+[.)])\s+)?(?:\[[ xX]\]\s*)?")


class Difference(StrEnum):
    """基準の内容と今の内容の違い。HARMLESS は、機械で分かる害の無い書き換え（チェックの有無・行末の空白・空行の数）だけ。"""

    NONE = "none"
    HARMLESS = "harmless"
    TEXT = "text"


class Unused(NamedTuple):
    """基準の内容に積まなかった書き換え 1 つ。`is_mechanical` は、前のバージョンとの違いが、機械で分かる害の無いものだけか。"""

    part: Part
    version: Version
    is_mechanical: bool = False


class Taken(NamedTuple):
    """基準の内容に入れた証跡（承認か取り入れ）1 つと、それで変わった題・本文の前と後。`key` は証跡を見分ける名前。

    `before` は、その証跡より前の基準の内容が無ければ None（ほかの人の Issue の、はじめの承認）。"""

    key: str
    before: Optional[tuple[str, str]]
    after: tuple[str, str]


class Baseline(NamedTuple):
    """基準の内容（題・本文）と、積まなかった書き換え（古い順）と、文の違いを入れた証跡（古い順。#7681）。
    `adopted` は、本人の承認なしで取り入れて、今も使っているメンバーの文（作成したときの文も。古い順。#7683）。"""

    title: str
    body: str
    unused: tuple[Unused, ...]
    taken: tuple[Taken, ...] = ()
    adopted: tuple[tuple[Part, Version], ...] = ()


def baseline_difference(base: Baseline, now: Authorship) -> Difference:
    """基準の内容 `base` と、今の題・本文の違い。`## 着手の条件` のチェックは、人の判断が済んだマーカーなので、変われば文の違いとする。"""
    return content_difference((base.title, base.body), (now.title, now.body))


def content_difference(old: tuple[str, str], new: tuple[str, str]) -> Difference:
    """題と本文の 2 つの組 `old`・`new` の違い。"""
    if old == new:
        return Difference.NONE
    same = (
        _unticked_lines(old[0]) == _unticked_lines(new[0])
        and _unticked_lines(old[1]) == _unticked_lines(new[1])
        and _condition_lines(old[1]) == _condition_lines(new[1])
    )
    return Difference.HARMLESS if same else Difference.TEXT


def harmless_form(text: str) -> list[list[str]]:
    """題か本文を、害の無い書き換えだけが違えば同じになる形にしたもの（同じ内容の確かめを重ねないためのキーに使う。#7643）。"""
    return [_unticked_lines(text), _condition_lines(text)]


def _nonblank_lines(text: str) -> list[str]:
    return [line.rstrip(" \t") for line in text.split("\n") if line.strip(" \t")]


def _unticked_lines(text: str) -> list[str]:
    return [criteria_marks.CHECK_BOX.sub(r"\1[ ] ", line) for line in _nonblank_lines(text)]


def _condition_lines(body: str) -> list[str]:
    found = start_conditions.conditions_text(body)
    return [] if found is None else _nonblank_lines(found)


def still_matches(now: Authorship, content: str) -> bool:
    """今の内容が、識別値 `content` の内容と同じか、害の無い違いだけか。その内容のバージョンが履歴に無ければ偽。"""
    found = _state_with(now, content)
    return found is not None and content_difference((found.title, found.body), (now.title, now.body)) is not Difference.TEXT


def is_after(version: Version, since: str) -> bool:
    """バージョンを、時刻 `since` より後に書いたか（どちらも ISO 8601）。"""
    return datetime.fromisoformat(version.at) > datetime.fromisoformat(since)


def build_baseline(
    now: Authorship, members: Members, kept: Kept = frozenset(), approvals: Sequence[Trail] = (), since: Optional[str] = None
) -> Optional[Baseline]:
    """基準の内容。`kept` は取り入れた文、`approvals` は本人が承認した証跡（新しい順。効くのは先頭で、後ろは承認の前の内容を作るのに使う）。

    承認があれば、いちばん新しい承認の内容のバージョンから始める。無ければ作成したときのバージョンから始め、本人が作成したか、取り入れた文でなければ、基準の内容は無い。
    積むのに必要なバージョンが消されているか、承認した内容のバージョンが履歴に無いときも、基準の内容は無い。
    `since` は、守りを入れた時に既に開発中だった実行を初めて扱った時刻で、あればだれが書いたかによらず、その時の題と本文から始める
    （その後に承認した内容があれば、そこから。#7595）。"""

    def trusted(part: Part, version: Version) -> bool:
        return members.role(version.by) is Role.ME or issue_trail.adopts(kept, part, version)

    found = _state_with(now, str(approvals[0].content)) if approvals else None
    if since is not None:
        start = _later_state(found, _state_since(now, since))
    else:
        start = found if approvals else _created_state(now, trusted)
    if start is None:
        return None
    title = _stacked(_with_current(now.titles, now.title)[start.title_at :], lambda v: trusted(TITLE, v))
    body = _stacked(_with_current(now.bodies, now.body)[start.body_at :], lambda v: trusted(BODY, v))
    if title is None or body is None:
        return None
    taken = [
        *(_approval_taken(now, members, kept, approvals, since, found) if start is found else ()),
        *_adoptions(TITLE, title, members, lambda text: (text, body.text)),
        *_adoptions(BODY, body, members, lambda text: (title.text, text)),
    ]
    changed = tuple(t for t in taken if t.before is None or content_difference(t.before, t.after) is Difference.TEXT)
    return Baseline(title.text, body.text, _unused_edits(now, start, trusted), changed, _adopted_versions(now, members, kept))


def _unused_edits(now: Authorship, start: _State, trusted: Callable[[Part, Version], bool]) -> tuple[Unused, ...]:
    """始まりの時点 `start` より後の、信じる（`trusted`）文でない書き換え（古い順）。"""
    columns: tuple[tuple[Part, Sequence[Version]], ...] = ((TITLE, now.titles[start.title_at :]), (BODY, now.bodies[start.body_at :]))
    later = [(part, *pair) for part, versions in columns for pair in zip(versions, versions[1:], strict=False)]
    unused = [Unused(part, v, _is_mechanical(old, v)) for part, old, v in later if not trusted(part, v)]
    return tuple(sorted(unused, key=lambda u: u.version.at))


def _adopted_versions(now: Authorship, members: Members, kept: Kept) -> tuple[tuple[Part, Version], ...]:
    """取り入れたメンバーの文（作成したときの文も。古い順）。"""
    columns: tuple[tuple[Part, Sequence[Version]], ...] = ((TITLE, now.titles), (BODY, now.bodies))
    adopted = [
        (part, v) for part, versions in columns for v in versions if members.role(v.by) is Role.MEMBER and issue_trail.adopts(kept, part, v)
    ]
    return tuple(sorted(adopted, key=lambda row: row[1].at))


def _is_mechanical(before: Version, after: Version) -> bool:
    """題か本文の続いた 2 つのバージョンの違いが、機械で分かる害の無いものだけか。中身を読めなければ偽。"""
    if before.text is None or after.text is None:
        return False
    return content_difference(("", before.text), ("", after.text)) is not Difference.TEXT


def _adoptions(part: Part, stack: _Stack, members: Members, content: Callable[[str], tuple[str, str]]) -> list[Taken]:
    """題か本文 `part` に積んだ編集のうち、本人のほかが書いて取り入れた証跡。`content` は、その文を入れた題と本文の組。"""
    return [Taken(_adopted_key(part, v), content(old), content(new)) for v, old, new in stack.edits if members.role(v.by) is not Role.ME]


def _adopted_key(part: Part, version: Version) -> str:
    return f"{issue_trail.ADOPTED}:{part}:{issue_trail.version_digest(part, str(version.text))}:{version.by}:{version.at}"


def _approval_taken(
    now: Authorship, members: Members, kept: Kept, approvals: Sequence[Trail], since: Optional[str], found: _State
) -> tuple[Taken, ...]:
    """いちばん新しい承認と、その前までに入れた証跡。承認の前の内容は、承認した時点 `found` までの履歴と、残りの承認から作る。"""
    after = (str(found.title), str(found.body))
    until = now._replace(title=after[0], body=after[1], titles=now.titles[: found.title_at + 1], bodies=now.bodies[: found.body_at + 1])
    before = build_baseline(until, members, kept, approvals[1:], since)
    key = f"{issue_trail.APPROVED}:{approvals[0].content}:{approvals[0].at}"
    if before is None:
        return (Taken(key, None, after),)
    return (*before.taken, Taken(key, (before.title, before.body), after))


class _State(NamedTuple):
    """ある時点の題と本文。`title_at`・`body_at` はバージョンの列の中の位置。"""

    title_at: int
    body_at: int
    title: Optional[str]
    body: Optional[str]


def _with_current(versions: Sequence[Version], now: str) -> list[Version]:
    """バージョンの列。最後のバージョンは今の文なので、中身が読めなくても今の文で埋める。"""
    return [*versions[:-1], versions[-1]._replace(text=now)]


def _created_state(now: Authorship, trusted: Callable[[Part, Version], bool]) -> Optional[_State]:
    """作成したときの題と本文。どちらかが信じる（`trusted`）文でなければ None。"""
    title, body = now.titles[0], now.bodies[0]
    return _State(0, 0, title.text, body.text) if trusted(TITLE, title) and trusted(BODY, body) else None


def _later_state(found: Optional[_State], begun: _State) -> _State:
    """承認した時点 `found` と、守りの始まりの時点 `begun` の、新しい方（同じなら承認した時点）。"""
    return begun if found is None or found.title_at + found.body_at < begun.title_at + begun.body_at else found


def _state_since(now: Authorship, since: str) -> _State:
    """時刻 `since` の題と本文。"""
    titles, bodies = _with_current(now.titles, now.title), _with_current(now.bodies, now.body)
    t, b = (sum(not is_after(v, since) for v in versions[1:]) for versions in (titles, bodies))
    return _State(t, b, titles[t].text, bodies[b].text)


def _state_with(now: Authorship, content: str) -> Optional[_State]:
    """題と本文が識別値 `content` と同じだった、いちばん新しい時点。無ければ None。"""
    titles, bodies = _with_current(now.titles, now.title), _with_current(now.bodies, now.body)
    changes = sorted([(v.at, 0) for v in titles[1:]] + [(v.at, 1) for v in bodies[1:]])
    at, states = [0, 0], [(0, 0)]
    for _, part in changes:
        at[part] += 1
        states.append((at[0], at[1]))
    for t, b in reversed(states):
        title, body = titles[t].text, bodies[b].text
        if title is not None and body is not None and issue_trail.content_digest(title, body) == content:
            return _State(t, b, title, body)
    return None


class _Stack(NamedTuple):
    """積んだ文と、積んだバージョンごとの前と後の文（古い順）。"""

    text: str
    edits: tuple[tuple[Version, str, str], ...]


def _stacked(versions: Sequence[Version], trusted: Callable[[Version], bool]) -> Optional[_Stack]:
    """先頭のバージョンに、信じるバージョンの変えた所だけを順に積んだもの。積むのに必要なバージョンの中身が無ければ None。"""
    base, edits = versions[0].text, []
    for before, after in zip(versions, versions[1:], strict=False):
        if not trusted(after):
            continue
        if base is None or before.text is None or after.text is None:
            return None
        stacked = carry_edit(base, before.text, after.text)
        edits.append((after, base, stacked))
        base = stacked
    return None if base is None else _Stack(base, tuple(edits))


def carry_edit(base: str, before: str, after: str) -> str:
    """`before` から `after` への編集の、変わった行だけを `base` へ移した文。`base` と `before` の違いは、ほかの人の変えた行である。"""
    if base == before:
        return after
    kept, old, new = base.split("\n"), before.split("\n"), after.split("\n")
    others = _spans(kept, old)
    foreign = {_moved_key(line) for tag, _, _, start, end in others if tag != _SAME for line in old[start:end]} - {""}
    # 同じ行が基準の内容にあれば、ほかの人の行ではない
    own = set(kept)
    out = list(kept)
    for tag, start, end, new_start, new_end in reversed(_spans(old, new)):
        place = None if tag == _SAME else _base_range(others, start, end)
        if place is not None:
            out[place[0] : place[1]] = [line for line in new[new_start:new_end] if line in own or _moved_key(line) not in foreign]
    return "\n".join(out)


def _moved_key(line: str) -> str:
    """ほかの人の行を移したか写したかを照らす形。空になるのは、文の無い行だけである。

    条件の文の照らす形は末尾の括弧書きと記号を除くので、全体が括弧書きの行は括弧の中の文で、記号だけの行はその記号で照らす。"""
    text = _MARKER.sub("", line.strip())
    return next(filter(None, criteria_marks.keyed([text, text.strip("（）() ")])), text)


def _spans(old: Sequence[str], new: Sequence[str]) -> list[_Span]:
    return difflib.SequenceMatcher(None, old, new, autojunk=False).get_opcodes()


def _base_range(others: Sequence[_Span], start: int, end: int) -> Optional[tuple[int, int]]:
    """`others`（基準の内容 → 編集の前の文）の後ろの側の範囲 `start`〜`end` に当たる、基準の内容の範囲。ほかの人の変えた行に重なれば None。"""
    for tag, first, _, after_first, after_last in others:
        if tag == _SAME and after_first <= start and end <= after_last:
            return first + start - after_first, first + end - after_first
    # 行を足すだけの編集は、前後がほかの人の行でも重ならない
    return next(((last, last) for _, _, last, lower, upper in others if start == end and lower <= start <= upper), None)
