"""直す担当 `ci-fix`・`fix` の手順・読む結果のファイル・弱めた直しの検出・前からの落ちの記録（#4879 の受け入れ条件 31・32）。"""

from __future__ import annotations

import json

import pytest
from git_sandbox import isolate_git, sh

from ndf import contracts
from ndf.contracts import worker_kinds
from ndf.core import worker_fix
from ndf.core.worker_guard import WorkerError

PRE_FAILURE = "前からの落ちの手順"
SEARCH = "期待値に直書きしているテスト"


# --- 手順 -------------------------------------------------------------------------------------


@pytest.mark.parametrize(("kind", "search", "origin"), [("ci-fix", True, True), ("fix", False, True), ("impl", False, False)])
def test_only_the_fix_kinds_get_the_procedure_of_a_failure_from_before(tmp_path, kind, search, origin):
    text = "\n".join(worker_fix.fix_rules(kind, tmp_path))
    assert (SEARCH in text, PRE_FAILURE in text) == (search, origin)


def test_the_procedure_quotes_a_state_dir_with_a_space(tmp_path):
    state = tmp_path / "a b"
    assert f"'{state}/work/before'" in "\n".join(worker_fix.fix_rules("fix", state))


@pytest.mark.parametrize("ci_only", [True, False])
def test_a_project_that_leaves_tests_to_ci_does_not_run_old_commits_locally(tmp_path, ci_only):
    (tmp_path / ".ndf").mkdir()
    _write(tmp_path / ".ndf" / "project.json", {"test": {"ci": {"only": ci_only}}})
    assert worker_fix.tests_left_to_ci("fix", tmp_path) is ci_only and not worker_fix.tests_left_to_ci("impl", tmp_path)
    text = worker_fix.rules_section("fix", tmp_path, ci_only)
    assert ("git worktree add" in text, "git bisect run" in text) == (not ci_only, not ci_only)
    assert "--force" not in text and "{" not in text


# --- 読む結果のファイル -----------------------------------------------------------------------


def _write(path, body):
    path.write_text(body if isinstance(body, str) else json.dumps(body), encoding="utf-8")


def _refactor(cause):
    return {"tool": "refactor", "status": "stopped", "cause": {"kind": cause, "detail": "d"}, "metrics": {"handoff": {}}}


@pytest.mark.parametrize("cause", ["pr_ci_failed", "pr_local_failed"])
@pytest.mark.parametrize(("kind", "first"), [("ci-fix", "ci.json"), ("fix", "test.json")])
def test_state_reads_lists_the_failed_checks_and_the_handed_over_refactor_result(tmp_path, kind, first, cause):
    for name in ("ci.json", "test.json"):
        _write(tmp_path / name, {"status": "stopped"})
    _write(tmp_path / "refactor.json", _refactor(cause))
    assert worker_fix.state_reads(kind, tmp_path) == [tmp_path / first, tmp_path / "refactor.json"]


@pytest.mark.parametrize("body", [{"status": "ok"}, _refactor("fix_limit"), {"status": "stopped"}, [], "壊れた"])
def test_state_reads_leaves_out_a_refactor_result_that_hands_nothing_over(tmp_path, body):
    _write(tmp_path / "refactor.json", body)
    assert worker_fix.state_reads("ci-fix", tmp_path) == []


def test_state_reads_leaves_out_missing_and_broken_files(tmp_path):
    assert worker_fix.state_reads("ci-fix", tmp_path / "no-such") == []
    (tmp_path / "ci.json").write_bytes(b"\xff{")
    assert worker_fix.state_reads("ci-fix", tmp_path) == []


def test_state_reads_refuses_links_and_files_that_others_can_replace(tmp_path):
    state = tmp_path / "state"
    state.mkdir()
    _write(tmp_path / "outside.json", {"token": "x"})
    (state / "ci.json").symlink_to(tmp_path / "outside.json")
    _write(state / "refactor.json", _refactor("pr_ci_failed"))
    assert worker_fix.state_reads("ci-fix", state) == [state / "refactor.json"]
    (state / "refactor.json").chmod(0o666)
    assert worker_fix.state_reads("ci-fix", state) == []
    (state / "refactor.json").chmod(0o600)
    state.chmod(0o777)
    assert worker_fix.state_reads("ci-fix", state) == []


def test_kinds_that_do_not_fix_read_no_state_file(tmp_path):
    _write(tmp_path / "ci.json", {})
    assert worker_fix.state_reads("impl", tmp_path) == [] and worker_fix.state_reads("sweep", tmp_path) == []
    assert [k for k, row in worker_kinds.work_kinds().items() if "reads" in row] == ["fix", "ci-fix"]


# --- 弱めた直し -------------------------------------------------------------------------------


BEFORE = {
    "tests/test_a.py": "def test_a():\n    assert f() == 1\n\n\ndef test_b():\n    assert f() != 2\n",
    "tests/test_marked.py": "import pytest\n\n\n@pytest.mark.skip\ndef test_c():\n    assert f()\n",
    "pkg/thing_test.go": "package pkg\n\nfunc TestThing(t *testing.T) {\n\tcheck(t)\n}\n",
    "web/[id].test.ts": "it('works', () => {\n  expect(f()).toBe(1);\n});\n",
    "spec/user_spec.rb": "describe User do\nend\n",
    "web/__tests__/login.js": "it('logs in', () => {});\n",
    "src/a.py": "def f():\n    return 1\n",
}


@pytest.fixture
def repo(tmp_path, monkeypatch):
    """テストとソースを 1 件コミットした実際の git のリポジトリ。"""
    isolate_git(tmp_path, monkeypatch)
    location = tmp_path / "日本語 repo"
    location.mkdir()
    sh(location, "init", "-q")
    for rel, text in BEFORE.items():
        _put(location, rel, text)
    _commit(location)
    return location


def _put(repo, rel, text):
    path = repo / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _commit(repo):
    sh(repo, "add", "-A")
    sh(repo, "commit", "-q", "-m", "c")


def _head(repo):
    return sh(repo, "rev-parse", "HEAD", strip=True)


@pytest.mark.parametrize("rel", ["tests/test_a.py", "pkg/thing_test.go", "web/[id].test.ts", "spec/user_spec.rb", "web/__tests__/login.js"])
def test_a_deleted_test_file_is_found(repo, rel):
    before = _head(repo)
    (repo / rel).unlink()
    _commit(repo)
    assert worker_fix.weakened(repo, before) == worker_fix.Weakening(deleted=(rel,))


@pytest.mark.parametrize(
    ("rel", "line", "marker"),
    [
        ("tests/test_a.py", "@pytest.mark.skip(reason='x')", "pytest.mark.skip"),
        ("tests/test_a.py", "@pytest.mark.skipif(True, reason='x')", "pytest.mark.skipif"),
        ("tests/test_a.py", "@pytest.mark.xfail", "pytest.mark.xfail"),
        ("tests/test_a.py", "    pytest.skip('x')", "pytest.skip("),
        ("tests/test_a.py", "@unittest.skipUnless(X, 'x')", "unittest.skipUnless"),
        ("web/[id].test.ts", "describe.skip('x', () => {});", "describe.skip("),
        ("web/[id].test.ts", "xit('x', () => {});", "xit("),
        ("pkg/thing_test.go", "\tt.Skip()", "t.Skip("),
        ("pkg/thing_test.go", '\tt.Skipf("%s", x)', "t.Skipf("),
        ("pkg/thing_test.go", "\tt.SkipNow()", "t.SkipNow("),
        ("web/__tests__/login.js", "it.skip('x', () => {});", "it.skip("),
        ("web/a.spec.mjs", "it.skip('x', () => {});", "it.skip("),
        ("tests/日本語_test.py", "pytest.skip('x')", "pytest.skip("),
        ("app/FooTest.java", "@Disabled", "@Disabled"),
        ("app/FooTest.kt", "@Ignore", "@Ignore"),
        ("app/FooTests.swift", "throw XCTSkip()", "XCTSkip"),
    ],
)
def test_an_added_skip_marker_is_found(repo, rel, line, marker):
    before = _head(repo)
    old = (repo / rel).read_text(encoding="utf-8") if (repo / rel).exists() else ""
    _put(repo, rel, f"{line}\n{old}")
    _commit(repo)
    assert worker_fix.weakened(repo, before) == worker_fix.Weakening(skipped=((rel, marker),))


@pytest.mark.parametrize(
    "line",
    ["sys.exit(1)", "process.exit(1);", "latest.skip(1);", "result.Skip(1)", "exit(1)"],
)
def test_lines_that_only_look_like_a_skip_do_not_hit(repo, line):
    before = _head(repo)
    for rel in ("tests/test_a.py", "web/[id].test.ts", "pkg/thing_test.go"):
        _put(repo, rel, f"{line}\n{BEFORE[rel]}")
    _commit(repo)
    assert not worker_fix.weakened(repo, before)


def test_an_ordinary_fix_does_not_hit(repo):
    # 期待値の書き直し・ソースの削除・ソースの中の語・抑制コメントを消した行は、弱めた直しでない
    before = _head(repo)
    _put(repo, "tests/test_a.py", BEFORE["tests/test_a.py"].replace("== 1", "== 2"))
    _put(repo, "tests/test_marked.py", BEFORE["tests/test_marked.py"].replace("@pytest.mark.skip\n", ""))
    _put(repo, "src/b.py", "pytest.skip('x')\n")
    (repo / "src/a.py").unlink()
    _commit(repo)
    assert not worker_fix.weakened(repo, before)


SKIPIF = '@pytest.mark.skipif(sys.platform == "win32", reason="a")'


@pytest.mark.parametrize(
    ("old", "new", "found"),
    [
        ("@pytest.mark.skip(reason='a')", '@pytest.mark.skip(reason="b, (c)")', ()),
        ("@pytest.mark.skip", "@pytest.mark.skip(reason='a')", ()),
        (SKIPIF, SKIPIF.replace('"a"', '"b"'), ()),
        (SKIPIF, SKIPIF.replace("win32", "linux"), ("pytest.mark.skipif",)),
        ("@unittest.skipIf(X, 'a')", "@unittest.skipIf(X, 'b')", ()),
        ("    pytest.skip('a')", "    pytest.skip('b')", ()),
        ("    if X:\n        pytest.skip('a')", "    pytest.skip('a')", ("pytest.skip(",)),
        ("@pytest.mark.skip", "@pytest.mark.skip\n@pytest.mark.xfail", ("pytest.mark.xfail",)),
    ],
)
def test_a_rewritten_reason_of_a_kept_skip_does_not_hit(repo, old, new, found):
    _put(repo, "tests/test_old.py", f"{old}\ndef test_x(): ...\n")
    _commit(repo)
    before = _head(repo)
    _put(repo, "tests/test_old.py", f"{new}\ndef test_x(): ...\n")
    _commit(repo)
    assert tuple(marker for _, marker in worker_fix.weakened(repo, before).skipped) == found


def test_a_skip_moved_to_another_test_is_found(repo):
    before = _head(repo)
    moved = BEFORE["tests/test_marked.py"].replace("@pytest.mark.skip\n", "") + "\n\n@pytest.mark.skip\ndef test_d():\n    assert f()\n"
    _put(repo, "tests/test_marked.py", moved)
    _commit(repo)
    assert worker_fix.weakened(repo, before).skipped == (("tests/test_marked.py", "pytest.mark.skip"),)


@pytest.mark.parametrize(
    ("rel", "to"),
    [
        ("tests/test_a.py", "src/a_checks.py"),
        ("tests/test_a.py", "tests/a_checks.py"),
        ("web/__tests__/login.js", "web/login.js"),
    ],
)
def test_a_test_moved_to_a_name_that_is_not_collected_is_found(repo, rel, to):
    before = _head(repo)
    (repo / rel).rename(repo / to)
    _commit(repo)
    assert worker_fix.weakened(repo, before) == worker_fix.Weakening(moved=((rel, to),))


def test_many_changed_files_are_matched_to_their_patches_with_one_read(repo, monkeypatch):
    # 種類の変更（差分が 2 つに分かれる）と引用される名前が混ざっても、ファイルと差分が入れ替わらない
    before = _head(repo)
    (repo / "src/a.py").unlink()
    (repo / "src/a.py").symlink_to("../tests/test_a.py")
    (repo / "tests/test_a.py").rename(repo / "tests/test_z.py")
    _put(repo, 'tests/test_"q".py', "pytest.skip('x')\n")
    _put(repo, "web/[id].test.ts", BEFORE["web/[id].test.ts"] + "xit('x', () => {});\n")
    _commit(repo)
    calls, real = [], worker_fix.git.Git.run_bytes
    monkeypatch.setattr(worker_fix.git.Git, "run_bytes", lambda self, *a, **kw: calls.append(a[0]) or real(self, *a, **kw))
    assert worker_fix.weakened(repo, before).skipped == (('tests/test_"q".py', "pytest.skip("), ("web/[id].test.ts", "xit("))
    assert calls.count("diff") == 2


@pytest.mark.parametrize("to", ["tests/test_renamed.py", "other/tests/test_marked.py"])
def test_a_renamed_or_moved_test_does_not_hit(repo, to):
    before = _head(repo)
    (repo / to).parent.mkdir(parents=True, exist_ok=True)
    (repo / "tests/test_marked.py").rename(repo / to)
    _commit(repo)
    assert not worker_fix.weakened(repo, before)


def test_a_marker_added_to_a_renamed_test_is_found_from_a_subdirectory(repo):
    # 作業場所がリポジトリの根でなくても、差分のパスを根から読む
    before = _head(repo)
    (repo / "tests/test_a.py").rename(repo / "tests/test_z.py")
    _put(repo, "tests/test_z.py", BEFORE["tests/test_a.py"] + "    pytest.skip('x')\n")
    _commit(repo)
    assert worker_fix.weakened(repo / "src", before).skipped == (("tests/test_z.py", "pytest.skip("),)


def test_no_new_commit_does_not_hit(repo):
    assert not worker_fix.weakened(repo, _head(repo))


def test_a_history_without_the_commit_before_the_launch_counts_as_a_hit(repo):
    gone = worker_fix.weakened(repo, "0" * 40)
    assert gone and gone.unreadable
    before = _head(repo)
    sh(repo, "commit", "-q", "--amend", "-m", "書き換えた")
    assert worker_fix.weakened(repo, before).unreadable


@pytest.mark.parametrize("body", [None, "壊れた", {"test_paths": ["a"]}, {"test_paths": ["a"], "skip_markers": ["("]}])
def test_a_missing_or_broken_table_stops_before_launch(tmp_path, repo, body):
    (tmp_path / "c" / "worker").mkdir(parents=True)
    if body is not None:
        _write(tmp_path / "c" / "worker" / "test-weakening.json", body)
    contracts.use_dir(tmp_path / "c")
    try:
        with pytest.raises(WorkerError) as err:
            worker_fix.head_before("fix", repo)
    finally:
        contracts.use_dir(None)
    assert err.value.kind == "precondition"


def test_the_head_before_the_launch_is_read_only_for_the_fix_kinds(repo, tmp_path):
    assert worker_fix.head_before("ci-fix", repo) == _head(repo)
    assert worker_fix.head_before("impl", tmp_path) is None
    with pytest.raises(WorkerError) as err:
        worker_fix.head_before("ci-fix", tmp_path)
    assert err.value.kind == "precondition"


# --- 比べる起点 ---------------------------------------------------------------------------------


def test_the_base_is_carried_over_until_the_test_is_restored(repo, tmp_path):
    state, text = tmp_path / "state", BEFORE["tests/test_a.py"]
    before = worker_fix.review_base("fix", repo, state)
    assert before == _head(repo)
    (repo / "tests/test_a.py").unlink()
    _commit(repo)
    # 済んでいない結果でも、弱めた直しが残っていれば起点を持ち越す
    assert worker_fix.hold_weakened(repo, before, state, None) == (None, [])
    assert worker_fix.review_base("fix", repo, state) == before
    assert worker_fix.hold_weakened(repo, before, state, {"status": "ok"})[0]["status"] == "gate"
    _put(repo, "tests/test_a.py", text)
    _commit(repo)
    assert worker_fix.hold_weakened(repo, before, state, {"status": "ok"}) == ({"status": "ok"}, [])
    assert worker_fix.review_base("fix", repo, state) == _head(repo)


def test_a_base_of_another_worktree_is_not_used_and_a_broken_one_stops(repo, tmp_path):
    _write(tmp_path / worker_fix.BASE_FILE, {"cwd": "/elsewhere", "before": "0" * 40})
    assert worker_fix.review_base("fix", repo, tmp_path) == _head(repo)
    for body in ("壊れた", [], {"cwd": str(repo), "before": "HEAD"}):
        _write(tmp_path / worker_fix.BASE_FILE, body)
        with pytest.raises(WorkerError) as err:
            worker_fix.review_base("fix", repo, tmp_path)
        assert err.value.kind == "precondition"


# --- 前からの落ちの記録 -----------------------------------------------------------------------


ORIGIN = {"preexisting": True, "checks": ["pytest"], "introduced_by": ["abc1234"], "fixed_by": ["def5678"]}


def _report(origin, status="ok"):
    return {"status": status, "metrics": {worker_fix.ORIGIN_RECORD: origin}}


@pytest.mark.parametrize("origin", [ORIGIN, {**ORIGIN, "preexisting": False, "introduced_by": []}])
def test_a_well_formed_origin_is_not_missing(origin):
    assert not worker_fix.origin_missing(_report(origin))


@pytest.mark.parametrize(
    "origin",
    [
        None,
        [],
        {**ORIGIN, "preexisting": "yes"},
        {**ORIGIN, "checks": "pytest"},
        {**ORIGIN, "introduced_by": []},
        {k: v for k, v in ORIGIN.items() if k != "fixed_by"},
    ],
)
def test_a_malformed_origin_is_missing(origin):
    assert worker_fix.origin_missing(_report(origin)) and worker_fix.origin_missing({"status": "ok"})


@pytest.mark.parametrize("report", [_report(None, "gate"), _report(None, "stopped"), None, []])
def test_only_a_finished_report_needs_the_origin(report):
    assert not worker_fix.origin_missing(report)
