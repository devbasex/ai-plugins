"""push の前の closing keywords の検証（#3129）と、そのサブコマンド。"""

from __future__ import annotations

import json

import git_sandbox
import pytest

from ndf.adapters import git
from ndf.contracts import causes
from ndf.core import worker, worker_closing


@pytest.fixture
def repo(tmp_path):
    git_sandbox.sh(tmp_path, "init", "-q", identity=True)
    git_sandbox.sh(tmp_path, "commit", "-q", "--allow-empty", "-m", "init", identity=True)
    git_sandbox.sh(tmp_path, "tag", "base", identity=True)
    return tmp_path


@pytest.mark.parametrize(
    "text", ["Fix: #12 直す", "closes #3", "Resolved owner/repo#9", "fixes  #1", "Fix:#12", "Fixes https://github.com/o/r/issues/12"]
)
def test_closing_words_hit(text):
    assert worker_closing.closing_words(text)


@pytest.mark.parametrize("text", ["Fix: 直す （#12）", "fixture #12", "Refs #3", "prefix #4"])
def test_reference_forms_do_not_hit(text):
    assert worker_closing.closing_words(text) == ()


def test_closing_commits_find_subject_and_body(repo):
    git_sandbox.sh(repo, "commit", "-q", "--allow-empty", "-m", "Fix: #12 直す", identity=True)
    git_sandbox.sh(repo, "commit", "-q", "--allow-empty", "-m", "整える", "-m", "Closes #3", identity=True)
    git_sandbox.sh(repo, "commit", "-q", "--allow-empty", "-m", "Fix: 直す （#12）", "-m", "fixture #12", identity=True)
    hits = worker_closing.closing_commits(git.Git(repo), "base")
    assert [h.subject for h in hits] == ["整える", "Fix: #12 直す"]
    assert hits[0].words == ("Closes #3",)


def test_closing_commits_report_an_unknown_base(repo):
    with pytest.raises(git.GitError):
        worker_closing.closing_commits(git.Git(repo), "no-such-ref")


def test_closing_check_refuses_before_push(repo, capsys):
    git_sandbox.sh(repo, "commit", "-q", "--allow-empty", "-m", "Fix: #12 直す", identity=True)
    code = worker.main(["closing-check", "--base", "base", "--cwd", str(repo)])
    out = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert out["cause"]["kind"] == "refused" and code == causes.exit_code("refused")
    assert out["items"][0]["words"] == ["Fix: #12"]


def test_closing_check_passes_reference_forms(repo, capsys):
    git_sandbox.sh(repo, "commit", "-q", "--allow-empty", "-m", "直す （#12）", identity=True)
    assert worker.main(["closing-check", "--base", "base", "--cwd", str(repo)]) == 0
    assert json.loads(capsys.readouterr().out.strip())["status"] == "ok"


# Redmine のチケット番号を `#<番号>` だけの形で書かない（#5418 の受け入れ条件 21）。git を起動せず、`git log` の出力を偽の runner で渡す


def _log(*commits: tuple[str, str]) -> git.Git:
    """`commits`（件名, 本文）を `closing_commits` の `git log` の出力として返す `Git`（git を起動しない）。"""
    sep, rec = worker_closing._FIELD_SEP, worker_closing._RECORD_SEP
    out = "".join(f"{i:040x}{sep}{subject}{sep}{body}{rec}\n" for i, (subject, body) in enumerate(commits, 1))
    return git.Git(None, runner=lambda args, cwd: git.Completed(0, out, ""))


@pytest.fixture
def redmine_check(monkeypatch):
    """管理先を `redmine` にし、`closing-check` が読むコミットを差し替える関数を返す。"""
    monkeypatch.setattr(worker_closing, "ref_prefix_of", lambda cwd: "redmine")
    real = worker_closing.closing_commits

    def commits(*given: tuple[str, str]) -> None:
        monkeypatch.setattr(worker_closing, "closing_commits", lambda repo, base, numbers=(): real(_log(*given), base, numbers))

    return commits


def test_closing_commits_with_numbers_hit_the_bare_refs():
    repo = _log(("直す （#123）", ""), ("整える （redmine#123）", "#9 も見た"))
    assert worker_closing.closing_commits(repo, "base") == []
    hits = worker_closing.closing_commits(repo, "base", (123,))
    assert [(h.subject, h.words) for h in hits] == [("直す （#123）", ("#123",))]


def test_ticket_ref_hits_stop_a_bare_ref_in_the_title_alone():
    assert worker_closing.ticket_ref_hits("直す （redmine#123）", "Refs redmine#123\n", (123,)) == ()
    assert worker_closing.ticket_ref_hits("直す #123", "Refs redmine#123\n", (123,)) == ("#123",)
    assert worker_closing.ticket_ref_hits("直す", "Fixes #123\n", (123,)) == ("Fixes #123",)


def test_closing_check_of_redmine_needs_the_ticket(redmine_check, tmp_path, capsys):
    code = worker.main(["closing-check", "--base", "base", "--cwd", str(tmp_path)])
    out = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert out["cause"]["kind"] == "invalid" and code == causes.exit_code("invalid") == 2
    assert "--ticket" in out["cause"]["detail"]


def test_closing_check_of_redmine_refuses_bare_refs_in_commits_and_guides_to_the_ticket_ref(redmine_check, tmp_path, capsys):
    redmine_check(("直す （#123）", ""))
    code = worker.main(["closing-check", "--base", "base", "--cwd", str(tmp_path), "--ticket", "123"])
    out = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert out["cause"]["kind"] == "refused" and code == causes.exit_code("refused")
    assert "（#R番号）" in out["cause"]["detail"]


@pytest.mark.parametrize("ref", ["#R123", "redmine#123", "R#123"])
def test_closing_check_of_redmine_refuses_a_bare_ref_in_the_title_and_the_body(redmine_check, tmp_path, capsys, ref):
    redmine_check((f"直す （{ref}）", ""))
    body = tmp_path / "body.md"
    body.write_text(f"Refs {ref}\n", encoding="utf-8")
    args = ["closing-check", "--base", "base", "--cwd", str(tmp_path), "--ticket", "123", "--body-file", str(body)]
    assert worker.main([*args, "--title", "直す"]) == 0
    capsys.readouterr()
    assert worker.main([*args, "--title", "直す #123"]) == causes.exit_code("refused")
    out = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert any("#123" in item.get("words", []) for item in out["items"])
    body.write_text("Closes #123\n", encoding="utf-8")
    assert worker.main([*args, "--title", "直す"]) == causes.exit_code("refused")


def test_ref_prefix_of_reads_the_main_directory_without_starting_git(tmp_path, monkeypatch):
    def no_git(*args, **kwargs):
        raise AssertionError("git を起動した")

    monkeypatch.setattr(git, "_start", no_git)
    main = tmp_path / "main"
    (main / ".git").mkdir(parents=True)
    (main / ".ndf").mkdir()
    (main / ".ndf" / "project.json").write_text(json.dumps({"issues": {"primary": "redmine"}}), encoding="utf-8")
    assert worker_closing.ref_prefix_of(main) == "redmine"
    (main / ".ndf" / "project.json").write_text(json.dumps({"issues": {"primary": "github"}}), encoding="utf-8")
    assert worker_closing.ref_prefix_of(main) == ""
