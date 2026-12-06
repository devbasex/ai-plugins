"""リリースの承認の証跡（SSOT）・提示と、承認資料が固定した値の行を読み書きし、提示への有効な最新の回答を決める（#4795）。

`ndf ci merge`（`core.merge_approval`）が写しの元の回答と提示を読むため、`domains.release.approval_decide` から証跡と提示の
読み書きをこの層へ移した。`approval_decide` は移した名前を読み込んで使い、CD の判定だけを持つ。

承認資料は、対象のコミット（`approval_words.HEAD_LINE`）に並べて、資料を組んだときに読んだ PR のマージ先（`BASE_LINE`）と、
マージ先の `.ndf/project.json` の blob の oid（`CONFIG_LINE`）を書く。資料を組んだ後に設定かマージ先が変わると、承認する人は
古い届け先を読んで回答するので、読み手役の確かめ（`ndf document-rebuild gate`）と提示は、この 3 行を今の値と照らす。

提示のコメントは、資料の前の見出しの部分に、提示の時点の 4 行（マージ先・本番へ反映されるか・設定のバージョン・マージする主体。
`Fixed`）とリポジトリ・PR 番号を固定する。回答は「回答した提示:」で提示のコメントの ID を、「前の回答:」で回答を問うた時点の
有効な最新の回答を持ち、`answer` はこの 4 行を回答の時点の値と照らす（I2）。MVV 判定の回答は、判定が読んだ資料のマージ先・
設定のバージョンと、マージする主体の 3 行を持つ。
"""

from __future__ import annotations

import re
from collections.abc import Callable, Sequence
from typing import NamedTuple, Optional, TypeVar

from ndf import identity
from ndf.adapters.github import Authored, GitHub, GitHubError, text_of
from ndf.core.approval_words import ANSWERS, BY_LINE, HEAD_LINE, MVV_BY, REJECTED, USER_BY

_NS = identity.FIXED_WORDS["workflow_namespace"]
# 証跡（SSOT）のマーカーと、承認資料の提示のマーカー（提示は証跡に数えない）
TRAIL_MARK = f"<!-- {_NS}:release-approval -->"
REQUEST_MARK = f"<!-- {_NS}:release-approval-request -->"
# 後処理の完了の記録（`--approval` を受けた `release-steps merge` が、本番の PR・戻す PR・リリース記録を終えた後に書く）と、
# 記録を書いた実行が上げる成果物の名前（`{comment}` は記録のコメントの ID）
DONE_MARK = f"<!-- {_NS}:release-merge-done -->"
DONE_ARTIFACT = "ndf-release-merge-done-{comment}"
# 証跡の行の見出し
ANSWER_LINE = "回答:"
COMMIT_LINE = "承認したコミット:"
MATERIAL_LINE = "提示した資料:"
ANSWERED_LINE = "回答した資料:"
# 回答のコマンドが問うた時点の有効な最新の回答（コメントの ID か `none`）。無い回答は投稿の順で直前の回答を前の回答とみなす
AFTER_LINE = "前の回答:"
# 回答した提示（提示のコメントの ID）
PRESENTATION_LINE = "回答した提示:"
_SHA256 = re.compile(r"^[0-9a-f]{64}$")

# 承認資料のマージ先と設定のバージョン（マージ先の設定の blob の oid）の行の見出し
BASE_LINE = "マージ先:"
CONFIG_LINE = "設定のバージョン:"
# 提示が固定するほかの行（本番へ反映されるか・マージする主体・リポジトリ・PR 番号）
PRODUCTION_LINE = "本番へ反映される:"
MERGER_LINE = "マージする主体:"
REPO_LINE = "リポジトリ:"
NUMBER_LINE = "PR:"
_YES, _NO = "はい", "いいえ"
# 後処理の完了の記録の行（PR・マージした HEAD は `NUMBER_LINE`・`COMMIT_LINE` を使う）
APPROVAL_ID_LINE = "承認の SSOT:"
RUN_ID_LINE = "実行:"
RUN_URL_LINE = "実行の URL:"
_SHA = re.compile(r"\b([0-9a-f]{40})\b")
# 取り消された CD の実行を取り消した主体（`cancel_cause_of`）: 人・運用上の原因（時間の上限・ランナーの停止）・決まらない（人と同じに扱う）。
# `release-steps dispatch-merge` と耐久ワークフローの承認の後のマージ（#5119）が同じ判定を使う
HUMAN, OPERATIONAL, UNKNOWN = "human", "operational", "unknown"
_HUMAN_NOTE = re.compile(r"^The run was canceled by @[^ ]+\.$")
_OPERATIONAL_NOTES = ("has exceeded the maximum execution time of", "The runner has received a shutdown signal")


class Fixed(NamedTuple):
    """提示が固定した 4 行（マージ先・本番へ反映されるか・設定のバージョン・マージする主体）。MVV 判定のSSOTは `production` を使わない。"""

    base: str
    production: bool
    config: str
    merger: str


# `fixed_mismatch` が返す、違う行の名前（`Fixed` の項目の順）
_FIXED_LINES = (BASE_LINE, PRODUCTION_LINE, CONFIG_LINE, MERGER_LINE)


def fixed_mismatch(fixed: Fixed, now: Fixed) -> list[str]:
    """`fixed` と `now` で違う行の見出し（`workflow` と `workflow_dispatch` も別の値として比べる）。同じなら空。"""
    return [name for name, a, b in zip(_FIXED_LINES, fixed, now, strict=True) if a != b]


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
    # 回答した提示のコメントの ID（行が無い古い形は None）と、MVV 判定が判定したマージ先・設定のバージョン・主体（無ければ None）
    presentation: Optional[int] = None
    judged: Optional[Fixed] = None


class Presentation(NamedTuple):
    """読んだ提示 1 件（`order` はコメントの並び、`head` は提示したコミット、`material` は資料の SHA-256。形が違えば None）。
    `hashed` は行 `提示した資料:` を持つか（持たないのは旧いバージョンの提示だけ）。`fixed`・`repo`・`number` は提示が固定した
    4 行・リポジトリ・PR 番号（4 行が無い古い形は None）。"""

    order: int
    head: str
    material: Optional[str]
    hashed: bool
    comment_id: int = 0
    author_id: int = 0
    edited: bool = False
    fixed: Optional[Fixed] = None
    repo: Optional[str] = None
    number: Optional[int] = None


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


def material_wrong(material: str, head: str, base: str, config: Optional[str]) -> list[str]:
    """承認資料の対象のコミット・マージ先・設定のバージョンの行のうち、今の値と違うものの説明。同じなら空。行が無い資料も違うとみなす
    （設計 PR の承認資料は 2 行を持たない）。"""
    fixed = material_fixed(material)
    got = (fixed.head, fixed.base, fixed.config) if fixed is not None else (None, None, None)
    names = (HEAD_LINE, BASE_LINE, CONFIG_LINE)
    return [f"{name} {g or '（行が無い）'}（今は {n}）" for name, g, n in zip(names, got, (head, base, config), strict=True) if g != n]


def material_fixed(material: str) -> Optional[MaterialFixed]:
    """承認資料の 3 行を読む。対象のコミットの行が無い・先頭が 40 桁の SHA でなければ None。

    SHA の後ろの注記（`（版上げの PR の HEAD）` など）は読まない。マージ先と設定のバージョンの行が無ければ、その値を None に
    する（設計 PR の承認資料は 2 行を持たない）。"""
    got = line_value(material, HEAD_LINE)
    found = _SHA.match(got.lstrip("`")) if got is not None else None
    if found is None:
        return None
    return MaterialFixed(found.group(1), line_value(material, BASE_LINE), line_value(material, CONFIG_LINE))


class Answering(NamedTuple):
    """利用者の回答が結び付く提示のコメントの ID と、問うた時点の有効な最新の回答のコメントの ID（0 は `none`）。"""

    presentation: int
    after: int


def render_trail(
    answer: str,
    sha: str,
    by: str,
    material_sha256: Optional[str] = None,
    answering: Optional[Answering] = None,
    judged: Optional[Fixed] = None,
) -> str:
    """証跡のコメントの本文。担い手が利用者のときだけ、回答した資料の SHA-256 の行を足す（#4446）。

    利用者の回答は「回答した提示:」と「前の回答:」（`answering`）を、MVV 判定の回答は判定した
    マージ先・設定のバージョン・マージする主体（`judged`）の 3 行を持つ（#4795）。"""
    if answer not in ANSWERS:
        raise ValueError(f"回答は {', '.join(ANSWERS)} のどれか（渡された値: {answer!r}）")
    if not _SHA.fullmatch(sha):
        raise ValueError(f"承認したコミットは 40 桁の SHA（渡された値: {sha!r}）")
    lines = [f"{ANSWERED_LINE} `{material_sha256}`"] if by == USER_BY and material_sha256 else []
    if answering is not None:
        lines += [f"{PRESENTATION_LINE} {int(answering.presentation)}", f"{AFTER_LINE} {int(answering.after) or 'none'}"]
    if judged is not None:
        lines += [f"{BASE_LINE} `{judged.base}`", f"{CONFIG_LINE} `{judged.config}`", f"{MERGER_LINE} {judged.merger}"]
    tail = "".join(f"{line}\n" for line in lines)
    return f"{TRAIL_MARK}\n## リリースの承認\n\n{ANSWER_LINE} {answer}\n{COMMIT_LINE} `{sha}`\n{BY_LINE} {by}\n{tail}"


def render_request(material: str, head: str, material_sha256: str, fixed: Optional[Fixed] = None, repo: str = "", number: int = 0) -> str:
    """承認資料の提示のコメントの本文（証跡に数えない）。提示したコミットと資料の SHA-256 の行を持つ（#4446）。

    `fixed` を渡すと、資料の前の見出しの部分に 4 行とリポジトリ・PR 番号を書く（#4795）。資料も「マージ先:」などの行を持つので、
    読む側（`parse_request`）は資料の前の見出しの部分だけを読む。"""
    head_lines = [f"{HEAD_LINE} `{head}`", f"{MATERIAL_LINE} `{material_sha256}`"]
    if fixed is not None:
        head_lines += [
            f"{BASE_LINE} `{fixed.base}`",
            f"{PRODUCTION_LINE} {_YES if fixed.production else _NO}",
            f"{CONFIG_LINE} `{fixed.config}`",
            f"{MERGER_LINE} {fixed.merger}",
            f"{REPO_LINE} `{repo}`",
            f"{NUMBER_LINE} {int(number)}",
        ]
    return REQUEST_MARK + "\n" + "\n".join(head_lines) + f"\n\n{material.rstrip()}\n"


def _sha256_of(body: str, label: str) -> Optional[str]:
    got = line_value(body, label)
    return got if got is not None and _SHA256.fullmatch(got) else None


def _after_presentation(body: str) -> Optional[int]:
    """「前の回答:」の値。`none`（前の回答が無い）は 0、行が無い・形が違えば None。"""
    got = line_value(body, AFTER_LINE)
    if got == "none":
        return 0
    return int(got) if got is not None and got.isdigit() else None


def _int_of(body: str, label: str) -> Optional[int]:
    got = line_value(body, label)
    return int(got) if got is not None and got.isdigit() else None


def _judged_of(body: str) -> Optional[Fixed]:
    """MVV 判定のSSOTの 3 行。1 行でも無ければ None。"""
    base, config, merger = line_value(body, BASE_LINE), line_value(body, CONFIG_LINE), line_value(body, MERGER_LINE)
    return Fixed(base, False, config, merger) if base and config and merger else None


def parse(order: int, author: str, body: str) -> Optional[Trail]:
    """コメント 1 件を証跡として読む。証跡でない・形が違えば None（提示のコメントも None）。"""
    if TRAIL_MARK not in body or REQUEST_MARK in body:
        return None
    answer, commit = line_value(body, ANSWER_LINE), line_value(body, COMMIT_LINE)
    if answer not in ANSWERS or commit is None or not _SHA.fullmatch(commit):
        return None
    by = line_value(body, BY_LINE)
    return Trail(
        order, author, answer, commit, by, _sha256_of(body, ANSWERED_LINE), after=_after_presentation(body),
        presentation=_int_of(body, PRESENTATION_LINE), judged=_judged_of(body) if by != USER_BY else None,
    )  # fmt: skip


def _fixed_of(header: str) -> Optional[Fixed]:
    """提示の見出しの部分の 4 行。1 行でも無い・形が違えば None（古い形の提示）。"""
    base, production = line_value(header, BASE_LINE), line_value(header, PRODUCTION_LINE)
    config, merger = line_value(header, CONFIG_LINE), line_value(header, MERGER_LINE)
    if not base or production not in (_YES, _NO) or not config or not merger:
        return None
    return Fixed(base, production == _YES, config, merger)


def parse_request(order: int, author: str, body: str) -> Optional[Presentation]:
    """コメント 1 件を提示として読む（提示したコミットと資料の SHA-256、固定した 4 行・リポジトリ・PR 番号）。
    提示でない・形が違えば None。固定した行は資料の前の見出しの部分だけから読む（資料も同じ見出しの行を持つ）。"""
    if REQUEST_MARK not in body:
        return None
    header = body.split("\n\n", 1)[0]
    fixed = material_fixed(header)
    if fixed is None:
        return None
    return Presentation(
        order, fixed.head, _sha256_of(header, MATERIAL_LINE), line_value(header, MATERIAL_LINE) is not None,
        fixed=_fixed_of(header), repo=line_value(header, REPO_LINE), number=_int_of(header, NUMBER_LINE),
    )  # fmt: skip


def trail_of(c: Authored, order: int) -> Optional[Trail]:
    """コメント `c` を証跡として読み、コメントの ID・書き手の ID・編集の有無を持たせる。"""
    got = parse(order, c.author, c.body)
    return got._replace(comment_id=c.comment_id, author_id=c.author_id, edited=c.edited) if got is not None else None


def request_in(c: Authored, order: int) -> Optional[Presentation]:
    """コメント `c` を提示として読み、コメントの ID・書き手の ID・編集の有無を持たせる。"""
    got = parse_request(order, c.author, c.body)
    return got._replace(comment_id=c.comment_id, author_id=c.author_id, edited=c.edited) if got is not None else None


def presented_material(body: str) -> str:
    """提示のコメントの本文 `body` から、見出しの部分の後の承認資料（`render_request` が書いた資料）。"""
    return body.split("\n\n", 1)[1] if "\n\n" in body else ""


def legacy_presentation_of(answer: Trail, presented: Sequence[Presentation]) -> Optional[Presentation]:
    """「回答した提示:」の行が無い古い形の利用者の回答 `answer` が結び付く提示（設計の「古い形の回答と提示の結び付け」）。

    回答のコメントより前に投稿された提示のうち投稿の順で最も新しい提示で、HEAD と資料の SHA-256 が回答と同じものだけ。
    満たさなければ None（どの提示にも結び付けず、承認にも却下にも数えない）。提示より前に投稿された回答は結び付けない。"""
    if answer.presentation is not None or answer.by != USER_BY or answer.material is None:
        return None
    before = [p for p in presented if p.order < answer.order]
    if not before:
        return None
    nearest = max(before, key=lambda p: p.order)
    return nearest if nearest.head == answer.sha and nearest.material == answer.material else None


class LinkedPull(NamedTuple):
    """マージ先の設定のファイルを最後に変えたコミットに結び付いた PR（`associatedPullRequests`）。"""

    base: str
    merged: bool
    merged_at: str


class Timeline(NamedTuple):
    """古い形の記録のときだけ読む、PR のタイムライン（コメントの投稿とマージ先の変更の順）と設定の履歴。

    `items` は (種類, コメントの ID, 時刻) の古い順の並び（種類は `comment` か `base`。`base` のコメントの ID は 0）。
    `config_pulls` は、マージ先のブランチで `.ndf/project.json` を最後に変えたコミットに結び付いた PR（読めなければ空）。"""

    items: tuple[tuple[str, int, str], ...]
    config_pulls: tuple[LinkedPull, ...]


def _nodes(node: object, *path: str) -> list:
    for key in path:
        node = node.get(key) if isinstance(node, dict) else None
    return [n for n in node if isinstance(n, dict)] if isinstance(node, list) else []


def timeline_of(repository: object) -> Optional[Timeline]:
    """タイムラインの照会の `repository` の値を読む。PR のタイムラインが無ければ None（読めない）。"""
    pull = repository.get("pullRequest") if isinstance(repository, dict) else None
    if not isinstance(pull, dict) or not isinstance(pull.get("timelineItems"), dict):
        return None
    items: list[tuple[str, int, str]] = []
    for n in _nodes(pull, "timelineItems", "nodes"):
        if n.get("__typename") == "BaseRefChangedEvent":
            items.append(("base", 0, text_of(n.get("createdAt"))))
        elif n.get("__typename") == "IssueComment" and isinstance(n.get("databaseId"), int):
            items.append(("comment", n["databaseId"], text_of(n.get("createdAt"))))
    history = _nodes(repository, "ref", "target", "history", "nodes")
    linked = _nodes(history[0], "associatedPullRequests", "nodes") if history else []
    pulls = tuple(LinkedPull(text_of(p.get("baseRefName")), p.get("merged") is True, text_of(p.get("mergedAt"))) for p in linked)
    return Timeline(tuple(items), pulls)


def legacy_settled(timeline: Timeline, comment_id: int, base: str) -> bool:
    """古い形の提示 `comment_id` の後に、PR のマージ先も、マージ先 `base` の設定のファイルも変わっていないと証明できるか。

    マージ先は、タイムラインで提示の投稿より後にマージ先の変更（`BaseRefChangedEvent`）が無いことで確かめる（条件 4）。
    設定は、そのファイルを最後に変えたコミットに結び付いた PR のうち、`base` 宛てでマージ済みの PR の `mergedAt` が提示の
    投稿時刻より前のときだけ変わっていないとする。コミットの日付と別のブランチ宛ての PR の `mergedAt` は、マージ先へ入った
    時刻を表さないので使わない。提示がタイムラインに無い・当たる PR が無ければ偽（証明できない）。"""
    at = next((i for i, item in enumerate(timeline.items) if item[0] == "comment" and item[1] == comment_id), None)
    if at is None:
        return False
    if any(kind == "base" for kind, _, _ in timeline.items[at + 1 :]):
        return False
    posted = timeline.items[at][2]
    return bool(posted) and any(p.base == base and p.merged and "" < p.merged_at < posted for p in timeline.config_pulls)


K = TypeVar("K")
V = TypeVar("V")


def first_per_key(items: Sequence[V], key: Callable[[V], K], order: Callable[[V], int]) -> list[V]:
    """`key` の値ごとに `order`（コメントの ID）が最も小さい 1 件だけを有効とし、`order` の順に返す（#4795）。

    同じ承認と順番の組の起動の要求・キューへの追加を、2 つのセッションが同時に記録しても、送るのは 1 回にする規則である。
    `dispatch-merge` の起動の要求とキューへの追加の記録が、マーカーを分けて同じ規則を使う。"""
    first: dict[K, V] = {}
    for item in sorted(items, key=order):
        first.setdefault(key(item), item)
    return sorted(first.values(), key=order)


def latest_presentation(presented: Sequence[Presentation], head: str) -> Optional[Presentation]:
    """今の HEAD `head` への最新の提示。無ければ None。"""
    on_head = [p for p in presented if p.head == head]
    return max(on_head, key=lambda p: p.order) if on_head else None


def _answers_in(t: Trail, presentation: Presentation) -> bool:
    """回答 `t` が提示 `presentation` への回答か。「回答した提示:」を持つ回答はその ID で、持たない古い形の利用者の回答は同じ資料の
    SHA-256 で結び付ける。MVV 判定の回答は、提示より後の同じ HEAD への回答を、その提示への回答とみなす（問うた後の別の回答）。"""
    if t.sha != presentation.head or t.order <= presentation.order:
        return False
    if t.presentation is not None:
        return t.by == USER_BY and t.presentation == presentation.comment_id
    if t.by == MVV_BY:
        return True
    return t.by == USER_BY and t.material is not None and t.material == presentation.material


def answers_to(answers: Sequence[Trail], presentation: Presentation) -> list[Trail]:
    """提示 `presentation` への回答（`_answers_in`）を投稿の順に。"""
    return sorted((t for t in answers if _answers_in(t, presentation)), key=lambda t: t.order)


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


class DoneRecord(NamedTuple):
    """読んだ後処理の完了の記録 1 件（`comment_id` は記録のコメントの ID、`run_id`・`run_url` は記録を書いた実行）。"""

    comment_id: int
    number: int
    head: str
    approval: int
    run_id: int
    run_url: str


def render_merge_done(number: int, head: str, approval: int, run_id: int, run_url: str) -> str:
    """後処理の完了の記録の本文（PR の番号・マージした HEAD・承認の SSOT のコメントの ID・書いた実行の ID と URL）。"""
    if not _SHA.fullmatch(head):
        raise ValueError(f"マージした HEAD は 40 桁の SHA（渡された値: {head!r}）")
    return (
        f"{DONE_MARK}\n## リリースの後処理を終えた\n\n{NUMBER_LINE} {int(number)}\n{COMMIT_LINE} `{head}`\n"
        f"{APPROVAL_ID_LINE} {int(approval)}\n{RUN_ID_LINE} {int(run_id)}\n{RUN_URL_LINE} {run_url}\n"
    )


def merge_done_candidates(comments: Sequence[Authored], number: int, head: str, approval: int) -> list[DoneRecord]:
    """PR `number`・マージした HEAD `head`・承認 `approval` が同じで、編集されていない後処理の完了の記録（設計の (a)〜(c)）。

    書いた実行との結び付き（(d)。成果物の名前）は呼び手が実行の情報で確かめる。"""
    out = []
    for c in comments:
        if DONE_MARK not in c.body or c.edited:
            continue
        got = (
            _int_of(c.body, NUMBER_LINE),
            line_value(c.body, COMMIT_LINE),
            _int_of(c.body, APPROVAL_ID_LINE),
            _int_of(c.body, RUN_ID_LINE),
        )
        if got[:3] == (number, head, approval) and got[3] is not None:
            url = line_value(c.body, RUN_URL_LINE)
            out.append(DoneRecord(c.comment_id, number, head, approval, got[3], url if url is not None else ""))
    return out


# `release-steps dispatch-merge` の記録（#4795 の「起動の要求の記録」）: 起動の意図（要求を送る直前）・応答（応答を受けた後）・
# 上限の後の再開（`--reopen`）。どれも token と同じアカウントが書き、編集されていないものだけを数える
DISPATCH_MARK = f"<!-- {_NS}:merge-dispatch -->"
DISPATCH_RESULT_MARK = f"<!-- {_NS}:merge-dispatch-result -->"
DISPATCH_REOPEN_MARK = f"<!-- {_NS}:merge-dispatch-reopen -->"
SLOT_LINE, REOPEN_LINE, TURN_LINE = "スロット:", "再開:", "順番:"
INTENT_LINE, STATUS_LINE = "起動の意図:", "状態コード:"
# スロット（PR を本番へ入れるための起動と、本番へ入った後の後処理の起動）と、再開の前のセグメントの値
SLOT_MERGE, SLOT_POST, NO_REOPEN = "merge", "post", "なし"


class DispatchIntent(NamedTuple):
    """起動の意図の記録。`reopen` は書いた時点で有効な再開の記録の ID（再開の前は None）、`turn` は「順番:」（無ければ None）。"""

    comment_id: int
    approval: int
    slot: str
    reopen: Optional[int]
    turn: Optional[int]
    created_at: str
    url: str


class DispatchResult(NamedTuple):
    """起動の応答の記録。`status` は応答の状態コード、`run_id`・`run_url` は `200` の応答の実行（無ければ None・空）。"""

    comment_id: int
    intent: int
    status: int
    run_id: Optional[int]
    run_url: str


class DispatchReopen(NamedTuple):
    comment_id: int
    approval: int
    turn: Optional[int]
    created_at: str
    url: str


class DispatchRecords(NamedTuple):
    intents: tuple[DispatchIntent, ...] = ()
    results: tuple[DispatchResult, ...] = ()
    reopens: tuple[DispatchReopen, ...] = ()


def render_dispatch(approval: int, slot: str, reopen: Optional[int], turn: int) -> str:
    where = str(int(reopen)) if reopen is not None else NO_REOPEN
    return (
        f"{DISPATCH_MARK}\n## マージの workflow の起動の意図\n\n{APPROVAL_ID_LINE} {int(approval)}\n{SLOT_LINE} {slot}\n"
        f"{REOPEN_LINE} {where}\n{TURN_LINE} {int(turn)}\n"
    )


def render_dispatch_result(intent: int, status: int, run_id: Optional[int], run_url: str) -> str:
    run = f"{RUN_ID_LINE} {int(run_id)}\n{RUN_URL_LINE} {run_url}\n" if run_id is not None else ""
    return f"{DISPATCH_RESULT_MARK}\n## マージの workflow の起動の応答\n\n{INTENT_LINE} {int(intent)}\n{STATUS_LINE} {int(status)}\n{run}"


def render_dispatch_reopen(approval: int, turn: int) -> str:
    return f"{DISPATCH_REOPEN_MARK}\n## マージの workflow の起動の再開\n\n{APPROVAL_ID_LINE} {int(approval)}\n{TURN_LINE} {int(turn)}\n"


def _dispatch_of(c: Authored, out: dict[str, list]) -> None:
    """コメント 1 件を `dispatch-merge` の記録として `out` へ足す（形の違う記録は数えない）。「スロット:」の無い意図は `merge`、
    「再開:」の無い意図は再開の前のセグメントに数える。"""
    body, approval = c.body, _int_of(c.body, APPROVAL_ID_LINE)
    if DISPATCH_MARK in body and approval is not None:
        slot = line_value(body, SLOT_LINE)
        where = line_value(body, REOPEN_LINE)
        reopen = int(where) if where is not None and where.isdigit() else None
        out["intents"].append(
            DispatchIntent(
                c.comment_id,
                approval,
                SLOT_POST if slot == SLOT_POST else SLOT_MERGE,
                reopen,
                _int_of(body, TURN_LINE),
                c.created_at,
                c.url,
            )
        )
    elif DISPATCH_REOPEN_MARK in body and approval is not None:
        out["reopens"].append(DispatchReopen(c.comment_id, approval, _int_of(body, TURN_LINE), c.created_at, c.url))
    elif DISPATCH_RESULT_MARK in body:
        intent, status = _int_of(body, INTENT_LINE), _int_of(body, STATUS_LINE)
        if intent is not None and status is not None:
            url = line_value(body, RUN_URL_LINE)
            out["results"].append(DispatchResult(c.comment_id, intent, status, _int_of(body, RUN_ID_LINE), url if url is not None else ""))


def dispatch_records_of(comments: Sequence[Authored], writer: int) -> DispatchRecords:
    """コメントの一覧から、アカウント ID `writer` が書き、編集されていない `dispatch-merge` の記録を読む（`writer` が 0 なら何も数えない）。"""
    out: dict[str, list] = {"intents": [], "results": [], "reopens": []}
    for c in comments:
        if writer and c.author_id == writer and not c.edited:
            _dispatch_of(c, out)
    return DispatchRecords(tuple(out["intents"]), tuple(out["results"]), tuple(out["reopens"]))


def cancel_cause_of(annotations: Optional[Sequence[str]]) -> str:
    """取り消されたジョブの注記から取り消した主体を決める。人の形が 1 つでもあれば人、時間の上限かランナーの停止の形だけなら
    運用上の原因、読めない・無い・どの形にも合わなければ `unknown`（人が止めた場合と同じに扱う）。"""
    if not annotations:
        return UNKNOWN
    if any(_HUMAN_NOTE.match(a) for a in annotations):
        return HUMAN
    return OPERATIONAL if any(n in a for a in annotations for n in _OPERATIONAL_NOTES) else UNKNOWN


def cancel_cause(hub: GitHub, run_id: int, cancelled: str) -> str:
    """取り消された実行 `run_id` のジョブのうち、結論が `cancelled` のジョブの注記を読み、取り消した主体を決める（読めなければ `unknown`）。"""
    try:
        jobs = hub.run_jobs(run_id)
        notes = [n for j in jobs if j.get("conclusion") == cancelled for n in hub.check_annotations(int(j["id"]))]
    except (GitHubError, KeyError, TypeError, ValueError):
        return cancel_cause_of(None)
    return cancel_cause_of(notes)
