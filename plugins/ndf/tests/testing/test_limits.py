"""テストのスロットの上限の値: 既定・リポジトリの `.ndf/resources.json`・所有PC の設定（#2711・#6716）。"""

from __future__ import annotations

import json

import git_sandbox
import pytest

from ndf.domains.settings import cli
from ndf.testing import capacity, limits, machine

GIB = 1024
KEY = limits.KEY_PREFIX + "max_runs"


@pytest.fixture(autouse=True)
def eight_cpus(monkeypatch):
    """既定が 2 本（8 CPU）・下限 3 GiB（30 GiB）になる作業マシン。"""
    monkeypatch.setattr(machine, "cpu_count", lambda: 8)
    monkeypatch.setattr(machine, "total_mib", lambda: 30 * GIB)


@pytest.fixture
def repo(tmp_path, monkeypatch):
    """git のリポジトリ。所有PC の設定を書けるよう、コンテナの外とみなす。"""
    monkeypatch.setattr("ndf.core.settings.CONTAINER_MARKERS", ())
    monkeypatch.delenv("NDF_IN_CONTAINER", raising=False)
    root = tmp_path / "repo"
    root.mkdir()
    git_sandbox.sh(root, "init", "-q")
    return root


@pytest.mark.parametrize(
    ("cpus", "total", "runs"),
    [(8, 30 * GIB, 2), (4, 30 * GIB, 1), (8, 15 * GIB, 1), (1, 1 * GIB, 1), (64, 256 * GIB, 16), (8, None, 2)],
)
def test_default_runs_follow_cpu_and_memory(cpus, total, runs):
    assert capacity.default_values(cpus, total)["max_runs"] == runs


def test_default_floor_is_ten_percent_with_a_minimum():
    assert capacity.default_values(8, 30 * GIB)["memory_floor_mib"] == 3 * GIB
    assert capacity.default_values(8, 8 * GIB)["memory_floor_mib"] == 2 * GIB


def _write(tmp_path, data):
    (tmp_path / ".ndf").mkdir(exist_ok=True)
    (tmp_path / ".ndf" / "resources.json").write_text(json.dumps(data))


def _ndf_settings(capsys, *argv):
    """`ndf settings <argv>` の結果 JSON。"""
    cli.main(list(argv))
    return json.loads(capsys.readouterr().out.splitlines()[-1])


def _listed(capsys, root):
    """`ndf settings list` が返す `max_runs` の項目。"""
    return next(item for item in _ndf_settings(capsys, "list", "--root", str(root))["items"] if item["key"] == KEY)


def test_settings_override_defaults_from_a_parent_directory(tmp_path):
    _write(tmp_path, {"test_slots": {"max_runs": 3, "wait_limit_seconds": 5}})
    sub = tmp_path / "worktree" / "deep"
    sub.mkdir(parents=True)
    assert limits.load_limits(sub) == limits.Limits(3, 3 * GIB, 5)


@pytest.mark.parametrize("place", ["main", "worktree"])
def test_an_existing_resources_file_still_works_from_a_worktree(repo, place):
    """追跡していないメインディレクトリのファイルも、作業場所にだけあるファイルも、作業場所で流すテストに効く。"""
    git_sandbox.sh(repo, "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-q", "--allow-empty", "-m", "x")
    worktree = repo / ".worktrees" / "a"
    git_sandbox.sh(repo, "worktree", "add", "-q", str(worktree))
    _write(repo if place == "main" else worktree, {"test_slots": {"max_runs": 5, "scoped": True}})
    assert limits.load_limits(worktree).max_runs == 5
    assert limits.load_scoped(worktree) is True


def test_the_number_set_on_the_pc_is_used_by_the_next_test(repo, capsys):
    assert limits.load_limits(repo).max_runs == 2
    got = _ndf_settings(capsys, "set", KEY, "1", "--scope", "pc", "--root", str(repo))
    assert got["status"] == "ok"
    assert limits.load_limits(repo).max_runs == 1
    _ndf_settings(capsys, "unset", KEY, "--scope", "pc", "--root", str(repo))
    assert limits.load_limits(repo).max_runs == 2


def test_the_pc_value_wins_over_the_repository_and_the_list_names_the_scope(repo, capsys):
    _write(repo, {"test_slots": {"max_runs": 1, "memory_floor_mib": 4096}})
    _ndf_settings(capsys, "set", KEY, "4", "--scope", "pc", "--root", str(repo))
    assert limits.load_limits(repo) == limits.Limits(4, 4096, 1800)
    item = _listed(capsys, repo)
    assert (item["value"], item["scope"]) == (4, "pc")
    assert [(u["scope"], u["value"]) for u in item["unused"]] == [("repo", 1), ("default", 2)]


def test_the_list_shows_the_default_decided_from_the_machine(repo, capsys):
    item = _listed(capsys, repo)
    assert (item["value"], item["scope"]) == (limits.load_limits(repo).max_runs, "default") == (2, "default")


def test_the_repository_value_can_be_set_next_to_an_existing_one(repo, capsys):
    _write(repo, {"test_slots": {"scoped": True}})
    assert _ndf_settings(capsys, "set", KEY, "3", "--scope", "repo", "--root", str(repo))["status"] == "ok"
    assert (limits.load_limits(repo).max_runs, limits.load_scoped(repo)) == (3, True)


def test_the_schema_describes_the_four_keys(capsys):
    found = {i["key"]: i for i in _ndf_settings(capsys, "schema")["items"] if i["key"].startswith(limits.KEY_PREFIX)}
    shapes = {key.removeprefix(limits.KEY_PREFIX): (i["type"], i.get("minimum"), i["default"]) for key, i in found.items()}
    assert shapes == {
        "max_runs": ("integer", 1, 2),
        "scoped": ("boolean", None, False),
        "memory_floor_mib": ("integer", 1, 3 * GIB),
        "wait_limit_seconds": ("integer", 1, 1800),
    }
    assert all(i["scopes"] == ["pc", "repo"] and i["settable"] and i["description"] for i in found.values())


@pytest.mark.parametrize("value", [0, -1, "2", 1.5, True])
def test_wrong_value_is_refused_with_the_location_to_fix(tmp_path, value):
    _write(tmp_path, {"test_slots": {"memory_floor_mib": value}})
    with pytest.raises(limits.SlotConfigError) as err:
        limits.load_limits(tmp_path)
    assert "memory_floor_mib" in err.value.items[0] and "resources.json" in err.value.items[0]


@pytest.mark.parametrize("text", ["{", "[]", '{"test_slots": 1}'])
def test_broken_file_is_refused_once(tmp_path, text):
    (tmp_path / ".ndf").mkdir()
    (tmp_path / ".ndf" / "resources.json").write_text(text)
    with pytest.raises(limits.SlotConfigError) as err:
        limits.load_limits(tmp_path)
    assert len(err.value.items) == 1


def test_lint_slots_are_off_without_the_section_and_count_one_by_default(tmp_path):
    _write(tmp_path, {"test_slots": {"max_runs": 3}})
    assert limits.load_lint_slots(tmp_path) is None
    _write(tmp_path, {"lint_slots": {}})
    assert limits.load_lint_slots(tmp_path) == limits.LintSlots(1, None)
    _write(tmp_path, {"lint_slots": {"max_runs": 2, "suites": ["typecheck"]}})
    assert limits.load_lint_slots(tmp_path) == limits.LintSlots(2, ("typecheck",))


@pytest.mark.parametrize("section", [{"max_runs": 0}, {"suites": "typecheck"}, []])
def test_wrong_lint_slots_are_refused_with_the_location_to_fix(tmp_path, section):
    _write(tmp_path, {"lint_slots": section})
    with pytest.raises(limits.SlotConfigError) as err:
        limits.load_lint_slots(tmp_path)
    assert "lint_slots" in err.value.items[0]
