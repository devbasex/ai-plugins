"""`ndf worktree` のサブコマンドが結果 JSON を 1 行出す。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Callable, Optional

import pytest

from ndf import cli
from ndf.adapters.git import Completed
from ndf.contracts import result
from ndf.domains.worktree import container
from worktree_fakes import declare


def _run(capsys: pytest.CaptureFixture[str], last_result: Callable, *argv: str) -> tuple[int, dict]:
    code = cli.main(["worktree", *argv])
    out = last_result(capsys.readouterr().out)
    assert result.errors(out) == []
    return code, out


def test_create_outputs_context_keys(main_repo: Path, capsys: pytest.CaptureFixture[str], last_result: Callable) -> None:
    code, out = _run(capsys, last_result, "--cwd", str(main_repo), "create", "feat/a")
    assert code == 0 and out["status"] == result.OK
    assert out["outputs"] == {"worktree": str(main_repo.resolve() / ".worktrees" / "feat" / "a"), "branch": "feat/a"}
    code, out = _run(capsys, last_result, "--cwd", str(main_repo), "list")
    assert out["metrics"] == {"count": 1}


def test_create_without_the_root_registration_keeps_the_worktrees_out_of_git(
    main_repo: Path, run_git: Callable, capsys: pytest.CaptureFixture[str], last_result: Callable
) -> None:
    """根の `.gitignore` に `.worktrees/` が無くても作れて、根の `.gitignore` は変わらず、`git add -A` にも入らない（#4244 の 10・#4243 の 8）。"""
    (main_repo / ".gitignore").write_text("", encoding="utf-8")
    run_git(main_repo, "commit", "-q", "-am", "empty gitignore")
    code, out = _run(capsys, last_result, "--cwd", str(main_repo), "create", "feat/a")
    assert code == 0 and out["status"] == result.OK
    assert (main_repo / ".gitignore").read_text(encoding="utf-8") == ""
    assert (main_repo / ".ndf" / ".gitignore").read_text(encoding="utf-8").splitlines() == ["worktree.local.json"]
    (main_repo / ".ndf" / "worktree.local.json").write_text("{}", encoding="utf-8")
    run_git(main_repo, "add", "-A")
    assert run_git(main_repo, "diff", "--cached", "--name-only").split() == [".ndf/.gitignore"]


def test_create_goes_on_with_a_warning_when_the_ignore_line_cannot_be_added(
    main_repo: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str], last_result: Callable
) -> None:
    outside = tmp_path / "outside-ignore"
    outside.write_text("", encoding="utf-8")
    (main_repo / ".ndf" / ".gitignore").symlink_to(outside)
    code, out = _run(capsys, last_result, "--cwd", str(main_repo), "create", "feat/a")
    assert code == 0 and (main_repo / ".worktrees" / "feat" / "a").is_dir()
    assert any(".gitignore" in w for w in out["warnings"]) and outside.read_text(encoding="utf-8") == ""


def test_init_adds_the_ignore_line_to_a_repository_that_already_has_the_settings(
    main_repo: Path, capsys: pytest.CaptureFixture[str], last_result: Callable
) -> None:
    (main_repo / ".ndf" / ".gitignore").write_text("keep\n", encoding="utf-8")
    for _ in range(2):
        code, out = _run(capsys, last_result, "--cwd", str(main_repo), "init")
        assert code == 0 and out["items"][0]["written"] is False
    assert (main_repo / ".ndf" / ".gitignore").read_text(encoding="utf-8").splitlines() == ["keep", "worktree.local.json"]


def test_create_refusal_is_stopped(main_repo: Path, capsys: pytest.CaptureFixture[str], last_result: Callable) -> None:
    code, out = _run(capsys, last_result, "--cwd", str(main_repo), "create", "bad..name")
    assert code != 0 and out["cause"]["kind"] == "invalid"


def test_outside_repository_is_precondition(tmp_path: Path, capsys: pytest.CaptureFixture[str], last_result: Callable) -> None:
    code, out = _run(capsys, last_result, "--cwd", str(tmp_path), "list")
    assert out["cause"]["kind"] == "precondition"


def test_guard_and_session(main_repo: Path, capsys: pytest.CaptureFixture[str], last_result: Callable) -> None:
    code, out = _run(capsys, last_result, "--cwd", str(main_repo), "guard", "src/a.py", "issues/x.md")
    assert code == 0 and {"path": "src/a.py"} in out["items"] and {"path": "issues/x.md"} not in out["items"]
    _, out = _run(capsys, last_result, "--cwd", str(main_repo), "guard", "issues/x.md")
    assert out["items"] == []
    _, out = _run(capsys, last_result, "--cwd", str(main_repo), "session")
    assert out["items"] == [] and out["metrics"] == {"dirty": 0, "followed": False}
    (main_repo / ".gitignore").write_text(".worktrees/\nx\n", encoding="utf-8")
    _, out = _run(capsys, last_result, "--cwd", str(main_repo), "session")
    assert out["metrics"] == {"dirty": 1, "followed": False} and "1 件" in out["items"][0]["context"]


def test_guard_inside_worktree_is_silent(main_repo: Path, capsys: pytest.CaptureFixture[str], last_result: Callable) -> None:
    _run(capsys, last_result, "--cwd", str(main_repo), "create", "feat/a")
    wt = main_repo / ".worktrees" / "feat" / "a"
    _, out = _run(capsys, last_result, "--cwd", str(wt), "guard", "--unread", str(main_repo / "src" / "a.py"))
    assert out["items"] == []


def test_broken_ndf_settings_is_precondition(main_repo: Path, capsys: pytest.CaptureFixture[str], last_result: Callable) -> None:
    (main_repo / ".ndf" / "worktree.json").write_text("{", encoding="utf-8")
    _, out = _run(capsys, last_result, "--cwd", str(main_repo), "session")
    assert out["cause"]["kind"] == "precondition"


def test_init_check_and_env_subcommands(make_repo: Callable, capsys: pytest.CaptureFixture[str], last_result: Callable) -> None:
    main = make_repo(None)
    code, out = _run(capsys, last_result, "--cwd", str(main), "check")
    assert code == 0 and out["metrics"] == {"present": False}
    code, out = _run(capsys, last_result, "--cwd", str(main), "init")
    assert code == 0 and out["items"][0]["path"].endswith("worktree.json") and "outputs" not in out
    # セクションの無い設定では環境のサブコマンドは何もしない
    for argv in (("deps", str(main)), ("localenv", "mode"), ("testenv", "compose-env")):
        code, out = _run(capsys, last_result, "--cwd", str(main), *argv)
        assert code == 0 and out["status"] == result.OK


def test_check_and_create_read_the_branch_strategy(
    main_repo: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str], last_result: Callable
) -> None:
    """check はセクションのベースブランチ・本番ブランチ・スプリントの起点を出し、create --state-dir はスナップショットを書く。"""
    code, out = _run(capsys, last_result, "--cwd", str(main_repo), "check")
    assert code == 0 and {"base": "develop", "production": "main", "sprint_start": "develop"} in out["items"]
    state = tmp_path / "state"
    code, out = _run(capsys, last_result, "--cwd", str(main_repo), "create", "sprint/s1", "--state-dir", str(state))
    assert code == 0 and out["items"][0]["snapshot"]["written"] and (state / "branch-strategy.json").is_file()


def test_create_with_legacy_keys_is_stopped(main_repo: Path, capsys: pytest.CaptureFixture[str], last_result: Callable) -> None:
    """旧いキーを置いたリポジトリでは worktree を用意せず、旧いキーの位置と移行のコマンドを出す（#3672 のテスト設計の 22）。"""
    (main_repo / ".ndf" / "worktree.json").write_text(json.dumps({"version": 1, "base_branch": "develop"}), encoding="utf-8")
    code, out = _run(capsys, last_result, "--cwd", str(main_repo), "create", "sprint/s1")
    assert code != 0 and out["cause"]["kind"] == "precondition"
    assert "`.ndf/worktree.json` の `/base_branch`" in out["summary"] and "ndf project branch-strategy migrate" in out["summary"]
    assert not (main_repo / ".worktrees" / "sprint" / "s1").exists()


def test_trash_requires_approved_names(main_repo: Path, capsys: pytest.CaptureFixture[str], last_result: Callable) -> None:
    code, out = _run(capsys, last_result, "--cwd", str(main_repo), "trash", "--ref", "develop", "--yes")
    assert code != 0 and out["cause"]["kind"] == "invalid"
    code, out = _run(capsys, last_result, "--cwd", str(main_repo), "trash", "--ref", "develop")
    assert code == 0 and out["metrics"] == {"removed": 0, "candidates": 0}


REDMINE = {
    "primary": "redmine",
    "redmine": {"project": "ndf", "statuses": {"done": 5, "rejected": 6, "reopen": 2}, "branch_prefix": "feature/"},
}


def _to_redmine(main: Path, run_git: Callable) -> None:
    """メインディレクトリの設定の管理先を Redmine にする（#5418 の受け入れ条件 19）。"""
    path = main / ".ndf" / "project.json"
    doc = json.loads(path.read_text(encoding="utf-8"))
    path.write_text(json.dumps({**doc, "issues": REDMINE}), encoding="utf-8")
    run_git(main, "commit", "-q", "-am", "redmine")


def test_create_names_the_work_branch_from_the_ticket_and_summary(
    main_repo: Path, run_git: Callable, capsys: pytest.CaptureFixture[str], last_result: Callable
) -> None:
    """`--ticket` と `--summary` で `<branch_prefix><番号>-<要約>` のブランチを作る（#5418 の受け入れ条件 19）。"""
    _to_redmine(main_repo, run_git)
    code, out = _run(capsys, last_result, "--cwd", str(main_repo), "create", "--ticket", "123", "--summary", "add-x")
    assert code == 0 and out["outputs"]["branch"] == "feature/123-add-x"
    assert run_git(main_repo, "branch", "--list", "feature/123-add-x").strip()


@pytest.mark.parametrize("argv", [("--ticket", "123", "--summary", "Add_X"), ("--ticket", "123"), ("sprint/x",), ("feature/foo",)])
def test_create_on_redmine_refuses_a_new_branch_off_the_form(
    main_repo: Path, run_git: Callable, capsys: pytest.CaptureFixture[str], last_result: Callable, argv: tuple[str, ...]
) -> None:
    """要約の形の違い・新しく切る `sprint/`・形の違う `<branch_prefix>` の名前は作らずに止まる（#5418 の受け入れ条件 19）。"""
    _to_redmine(main_repo, run_git)
    code, out = _run(capsys, last_result, "--cwd", str(main_repo), "create", *argv)
    assert code == 2 and out["cause"]["kind"] == "invalid"
    assert len(run_git(main_repo, "worktree", "list").splitlines()) == 1


@pytest.mark.parametrize("branch", ["sprint/old", "feature/foo", "feat/issue-12-x"])
def test_create_on_redmine_keeps_existing_and_issue_branches(
    main_repo: Path, run_git: Callable, capsys: pytest.CaptureFixture[str], last_result: Callable, branch: str
) -> None:
    """既にあるブランチと Issue ごとのブランチは、今のとおりその名前で作る（#5418 の受け入れ条件 19）。"""
    _to_redmine(main_repo, run_git)
    if not branch.startswith("feat/"):
        run_git(main_repo, "branch", branch)
    code, out = _run(capsys, last_result, "--cwd", str(main_repo), "create", branch)
    assert code == 0 and out["outputs"]["branch"] == branch


def test_create_off_redmine_keeps_a_new_sprint_branch(main_repo: Path, capsys: pytest.CaptureFixture[str], last_result: Callable) -> None:
    code, out = _run(capsys, last_result, "--cwd", str(main_repo), "create", "sprint/x")
    assert code == 0 and out["outputs"]["branch"] == "sprint/x"


def test_testenv_env_without_shared_store_keeps_todays_output(
    main_repo: Path, run_git: Callable, capsys: pytest.CaptureFixture[str], last_result: Callable
) -> None:
    """共用のストアを設定しないと、`env` の結果 JSON に `store_prefix` が現れない（#5456 の受け入れ条件 8）。"""
    section = {"port_band": [20000, 21000], "port_roles": {"http": 1}}
    (main_repo / ".ndf" / "worktree.json").write_text(json.dumps({"version": 1, "testenv": section}), encoding="utf-8")
    run_git(main_repo, "add", "-A")
    run_git(main_repo, "commit", "-q", "-m", "declare")
    run_git(main_repo, "push", "-q", "origin", "develop")
    _run(capsys, last_result, "--cwd", str(main_repo), "create", "feat/env")
    wt = main_repo / ".worktrees" / "feat" / "env"
    code, out = _run(capsys, last_result, "--cwd", str(wt), "testenv", "env")
    assert code == 0 and out["status"] == result.OK
    assert set(out["items"][0]) == {"environment", "slot", "worktree", "branch", "ports"}
    assert set(out["metrics"]) == {"environment", "slot", "worktree", "branch", "ports"}
    assert "store_prefix" not in json.dumps(out)


def _fake_docker(monkeypatch: pytest.MonkeyPatch, rc: int) -> list[list[str]]:
    """`container.Shell.from_env` を、docker を起動しない runner を持つ `Shell` に差し替え、渡った引数を残す。"""
    calls: list[list[str]] = []

    def runner(argv: list[str], cwd: Path | None, env: object) -> Completed:
        calls.append(argv)
        return Completed(rc, "", "")

    # `has_docker` が見つける名前を docker の代わりに置く（起動はしない）
    monkeypatch.setattr(container.Shell, "from_env", classmethod(lambda cls: cls(runner=runner, docker="sh")))
    return calls


def _store_up_repo(main_repo: Path, run_git: Callable, with_store: bool, test_kinds: Optional[dict] = None) -> None:
    section: dict = {"port_band": [20000, 21000], "port_roles": {"http": 1}}
    if with_store:
        (main_repo / "docker").mkdir()
        (main_repo / "docker" / "s.yml").write_text("services: {}\n", encoding="utf-8")
        section["shared_store"] = {"project": "shared-store", "compose_files": ["docker/s.yml"], "services": ["mysql"],
                                   "prefix_env": "P", "drop_command": "true"}  # fmt: skip
    if test_kinds is not None:
        section["test_kinds"] = test_kinds
    declare(main_repo, run_git, {"testenv": section})


def test_testenv_store_up_starts_the_store(
    main_repo: Path, run_git: Callable, monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str], last_result: Callable,
) -> None:  # fmt: skip
    _store_up_repo(main_repo, run_git, True)
    calls = _fake_docker(monkeypatch, 0)
    code, out = _run(capsys, last_result, "--cwd", str(main_repo), "testenv", "store-up")
    assert code == 0 and out["status"] == result.OK and out["metrics"] == {"project": "shared-store", "services": ["mysql"]}
    assert len(calls) == 1 and calls[0][:4] == ["sh", "compose", "-p", "shared-store"] and calls[0][-4:] == ["up", "-d", "--wait", "mysql"]


def test_testenv_store_up_failure_is_a_precondition(
    main_repo: Path, run_git: Callable, monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str], last_result: Callable,
) -> None:  # fmt: skip
    _store_up_repo(main_repo, run_git, True)
    _fake_docker(monkeypatch, 1)
    code, out = _run(capsys, last_result, "--cwd", str(main_repo), "testenv", "store-up")
    assert code != 0 and out["cause"]["kind"] == "precondition" and "shared-store" in out["summary"]


def test_testenv_store_up_with_a_malformed_setting_is_a_precondition_without_docker(
    main_repo: Path, run_git: Callable, monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str], last_result: Callable,
) -> None:  # fmt: skip
    """`shared_store` の形が誤っていれば、docker を呼ばずに precondition で止まり、誤りの中身を要約に載せる。"""
    _store_up_repo(main_repo, run_git, True)
    settings = main_repo / ".ndf" / "worktree.json"
    decl = json.loads(settings.read_text(encoding="utf-8"))
    del decl["testenv"]["shared_store"]["services"]
    settings.write_text(json.dumps(decl), encoding="utf-8")
    run_git(main_repo, "commit", "-q", "-am", "malformed")
    run_git(main_repo, "push", "-q", "origin", "develop")
    calls = _fake_docker(monkeypatch, 0)
    code, out = _run(capsys, last_result, "--cwd", str(main_repo), "testenv", "store-up")
    assert code != 0 and out["cause"]["kind"] == "precondition"
    assert "共用のストアの設定が誤っている" in out["summary"] and "services" in out["summary"]
    assert calls == []


def test_testenv_store_up_without_the_setting_is_not_applicable(
    main_repo: Path, run_git: Callable, capsys: pytest.CaptureFixture[str], last_result: Callable
) -> None:
    _store_up_repo(main_repo, run_git, False)
    code, out = _run(capsys, last_result, "--cwd", str(main_repo), "testenv", "store-up")
    assert code == 0 and out["status"] == result.OK and "適用外" in out["summary"]


def test_testenv_test_with_the_store_stopped_ends_nonzero_without_running_the_test(
    main_repo: Path, run_git: Callable, monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str], last_result: Callable,
) -> None:  # fmt: skip
    """共用のストアが止まっていれば、`test` はテストのコマンドを起動せずに 0 以外で終わり、接続先と起動の手順を示す（#5456 の条件 7）。"""
    _store_up_repo(main_repo, run_git, True)
    settings = main_repo / ".ndf" / "worktree.json"
    decl = json.loads(settings.read_text(encoding="utf-8"))
    decl["testenv"]["test_kinds"] = {"unit": {"run": "touch ran"}}
    settings.write_text(json.dumps(decl), encoding="utf-8")
    run_git(main_repo, "commit", "-q", "-am", "kinds")
    run_git(main_repo, "push", "-q", "origin", "develop")
    _run(capsys, last_result, "--cwd", str(main_repo), "create", "feat/stopped")
    wt = main_repo / ".worktrees" / "feat" / "stopped"
    calls = _fake_docker(monkeypatch, 0)  # docker ps が何も返さない = 止まっている
    code, out = _run(capsys, last_result, "--cwd", str(wt), "testenv", "test", "--kind", "unit")
    assert code != 0 and out["cause"]["kind"] == "precondition"
    assert "shared-store" in out["summary"] and "mysql" in out["summary"] and "store-up" in out["summary"]
    assert not (wt / "ran").exists() and all(c[1] == "ps" for c in calls)
