"""`ndf supervisor` の外の口（`world.World`）のうち、運用の Issue の手順を読む口（#7175）。`World` が継ぐ。"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from ndf.domains.queue import operations
from ndf.domains.queue.scope import is_issue
from ndf.domains.run import operation


class OperationOps:
    """運用の Issue の読み取り。"""

    def operations(self: Any, main: str) -> list[dict[str, Any]]:
        """開いている運用の Issue の題と次の手順（`operations.brief`）。一覧は周の中で使い回す写し（`open_list`）。
        渡す仕組みがオフ（`operation.HANDS_OVER`）なら、無いとみなす。"""
        if not operation.HANDS_OVER:
            return []
        rows = [r for r in self._open_rows(main, self._issues(main)) if is_issue(r)]
        return [
            operations.brief(r["number"], r["title"], r["body"])
            for r in rows
            if operation.LABEL in {label["name"] for label in r["labels"]}
        ]

    def operations_among(self: Any, main: str, numbers: Sequence[int]) -> list[dict[str, Any]]:
        """Issue `numbers` のうち、開いている運用の Issue（`operations` と同じ形）。対象のチケットの抽出条件（#7178）の外の Issue も番号で読む。"""
        if not operation.HANDS_OVER:
            return []
        return [
            operations.brief(number, r["title"], r["body"])
            for number, r in self._issues(main).rows_of(numbers).items()
            if r["state"] == "open" and operation.LABEL in {label["name"] for label in r["labels"]}
        ]

    def operation(self: Any, main: str, number: int) -> dict[str, Any]:
        """開いている運用の Issue `number` の題と、今の本文の次の手順。本文は写しを使わずに読む。"""
        issues = self._issues(main)
        titles = {r["number"]: r["title"] for r in self._open_rows(main, issues)}
        return operations.brief(number, titles[number] if number in titles else None, issues.body(number))
