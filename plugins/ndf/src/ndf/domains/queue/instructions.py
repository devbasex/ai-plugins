"""`ndf supervisor` の計画に残す、人の指示が最後に入った時刻ともとの文（#7241）。

指示は Issue ごとに 1 件（最後のもの）を計画の `instructed` に残し、Issue のテーマの行（`themes`）が、テーマの Issue のうち最も新しいものを
引く。Issue ごとに持つのは、組が後からつながっても分かれても、指示を失わないためである。人の指示に数えるのは次だけである。

| 人の指示 | 読む所 |
| --- | --- |
| 要望（`--ask`）のうち、人の指示を伝えたフラグ（`--source person`）のあるもの | 届いたメッセージの文が挙げた Issue と、名前を書いたテーマ |
| 並べ替え（`--order`） | 届いたメッセージの番号（だれが決めた順でも同じ） |
| 変更要求 | 却下（`--reject`）のメッセージと、決めることへの回答を写した本文の `## 進行` の `変更要求:` の行 |
| フロントからの文をもとにした起票と本文への追記 | 本文の `人の指示（<時刻>）: <もとの文>` の行と、`必要な理由: 要望` の行 |

フラグの無い要望は、オーガナイザー自身の判断とみなす。本文の行は時刻を持つので、AI が本文を書き換えたり、分けた Issue へ写したりしても新しい指示にならない。
NDF が書く必要な理由（`need_reason.HEADING` の章）は、AI の起票と分割にも付くので数えない。書き込み権限の無い人の本文も数えない。

要望の文は句ごとに読む。流さない・後に回すと頼んだ句と、順の目印に挙げただけの Issue（「#1 より先に」の #1）は、テーマを前へ上げる指示に数えない。
"""

from __future__ import annotations

import re
from collections.abc import Collection, Iterable, Mapping, Sequence
from datetime import datetime, timezone
from typing import Any, Optional

from ndf.adapters.github_trust import ASSOCIATION_FIELD, OWNER_ASSOCIATION, PERMISSION_CHECKED_ASSOCIATIONS
from ndf.core import issue_body
from ndf.domains.queue import authors
from ndf.domains.queue.plain_wishes import WHY
from ndf.domains.queue.scope import AUTHORS, OUTSIDE_WHY
from ndf.domains.queue.shape import ASKED_FIRST, INSTRUCTED, PERSON_PLACED, THEMES, UNBLOCK, debt_issues, drop_row, replace_row
from ndf.domains.queue.wish_runs import CLAUSE, NOT_RUN, OWN_MARK, issue_numbers, urgent_numbers
from ndf.domains.run import need_reason

# 要望のメッセージの、だれの判断かの項目と値: 人の指示を伝えたもの・オーガナイザー自身の判断
SAID_BY = "said_by"
PERSON, ORGANIZER = "person", "organizer"
# 要望のメッセージの、だれが打ったかの項目。値は `SAID_BY` と同じで、フラグが無くても入る。質問への回答だけが読む（#7730・#8041）
TYPED_BY = "typed_by"
# 本文を読んでよい、閉じた Issue の書き手（GitHub の author_association）
_WRITERS = frozenset({OWNER_ASSOCIATION, *PERMISSION_CHECKED_ASSOCIATIONS})
# 書き手のために流してよい範囲の外にある理由
_STRANGERS = (authors.WAITS_CHECK, authors.WAITS_APPROVAL, authors.REJECTED)

_SAID = re.compile(r"^[ \t]*(?:[-*>][ \t]+)?人の指示（(\d{4}-\d\d-\d\d[^）]*)）[:：][ \t]*(\S.*?)[ \t\r]*$", re.MULTILINE)
_CHANGED = re.compile(rf"^- {issue_body.CHANGE}: (.*?)（[^（）]*・(\d{{4}}-\d\d-\d\dT[^（）]+)）[ \t]*(.*?)[ \t\r]*$", re.MULTILINE)
_NDF_REASON = re.compile(rf"^{re.escape(need_reason.HEADING)}[ \t\r]*$.*?(?=^## |\Z)", re.MULTILINE | re.DOTALL)
_DATE = re.compile(r"\d{4}-\d\d-\d\d")

_SENTENCE = re.compile(r"[。\n]")
# 順の目印に挙げた Issue（「#1 より先に」）と、後に回す頼みの語
_ANCHOR = re.compile(rf"{OWN_MARK}\d+\s*より(?:も)?[先前]")
_LATER = re.compile(
    r"\d\s*の次|\d\s*の(?:後|あと)|より(?:も)?(?:後|あと)|後回し|後ろ|最後[にへ]|(?:てから|たら|だら)|まで(?:は)?、?(?:待|流さ|始め)"
)
# 先に流す・順を変えると頼む語
_FORWARD = re.compile(r"流す|流して|流そう|流したい|流し直|先に|先頭|優先|急|至急|前に")
# 人が番号で順を決めたとみなす語（「#1 を流す」だけは、順を決めていない）・後に回す句（「#1 を後回しに」）・別の Issue の次に置く句。後の 2 つは、
# 目印の Issue と置き直す Issue を分けて読む
_PLACE_FIRST = re.compile(r"先に|先頭|最初|優先|急|前に|この順|順で|順に")
_PLACE_LATER = re.compile(r"^(?P<moved>[^をは]*)[をは](?P<place>.*(?:より(?:も)?(?:後|あと)|の(?:後|あと|次)|後回し|後ろ|最後).*)$")
_PLACE_NEXT = re.compile(rf"(?P<anchor>{OWN_MARK}\d+)\s*の次")
# 要望の文に名前があればテーマを挙げたとみなす、名前の長さの下限（1 文字の名前は、ほかの語の一部と見分けられない）
_NAME_LENGTH = 2


def by_person(wish: Mapping[str, Any]) -> bool:
    """要望 `wish` を、人の質問への回答と読んでよいか: 人の指示を伝えたものか、AI の会話の外で人が打ったもの。"""
    return PERSON in (wish.get(SAID_BY), wish.get(TYPED_BY))


def utc(text: str) -> Optional[str]:
    """時刻 `text` を、文字のまま比べられる UTC の形にする。時差が無ければ UTC、日付だけならその日の始めとみなす。時刻でなければ None。"""
    try:
        at = datetime.fromisoformat(text.strip())
    except ValueError:  # noqa: NDF401 ファイル: 人が書いた時刻なので、読めない行は指示に数えない
        return None
    at = at if at.tzinfo is not None else at.replace(tzinfo=timezone.utc)
    return at.astimezone(timezone.utc).isoformat(timespec="seconds")


# --- 本文 -----------------------------------------------------------------------------------


def said_in(issue: Mapping[str, Any]) -> Optional[dict[str, str]]:
    """Issue の一覧の 1 件（REST の行）の本文に残る、最後の人の指示（`at`・`text`）。無ければ None。"""
    body = issue["body"]
    stranger = ASSOCIATION_FIELD in issue and issue[ASSOCIATION_FIELD] not in _WRITERS
    if not body or (issue["state"] == "closed" and stranger):
        return None  # 開いている Issue の書き手は、流してよい範囲で見分ける（`take_bodies`）。書き手の区分を返さない管理先では絞らない
    found = _SAID.findall(body)
    found += [(at, note or condition) for condition, at, note in _CHANGED.findall(body)]
    reason = need_reason.reason_of(_NDF_REASON.sub("", body))
    if reason is not None and reason.startswith(need_reason.WISH):  # 後から足した行もあるので、起票の時刻と書いた日付の新しい方にする
        found += [(at, reason) for at in (issue["created_at"], *_DATE.findall(reason))]
    known = [(at, text) for written, text in found if (at := utc(written)) is not None]
    if not known:
        return None
    at, text = max(known, key=lambda row: row[0])
    changed = utc(issue["updated_at"])  # 本文を変えた時刻より後の指示は無い。先の日付を書いても、ほかの指示を追い越し続けない
    return {"at": at if changed is None else min(at, changed), "text": text}


def take_bodies(entry: dict[str, Any], rows: Iterable[Mapping[str, Any]]) -> None:
    """Issue の行（`themes.theme_row`）の本文に残る人の指示を計画へ写す。書き手をまだ読めていなければ写さない。"""
    if entry[AUTHORS] is None:
        return
    strangers = {n for why, numbers in entry[OUTSIDE_WHY].items() if why in _STRANGERS for n in numbers}
    for row in rows:
        if row["said"] is not None and row["number"] not in strangers:
            _keep_said(entry, [row["number"]], row["said"]["at"], row["said"]["text"])


# --- メッセージ -----------------------------------------------------------------------------


def _keep_said(entry: dict[str, Any], numbers: Iterable[int], at: str, text: str) -> None:
    """Issue `numbers` に人の指示を残す。もっと新しい指示があれば変えない。"""
    known = {row["issue"]: row["at"] for row in entry.setdefault(INSTRUCTED, [])}  # 前の形の計画の途中の周には項目が無い
    for number in dict.fromkeys(numbers):
        if number not in known or known[number] < at:
            replace_row(entry, INSTRUCTED, {"issue": number, "at": at, "text": text})


def _forward_clauses(text: str) -> list[str]:
    """要望の文 `text` の句。理由の文・後に回す文・流さない句は除く。"""
    said = WHY.split(text, maxsplit=1)[0]
    return [c for s in _SENTENCE.split(said) if not _LATER.search(s) for c in CLAUSE.split(s) if not NOT_RUN.search(c)]


def _raising(text: str) -> list[str]:
    """要望の文 `text` のうち、挙げた Issue かテーマを前へ上げる句。順の目印は除く。"""
    return [_ANCHOR.sub("", c) for c in _forward_clauses(text)]


def note_wish(entry: dict[str, Any], message: Mapping[str, Any]) -> None:
    """人の指示を伝えた要望を残す。番号で挙げた Issue と、名前を書いたテーマに残す。"""
    if message.get(SAID_BY) != PERSON:
        return
    text, at = str(message["text"]), utc(message["at"])
    clauses = _raising(text)
    named = [t["issue"] for t in entry[THEMES] if len(t["name"]) >= _NAME_LENGTH and any(t["name"] in c for c in clauses)]
    if at is not None:
        _keep_said(entry, [*(n for c in clauses for n in issue_numbers(c)), *named], at, text)


def note_order(entry: dict[str, Any], message: Mapping[str, Any]) -> None:
    """渡された並び順を、並べた Issue への指示として残す。人が決めた順か（`said_by`）も残す。"""
    at = utc(message["at"]) if "at" in message else None  # 前のバージョンのコマンドが送ったメッセージは時刻を持たない
    if at is not None:
        _keep_said(entry, message["issues"], at, "並べ替え: " + " ".join(f"#{n}" for n in message["issues"]))
    _keep_place(entry, message["issues"], True, message.get(SAID_BY))


def note_rejected(entry: dict[str, Any], message: Mapping[str, Any]) -> None:
    """承認の却下を、直す所を伝えた変更要求として残す。版上げの却下は、どのテーマの指示でもない。"""
    if message["approved"] or not isinstance(message["target"], int):
        return
    if (at := utc(message["at"])) is not None:
        _keep_said(entry, [message["target"]], at, f"{issue_body.CHANGE}: {message['reason']}")


# --- 要望の並びの指定 -----------------------------------------------------------------------


def ordered_in(wishes: Sequence[Mapping[str, Any]]) -> set[int]:
    """要望が、別の Issue との前後か後に回すことを頼んだ Issue（目印の Issue も含む）。だれの判断でも、頼んだ前後をテーマの並びで崩さない。"""
    said = [s for w in wishes for s in _SENTENCE.split(WHY.split(str(w["text"]), maxsplit=1)[0])]
    return {n for s in said if _ANCHOR.search(s) or _LATER.search(s) for n in issue_numbers(s)}


def person_placed(entry: Mapping[str, Any], first: bool) -> set[int]:
    """人が先に流す（`first` が偽なら後に回す）と決めた Issue。オーガナイザーが `--order` で並べたものは入らない（#7696）。"""
    rows = entry[PERSON_PLACED] if PERSON_PLACED in entry else []  # 前の形の計画の途中の周には項目が無い
    return {r["issue"] for r in rows if r["first"] == first and r.get(SAID_BY) == PERSON}


def _keep_place(entry: dict[str, Any], numbers: Iterable[int], first: bool, by: Optional[str] = PERSON) -> None:
    """番号を挙げて、先に流す（`first` が偽なら後に回す）と決めた Issue を、決めた者 `by` と一緒に始まるまで残す（`debt_first`。#7254）。
    人が決めた行は、人のほかの頼みで書き換えない（#7696）。"""
    held = {*entry["queue"], *(entry[UNBLOCK] if UNBLOCK in entry else [])}
    entry[PERSON_PLACED] = [r for r in entry.setdefault(PERSON_PLACED, []) if r["issue"] in held]  # 前の形の計画の途中の周には項目が無い
    kept = set() if by == PERSON else person_placed(entry, True) | person_placed(entry, False)
    for number in (n for n in dict.fromkeys(numbers) if n not in kept):
        drop_row(entry, PERSON_PLACED, number)
        entry[PERSON_PLACED] += [{"issue": number, "first": first, SAID_BY: by}] if number in held else []


def _place_wish(entry: dict[str, Any], text: str) -> None:
    """人の要望の文 `text` が決めた順を残す。別の Issue の次に置く頼みは、目印の Issue が先に流すものなら、同じく先に流す。"""
    clauses = [_ANCHOR.sub("", c) for c in _forward_clauses(text) if _PLACE_FIRST.search(c)]
    _keep_place(entry, [*(n for c in clauses for n in issue_numbers(c)), *urgent_numbers(text)], True)
    for clause in CLAUSE.split(WHY.split(text, maxsplit=1)[0]):
        anchors = {n for found in _PLACE_NEXT.finditer(clause) for n in issue_numbers(found["anchor"])}
        if anchors:
            firsts = {r["issue"] for r in entry[PERSON_PLACED] if r["first"]} - debt_issues(entry)
            _keep_place(entry, [n for n in issue_numbers(clause) if n not in anchors], anchors <= firsts)
        elif (later := _PLACE_LATER.match(clause)) is not None:
            _keep_place(entry, issue_numbers(later["moved"]), False)


def keep_placed(entry: dict[str, Any], wishes: Sequence[Mapping[str, Any]]) -> None:
    """人の指示を伝えた要望が、番号を挙げて決めた順を残す。オーガナイザー自身の判断は、人が決めた順に数えない。"""
    _keep_place(entry, [], True)  # 始まった Issue を外す
    for wish in wishes:
        if wish.get(SAID_BY) == PERSON:
            _place_wish(entry, str(wish["text"]))


def keep_asked(entry: dict[str, Any], wishes: Sequence[Mapping[str, Any]], unmoved: Collection[int] = ()) -> None:
    """人の指示のフラグの無い要望が先に流すと頼んだ Issue を、始まるまで残す。テーマは上げず、その Issue だけを要望の時刻で並べるためである。
    順を変えないと決めた `unmoved` は残さない（`asked_places`。#7696）。"""
    for wish in wishes:
        at = utc(wish["at"]) if wish.get(SAID_BY) != PERSON and wish.get("at") else None
        for n in dict.fromkeys(n for c in _raising(str(wish["text"])) if _FORWARD.search(c) for n in issue_numbers(c)) if at else ():
            if n not in unmoved:
                replace_row(entry, ASKED_FIRST, {"issue": n, "at": at})
    held = {*entry["queue"], *entry[UNBLOCK]}
    entry[ASKED_FIRST] = [row for row in entry.setdefault(ASKED_FIRST, []) if row["issue"] in held]
