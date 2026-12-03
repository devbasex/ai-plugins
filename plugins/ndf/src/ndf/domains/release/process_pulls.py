"""PR の head が NDF の工程の PR かの見分け（#5133 の決定 1・決定 3。純粋な関数）。

工程の PR は、承認の証跡を求める `ndf ci merge` の対象になる。工程の外の PR（人が作った `fix/…` など）は、本番へ自動で届くリポジトリでも
承認を省く。見分けは GitHub の head と設定の版（PR を開いてからマージ先が指した各コミットの `.ndf/project.json`）で行う。
"""

from __future__ import annotations

import json
from collections.abc import Callable, Sequence
from enum import Enum
from typing import Optional

from ndf.domains.release import names_decide
from ndf.progress import model

# 工程の head の接頭辞の種類（進行の表 `branch_prefixes` のキー）
_PREFIX_KINDS = ("sprint", "design")


class Kind(str, Enum):
    """見分けの 3 値。"""

    PROCESS = "process"
    OUTSIDE = "outside"
    UNDECIDED = "undecided"


def prefixes() -> tuple[str, ...]:
    """工程の PR の head の接頭辞。"""
    return tuple(model.branch_prefix(k) for k in _PREFIX_KINDS)


def section_of(text: Optional[str]) -> object:
    """設定の本文から `branch_strategy` のセクション。読めなければ None。"""
    if text is None:
        return None
    try:
        data = json.loads(text)
    except ValueError:
        return None
    return data.get("branch_strategy") if isinstance(data, dict) else None


def _fits(section: object, head: str) -> Optional[bool]:
    """1 つの版で head が決まりに合うか。読めない版は None。"""
    if not isinstance(section, dict):
        return None
    release, branches = section.get("release"), section.get("branches")
    if not isinstance(release, dict) or not isinstance(branches, dict):
        return None
    fmt = release.get("branch", names_decide.DEFAULT_BRANCH)
    if not isinstance(fmt, str):
        return None
    if names_decide.fits_branch_form(fmt, head):
        return True
    base, production = branches.get("base"), branches.get("production")
    return isinstance(base, str) and bool(base) and base != production and head == base


def classify(head: str, sections: Sequence[object]) -> Kind:
    """設定の版の並びのどれかで head が決まりに合うかの 3 値。"""
    if head.startswith(prefixes()):
        return Kind.PROCESS
    results = [_fits(s, head) for s in sections]
    if any(r is True for r in results):
        return Kind.PROCESS
    if not results or any(r is None for r in results):
        return Kind.UNDECIDED
    return Kind.OUTSIDE


def judge(head: str, now: Optional[str], history: Callable[[], Optional[list[Optional[str]]]]) -> Kind:
    """今の設定で見分け、工程の外になりそうなときだけ `history` を呼んで、PR を開いてからの版で見分け直す。"""
    current = section_of(now)
    first = classify(head, [current])
    if first is not Kind.OUTSIDE:
        return first
    texts = history()
    if texts is None:
        return Kind.UNDECIDED
    return classify(head, [current, *map(section_of, texts)])
