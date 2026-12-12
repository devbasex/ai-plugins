"""後へ回した指摘を論点ごとの Issue に寄せる起票（#5271 の 19）。GitHub は API の偽物、Redmine は状態を持つ偽物で、ロックと時刻は偽物の時計で進める。"""

from __future__ import annotations

import contextlib
import json
from collections.abc import Iterator
from datetime import timedelta
from pathlib import Path
from typing import Any

import fake_redmine
import pytest
from tickets_world import World

from ._repos import Repos

from ndf.adapters.github_pulls import PER_PAGE
from ndf.domains.crossreview import leftover, leftover_decide, store
from ndf.domains.crossreview.leftover_decide import Filed, Listed

from . import test_crossreview_leftover_issues as base
from .test_crossreview_report import _filing, _left_state, _report_of
from .test_crossreview_leftover_issues import (
    IDS,
    ISSUES,
    PR_URL,
    REPO,
    FakeGitHub,
    RedmineRun,
    Run,
    _elsewhere,
    _row,
    _tickets,
)

# Redmine の起票の fixture を共有する
world = base.world

# --- 論点の Issue へ寄せる（#5271 の 19） --------------------------------------------------------

OTHER = leftover_decide.topic_mark("other")
TITLES = ("一つ目の指摘", "二つ目の指摘", "三つ目の指摘")


def _ident(text: str, pr: int = 7) -> str:
    return leftover_decide.identity(pr, text)


def _rows_of(*topics: str) -> list[dict[str, Any]]:
    return [_row(f"r2-{n}", text=TITLES[n], topic=topic) for n, topic in enumerate(topics)]


def _late(github: FakeGitHub) -> None:
    """検索への反映を待つ猶予より後にする。"""
    github.moment += timedelta(hours=2)


def _others(github: FakeGitHub) -> dict[str, Any]:
    return {"user": {"login": "x", "id": IDS["x"]}, "author_association": "OWNER"}


@contextlib.contextmanager
def _held(github: FakeGitHub, *topics: str) -> Iterator[None]:
    """別の起票の処理が論点のロックを持つ。"""
    with leftover.topic_locks(Path(github.folder.name) / "locks", ISSUES, topics) as got:
        assert got == set(topics)
        yield


@pytest.mark.parametrize("indexed", [pytest.param(True, id="search"), pytest.param(False, id="recent")])
def test_issue_5271_19_the_same_topic_is_appended_to_the_open_issue(indexed: bool) -> None:
    github = FakeGitHub()
    github.indexed = indexed
    Run(github, _row(text=TITLES[0])).go()
    if indexed:
        _late(github)
    run = Run(github, _row(text=TITLES[1]))
    assert run.go() == [] and github.created() == 1 and run.row[Filed.URL] == f"{ISSUES}100"
    [note] = github.notes(100)
    assert TITLES[1] in note and PR_URL in note and leftover_decide.final_ident(note) == _ident(TITLES[1])
    entry = leftover_decide.record_entries(github.records[0]["body"], ISSUES)[_ident(TITLES[1])]
    assert entry == {"topic": f"{ISSUES}100", "appended": True}


def test_issue_5271_19_one_issue_per_topic_with_one_list_and_one_search_per_topic() -> None:
    github = FakeGitHub()
    run = Run(github, *_rows_of("race", "defense", "race"))
    assert run.go() == [] and github.created() == 2
    assert github.count("GET", "search/issues") == 2 and github.count("GET", f"repos/{REPO}/issues") == 1
    race = next(i for i in github.issues if "topic race" in i["body"])
    assert race["body"].rstrip().splitlines()[-3:] == [
        leftover_decide.issue_mark(_ident(TITLES[0])),
        leftover_decide.issue_mark(_ident(TITLES[2])),
        leftover_decide.topic_mark("race"),
    ]
    assert [r[Filed.URL] == race["html_url"] for r in run.data["findings"]] == [True, False, True]


@pytest.mark.parametrize("change", [pytest.param({"state": "closed"}, id="closed"), pytest.param(None, id="another-author-even-an-owner")])
def test_issue_5271_19_an_issue_that_is_not_a_target_is_not_appended(change: dict | None) -> None:
    github = FakeGitHub()
    github.issue(f"本文\n\n{OTHER}\n", **(_others(github) if change is None else change))
    run = Run(github)
    assert run.go() == [] and github.created() == 1 and github.notes(100) == []
    assert run.row[Filed.URL] == f"{ISSUES}101"


def test_issue_5271_19_a_target_on_the_second_page_of_the_search_is_used() -> None:
    github = FakeGitHub()
    for _ in range(PER_PAGE):
        github.issue(f"本文\n\n{OTHER}\n", **_others(github))
    wanted = github.issue(f"本文\n\n{OTHER}\n")["html_url"]
    _late(github)
    run = Run(github)
    assert run.go() == [] and run.row[Filed.URL] == wanted and github.created() == 0


def _over_the_pages(github: FakeGitHub, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(leftover.limits, "value", lambda name, key: 1)
    for _ in range(PER_PAGE + 1):
        github.issue(f"本文\n\n{OTHER}\n", **_others(github), created_at="2026-11-01T00:00:00Z")


def _unread(tail: str) -> Any:
    return lambda github, monkeypatch: github.fail.update({("GET", tail): 502})


@pytest.mark.parametrize(
    "broken",
    [
        pytest.param(_unread("search/issues"), id="search-failed"),
        pytest.param(_unread(f"repos/{REPO}/issues"), id="list-failed"),
        pytest.param(lambda github, monkeypatch: setattr(github, "incomplete", True), id="search-incomplete"),
        pytest.param(_over_the_pages, id="search-over-the-pages"),
    ],
)
def test_issue_5271_19_an_unsettled_target_keeps_the_candidate_until_the_next_run(broken: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    github = FakeGitHub()
    with monkeypatch.context() as patched:
        broken(github, patched)
        run = Run(github)
        [warning] = run.go()
        assert github.created() == 0 and Filed.URL not in run.row
        assert leftover.UNSETTLED in warning and "r2-1" in warning and leftover.UNSETTLED in run.row[Filed.ERROR]
    github.incomplete = False
    assert run.go() == [] and run.row[Filed.URL] and Filed.ERROR not in run.row and github.created() == 1


def test_issue_5271_19_a_list_over_the_pages_keeps_the_candidate(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(leftover.limits, "value", lambda name, key: 1)
    github = FakeGitHub()
    for _ in range(PER_PAGE):
        github.issue("無関係", created_at="2026-11-27T00:04:59Z")
    run = Run(github)
    assert run.go() and leftover.UNSETTLED in run.row[Filed.ERROR] and github.created() == 0


def test_issue_5271_19_a_second_process_waits_for_the_lock_and_appends() -> None:
    """同じ論点の 2 つの起票の処理。先の処理がロックを持つ間は書かず、外れた後に読み直して先の処理の Issue へ足す。"""
    github = FakeGitHub()
    github.indexed = False
    first, second = Run(github, _row(text=TITLES[0])), Run(github, _row(text=TITLES[1]))
    holding = _held(github, "other")
    holding.__enter__()

    def release(seconds: float) -> None:
        assert github.created() == 0 and github.count("GET", "search/issues") == 0
        holding.__exit__(None, None, None)
        assert first.go() == []

    assert second.go(pause=release) == []
    assert github.created() == 1 and second.row[Filed.URL] == first.row[Filed.URL] and len(github.notes(100)) == 1


def test_issue_5271_19_a_topic_held_by_another_process_does_not_stop_the_others() -> None:
    github = FakeGitHub()
    run = Run(github, *_rows_of("race", "defense", "other"))
    rows = run.data["findings"]
    with _held(github, "race", "other"):
        start = github.moment
        [warning] = run.go()
        assert (github.moment - start).total_seconds() == leftover.limits.value(store.STATE_LOCK, "lock")
    assert [Filed.URL in r for r in rows] == [False, True, False] and github.created() == 1
    assert "r2-0・r2-2" in warning and leftover.UNSETTLED in warning
    # 取れたまとまりが無い試しでは一覧を読まない
    assert github.count("GET", f"repos/{REPO}/issues") == 1
    assert run.go() == [] and all(Filed.URL in r for r in rows) and github.created() == 3


def test_issue_5271_19_a_lock_released_first_is_filed_without_waiting_for_the_other() -> None:
    github = FakeGitHub()
    run = Run(github, *_rows_of("race", "other"))
    rows = run.data["findings"]
    race, other = _held(github, "race"), _held(github, "other")
    race.__enter__()
    other.__enter__()
    seen: list[list[bool]] = []

    def pause(seconds: float) -> None:
        seen.append([Filed.URL in r for r in rows])
        (race if len(seen) == 1 else other).__exit__(None, None, None)

    assert run.go(pause=pause) == [] and seen == [[False, False], [True, False]] and github.created() == 2


@pytest.mark.parametrize("state", ["open", "closed"])
@pytest.mark.parametrize("indexed", [pytest.param(True, id="search"), pytest.param(False, id="list")])
def test_issue_5271_19_a_lost_creation_is_found_again_after_the_grace_and_the_closing(state: str, indexed: bool) -> None:
    github = FakeGitHub()
    github.indexed = indexed
    github.lost.add(("POST", f"repos/{REPO}/issues"))
    run = Run(github, *_rows_of("other", "other"))
    assert run.go() and github.created() == 1 and not any(Filed.URL in r for r in run.data["findings"])
    github.issues[0]["state"] = state
    _late(github)
    assert run.go() == [] and github.created() == 1 and github.notes(100) == []
    assert [r[Filed.URL] for r in run.data["findings"]] == [f"{ISSUES}100"] * 2


def test_issue_5271_19_a_forged_topic_issue_does_not_count_as_the_creation() -> None:
    github = FakeGitHub()
    github.fail[("POST", f"repos/{REPO}/issues")] = 502
    run = Run(github)
    run.go()
    ident = _ident(run.row["text"])
    _, body = leftover_decide.topic_issue_parts("other", [("偽", "", "")], [PR_URL], [ident])
    github.issue(body, **_others(github))
    assert run.go() == [] and run.row[Filed.URL] == f"{ISSUES}101"


def test_issue_5271_19_two_issues_of_a_topic_gather_to_the_smaller_number() -> None:
    github = FakeGitHub()
    for _ in range(2):
        github.issue(f"本文\n\n{OTHER}\n")
    for text in TITLES[:2]:
        # ロックを共有しない別の手元から起票する
        run = Run(github, _row(text=text))
        assert run.go(locks=Path(github.folder.name) / text) == [] and run.row[Filed.URL] == f"{ISSUES}100"
    assert github.created() == 0 and len(github.notes(100)) == 2 and github.notes(101) == []


def test_issue_5271_19_a_lost_note_is_not_posted_twice_and_stops_the_rest_of_the_topic() -> None:
    github = FakeGitHub()
    github.issue(f"本文\n\n{OTHER}\n")
    github.lost.add(("POST", "issues/100/comments"))
    run = Run(github, *_rows_of("other", "other"))
    assert run.go() and len(github.notes(100)) == 1 and not any(Filed.URL in r for r in run.data["findings"])
    assert run.go() == [] and all(r[Filed.URL] == f"{ISSUES}100" for r in run.data["findings"])
    assert [leftover_decide.final_ident(n) for n in github.notes(100)] == [_ident(t) for t in TITLES[:2]]


def test_issue_5271_19_the_mark_of_another_account_does_not_count_as_the_note() -> None:
    github = FakeGitHub()
    github.issue(f"本文\n\n{OTHER}\n")
    run = Run(github)
    github.fail[("POST", "issues/100/comments")] = 502
    assert run.go() and github.notes(100) == []
    github.login = "x"
    github.rest("POST", f"repos/{REPO}/issues/100/comments", {"body": leftover_decide.issue_mark(_ident(run.row["text"]))})
    github.login = "me"
    assert run.go() == [] and len(github.notes(100)) == 2


def test_issue_5271_19_filed_notes_are_confirmed_by_reading_the_comments_once() -> None:
    github = FakeGitHub()
    github.issue(f"本文\n\n{OTHER}\n")
    Run(github, *_rows_of("other", "other", "other")).go()
    before = github.count("GET", "issues/100/comments")
    again = Run(github, *_rows_of("other", "other", "other"))
    assert again.go() == [] and all(r[Filed.URL] == f"{ISSUES}100" for r in again.data["findings"])
    assert len(github.notes(100)) == 3 and github.count("GET", "issues/100/comments") == before + 1


def test_issue_5271_19_a_carried_topic_issue_is_confirmed_by_its_body_without_the_comments() -> None:
    github = FakeGitHub()
    Run(github).go()
    github.records.clear()
    again = Run(github, _row(prior_issue=f"{ISSUES}100"))
    assert again.go() == [] and again.row[Filed.URL] == f"{ISSUES}100"
    assert github.count("GET", "issues/100/comments") == 0 and github.created() == 1


def test_issue_5271_19_a_carried_note_of_the_pr_before_a_rewind_is_used() -> None:
    github = FakeGitHub()
    github.issue(f"本文\n\n{OTHER}\n")
    Run(github).go()
    again = Run(github, _row(prior_issue=f"{ISSUES}100"))
    again.ref = store.StateRef(9, 9, Path("unused"))
    assert again.go() == [] and again.row[Filed.URL] == f"{ISSUES}100" and len(github.notes(100)) == 1


def test_issue_5271_19_a_topic_issue_of_a_trusted_author_does_not_count_by_a_mark_in_the_middle() -> None:
    """リポジトリの権限で信用できる作者（OWNER）の論点の Issue は、本文に指摘の目印があっても起票済みにしない。"""
    github = FakeGitHub()
    mark = leftover_decide.issue_mark(_ident(_row()["text"]))
    github.issue(f"{mark}\n\n- {PR_URL}\n\n{mark}\n{OTHER}\n", **_others(github))
    run = Run(github, _row(prior_issue=f"{ISSUES}100"))
    assert run.go() == [] and run.row[Filed.URL] == f"{ISSUES}101"


def _tried(github: FakeGitHub, *texts: str) -> None:
    """`texts` の指摘の作成を試み、できたか分からないまま止まった起票の記録。"""
    entries = {_ident(text): {"at": "2026-11-27T00:00:00Z"} for text in texts}
    github.rest("POST", f"repos/{REPO}/issues/7/comments", {"body": leftover_decide.record_body(entries, ISSUES)})


def test_issue_5271_19_new_topics_are_written_before_the_creation_check_and_without_its_locks() -> None:
    github = FakeGitHub()
    _tried(github, TITLES[0])
    run = Run(github, *_rows_of("race", "other"))
    real = run.port.search
    seen: list[tuple[str, int]] = []

    def search(term: str, open_only: bool = False) -> list[Listed]:
        seen.append((term, github.created()))
        if not open_only:
            with _held(github, "race", "other"):
                pass
        return real(term, open_only)

    run.port.search = search  # type: ignore[method-assign]
    assert run.go() == [] and github.created() == 2
    assert seen == [(OTHER, 0), (_ident(TITLES[0]), 1), (leftover_decide.topic_mark("race"), 1)]


def test_issue_5271_19_the_creation_check_runs_after_the_target_list_of_new_topics_failed() -> None:
    github = FakeGitHub()
    _tried(github, TITLES[0])
    github.fail[("GET", f"repos/{REPO}/issues")] = 502
    run = Run(github, *_rows_of("race", "other"))
    assert run.go() and [Filed.URL in r for r in run.data["findings"]] == [True, False]


def test_issue_5271_19_an_unconfirmed_creation_holds_the_whole_topic_and_saves_what_the_search_found() -> None:
    """検索で見つかった指摘は一覧を読む前に保存して確定する。確かめられない指摘を含む論点は、初めての指摘も書かない。"""
    github = FakeGitHub()
    _, body = leftover_decide.topic_issue_parts("race", [("一つ目", "", "")], [PR_URL], [_ident(TITLES[0])])
    github.issue(body)
    _tried(github, TITLES[0], TITLES[1])
    run = Run(github, *_rows_of("race", "other", "other"))
    real = run.port.recent

    def recent(since: str) -> list[Listed]:
        assert json.loads(run.saved[-1])["findings"][0][Filed.URL] == f"{ISSUES}100"
        assert leftover.UNRECORDED in json.loads(run.saved[-1])
        raise leftover.TooMany(50)

    run.port.recent = recent  # type: ignore[method-assign]
    assert run.go() and github.created() == 0 and run.data[leftover.LIST_FULL] == 50
    assert [Filed.URL in r for r in run.data["findings"]] == [True, False, False]
    assert all(Filed.ERROR in r for r in run.data["findings"][1:])
    # 上限に達した記録があれば自動の起票は一覧を読み直さず、手動の起票は読み直す
    run.port.recent = lambda since: pytest.fail("一覧を読み直した")  # type: ignore[method-assign,assignment]
    assert run.go() and Filed.URL not in run.data["findings"][1]
    run.port.recent = real  # type: ignore[method-assign]
    assert run.go(manual=True) == [] and all(Filed.URL in r for r in run.data["findings"]) and github.created() == 1


def test_issue_5271_19_an_unusable_lock_folder_leaves_the_candidates(tmp_path: Path) -> None:
    github = FakeGitHub()
    (tmp_path / "file").write_text("", encoding="utf-8")
    run = Run(github)
    assert run.go(locks=tmp_path / "file" / "locks") and Filed.ERROR in run.row and github.created() == 0


@pytest.mark.parametrize("topic", [None, "../x", "Race", 3, pytest.param("", id="empty")])
def test_a_row_without_a_usable_topic_goes_to_the_other_topic(topic: Any) -> None:
    """一覧に無い論点は `other` の論点の Issue へ寄せる（目印とロックのファイル名に入るので、表の値に限る）。"""
    github = FakeGitHub()
    run = Run(github, _row(topic=topic))
    assert run.go() == [] and github.issues[0]["body"].rstrip().endswith(OTHER)


def test_issue_5271_19_redmine_appends_a_note_to_the_ticket_of_the_topic(world: World) -> None:
    github = FakeGitHub()
    RedmineRun(github, world, _row(text=TITLES[0])).go()
    _elsewhere(world, "state-f")
    run = RedmineRun(github, world, _row(text=TITLES[1]))
    assert run.go() == [] and run.row[Filed.URL] == "redmine#101" and len(_tickets(world)) == 1
    [note] = run.port.notes("redmine#101")
    assert TITLES[1] in note.body and leftover_decide.final_ident(note.body) == _ident(TITLES[1]) and note.author_id == 7
    assert github.created() == 0 and github.notes(101) == []
    # 別の環境でもう一度実行しても、注記の目印で追記済みと分かる
    _elsewhere(world, "state-g")
    again = RedmineRun(github, world, _row(text=TITLES[1]))
    assert again.go() == [] and again.row[Filed.URL] == "redmine#101" and len(again.port.notes("redmine#101")) == 1


@pytest.mark.parametrize("applied", [pytest.param(True, id="reached"), pytest.param(False, id="not-reached")])
def test_issue_5271_19_redmine_a_lost_note_ends_up_once(world: World, applied: bool) -> None:
    github = FakeGitHub()
    world.fake.add(60, "論点", f"本文\n\n{OTHER}")
    action = fake_redmine.apply_then_timeout(world.fake) if applied else fake_redmine.status(502)
    world.fake.rules.append((lambda r: r.method == "PUT", action))
    run = RedmineRun(github, world)
    assert run.go() and run.row[Filed.ERROR] == "追記済みか確かめられない"
    assert run.go() == [] and run.row[Filed.URL] == "redmine#60" and len(run.port.notes("redmine#60")) == 1


@pytest.mark.parametrize("other", [pytest.param({"project_id": 10}, id="another-project"), pytest.param({"status": 5}, id="closed")])
def test_issue_5271_19_redmine_does_not_append_outside_the_open_tickets_of_the_project(world: World, other: dict) -> None:
    world.fake.add(60, "論点", f"本文\n\n{OTHER}", **other)
    run = RedmineRun(FakeGitHub(), world)
    assert run.go() == [] and run.row[Filed.URL] == "redmine#101" and world.fake.issues[60]["journals"] == []


# --- 公開（report）からの起票 ---------------------------------------------------------------------


def test_issue_5271_19_report_locks_the_topic_under_the_main_dir(repos: Repos, tmp_path: Path, capsys, monkeypatch, hub) -> None:
    github = _filing(monkeypatch, hub, repos)
    state_dir = tmp_path / "st"
    store.write_object(state_dir / store.STATE_NAME.format(pr=7), _left_state())
    _report_of(state_dir, capsys)
    folder = repos.main / ".ndf" / "cross-review"
    assert len(github.issues) == 1 and (folder / ".gitignore").is_file()
    assert [p.suffix for p in (folder / "topic-locks").iterdir()] == [".lock"]


def test_issue_5271_19_nothing_is_filed_when_the_lock_folder_is_not_ready(repos: Repos, tmp_path: Path, capsys, monkeypatch, hub) -> None:
    from ndf.domains.crossreview import cli_report

    github = _filing(monkeypatch, hub, repos)
    (repos.main / ".ndf" / "cross-review").write_text("", encoding="utf-8")
    state_dir = tmp_path / "st"
    path = state_dir / store.STATE_NAME.format(pr=7)
    store.write_object(path, _left_state())
    got = _report_of(state_dir, capsys)
    assert github.calls == [] and cli_report.LOCKS_UNREADY in got["warnings"]
    assert store.read_object(path)["issue_skipped"] == cli_report.LOCKS_UNREADY
