"""保存先の表（`locations`・`ndf-files`）と、表からパスを求めて用意する `core.places` を確かめる（#4243）。"""

from __future__ import annotations

import json
import functools
import os
import re
import stat
import subprocess
from pathlib import Path, PurePosixPath

import git_sandbox
import pytest

from ndf import cli, identity
from ndf.adapters import git
from ndf.checks import spec_model
from ndf.contracts import facts
from ndf.core import durable, places
from ndf.core.converge import location
from ndf.core.plan import queue_run
from ndf.domains.backlog import depth
from ndf.domains.backlog import state as backlog_state
from ndf.domains.crossrefactor import workspace
from ndf.domains.hooks import strict
from ndf.domains.project import check
from ndf.domains.records import mvv
from ndf.domains.worktree import allocations, mainlock
from ndf.domains.worktree import create as worktree_create
from ndf.domains.worktree import repo as worktree_repo
from ndf.progress import command
from ndf.progress.gate import finishing

LOCATIONS = "locations"
FILES = "ndf-files"
# パスを数え始める場所: 今の worktree の根・メインディレクトリの根・状態の保存先・設定の保存先・環境変数の値
ROOTS = {"repo", "main", "state", "config", "env"}
CLASSES = {"settings", "shared", "machine", "scratch"}


@pytest.fixture(autouse=True)
def _isolated(tmp_path, monkeypatch):
    git_sandbox.isolate_git(tmp_path, monkeypatch)
    for row in facts.rows(LOCATIONS):
        if "env" in row:
            monkeypatch.delenv(row["env"], raising=False)
    places.forget()
    yield
    places.forget()


def _repo(path: Path, *init: str) -> Path:
    """コミットを 1 つ持つリポジトリを作り、実体のパスを返す。"""
    path.mkdir(parents=True)
    git_sandbox.sh(path, "init", "-q", "-b", "main", *init)
    git_sandbox.sh(path, "commit", "-q", "--allow-empty", "-m", "init")
    return path.resolve()


def _linked(main: Path, path: Path) -> Path:
    git_sandbox.sh(main, "worktree", "add", "-q", "-b", path.name, str(path))
    return path.resolve()


def _sub(path: Path) -> Path:
    below = path / "a" / "b"
    below.mkdir(parents=True)
    return below


def test_main_row_from_a_linked_worktree_is_under_the_main_directory(tmp_path):
    main = _repo(tmp_path / "main")
    linked = _linked(main, tmp_path / "linked")
    for cwd in (main, _sub(main), linked, _sub(linked)):
        assert places.resolve("ndf-var", cwd) == main / ".ndf" / "var", cwd


def test_main_row_of_a_separate_git_dir_and_a_submodule_is_under_the_main_directory(tmp_path):
    separate = _repo(tmp_path / "separate", f"--separate-git-dir={tmp_path / 'separate.git'}")
    child = _repo(tmp_path / "child")
    parent = _repo(tmp_path / "parent")
    git_sandbox.sh(parent, "-c", "protocol.file.allow=always", "submodule", "add", "-q", str(child), "mod")
    module = parent / "mod"
    for cwd, main in ((separate, separate), (_sub(separate), separate), (module, module), (_sub(module), module)):
        assert places.resolve("ndf-var", cwd) == main / ".ndf" / "var", cwd
    # linked worktree: サブモジュールと、core.worktree を設定した --separate-git-dir
    of_module = _linked(module, tmp_path / "of-module")
    git_sandbox.sh(separate, "config", "core.worktree", str(separate))
    of_separate = _linked(separate, tmp_path / "of-separate")
    assert places.resolve("ndf-var", of_module) == module / ".ndf" / "var"
    assert places.resolve("ndf-var", of_separate) == separate / ".ndf" / "var"


def test_repo_row_is_under_the_worktree_it_is_asked_from(tmp_path):
    main = _repo(tmp_path / "main")
    linked = _linked(main, tmp_path / "linked")
    assert places.resolve("ndf-tmp", _sub(linked)) == linked / ".ndf" / "tmp"
    assert places.resolve("ndf-tmp", _sub(main)) == main / ".ndf" / "tmp"
    assert not (main / ".ndf").exists() and not (linked / ".ndf").exists()


def test_notes_are_shared_in_the_main_directory_and_tmp_stays_in_each_worktree(tmp_path):
    main = _repo(tmp_path / "main")
    linked = _linked(main, tmp_path / "linked")
    assert places.resolve("ndf-notes", _sub(linked)) == main / ".ndf" / "notes"
    assert places.resolve("ndf-tmp", linked) == linked / ".ndf" / "tmp"


def _stops(kind: str, call) -> places.PlaceError:
    with pytest.raises(places.PlaceError) as stopped:
        call()
    assert stopped.value.kind == kind, stopped.value.detail
    return stopped.value


def test_outside_a_repository_and_in_bare_repositories_no_path_is_guessed(tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    bare = tmp_path / "bare.git"
    git_sandbox.sh(tmp_path, "init", "-q", "--bare", "-b", "main", str(bare))
    _stops("precondition", lambda: places.resolve("ndf-tmp", outside))
    _stops("precondition", lambda: places.resolve("ndf-var", outside))
    _stops("precondition", lambda: places.resolve("ndf-var", bare))
    _stops("precondition", lambda: places.resolve("ndf-var", tmp_path / "missing"))


@pytest.mark.parametrize("name", ["bare.git", "project/.git"])
def test_linked_worktree_of_a_bare_repository_has_no_main_directory(tmp_path, name):
    source = _repo(tmp_path / "source")
    bare = tmp_path / name
    git_sandbox.sh(tmp_path, "clone", "-q", "--bare", str(source), str(bare))
    linked = _linked(bare, tmp_path / "linked")
    _stops("precondition", lambda: places.resolve("ndf-var", linked))
    assert places.resolve("ndf-tmp", linked) == linked / ".ndf" / "tmp"


def test_separate_git_dir_without_core_worktree_names_the_setting_that_helps(tmp_path):
    main = _repo(tmp_path / "separate", f"--separate-git-dir={tmp_path / 'separate.git'}")
    linked = _linked(main, tmp_path / "linked")
    assert "git config core.worktree" in _stops("precondition", lambda: places.main_dir(linked)).detail


def test_state_config_and_env_rows(tmp_path, monkeypatch):
    main = _repo(tmp_path / "main")
    monkeypatch.setenv("NDF_STATE_HOME", str(tmp_path / "home"))
    assert places.resolve("usage-log", main, {}) == tmp_path / "home" / "ndf" / "usage"
    assert places.resolve("state-root", main, {}) == tmp_path / "home" / "ndf"
    assert places.resolve("relay-copy", main, {"CLAUDE_CONFIG_DIR": str(tmp_path / "cfg")}) == tmp_path / "cfg" / "ndf"
    assert places.resolve("organizer", main, {"NDF_ORGANIZER_DIR": str(tmp_path / "org")}) == tmp_path / "org"
    assert "NDF_ORGANIZER_DIR" in _stops("precondition", lambda: places.resolve("organizer", main, {})).detail


@pytest.mark.parametrize("name,env", [("backlog-state", "NDF_UPKEEP_STATE_DIR"), ("cross-work", "NDF_WORKTREE_BASE")])
def test_environment_variable_wins_over_the_table_and_empty_does_not(tmp_path, name, env):
    main = _repo(tmp_path / "main")
    elsewhere = tmp_path / "elsewhere"
    assert places.resolve(name, tmp_path / "no-git", {env: str(elsewhere)}) == elsewhere
    assert places.resolve(name, main, {env: ""}) == main / places.relpath(name)
    assert places.prepare(name, main, {env: str(elsewhere)}) == elsewhere
    # 利用者が指定した位置には `.gitignore` を書かず、親の保存先も作らない
    assert list(elsewhere.iterdir()) == [] and not (main / ".ndf").exists()


def test_unknown_names_are_invalid(tmp_path):
    for call in (
        lambda: places.resolve("nowhere", tmp_path),
        lambda: places.prepare("nowhere", tmp_path),
        lambda: places.file_path("nowhere", tmp_path),
        lambda: places.prepare_file("nowhere", tmp_path),
        lambda: places.settings_path("nowhere", tmp_path),
        lambda: places.relpath("nowhere"),
        lambda: places.file_relpath("nowhere"),
    ):
        _stops("invalid", call)


@pytest.mark.parametrize("separate", [False, True])
def test_git_is_started_once_in_the_main_directory_and_twice_from_a_linked_worktree(tmp_path, monkeypatch, separate):
    main = _repo(tmp_path / "main", *([f"--separate-git-dir={tmp_path / 'main.git'}"] if separate else []))
    git_sandbox.sh(main, "config", "core.worktree", str(main))
    linked = _linked(main, tmp_path / "linked")
    places.forget()
    started: list[list[str]] = []
    real = subprocess.run

    def counted(args, **kwargs):
        started.append(args)
        return real(args, **kwargs)

    monkeypatch.setattr(subprocess, "run", counted)

    def starts(cwd: Path) -> int:
        before = len(started)
        places.resolve("ndf-var", cwd)
        places.resolve("ndf-var", cwd)
        places.common_dir(cwd)
        return len(started) - before

    assert starts(main) == 1
    places.forget()
    # 共通ディレクトリの名前が `.git` でなければ、候補を git に問う 1 回が足される
    assert starts(linked) == (3 if separate else 2)
    assert starts(linked) == 0
    places.forget()
    assert starts(main) == 1


def _add_all(top: Path) -> list[str]:
    """`git add -A` で入るパス。"""
    git_sandbox.sh(top, "add", "-A")
    return git_sandbox.sh(top, "diff", "--cached", "--name-only").splitlines()


def _fill(folder: Path) -> None:
    (folder / "x.txt").write_text("x", encoding="utf-8")


UNTRACKED_HERE = [r["id"] for r in facts.rows(LOCATIONS) if r["root"] in {"repo", "main"} and not r["tracked"]]


@pytest.mark.parametrize("name", UNTRACKED_HERE)
def test_prepared_untracked_folders_are_not_added_in_the_main_directory_nor_a_linked_worktree(tmp_path, name):
    main = _repo(tmp_path / "main")
    linked = _linked(main, tmp_path / "linked")
    for cwd in (main, linked):
        folder = places.prepare(name, cwd)
        assert folder == places.resolve(name, cwd)
        _fill(folder)
    for top in (main, linked):
        assert _add_all(top) == [], top


def test_prepare_does_not_rewrite_an_existing_gitignore(tmp_path):
    main = _repo(tmp_path / "main")
    folder = main / ".ndf" / "notes"
    folder.mkdir(parents=True)
    (folder / ".gitignore").write_text("*.log\n", encoding="utf-8")
    places.prepare("ndf-notes", main)
    assert (folder / ".gitignore").read_text(encoding="utf-8") == "*.log\n"
    fresh = places.prepare("ndf-tmp", main)
    assert (fresh / ".gitignore").read_text(encoding="utf-8") == "*\n"
    assert sorted(p.name for p in fresh.iterdir()) == [".gitignore"]


def test_ignored_by_children_use_the_parent_gitignore_and_private_folders_are_owner_only(tmp_path):
    main = _repo(tmp_path / "main")
    trash = main / ".ndf" / "var" / "worktree-trash"
    trash.mkdir(parents=True)
    trash.chmod(0o755)
    for name in ("ndf-state", "worktree-trash"):
        child = places.prepare(name, main)
        assert child.is_dir() and not (child / ".gitignore").exists()
    assert (main / ".ndf" / "var" / ".gitignore").read_text(encoding="utf-8") == "*\n"
    assert stat.S_IMODE(trash.stat().st_mode) == 0o700
    assert _add_all(main) == []


def test_tracked_folders_get_no_gitignore(tmp_path):
    main = _repo(tmp_path / "main")
    assert not (places.prepare("ndf", main) / ".gitignore").exists()


def test_gitignore_of_the_worktrees_folder_does_not_reach_into_a_worktree(tmp_path):
    main = _repo(tmp_path / "main")
    linked = _linked(main, places.prepare("worktrees", main) / "feature")
    (linked / "new.txt").write_text("x", encoding="utf-8")
    assert _add_all(linked) == ["new.txt"]
    assert _add_all(main) == []


def test_a_folder_that_cannot_ignore_itself_is_not_left_behind(tmp_path, monkeypatch):
    main = _repo(tmp_path / "main")

    def refuse(source, target):
        raise PermissionError("書けない")

    monkeypatch.setattr(os, "replace", refuse)
    stopped = _stops("precondition", lambda: places.prepare("ndf-notes", main))
    assert stopped.paths == (main / ".ndf" / "notes",)
    assert not (main / ".ndf" / "notes").exists()


def test_a_folder_that_cannot_be_made_stops(tmp_path):
    main = _repo(tmp_path / "main")
    (main / ".ndf").write_text("ファイル", encoding="utf-8")
    _stops("precondition", lambda: places.prepare("ndf-notes", main))


@pytest.mark.parametrize("before", [None, "sprints/\nloop/\n", "sprints/"])
def test_prepare_file_adds_the_ignore_line_once_and_keeps_the_others(tmp_path, before):
    main = _repo(tmp_path / "main")
    linked = _linked(main, tmp_path / "linked")
    ignore = main / ".ndf" / ".gitignore"
    if before is not None:
        ignore.parent.mkdir()
        ignore.write_text(before, encoding="utf-8")
    for cwd in (linked, main):
        path = places.prepare_file("worktree-local", cwd)
        assert path == main / ".ndf" / "worktree.local.json" and not path.exists()
    lines = ignore.read_text(encoding="utf-8").splitlines()
    assert lines == [*(before or "").splitlines(), "worktree.local.json"]
    path.write_text("{}", encoding="utf-8")
    assert _add_all(main) == [".ndf/.gitignore"]


def test_prepare_file_does_not_write_through_a_symlinked_gitignore(tmp_path):
    main = _repo(tmp_path / "main")
    outside = tmp_path / "outside.txt"
    outside.write_text("keep\n", encoding="utf-8")
    (main / ".ndf").mkdir()
    (main / ".ndf" / ".gitignore").symlink_to(outside)
    _stops("precondition", lambda: places.prepare_file("worktree-local", main))
    assert outside.read_text(encoding="utf-8") == "keep\n"


def test_prepare_file_of_an_untracked_or_tracked_row_adds_no_line(tmp_path):
    main = _repo(tmp_path / "main")
    registry = places.prepare_file("worktree-registry", main)
    assert registry == main / ".ndf" / "var" / "worktree-registry.json"
    assert (registry.parent / ".gitignore").read_text(encoding="utf-8") == "*\n"
    places.prepare_file("worktree", main)
    assert not (main / ".ndf" / ".gitignore").exists()


def test_settings_are_read_from_the_main_directory_only_for_rows_whose_keys_are_all_main_keys(tmp_path, monkeypatch):
    main = _repo(tmp_path / "main")
    linked = _linked(main, tmp_path / "linked")
    assert places.settings_path("worktree", linked) == main / ".ndf" / "worktree.json"
    assert places.settings_path("release", linked) == linked / ".ndf" / "release.json"
    # 一部のキーだけが main_keys の行（`project`）は、作業場所のファイルのまま
    assert places.settings_path("project", linked) == linked / ".ndf" / "project.json"
    assert places.file_path("worktree", linked) == linked / ".ndf" / "worktree.json"
    assert places.file_relpath("worktree") == ".ndf/worktree.json"
    real = facts.row

    def one_key_less(table: str, row: str) -> dict:
        found = dict(real(table, row))
        if (table, row) == (FILES, "worktree"):
            found["main_keys"] = found["main_keys"][1:]
        return found

    monkeypatch.setattr(facts, "row", one_key_less)
    assert places.settings_path("worktree", linked) == linked / ".ndf" / "worktree.json"


def _rows() -> dict[str, dict]:
    return {r["id"]: r for r in facts.rows(LOCATIONS)}


def test_roots_are_only_the_five_kinds_and_none_points_into_git():
    for row in _rows().values():
        assert row["root"] in ROOTS, row["id"]
        assert ".git" not in PurePosixPath(row["path"]).parts, row["id"]


def test_new_rows_are_found_where_the_design_puts_them():
    rows = _rows()
    expected = {
        "ndf-main": ("main", ".ndf"),
        "ndf-notes": ("main", ".ndf/notes"),
        "ndf-parallel": ("main", ".ndf/parallel"),
        "worktrees": ("main", ".worktrees"),
        "ndf-var": ("main", ".ndf/var"),
        "ndf-state": ("main", ".ndf/var/state"),
        "ndf-locks": ("main", ".ndf/var/locks"),
        "worktree-trash": ("main", ".ndf/var/worktree-trash"),
        "release-record": ("main", ".ndf/var/release-record"),
        "base-check": ("main", ".ndf/var/base-check"),
        "cross-work": ("main", ".ndf/var/work"),
        "cross-refactoring": ("repo", ".cross_refactoring"),
        "testenv-evidence": ("repo", ".ndf-evidence"),
    }
    assert {i: (rows[i]["root"], rows[i]["path"]) for i in expected} == expected
    assert "ndf-sprints" not in rows
    assert rows["cross-work"]["env"] == "NDF_WORKTREE_BASE"


def test_every_untracked_location_in_the_repository_has_a_class():
    for row in _rows().values():
        if "class" in row:
            assert row["class"] in CLASSES and row["root"] in {"repo", "main"}, row["id"]
        elif row["root"] in {"repo", "main"}:
            assert row["tracked"], row["id"]


def test_ignored_by_points_to_an_untracked_parent_that_ignores_itself():
    rows = _rows()
    children = [r for r in rows.values() if "ignored_by" in r]
    assert {r["id"] for r in children} == {"ndf-state", "ndf-locks", "worktree-trash", "release-record", "cross-work", "base-check"}
    for row in children:
        parent = rows[row["ignored_by"]]
        assert "ignored_by" not in parent and not parent["tracked"], row["id"]
        assert PurePosixPath(row["path"]).is_relative_to(parent["path"]), row["id"]
    assert [r["id"] for r in rows.values() if r.get("private")] == ["worktree-trash"]


def test_every_file_row_points_to_a_location():
    rows = _rows()
    assert {r["location"] for r in facts.rows(FILES)} <= set(rows)
    files = {r["id"]: (r["location"], r["path"]) for r in facts.rows(FILES)}
    assert files["worktree-local"] == ("ndf-main", "worktree.local.json")
    assert files["worktree-registry"] == ("ndf-var", "worktree-registry.json")
    assert files["notes"][0] == "ndf-notes"
    assert "sprint" not in files


def test_worktree_settings_are_declared_as_main_keys_and_release_is_not():
    main = facts.column(FILES, "main_keys")
    assert set(main["worktree"]) == set(facts.value(FILES, "worktree", "keys"))
    assert "release" not in main


def test_settings_in_the_main_directory_stay_in_the_settings_contract():
    # 行 worktree-local の保存先を ndf-main にしても、設定の規約（生成する文書とスキーマの検査）に残る
    model = spec_model.load(spec_model.contracts.contracts_dir().parent)
    assert {"worktree", "worktree-local"} <= {d.id for d in model.ndf_settings}


# --- 呼び出し元（どれもメインディレクトリを `places` と同じ定義で求める。#4243-2） ---


def _layouts(tmp_path: Path) -> list[tuple[Path, Path]]:
    """（打つ場所, そのリポジトリのメインディレクトリ）の組。通常・`--separate-git-dir`・サブモジュールと、それぞれの linked worktree。"""
    plain = _repo(tmp_path / "plain")
    separate = _repo(tmp_path / "separate", f"--separate-git-dir={tmp_path / 'separate.git'}")
    child = _repo(tmp_path / "child")
    parent = _repo(tmp_path / "parent")
    git_sandbox.sh(parent, "-c", "protocol.file.allow=always", "submodule", "add", "-q", str(child), "mod")
    module = parent / "mod"
    of_plain = _linked(plain, tmp_path / "of-plain")
    of_module = _linked(module, tmp_path / "of-module")
    git_sandbox.sh(separate, "config", "core.worktree", str(separate))
    of_separate = _linked(separate, tmp_path / "of-separate")
    return [
        (plain, plain),
        (of_plain, plain),
        (separate, separate),
        (of_separate, separate),
        (module, module),
        (of_module, module),
    ]


def test_callers_find_the_same_main_directory_in_every_layout(tmp_path):
    for cwd, main in _layouts(tmp_path):
        assert strict.main_dir_of(cwd) == main, cwd
        assert mvv.repo_key(cwd) == str(main), cwd
        assert queue_run.stable_dir(cwd) == main, cwd
        assert location.work_root(git.Git(cwd), "rf1") == main / ".ndf" / "var" / "work" / "rf1", cwd
        assert backlog_state.state_dir(cwd, "o/r") == main / ".ndf" / "backlog" / "state" / "o__r", cwd
        assert depth.ndf_settings_path(cwd) == cwd / ".ndf" / "backlog.json", cwd
        found = worktree_repo.locate(git.Git(cwd))
        assert (found.main_dir, found.top, found.in_worktree) == (main, cwd, cwd != main), cwd
        assert check.repo_dirs(cwd)[1:] == (main, places.common_dir(cwd)), cwd


def test_callers_read_the_remote_name_of_the_main_directory_in_every_layout(tmp_path):
    for index, (cwd, main) in enumerate(_layouts(tmp_path)):
        name = f"up{index}"
        (main / ".ndf").mkdir(exist_ok=True)
        (main / ".ndf" / "worktree.json").write_text(f'{{"version": 1, "remote": "{name}"}}', encoding="utf-8")
        git_sandbox.sh(main, "config", f"remote.{name}.url", f"https://github.com/o/{name}.git")
        places.forget()
        assert git.Git(cwd).remote() == name, cwd
        assert strict.slug_of_url(strict._remote_url(cwd)) == f"o/{name}", cwd


@pytest.mark.parametrize("name", ["plain", "with space", "a # b ; c", 'quote"d', "back\\slash"])
def test_the_hook_reads_core_worktree_as_git_writes_it(tmp_path, name):
    main = _repo(tmp_path / name, f"--separate-git-dir={tmp_path / 'separate.git'}")
    git_sandbox.sh(main, "config", "core.worktree", str(main))
    assert strict.main_dir_of(_linked(main, tmp_path / "linked")) == main


def test_callers_do_not_guess_when_the_main_directory_cannot_be_found(tmp_path):
    separate = _repo(tmp_path / "separate", f"--separate-git-dir={tmp_path / 'separate.git'}")
    linked = _linked(separate, tmp_path / "linked")
    assert strict.main_dir_of(linked) is None
    assert strict._remote_url(linked) is None
    with pytest.raises(git.GitError):
        git.Git(linked).remote()
    with pytest.raises(git.GitError):
        worktree_repo.locate(git.Git(linked))
    with pytest.raises(mvv.MvvError):
        mvv.repo_key(linked)
    with pytest.raises(check.CheckError):
        check.repo_dirs(linked)
    _stops("precondition", lambda: location.work_root(git.Git(linked), "rf1"))
    # リモートがあっても、識別をパスへ代えずに止まる
    git_sandbox.sh(separate, "remote", "add", "origin", "https://example.invalid/o/r.git")
    assert "git config core.worktree" in _stops("precondition", lambda: command.repo_id(linked)).detail
    with pytest.raises(backlog_state.StateError):
        backlog_state.state_dir(linked, "o/r")


def test_repo_id_without_a_remote_is_the_parent_of_the_common_directory(tmp_path):
    (tmp_path / "store").mkdir()
    separate = _repo(tmp_path / "separate", f"--separate-git-dir={tmp_path / 'store' / 'separate.git'}")
    plain = _repo(tmp_path / "plain")
    assert command.repo_id(_sub(separate)) == str(tmp_path.resolve() / "store")
    assert command.repo_id(_linked(plain, tmp_path / "linked")) == str(plain)
    git_sandbox.sh(plain, "remote", "add", "origin", "https://user:secret@example.invalid/o/r.git")
    assert command.repo_id(plain) == "https://example.invalid/o/r.git"
    outside = tmp_path / "outside"
    outside.mkdir()
    _stops("precondition", lambda: command.repo_id(outside))


def _places_path(capsys, last_result, *args: str) -> tuple[int, dict]:
    """`ndf places path` を打ち、終了コードと結果 JSON を返す。"""
    code = cli.main(["places", "path", *args])
    return code, last_result(capsys.readouterr().out)


def test_places_path_returns_the_absolute_path_without_making_the_folder(tmp_path, capsys, last_result):
    main = _repo(tmp_path / "main")
    linked = _linked(main, tmp_path / "linked")
    code, report = _places_path(capsys, last_result, "ndf-notes", "--cwd", str(_sub(linked)))
    assert (code, report["tool"], report["status"]) == (0, "places", "ok")
    assert report["outputs"] == {"id": "ndf-notes", "path": str(main / ".ndf" / "notes")}
    assert not (main / ".ndf").exists()


def test_places_path_prepare_ignores_the_folder_before_returning_it(tmp_path, monkeypatch, capsys, last_result):
    main = _repo(tmp_path / "main")
    monkeypatch.chdir(main)
    code, report = _places_path(capsys, last_result, "ndf-notes", "--prepare")
    assert (code, report["status"]) == (0, "ok")
    assert report["outputs"]["path"] == str(main / ".ndf" / "notes")
    assert (main / ".ndf" / "notes" / ".gitignore").read_text(encoding="utf-8") == "*\n"


def test_places_path_of_an_unknown_name_exits_with_2(tmp_path, capsys, last_result):
    main = _repo(tmp_path / "main")
    code, report = _places_path(capsys, last_result, "no-such-place", "--cwd", str(main))
    assert (code, report["status"], report["cause"]["kind"]) == (2, "stopped", "invalid")
    assert "outputs" not in report


def test_places_path_outside_a_repository_exits_with_3(tmp_path, capsys, last_result):
    outside = tmp_path / "outside"
    outside.mkdir()
    code, report = _places_path(capsys, last_result, "ndf-var", "--cwd", str(outside))
    assert (code, report["status"], report["cause"]["kind"]) == (3, "stopped", "precondition")
    assert "outputs" not in report


def test_places_path_names_the_paths_of_a_stop_in_the_cause(tmp_path, monkeypatch, capsys, last_result):
    main = _repo(tmp_path / "main")
    named, unnamed = tmp_path / "old", tmp_path / "new"

    def stop(name, cwd, env=None):
        raise places.PlaceError("precondition", f"{named} を移せない", (named, unnamed))

    monkeypatch.setattr(places, "resolve", stop)
    code, report = _places_path(capsys, last_result, "ndf-var", "--cwd", str(main))
    detail = report["cause"]["detail"]
    assert code == 3
    assert detail.count(str(named)) == 1 and str(unnamed) in detail


# --- 前のバージョンの記録の移し替え（#4244） ---------------------------------------------------------


def _old_records(main: Path) -> Path:
    """前のバージョンの保存先 `<共通ディレクトリ>/ndf/` の、`state/` と割り当て表。"""
    legacy = main / ".git" / "ndf"
    (legacy / "state").mkdir(parents=True)
    (legacy / "state" / "format.json").write_text('{"format": 2}\n', encoding="utf-8")
    (legacy / "state" / "note").write_text("old", encoding="utf-8")
    (legacy / "worktree-registry.json").write_text('{"assignments": []}', encoding="utf-8")
    return legacy


@pytest.mark.parametrize("first", ["ndf-var", "ndf-state", "worktree-trash", "release-record", "cross-work", "worktree-registry"])
def test_the_first_lookup_under_var_moves_the_records_of_the_previous_version(tmp_path, first):
    main = _repo(tmp_path / "main")
    legacy = _old_records(main)
    linked = _linked(main, tmp_path / "linked")
    if first == "worktree-registry":
        places.file_path(first, linked)
    else:
        places.resolve(first, linked)
    var = main / ".ndf" / "var"
    assert (var / "state" / "note").read_text(encoding="utf-8") == "old"
    assert (var / "worktree-registry.json").is_file() and (var / ".gitignore").read_text() == "*\n"
    assert sorted(os.listdir(legacy / "state")) == ["format.json"]
    assert not (legacy / "worktree-registry.json").exists()


def test_a_repository_without_old_records_gets_nothing_from_a_lookup(tmp_path):
    main = _repo(tmp_path / "main")
    places.resolve("ndf-state", main)
    places.resolve("ndf-notes", main)
    assert not (main / ".ndf").exists() and places.read_pair(main) is None


def test_a_row_outside_var_does_not_move_the_old_records(tmp_path):
    main = _repo(tmp_path / "main")
    legacy = _old_records(main)
    places.resolve("ndf-notes", main)
    assert (legacy / "state" / "note").is_file() and not (main / ".ndf" / "var").exists()


def test_read_pair_gives_the_old_and_new_state_paths_after_the_move(tmp_path):
    main = _repo(tmp_path / "main")
    _old_records(main)
    linked = _linked(main, tmp_path / "linked")
    pair = places.read_pair(linked)
    assert (pair.old, pair.new) == (str(main / ".git" / "ndf" / "state"), str(main / ".ndf" / "var" / "state"))
    assert places.legacy_pair(main) == pair


def test_read_pair_is_none_outside_git(tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    assert places.read_pair(outside) is None
    with pytest.raises(places.PlaceError):
        places.legacy_pair(outside)


def test_a_stopped_move_is_a_precondition_with_both_paths(tmp_path):
    main = _repo(tmp_path / "main")
    legacy = _old_records(main)
    other = main / ".ndf" / "var" / "worktree-registry.json"
    other.parent.mkdir(parents=True)
    other.write_text('{"assignments": [1]}', encoding="utf-8")
    for lookup in (places.read_pair, functools.partial(places.resolve, "ndf-state")):
        with pytest.raises(places.PlaceError) as caught:
            lookup(main)
        assert caught.value.kind == "precondition" and other in caught.value.paths
    assert (legacy / "worktree-registry.json").is_file()


# --- `.git/` の下に何も作らないことの通し（#4244） --------------------------------------------------


def _ndf_named_under_git(main: Path) -> list[str]:
    """`.git/` の下の、名前が `ndf` か `.ndf` で始まるもの（`.git/ndf`・`.git/ndf-*.lock`・git ディレクトリのマーカー）。"""
    return sorted(p.relative_to(main).as_posix() for p in (main / ".git").rglob("*") if p.name.startswith(("ndf", ".ndf")))


def _exclude_text(main: Path) -> str:
    exclude = main / ".git" / "info" / "exclude"
    return exclude.read_text(encoding="utf-8") if exclude.is_file() else ""


@pytest.mark.parametrize("from_linked", [False, True])
def test_a_sprint_a_worktree_and_a_work_place_create_nothing_under_git(tmp_path, monkeypatch, capsys, last_result, from_linked):
    monkeypatch.delenv("NDF_PROGRESS_DB", raising=False)
    main = _repo(tmp_path / "main")
    cwd = _linked(main, tmp_path / "linked") if from_linked else main
    excluded = _exclude_text(main)
    monkeypatch.chdir(cwd)

    assert finishing.main(["new", "s1", "--mode", "standard", "--issues", "9999"]) == 0
    sprint = last_result(capsys.readouterr().out)["metrics"]["machine_id"]
    output = tmp_path / "plan.json"
    # 要求と受け入れ条件の工程の出力は、メインディレクトリの要求仕様書のパスを持つ（#4735）
    doc = "issues/9999/requirements.md"
    (main / doc).parent.mkdir(parents=True)
    (main / doc).write_text("# 要求仕様書\n\n元の Issue: https://github.com/o/r/issues/9999\n", encoding="utf-8")
    output.write_text(json.dumps({"steps": [], "summary": "手で行った", "outputs": {"requirements_docs": [doc]}}), encoding="utf-8")
    assert finishing.main(["finish", sprint, "要求と受け入れ条件", "--output", str(output), "--reason", "通し"]) == 0
    (main / doc).unlink()  # テストが置いた入力。後の「未追跡のファイルが無い」の確かめに数えない
    (main / doc).parent.rmdir()
    (main / "issues").rmdir()
    worktree_create.create(main, "topic", start="main", git=git.Git(cwd))
    head = git.Git(cwd).rev_parse("HEAD")
    work = workspace.prepare(git.Git(cwd), 7, head, ["codex"])
    with mainlock.held(git.Git(cwd), timeout=0):
        pass
    registry = allocations.Allocations.of(git.Git(cwd))
    assert registry.acquire(str(cwd), "topic", "e1") is not None
    durable.release_store(command.store_root_of(cwd))

    assert _ndf_named_under_git(main) == []
    assert _exclude_text(main) == excluded
    var = main / ".ndf" / "var"
    records = [var / "state" / "progress.sqlite", var / "locks" / "main.lock", var / "worktree-registry.json"]
    assert [path for path in records if not path.is_file()] == []
    assert work.root.is_relative_to(var / "work")
    assert (main / ".worktrees" / "topic").is_dir()
    for top in (main, cwd):
        assert git_sandbox.sh(top, "status", "--porcelain", "--untracked-files=all") == ""


@pytest.mark.parametrize(
    "call",
    [
        lambda cwd: places.resolve("state-root", cwd),
        lambda cwd: places.resolve("ndf-var", cwd),
        lambda cwd: places.legacy_pair(cwd),
    ],
    ids=["state-row", "migration", "legacy-pair"],
)
def test_an_unreadable_identity_stops_as_a_precondition_with_its_message(tmp_path, monkeypatch, call):
    main = _repo(tmp_path / "main")

    def broken():
        raise identity.IdentityError("plugin.json を読めない: x", kind="config_broken", paths=(tmp_path / "x",))

    monkeypatch.setattr(identity, "load", broken)
    stopped = _stops("precondition", lambda: call(main))
    assert stopped.detail == str(stopped) == "plugin.json を読めない: x"
    # 元の例外の kind と paths は引き継がず、元の例外は連鎖に出さない
    assert stopped.paths == ()
    assert stopped.__cause__ is None and stopped.__suppress_context__


@pytest.mark.parametrize("url", ["git@example.invalid:o/r.git", "https://example.invalid/o/r.git", "/srv/o/r"])
def test_without_userinfo_keeps_urls_without_credentials(url):
    assert places._without_userinfo(url) == url


def test_checkout_id_is_published_whole_and_a_partial_file_is_not_an_id(tmp_path):
    main = _repo(tmp_path / "r")
    made = places.checkout_id(main)
    assert re.fullmatch(r"[0-9a-f]{32}", made) and places.read_checkout_id(main) == made
    assert [p.name for p in places.file_path(places.CHECKOUT_ID, main).parent.glob(".checkout-id.*")] == []
    places.file_path(places.CHECKOUT_ID, main).write_text("", encoding="utf-8")  # 作りかけの空のファイル
    _stops("precondition", lambda: places.read_checkout_id(main))


def test_repo_ids_reads_the_remote_once_for_the_identity_and_the_github_repository(tmp_path):
    main = _repo(tmp_path / "r")
    git_sandbox.sh(main, "remote", "add", "origin", "https://user:token@github.com/o/r.git")
    assert places.repo_ids(main) == ("https://github.com/o/r.git", "o/r")
    assert places.repo_id(main) == "https://github.com/o/r.git"
