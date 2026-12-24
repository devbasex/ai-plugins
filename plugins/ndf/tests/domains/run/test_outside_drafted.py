"""`Outside.drafted_by_run`・`Outside.mark_drafted`: `ndf run` が下書きにしたマーカーを、実行の記録でなく PR のラベルに置く（#6395）。"""

from __future__ import annotations

from typing import Any

import pytest
from ndf.domains.run import issues
from ndf.domains.run.outside import Outside


class _Hub:
    """PR（Issue の REST）のラベルの読み書きだけを持つ偽物。担当者はいない（GitHub は空でも `assignees` を返す）。"""

    repo = "o/r"

    def __init__(self, labels: list[str]) -> None:
        self.labels = labels
        self.sent: list[tuple[str, str]] = []

    def rest(self, method: str, path: str, *args: Any, **kwargs: Any) -> Any:
        self.sent.append((method, path))
        return {"labels": [{"name": n} for n in self.labels], "assignees": []}


def _outside(hub: _Hub) -> Outside:
    outside = Outside.__new__(Outside)
    outside._hub = lambda: hub  # type: ignore[method-assign]
    return outside


@pytest.mark.parametrize(("labels", "want"), [([issues.DRAFTED_LABEL], True), (["bug"], False), ([], False)])
def test_マーカーのラベルがある_PR_だけを_ndf_run_が下書きにしたと読む(labels: list[str], want: bool) -> None:
    assert _outside(_Hub(labels)).drafted_by_run(70) is want


def test_マーカーのラベルを_PR_に付け_外す() -> None:
    hub = _Hub([])
    _outside(hub).mark_drafted(70, True)
    _outside(hub).mark_drafted(70, False)
    assert hub.sent == [("POST", "/repos/o/r/issues/70/labels"), ("DELETE", "/repos/o/r/issues/70/labels/ndf%3A%20drafted")]
