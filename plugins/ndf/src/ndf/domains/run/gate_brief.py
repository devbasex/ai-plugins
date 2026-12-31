"""`ndf run` が組む承認の依頼（マージとリリース）に、依頼の 4 項目を付ける（#7577）。

見出しと順番は `ask.brief` が持つ。承認の行には見出しと中身の並びを `brief` として足し、今のフロントが読む項目では、`what` の先頭に
対象の題、`into` にすぐ起きることを書く。
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from ndf.domains.ask import brief
from ndf.domains.run import material

KEY = brief.BRIEF


def briefed(approval: Mapping[str, Any], target: Mapping[str, str], background: str, happens_next: str) -> dict[str, Any]:
    """承認の材料 `approval` に、対象・背景・すぐ起きることを付けた形。"""
    given = {brief.ASKS_FOR: "approval", brief.TARGET: target, brief.BACKGROUND: background, brief.HAPPENS_NEXT: happens_next}
    return {**approval, KEY: brief.rows(given), "what": f"『{target['title']}』: {approval['what']}", "into": happens_next}


def pull_target(url: str, title: str, head: str) -> dict[str, str]:
    """PR と先頭のコミットを対象にする形。`title` が空なら、読めなかったと書く。"""
    return {"kind": "github", "place": url, "title": title or f"PR #{url.rsplit('/', 1)[1]}{brief.NO_TITLE}", "version": head[:12]}


def merge_background(issue: str, behavior: Mapping[str, Any]) -> str:
    """マージの承認の背景: Issue の番号と題（`issue`）と、変更前の動作（承認の材料の `behavior_change`）。"""
    known = behavior["state"] == material.KNOWN
    before = f"変更前の動作: {behavior['before']}" if known else f"変更前の動作は読めなかった（{behavior['reason']}）"
    return f"{issue}の変更を入れる。{before}"


def release_briefed(approval: Mapping[str, Any]) -> dict[str, Any]:
    """`version` を出す承認の材料に、4 項目を付けた形。"""
    return briefed(approval, _release_target(approval), release_background(approval), approval["into"])


def with_impact(approval: Mapping[str, Any]) -> dict[str, Any]:
    """利用者への影響（`user_impact`）を後から足したリリースの承認の材料の、背景を書き直した形。4 項目の無い前の形の記録は変えない。"""
    if KEY not in approval:
        return dict(approval)
    return {**release_briefed(approval), "what": approval["what"]}


def _release_target(approval: Mapping[str, Any]) -> dict[str, str]:
    """版上げの PR か、PR を作らない形ではタグを作るコミットと、バージョン。"""
    place = approval["commit"] if "commit" in approval else approval["pr"]
    return {"kind": "github", "place": place, "title": f"バージョン {approval['version']}", "version": str(approval["head"])[:12]}


def release_background(approval: Mapping[str, Any]) -> str:
    """リリースの背景: 前のバージョンの後に入った PR の数と、利用者への影響。"""
    pulls = [p for p in approval["pulls"] if "/pull/" in p]
    impact = approval["user_impact"] if "user_impact" in approval else material.unavailable_item(material.NOT_TOLD)
    return f"前のバージョンの後に入った PR {len(pulls)} 件を利用者へ出す。{impact_text(impact)}"


def impact_text(impact: Mapping[str, Any]) -> str:
    """利用者への影響（`approval-material.schema.json` の `user_impact`）の文。"""
    if impact["state"] != material.KNOWN:
        return f"利用者への影響は読めなかった（{impact['reason']}）"
    parts = (("新機能", impact["features"]), ("修正", impact["fixes"]), ("互換性", [impact["compatibility"]]))
    return "利用者への影響: " + "。".join(f"{name}: {'・'.join(items) or '無し'}" for name, items in parts)
