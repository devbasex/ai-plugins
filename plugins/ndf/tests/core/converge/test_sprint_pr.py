"""`sprint_pr.pick_open_pr`: head のブランチとマージ先から、同じリポジトリの開いた PR を 1 本選ぶ（#4716）。"""

from __future__ import annotations

from typing import Any, Optional

import pytest
from merge_hub import MergeHub, pull

from ndf.adapters.github import GitHubError, Pull
from ndf.core.converge import sprint_pr

BRANCH = "sprint/x"


def hub_of(*pulls: Pull) -> MergeHub:
    return MergeHub(pulls_of={p.number: p for p in pulls})


def test_picks_the_open_pull_to_the_base_even_next_to_a_merged_one() -> None:
    hub = hub_of(pull(number=5, merged=True), pull(number=6, base="develop"), pull(number=7))
    assert sprint_pr.pick_open_pr(hub, BRANCH, "main") == 7  # type: ignore[arg-type]


def test_asks_github_once_for_one_open_pull_of_the_same_repository() -> None:
    asked: list[tuple[str, int, Optional[str], bool]] = []

    class Recording(MergeHub):
        def open_pulls_of_head(self, branch: str, enough: int, base: Optional[str] = None, forks: bool = False) -> list[Pull]:
            asked.append((branch, enough, base, forks))
            return [pull()]

    assert sprint_pr.pick_open_pr(Recording(), BRANCH, "main") == 7  # type: ignore[arg-type]
    assert asked == [(BRANCH, 1, "main", False)]


@pytest.mark.parametrize(
    "pulls",
    [
        pytest.param((), id="PR が無い"),
        pytest.param((pull(merged=True),), id="マージ済みだけ"),
        pytest.param((pull(base="develop"),), id="マージ先違いだけ"),
        pytest.param((pull()._replace(cross_repository=True),), id="フォークだけ"),
    ],
)
def test_does_not_pick_and_tells_to_open_a_pull(pulls: tuple[Pull, ...]) -> None:
    got = sprint_pr.pick_open_pr(hub_of(*pulls), BRANCH, "main")  # type: ignore[arg-type]
    assert isinstance(got, sprint_pr.Unpicked)
    assert got.detail == "o/r の sprint/x から main への開いている PR が無い"
    assert got.summary == f"{got.detail}。sprint/x から main への PR（Draft でよい）を作ってから、もう一度実行する"


@pytest.mark.parametrize(("message", "detail"), [("認証が切れた", "認証が切れた"), ("  ", "GitHub への照会が失敗した（説明が空）")])
def test_a_failed_query_does_not_tell_to_open_a_pull(message: str, detail: str) -> None:
    class Failing(MergeHub):
        def open_pulls_of_head(self, *args: Any, **kwargs: Any) -> list[Pull]:
            raise GitHubError(message)

    got = sprint_pr.pick_open_pr(Failing(), BRANCH, "main")  # type: ignore[arg-type]
    assert got == sprint_pr.Unpicked("o/r の sprint/x から main への PR を探す GitHub への照会に失敗した", detail)
