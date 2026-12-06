"""ジョブの結論ごとに注記を集める処理（`ci.cancelled_notes` と `release_ports._Real.made_by`）の今の振る舞いを固定する（I-005）。"""

from __future__ import annotations

import json
from typing import Any, Optional

import pytest

from ndf.adapters import ci
from ndf.adapters.github import GitHubError
from ndf.progress.plan import release_ports
from ndf.values import ASSEMBLED_NOTICE


class _Hub:
    """ジョブの並びと、ジョブごとの注記を返す。`fail` に挙げたステップで例外を投げる。"""

    def __init__(self, jobs: list[dict[str, Any]], notes: dict[int, list[str]], fail: Optional[tuple[str, Exception]] = None):
        self.jobs = jobs
        self.notes = notes
        self.fail = fail
        self.asked: list[tuple[str, int]] = []

    def run_jobs(self, run_id: int) -> list[dict[str, Any]]:
        self.asked.append(("jobs", run_id))
        if self.fail is not None and self.fail[0] == "jobs":
            raise self.fail[1]
        return self.jobs

    def check_annotations(self, check_run_id: int) -> list[str]:
        self.asked.append(("notes", check_run_id))
        if self.fail is not None and self.fail[0] == "notes":
            raise self.fail[1]
        return self.notes.get(check_run_id, [])


# --- cancelled_notes ---


def test_cancelled_notes_collects_notes_of_cancelled_jobs_in_job_order() -> None:
    hub = _Hub(
        [
            {"id": 3, "conclusion": ci.CANCELLED},
            {"id": 1, "conclusion": "success"},
            {"id": "7", "conclusion": ci.CANCELLED},
            {"id": 2},
        ],
        {3: ["a", "b"], 1: ["s"], 7: ["c"]},
    )
    assert ci.cancelled_notes(hub, 11) == ["a", "b", "c"]
    # 取り消し以外のジョブの注記は読まない。文字列の id は整数にして読む
    assert hub.asked == [("jobs", 11), ("notes", 3), ("notes", 7)]


def test_cancelled_notes_is_empty_when_no_job_was_cancelled() -> None:
    hub = _Hub([{"id": 1, "conclusion": "success"}], {1: ["s"]})
    assert ci.cancelled_notes(hub, 5) == []
    assert hub.asked == [("jobs", 5)]


@pytest.mark.parametrize(
    ("hub",),
    [
        (_Hub([], {}, ("jobs", GitHubError("down"))),),
        (_Hub([{"id": 1, "conclusion": ci.CANCELLED}], {}, ("notes", GitHubError("down"))),),
        (_Hub([{"conclusion": ci.CANCELLED}], {}),),  # KeyError
        (_Hub([{"id": None, "conclusion": ci.CANCELLED}], {}),),  # TypeError
        (_Hub([{"id": "x", "conclusion": ci.CANCELLED}], {}),),  # ValueError
    ],
)
def test_cancelled_notes_is_none_when_unreadable(hub: _Hub) -> None:
    assert ci.cancelled_notes(hub, 9) is None


def test_cancelled_notes_skips_a_malformed_job_that_was_not_cancelled() -> None:
    # 結論で先に絞るので、取り消し以外のジョブの id の形は問わない
    hub = _Hub([{"conclusion": "success"}, {"id": 4, "conclusion": ci.CANCELLED}], {4: ["n"]})
    assert ci.cancelled_notes(hub, 1) == ["n"]


def test_cancelled_notes_lets_other_errors_through() -> None:
    hub = _Hub([], {}, ("jobs", RuntimeError("boom")))
    with pytest.raises(RuntimeError):
        ci.cancelled_notes(hub, 1)


# --- made_by ---


def _real(hub: _Hub) -> Any:
    real = object.__new__(release_ports._Real)
    real.hub = hub
    return real


def _notice(**made: Any) -> str:
    return f"{ASSEMBLED_NOTICE} {json.dumps(made)}"


def test_made_by_reads_every_successful_job_in_job_order() -> None:
    first = {"pr": 1, "branch": "release/a", "head": "h1"}
    second = {"pr": 2, "branch": "release/b", "head": "h2"}
    hub = _Hub(
        [
            {"id": "4", "conclusion": "success"},
            {"id": 5, "conclusion": ci.CANCELLED},
            {"id": 6, "conclusion": "success"},
        ],
        {4: [_notice(**first), "plain"], 5: [_notice(pr=9, branch="x", head="y")], 6: [_notice(**second)]},
    )
    assert _real(hub).made_by(3) == [first, second]
    # 成功以外のジョブの注記は読まない。ジョブの注記はジョブをすべて絞ってから読む
    assert hub.asked == [("jobs", 3), ("notes", 4), ("notes", 6)]


def test_made_by_is_empty_without_successful_jobs() -> None:
    hub = _Hub([{"id": 1, "conclusion": ci.CANCELLED}], {1: [_notice(pr=1, branch="b", head="h")]})
    assert _real(hub).made_by(3) == []
    assert hub.asked == [("jobs", 3)]


@pytest.mark.parametrize("where", ["jobs", "notes"])
def test_made_by_turns_github_failures_into_port_errors(where: str) -> None:
    hub = _Hub([{"id": 1, "conclusion": "success"}], {}, (where, GitHubError("down")))
    with pytest.raises(release_ports.ra.PortError, match="CD の実行 8 の結果を読めない: down"):
        _real(hub).made_by(8)


def test_made_by_does_not_swallow_malformed_successful_jobs() -> None:
    # cancelled_notes と違い、成功したジョブの id が無ければ読めないことを None にせず、そのまま上げる
    with pytest.raises(KeyError):
        _real(_Hub([{"conclusion": "success"}], {})).made_by(1)
    with pytest.raises(ValueError):
        _real(_Hub([{"id": "x", "conclusion": "success"}], {})).made_by(1)
