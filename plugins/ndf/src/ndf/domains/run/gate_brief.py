"""`ndf run` が組む承認の依頼（マージとリリース）に、依頼の 6 見出しの中身を付ける（#7577・#7795）。

見出しと順番は `ask.brief` が持つ。承認の行には見出しと中身の並びを `brief` として足し、今のフロントが読む項目では、`what` の先頭に
対象の題を書く。`into`（すぐ起きること）は、承認の材料を組む側が書く。
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from typing import Any, NamedTuple, Optional

from ndf.domains.ask import brief
from ndf.domains.ask.summary import HEADLINE
from ndf.domains.release import notes_decide
from ndf.domains.run import material

KEY = brief.BRIEF
# リリースの承認の材料の、手での移行が必要な変更の箇条。必要な変更を含むバージョンだけが持つ（#8168）
MIGRATION = notes_decide.MIGRATION


class Landing(NamedTuple):
    """マージする変更: Issue の番号と題・決めたいことに書く PR の呼び名・入れる目的（本番へのマージなら空）。"""

    issue: str
    pull: str
    purpose: str


def _briefed(approval: Mapping[str, Any], target: Mapping[str, str], texts: brief.OwnTexts, headline: Optional[str]) -> dict[str, Any]:
    """承認の材料 `approval` に、依頼の 6 見出しの中身と、何を決めるかの 1 文 `headline`（None なら付けない）を付けた形。"""
    lead = {} if headline is None else {HEADLINE: headline}
    return {**approval, **lead, KEY: brief.own_rows("approval", target, texts), "what": f"『{target['title']}』: {approval['what']}"}


def release_headline(version: str) -> str:
    """バージョンを出すかの 1 文。"""
    return f"{version} を出すか"


def _outcomes(into: str, rejected: str) -> str:
    return f"承認する: {into.removeprefix('承認すると ')}\n却下する: {rejected}"


def pull_target(url: str, title: str, head: str) -> dict[str, str]:
    """PR と先頭のコミットを対象にする形。`title` が空なら、読めなかったと書く。"""
    return {"kind": "github", "place": url, "title": title or f"PR #{url.rsplit('/', 1)[1]}{brief.NO_TITLE}", "version": head[:12]}


def merge_briefed(
    approval: Mapping[str, Any], target: Mapping[str, str], landing: Landing, data: Mapping[str, Any], risks: Sequence[str]
) -> dict[str, Any]:
    """PR のマージの承認の材料に、6 見出しの中身を付けた形。動作と確かめた数は `ndf run` の記録 `data` から読む。`risks` は NDF が見つけた未検証の危険。"""
    behavior = material.behavior_change(data)
    known = behavior["state"] == material.KNOWN
    before = f"変更前の動作: {behavior['before']}" if known else f"変更前の動作は読めなかった（{behavior['reason']}）"
    after = f"マージすると、次の動作になる: {behavior['after']}" if known else f"マージした後の動作は読めなかった（{behavior['reason']}）"
    asked = [f"承認が要る理由: {approval['asked_by']}"] if "asked_by" in approval else []
    texts = brief.OwnTexts(
        premise=f"{landing.issue}の変更を{landing.purpose and f'、{landing.purpose}'}入れる話",
        problem=brief.sentences(before, "承認するまで、この変更は届かない"),
        to_decide=brief.sentences(f"{landing.pull} をマージするか", after),
        effects=_outcomes(approval["into"], "理由を渡し、実装の工程からやり直す"),
        facts="\n".join([*asked, *map(_count_text, _COUNTED, material.checked_items(data, risks)), f"PR: {target['place']}"]),
    )
    return _briefed(approval, target, texts, material.headline(data))


class _Counted(NamedTuple):
    """数だけを書く承認の材料の、呼び名と数え方。"""

    name: str
    count: Callable[[Sequence[Mapping[str, Any]]], str]


_COUNTED = (
    _Counted("受け入れ条件", lambda items: f"{len(items)} 件のうち {sum(bool(c['met']) for c in items)} 件を満たした"),
    _Counted("確かめていないこと", lambda items: f"{len(items)} 件"),
)


def _count_text(counted: _Counted, item: Mapping[str, Any]) -> str:
    """承認の材料の項目 `item`（値がある・無い・取れなかった）の数の文。取れなくても、NDF が見つけた分があれば数を添える。"""
    if item["state"] == material.NONE:
        return f"{counted.name}: {item['detail']}"
    found = counted.count(item["items"]) if "items" in item else ""
    if item["state"] == material.KNOWN:
        return f"{counted.name}: {found}"
    return f"{counted.name}は読めなかった（{item['reason']}）{found and f'。NDF が見つけたもの: {found}'}"


def return_briefed(approval: Mapping[str, Any], target: Mapping[str, str], production: str, base: str) -> dict[str, Any]:
    """本番ブランチ `production` を `base` へ戻す PR のマージの承認の材料に、6 見出しの中身を付けた形。"""
    texts = brief.OwnTexts(
        premise=f"バージョンを出した後に、{production} だけにある変更を {base} へ戻す話",
        problem=f"承認するまで、{production} だけにある変更が {base} に入らず、リリースの残りの工程が進まない",
        to_decide=f"{base} へ戻す PR をマージするか。マージすると、{approval['into']}",
        effects=_outcomes(approval["into"], "理由を渡す。マージせず、PR は開いたまま残る"),
        facts=f"PR: {target['place']}",
    )
    return _briefed(approval, target, texts, f"{production} の変更を戻すか")


def release_briefed(approval: Mapping[str, Any]) -> dict[str, Any]:
    """`version` を出す承認の材料に、6 見出しの中身を付けた形。"""
    pulls = [p for p in approval["pulls"] if "/pull/" in p]
    impact = impact_text(approval["user_impact"] if "user_impact" in approval else material.unavailable_item(material.NOT_TOLD))
    moved = f"{notes_decide.MIGRATION_NEEDED}:\n{approval[MIGRATION]}\n" if MIGRATION in approval else ""
    texts = brief.OwnTexts(
        premise=f"{moved}前のバージョンの後に入った PR {len(pulls)} 件をまとめて利用者へ出す話",
        problem="承認するまで、含む変更が利用者へ届かない",
        to_decide=f"バージョン {approval['version']} を出すか。出すと起きる{impact}",
        effects=_outcomes(approval["into"], "理由を渡す。このバージョンは出さず、含む変更は利用者へ届かないまま残る"),
        facts=f"{'含む PR: ' if pulls else ''}{'・'.join(pulls or approval['pulls'])}\n{impact}",
    )
    return _briefed(approval, _release_target(approval), texts, release_headline(approval["version"]))


def with_impact(approval: Mapping[str, Any]) -> dict[str, Any]:
    """利用者への影響（`user_impact`）を後から足したリリースの承認の材料の、見出しの中身を書き直した形。`brief` の無い前の形の記録は変えない。"""
    if KEY not in approval:
        return dict(approval)
    return {**release_briefed(approval), "what": approval["what"]}


def _release_target(approval: Mapping[str, Any]) -> dict[str, str]:
    """版上げの PR か、PR を作らない形ではタグを作るコミットと、バージョン。"""
    place = approval["commit"] if "commit" in approval else approval["pr"]
    return {"kind": "github", "place": place, "title": f"バージョン {approval['version']}", "version": str(approval["head"])[:12]}


def impact_text(impact: Mapping[str, Any]) -> str:
    """利用者への影響（`approval-material.schema.json` の `user_impact`）の文。"""
    if impact["state"] != material.KNOWN:
        return f"利用者への影響は読めなかった（{impact['reason']}）"
    parts = (("新機能", impact["features"]), ("修正", impact["fixes"]), ("互換性", [impact["compatibility"]]))
    return "利用者への影響: " + "。".join(f"{name}: {'・'.join(items) or '無し'}" for name, items in parts)
