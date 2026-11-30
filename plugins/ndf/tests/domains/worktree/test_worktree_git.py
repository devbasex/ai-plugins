"""作業場所の用意と片付けを、一時の git のリポジトリで確かめる。"""

from __future__ import annotations

import json
import os
import shutil
from pathlib import Path
from typing import Callable, Iterable

import pytest
import strategy_fixture

from ndf.adapters.git import Completed, Git
from ndf.adapters.github import Pull
from ndf.domains.worktree import cleanup, cleanup_decide, create, repo


def _pull(branch: str, state: str, merged: bool) -> Pull:
    return Pull(1, state, merged, "0" * 40, branch, "develop", "", "clean", "u", "MEMBER")


class FakeHub:
    """ブランチごとの PR を返す差し替え。読んだブランチを覚える。"""

    def __init__(self, pulls: dict[str, list[Pull]]) -> None:
        self.pulls = pulls
        self.asked: list[list[str]] = []

    def pulls_by_head(self, branches: Iterable[str]) -> dict[str, list[Pull]]:
        wanted = list(branches)
        self.asked.append(wanted)
        return {b: self.pulls[b] if b in self.pulls else [] for b in wanted}


def test_create_new_branch_from_start(main_repo: Path) -> None:
    got = create.create(main_repo, "feat/a")
    assert got.path == main_repo / ".worktrees" / "feat" / "a"
    assert (got.base, got.start_ref, got.new_branch, got.warnings) == ("develop", "origin/develop", True, [])
    where = repo.locate(Git(got.path))
    assert where.main_dir == main_repo.resolve() and where.in_worktree
    assert repo.current_branch(Git(got.path)) == "feat/a"


@pytest.mark.parametrize("kind", strategy_fixture.KINDS)
def test_create_starts_from_the_declared_sprint_start(make_repo: Callable, kind: str) -> None:
    """5 種の設定で、スプリントの起点が 10 系の `sprint_start_ref` と同じ（#3681 の受け入れ条件 1）。"""
    main = make_repo({"version": 1}, kind)
    got = create.create(main, "sprint/s")
    assert (got.base, got.start_ref) == (strategy_fixture.EXPECTED[kind][0], f"origin/{strategy_fixture.EXPECTED[kind][0]}")


def test_create_uses_explicit_start(make_repo: Callable) -> None:
    main = make_repo({"version": 1}, "mobile")
    assert create.create(main, "sprint/s").base == "main"
    assert create.create(main, "feat/b", start="sprint/s").start_ref == "sprint/s"


def test_create_reuses_existing_branch(main_repo: Path, run_git: Callable) -> None:
    run_git(main_repo, "branch", "feat/old")
    got = create.create(main_repo, "feat/old")
    assert (got.new_branch, got.start_ref) == (False, "feat/old")


def test_create_tracks_a_branch_only_on_origin(main_repo: Path, run_git: Callable) -> None:
    """ローカルに無く origin にあるブランチ（CD が作った版上げのブランチ）は、起点から切り直さずに origin のものを追う。"""
    run_git(main_repo, "checkout", "-q", "-b", "release/v1")
    run_git(main_repo, "commit", "-q", "--allow-empty", "-m", "版上げ")
    run_git(main_repo, "push", "-q", "origin", "release/v1")
    run_git(main_repo, "checkout", "-q", "-")
    run_git(main_repo, "branch", "-D", "release/v1")
    pushed = run_git(main_repo, "rev-parse", "origin/release/v1").strip()
    got = create.create(main_repo, "release/v1")
    assert (got.new_branch, got.start_ref) == (False, "origin/release/v1")
    assert run_git(got.path, "rev-parse", "HEAD").strip() == pushed
    assert run_git(got.path, "rev-parse", "--abbrev-ref", "@{upstream}").strip() == "origin/release/v1"


def test_create_without_strategy_stops_without_falling_back(make_repo: Callable) -> None:
    """セクションが無ければ、origin の既定ブランチへ倒さずに止まり、作成のコマンドを出す（I3）。"""
    main = make_repo(None, None)
    with pytest.raises(create.CreateError) as err:
        create.create(main, "feat/c")
    assert err.value.kind == "precondition" and "ndf project branch-strategy init" in str(err.value)
    assert not (main / ".worktrees" / "feat" / "c").exists()


@pytest.mark.parametrize(
    ("name", "doc", "where"),
    [
        ("worktree.json", {"version": 1, "base_branch": "develop"}, "`.ndf/worktree.json` の `/base_branch`"),
        ("worktree.json", {"version": 1, "branch_flow": {"start": "base"}}, "`.ndf/worktree.json` の `/branch_flow/start`"),
        ("release.json", {"version_files": ["package.json"]}, "`.ndf/release.json` の `/version_files`"),
    ],
)
def test_create_stops_on_legacy_keys(make_repo: Callable, name: str, doc: dict, where: str) -> None:
    """旧いキーを置いたリポジトリでは作らずに止まり、旧いキーの位置と移行のコマンドを出す（#3672 のテスト設計の 22）。"""
    main = make_repo({"version": 1})
    (main / ".ndf" / name).write_text(json.dumps(doc), encoding="utf-8")
    with pytest.raises(create.CreateError) as err:
        create.create(main, "sprint/s")
    assert err.value.kind == "precondition"
    assert where in str(err.value) and "ndf project branch-strategy migrate" in str(err.value)
    assert not (main / ".worktrees" / "sprint" / "s").exists()


def test_create_writes_start_snapshot_once(main_repo: Path, tmp_path: Path) -> None:
    """スプリントの開始時にセクションの全体をスナップショットに取り、2 回目はスナップショットを書き換えずに今の設定との違うキーを返す（決定 9・I13）。"""
    state = tmp_path / "state"
    got = create.create(main_repo, "sprint/s", state_dir=state)
    assert got.snapshot is not None and got.snapshot["written"] and got.snapshot["changed"] == []
    first = (state / "branch-strategy.json").read_text(encoding="utf-8")
    assert json.loads(first)["section"] == strategy_fixture.section("web-develop")
    strategy_fixture.write(main_repo, "mobile")
    again = create.create(main_repo, "feat/x", start="sprint/s", state_dir=state)
    assert again.snapshot is not None and not again.snapshot["written"]
    assert "/release_strategy" in again.snapshot["changed"] and (state / "branch-strategy.json").read_text(encoding="utf-8") == first


@pytest.mark.parametrize(
    ("setup", "branch", "kind"),
    [
        ("none", "bad..name", "invalid"),
        ("none", "-x", "invalid"),
        ("exists", "feat/a", "refused"),
        ("none", "feat/a@missing", "precondition"),
    ],
)
def test_create_refuses(main_repo: Path, setup: str, branch: str, kind: str) -> None:
    start = None
    if setup == "exists":
        (main_repo / ".worktrees" / "feat" / "a").mkdir(parents=True)
    if branch.endswith("@missing"):
        branch, start = branch.split("@")[0], "no-such-branch"
    with pytest.raises(create.CreateError) as err:
        create.create(main_repo, branch, start=start)
    assert err.value.kind == kind


def test_create_warns_when_fetch_fails(main_repo: Path, run_git: Callable) -> None:
    run_git(main_repo, "remote", "set-url", "origin", str(main_repo.parent / "gone.git"))
    got = create.create(main_repo, "feat/offline")
    assert got.start_ref == "origin/develop" and len(got.warnings) == 1


def test_list_only_dev_worktrees(main_repo: Path) -> None:
    create.create(main_repo, "feat/a")
    items = repo.dev_worktrees(main_repo.resolve(), Git(main_repo).worktrees())
    assert [w.branch for w in items] == ["feat/a"]


def test_cleanup_removes_only_merged_clean_worktrees(main_repo: Path, run_git: Callable) -> None:
    merged = create.create(main_repo, "feat/merged").path
    squashed = create.create(main_repo, "feat/squashed").path
    (squashed / "s.txt").write_text("s", encoding="utf-8")
    run_git(squashed, "add", "s.txt")
    run_git(squashed, "commit", "-q", "-m", "s")
    dirty = create.create(main_repo, "feat/dirty").path
    (dirty / "new.txt").write_text("x", encoding="utf-8")
    opened = create.create(main_repo, "feat/open").path
    create.create(main_repo, "feat/nopr")
    hub = FakeHub({
        "feat/merged": [_pull("feat/merged", "closed", True)],
        "feat/squashed": [_pull("feat/squashed", "closed", True)],
        "feat/dirty": [_pull("feat/dirty", "closed", True)],
        "feat/open": [_pull("feat/open", "open", False)],
    })  # fmt: skip

    dry = {o.branch: o for o in cleanup.cleanup(main_repo, opened, hub, dry_run=True)}
    assert dry["feat/merged"].verdict == cleanup_decide.REMOVE and not dry["feat/merged"].removed
    assert merged.exists()
    # 変更の残る worktree と今の位置の worktree は PR を読まない
    assert hub.asked == [["feat/merged", "feat/nopr", "feat/squashed"]]

    got = {o.branch: o for o in cleanup.cleanup(main_repo, opened, hub)}
    assert got["feat/merged"].removed and got["feat/merged"].branch_deleted and not merged.exists()
    # squash マージは git がマージ済みと認めないので、ブランチを残して理由を返す（-D は人が決める）
    assert got["feat/squashed"].removed and not got["feat/squashed"].branch_deleted and got["feat/squashed"].note
    assert run_git(main_repo, "branch", "--list", "feat/squashed").strip()
    assert (got["feat/dirty"].verdict, got["feat/open"].verdict, got["feat/nopr"].verdict) == (
        cleanup_decide.KEEP_DIRTY, cleanup_decide.KEEP_CURRENT, cleanup_decide.KEEP_NO_PR,
    )  # fmt: skip
    assert dirty.exists() and opened.exists()
    item = got["feat/squashed"].item()
    assert json.loads(json.dumps(item))["reason"] == cleanup_decide.REASONS[cleanup_decide.REMOVE]


def test_cleanup_evacuates_ignored_files_before_removing(main_repo: Path, run_git: Callable) -> None:
    """`git worktree remove` は無視したファイルを黙って消すため、cleanup でも先に退避する。"""
    from ndf.domains.worktree import trash

    wt = create.create(main_repo, "feat/ign").path
    (wt / ".gitignore").write_text(".env\n", encoding="utf-8")
    run_git(wt, "add", ".gitignore")
    run_git(wt, "commit", "-q", "-m", "ignore")
    run_git(main_repo, "merge", "-q", "--no-ff", "-m", "merge", "feat/ign")
    (wt / ".env").write_text("SECRET_NAME=1", encoding="utf-8")
    hub = FakeHub({"feat/ign": [_pull("feat/ign", "closed", True)]})
    [got] = cleanup.cleanup(main_repo, main_repo, hub)
    assert got.removed and not wt.exists() and got.note.startswith("退避先 ")
    dest = Path(got.note.split(" ", 1)[1].split("。", 1)[0])
    assert dest.parent == trash.trash_root(Git(main_repo)) and (dest / ".env").read_text(encoding="utf-8") == "SECRET_NAME=1"


def test_cleanup_restores_evacuated_files_when_git_refuses(main_repo: Path, run_git: Callable, monkeypatch: pytest.MonkeyPatch) -> None:
    from ndf.domains.worktree import trash

    wt = create.create(main_repo, "feat/back").path
    (wt / ".gitignore").write_text("notes.txt\n", encoding="utf-8")
    run_git(wt, "add", ".gitignore")
    run_git(wt, "commit", "-q", "-m", "back")
    run_git(main_repo, "merge", "-q", "--no-ff", "-m", "merge", "feat/back")
    (wt / "notes.txt").write_text("keep me", encoding="utf-8")
    real = Git.attempt

    def refuse(self: Git, *args: str) -> Completed:
        return Completed(1, "", "refused") if args[:2] == ("worktree", "remove") else real(self, *args)

    monkeypatch.setattr(Git, "attempt", refuse)
    [got] = cleanup.cleanup(main_repo, main_repo, FakeHub({"feat/back": [_pull("feat/back", "closed", True)]}))
    assert not got.removed and "worktree へ戻した" in got.note
    assert (wt / "notes.txt").read_text(encoding="utf-8") == "keep me" and trash.candidates(Git(main_repo), "develop") == []


def test_cleanup_keeps_selected_sprint_until_production(main_repo: Path, run_git: Callable) -> None:
    """選んで集めるリリース方式（release_branch）のスプリントは、merged と同じく本番ブランチに含まれるまで cleanup でも消さない。"""
    strategy_fixture.write(main_repo, "mobile")
    run_git(main_repo, "add", "-A")
    run_git(main_repo, "commit", "-q", "-m", "declare")
    wt = create.create(main_repo, "sprint/s9").path
    (wt / "s.txt").write_text("s", encoding="utf-8")
    run_git(wt, "add", "s.txt")
    run_git(wt, "commit", "-q", "-m", "s")
    run_git(main_repo, "merge", "-q", "--no-ff", "-m", "merge", "sprint/s9")
    hub = FakeHub({"sprint/s9": [_pull("sprint/s9", "closed", True)]})
    [got] = cleanup.cleanup(main_repo, main_repo, hub)
    assert got.verdict == cleanup_decide.KEEP_SPRINT and not got.removed and wt.exists() and got.note
    assert run_git(main_repo, "branch", "--list", "sprint/s9").strip()


def test_cleanup_records_merge_commit_for_evacuated_files(main_repo: Path, run_git: Callable) -> None:
    """squash のマージでは HEAD が本番に入らないため、退避のジャーナルへ PR のマージコミットも書く（回収の候補になる）。"""
    from ndf.domains.worktree import trash

    wt = create.create(main_repo, "feat/sq").path
    (wt / ".gitignore").write_text(".env\n", encoding="utf-8")
    run_git(wt, "add", ".gitignore")
    run_git(wt, "commit", "-q", "-m", "ignore")
    run_git(main_repo, "merge", "-q", "--no-ff", "-m", "merge", "feat/sq")
    merge = run_git(main_repo, "rev-parse", "HEAD").strip()
    (wt / ".env").write_text("A=1", encoding="utf-8")
    pull = _pull("feat/sq", "closed", True)._replace(merge_sha=merge)
    [got] = cleanup.cleanup(main_repo, main_repo, FakeHub({"feat/sq": [pull]}))
    dest = Path(got.note.split(" ", 1)[1].split("。", 1)[0])
    assert json.loads(trash.record_of(dest).read_text(encoding="utf-8"))["merge_commit"] == merge


# 状態ファイル（排他・ジャーナル・退避先）の保存先は、どこから呼んでもメインディレクトリの `.ndf/var/` の下（#4244-2・6）。
def test_state_files_live_under_the_main_ndf_var_from_main_and_worktree(main_repo: Path, tmp_path: Path) -> None:
    from ndf.domains.worktree import allocations, mainlock, trash

    wt = create.create(main_repo, "feat/state").path
    link = tmp_path / "link"
    link.symlink_to(main_repo)
    var = Path(os.path.realpath(main_repo)) / ".ndf" / "var"
    for where in (main_repo, wt, link):
        g = Git(where)
        assert mainlock.lock_file(g) == var / "locks" / "main.lock"
        assert allocations.allocations_path(g) == var / "worktree-registry.json"
        assert trash.trash_root(g) == var / "worktree-trash"


# 現状固定（#4243-10 の前提・#4244-6 の前提）: メインディレクトリの排他は、2 つ同時に取れない。
def test_main_lock_cannot_be_held_twice(main_repo: Path) -> None:
    from filelock import Timeout

    from ndf.domains.worktree import mainlock

    wt = create.create(main_repo, "feat/lock").path
    with mainlock.held(Git(main_repo), timeout=0):
        with pytest.raises(Timeout):
            with mainlock.held(Git(wt), timeout=0):
                pass
    with mainlock.held(Git(wt), timeout=0):
        pass


def test_state_files_propagate_git_failure(tmp_path: Path) -> None:
    from ndf.adapters.git import GitError
    from ndf.domains.worktree import allocations, mainlock, trash

    outside = tmp_path / "not-a-repo"
    outside.mkdir()
    for find in (mainlock.lock_file, allocations.allocations_path, trash.trash_root):
        with pytest.raises(GitError):
            find(Git(outside))


# #4244-6: ロックを移した後も、同じロックは 2 つ目が取れず、`.git/` の下には何も作らない。
@pytest.mark.parametrize("name", ["main", "branch-strategy", "acceptance"])
def test_moved_locks_cannot_be_held_twice(main_repo: Path, name: str) -> None:
    from filelock import FileLock, Timeout

    from ndf.domains.loop import acceptance
    from ndf.domains.project import strategy_write
    from ndf.domains.worktree import mainlock

    wt = create.create(main_repo, "feat/locks").path
    find = {
        "main": lambda where: mainlock.lock_file(Git(where)),
        "branch-strategy": strategy_write.lock_path,
        "acceptance": lambda where: acceptance.lock_path(where, 7),
    }[name]
    first, second = find(main_repo), find(wt)
    assert first == second
    assert first.parent == Path(os.path.realpath(main_repo)) / ".ndf" / "var" / "locks"
    with FileLock(str(first), timeout=0):
        with pytest.raises(Timeout):
            with FileLock(str(second), timeout=0):
                pass
    assert not list((main_repo / ".git").glob("ndf*"))


def _prepared(main_repo: Path, run_git: Callable) -> Path:
    """依存の用意を済ませた worktree。"""
    from ndf.domains.worktree import deps

    (main_repo / ".ndf" / "worktree.json").write_text('{"version": 1, "deps": {"run": ["true"]}}', encoding="utf-8")
    run_git(main_repo, "commit", "-q", "-am", "deps")
    wt = create.create(main_repo, "feat/mark", start="develop").path
    assert not deps.prepare(wt).failed
    return wt


# #4244-1: 依存の用意の目印は worktree の `.ndf/tmp/` に置き、git のディレクトリには置かない。
def test_deps_mark_lives_in_the_worktree_tmp_not_in_the_git_dir(main_repo: Path, run_git: Callable) -> None:
    from ndf.domains.worktree import deps

    wt = _prepared(main_repo, run_git)
    assert deps.mark_file(Git(wt)) == Path(os.path.realpath(wt)) / ".ndf" / "tmp" / "ndf-deps"
    assert deps.mark_file(Git(wt)).is_file()
    assert Git(wt).run("status", "--porcelain") == ""
    assert not list((main_repo / ".git").rglob("ndf-deps"))
    assert deps.prepare(wt, if_unprepared=True).skipped


# 目印の保存先はブランチの中身が決められるので、リンクをたどって worktree の外へ書かない。
@pytest.mark.parametrize("linked", [".ndf/tmp", ".ndf/tmp/ndf-deps"])
def test_deps_mark_is_not_written_through_a_symlink(main_repo: Path, run_git: Callable, tmp_path: Path, linked: str) -> None:
    from ndf.domains.worktree import deps

    wt = _prepared(main_repo, run_git)
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "ndf-deps").write_text("keep", encoding="utf-8")
    target = wt / linked
    if target.is_dir():
        shutil.rmtree(target)
        target.symlink_to(outside)
    else:
        target.unlink()
        target.symlink_to(outside / "ndf-deps")
    with pytest.raises(deps.DepsError):
        deps.prepare(wt)
    assert (outside / "ndf-deps").read_text(encoding="utf-8") == "keep"
    assert sorted(p.name for p in outside.iterdir()) == ["ndf-deps"]


def _evacuate(main_repo: Path, wt: Path):
    from ndf.domains.worktree import trash

    return trash.evacuate(Git(main_repo), wt, "feat/mark", Git(wt).rev_parse("HEAD"))


# 目印と NDF が置いた `.gitignore` は退避せずに捨てる。
def test_evacuate_drops_the_deps_mark_without_keeping_it(main_repo: Path, run_git: Callable) -> None:
    wt = _prepared(main_repo, run_git)
    got = _evacuate(main_repo, wt)
    assert (got.dest, got.moved) == (None, ())
    assert not (wt / ".ndf" / "tmp").exists()
    run_git(main_repo, "worktree", "remove", str(wt))


# `.ndf/` に追跡するファイルが無い worktree では、空になった `.ndf/` も残さない。
def test_evacuate_leaves_no_empty_ndf_folder(main_repo: Path) -> None:
    from ndf.domains.worktree import deps

    wt = create.create(main_repo, "feat/bare").path
    Git(wt).run("rm", "-q", "-r", "--ignore-unmatch", ".ndf")
    deps.mark_file(Git(wt)).write_text("k", encoding="utf-8")
    got = _evacuate(main_repo, wt)
    assert got.dest is None and not (wt / ".ndf").exists()


# `.ndf/tmp/` のほかのファイルと、利用者が書いた `.gitignore` は退避する。
def test_evacuate_keeps_other_files_in_ndf_tmp(main_repo: Path, run_git: Callable) -> None:
    wt = _prepared(main_repo, run_git)
    (wt / ".ndf" / "tmp" / "junit.xml").write_text("<x/>", encoding="utf-8")
    (wt / ".ndf" / "tmp" / ".gitignore").write_text("*\n!keep\n", encoding="utf-8")
    got = _evacuate(main_repo, wt)
    assert got.dest is not None
    assert (got.dest / ".ndf" / "tmp" / "junit.xml").is_file()
    assert (got.dest / ".ndf" / "tmp" / ".gitignore").is_file()
    assert not (got.dest / ".ndf" / "tmp" / "ndf-deps").exists()


# `.ndf/tmp` がリンクなら、その先のファイルを消さない。
def test_evacuate_does_not_delete_through_a_symlinked_tmp(main_repo: Path, tmp_path: Path) -> None:
    wt = create.create(main_repo, "feat/link").path
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "ndf-deps").write_text("keep", encoding="utf-8")
    (outside / ".gitignore").write_text("*\n", encoding="utf-8")
    (wt / ".ndf").mkdir(exist_ok=True)
    (wt / ".ndf" / "tmp").symlink_to(outside)
    _evacuate(main_repo, wt)
    assert sorted(p.name for p in outside.iterdir()) == [".gitignore", "ndf-deps"]
