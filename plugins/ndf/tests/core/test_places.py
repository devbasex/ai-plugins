"""保存先の表（`locations`・`ndf-files`）を、読み手が頼る性質で確かめる（#4243）。"""

from __future__ import annotations

from pathlib import PurePosixPath

from ndf.checks import spec_model
from ndf.contracts import facts

LOCATIONS = "locations"
FILES = "ndf-files"
# パスを数え始める場所: 今の worktree の根・メインディレクトリの根・状態の保存先・設定の保存先・環境変数の値
ROOTS = {"repo", "main", "state", "config", "env"}
CLASSES = {"settings", "shared", "machine", "scratch"}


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
    assert {r["id"] for r in children} == {"ndf-state", "ndf-locks", "worktree-trash", "release-record", "cross-work"}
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
