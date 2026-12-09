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


# Redmine のチケット番号を `#<番号>` だけの形で書かない（#5418 の受け入れ条件 21）

REDMINE = {
    "issues": {
        "primary": "redmine",
        "redmine": {"project": "ndf", "statuses": {"done": 5, "rejected": 6, "reopen": 2}, "branch_prefix": "feature/"},
    }
}


@pytest.fixture
def redmine_repo(repo):
    (repo / ".ndf").mkdir()
    (repo / ".ndf" / "project.json").write_text(json.dumps(REDMINE), encoding="utf-8")
    return repo


def test_closing_commits_with_numbers_hit_the_bare_refs(repo):
    git_sandbox.sh(repo, "commit", "-q", "--allow-empty", "-m", "直す （#123）", identity=True)
    git_sandbox.sh(repo, "commit", "-q", "--allow-empty", "-m", "整える （redmine#123）", "-m", "#9 も見た", identity=True)
    assert worker_closing.closing_commits(git.Git(repo), "base") == []
    hits = worker_closing.closing_commits(git.Git(repo), "base", (123,))
    assert [(h.subject, h.words) for h in hits] == [("直す （#123）", ("#123",))]


def test_ticket_ref_hits_stop_a_bare_ref_in_the_title_alone():
    assert worker_closing.ticket_ref_hits("直す （redmine#123）", "Refs redmine#123\n", (123,)) == ()
    assert worker_closing.ticket_ref_hits("直す #123", "Refs redmine#123\n", (123,)) == ("#123",)
    assert worker_closing.ticket_ref_hits("直す", "Fixes #123\n", (123,)) == ("Fixes #123",)


def test_closing_check_of_redmine_needs_the_ticket(redmine_repo, capsys):
    code = worker.main(["closing-check", "--base", "base", "--cwd", str(redmine_repo)])
    out = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert out["cause"]["kind"] == "invalid" and code == causes.exit_code("invalid") == 2
    assert "--ticket" in out["cause"]["detail"]


def test_closing_check_of_redmine_refuses_bare_refs_in_commits_and_guides_to_the_ticket_ref(redmine_repo, capsys):
    git_sandbox.sh(redmine_repo, "commit", "-q", "--allow-empty", "-m", "直す （#123）", identity=True)
    code = worker.main(["closing-check", "--base", "base", "--cwd", str(redmine_repo), "--ticket", "123"])
    out = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert out["cause"]["kind"] == "refused" and code == causes.exit_code("refused")
    assert "（redmine#番号）" in out["cause"]["detail"]


def test_closing_check_of_redmine_refuses_a_bare_ref_in_the_title_and_the_body(redmine_repo, tmp_path, capsys):
    git_sandbox.sh(redmine_repo, "commit", "-q", "--allow-empty", "-m", "直す （redmine#123）", identity=True)
    body = tmp_path / "body.md"
    body.write_text("Refs redmine#123\n", encoding="utf-8")
    args = ["closing-check", "--base", "base", "--cwd", str(redmine_repo), "--ticket", "123", "--body-file", str(body)]
    assert worker.main([*args, "--title", "直す"]) == 0
    capsys.readouterr()
    assert worker.main([*args, "--title", "直す #123"]) == causes.exit_code("refused")
    out = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert any("#123" in item.get("words", []) for item in out["items"])
    body.write_text("Closes #123\n", encoding="utf-8")
    assert worker.main([*args, "--title", "直す"]) == causes.exit_code("refused")


def test_closing_check_of_github_is_unchanged_without_the_new_arguments(repo, capsys):
    git_sandbox.sh(repo, "commit", "-q", "--allow-empty", "-m", "直す （#12）", identity=True)
    assert worker.main(["closing-check", "--base", "base", "--cwd", str(repo)]) == 0
