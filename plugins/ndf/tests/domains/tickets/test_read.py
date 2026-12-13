"""チケットの読み取りとコピー・接続の前の検査（`domains/tickets/read.py`・`__init__.py`。#5418 の Task 4）。

受け入れ条件 3（キーの無いプロセスは接続しない・送り先の検査）・11（コピー）・22（キーを子へ渡さない前提の読み取り）を縛る。
"""

from __future__ import annotations

import os
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest

from ndf.adapters import redmine
from ndf.adapters.redmine import Kind, RedmineError
from ndf.core.tracker import CopyUnavailable
from ndf.domains.tickets import context_of, read

from tickets_world import KEY, URL, World, project

FORBIDDEN = ["REDMINE_URL", "HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "ALL_PROXY", "SSL_CERT_FILE", "SSL_CERT_DIR"]


def _claude(directory: Path, name: str, file: str = "settings.json") -> Path:
    path = directory / ".claude" / file
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text('{"env": {"%s": "x"}}' % name, encoding="utf-8")
    return path


def _codex(directory: Path, name: str) -> Path:
    path = directory / ".codex" / "config.toml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text('[shell_environment_policy]\nset = { %s = "x" }\n' % name, encoding="utf-8")
    return path


def _stops(world: World, kind: Kind = Kind.endpoint_from_project) -> RedmineError:
    read.reset_cache()
    with pytest.raises(RedmineError) as caught:
        read.client_of(world.ctx)
    assert caught.value.kind == kind
    assert world.fake.requests == []
    assert KEY not in str(caught.value)
    return caught.value


def test_no_key_connects_zero_times(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(redmine, "_held", None)
    assert _stops(world, Kind.no_key)
    with pytest.raises(RedmineError):
        read.ticket_list(world.ctx, {})
    with pytest.raises(CopyUnavailable):
        read.ticket(world.ctx, 5)
    assert world.fake.requests == []


def test_no_key_under_relay_tells_how_to_start_a_keyed_conversation(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    """`ndf relay run` の会話でキーが無ければ、`command claude` での始め方を停止理由に出す（受け入れ条件 16）。"""
    monkeypatch.setattr(redmine, "_held", None)
    monkeypatch.setenv("NDF_RELAY_DIR", str(world.ctx.main))
    assert "command claude" in str(_stops(world, Kind.no_key))
    monkeypatch.delenv("NDF_RELAY_DIR")
    assert "command claude" not in str(_stops(world, Kind.no_key))


def test_key_goes_to_redmine_url_only(world: World) -> None:
    world.fake.add(5, "題")
    assert read.ticket(world.ctx, 5).subject == "題"
    assert {str(r[1]) for r in world.fake.requests} == {"/issues/5.json"}


def test_missing_or_different_redmine_url_connects_zero_times(world: World) -> None:
    world.ctx = world.context(REDMINE_URL="")
    _stops(world, Kind.no_endpoint)
    project(world.main, url="https://other.example.test")
    world.ctx = world.context()
    _stops(world, Kind.endpoint_mismatch)


def test_trailing_slash_and_default_port_are_the_same_endpoint(world: World) -> None:
    project(world.main, url=URL + ":443/")
    world.ctx = world.context()
    assert read.client_of(world.ctx)


@pytest.mark.parametrize("name", FORBIDDEN)
def test_project_claude_settings_env_stops(world: World, name: str) -> None:
    path = _claude(world.main, name)
    assert _stops(world).args[0].count(str(path)) == 1


@pytest.mark.parametrize("name", ["REDMINE_URL", "HTTPS_PROXY", "SSL_CERT_DIR"])
def test_project_codex_config_stops(world: World, name: str) -> None:
    _codex(world.main, name)
    _stops(world)


def test_local_settings_and_subdirectory_are_scanned(world: World) -> None:
    _claude(world.main / "pkg" / "deep", "HTTPS_PROXY", "settings.local.json")
    _stops(world)


def test_other_worktree_outside_main_is_scanned_without_project_dir_env(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("CLAUDE_PROJECT_DIR", raising=False)
    outside = world.root / "elsewhere" / "wt"
    (outside).mkdir(parents=True)
    (outside / ".git").write_text("gitdir: x\n", encoding="utf-8")
    admin = world.main / ".git" / "worktrees" / "wt"
    admin.mkdir(parents=True)
    (admin / "gitdir").write_text(f"{outside}/.git\n", encoding="utf-8")
    _claude(outside, "HTTP_PROXY")
    world.ctx = world.context()
    assert outside in world.ctx.scan_roots
    _stops(world)


def test_relative_gitdir_is_resolved_from_the_admin_dir(world: World) -> None:
    outside = world.root / "rel" / "wt"
    outside.mkdir(parents=True)
    admin = world.main / ".git" / "worktrees" / "wt"
    admin.mkdir(parents=True)
    (admin / "gitdir").write_text(os.path.relpath(outside / ".git", admin) + "\n", encoding="utf-8")
    assert outside in world.context().scan_roots


def test_separate_git_dir_main_still_lists_outside_worktrees(world: World) -> None:
    sep = world.root / "sep"
    sep.mkdir()
    (sep / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
    (world.main / ".git").rmdir()
    (world.main / ".git").write_text(f"gitdir: {sep}\n", encoding="utf-8")
    outside = world.root / "elsewhere2" / "wt"
    outside.mkdir(parents=True)
    (sep / "worktrees" / "wt").mkdir(parents=True)
    (sep / "worktrees" / "wt" / "gitdir").write_text(f"{outside}/.git\n", encoding="utf-8")
    assert outside in world.context().scan_roots


def test_submodule_reads_outer_dirs_above_cwd_only(world: World) -> None:
    outer = world.root / "outer"
    sub = outer / "libs" / "sub"
    (sub).mkdir(parents=True)
    (sub / ".git").write_text("gitdir: ../../.git/modules/sub\n", encoding="utf-8")
    (outer / ".git").mkdir()
    (outer / "other").mkdir()
    _claude(outer / "other", "HTTPS_PROXY")  # 作業ディレクトリの上に無いサブディレクトリは読まない
    project(sub)
    ctx = context_of(sub, cwd=sub, env=world.env(), state=world.root / "s", transport=world.fake)
    assert outer not in ctx.scan_roots and outer in ctx.upward_dirs
    world.ctx = ctx
    assert read.client_of(ctx)
    read.reset_cache()
    _codex(outer, "SSL_CERT_FILE")
    _stops(world)


def test_symlinked_settings_are_followed_and_broken_ones_skipped(world: World) -> None:
    target = world.root / "real.json"
    target.write_text('{"env": {"https_proxy": "x"}}', encoding="utf-8")
    (world.main / ".claude").mkdir()
    (world.main / ".claude" / "settings.json").symlink_to(target)
    _stops(world)
    (world.main / ".claude" / "settings.json").unlink()
    (world.main / ".claude" / "settings.json").symlink_to(world.root / "missing.json")
    read.reset_cache()
    assert read.client_of(world.ctx)


def test_symlinked_claude_and_codex_directories_are_followed(world: World) -> None:
    real = world.root / "realclaude"
    _claude(real.parent, "HTTP_PROXY")
    (real.parent / ".claude").rename(real)
    (world.main / ".claude").symlink_to(real)
    _stops(world)
    (world.main / ".claude").unlink()
    realcodex = world.root / "realcodex"
    _codex(realcodex.parent, "SSL_CERT_FILE")
    (realcodex.parent / ".codex").rename(realcodex)
    (world.main / ".codex").symlink_to(realcodex)
    _stops(world)


def test_skip_dirs_symlinked_dirs_and_broken_files_are_not_read(world: World) -> None:
    _claude(world.main / "node_modules" / "pkg", "HTTPS_PROXY")
    _claude(world.main / ".git" / "x", "HTTPS_PROXY")
    elsewhere = world.root / "linked"
    _claude(elsewhere, "HTTPS_PROXY")
    (world.main / "ln").symlink_to(elsewhere)
    (world.main / "bad" / ".claude").mkdir(parents=True)
    (world.main / "bad" / ".claude" / "settings.json").write_text("{not json", encoding="utf-8")
    (world.main / "bad" / ".codex").mkdir()
    (world.main / "bad" / ".codex" / "config.toml").write_text("= broken", encoding="utf-8")
    assert read.client_of(world.ctx)


def test_users_own_settings_are_not_read_even_when_their_parent_is_above(world: World) -> None:
    home = world.root / "home"
    proj = home / "proj"
    (proj / ".git").mkdir(parents=True)
    project(proj)
    _claude(home, "HTTPS_PROXY")
    _codex(home, "SSL_CERT_FILE")
    ctx = context_of(proj, cwd=proj, env=world.env(), state=world.root / "s", transport=world.fake)
    assert home in ctx.upward_dirs
    assert read.client_of(ctx)


def test_context_does_not_start_git(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    import subprocess

    def refuse(*a, **k):
        raise AssertionError("git を起動した")

    monkeypatch.setattr(subprocess, "Popen", refuse)
    assert world.context().scan_roots == (world.main,)


def test_copy_is_per_endpoint(world: World) -> None:
    world.fake.add(5, "題")
    read.ticket(world.ctx, 5)
    assert read.read_copy(world.ctx, 5).subject == "題"
    other = context_of(
        world.main, cwd=world.main, env=world.env(REDMINE_URL="https://other.example.test"), state=world.ctx.state, transport=world.fake
    )
    with pytest.raises(CopyUnavailable):
        read.read_copy(other, 5)


def test_without_key_reads_the_copy_and_missing_copy_is_reported(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    world.fake.add(5, "題")
    read.ticket(world.ctx, 5)
    monkeypatch.setattr(redmine, "_held", None)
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
    ctx = context_of(world.main, cwd=world.main, env=world.env(), state=world.main / "state", transport=world.fake)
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
    monkeypatch.setattr(redmine, "_held", None)
    got = read.closed_states(world.ctx, [1, 2])
    assert got.unread == {1, 2} and "REDMINE_API_KEY" in (got.reason or "") and world.fake.requests == []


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
