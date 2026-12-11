"""誤りの `path` が `repository` の下の別名を指すかの判定（`_missed_aliases` と `points_only_at`）の振る舞い。"""

from __future__ import annotations

from typing import Any, Optional

import pytest

from ndf.adapters.github_limits import GitHubError
from ndf.adapters.github_pulls import _missed_aliases, points_only_at

Path = Optional[tuple[Any, ...]]


def _error(*paths: Path) -> GitHubError:
    exc = GitHubError("boom")
    exc.paths = paths
    return exc


# --- _missed_aliases ---


def test_missed_no_paths_is_empty() -> None:
    assert _missed_aliases(_error(), {"a0": None, "a1": None}, ["a0", "a1"]) == set()


def test_missed_pointed_alias_only() -> None:
    assert _missed_aliases(_error(("repository", "a1")), {"a0": None, "a1": 2}, ["a0", "a1"]) == {"a1"}


def test_missed_deeper_path_counts_its_alias() -> None:
    assert _missed_aliases(_error(("repository", "a0", "file", "object")), {"a0": 1, "a1": None}, ["a0", "a1"]) == {"a0"}


def test_missed_pointed_alias_outside_aliases_is_ignored() -> None:
    assert _missed_aliases(_error(("repository", "a9")), {"a0": None}, ["a0"]) == set()


@pytest.mark.parametrize("loose", [None, ("repository",), (), ("viewer", "a0"), ("other",)])
def test_missed_loose_path_counts_aliases_without_value(loose: Path) -> None:
    repo = {"a0": 1, "a1": None}
    assert _missed_aliases(_error(loose), repo, ["a0", "a1", "a2"]) == {"a1", "a2"}


def test_missed_loose_and_named_combine() -> None:
    repo = {"a0": 1, "a1": 2, "a2": None}
    assert _missed_aliases(_error(None, ("repository", "a0")), repo, ["a0", "a1", "a2"]) == {"a0", "a2"}


def test_missed_integer_second_element_does_not_match_string_alias() -> None:
    assert _missed_aliases(_error(("repository", 0)), {"a0": None}, ["a0"]) == set()


def test_missed_accepts_dict_as_aliases() -> None:
    assert _missed_aliases(_error(("repository", "a0")), {"a0": None}, {"a0": "x", "a1": "y"}) == {"a0"}


# --- points_only_at ---


def test_points_true_when_all_paths_point_at_aliases() -> None:
    assert points_only_at(_error(("repository", "a0"), ("repository", "a1", "file")), ["a0", "a1"]) is True


def test_points_false_without_paths() -> None:
    assert points_only_at(_error(), ["a0"]) is False


def test_points_false_with_empty_aliases() -> None:
    assert points_only_at(_error(("repository", "a0")), []) is False


@pytest.mark.parametrize("stray", [None, ("repository",), (), ("viewer", "a0"), ("repository", "a9"), ("repository", 0)])
def test_points_false_when_any_path_is_off(stray: Path) -> None:
    assert points_only_at(_error(("repository", "a0"), stray), ["a0"]) is False


def test_points_false_for_object_without_paths_attribute() -> None:
    assert points_only_at(object(), ["a0"]) is False


def test_points_accepts_one_shot_iterable() -> None:
    assert points_only_at(_error(("repository", "a1")), (a for a in ["a0", "a1"])) is True


def test_points_accepts_list_paths_on_plain_object() -> None:
    class _Exc:
        paths = [["repository", "a0"]]

    assert points_only_at(_Exc(), {"a0"}) is True
