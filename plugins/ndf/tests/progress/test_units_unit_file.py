"""単位の指示のファイルと子へ渡す環境変数の組み立て（`unit_run` と衝突を解く `_resolving`）の、今の振る舞いのテスト。"""

from __future__ import annotations

from pathlib import Path

import pytest

from ndf.core.plan.review_units_decide import Unit
from ndf.progress import issue_values, units_conflict, units_invoke
from ndf.progress.plan_runs import StageRun

BODY = "### Task 1: 読む\n\n読み手の本文"


def _context(tmp_path: Path, unit: Unit, source: str) -> units_invoke.Context:
    run = StageRun("plan", "impl", {"issues": [3], "run": "r1"}, (), "s", "implement", env_extra={"OLD": "1"}, per_unit=True)
    bodies = {units_invoke.unit_key(unit.issue, unit.name): [BODY]} if source else {}
    return units_invoke.Context(
        run, tmp_path / "w", tmp_path, "sprint/s1", "origin", "o/r", {"required": []}, ("review",), False, source, bodies
    )


def _unit(supplemented: bool = False) -> Unit:
    return Unit("読み手", 3, "issues/issue-3-plan.md", (1,), (), supplemented)


def _by_unit_run(ctx, unit, tmp_path, monkeypatch) -> tuple[StageRun, dict, Path]:
    monkeypatch.setattr(issue_values, "issue_values", lambda *a, **k: {})
    round_dir = tmp_path / "round"
    run = units_invoke.unit_run(ctx, unit, tmp_path, round_dir, None)
    return run, dict(run.overrides), round_dir


def _by_resolving(ctx, unit, tmp_path, monkeypatch) -> tuple[StageRun, dict, Path]:
    called: list[tuple] = []
    monkeypatch.setattr(units_conflict, "resolve", lambda run, overrides, *a: called.append((run, dict(overrides))))
    unit_dir = tmp_path / "unit"
    units_invoke._resolving(ctx, unit, tmp_path, unit_dir, None).call()
    ((run, overrides),) = called
    return run, overrides, unit_dir / units_conflict.ROUNDS_DIR / "1"


BUILDERS = pytest.mark.parametrize("build", [_by_unit_run, _by_resolving])


@BUILDERS
@pytest.mark.parametrize("source", ["", "abc123"])
def test_the_unit_file_is_written_to_the_round_and_handed_to_the_child(tmp_path, monkeypatch, build, source):
    unit = _unit()

    run, overrides, round_dir = build(_context(tmp_path, unit, source), unit, tmp_path, monkeypatch)

    unit_file = Path(overrides["unit_file"])
    assert unit_file.resolve() == (round_dir / units_invoke.UNIT_FILE).resolve()
    assert run.env_extra == {units_invoke.GH_REPO_ENV: "o/r", units_invoke.UNIT_FILE_ENV: str(unit_file)}
    text = unit_file.read_text(encoding="utf-8")
    assert "# レビューの単位: 読み手" in text and "r1" in text
    # 担当タスクの本文は、本文を読むコミットがあるときだけ写す
    assert (BODY in text) is bool(source)


@BUILDERS
def test_a_supplemented_unit_has_no_unit_file_and_no_unit_file_variable(tmp_path, monkeypatch, build):
    unit = _unit(supplemented=True)

    # 本文を読むコミットがあっても、補った単位は本文を引かない（`bodies` に無くてよい）
    ctx = _context(tmp_path, unit, "abc123")._replace(bodies={})
    run, overrides, round_dir = build(ctx, unit, tmp_path, monkeypatch)

    assert overrides["unit_file"] == ""
    assert run.env_extra == {units_invoke.GH_REPO_ENV: "o/r"}
    assert not (round_dir / units_invoke.UNIT_FILE).exists()


def test_the_solving_plan_takes_only_the_branches_the_remote_and_the_unit_file(tmp_path, monkeypatch):
    unit = _unit()

    _, overrides, _ = _by_resolving(_context(tmp_path, unit, ""), unit, tmp_path, monkeypatch)

    assert overrides == {
        "branch": units_invoke.unit_branch("sprint/s1", unit),
        "base": "sprint/s1",
        "remote": "origin",
        "unit_file": overrides["unit_file"],
    }
