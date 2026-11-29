"""リリースの承認の証跡（SSOT）・提示と、承認資料が固定した値の行を読み書きし、提示への有効な最新の回答を決める（#4795）。

`ndf ci merge`（`core.merge_approval`）が写しの元の回答と提示を読むため、`domains.release.approval_decide` から証跡と提示の
読み書きをこの層へ移した。`approval_decide` は移した名前を読み込んで使い、CD の判定だけを持つ。

承認資料は、対象のコミット（`approval_words.HEAD_LINE`）に並べて、資料を組んだときに読んだ PR のマージ先（`BASE_LINE`）と、
マージ先の `.ndf/project.json` の blob の oid（`CONFIG_LINE`）を書く。資料を組んだ後に設定かマージ先が変わると、承認する人は
古い届け先を読んで回答するので、読み手役の確かめ（`ndf document-rebuild gate`）と提示は、この 3 行を今の値と照らす。
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import NamedTuple, Optional

from ndf import identity
from ndf.adapters.github import Authored
from ndf.core.approval_words import ANSWERS, BY_LINE, HEAD_LINE, REJECTED, USER_BY

_NS = identity.FIXED_WORDS["workflow_namespace"]
# 証跡（SSOT）のマーカーと、承認資料の提示のマーカー（提示は証跡に数えない）
TRAIL_MARK = f"<!-- {_NS}:release-approval -->"
REQUEST_MARK = f"<!-- {_NS}:release-approval-request -->"
# 証跡の行の見出し
ANSWER_LINE = "回答:"
COMMIT_LINE = "承認したコミット:"
MATERIAL_LINE = "提示した資料:"
ANSWERED_LINE = "回答した資料:"
# 回答のコマンドが問うた時点の有効な最新の回答（コメントの ID か `none`）。無い回答は投稿の順で直前の回答を前の回答とみなす
AFTER_LINE = "前の回答:"
_SHA256 = re.compile(r"^[0-9a-f]{64}$")

# 承認資料のマージ先と設定のバージョン（マージ先の設定の blob の oid）の行の見出し
BASE_LINE = "マージ先:"
CONFIG_LINE = "設定のバージョン:"
_SHA = re.compile(r"\b([0-9a-f]{40})\b")


class Trail(NamedTuple):
    """読んだ SSOT 1 件。`order` はコメントの並び（古い順の番号）、`material` は利用者が回答した資料の SHA-256（無ければ None）。
    `comment_id`・`author_id`・`edited` はコメントの ID・書き手のアカウント ID・編集の有無、`after` は「前の回答:」の値（コメントの ID。
    `none` は 0、行が無ければ None）。"""

    order: int
    author: str
    answer: str
    sha: str
    by: Optional[str] = None
    material: Optional[str] = None
    comment_id: int = 0
    author_id: int = 0
    edited: bool = False
    after: Optional[int] = None


class Presentation(NamedTuple):
    """読んだ提示 1 件（`order` はコメントの並び、`head` は提示したコミット、`material` は資料の SHA-256。形が違えば None）。
    `hashed` は行 `提示した資料:` を持つか（持たないのは旧いバージョンの提示だけ）。"""

    order: int
    head: str
    material: Optional[str]
    hashed: bool
    comment_id: int = 0
    author_id: int = 0
    edited: bool = False


class Chain(NamedTuple):
    """提示への回答の連なり。`latest` は有効な最新の回答（無ければ None）、`members` は連なりで有効とした回答の並び（`order`）。"""

    latest: Optional[Trail]
    members: frozenset[int]


class MaterialFixed(NamedTuple):
    """承認資料が固定した値。`head` は対象のコミット、`base` はマージ先、`config` はマージ先の設定の oid（行が無ければ None）。"""

    head: str
    base: Optional[str]
    config: Optional[str]


def line_value(body: str, label: str) -> Optional[str]:
    """見出し `label` で始まる行の値（最初の 1 行。囲みの「`」を外す）。無ければ None。"""
    for line in body.splitlines():
        if line.startswith(label):
            return line[len(label) :].strip().strip("`").strip()
    return None


def material_lines(head: str, base: str, config: str) -> list[str]:
    """承認資料の、対象のコミット・マージ先・設定のバージョンの 3 行。"""
    return [f"{HEAD_LINE} `{head}`", f"{BASE_LINE} `{base}`", f"{CONFIG_LINE} `{config}`"]


def material_fixed(material: str) -> Optional[MaterialFixed]:
    """承認資料の 3 行を読む。対象のコミットの行が無い・先頭が 40 桁の SHA でなければ None。

    SHA の後ろの注記（`（版上げの PR の HEAD）` など）は読まない。マージ先と設定のバージョンの行が無ければ、その値を None に
    する（設計 PR の承認資料は 2 行を持たない）。"""
    got = line_value(material, HEAD_LINE)
    found = _SHA.match(got.lstrip("`")) if got is not None else None
    if found is None:
        return None
    return MaterialFixed(found.group(1), line_value(material, BASE_LINE), line_value(material, CONFIG_LINE))


def render_trail(answer: str, sha: str, by: str, material_sha256: Optional[str] = None) -> str:
    """証跡のコメントの本文。担い手が利用者のときだけ、回答した資料の SHA-256 の行を足す（#4446）。"""
    if answer not in ANSWERS:
        raise ValueError(f"回答は {', '.join(ANSWERS)} のどれか（渡された値: {answer!r}）")
    if not _SHA.fullmatch(sha):
        raise ValueError(f"承認したコミットは 40 桁の SHA（渡された値: {sha!r}）")
    answered = f"{ANSWERED_LINE} `{material_sha256}`\n" if by == USER_BY and material_sha256 else ""
    return f"{TRAIL_MARK}\n## リリースの承認\n\n{ANSWER_LINE} {answer}\n{COMMIT_LINE} `{sha}`\n{BY_LINE} {by}\n{answered}"


def render_request(material: str, head: str, material_sha256: str) -> str:
    """承認資料の提示のコメントの本文（証跡に数えない）。提示したコミットと資料の SHA-256 の行を持つ（#4446）。"""
    return f"{REQUEST_MARK}\n{HEAD_LINE} `{head}`\n{MATERIAL_LINE} `{material_sha256}`\n\n{material.rstrip()}\n"


def _sha256_of(body: str, label: str) -> Optional[str]:
    got = line_value(body, label)
    return got if got is not None and _SHA256.fullmatch(got) else None


def _after_of(body: str) -> Optional[int]:
    """「前の回答:」の値。`none`（前の回答が無い）は 0、行が無い・形が違えば None。"""
    got = line_value(body, AFTER_LINE)
    if got == "none":
        return 0
    return int(got) if got is not None and got.isdigit() else None


def parse(order: int, author: str, body: str) -> Optional[Trail]:
    """コメント 1 件を証跡として読む。証跡でない・形が違えば None（提示のコメントも None）。"""
    if TRAIL_MARK not in body or REQUEST_MARK in body:
        return None
    answer, commit = line_value(body, ANSWER_LINE), line_value(body, COMMIT_LINE)
    if answer not in ANSWERS or commit is None or not _SHA.fullmatch(commit):
        return None
    return Trail(order, author, answer, commit, line_value(body, BY_LINE), _sha256_of(body, ANSWERED_LINE), after=_after_of(body))


def parse_request(order: int, author: str, body: str) -> Optional[Presentation]:
    """コメント 1 件を提示として読む（提示したコミットと資料の SHA-256）。提示でない・形が違えば None。"""
    if REQUEST_MARK not in body:
        return None
    fixed = material_fixed(body)
    if fixed is None:
        return None
    return Presentation(order, fixed.head, _sha256_of(body, MATERIAL_LINE), line_value(body, MATERIAL_LINE) is not None)


def trail_of(c: Authored, order: int) -> Optional[Trail]:
    """コメント `c` を証跡として読み、コメントの ID・書き手の ID・編集の有無を持たせる。"""
    got = parse(order, c.author, c.body)
    return got._replace(comment_id=c.comment_id, author_id=c.author_id, edited=c.edited) if got is not None else None


def request_in(c: Authored, order: int) -> Optional[Presentation]:
    """コメント `c` を提示として読み、コメントの ID・書き手の ID・編集の有無を持たせる。"""
    got = parse_request(order, c.author, c.body)
    return got._replace(comment_id=c.comment_id, author_id=c.author_id, edited=c.edited) if got is not None else None


def latest_presentation(presented: Sequence[Presentation], head: str) -> Optional[Presentation]:
    """今の HEAD `head` への最新の提示。無ければ None。"""
    on_head = [p for p in presented if p.head == head]
    return max(on_head, key=lambda p: p.order) if on_head else None


def answers_to(answers: Sequence[Trail], presentation: Presentation) -> list[Trail]:
    """提示 `presentation` への利用者の回答（同じ HEAD・その提示より後・同じ資料の SHA-256）を投稿の順に。"""
    got = [
        t
        for t in answers
        if t.by == USER_BY and t.sha == presentation.head and t.order > presentation.order and t.material is not None
        and t.material == presentation.material
    ]  # fmt: skip
    return sorted(got, key=lambda t: t.order)


def answer_chain(answers: Sequence[Trail], presentation: Presentation) -> Chain:
    """提示への有効な最新の回答と、連なりで有効とした回答（設計の「`--after` の照らし合わせ」の規則 1〜5）。

    書き手と編集の条件は呼び出し元が先に絞る。「前の回答:」の無い回答は、投稿の順で直前の回答を前の回答とみなす。
    同じ前の回答を持つ集まりでは、子の回答のうち最も早いものより後に投稿された回答を除き（規則 2）、値がそろえば最も早い回答、
    承認と却下が混じれば最も早い却下を有効とする（規則 3。誤ってマージする側へ倒さない）。"""
    ordered = answers_to(answers, presentation)
    by_id = {t.comment_id: t.order for t in ordered if t.comment_id > 0}
    parent: dict[int, Optional[int]] = {}
    previous: Optional[int] = None
    for t in ordered:
        if t.after is None:
            parent[t.order] = previous
        elif t.after == 0:
            parent[t.order] = None
        else:
            parent[t.order] = by_id[t.after] if t.after in by_id else -1  # 提示への回答に無い親は、どこからもたどらない
        previous = t.order
    latest: Optional[Trail] = None
    members: set[int] = set()
    key: Optional[int] = None
    while True:
        group = [t for t in ordered if parent[t.order] == key]
        if not group:
            return Chain(latest, frozenset(members))
        orders = {t.order for t in group}
        children = [t.order for t in ordered if parent[t.order] in orders]
        if children:
            group = [t for t in group if t.order < min(children)]
        rejected = [t for t in group if t.answer == REJECTED]
        latest = rejected[0] if rejected and len({t.answer for t in group}) > 1 else group[0]
        members.add(latest.order)
        key = latest.order
