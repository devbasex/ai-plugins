"""`ndf supervisor` の外の口（`world.World`）のうち、対になる Issue の組（`pair_scan`・`pair_settle`。#7229）を読み書きする口。`World` が継ぐ。"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, Sequence
from typing import Any, Optional

from ndf.domains.queue import base_span, ndf_bug
from ndf.domains.queue.scope import is_issue
from ndf.domains.queue.shape import PAIRS
from ndf.domains.run import skill_files, start_conditions

# 判断の指示のうち、対になる Issue の組の分
PROMPT = "workflow/queue/pairs.md"


def prompt_of(materials: Mapping[str, Any], say: Callable[[str], None]) -> str:
    """判断の指示に足す、組の分。材料に組が無ければ空。"""
    return "\n" + skill_files.load_prompt(PROMPT, say) if PAIRS in materials else ""


class PairOps:
    """組の材料の読み取りと、待たないことにした着手の条件の行へのチェック。"""

    def pair_sources(self: Any, main: str) -> list[dict[str, Any]]:
        """開いている Issue の番号・題・本文（周の中の同じ写しを使い、読み足さない）。"""
        return [{k: r[k] for k in ("number", "title", "body")} for r in self._open_rows(main, self._issues(main)) if is_issue(r)]

    def closed_issues(self: Any, main: str, numbers: Sequence[int]) -> dict[int, dict[str, Any]]:
        """Issue の題と閉じた時刻（開いていれば None）。Issue でない番号（PR など）は入らない。"""
        found = self._hub(main).nodes(numbers, "issue", "title closedAt")
        return {n: {"title": got["title"], "at": got["closedAt"]} for n, got in found.items() if got}

    def version_time(self: Any, main: str) -> Optional[str]:
        """最新のバージョンの時刻。バージョンのタグを持たないリポジトリなら None。"""
        return base_span.version_time(self._base(main))

    def publishable(self: Any, main: str, mains: Iterable[str], *texts: str) -> list[str]:
        """判断の AI が書いた文 `texts` から、`main` のリポジトリの Issue に書いてはいけない値を落とす（`ndf_bug.publishable`）。"""
        return ndf_bug.publishable(self._hub(main), mains, *texts)

    def tick_after(self: Any, main: str, number: int, texts: Sequence[str], note: str) -> None:
        """Issue `number` の `## 着手の条件` の `after:` の行 `texts` に、行頭のチェックと理由 `note` を付ける。"""
        issues = self._issues(main)
        before = body = issues.body(number)
        for text in texts:
            body = start_conditions.check_condition(body, text, note, (start_conditions.AFTER,)) or body
        if body != before:
            heading = start_conditions.HEADING
            issues.put_in_body(number, heading, f"{heading}\n\n{start_conditions.section_text(body, heading)}\n")
