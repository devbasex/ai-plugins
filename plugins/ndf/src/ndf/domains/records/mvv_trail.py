"""MVV 判定の承認を確定するときに、担い手 `mvv` のマージの承認の証跡を書く（#4520 の決定 7）。"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any, NamedTuple, Optional

from ndf.adapters.git import GitError
from ndf.adapters.github import GitHub, GitHubError
from ndf.core import approval_words, merge_approval
from ndf.domains.records.mvv_checks import GATE_LABELS, MVV_KEY


class Withheld(NamedTuple):
    """MVV 判定の承認の証跡を書かなかった結果。`posted` は PR `number` に載っている承認の行を指す値。"""

    why: str
    number: int
    posted: frozenset[str]


class TrailRefused(Exception):
    """証跡を書けないので、承認ゲートを済ませない。"""


def _target(seen: Mapping[str, Any]) -> Optional[merge_approval.MergeTarget]:
    """判定が見た承認の対象。リポジトリ・PR・マージ先・head のどれかを欠けば None。"""
    repo, pr, base, head = (seen.get(k) for k in ("repo", "pr", "base", "head"))
    return merge_approval.MergeTarget(str(repo), int(pr), str(base), str(head)) if repo and pr and base and head else None


def ensure(hub: Callable[[], GitHub], answered: Mapping[str, Any]) -> Withheld | None:
    """`service:mvv` の承認の回答の証跡を、判定した対象の PR へ書く（同じ回答の証跡があれば書かない）。

    呼び手は、回答と共有する排他の中で、承認でない回答が無いことを確かめてから打つ。本文は判定の記録の見出し、判定の記録の
    コメントへのリンク、証跡の行である。承認の対象の無い判定は何も書かない。書けなければ `TrailRefused`。

    PR の証跡も読む。同じ対象を利用者が却下していれば何も書かず、人へ問う理由と PR に載っている承認を返す。それ以外は None。"""
    seen = answered["seen"] if isinstance(answered.get("seen"), Mapping) else {}
    target = _target(seen)
    if target is None:
        return None
    gate = answered["gate"]
    preface = f"{merge_approval.MVV_NOTE_HEADING}{GATE_LABELS[gate]}）\n\n判定の記録: {answered[MVV_KEY].get('note_url')}\n\n"
    # 質問の id と head を入れ、世代の違う証跡を重複とみなさない
    record = f"mvv:{gate}:{answered.get('gate_id')}:{target.head}"
    row = merge_approval.MergeRow(approval_words.APPROVED, merge_approval.MVV_BY, target, seen.get("production") is True, record)
    try:
        made = hub()
        merge_approval.write_merge_row(made, row, made.viewer(), preface=preface, yield_to_user=True)
    except merge_approval.UserRejected as exc:
        return Withheld(f"{exc}ので、MVV 判定で省かず人へ問う", target.number, exc.posted)
    except (merge_approval.TrailError, GitHubError, GitError) as exc:
        raise TrailRefused(f"MVV 判定の承認の証跡を書けないので、承認ゲートを済ませない: {exc}") from None
    return None
