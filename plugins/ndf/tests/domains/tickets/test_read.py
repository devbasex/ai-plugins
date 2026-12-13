"""チケットの読み取りとコピー（`domains/tickets/read.py`・`__init__.py`。#5418 の Task 4・#5574）。

受け入れ条件 3（redmine-cli の無いプロセスは接続しない）・11（コピー）を縛る。
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import httpx
import pytest

from ndf.adapters import redmine
from ndf.adapters.redmine import Kind, RedmineError
from ndf.core.tracker import CopyUnavailable
from ndf.domains.tickets import context_of, read

from tickets_world import World, project


def _stops(world: World, kind: Kind) -> RedmineError:
    read.reset_cache()
    with pytest.raises(RedmineError) as caught:
        read.client_of(world.ctx)
    assert caught.value.kind == kind
    assert world.fake.requests == []
    return caught.value


def test_no_cli_connects_zero_times(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(redmine, "available", lambda: False)
    assert redmine.CLI_HOME in str(_stops(world, Kind.no_cli))
    with pytest.raises(RedmineError):
        read.ticket_list(world.ctx, {})
    with pytest.raises(CopyUnavailable):
        read.ticket(world.ctx, 5)
    assert world.fake.requests == []


def test_ticket_is_read_through_the_cli(world: World) -> None:
    world.fake.add(5, "題")
    assert read.ticket(world.ctx, 5).subject == "題"
    assert {str(r[1]) for r in world.fake.requests} == {"/issues/5.json"}


def test_project_settings_and_a_different_url_do_not_stop_the_cli(world: World) -> None:
    """接続先と資格情報は redmine-cli が決めるので、NDF は設定の `url` と違っても、プロジェクトの設定が接続を変える変数を持っていても止めない（#5574）。"""
    settings = world.main / ".claude" / "settings.json"
    settings.parent.mkdir(parents=True)
    settings.write_text('{"env": {"HTTPS_PROXY": "x"}}', encoding="utf-8")
    project(world.main, url="https://other.example.test")
    world.ctx = world.context()
    assert read.client_of(world.ctx)
    world.ctx = world.context(REDMINE_SERVER="")
    assert read.client_of(world.ctx)


def test_context_does_not_start_git(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    import subprocess

    def refuse(*a, **k):
        raise AssertionError("git を起動した")

    monkeypatch.setattr(subprocess, "Popen", refuse)
    assert world.context().main == world.main


def test_copy_is_per_endpoint(world: World) -> None:
    world.fake.add(5, "題")
    read.ticket(world.ctx, 5)
    assert read.read_copy(world.ctx, 5).subject == "題"
    other = context_of(world.main, env=world.env(REDMINE_SERVER="https://other.example.test"), state=world.ctx.state, runner=world.fake)
    with pytest.raises(CopyUnavailable):
        read.read_copy(other, 5)


def test_without_key_reads_the_copy_and_missing_copy_is_reported(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    world.fake.add(5, "題")
    read.ticket(world.ctx, 5)
    monkeypatch.setattr(redmine, "available", lambda: False)
    before = len(world.fake.requests)
    assert read.ticket(world.ctx, 5).subject == "題"
    with pytest.raises(CopyUnavailable):
        read.ticket(world.ctx, 6)
    assert len(world.fake.requests) == before


def test_404_drops_the_copy(world: World) -> None:
    world.fake.add(5)
    read.ticket(world.ctx, 5)
    del world.fake.issues[5]
    with pytest.raises(RedmineError) as caught:
        read.ticket(world.ctx, 5)
    assert caught.value.kind == Kind.not_found
    with pytest.raises(CopyUnavailable):
        read.read_copy(world.ctx, 5)


def test_copy_files_are_private_and_outside_the_repo(world: World) -> None:
    world.fake.add(5)
    read.ticket(world.ctx, 5)
    files = list(world.ctx.state.rglob("5.json"))
    assert len(files) == 1 and oct(files[0].stat().st_mode & 0o777) == "0o600"
    assert oct(files[0].parent.stat().st_mode & 0o777) == "0o700"


def test_state_inside_a_git_worktree_creates_nothing(world: World) -> None:
    ctx = context_of(world.main, env=world.env(), state=world.main / "state", runner=world.fake)
    world.fake.add(5)
    with pytest.raises(Exception, match="worktreeの中"):
        read.ticket(ctx, 5)
    assert not (world.main / "state").exists()


def test_ensure_copies_reuses_copies_read_after_the_start(world: World) -> None:
    world.fake.add(5)
    since = datetime.now(UTC) - timedelta(seconds=5)
    read.ensure_copies(world.ctx, [5], since)
    for _ in range(3):
        read.ensure_copies(world.ctx, [5], since)
    assert world.fake.count("GET", r"/issues/5\.json") == 1


def test_ensure_copies_rereads_copies_older_than_the_start_and_after_404(world: World) -> None:
    world.fake.add(5)
    read.ensure_copies(world.ctx, [5], datetime.now(UTC) - timedelta(seconds=5))
    read.ensure_copies(world.ctx, [5], datetime.now(UTC) + timedelta(seconds=5))
    assert world.fake.count("GET", r"/issues/5\.json") == 2
    saved = world.fake.issues.pop(5)
    with pytest.raises(RedmineError):
        read.ticket(world.ctx, 5)
    world.fake.issues[5] = saved
    read.ensure_copies(world.ctx, [5], datetime.now(UTC) - timedelta(seconds=5))
    assert world.fake.count("GET", r"/issues/5\.json") == 4


def test_closed_states_reads_in_one_query_and_leaves_copies_alone(world: World) -> None:
    world.fake.add(1, status=1)
    world.fake.add(2, status=5)
    got = read.closed_states(world.ctx, [1, 2, 3])
    assert got.closed == {1: False, 2: True} and got.unread == {3} and got.reason
    assert world.fake.count("GET", r"/issues\.json") == 1 and world.fake.count("GET", r"/issues/\d+\.json") == 0
    with pytest.raises(CopyUnavailable):
        read.read_copy(world.ctx, 1)


def test_closed_states_queries_in_chunks_of_100_and_keeps_the_chunks_it_could_read(world: World) -> None:
    numbers = list(range(1001, 1202))
    for number in numbers:
        world.fake.add(number, status=5 if number == 1201 else 1)
    chunks = [numbers[:100], numbers[100:200], numbers[200:]]
    sent_ids = [",".join(map(str, chunk)) for chunk in chunks]
    world.fake.rules.append((lambda r: r.url.params.get("issue_id") == sent_ids[1], lambda r: httpx.Response(500, json={})))
    # 番号は重複を除いて昇順に並べてから分ける
    got = read.closed_states(world.ctx, [*reversed(numbers), 1001])
    assert got.closed == {n: n == 1201 for n in chunks[0] + chunks[2]}
    assert got.unread == set(chunks[1]) and got.reason
    sent = [query for method, path, query, _ in world.fake.requests if (method, path) == ("GET", "/issues.json")]
    assert [q["issue_id"] for q in sent] == [[ids] for ids in sent_ids]
    assert [q["status_id"] for q in sent] == [["*"]] * 3


def test_closed_states_without_key_marks_everything_unread(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(redmine, "available", lambda: False)
    got = read.closed_states(world.ctx, [1, 2])
    assert got.unread == {1, 2} and "redmine-cli" in (got.reason or "") and world.fake.requests == []


def test_with_closed_decides_from_the_status_list_once_per_process(world: World) -> None:
    world.fake.with_is_closed = False
    world.fake.add(1, status=1)
    world.fake.add(2, status=5)
    assert read.ticket(world.ctx, 2).is_closed is True
    assert read.ticket(world.ctx, 1).is_closed is False
    assert [r[1] for r in world.fake.requests].count("/issue_statuses.json") == 1
    got = read.closed_states(world.ctx, [1, 2])
    assert got.closed == {1: False, 2: True}


def test_with_closed_uses_the_response_value_without_reading_statuses(world: World) -> None:
    world.fake.add(1)
    read.ticket(world.ctx, 1)
    assert "/issue_statuses.json" not in [r[1] for r in world.fake.requests]


def test_unknown_status_id_is_unread_in_closed_states_and_an_error_elsewhere(world: World) -> None:
    world.fake.with_is_closed = False
    world.fake.add(1, status=2)

    def only_status_1(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"issue_statuses": [{"id": 1, "name": "新規", "is_closed": False}]})

    def on_statuses(request: httpx.Request) -> bool:
        return request.url.path == "/issue_statuses.json"

    world.fake.rules.append((on_statuses, only_status_1))
    got = read.closed_states(world.ctx, [1])
    assert got.unread == {1} and got.reason
    read.reset_cache()
    world.fake.rules.append((on_statuses, only_status_1))
    with pytest.raises(RedmineError) as caught:
        read.ticket(world.ctx, 1)
    assert caught.value.kind == Kind.unknown_status


def test_include_subprojects_drops_the_exclusion_and_widens_search(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    world.fake.add(1)
    project(world.main, include_subprojects=True)
    ctx = world.context()
    read.ticket_list(ctx, {"project_id": "9"})
    assert "subproject_id" not in world.fake.requests[-1][2]
    seen: list[tuple[str, bool]] = []

    class _Client:
        def search(self, project: str, words: str, max_pages: int, subprojects: bool = False) -> None:
            seen.append((project, subprojects))

    monkeypatch.setattr(read, "client_of", lambda given: _Client())
    read.search_all(ctx, "w")
    read.search_all(world.ctx, "w")
    assert seen == [("sample", True), ("sample", False)]


def test_ticket_list_always_excludes_subprojects(world: World) -> None:
    world.fake.add(1)
    read.ticket_list(world.ctx, {"project_id": "9"})
    assert world.fake.requests[-1][2]["subproject_id"] == ["!*"]
    with pytest.raises(CopyUnavailable):
        read.read_copy(world.ctx, 1)
