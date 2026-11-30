"""ラウンドの始めの CI の失敗の読み取り（#4850 の Task 6。受け入れ条件 16）。

GitHub は読まない。チェックの一覧と落ちたテストの読み取りは `round_ci.CiPort` の差し替えで数える。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Optional

import pytest

from ndf.adapters import ci
from ndf.adapters.github import GitHubError
from ndf.domains.crossreview import cli, drive, round_ci, store

from .test_crossreview_run import Fake, _run, _state

HEAD = "h1"
REQUIRED = (("lint", "pytest"), ())


def _check(name: str, conclusion: Optional[str], run_id: int, status: str = "completed") -> dict[str, Any]:
    done = status == "completed"
    return {
        "name": name,
        "status": status,
        "conclusion": conclusion,
        "completed_at": "2026-11-29T00:00:00Z" if done else None,
        "started_at": "2026-11-29T00:00:00Z",
        "id": run_id,
    }


class _Port:
    """`round_ci.CiPort` の差し替え。読んだ回数を数える。"""

    def __init__(self, runs: list[dict[str, Any]], nodes: tuple[str, ...] = ()) -> None:
        self.runs = runs
        self.nodes = nodes
        self.listed: list[str] = []
        self.read_tests: list[list[int]] = []

    def check_runs(self, sha: str) -> list[dict[str, Any]]:
        self.listed.append(sha)
        return list(self.runs)

    def failed_tests(self, checks: list[ci.Check]) -> ci.FailedTests:
        self.read_tests.append([c.job for c in checks])
        return ci.FailedTests(sorted(self.nodes), [], [])


# --- read_round_ci ---------------------------------------------------------------------


def test_read_round_ci_records_the_failed_required_checks():
    """失敗した必須のチェックの名前が記録に入る。必須でないチェックと取り消しは `failed` に入らず、取り消しは `skipped` に入る。"""
    port = _Port([_check("lint", "failure", 1), _check("pytest", "cancelled", 2), _check("docs", "failure", 3)])
    got = round_ci.read_round_ci(port, HEAD, REQUIRED, {}, None)
    assert got is not None
    assert (got["head"], got["failed"], got["skipped"]) == (HEAD, ["lint"], ["pytest"])
    assert port.read_tests == []  # テストのチェックの名前が空なら落ちたテストを読まない


def test_read_round_ci_without_required_checks_reads_nothing():
    port = _Port([_check("lint", "failure", 1)])
    assert round_ci.read_round_ci(port, HEAD, ((), ()), {}, None) is None
    assert port.listed == []


def test_read_round_ci_reuses_a_settled_result_of_the_same_head_in_the_same_launch():
    """同じ起動の同じ HEAD の確定した結果は読み直さない。起動をまたぐと（`seen` が新しい）読み直す。"""
    port = _Port([_check("lint", "failure", 1), _check("pytest", "success", 2)])
    seen: dict[str, dict[str, Any]] = {}
    first = round_ci.read_round_ci(port, HEAD, REQUIRED, seen, None)
    assert round_ci.read_round_ci(port, HEAD, REQUIRED, seen, None) == first
    assert port.listed == [HEAD]
    round_ci.read_round_ci(port, HEAD, REQUIRED, {}, None)
    assert port.listed == [HEAD, HEAD]


def test_read_round_ci_does_not_wait_for_running_checks_and_reads_them_again():
    """CI が実行中なら待たずに今分かっている失敗だけを返し、確定していない結果は使い回さない。"""
    port = _Port([_check("lint", "failure", 1), _check("pytest", None, 2, status="in_progress")])
    seen: dict[str, dict[str, Any]] = {}
    got = round_ci.read_round_ci(port, HEAD, REQUIRED, seen, None)
    assert got is not None and got["failed"] == ["lint"] and got["settled"] is False
    round_ci.read_round_ci(port, HEAD, REQUIRED, seen, None)
    assert port.listed == [HEAD, HEAD]


def test_read_round_ci_reads_failed_tests_again_only_when_the_check_run_changes():
    """テストのチェックの落ちは、check run の id が前の記録に無いときだけ落ちたテストを読む。"""
    names = (("pytest",), ("pytest",))
    port = _Port([_check("pytest", "failure", 7)], nodes=("tests/test_a.py::test_x",))
    first = round_ci.read_round_ci(port, HEAD, names, {}, None)
    assert first is not None and first["tests"] == ["tests/test_a.py::test_x"] and first["check_runs"] == [7]
    again = round_ci.read_round_ci(port, "h2", names, {}, first)
    assert again is not None and again["tests"] == first["tests"]
    assert port.read_tests == [[7]]
    port.runs = [_check("pytest", "failure", 8)]
    round_ci.read_round_ci(port, "h3", names, {}, first)
    assert port.read_tests == [[7], [8]]


# --- ci_input・ci_names ----------------------------------------------------------------


def test_ci_input_without_a_record_is_empty():
    assert round_ci.ci_input(None) == round_ci.CiInput()


def test_ci_input_returns_the_names_the_tests_and_their_files():
    record = {"failed": ["lint", "pytest"], "tests": ["tests/test_a.py::test_x", "tests/test_a.py::test_y"]}
    got = round_ci.ci_input(record)
    assert got == round_ci.CiInput(("lint", "pytest"), ("tests/test_a.py::test_x", "tests/test_a.py::test_y"), ("tests/test_a.py",))


def test_ci_names_reads_the_required_checks_of_the_project(tmp_path: Path):
    (tmp_path / ".ndf").mkdir()
    (tmp_path / ".ndf" / "project.json").write_text(json.dumps({"ci": {"required_checks": ["lint", "pytest"]}}), encoding="utf-8")
    assert round_ci.ci_names(tmp_path) == (("lint", "pytest"), ())


def test_ci_names_with_a_broken_project_has_no_required_checks(tmp_path: Path):
    (tmp_path / ".ndf").mkdir()
    (tmp_path / ".ndf" / "project.json").write_text("{", encoding="utf-8")
    assert round_ci.ci_names(tmp_path) == ((), ())


# --- drive ----------------------------------------------------------------------------


def _with_ci(monkeypatch: pytest.MonkeyPatch, port: Any) -> None:
    """偽の PR の口に CI を読む口を足し、必須のチェックを `lint` にする。"""
    made = cli.HUB

    def make(*args: Any) -> cli.Hub:
        return made(*args)._replace(ci=lambda: port)

    monkeypatch.setattr(cli, "HUB", make)
    monkeypatch.setattr(round_ci, "ci_names", lambda worktree: (("lint",), ()))


def test_issue_4850_a_failed_ci_reaches_the_fixer_of_the_round(hub, wt: Path, tmp_path: Path, capsys, monkeypatch) -> None:
    """受け入れ条件 16: ラウンドを始める時点で CI の失敗が分かっていれば、その失敗したチェックが修正担当への指示に入る。"""
    port = _Port([_check("lint", "failure", 1)])
    _with_ci(monkeypatch, port)
    fake = Fake(tmp_path / "st", {"codex": [["セクション B の根拠が無い"], []], "kiro": [[], []]})
    prompts: list[str] = []
    fix = fake._fix

    def keep(spec: Any) -> Any:
        prompts.append(spec.argv[-1])
        return fix(spec)

    monkeypatch.setattr(fake, "_fix", keep)
    _run(capsys, monkeypatch, fake, wt, "--max-rounds", "1")
    assert prompts and "`lint`" in prompts[0]
    assert _state(fake.state_dir)[store.ROUNDS][0]["ci"]["failed"] == ["lint"]


def test_issue_4850_unreadable_ci_is_a_warning_and_the_round_goes_on(hub, wt: Path, tmp_path: Path, capsys, monkeypatch) -> None:
    """チェックの一覧を読めなければ待たずに進み、注意に 1 行残す。"""

    class Broken(_Port):
        def check_runs(self, sha: str) -> list[dict[str, Any]]:
            raise GitHubError("HTTP 502")

    _with_ci(monkeypatch, Broken([]))
    fake = Fake(tmp_path / "st", {"codex": [[]], "kiro": [[]]})
    _, got = _run(capsys, monkeypatch, fake, wt)
    assert got["status"] == "ok"
    assert any(drive.CI_UNREAD.split("（")[0] in w for w in got.get("warnings", []))
    assert "ci" not in _state(fake.state_dir)[store.ROUNDS][0]
