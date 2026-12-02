"""入れた後の確認（`ci_queue._after_check`）の振る舞いを固定する（I-001 の整理の前に足した）。

先行 PR の読み取り（`earlier_entries`）・記録の書き込み（`Publisher`）・自分の項目を外す操作（`dequeue_matched`）を偽物に差し替え、
読み取りの失敗と、設定を変えうる先行 PR が見つかったときの 2 つの経路で、既存の記録の確認・外す・止まるかの判定を確かめる。
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any, Optional

import pytest

from ndf import ci_queue
from ndf.adapters import github_merge
from ndf.adapters.github import GitHubError
from ndf.ci_queue_earlier import Earlier
from ndf.core import merge_approval

NUMBER, APPROVAL, ENTRY_AT, OTHER_PR = 7, 101, "2026-12-01T00:00:00Z", 8
ARGV = (ci_queue.TOOL, "merge", "--pr", "7")


class Fakes:
    """差し替えた外部の呼び出しの記録。"""

    def __init__(self, got: str, earlier: "Earlier | GitHubError", comment_fails: bool = False) -> None:
        self.got, self.earlier, self.comment_fails = got, earlier, comment_fails
        self.comments: list[str] = []
        self.dequeues: list[tuple[int, int, str, str]] = []
        self.earlier_calls: list[tuple[Any, Any]] = []


@pytest.fixture
def patch(monkeypatch: pytest.MonkeyPatch):
    def install(got: str, earlier: "Earlier | GitHubError", comment_fails: bool = False) -> Fakes:
        fakes = Fakes(got, earlier, comment_fails)

        def earlier_entries(_w: Any, mine: Optional[int], hint: Optional[int]) -> Earlier:
            fakes.earlier_calls.append((mine, hint))
            if isinstance(fakes.earlier, GitHubError):
                raise fakes.earlier
            return fakes.earlier

        class FakePublisher:
            def __init__(self, _hub: Any) -> None:
                pass

            def comment(self, number: int, body: str) -> Any:
                assert number == NUMBER
                if fakes.comment_fails:
                    raise GitHubError("書けない")
                fakes.comments.append(body)
                return SimpleNamespace(comment_id=900 + len(fakes.comments))

        def dequeue_matched(_hub: Any, number: int, approval: int, reason: str, entry_at: str) -> str:
            fakes.dequeues.append((number, approval, reason, entry_at))
            return fakes.got

        monkeypatch.setattr(ci_queue, "earlier_entries", earlier_entries)
        monkeypatch.setattr(ci_queue, "Publisher", FakePublisher)
        monkeypatch.setattr(ci_queue, "dequeue_matched", dequeue_matched)
        return fakes

    return install


def _waiting(argv: tuple[str, ...] = ARGV) -> ci_queue.Waiting:
    pull = SimpleNamespace(number=NUMBER, head_sha="a" * 40, base_ref="main")
    bound = SimpleNamespace(approval=APPROVAL)
    return ci_queue.Waiting(None, pull, bound, None, 60.0, None, None, argv)  # type: ignore[arg-type]


def _records(*reasons: str, approval: int = APPROVAL, entry_at: str = ENTRY_AT) -> merge_approval.QueueRecords:
    removals = tuple(merge_approval.QueueRemoval(500 + i, approval, entry_at, r) for i, r in enumerate(reasons))
    return merge_approval.QueueRecords(removals=removals)


def _check(records: Optional[merge_approval.QueueRecords] = None, argv: tuple[str, ...] = ARGV) -> ci_queue.AfterCheck:
    return ci_queue._after_check(_waiting(argv), ENTRY_AT, records if records is not None else merge_approval.QueueRecords())


def _removal_body(reason: str) -> str:
    return merge_approval.render_removal(APPROVAL, ENTRY_AT, reason)


BLOCKED = Earlier((OTHER_PR,), False)
READ_ERROR = GitHubError("先行 PR を読めない")


# --- 先行 PR を読めた: 設定を変えうる項目が無い ---


def test_no_blocking_and_complete_does_nothing(patch) -> None:
    fakes = patch(github_merge.REMOVED, Earlier((), False))
    assert _check() == ci_queue.AfterCheck()
    assert fakes.comments == [] and fakes.dequeues == []
    assert fakes.earlier_calls == [(NUMBER, None)]


# --- 先行 PR を読めた: 設定を変えうる項目がある（earlier-entry） ---


@pytest.mark.parametrize("earlier", [BLOCKED, Earlier((), True)], ids=["blocking", "incomplete"])
def test_blocking_removes_self_and_returns_removed(patch, earlier: Earlier) -> None:
    fakes = patch(github_merge.REMOVED, earlier)
    checked = _check()
    assert checked.stop is None
    assert checked.removed is not None
    why = f"入れた後に{ci_queue._blocker_text(earlier)}が設定を変えうると分かったので、"
    assert checked.removed == ci_queue.Removed(why, github_merge.REMOVED, ENTRY_AT)
    assert fakes.comments == [_removal_body(merge_approval.REMOVED_EARLIER)]
    assert fakes.dequeues == [(NUMBER, APPROVAL, merge_approval.REMOVED_EARLIER, ENTRY_AT)]


def test_blocking_reuses_existing_removal_record(patch) -> None:
    fakes = patch(github_merge.REMOVED, BLOCKED)
    checked = _check(_records(merge_approval.REMOVED_EARLIER))
    assert checked.removed is not None and checked.removed.got == github_merge.REMOVED
    assert fakes.comments == []  # 同じ承認・追加時刻・理由の記録があれば書かない
    assert fakes.dequeues == [(NUMBER, APPROVAL, merge_approval.REMOVED_EARLIER, ENTRY_AT)]


@pytest.mark.parametrize(
    "records",
    [
        _records(merge_approval.REMOVED_READ_FAILED),
        _records(merge_approval.REMOVED_EARLIER, approval=APPROVAL + 1),
        _records(merge_approval.REMOVED_EARLIER, entry_at="2026-11-30T00:00:00Z"),
    ],
    ids=["other-reason", "other-approval", "other-entry"],
)
def test_blocking_writes_record_when_existing_one_does_not_match(patch, records) -> None:
    fakes = patch(github_merge.REMOVED, BLOCKED)
    checked = _check(records)
    assert checked.removed is not None
    assert fakes.comments == [_removal_body(merge_approval.REMOVED_EARLIER)]


def test_blocking_removed_without_record_stops_with_next(patch) -> None:
    fakes = patch(github_merge.REMOVED, BLOCKED, comment_fails=True)
    checked = _check()
    assert checked.removed is None and checked.stop is not None
    stop = checked.stop
    assert stop["cause"]["kind"] == "transient"
    assert stop["outputs"] == {"dequeue": github_merge.REMOVED}
    assert stop["next"]["argv"][1:] == list(ARGV)
    assert "外した記録を書けなかったので入れ直していない" in stop["cause"]["detail"]
    assert fakes.dequeues == [(NUMBER, APPROVAL, merge_approval.REMOVED_EARLIER, ENTRY_AT)]  # 書けなくても外す


def test_blocking_removed_without_record_and_no_argv_has_no_next(patch) -> None:
    patch(github_merge.REMOVED, BLOCKED, comment_fails=True)
    checked = _check(argv=())
    assert checked.stop is not None and "next" not in checked.stop


@pytest.mark.parametrize(
    ("got", "text"),
    [(github_merge.ENTRY_CHANGED, "結び付けた項目と違った"), (github_merge.DEQUEUE_FAILED, "自分の項目を外せなかった")],
)
def test_blocking_stops_when_removal_cannot_proceed(patch, got: str, text: str) -> None:
    patch(got, BLOCKED)
    checked = _check()
    assert checked.removed is None and checked.stop is not None
    assert checked.stop["cause"]["kind"] == "transient"
    assert checked.stop["outputs"] == {"dequeue": got}
    assert "next" not in checked.stop
    assert text in checked.stop["cause"]["detail"]
    assert "設定を変えうると分かったので、" in checked.stop["cause"]["detail"]


@pytest.mark.parametrize("got", [github_merge.DEQUEUE_MERGED, github_merge.NOT_QUEUED])
def test_blocking_leaves_to_watch_when_not_removed(patch, got: str) -> None:
    patch(got, BLOCKED)
    assert _check() == ci_queue.AfterCheck()


@pytest.mark.parametrize("got", [github_merge.DEQUEUE_MERGED, github_merge.NOT_QUEUED])
def test_blocking_not_removed_ignores_record_failure(patch, got: str) -> None:
    patch(got, BLOCKED, comment_fails=True)
    assert _check() == ci_queue.AfterCheck()


# --- 先行 PR を読めなかった（read-failed） ---


def test_read_failure_removes_self_and_stops_transient(patch) -> None:
    fakes = patch(github_merge.REMOVED, READ_ERROR)
    checked = _check()
    assert checked.removed is None and checked.stop is not None
    stop = checked.stop
    assert stop["cause"]["kind"] == "transient"
    assert stop["outputs"] == {"dequeue": github_merge.REMOVED}
    assert "next" not in stop
    assert f"入れた後の先行 PR の確認を読めず（{READ_ERROR}）、" in stop["cause"]["detail"]
    assert "自分の項目をキューから外した（入れ直していない。打ち直せる）" in stop["cause"]["detail"]
    assert fakes.comments == [_removal_body(merge_approval.REMOVED_READ_FAILED)]
    assert fakes.dequeues == [(NUMBER, APPROVAL, merge_approval.REMOVED_READ_FAILED, ENTRY_AT)]


def test_read_failure_reuses_existing_removal_record(patch) -> None:
    fakes = patch(github_merge.REMOVED, READ_ERROR)
    checked = _check(_records(merge_approval.REMOVED_READ_FAILED))
    assert checked.stop is not None
    assert fakes.comments == []
    assert fakes.dequeues == [(NUMBER, APPROVAL, merge_approval.REMOVED_READ_FAILED, ENTRY_AT)]


def test_read_failure_existing_earlier_record_is_not_reused(patch) -> None:
    fakes = patch(github_merge.REMOVED, READ_ERROR)
    _check(_records(merge_approval.REMOVED_EARLIER))
    assert fakes.comments == [_removal_body(merge_approval.REMOVED_READ_FAILED)]


def test_read_failure_without_record_still_stops_the_same(patch) -> None:
    fakes = patch(github_merge.REMOVED, READ_ERROR, comment_fails=True)
    checked = _check()
    assert checked.stop is not None
    assert checked.stop["outputs"] == {"dequeue": github_merge.REMOVED}
    assert "自分の項目をキューから外した（入れ直していない。打ち直せる）" in checked.stop["cause"]["detail"]
    assert "next" not in checked.stop
    assert fakes.dequeues == [(NUMBER, APPROVAL, merge_approval.REMOVED_READ_FAILED, ENTRY_AT)]


@pytest.mark.parametrize(
    ("got", "text"),
    [(github_merge.ENTRY_CHANGED, "結び付けた項目と違った"), (github_merge.DEQUEUE_FAILED, "自分の項目を外せなかった")],
)
def test_read_failure_stops_when_removal_cannot_proceed(patch, got: str, text: str) -> None:
    patch(got, READ_ERROR)
    checked = _check()
    assert checked.stop is not None
    assert checked.stop["cause"]["kind"] == "transient"
    assert checked.stop["outputs"] == {"dequeue": got}
    assert text in checked.stop["cause"]["detail"]
    assert "入れた後の先行 PR の確認を読めず" in checked.stop["cause"]["detail"]


def test_read_failure_merged_before_removal_does_nothing(patch) -> None:
    patch(github_merge.DEQUEUE_MERGED, READ_ERROR)
    assert _check() == ci_queue.AfterCheck()


def test_read_failure_not_queued_stops_transient(patch) -> None:
    # 読み取りの失敗の経路では、既にキューに無かった（not_queued）も外した後と同じく止まる（earlier-entry の経路とは違う今の振る舞い）
    patch(github_merge.NOT_QUEUED, READ_ERROR)
    checked = _check()
    assert checked.stop is not None
    assert checked.stop["cause"]["kind"] == "transient"
    assert checked.stop["outputs"] == {"dequeue": github_merge.NOT_QUEUED}
    assert "自分の項目をキューから外した（入れ直していない。打ち直せる）" in checked.stop["cause"]["detail"]
