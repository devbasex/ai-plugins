"""`github_pulls.read_aliased` の振る舞い（読めなかった名前の `Unread` と、`blocks_rest` で残りを送らないこと）。"""

from __future__ import annotations

from typing import Any, Optional

import pytest

from ndf.adapters.github_limits import GitHubError
from ndf.adapters.github_pulls import Unread, read_aliased

SELECTIONS = {"x": "sx", "y": "sy", "z": "sz", "w": "sw"}


def _error(status: int = 0, partial: Optional[dict[str, Any]] = None, paths: tuple[Optional[tuple[Any, ...]], ...] = ()) -> GitHubError:
    exc = GitHubError("boom", status)
    exc.partial = partial
    exc.paths = paths
    return exc


class _Reader:
    """呼ばれた順にクエリを記録し、`answers` の順に値を返すか例外を送出する。"""

    def __init__(self, *answers: Any) -> None:
        self.answers = list(answers)
        self.queries: list[str] = []

    def __call__(self, query: str) -> dict[str, Any]:
        self.queries.append(query)
        got = self.answers.pop(0)
        if isinstance(got, BaseException):
            raise got
        return got


def test_all_batches_read() -> None:
    read = _Reader({"a0": 1, "a1": 2}, {"a0": 3, "a1": 4})
    out, unread = read_aliased(read, SELECTIONS, [["x", "y"], ["z", "w"]], keep_going=True)
    assert out == {"x": 1, "y": 2, "z": 3, "w": 4}
    assert unread == []
    assert len(read.queries) == 2
    assert "a0: sx" in read.queries[0] and "a1: sy" in read.queries[0]
    assert "a0: sz" in read.queries[1] and "a1: sw" in read.queries[1]


def test_without_keep_going_raises_first_failure() -> None:
    exc = _error(status=502)
    read = _Reader(exc)
    with pytest.raises(GitHubError) as info:
        read_aliased(read, SELECTIONS, [["x", "y"], ["z", "w"]], keep_going=False)
    assert info.value is exc


def test_non_blocking_failure_reports_only_its_batch_and_continues() -> None:
    exc = _error(status=0)
    assert not exc.blocks_rest
    read = _Reader(exc, {"a0": 3, "a1": 4})
    out, unread = read_aliased(read, SELECTIONS, [["x", "y"], ["z", "w"]], keep_going=True)
    assert out == {"x": None, "y": None, "z": 3, "w": 4}
    assert unread == [Unread(("x", "y"), exc)]
    assert len(read.queries) == 2


def test_blocking_failure_collects_later_names_and_stops() -> None:
    exc = _error(status=502)
    assert exc.blocks_rest
    read = _Reader({"a0": 1}, exc)
    out, unread = read_aliased(read, SELECTIONS, [["x"], ["y"], ["z", "w"]], keep_going=True)
    assert out == {"x": 1, "y": None, "z": None, "w": None}
    assert unread == [Unread(("y", "z", "w"), exc)]
    assert len(read.queries) == 2


def test_blocking_failure_on_last_batch_has_no_later_names() -> None:
    exc = _error(status=401)
    read = _Reader({"a0": 1, "a1": 2}, exc)
    out, unread = read_aliased(read, SELECTIONS, [["x", "y"], ["z", "w"]], keep_going=True)
    assert out == {"x": 1, "y": 2, "z": None, "w": None}
    assert unread == [Unread(("z", "w"), exc)]


def test_blocking_failure_with_full_partial_reports_later_only() -> None:
    exc = _error(status=403, partial={"repository": {"a0": 1, "a1": 2}}, paths=(("repository", "a9"),))
    read = _Reader(exc)
    out, unread = read_aliased(read, SELECTIONS, [["x", "y"], ["z"], ["w"]], keep_going=True)
    assert out == {"x": 1, "y": 2, "z": None, "w": None}
    assert unread == [Unread(("z", "w"), exc)]
    assert len(read.queries) == 1


def test_blocking_failure_with_full_partial_on_last_batch_adds_nothing() -> None:
    exc = _error(status=502, partial={"repository": {"a0": 3, "a1": 4}}, paths=(("repository", "a9"),))
    read = _Reader({"a0": 1, "a1": 2}, exc)
    out, unread = read_aliased(read, SELECTIONS, [["x", "y"], ["z", "w"]], keep_going=True)
    assert out == {"x": 1, "y": 2, "z": 3, "w": 4}
    assert unread == []


def test_non_blocking_partial_keeps_read_aliases_and_reports_pointed_one() -> None:
    exc = _error(status=0, partial={"repository": {"a0": 1, "a1": None}}, paths=(("repository", "a1"),))
    read = _Reader(exc, {"a0": 3, "a1": 4})
    out, unread = read_aliased(read, SELECTIONS, [["x", "y"], ["z", "w"]], keep_going=True)
    assert out == {"x": 1, "y": None, "z": 3, "w": 4}
    assert unread == [Unread(("y",), exc)]


def test_non_blocking_failure_with_full_partial_adds_nothing_and_continues() -> None:
    exc = _error(status=0, partial={"repository": {"a0": 1, "a1": 2}}, paths=(("repository", "a9"),))
    read = _Reader(exc, {"a0": 3, "a1": 4})
    out, unread = read_aliased(read, SELECTIONS, [["x", "y"], ["z", "w"]], keep_going=True)
    assert out == {"x": 1, "y": 2, "z": 3, "w": 4}
    assert unread == []
    assert len(read.queries) == 2
