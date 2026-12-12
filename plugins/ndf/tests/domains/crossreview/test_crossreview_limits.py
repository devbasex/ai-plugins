"""cross-review の上限（#2468）と、上限を足す前から守る振る舞い。相手役と修正担当は偽物、git は一時の origin で本物を打つ
（`test_crossreview_run` の形）。
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

import pytest

from ndf import contracts
from ndf.contracts import limits as contract_limits
from ndf.adapters import agents
from ndf.domains.crossreview import criteria_decide, drive, round_tests, settings, store
from ndf.domains.crossreview import finish_decide as fin

from ._judge import is_judge
from ._repos import BRANCH, Repos, commit, sh
from .test_crossreview_run import PR, Fake, _push_to_pr, _run, _state


def _declare(main: Path, body: dict) -> None:
    """実行者のメインディレクトリ `main` の `.ndf/review.json` を書く。"""
    (main / ".ndf").mkdir(parents=True, exist_ok=True)
    (main / ".ndf" / "review.json").write_text(json.dumps(body), encoding="utf-8")


# --- 今の振る舞いの退行テスト（受け入れ条件 2・6） -----------------------------------------------


class RequestsChanges(Fake):
    """指摘が 0 件なのに、判定の文字は REQUEST_CHANGES を返す相手役。"""

    def __call__(self, spec: agents.Launch) -> agents.AgentStatus:
        got = super().__call__(spec)
        spec.paths.out.write_text(json.dumps({"verdict": "REQUEST_CHANGES", "findings": []}) + "\n", encoding="utf-8")
        return got


def test_issue_2468_2_a_round_without_findings_converges_whatever_the_reviewers_verdict_says(
    wt: Path, tmp_path: Path, capsys, monkeypatch
) -> None:
    """上限に達した最後のラウンドで指摘が 0 件なら、終わり方は max_rounds でなく converged になる。"""
    fake = RequestsChanges(tmp_path / "st", {})
    code, got = _run(capsys, monkeypatch, fake, wt, "--max-rounds", "1")
    assert (code, got["status"], got["metrics"]) == (0, "ok", {"rounds": 1, "findings": 0})
    assert _state(fake.state_dir)["rounds"][-1]["verdict"] == fin.CONVERGED
    assert store.read_object(fake.state_dir / drive.SUMMARY_NAME)["final"] == fin.CONVERGED
    assert sorted(fake.calls) == ["codex", "kiro"]


def test_a_rerun_after_convergence_reviews_the_added_diff(repos: Repos, wt: Path, tmp_path: Path, capsys, monkeypatch) -> None:
    """収束した後に差分を足して打ち直すと、上限の数が同じでもラウンドを回す。"""
    state_dir = tmp_path / "st"
    _run(capsys, monkeypatch, Fake(state_dir, {}), wt, "--max-rounds", "1")
    commit(repos.other, "doc.md", "# 設計\n\n## セクション C\n\n足した\n", "セクション C")
    _push_to_pr(repos)
    again = Fake(state_dir, {})
    code, got = _run(capsys, monkeypatch, again, wt, "--max-rounds", "1")
    assert (code, got["status"]) == (0, "ok")
    assert sorted(again.calls) == ["codex", "kiro"]
    state = _state(state_dir)
    assert state["pr"] == PR
    assert [r["verdict"] for r in state["rounds"]] == [fin.CONVERGED, fin.CONVERGED]
    assert state["rounds"][0]["head"] != state["rounds"][1]["head"]


# --- ラウンドテスト（#4850 の条件 12・13・14・20） ------------------------------------------------
#
# 相手役・修正担当・テストのコマンドは差し替え、起動の順を 1 本の並び（`events`）に残す。テストのコマンドは起動しない。

SUITES = [{"name": "unit", "command": "pytest", "scope_command": "pytest {paths}", "paths": ["tests"]}]


@pytest.fixture
def tested(repos: Repos, tmp_path: Path) -> Path:
    """マージ先に `test.ci.only` が真のテストの設定・実装・そのテストがあり、PR が実装を変える worktree。"""
    project = json.dumps({"test": {"suites": SUITES, "ci": {"only": True}}})
    commit(repos.main, ".ndf/project.json", project, "テストの設定")
    commit(repos.main, "lib/foo.py", "def f():\n    return 1\n", "実装")
    commit(repos.main, "tests/test_foo.py", "from lib import foo\n", "テスト")
    sh(repos.main, "push", "-q", "origin", "HEAD:refs/heads/main", f"HEAD:refs/heads/{BRANCH}")
    sh(repos.other, "pull", "-q", "--rebase", "origin", BRANCH)
    commit(repos.other, "lib/foo.py", "def f():\n    return 2\n", "実装を変える")
    _push_to_pr(repos)
    return repos.add_worktree(tmp_path / "wt")


class Ordered(Fake):
    """起動を `events` に残す偽物（相手役は `review`、修正担当は `fix`。判定役は残さない）。"""

    def __init__(self, *args: Any, **named: Any):
        super().__init__(*args, **named)
        self.events: list[str] = []

    def __call__(self, spec: agents.Launch) -> agents.AgentStatus:
        if not is_judge(spec):
            with self._lock:  # 相手役は並べて起動される
                self.events.append("fix" if spec.agent == "claude" and "--restricted" not in spec.argv else "review")
        return super().__call__(spec)


def _commands(monkeypatch: pytest.MonkeyPatch, fake: Ordered, codes: list[int]) -> list[str]:
    """テストのコマンドの起動を差し替え、`codes` の終了コードを順に返す（尽きたら成功）。起動したコマンドの並びを返す。"""
    ran: list[str] = []

    def run_command(
        command: str, cwd: Path, timeout: float, *, suites: Any = None, env: Any = None, launch: Any = None
    ) -> subprocess.CompletedProcess[str]:
        ran.append(command)
        fake.events.append("test")
        code = codes.pop(0) if codes else 0
        return subprocess.CompletedProcess(command, code, "E assert 1 == 2\n", "")

    monkeypatch.setattr(round_tests.slots, "run_command", run_command)
    monkeypatch.setattr(round_tests, "launchable", lambda *_args, **_named: None)
    return ran


def test_issue_4850_12_the_next_round_review_waits_until_the_round_tests_pass(tested: Path, tmp_path: Path, capsys, monkeypatch) -> None:
    """条件 12: 1 ラウンドは レビュー → 修正 → テストとその修正 の順に進み、テストが通るまで次のラウンドの相手役を起動しない。"""
    fake = Ordered(tmp_path / "st", {"codex": [["実装が違う"], []], "kiro": [[], []]})
    ran = _commands(monkeypatch, fake, [1])
    code, got = _run(capsys, monkeypatch, fake, tested, "--max-rounds", "2")
    assert (code, got["status"]) == (0, "ok")
    assert fake.events == ["review", "review", "fix", "test", "fix", "test", "review", "review"]
    assert ran == ["pytest tests/test_foo.py", "pytest tests/test_foo.py"]
    first, second = _state(fake.state_dir)["rounds"]
    assert (first["verdict"], first["tests"]["status"], first["tests"]["fix_attempts"]) == (drive.CHANGES_REQUIRED, "passed", 1)
    assert len(first[drive.TEST_FIXES]) == 1 and second["verdict"] == fin.CONVERGED


def test_issue_4850_12_13_tests_that_stay_red_end_in_test_failed_without_another_review(
    tested: Path, tmp_path: Path, capsys, monkeypatch
) -> None:
    """条件 12・13: テストの修正の回数を使い切っても落ちれば、指摘が 0 件でも収束せず `test_failed` で終わり、次のラウンドの
    相手役を起動しない。落ちたコマンドは items に載る。"""
    fake = Ordered(tmp_path / "st", {})
    _commands(monkeypatch, fake, [1, 1, 1])
    code, got = _run(capsys, monkeypatch, fake, tested, "--max-rounds", "3")
    assert (code, got["status"], got["cause"]["kind"]) == (1, "stopped", fin.TEST_FAILED)
    assert fake.events == ["review", "review", "test", "fix", "test", "fix", "test"]
    assert {"kind": "test", "suite": "unit", "command": "pytest tests/test_foo.py", "head": _head(tested), "passed": False} in got["items"]
    [record] = _state(fake.state_dir)["rounds"]
    assert (record["verdict"], record["tests"]["status"], record["tests"]["fix_attempts"]) == (fin.TEST_FAILED, "failed", 2)
    assert store.read_object(fake.state_dir / drive.SUMMARY_NAME)["final"] == fin.TEST_FAILED


def test_issue_4850_13_a_test_fix_in_a_round_without_findings_is_not_convergence(tested: Path, tmp_path: Path, capsys, monkeypatch) -> None:
    """条件 13・不変条件 I3: 指摘が 0 件でも、テストの修正が入ったラウンドは収束にしない（相手役がまだ読んでいない）。最後の
    ラウンドなら、修正担当の自己レビューを残して責了で終える（#4850 の決定 3）。"""
    fake = Ordered(tmp_path / "st", {})
    _commands(monkeypatch, fake, [1])
    code, got = _run(capsys, monkeypatch, fake, tested, "--max-rounds", "1")
    assert (code, got["status"]) == (0, "ok")
    assert store.read_object(fake.state_dir / drive.SUMMARY_NAME)["final"] == fin.SIGNED_OFF
    record = _state(fake.state_dir)["rounds"][-1]
    assert (record["verdict"], record["signed_off"]["self_review"]) == (fin.SIGNED_OFF, fake.self_review)
    assert record["signed_off"]["commit"] == record["tests"]["head"] == got["outputs"]["signed_off"]["commit"]
    assert [t["passed"] for t in got["outputs"]["signed_off"]["tests"]] == [True]


def test_issue_4850_14_ci_only_runs_only_the_related_tests_by_scope_command(tested: Path, tmp_path: Path, capsys, monkeypatch) -> None:
    """条件 14: `test.ci.only` が真でも、差分に関連するテストのファイルだけを suite の `scope_command` で実行し、suite の全体の
    `command` は実行しない。"""
    fake = Ordered(tmp_path / "st", {})
    ran = _commands(monkeypatch, fake, [])
    _run(capsys, monkeypatch, fake, tested, "--max-rounds", "1")
    assert ran == ["pytest tests/test_foo.py"]


def test_issue_4850_14_a_pr_whose_author_cannot_write_is_not_tested_locally(tested: Path, tmp_path: Path, capsys, monkeypatch, hub) -> None:
    """決定 5: フォークの PR はテストのコマンドを起動せず、選んだファイルを手元で実行していないと記録と注意に残す。"""
    hub.port.access = (True, "write")
    fake = Ordered(tmp_path / "st", {})
    ran = _commands(monkeypatch, fake, [])
    code, got = _run(capsys, monkeypatch, fake, tested, "--max-rounds", "1")
    assert (code, ran) == (0, [])
    tests = _state(fake.state_dir)["rounds"][-1]["tests"]
    assert (tests["untrusted"], tests["status"], tests["unrunnable"]) == (True, "unrunnable", ["tests/test_foo.py"])
    assert f"round 1: {round_tests.UNTRUSTED_NOTE}" in got["warnings"]


def test_issue_4850_20_a_round_without_findings_and_passing_tests_converges(tested: Path, tmp_path: Path, capsys, monkeypatch) -> None:
    """条件 20: 指摘が 0 件でテストが通るラウンドは、今と同じく収束で終わる。同じ HEAD で打ち直すと、テストの記録ごと前回の結果を返す。"""
    fake = Ordered(tmp_path / "st", {})
    _commands(monkeypatch, fake, [])
    code, got = _run(capsys, monkeypatch, fake, tested, "--max-rounds", "1")
    assert (code, got["status"], fake.events) == (0, "ok", ["review", "review", "test"])
    assert _state(fake.state_dir)["rounds"][-1]["verdict"] == fin.CONVERGED
    again = Ordered(fake.state_dir, {})
    _commands(monkeypatch, again, [])
    _run(capsys, monkeypatch, again, tested, "--max-rounds", "1")
    assert again.events == []


def test_issue_4850_tests_that_cannot_start_stop_and_resume_from_the_tests(tested: Path, tmp_path: Path, capsys, monkeypatch) -> None:
    """決定 6: 起動できないテスト（終了コード 127）は修正担当を起動せずに `deps_missing` で止まり、同じ HEAD で打ち直すと相手役を
    起動せずにそのラウンドテストから続ける。"""
    fake = Ordered(tmp_path / "st", {})
    _commands(monkeypatch, fake, [127])
    code, got = _run(capsys, monkeypatch, fake, tested, "--max-rounds", "1")
    assert (code != 0, got["status"], got["cause"]["kind"], fake.events) == (True, "stopped", "deps_missing", ["review", "review", "test"])
    assert _state(fake.state_dir)["rounds"][-1]["tests"]["status"] == "not_run"
    again = Ordered(fake.state_dir, {})
    _commands(monkeypatch, again, [])
    code, got = _run(capsys, monkeypatch, again, tested, "--max-rounds", "1")
    assert (code, got["status"], again.events) == (0, "ok", ["test"])
    [record] = _state(fake.state_dir)["rounds"]
    assert (record["verdict"], record["tests"]["status"]) == (fin.CONVERGED, "passed")


def _head(work: Path) -> str:
    return sh(work, "rev-parse", "HEAD").strip()


# --- 上限の設定（.ndf/review.json の limits） ------------------------------------------------------


def _limits(limits: object) -> criteria_decide.ProjectLimits:
    return criteria_decide.project_limits_of({"version": 1, "focus": [], "limits": limits}, "r")


ROUND_KEYS = criteria_decide.ROUND_KEYS
LEGACY_KEY = "limits.rounds"  # 改名表の行 /limits/rounds が指す旧いキー（`ndf settings migrate` が消す）


def test_issue_2468_project_limits_of_reads_the_declared_keys_and_leaves_the_rest_empty() -> None:
    all_keys = {"design_rounds": 5, "code_rounds": 10, "extension_rounds": 15, "seconds": 1800.5, "usd": 5}
    assert _limits(all_keys) == criteria_decide.ProjectLimits(5, 10, 15, 1800.5, 5.0)
    assert _limits({"usd": 0.5}) == criteria_decide.ProjectLimits(usd=0.5)
    assert _limits({}) == criteria_decide.ProjectLimits()
    assert criteria_decide.project_limits_of({"version": 1, "focus": []}, "r") == criteria_decide.ProjectLimits()


@pytest.mark.parametrize("key", ROUND_KEYS)
def test_issue_5120_8_round_keys_take_integers_of_one_or_more_as_int(key: str) -> None:
    """3 つのラウンドのキーは、1 以上の整数値を `int` にして返す（`4.0` は `4`。整数は倍精度の上限で拒まない）。"""
    for written, want in [(1, 1), (4, 4), (4.0, 4), (10**400, 10**400)]:
        got = getattr(_limits({key: written}), key)
        assert (got, type(got)) == (want, int)
    assert getattr(_limits({}), key) is None


@pytest.mark.parametrize("key", ROUND_KEYS)
@pytest.mark.parametrize("written", [0, -1, 4.5, 0.5, "3", True, False, None, [], float("inf"), float("nan")])
def test_issue_5120_8_a_wrong_round_value_names_the_key_and_the_wanted_shape_but_not_the_value(key: str, written: object) -> None:
    with pytest.raises(criteria_decide.ReviewDeclInvalid) as got:
        _limits({key: written})
    assert f"limits.{key}" in str(got.value)
    assert "1 以上の整数" in str(got.value)


@pytest.mark.parametrize("key", ROUND_KEYS)
def test_issue_5120_8_a_round_value_that_looks_like_a_secret_is_not_repeated(key: str) -> None:
    with pytest.raises(criteria_decide.ReviewDeclInvalid) as got:
        _limits({key: "dummy-secret"})
    assert "dummy-secret" not in str(got.value)


@pytest.mark.parametrize(
    "limits",
    [
        None,
        [],
        {"round": 3},
        {"seconds": 0},
        {"seconds": -1},
        {"seconds": False},
        {"seconds": "3600"},
        {"seconds": float("inf")},
        {"usd": 0},
        {"usd": float("nan")},
        {"usd": 10**400},
    ],
)
def test_issue_2468_project_limits_of_a_wrong_shape_is_invalid(limits: object) -> None:
    with pytest.raises(criteria_decide.ReviewDeclInvalid, match="limits"):
        _limits(limits)


def test_issue_5120_8_the_old_rounds_key_is_stopped_with_the_reason_and_the_migration_steps() -> None:
    """旧版のキー `limits.rounds` は、廃止の理由と `ndf settings migrate` の手順を示して止める。書かれた値は載せない。"""
    with pytest.raises(criteria_decide.ReviewDeclInvalid) as got:
        _limits({"rounds": "dummy-secret", "usd": 5})
    text = str(got.value)
    assert LEGACY_KEY in text
    assert "ndf settings migrate" in text and "--apply" in text
    assert "dummy-secret" not in text


@pytest.mark.parametrize("limits", [{"token": "dummy-secret"}, {"dummy-secret": 1}, {"design_rounds": 3, "dummy-secret": 1}])
def test_issue_5120_8_an_unknown_key_lists_the_allowed_keys_but_not_the_written_name(limits: object) -> None:
    """知らないキーの名前は、キーの位置に誤って貼られた認証情報かもしれないので、文に出さない。"""
    with pytest.raises(criteria_decide.ReviewDeclInvalid) as got:
        _limits(limits)
    text = str(got.value)
    assert all(key in text for key in criteria_decide.ProjectLimits._fields)
    assert "dummy-secret" not in text and "token" not in text
    assert "ndf settings migrate" not in text


@pytest.mark.parametrize("limits", ["dummy-secret", {"usd": "dummy-secret"}, {"seconds": "dummy-secret"}])
def test_issue_2468_project_limits_of_errors_do_not_repeat_the_written_values(limits: object) -> None:
    """例外の文は結果 JSON に出るので、書かれた値と知らないキーの名前を載せない。"""
    with pytest.raises(criteria_decide.ReviewDeclInvalid) as got:
        _limits(limits)
    assert "dummy-secret" not in str(got.value)


def test_issue_5120_8_the_migration_table_removes_the_old_rounds_key_in_place() -> None:
    """改名表の行で `ndf settings migrate` が `limits.rounds` を消し、移した後の設定は新しいスキーマに通る。"""
    from ndf.domains.settings import renames

    body = {"version": 1, "focus": [], "limits": {"rounds": 4, "usd": 5}}
    assert [(k.file, k.old, k.new) for k in renames.legacy_keys("review", body)] == [("review", "/limits/rounds", None)]
    migrated, _ = renames.migrate("review", body)
    assert migrated["limits"] == {"usd": 5}
    assert contracts.schema_errors(migrated, "schemas/ndf-settings/review.schema.json") == []


def _contract_defaults() -> criteria_decide.ProjectLimits:
    """コントラクト（contracts/limits/）の既定の 5 つの値。数をテストに書かない。"""
    return criteria_decide.ProjectLimits(
        contract_limits.value(settings.DESIGN_MAX_ROUNDS, "count"),
        contract_limits.value(settings.MAX_ROUNDS, "count"),
        contract_limits.value(settings.EXTENSION_ROUNDS, "count"),
        contract_limits.value(settings.MAX_SECONDS, "seconds"),
        contract_limits.value(settings.MAX_USD, "count"),
    )


@pytest.mark.parametrize(
    "body",
    [None, {"version": 1, "focus": []}, {"version": 1, "focus": [], "limits": {}}],
)
def test_issue_5120_7_without_declared_limits_all_five_values_take_the_contract_defaults(tmp_path: Path, body: object) -> None:
    """上限を書かないプロジェクトは、3 つのラウンドの値にも秒と費用にもコントラクトの既定が入る。"""
    if body is not None:
        _declare(tmp_path / "main", body)
    got = settings.read_settings(tmp_path / "main", tmp_path / "wt").limits
    assert got == _contract_defaults()
    assert None not in got


def test_issue_5120_7_a_declared_round_value_replaces_only_its_own_default(tmp_path: Path) -> None:
    _declare(tmp_path / "main", {"version": 1, "focus": [], "limits": {"code_rounds": 2, "usd": 50}})
    want = _contract_defaults()._replace(code_rounds=2, usd=50)
    assert settings.read_settings(tmp_path / "main", tmp_path / "wt").limits == want


def test_issue_5120_7_all_declared_values_are_kept_as_written(tmp_path: Path) -> None:
    body = {"design_rounds": 7, "code_rounds": 8, "extension_rounds": 9, "seconds": 61, "usd": 62}
    _declare(tmp_path / "main", {"version": 1, "focus": [], "limits": body})
    assert settings.read_settings(tmp_path / "main", tmp_path / "wt").limits == criteria_decide.ProjectLimits(7, 8, 9, 61, 62)


def test_issue_5120_11_seconds_and_usd_only_settings_keep_their_values(tmp_path: Path) -> None:
    """秒と費用だけを書いた設定は、書いた値が返り、書かない側はコントラクトの既定になる（ラウンドの設定を足す前から変わらない）。"""
    default_seconds = contract_limits.value(settings.MAX_SECONDS, "seconds")
    default_usd = contract_limits.value(settings.MAX_USD, "count")
    _declare(tmp_path / "both", {"version": 1, "focus": [], "limits": {"seconds": 1800.5, "usd": 5}})
    both = settings.read_settings(tmp_path / "both", tmp_path / "wt").limits
    assert (both.seconds, both.usd) == (1800.5, 5.0)
    _declare(tmp_path / "usd", {"version": 1, "focus": [], "limits": {"usd": 50}})
    only_usd = settings.read_settings(tmp_path / "usd", tmp_path / "wt").limits
    assert (only_usd.seconds, only_usd.usd) == (default_seconds, 50)
    _declare(tmp_path / "seconds", {"version": 1, "focus": [], "limits": {"seconds": 60}})
    only_seconds = settings.read_settings(tmp_path / "seconds", tmp_path / "wt").limits
    assert (only_seconds.seconds, only_seconds.usd) == (60, default_usd)
    assert settings.read_settings(tmp_path / "none", tmp_path / "wt").limits[-2:] == (default_seconds, default_usd)


def test_issue_5120_7_only_the_defaults_of_omitted_values_are_read(tmp_path: Path, monkeypatch) -> None:
    """既定のファイルは書かれていない項目の分だけ開き、`defaults` を偽にした読み込み（`review-scope`）は 1 つも開かずに検証する。"""
    opened: list[str] = []
    real = settings.limits.value
    monkeypatch.setattr(settings.limits, "value", lambda name, key: opened.append(name) or real(name, key))
    _declare(tmp_path / "main", {"version": 1, "focus": [], "limits": {"seconds": 60, "usd": 5}})
    got = settings.read_settings(tmp_path / "main", tmp_path / "wt", defaults=False).limits
    assert (got, opened) == (criteria_decide.ProjectLimits(seconds=60, usd=5), [])
    settings.read_settings(tmp_path / "main", tmp_path / "wt")
    assert sorted(opened) == sorted([settings.DESIGN_MAX_ROUNDS, settings.MAX_ROUNDS, settings.EXTENSION_ROUNDS])
    _declare(tmp_path / "bad", {"version": 1, "focus": [], "limits": {"code_rounds": 0}})
    with pytest.raises(criteria_decide.ReviewDeclInvalid):
        settings.read_settings(tmp_path / "bad", tmp_path / "wt", defaults=False)


def _link_settings(main: Path, holder: Path, link: str) -> None:
    """`main` の `.ndf`（`dir`）か `review.json`（`file`）を、`holder` の同じ名前へのシンボリックリンクにする。"""
    if link == "dir":
        main.mkdir(parents=True, exist_ok=True)
        (main / ".ndf").symlink_to(holder / ".ndf")
    else:
        (main / ".ndf").mkdir(parents=True)
        (main / ".ndf" / "review.json").symlink_to(holder / ".ndf" / "review.json")


@pytest.mark.parametrize("link", ["dir", "file"])
@pytest.mark.parametrize("target", ["wt", "outside"])
@pytest.mark.parametrize("limits", [{"design_rounds": 999, "usd": 999}, {"rounds": 4}, {"code_rounds": 0}, {"seconds": -1}, None])
def test_issue_2468_limits_through_a_symlink_are_not_read(tmp_path: Path, link: str, target: str, limits: object) -> None:
    """`.ndf` か `review.json` がシンボリックリンクなら、リンク先によらず `limits` の値もキーの有無も見ずに既定を使い、
    重点は読む（PR が書き換えられるリンク先に `limits` を足しても、上限は変わらずレビューも止まらない）。"""
    main, holder = tmp_path / "main", tmp_path / target
    body: dict = {"version": 1, "focus": ["重点"]}
    if limits is not None:
        body["limits"] = limits
    _declare(holder, body)
    _link_settings(main, holder, link)
    got = settings.read_settings(main, tmp_path / "wt")
    assert (got.focus, got.limits) == (("重点",), _contract_defaults())


def test_issue_2468_limits_ignored_for_a_link_is_flagged_and_a_regular_file_is_not(tmp_path: Path) -> None:
    holder = tmp_path / "holder"
    _declare(holder, {"version": 1, "focus": []})
    _link_settings(tmp_path / "linked", holder, "file")
    _declare(tmp_path / "plain", {"version": 1, "focus": []})
    assert settings.read_settings(tmp_path / "linked", tmp_path / "wt").limits_ignored is True
    assert settings.read_settings(tmp_path / "plain", tmp_path / "wt").limits_ignored is False


def test_issue_2468_a_run_through_a_link_warns_that_limits_were_not_read(
    repos: Repos, wt: Path, tmp_path: Path, capsys, monkeypatch
) -> None:
    holder = tmp_path / "holder"
    _declare(holder, {"version": 1, "focus": []})
    (repos.main / ".ndf" / "review.json").unlink(missing_ok=True)
    _link_settings(repos.main, holder, "file")
    _, got = _run(capsys, monkeypatch, Fake(tmp_path / "st", {}), wt)
    assert settings.LIMITS_IGNORED in got["warnings"]


def test_issue_2468_wrong_limits_stop_the_run_before_any_launch(repos: Repos, wt: Path, tmp_path: Path, capsys, monkeypatch) -> None:
    """不正な値の種類ごとの検証は `project_limits_of` のテストが確かめる。ここは CLI が止まり、相手役を起動しないことだけを見る。"""
    _declare(repos.main, {"version": 1, "focus": [], "limits": {"design_rounds": 0}})
    fake = Fake(tmp_path / "st", {})
    _, got = _run(capsys, monkeypatch, fake, wt)
    assert (got["status"], got["cause"]["kind"]) == ("stopped", "invalid")
    assert fake.calls == []


@pytest.mark.parametrize(
    ("body", "valid"),
    [
        (
            {
                "version": 1,
                "focus": [],
                "limits": {"design_rounds": 5, "code_rounds": 10, "extension_rounds": 15, "seconds": 3600, "usd": 20},
            },
            True,
        ),
        ({"version": 1, "focus": [], "limits": {}}, True),
        ({"version": 1, "focus": [], "limits": {"design_rounds": 4.0}}, True),
        ({"version": 1, "focus": [], "limits": {"rounds": 4}}, False),
        ({"version": 1, "focus": [], "limits": {"design_rounds": 0}}, False),
        ({"version": 1, "focus": [], "limits": {"code_rounds": 4.5}}, False),
        ({"version": 1, "focus": [], "limits": {"extension_rounds": "2"}}, False),
        ({"version": 1, "focus": [], "limits": {"seconds": 0}}, False),
        ({"version": 1, "focus": [], "limits": {"minutes": 1}}, False),
        ({"version": 3, "focus": [], "limits": {"code_rounds": 4}}, False),
    ],
)
def test_issue_2468_the_settings_schema_takes_limits_only_in_version_1(body: dict, valid: bool) -> None:
    assert (contracts.schema_errors(body, "schemas/ndf-settings/review.schema.json") == []) is valid


def test_issue_4850_a_test_fix_without_its_own_self_review_is_not_signed_off(tested: Path, tmp_path: Path, capsys, monkeypatch) -> None:
    """不変条件 I4: テストの修正が入ったら、指摘の修正の自己レビューでは後の差分を読んだことにならないので、`errored` で残す。"""
    fake = Ordered(tmp_path / "st", {"codex": [["実装が違う"]], "kiro": [[]]})
    # 1 回目の修正（指摘）だけが自己レビューを書く
    fake.after_commit = lambda: setattr(fake, "self_review", fake.self_review if fake._fixes == 1 else None)
    _commands(monkeypatch, fake, [1])
    code, got = _run(capsys, monkeypatch, fake, tested, "--max-rounds", "1")
    assert (code, got["status"], got["cause"]["kind"]) == (1, "stopped", "work_stopped")
    record = _state(fake.state_dir)["rounds"][-1]
    assert (record["verdict"], len(record[drive.TEST_FIXES])) == (fin.ERROR, 1)
    assert record["fix"]["self_review"] and "self_review" not in record[drive.TEST_FIXES][0] and "signed_off" not in record


def test_issue_4850_8_a_finding_fix_without_a_self_review_is_not_signed_off_by_a_later_test_fix(
    tested: Path, tmp_path: Path, capsys, monkeypatch
) -> None:
    """条件 8・不変条件 I4: 指摘の修正に自己レビューが無ければ、後のテストの修正が書いても、指摘の修正の差分は誰も読み直して
    いないので責了にせず `errored` で残す。"""
    fake = Ordered(tmp_path / "st", {"codex": [["実装が違う"]], "kiro": [[]]})
    text, fake.self_review = fake.self_review, None
    # 2 回目の修正（テストの修正）だけが自己レビューを書く
    fake.after_commit = lambda: setattr(fake, "self_review", text if fake._fixes == 2 else None)
    _commands(monkeypatch, fake, [1])
    code, got = _run(capsys, monkeypatch, fake, tested, "--max-rounds", "1")
    assert (code, got["status"], got["cause"]["kind"]) == (1, "stopped", "work_stopped")
    record = _state(fake.state_dir)["rounds"][-1]
    assert (record["verdict"], len(record[drive.TEST_FIXES])) == (fin.ERROR, 1)
    assert "self_review" not in record["fix"] and record[drive.TEST_FIXES][0]["self_review"] and "signed_off" not in record


def _threat(root: Path, body: object = None) -> None:
    _declare(root, {"version": 1, "focus": [], "threat_scope": "うっかりの利用者だけ", **(body or {})})


def test_issue_5304_4_threat_scope_is_read_from_a_regular_file_outside_the_worktree(tmp_path: Path) -> None:
    _threat(tmp_path / "main")
    got = settings.read_settings(tmp_path / "main", tmp_path / "wt")
    assert (got.threat_scope, got.threat_ignored) == ("うっかりの利用者だけ", False)
    assert settings.read_settings(tmp_path / "none", tmp_path / "wt").threat_scope == ""


def test_issue_5304_4_a_linked_setting_gives_no_threat_scope_and_is_not_validated(tmp_path: Path) -> None:
    real = tmp_path / "real"
    _threat(real, {"threat_scope": 5})  # 形が違っても止めない
    (tmp_path / "main").mkdir()
    (tmp_path / "main" / ".ndf").symlink_to(real / ".ndf")
    got = settings.read_settings(tmp_path / "main", tmp_path / "wt")
    assert (got.threat_scope, got.threat_ignored) == ("", True)


def test_issue_5304_4_a_setting_inside_the_worktree_gives_no_threat_scope(tmp_path: Path) -> None:
    wt = tmp_path / "wt"
    _threat(wt)
    (tmp_path / "main").mkdir()
    (tmp_path / "main" / ".ndf").symlink_to(wt / ".ndf")
    got = settings.read_settings(tmp_path / "main", wt)
    assert (got.threat_scope, got.threat_ignored) == ("", True)
