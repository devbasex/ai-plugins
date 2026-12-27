"""保存先の表（`locations`・`ndf-files`）と、表からパスを求めて用意する `core.places` を確かめる（#4243）。"""

from __future__ import annotations

import functools
import os
import stat
import subprocess
from pathlib import Path, PurePosixPath

import git_sandbox
import pytest

from ndf import cli, identity
from ndf.adapters import git
from ndf.checks import spec_model
from ndf.contracts import facts
from ndf.core import places
from ndf.domains.hooks import maindir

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


def test_run_records_are_shared_in_the_main_directory_and_tmp_stays_in_each_worktree(tmp_path):
    main = _repo(tmp_path / "main")
    linked = _linked(main, tmp_path / "linked")
    assert places.resolve("ndf-run", _sub(linked)) == main / ".ndf" / "run"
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
    assert places.resolve("issue-request", main, {"NDF_ISSUE_REQUEST_FILE": str(tmp_path / "req")}) == tmp_path / "req"
    assert "NDF_ISSUE_REQUEST_FILE" in _stops("precondition", lambda: places.resolve("issue-request", main, {})).detail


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
    folder = main / ".ndf" / "run"
    folder.mkdir(parents=True)
    (folder / ".gitignore").write_text("*.log\n", encoding="utf-8")
    places.prepare("ndf-run", main)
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
    stopped = _stops("precondition", lambda: places.prepare("ndf-run", main))
    assert stopped.paths == (main / ".ndf" / "run",)
    assert not (main / ".ndf" / "run").exists()


def test_a_folder_that_cannot_be_made_stops(tmp_path):
    main = _repo(tmp_path / "main")
    (main / ".ndf").write_text("ファイル", encoding="utf-8")
    _stops("precondition", lambda: places.prepare("ndf-run", main))


@pytest.mark.parametrize("row", ["scoped-settings-local", "worktree-local"])
@pytest.mark.parametrize("before", [None, "mine\n", "mine"])
@pytest.mark.parametrize("place", ["main", "linked"])
def test_prepare_file_ignores_the_personal_file_without_changing_a_tracked_file(tmp_path, row, before, place):
    """メインディレクトリからでも `ndf worktree` の作業場所からでも、Git が追うファイルを変えずに無視させる（#7394）。"""
    main = _repo(tmp_path / "main")
    linked = _linked(main, tmp_path / "linked")
    ignore, exclude = main / ".ndf" / ".gitignore", main / ".git" / "info" / "exclude"
    ignore.parent.mkdir()
    ignore.write_text("sprints/\n", encoding="utf-8")
    git_sandbox.sh(main, "add", "-A")
    git_sandbox.sh(main, "commit", "-q", "-m", "ignore")
    exclude.unlink(missing_ok=True)
    if before is not None:
        exclude.parent.mkdir(exist_ok=True)
        exclude.write_text(before, encoding="utf-8")
    for _ in range(2):
        path = places.prepare_file(row, {"main": main, "linked": linked}[place])
        assert path == main / places.file_relpath(row) and not path.exists()
    assert exclude.read_text(encoding="utf-8").splitlines() == [*(before or "").splitlines(), f"/{places.file_relpath(row)}"]
    path.write_text("{}", encoding="utf-8")
    assert _add_all(main) == []
    assert git_sandbox.sh(main, "status", "--porcelain") == ""


def test_prepare_file_does_not_write_through_a_symlinked_exclude(tmp_path):
    main = _repo(tmp_path / "main")
    outside = tmp_path / "outside.txt"
    outside.write_text("keep\n", encoding="utf-8")
    exclude = main / ".git" / "info" / "exclude"
    exclude.parent.mkdir(exist_ok=True)
    exclude.unlink(missing_ok=True)
    exclude.symlink_to(outside)
    _stops("precondition", lambda: places.prepare_file("worktree-local", main))
    assert outside.read_text(encoding="utf-8") == "keep\n"


def test_prepare_file_of_an_untracked_or_tracked_row_adds_no_line(tmp_path):
    main = _repo(tmp_path / "main")
    registry = places.prepare_file("worktree-registry", main)
    assert registry == main / ".ndf" / "var" / "worktree-registry.json"
    assert (registry.parent / ".gitignore").read_text(encoding="utf-8") == "*\n"
    places.prepare_file("worktree", main)
    assert not (main / ".ndf" / ".gitignore").exists()
    exclude = main / ".git" / "info" / "exclude"
    assert not exclude.exists() or "/.ndf/" not in exclude.read_text(encoding="utf-8")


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
        "ndf-run": ("main", ".ndf/run"),
        "worktrees": ("main", ".worktrees"),
        "ndf-var": ("main", ".ndf/var"),
        "ndf-state": ("main", ".ndf/var/state"),
        "ndf-locks": ("main", ".ndf/var/locks"),
        "worktree-trash": ("main", ".ndf/var/worktree-trash"),
        "release-record": ("main", ".ndf/var/release-record"),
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
    assert {r["id"] for r in children} == {"ndf-state", "ndf-locks", "worktree-trash", "release-record", "uv-cache", "cross-work"}
    for row in children:
        parent = rows[row["ignored_by"]]
        assert "ignored_by" not in parent and not parent["tracked"], row["id"]
        assert PurePosixPath(row["path"]).is_relative_to(parent["path"]), row["id"]
    assert [r["id"] for r in rows.values() if r.get("private")] == ["worktree-trash", "ndf-ask"]


def test_every_file_row_points_to_a_location():
    rows = _rows()
    assert {r["location"] for r in facts.rows(FILES)} <= set(rows)
    files = {r["id"]: (r["location"], r["path"]) for r in facts.rows(FILES)}
    assert files["worktree-local"] == ("ndf-main", "worktree.local.json")
    assert files["worktree-registry"] == ("ndf-var", "worktree-registry.json")
    assert files["run-record"][0] == "ndf-run"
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


def test_callers_read_the_remote_name_of_the_main_directory_in_every_layout(tmp_path):
    for index, (cwd, main) in enumerate(_layouts(tmp_path)):
        name = f"up{index}"
        (main / ".ndf").mkdir(exist_ok=True)
        (main / ".ndf" / "worktree.json").write_text(f'{{"version": 1, "remote": "{name}"}}', encoding="utf-8")
        git_sandbox.sh(main, "config", f"remote.{name}.url", f"https://github.com/o/{name}.git")
        places.forget()
        assert git.Git(cwd).remote() == name, cwd


@pytest.mark.parametrize("name", ["plain", "with space", "a # b ; c", 'quote"d', "back\\slash"])
def test_the_hook_reads_core_worktree_as_git_writes_it(tmp_path, name):
    main = _repo(tmp_path / name, f"--separate-git-dir={tmp_path / 'separate.git'}")
    git_sandbox.sh(main, "config", "core.worktree", str(main))
    assert maindir.main_dir_of(_linked(main, tmp_path / "linked")) == main


def _places_path(capsys, last_result, *args: str) -> tuple[int, dict]:
    """`ndf places path` を打ち、終了コードと結果 JSON を返す。"""
    code = cli.main(["places", "path", *args])
    return code, last_result(capsys.readouterr().out)


def test_places_path_returns_the_absolute_path_without_making_the_folder(tmp_path, capsys, last_result):
    main = _repo(tmp_path / "main")
    linked = _linked(main, tmp_path / "linked")
    code, report = _places_path(capsys, last_result, "ndf-run", "--cwd", str(_sub(linked)))
    assert (code, report["tool"], report["status"]) == (0, "places", "ok")
    assert report["outputs"] == {"id": "ndf-run", "path": str(main / ".ndf" / "run")}
    assert not (main / ".ndf").exists()


def test_places_path_prepare_ignores_the_folder_before_returning_it(tmp_path, monkeypatch, capsys, last_result):
    main = _repo(tmp_path / "main")
    monkeypatch.chdir(main)
    code, report = _places_path(capsys, last_result, "ndf-run", "--prepare")
    assert (code, report["status"]) == (0, "ok")
    assert report["outputs"]["path"] == str(main / ".ndf" / "run")
    assert (main / ".ndf" / "run" / ".gitignore").read_text(encoding="utf-8") == "*\n"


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
    places.resolve("ndf-run", main)
    assert not (main / ".ndf").exists() and places.read_pair(main) is None


def test_a_row_outside_var_does_not_move_the_old_records(tmp_path):
    main = _repo(tmp_path / "main")
    legacy = _old_records(main)
    places.resolve("ndf-run", main)
    assert (legacy / "state" / "note").is_file() and not (main / ".ndf" / "var").exists()


def test_read_pair_gives_the_old_and_new_state_paths_after_the_move(tmp_path):
    main = _repo(tmp_path / "main")
    _old_records(main)
    linked = _linked(main, tmp_path / "linked")
    pair = places.read_pair(linked)
    assert (pair.old, pair.new) == (str(main / ".git" / "ndf" / "state"), str(main / ".ndf" / "var" / "state"))
    assert places.old_pair(main) == pair


def test_read_pair_is_none_outside_git(tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    assert places.read_pair(outside) is None
    with pytest.raises(places.PlaceError):
        places.old_pair(outside)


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


@pytest.mark.parametrize(
    "call",
    [
        lambda cwd: places.resolve("state-root", cwd),
        lambda cwd: places.resolve("ndf-var", cwd),
        lambda cwd: places.old_pair(cwd),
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


def test_repo_ids_reads_the_remote_once_for_the_identity_and_the_github_repository(tmp_path):
    main = _repo(tmp_path / "r")
    git_sandbox.sh(main, "remote", "add", "origin", "https://user:token@github.com/o/r.git")
    assert places.repo_ids(main) == ("https://github.com/o/r.git", "o/r")
    assert places.repo_id(main) == "https://github.com/o/r.git"
