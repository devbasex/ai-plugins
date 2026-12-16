"""`GitHub.set_draft`: PR を下書きにする・外す。もうその状態なら mutation を送らない（#6300）。`GitHub.is_draft`: 今の状態を読む（#6361）。"""

from __future__ import annotations

from typing import Any

import pytest

from ndf.adapters import github


class _Hub:
    """REST の PR の読み取りと GraphQL の送信だけを持つ偽物（`GitHub` は凍結した dataclass なので継がない）。"""

    def __init__(self, draft: bool):
        self.repo, self.draft = "o/r", draft
        self.sent: list[tuple[str, dict[str, Any]]] = []

    def rest(self, method: str, path: str, *args: Any, **kwargs: Any) -> Any:
        assert (method, path) == ("GET", "/repos/o/r/pulls/70")
        return {"draft": self.draft, "node_id": "PR_70"}

    def graphql(self, query: str, variables: dict[str, Any], every_error: bool = False) -> dict[str, Any]:
        self.sent.append((query, variables))
        return {}


@pytest.mark.parametrize(
    ("now", "want", "sent"),
    [
        (False, True, [(github.DRAFT_MUTATION, {"id": "PR_70"})]),
        (True, False, [(github.READY_MUTATION, {"id": "PR_70"})]),
        (True, True, []),
        (False, False, []),
    ],
)
def test_下書きの状態を変えるときだけ_mutation_を送る(now: bool, want: bool, sent: list) -> None:
    hub = _Hub(now)
    github.GitHub.set_draft(hub, 70, want)  # type: ignore[arg-type]
    assert hub.sent == sent


@pytest.mark.parametrize("now", [True, False])
def test_PR_が下書きかを読む(now: bool) -> None:
    assert github.GitHub.is_draft(_Hub(now), 70) is now  # type: ignore[arg-type]
