"""Issue の承認の証跡（本人のアカウントが書く Issue のコメント）の形と、内容の識別値（#7580）。

証跡は、人が読む文の後ろに、機械が読む 1 行（`<!-- ndf:issue-approval {JSON} -->`）を置いたコメントである。1 度書いたら書き換えない。
ここは文を作る・読む・有効なものを選ぶまでを行い、管理先へは書かない。流してよいラベルは見ない（承認の代わりにならない）。

有効な証跡は、書いた人が本人で、書いた後に編集されておらず、書かれたリポジトリと番号がその Issue と同じものである。
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Literal, NamedTuple, Optional

from ndf import identity
from ndf.adapters.redmine import lf
from ndf.core.issue_body import decode_block, id_line
from ndf.domains.run.issue_history import Comment, Version
from ndf.domains.run.issue_members import Members, Role

# 証跡の形のバージョン。知らないバージョンの証跡は、無いものとみなす
TRAIL_VERSION = 1
APPROVED, REJECTED, DANGEROUS = "approved", "rejected", "dangerous"
COMMENTS, ADOPTED = "comments", "adopted"
# 題と本文への決定。最新の 1 件だけが効く。ほかの種類は、有効なものをすべて合わせる
DECISIONS = (APPROVED, REJECTED, DANGEROUS)
TITLE, BODY, COMMENT = "title", "body", "comment"
Part = Literal["title", "body", "comment"]
# 証跡の種類 → 人が読む文（日本語・英語）。`{by}` は決めた本人、`{at}` は日時、`{writers}` は取り入れた文を書いた人
_SAID = {
    APPROVED: (
        "この Issue の内容は、{by} が {at} に承認しました。NDF はこの内容で作業を始めます。\n"
        "この後に頼む内容が変わった場合は、もう一度確かめてから進めます。",
        "{by} approved the content of this issue at {at}. NDF works from this content and checks again if the request changes.",
    ),
    REJECTED: (
        "この Issue の内容は、{by} が {at} に却下しました。NDF はこの内容では作業しません。",
        "{by} declined the content of this issue at {at}. NDF will not work on it.",
    ),
    DANGEROUS: (
        "この Issue の内容は、危険な頼みと判定したので、{at} に閉じました。NDF は作業しません。",
        "The content of this issue was judged unsafe, so it was closed at {at}. NDF will not work on it.",
    ),
    COMMENTS: (
        "この Issue のコメントを開発に使うかを、{by} が {at} に決めました。",
        "{by} decided at {at} which comments on this issue NDF may use.",
    ),
    ADOPTED: (
        "{writers} の書いた内容を、AI が確かめて、承認を待たずに取り入れました（{at}）。",
        "NDF checked and adopted the content written by {writers} without waiting for approval ({at}).",
    ),
}
_MARK = f"<!-- {identity.FIXED_WORDS['workflow_namespace']}:issue-approval"
_LINE = re.compile(rf"(?:^|\n){_MARK} (\{{.*\}}) -->\s*(?:\n{id_line('')}\S+\s*)?\Z")


class Adopted(NamedTuple):
    """取り入れた文 1 つ（題か本文のバージョンか、コメント）。`content` はその識別値。`login` は人が読む文に使う。"""

    part: Part
    content: str
    by: int
    login: str
    at: str


# 有効な証跡で取り入れた文: 部分・識別値・書いた人・日時
Kept = frozenset[tuple[str, str, int, str]]


class Mark(NamedTuple):
    """コメントの ID と識別値。"""

    id: int
    content: str


@dataclass(frozen=True)
class Trail:
    """証跡 1 件。`by`・`login`・`at` は決めた本人と日時（UTC の ISO 8601）、`content` は決めた題と本文の識別値、`question` は質問の ID、
    `verdict`・`concerns` は AI の見立ての結論と気になる点の種類の名前（AI が書いた文は載せない）。種類に当たらない項目は None か空。"""

    kind: str
    issue: str
    by: int
    login: str
    at: str
    verdict: str
    content: Optional[str] = None
    question: Optional[str] = None
    concerns: tuple[str, ...] = ()
    adopted: tuple[Adopted, ...] = ()
    passed: tuple[Mark, ...] = ()
    refused: tuple[Mark, ...] = ()


def _content_hash(*parts: str) -> str:
    """改行の書き方だけをそろえた識別値。空白・見えない文字・HTML のコメントは、そのまま計算に入れる。"""
    joined = json.dumps([f"ndf-issue-content-v{TRAIL_VERSION}", *map(lf, parts)], ensure_ascii=True)
    return f"sha256:{hashlib.sha256(joined.encode('ascii')).hexdigest()}"


def content_digest(title: str, body: str) -> str:
    """題と本文の、内容の識別値。"""
    return _content_hash(title, body)


def version_digest(part: Part, text: str) -> str:
    """題か本文の 1 つのバージョンの識別値。"""
    return _content_hash(part, text)


def comment_digest(number: int, text: str) -> str:
    """コメントの識別値。別のコメントへ写した同じ文は、違う値になる。"""
    return _content_hash(COMMENT, str(number), text)


def trail_issue(repo: str, ref: str) -> str:
    """証跡に書く Issue の名前（`<所有者>/<リポジトリ>#<番号>`。Redmine のチケットは `#R<番号>`）。"""
    return f"{repo}{ref}"


def trail_comment(trail: Trail) -> str:
    """証跡のコメントの文。"""
    writers = "・".join(dict.fromkeys(a.login for a in trail.adopted))
    said = [text.format(by=trail.login, at=f"{trail.at[:16].replace('T', ' ')} (UTC)", writers=writers) for text in _SAID[trail.kind]]
    row = json.dumps(_raw_of(trail), ensure_ascii=False, separators=(",", ":"))
    # 名前などに `-->` があっても、HTML のコメントの途中で切れないようにする
    return "\n\n".join([*said, f"{_MARK} {row.replace('<', chr(92) + 'u003c').replace('>', chr(92) + 'u003e')} -->"])


def read_trail(text: str) -> Optional[Trail]:
    """コメントの文の証跡。Redmine の注記では、NDF のまとまりの中にあり、後ろに重複を見分ける行が付く。証跡でない・形が違う・知らないバージョンか種類なら None。"""
    block = decode_block(text)
    found = _LINE.search(lf(text if block is None else block.text))
    try:
        return None if found is None else _trail_of(json.loads(found[1]))
    except (AttributeError, KeyError, TypeError, ValueError):  # noqa: NDF401 利用者の入力: 形が違う証跡は、無いものとみなす
        return None


def adopted_row(row: Adopted) -> dict[str, Any]:
    """取り入れた文 1 つの、証跡の JSON に書く形。"""
    return {"part": row.part, "content": row.content, "by": {"id": row.by, "login": row.login}, "at": row.at}


def _raw_of(trail: Trail) -> dict[str, Any]:
    """証跡の JSON。種類に当たらない項目は書かない。"""
    optional = {
        "content": trail.content,
        "question": trail.question,
        "adopted": list(map(adopted_row, trail.adopted)),
        "passed": [m._asdict() for m in trail.passed],
        "refused": [m._asdict() for m in trail.refused],
    }
    return {
        "v": TRAIL_VERSION,
        "kind": trail.kind,
        "issue": trail.issue,
        **{key: value for key, value in optional.items() if value},
        "by": {"id": trail.by, "login": trail.login},
        "at": trail.at,
        "check": {"verdict": trail.verdict, "concerns": list(trail.concerns)},
    }


def _trail_of(raw: Mapping[str, Any]) -> Optional[Trail]:
    if raw["v"] != TRAIL_VERSION or raw["kind"] not in _SAID or (raw["kind"] in DECISIONS and not isinstance(raw["content"], str)):
        return None
    return Trail(
        kind=raw["kind"],
        issue=str(raw["issue"]),
        by=int(raw["by"]["id"]),
        login=str(raw["by"]["login"]),
        at=str(raw["at"]),
        verdict=str(raw["check"]["verdict"]),
        content=raw.get("content"),
        question=raw.get("question"),
        concerns=tuple(map(str, raw["check"]["concerns"])),
        adopted=tuple(
            Adopted(a["part"], str(a["content"]), int(a["by"]["id"]), str(a["by"]["login"]), str(a["at"]))
            for a in _optional_rows(raw, "adopted")
        ),
        passed=_marks_of(raw, "passed"),
        refused=_marks_of(raw, "refused"),
    )


def _optional_rows(raw: Mapping[str, Any], key: str) -> Sequence[Mapping[str, Any]]:
    return raw[key] if key in raw else ()


def _marks_of(raw: Mapping[str, Any], key: str) -> tuple[Mark, ...]:
    return tuple(Mark(int(r["id"]), str(r["content"])) for r in _optional_rows(raw, key))


def _was_decision(comment: Comment) -> bool:
    """編集されたコメントが、題と本文への決定の証跡だったか、今そう読めるか。書いたときの文が分からず、本人のほかの人が編集していれば、
    そうだったとみなす（新しい却下を読めない形に壊して、前の承認を効かせられるため）。"""
    if comment.first is None and any(editor != comment.by for editor in comment.editors):
        return True
    found = (read_trail(text) for text in (comment.first, comment.text) if text is not None)
    return any(trail is not None and trail.kind in DECISIONS for trail in found)


def decision(comments: Iterable[Comment], me: int, issue: str) -> Optional[Trail]:
    """題と本文への、有効な最新の決定。本人のほかの人が書いたものは数えずに飛ばす。編集された決定に当たれば、飛ばさずに「無い」とする。"""
    for comment in _mine_newest_first(comments, me):
        if comment.editors:
            if _was_decision(comment):
                return None
            continue
        trail = read_trail(comment.text)
        if trail is not None and trail.kind in DECISIONS and _same_issue(trail, issue):
            return trail
    return None


def approvals(comments: Iterable[Comment], me: int, issue: str) -> Sequence[Trail]:
    """有効な承認の証跡（新しい順）。"""
    return _valid(comments, me, issue, APPROVED)


def adopted(comments: Iterable[Comment], members: Members, issue: str) -> Kept:
    """有効な証跡で取り入れた文のうち、書いた人が今もメンバーであるもの。"""
    trails = _valid(comments, members.me, issue, ADOPTED)
    return frozenset((a.part, a.content, a.by, a.at) for t in trails for a in t.adopted if members.role(a.by) is Role.MEMBER)


def adopts(kept: Kept, part: Part, version: Version) -> bool:
    """`adopted` が返した文 `kept` に、題か本文のバージョン `version` があるか。"""
    return (
        version.by is not None and version.text is not None and (part, version_digest(part, version.text), version.by, version.at) in kept
    )


def comment_choices(comments: Iterable[Comment], me: int, issue: str) -> dict[Mark, bool]:
    """有効な証跡で本人が決めた、コメントを渡すか（ID と識別値 → 真偽）。同じコメントを何度か決めていれば、新しい決定を採る。"""
    trails = _valid(comments, me, issue, COMMENTS)
    return {mark: use for t in reversed(trails) for marks, use in ((t.passed, True), (t.refused, False)) for mark in marks}


def _valid(comments: Iterable[Comment], me: int, issue: str, kind: str) -> list[Trail]:
    """種類 `kind` の有効な証跡（新しい順）。編集されたものは、その 1 件だけを使わない。"""
    trails = (read_trail(c.text) for c in _mine_newest_first(comments, me) if not c.editors)
    return [t for t in trails if t is not None and t.kind == kind and _same_issue(t, issue)]


def _mine_newest_first(comments: Iterable[Comment], me: int) -> Sequence[Comment]:
    return sorted((c for c in comments if c.by == me), key=lambda c: (c.at, c.id), reverse=True)


def _same_issue(trail: Trail, issue: str) -> bool:
    return trail.issue.lower() == issue.lower()
