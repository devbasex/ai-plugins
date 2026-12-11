"""PR の head が NDF の工程の PR かの見分け（#5133 の決定 1・決定 3。純粋な関数）。

工程の PR は、承認の証跡を求める `ndf ci merge` の対象になる。工程の外の PR（人が作った `fix/…` など）は、本番へ自動で届くリポジトリでも
承認を省く。見分けは GitHub の head と設定のバージョン（PR を開いてからマージ先が指した各コミットの `.ndf/project.json`）で行う。
"""

from __future__ import annotations

import json
from collections.abc import Callable, Sequence
from enum import Enum, auto
from typing import Optional

from ndf import identity
from ndf.core import tracker
from ndf.domains.release import names_decide
from ndf.progress import model

# 工程の head の接頭辞の種類（進行の表 `branch_prefixes` のキー）
_PREFIX_KINDS = ("sprint", "design")


class Kind(Enum):
    """見分けの 3 値。"""

    PROCESS = auto()
    OUTSIDE = auto()
    UNDECIDED = auto()


def prefixes() -> tuple[str, ...]:
    """工程の PR の head の接頭辞。"""
    return tuple(model.branch_prefix(k) for k in _PREFIX_KINDS)


def _parsed_config(text: Optional[str]) -> object:
    """設定の本文の全体。読めなければ None。"""
    if text is None:
        return None
    try:
        return json.loads(text)
    except ValueError:  # noqa: NDF401 ファイル: 壊れた `.ndf/project.json` は読めないバージョンとして扱う
        return None


def strategy_section(text: Optional[str]) -> object:
    """設定の本文から `branch_strategy` のセクション。読めなければ None。"""
    data = _parsed_config(text)
    return data.get(identity.BRANCH_STRATEGY_SECTION) if isinstance(data, dict) else None


def _fits_prefix(text: Optional[str], head: str) -> Optional[bool]:
    """1 つのバージョンが `redmine` で、head が `<branch_prefix><数字>-` で始まるか。本文か接頭辞を読めなければ None（#5418）。"""
    data = _parsed_config(text)
    return tracker.prefix_fits(data, head) if isinstance(data, dict) else None


def _fits_form(release: object, head: str) -> Optional[bool]:
    """リリースブランチの書式（`release.branch`）に head が合うか。書式を読めなければ None。"""
    if not isinstance(release, dict):
        return None
    fmt = release.get("branch", names_decide.DEFAULT_BRANCH)  # noqa: NDF502 利用者の入力: 書式が未設定なら既定の書式
    return names_decide.fits_branch_form(fmt, head) if isinstance(fmt, str) else None


def _fits_base(branches: object, head: str) -> Optional[bool]:
    """head がベースブランチ（`branches.base`。本番と別のもの）か。`branches` を読めなければ None。"""
    if not isinstance(branches, dict):
        return None
    base, production = branches.get("base"), branches.get("production")
    return isinstance(base, str) and bool(base) and base != production and head == base


def _fits_one(section: object, head: str) -> Optional[bool]:
    """1 つのバージョンで head が決まりに合うか。読める条件のどれかで合えば真（ほかの条件を読めなくても）。
    合う条件が無く、読めない条件があれば None（読めないバージョン）。"""
    if not isinstance(section, dict):
        return None
    found = (_fits_form(section.get("release"), head), _fits_base(section.get("branches"), head))
    if any(r is True for r in found):
        return True
    return None if any(r is None for r in found) else False


def classify(head: str, sections: Sequence[object]) -> Kind:
    """設定のバージョンの並びのどれかで head が決まりに合うかの 3 値。"""
    if head.startswith(prefixes()):
        return Kind.PROCESS
    results = [_fits_one(s, head) for s in sections]
    if any(r is True for r in results):
        return Kind.PROCESS
    if not results or any(r is None for r in results):
        return Kind.UNDECIDED
    return Kind.OUTSIDE


def classify_with_history(head: str, current: object, texts: Sequence[Optional[str]]) -> Kind:
    """今の設定のセクション `current` と、PR を開いてからの設定のバージョンの本文 `texts` で head を見分ける 3 値。

    各バージョンの `issues.redmine.branch_prefix` でも照らす（接頭辞を変える前に開いた PR も工程の PR とする）。接頭辞を読めない
    バージョンがあり、ほかのバージョンで工程の PR と決まらなければ `UNDECIDED`。"""
    kind = classify(head, [current, *map(strategy_section, texts)])
    if kind is Kind.PROCESS:
        return kind
    fits = [_fits_prefix(t, head) for t in texts]
    if any(f is True for f in fits):
        return Kind.PROCESS
    return Kind.UNDECIDED if any(f is None for f in fits) else kind


def classify_now(head: str, now: Optional[str]) -> Kind:
    """今の設定の本文 `now` だけで head を見分ける 3 値。`branch_strategy` の決まりに加え、`issues.redmine.branch_prefix` でも照らす
    （作業の全体のブランチを、履歴を読まずに `sprint/` と同じく工程の PR とする。#5418）。"""
    kind = classify(head, [strategy_section(now)])
    if kind is not Kind.PROCESS and _fits_prefix(now, head) is True:
        return Kind.PROCESS
    return kind


def judge(head: str, now: Optional[str], history: Callable[[], Optional[list[Optional[str]]]]) -> Kind:
    """今の設定で見分け（`classify_now`）、工程の PR と決まらないとき（`OUTSIDE` か、今の設定を読めない `UNDECIDED`）だけ `history` を呼んで、
    PR を開いてからのバージョンで見分け直す。今の設定を読めなくても、履歴の読めたバージョンで工程の名前に合えば工程の PR とする。"""
    current = strategy_section(now)
    first = classify_now(head, now)
    if first is Kind.PROCESS:
        return first
    texts = history()
    if texts is None:
        return Kind.UNDECIDED
    return classify_with_history(head, current, texts)
