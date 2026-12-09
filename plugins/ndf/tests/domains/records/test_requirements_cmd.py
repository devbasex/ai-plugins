"""`ndf records requirements show`・`stamp`（`ndf.domains.records.requirements_cmd`）のテスト（#4735 の詳細設計の「読むコマンド」）。"""

from __future__ import annotations

import json
import stat
import subprocess
from pathlib import Path

import git_sandbox
import pytest

from ndf import cli
from ndf.adapters.git import Git
from ndf.contracts import result
from ndf.core import requirements_decide as rd
from ndf.domains.records import requirements_cmd

REQ = "issues/7/requirements.md"
PLAN = "issues/7/plan.md"


def _doc(number: int = 7, criteria: str = "- [ ] 甲が動く\n- [ ] 乙が動く\n") -> str:
    return f"# 要求\n\n元の Issue: https://github.com/o/r/issues/{number}\n\n## 受け入れ条件\n\n{criteria}"


def _plan(cell: str = "1・2") -> str:
    return "\n".join(
        [
            "# 7: 計画",
            "",
            "## タスク分解",
            "",
            "### Task 1: 作業",
            "",
            "## レビューの単位",
            "",
            "| 単位 | 含むタスク | 満たす受け入れ条件 |",
            "| --- | --- | --- |",
            f"| 本体 | Task 1 | {cell} |",
            "",
        ]
    )


def _commit(repo: Path, message: str) -> str:
    git_sandbox.sh(repo, "add", "-A")
    git_sandbox.sh(repo, "commit", "--allow-empty", "-qm", message)
    return git_sandbox.sh(repo, "rev-parse", "HEAD", strip=True)


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    git_sandbox.isolate_git(tmp_path, monkeypatch)
    root = tmp_path / "r"
    root.mkdir()
    git_sandbox.sh(root, "init", "-q", "-b", "main")
    git_sandbox.sh(root, "remote", "add", "origin", "https://github.com/o/r.git")
    git_sandbox.sh(root, "update-ref", "refs/remotes/origin/main", _commit(root, "root"))
    (root / REQ).parent.mkdir(parents=True)
    (root / REQ).write_text(_doc(), encoding="utf-8")
    return root


def _run(capsys: pytest.CaptureFixture[str], last_result, repo: Path, *argv: str) -> tuple[int, dict]:
    code = cli.main(["records", "--cwd", str(repo), "requirements", *argv])
    got = last_result(capsys.readouterr().out)
    assert result.errors(got, code) == []
    return code, got


def _show(capsys, last_result, repo: Path, *argv: str) -> tuple[int, dict]:
    return _run(capsys, last_result, repo, "show", "--base", "main", *argv)


def _stamp(capsys, last_result, repo: Path, plan: str = PLAN) -> tuple[int, dict]:
    return _run(capsys, last_result, repo, "stamp", "--base", "main", "--plan", plan)


def test_show_returns_one_item_for_the_repeated_number(repo: Path, capsys, last_result) -> None:
    code, got = _show(capsys, last_result, repo, "--issue", "7", "--issue", "7")
    assert code == 0
    (item,) = got["items"]
    digest = rd.criteria_list_digest(rd.criteria_of(_doc()))
    assert item == {"path": REQ, "source": "worktree", "commit": None, "issue": 7, "criteria_digest": digest, "body": _doc()}


def test_show_with_ref_reads_only_the_tree_of_the_commit(repo: Path, capsys, last_result) -> None:
    at = _commit(repo, "add")
    (repo / REQ).write_text(_doc(criteria="- [ ] 直した\n"), encoding="utf-8")
    # 設定（.ndf/project.json）も --base も無くても読める
    code, got = _run(capsys, last_result, repo, "show", "--issue", "7", "--ref", at)
    assert code == 0
    (item,) = got["items"]
    assert (item["source"], item["commit"], item["body"]) == ("tree", at, _doc())


def test_show_names_the_missing_numbers_as_gaps(repo: Path, capsys, last_result) -> None:
    code, got = _show(capsys, last_result, repo, "--issue", "7", "--issue", "9")
    assert (code != 0, got["cause"]["kind"]) == (True, "incomplete")
    assert [gap["name"] for gap in got["gaps"]] == ["#9"]


def test_show_passes_the_cause_of_the_reading(repo: Path, capsys, last_result) -> None:
    (repo / REQ).write_text(_doc(number=8), encoding="utf-8")
    code, got = _show(capsys, last_result, repo, "--issue", "7")
    assert (code != 0, got["cause"]["kind"]) == (True, "check_failed")


def test_show_without_a_base_and_a_strategy_stops(repo: Path, capsys, last_result) -> None:
    code, got = _run(capsys, last_result, repo, "show", "--issue", "7")
    assert (code != 0, got["cause"]["kind"]) == (True, "precondition")


def test_show_out_writes_the_body_owner_only_and_returns_the_path(repo: Path, tmp_path: Path, capsys, last_result) -> None:
    out = tmp_path / "out"
    out.mkdir()
    (out / "issue-7-requirements.md").write_text("前", encoding="utf-8")
    (out / "issue-7-requirements.md").chmod(0o644)
    _, got = _show(capsys, last_result, repo, "--issue", "7", "--out", str(out))
    (item,) = got["items"]
    assert "body" not in item
    written = Path(item["body_path"])
    assert written == out / "issue-7-requirements.md"
    assert written.read_text(encoding="utf-8") == _doc()
    assert stat.S_IMODE(written.stat().st_mode) == 0o600


def test_show_out_refuses_the_issues_folder_of_the_worktree(repo: Path, tmp_path: Path, capsys, last_result) -> None:
    (tmp_path / "alias").symlink_to(repo / "issues" / "7")
    at = _commit(repo, "add")
    (repo / REQ).write_text(_doc(criteria="- [ ] 未コミットの直し\n"), encoding="utf-8")
    for out in (repo / "issues" / "7", tmp_path / "alias"):
        code, got = _show(capsys, last_result, repo, "--issue", "7", "--ref", at, "--out", str(out))
        assert (code != 0, got["cause"]["kind"]) == (True, "precondition")
    assert "未コミットの直し" in (repo / REQ).read_text(encoding="utf-8")


def _new_form(repo: Path, *numbers: int) -> str:
    """番号ごとに新しい形の要求仕様書（`issues/<番号>/requirements.md`）を置いてコミットする。"""
    for n in numbers:
        (repo / "issues" / str(n)).mkdir(exist_ok=True)
        (repo / "issues" / str(n) / "requirements.md").write_text(_doc(number=n), encoding="utf-8")
    return _commit(repo, "新しい形")


def test_show_out_names_each_new_form_body_by_its_number(repo: Path, tmp_path: Path, capsys, last_result) -> None:
    at = _new_form(repo, 7, 8)
    out = tmp_path / "out"
    _, got = _show(capsys, last_result, repo, "--issue", "7", "--issue", "8", "--ref", at, "--out", str(out))
    paths = {item["issue"]: Path(item["body_path"]) for item in got["items"]}
    assert paths == {7: out / "issue-7-requirements.md", 8: out / "issue-8-requirements.md"}
    assert {n: p.read_text(encoding="utf-8") for n, p in paths.items()} == {7: _doc(number=7), 8: _doc(number=8)}


def test_show_out_refuses_the_issue_folder_of_the_new_form(repo: Path, tmp_path: Path, capsys, last_result) -> None:
    at = _new_form(repo, 7)
    edited = repo / "issues" / "7" / "requirements.md"
    edited.write_text(_doc(criteria="- [ ] 未コミットの直し\n"), encoding="utf-8")
    code, got = _show(capsys, last_result, repo, "--issue", "7", "--ref", at, "--out", str(repo / "issues" / "7"))
    assert (code != 0, got["cause"]["kind"]) == (True, "precondition")
    assert "未コミットの直し" in edited.read_text(encoding="utf-8")


def test_show_puts_the_left_legacy_form_in_the_warnings(repo: Path, capsys, last_result) -> None:
    legacy = "issues/issue-7-requirements.md"
    (repo / legacy).write_text(_doc(), encoding="utf-8")  # 旧い形も並んで残っている
    at = _new_form(repo, 7)
    code, got = _run(capsys, last_result, repo, "show", "--issue", "7", "--ref", at)
    assert code == 0
    assert [item["path"] for item in got["items"]] == [REQ]
    assert any(legacy in warning for warning in got["warnings"])


def test_show_out_writes_nothing_when_a_name_is_a_link(repo: Path, tmp_path: Path, capsys, last_result) -> None:
    (repo / "issues" / "8").mkdir()
    (repo / "issues" / "8" / "requirements.md").write_text(_doc(number=8), encoding="utf-8")
    out = tmp_path / "out"
    out.mkdir()
    target = tmp_path / "target"
    target.write_text("利用者の中身", encoding="utf-8")
    (out / "issue-8-requirements.md").symlink_to(target)
    code, got = _show(capsys, last_result, repo, "--issue", "7", "--issue", "8", "--out", str(out))
    assert (code != 0, got["cause"]["kind"]) == (True, "precondition")
    assert sorted(p.name for p in out.iterdir()) == ["issue-8-requirements.md"]
    assert target.read_text(encoding="utf-8") == "利用者の中身"


def test_stamp_writes_the_digest_line_and_returns_the_cited_sentences(repo: Path, capsys, last_result) -> None:
    (repo / PLAN).write_text(_plan(), encoding="utf-8")
    code, got = _stamp(capsys, last_result, repo)
    assert code == 0
    digest = rd.criteria_list_digest(rd.criteria_of(_doc()))
    assert [(i["issue"], i["number"], i["text"], i["criteria_digest"]) for i in got["items"]] == [
        (7, 1, "甲が動く", digest),
        (7, 2, "乙が動く", digest),
    ]
    text = (repo / PLAN).read_text(encoding="utf-8")
    assert f"受け入れ条件のハッシュ値: #7={digest}\n" in text
    assert text.replace(f"受け入れ条件のハッシュ値: #7={digest}\n\n", "") == _plan()


def test_stamp_replaces_the_old_digest_line(repo: Path, capsys, last_result) -> None:
    (repo / PLAN).write_text(_plan(), encoding="utf-8")
    _stamp(capsys, last_result, repo)
    (repo / REQ).write_text(_doc(criteria="- [ ] 乙が動く\n- [ ] 甲が動く\n"), encoding="utf-8")
    _, got = _stamp(capsys, last_result, repo)
    text = (repo / PLAN).read_text(encoding="utf-8")
    assert text.count("受け入れ条件のハッシュ値:") == 1
    assert f"#7={got['items'][0]['criteria_digest']}" in text


def test_stamp_writes_the_file_numbers_when_no_criterion_is_cited(repo: Path, capsys, last_result) -> None:
    (repo / PLAN).write_text(_plan("無し"), encoding="utf-8")
    code, got = _stamp(capsys, last_result, repo)
    assert (code, got["items"]) == (0, [])
    assert "受け入れ条件のハッシュ値: #7=" in (repo / PLAN).read_text(encoding="utf-8")


@pytest.mark.parametrize(
    ("name", "content"),
    [
        (REQ, None),
        ("issues/7/design.md", _plan()),
        ("issues/8/plan.md", _plan("7:1")),
        ("docs/7/plan.md", _plan()),
        ("issues/7/sub/plan.md", _plan()),
        ("issues/issue-7-plan.md", _plan()),
        (PLAN, "# 単位のセクションが無い\n"),
        (PLAN, _plan("3")),
    ],
)
def test_stamp_refuses_what_is_not_a_plan_of_the_issue(repo: Path, capsys, last_result, name: str, content: str | None) -> None:
    if content is not None:
        (repo / name).parent.mkdir(parents=True, exist_ok=True)
        (repo / name).write_text(content, encoding="utf-8")
    before = (repo / name).read_bytes()
    code, got = _stamp(capsys, last_result, repo, name)
    assert (code != 0, got["cause"]["kind"]) == (True, "invalid")
    assert (repo / name).read_bytes() == before


def test_stamp_refuses_a_path_through_a_missing_folder(repo: Path, capsys, last_result) -> None:
    (repo / PLAN).write_text(_plan(), encoding="utf-8")
    code, got = _stamp(capsys, last_result, repo, "no-such-parent/../issues/7/plan.md")
    assert (code != 0, got["cause"]["kind"]) == (True, "invalid")
    assert (repo / PLAN).read_text(encoding="utf-8") == _plan()


def test_stamp_refuses_a_link_to_a_plan(repo: Path, tmp_path: Path, capsys, last_result) -> None:
    real = tmp_path / "plan-real.md"
    real.write_text(_plan(), encoding="utf-8")
    (repo / PLAN).symlink_to(real)
    code, got = _stamp(capsys, last_result, repo)
    assert (code != 0, got["cause"]["kind"]) == (True, "precondition")
    assert real.read_text(encoding="utf-8") == _plan()


def test_stamp_refuses_a_huge_span_by_the_number_of_criteria_without_expanding_it(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / PLAN).parent.mkdir(parents=True)
    (tmp_path / PLAN).write_text(_plan("1〜999999999999"), encoding="utf-8")
    doc = rd.parse_doc(REQ, _doc().encode("utf-8"), source="worktree", commit=None, repo="o/r")
    monkeypatch.setattr(requirements_cmd.requirements_docs, "find", lambda numbers, **kw: [doc])
    with pytest.raises(requirements_cmd.Stop) as e:
        requirements_cmd.stamp_plan(tmp_path, PLAN, git=Git(tmp_path), repo="o/r", base="main", remote="origin")
    assert e.value.kind == "invalid"
    assert (tmp_path / PLAN).read_text(encoding="utf-8") == _plan("1〜999999999999")


def test_stamp_writes_nothing_when_the_plan_changed_after_reading(repo: Path, capsys, last_result, monkeypatch: pytest.MonkeyPatch) -> None:
    (repo / PLAN).write_text(_plan(), encoding="utf-8")
    real = requirements_cmd.requirements_docs.find

    def find(numbers, **kw):
        (repo / PLAN).write_text(_plan("1"), encoding="utf-8")
        return real(numbers, **kw)

    monkeypatch.setattr(requirements_cmd.requirements_docs, "find", find)
    code, got = _stamp(capsys, last_result, repo)
    assert (code != 0, got["cause"]["kind"]) == (True, "precondition")
    assert (repo / PLAN).read_text(encoding="utf-8") == _plan("1")


# --- pr-body（#4735 の Task 12。詳細設計の「工程へ渡す値の組み立て」） ---


class _Exec(BaseException):
    """続きのコマンドへ置き換わった（`exec_next` の差し替え。置き換わったプロセスは戻らないので、捕まえられずに抜ける）。"""


@pytest.fixture
def pr(repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict:
    """push した head（要求仕様書をコミットした HEAD）と、照会の差し替えと呼び出しの記録。"""
    head = _commit(repo, "add")
    calls: dict = {"ls_remote": 0, "gh": 0, "exec": None, "remote_head": head, "gh_repo": "O/R"}

    def remote_head(git: Git, remote: str, branch: str) -> str | None:
        calls["ls_remote"] += 1
        assert (remote, branch) == ("origin", "feat/x")
        return calls["remote_head"]

    def gh_repo_view(root: Path) -> str:
        calls["gh"] += 1
        return calls["gh_repo"]

    def exec_next(argv: list[str]) -> None:
        calls["exec"] = argv
        raise _Exec

    monkeypatch.delenv("GH_REPO", raising=False)
    monkeypatch.setattr(requirements_cmd, "remote_head", remote_head)
    monkeypatch.setattr(requirements_cmd, "gh_repo_view", gh_repo_view)
    monkeypatch.setattr(requirements_cmd, "exec_next", exec_next)
    out = tmp_path / "state" / "body.md"
    out.parent.mkdir(mode=0o700)
    out.write_text("Issue の本文\n", encoding="utf-8")
    return {**calls, "calls": calls, "head": head, "out": out}


def _pr_body(repo: Path, out: Path, *flags: str, mode: str = "standard", rest: tuple[str, ...] = ()) -> int:
    argv = ["records", "--cwd", str(repo), "requirements", "pr-body", "--issue=7", f"--mode={mode}"]
    argv += ["--branch=feat/x", "--remote=origin", f"--out={out}", *flags]
    return cli.main([*argv, *(["--", *rest] if rest else [])])


def _stopped(capsys, last_result, code: int) -> str:
    got = last_result(capsys.readouterr().out)
    assert code != 0 and result.errors(got, code) == []
    return got["cause"]["kind"]


def test_pr_body_links_the_head_and_replaces_itself_with_the_next_command(repo: Path, pr: dict, capsys) -> None:
    with pytest.raises(_Exec):
        _pr_body(repo, pr["out"], rest=("sh", "-c", "gh pr create", "feat/x"))
    assert pr["calls"]["exec"] == ["sh", "-c", "gh pr create", "feat/x"]
    assert pr["out"].read_text(encoding="utf-8") == (f"要求仕様書: [{REQ}](https://github.com/o/r/blob/{pr['head']}/{REQ})\nRefs #7\n")
    assert stat.S_IMODE(pr["out"].stat().st_mode) & 0o022 == 0
    # 結果 JSON を出さずに続きのコマンドへ置き換わる。照会は打つたびに各 1 回
    assert capsys.readouterr().out == ""
    assert (pr["calls"]["ls_remote"], pr["calls"]["gh"]) == (1, 1)


def test_pr_body_without_a_next_command_returns_ok(repo: Path, pr: dict, capsys, last_result) -> None:
    code = _pr_body(repo, pr["out"])
    got = last_result(capsys.readouterr().out)
    assert (code, got["status"]) == (0, "ok")
    assert pr["out"].read_text(encoding="utf-8").endswith("Refs #7\n")


def test_pr_body_uses_gh_repo_without_asking_gh(repo: Path, pr: dict, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GH_REPO", "github.com/o/r")
    with pytest.raises(_Exec):
        _pr_body(repo, pr["out"], rest=("true",))
    assert (pr["calls"]["ls_remote"], pr["calls"]["gh"]) == (1, 0)


@pytest.mark.parametrize("flags", [("legacy-refactor", True), ("standard", False)])
def test_pr_body_reads_nothing_for_legacy_refactor_or_no_issue(repo: Path, pr: dict, capsys, last_result, flags) -> None:
    mode, with_issue = flags
    argv = ["records", "--cwd", str(repo), "requirements", "pr-body", *(["--issue=7"] if with_issue else [])]
    code = cli.main([*argv, f"--mode={mode}", "--branch=feat/x", "--remote=origin", f"--out={pr['out']}"])
    assert (code, last_result(capsys.readouterr().out)["status"]) == (0, "ok")
    assert pr["out"].read_text(encoding="utf-8") == "Issue の本文\n"
    assert (pr["calls"]["ls_remote"], pr["calls"]["gh"]) == (0, 0)


def _refused(repo: Path, pr: dict, capsys, last_result, mode: str = "standard") -> str:
    kind = _stopped(capsys, last_result, _pr_body(repo, pr["out"], mode=mode, rest=("true",)))
    assert pr["out"].read_text(encoding="utf-8") == "Issue の本文\n"
    assert pr["calls"]["exec"] is None
    return kind


def test_pr_body_stops_when_the_head_has_no_requirements(repo: Path, pr: dict, capsys, last_result) -> None:
    # 要求仕様書を消したコミットを push した。作業場所のファイル（追跡していない）からはリンクを作らない。モードが空でも求める
    git_sandbox.sh(repo, "rm", "-q", "--cached", REQ)
    git_sandbox.sh(repo, "commit", "-qm", "drop")
    pr["calls"]["remote_head"] = git_sandbox.sh(repo, "rev-parse", "HEAD", strip=True)
    assert _refused(repo, pr, capsys, last_result, mode="") == "incomplete"


def test_pr_body_stops_when_the_worktree_differs_from_the_head(repo: Path, pr: dict, capsys, last_result) -> None:
    (repo / REQ).write_text(_doc(criteria="- [ ] 未コミットの直し\n"), encoding="utf-8")
    assert _refused(repo, pr, capsys, last_result) == "precondition"


def test_pr_body_stops_when_the_remote_head_differs(repo: Path, pr: dict, capsys, last_result) -> None:
    pr["calls"]["remote_head"] = "0" * 40
    assert _refused(repo, pr, capsys, last_result) == "precondition"


def test_pr_body_stops_when_gh_creates_in_another_repository(repo: Path, pr: dict, capsys, last_result) -> None:
    pr["calls"]["gh_repo"] = "other/r"
    assert _refused(repo, pr, capsys, last_result) == "precondition"


def test_remote_head_reads_only_the_branch_of_the_same_name(repo: Path, tmp_path: Path) -> None:
    head = _commit(repo, "add")
    bare = tmp_path / "bare.git"
    git_sandbox.sh(tmp_path, "init", "-q", "--bare", str(bare))
    git_sandbox.sh(repo, "push", "-q", str(bare), "HEAD:refs/heads/y/feat/x")
    git = Git(repo)
    # パターンの末尾が一致するだけのブランチは読まない
    assert requirements_cmd.remote_head(git, str(bare), "feat/x") is None
    git_sandbox.sh(repo, "push", "-q", str(bare), "HEAD:refs/heads/feat/x")
    assert requirements_cmd.remote_head(git, str(bare), "feat/x") == head
    with pytest.raises(requirements_cmd.Stop):
        requirements_cmd.remote_head(git, str(tmp_path / "none"), "feat/x")


class _Hub:
    """対応の記録のコメントだけを返す GitHub の代わり。"""

    repo = "o/r"

    def __init__(self, bodies: list[str]) -> None:
        from ndf.adapters.github import Authored

        self.items = [Authored("octocat", "OWNER", b) for b in bodies]

    def comments(self, number: int):
        return list(self.items)

    def trusts(self, authored) -> bool:
        return True


def _acceptance(commit: str, head: str, base: str) -> str:
    from ndf.domains.release import acceptance_record_decide as ard

    run = ard.RunEntry(21, head, base, "2026-11-01T00:00:00Z", (7,), "5d1c9e0a44b7", "standard", ())
    m = ard.AcceptanceMap(commit, None, None, (run,), {}, "1.0.0", None)
    return ard.render_acceptance(m._replace(targets=ard.first_targets(m)), 30)


def test_show_with_release_reads_the_version_deleted_after_release(
    repo: Path, capsys, last_result, monkeypatch: pytest.MonkeyPatch
) -> None:
    base = git_sandbox.sh(repo, "rev-parse", "HEAD", strip=True)
    kept = _commit(repo, "add")
    (repo / REQ).unlink()
    gone = _commit(repo, "spec")
    monkeypatch.setattr(requirements_cmd, "hub_of", lambda repo_name: _Hub([_acceptance(gone, gone, base)]))
    # 作業場所と起点のツリーには無いが、確定仕様化の前の内容を記録の SHA から読む。設定も --base も要らない
    code, got = _run(capsys, last_result, repo, "show", "--issue", "7", "--release", "30", "--version", "1.0.0")
    assert code == 0
    (item,) = got["items"]
    assert (item["source"], item["commit"], item["body"]) == ("release", kept, _doc())
    code, got = _run(capsys, last_result, repo, "show", "--issue", "7", "--release", "30", "--version", "9.9.9")
    assert (code != 0, got["cause"]["kind"]) == (True, "precondition")
    code, got = _run(capsys, last_result, repo, "show", "--issue", "7", "--release", "30")
    assert (code != 0, got["cause"]["kind"]) == (True, "invalid")


# Redmine のリポジトリの PR の本文（#5418）


def _with_tracker(tmp_path: Path, issues: dict) -> Path:
    main = tmp_path / "main"
    main.mkdir(parents=True)
    subprocess.run(["git", "init", "-q", str(main)], check=True)
    (main / ".ndf").mkdir()
    (main / ".ndf" / "project.json").write_text(json.dumps({"issues": issues}), encoding="utf-8")
    return main


def test_pr_body_takes_the_redmine_setting_only_in_a_redmine_repository(tmp_path: Path) -> None:
    redmine = {"project": "ndf", "statuses": {"done": 5, "rejected": 6, "reopen": 2}, "branch_prefix": "feature/"}
    cfg = requirements_cmd._redmine_cfg(_with_tracker(tmp_path / "r", {"primary": "redmine", "redmine": redmine}))
    assert cfg is not None and not cfg.url_public
    assert requirements_cmd._redmine_cfg(_with_tracker(tmp_path / "g", {"primary": "github"})) is None


def test_pr_body_stops_on_a_broken_redmine_setting(tmp_path: Path) -> None:
    with pytest.raises(requirements_cmd.Stop) as raised:
        requirements_cmd._redmine_cfg(_with_tracker(tmp_path, {"primary": "redmine", "redmine": {"project": "ndf"}}))
    assert raised.value.kind == "invalid"
