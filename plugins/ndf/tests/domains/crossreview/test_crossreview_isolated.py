"""レビューするブランチがチェックアウト中のブランチと違う起動（分けた設計 PR）は、専用の作業場所で動く（#4912）。

利用者の作業場所はスプリントブランチにいて、PR の head は別のブランチである。git は一時の origin で本物を打つ。
"""

from __future__ import annotations

import shutil
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from ndf.adapters import git
from ndf.core.converge import workspace, worktree
from ndf.domains.crossreview import drive, fixer, push, reviewed_pr, store, threads
from ndf.domains.crossreview import finish_decide as fin

from ._repos import BRANCH, Repos, commit, count_git, sh
from .test_crossreview_run import FAIL, PR, Fake, _run, _state

SPRINT = "sprint/s1"
FOUND = {"codex": [["セクション B の根拠が無い"], []], "kiro": [[], []]}
CLEAN = {"codex": [[]], "kiro": [[]]}


@pytest.fixture
def user(repos: Repos, wt: Path) -> Path:
    """スプリントブランチにいる利用者の作業場所（PR の head と同じコミットから始まる）。"""
    sh(wt, "checkout", "-q", "-b", SPRINT)
    return wt


@pytest.fixture(autouse=True)
def _pr_on_origin(monkeypatch: pytest.MonkeyPatch, hub, repos: Repos) -> None:
    monkeypatch.setattr(reviewed_pr, "fetch_repo", lambda g, remote: hub.port.repo_name)
    monkeypatch.setattr(git.Git, "push_repos", lambda self, remote: [hub.port.repo_name])
    name = hub.port.repo_name
    monkeypatch.setattr(hub.port, "read_pr", lambda: threads.ReadPr(f"{name}#{PR}", BRANCH, _origin(repos), name))


def _origin(repos: Repos) -> str:
    return sh(repos.origin, "rev-parse", BRANCH).strip()


def _head(cwd: Path) -> str:
    return sh(cwd, "rev-parse", "HEAD").strip()


def _work(state_dir: Path) -> Path:
    return store.work_path(state_dir, PR)


def _advance(repos: Repos, name: str, text: str) -> str:
    """別の書き手が PR のブランチを進める。"""
    sh(repos.other, "pull", "-q", "--rebase", "origin", BRANCH)
    commit(repos.other, name, text, f"別の書き手の {name}")
    sh(repos.other, "push", "-q", "origin", f"HEAD:refs/heads/{BRANCH}")
    return _origin(repos)


def _stopped(got: dict) -> str:
    assert (got["status"], got["cause"]["kind"]) == ("stopped", "precondition")
    return got["summary"] + got["cause"].get("detail", "")


def test_the_fix_reaches_the_pr_and_the_user_tree_follows(repos: Repos, user: Path, tmp_path: Path, capsys, monkeypatch) -> None:
    """直しは設計 PR だけへ届き、利用者の作業場所は PR の head へ早送りされる。2 回目の起動は作業場所を作り直さない。"""
    fake = Fake(tmp_path / "st", FOUND)
    code, got = _run(capsys, monkeypatch, fake, user, "--follow-base")
    assert (code, got["status"]) == (0, "ok")
    assert got["outputs"]["reviewed"]["head"] == _head(user) == _origin(repos)
    assert sh(user, "symbolic-ref", "--short", "HEAD").strip() == SPRINT and (user / "fix0.txt").is_file()
    assert {spec.cwd for spec in fake.launches} == {_work(fake.state_dir)}
    calls = count_git(monkeypatch)
    code, got = _run(capsys, monkeypatch, Fake(fake.state_dir, CLEAN), user, "--follow-base")
    assert (code, got["status"]) == (0, "ok")
    assert not [c for c in calls if c[:2] == ["worktree", "add"] or c[0] in ("merge", "reset", "clean")]


def test_commits_of_the_user_are_merged_and_never_published(repos: Repos, user: Path, tmp_path: Path, capsys, monkeypatch) -> None:
    """手元にだけあるコミットも、起動の間に積んだコミットも PR へ送らず、利用者のブランチに残したまま PR の head をマージする。"""
    commit(user, "secret.txt", "未公開", "手元だけ")
    fake = Fake(tmp_path / "st", FOUND)
    fake.after_commit = lambda: commit(user, "later.txt", "途中", "起動の間に積んだ")
    code, got = _run(capsys, monkeypatch, fake, user)
    assert (code, got["status"]) == (0, "ok")
    published = sh(repos.origin, "ls-tree", "--name-only", BRANCH).split()
    assert "fix0.txt" in published and not {"secret.txt", "later.txt"} & set(published)
    assert all((user / n).is_file() for n in ("secret.txt", "later.txt", "fix0.txt"))
    assert git.Git(user).is_ancestor(_origin(repos), "HEAD")


def _ignore(cwd: Path, pattern: str) -> None:
    exclude = sh(cwd, "rev-parse", "--path-format=absolute", "--git-path", "info/exclude").strip()
    Path(exclude).write_text(f"{pattern}\n", encoding="utf-8")


@pytest.mark.parametrize("ahead", [False, True])
@pytest.mark.parametrize(("obstacle", "named"), [("ignored", "a.dat"), ("dirty", "doc.md"), ("conflict", "fix0.txt")])
def test_a_tree_that_cannot_follow_is_left_as_it_is(
    repos: Repos, user: Path, tmp_path: Path, capsys, monkeypatch, obstacle: str, named: str, ahead: bool
) -> None:
    """無視するファイルの上書き・未コミットの変更・マージの衝突があれば、作業場所を変えずに理由とパスを示して止まる。"""
    if ahead:
        commit(user, "local.txt", "手元", "手元だけ")
    if obstacle == "ignored":
        _ignore(user, "*.dat")
        (user / "a.dat").write_text("手元の無視ファイル", encoding="utf-8")
        _advance(repos, "a.dat", "追跡する a")
    elif obstacle == "dirty":
        (user / "doc.md").write_text("書きかけ", encoding="utf-8")
    else:
        commit(user, "fix0.txt", "手元の別の中身", "衝突する")
    before, text = _head(user), (user / named).read_text(encoding="utf-8")
    _, got = _run(capsys, monkeypatch, Fake(tmp_path / "st", FOUND), user)
    assert named in _stopped(got)
    assert (_head(user), (user / named).read_text(encoding="utf-8")) == (before, text)
    assert git.Git(user).commit_or_none(git.MERGE_HEAD) is None


def test_a_pr_moved_during_the_review_stops_without_moving_the_tree(repos: Repos, user: Path, tmp_path: Path, capsys, monkeypatch) -> None:
    """レビュー中に別の担当が PR を進めると、`reviewed` が決まっていても作業場所を動かさずに止まる。"""
    before, moved = _head(user), []

    class Moving(Fake):
        def __call__(self, spec):
            if spec.agent == "codex":
                moved.append(_advance(repos, "theirs.txt", "別のバージョン"))
            return super().__call__(spec)

    _, got = _run(capsys, monkeypatch, Moving(tmp_path / "st", CLEAN), user, "--follow-base")
    said = _stopped(got)
    assert got["outputs"]["reviewed"]["head"] == before
    assert before in said and moved[0] in said
    assert _head(user) == before


def test_without_a_reviewed_head_the_tree_is_not_moved(repos: Repos, user: Path, tmp_path: Path, capsys, monkeypatch) -> None:
    """一部の相手役が読めずに `reviewed` が null なら、PR の head が先へ進んでいても作業場所を動かさない。"""
    _advance(repos, "theirs.txt", "別のバージョン")
    before = _head(user)
    fake = Fake(tmp_path / "st", {"codex": [[]], "kiro": [FAIL, FAIL], "claude": [FAIL, FAIL]})
    _, got = _run(capsys, monkeypatch, fake, user, "--follow-base")
    assert got["status"] == "stopped" and got["outputs"]["reviewed"] is None
    assert _head(user) == before


def test_the_checked_out_branch_is_reviewed_in_place(repos: Repos, wt: Path, tmp_path: Path, capsys, monkeypatch) -> None:
    """レビューするブランチがチェックアウト中のブランチと同じなら、専用の作業場所を作らない。"""
    fake = Fake(tmp_path / "st", CLEAN)
    assert _run(capsys, monkeypatch, fake, wt)[0] == 0
    assert not _work(fake.state_dir).exists() and {spec.cwd for spec in fake.launches} == {wt}


def test_a_broken_workspace_is_made_again(repos: Repos, user: Path, tmp_path: Path, capsys, monkeypatch) -> None:
    """登録の消えた作業場所は消さずに移し、ディレクトリの消えた登録は片付けて、どちらも作り直す。"""
    state_dir = tmp_path / "st"
    _work(state_dir).mkdir(parents=True)
    (_work(state_dir) / "kept.txt").write_text("残り", encoding="utf-8")
    assert _run(capsys, monkeypatch, Fake(state_dir, CLEAN), user)[0] == 0
    assert [p.name for p in (store.leftover_path(state_dir, PR)).rglob("*.txt")] == ["kept.txt"]
    shutil.rmtree(_work(state_dir))
    assert _run(capsys, monkeypatch, Fake(state_dir, CLEAN), user)[0] == 0


def test_a_fix_stopped_before_the_push_is_resent(repos: Repos, user: Path, tmp_path: Path, capsys, monkeypatch) -> None:
    """修正を記録してから送る前に止まった起動を再実行すると、修正を載せ直して送り、止まった所から続く。"""
    state_dir = tmp_path / "st"
    with monkeypatch.context() as m:
        m.setattr(fixer.push, "push_fix", lambda *a, **k: (_ for _ in ()).throw(git.GitError("切れた")))
        assert _run(capsys, m, Fake(state_dir, FOUND), user)[1]["status"] == "stopped"
    tip = _advance(repos, "theirs.txt", "別のバージョン")
    code, got = _run(capsys, monkeypatch, Fake(state_dir, CLEAN), user)
    assert (code, got["status"]) == (0, "ok")
    assert "fix0.txt" in sh(repos.origin, "ls-tree", "--name-only", BRANCH) and git.Git(user).is_ancestor(tip, "HEAD")
    assert _state(state_dir)["findings"][0]["outcome"] == fin.FIXED and not (store.leftover_path(state_dir, PR)).exists()


def test_a_lost_fix_returns_its_findings_to_the_fixer(repos: Repos, user: Path, tmp_path: Path, capsys, monkeypatch) -> None:
    """載せ直せなかった修正は保存し、PR に届いていない「直した」を未解決へ戻して、修正担当がもう一度直す。"""
    state_dir = tmp_path / "st"
    with monkeypatch.context() as m:
        m.setattr(fixer.push, "push_fix", lambda *a, **k: (_ for _ in ()).throw(git.GitError("切れた")))
        _run(capsys, m, Fake(state_dir, FOUND), user)
    _advance(repos, "fix0.txt", "衝突する別の中身")
    resend, seen = drive._resend, []

    def observed(run, synced):
        resend(run, synced)
        seen.append(run.journal.rows["r1-1"]["outcome"])

    monkeypatch.setattr(drive, "_resend", observed)
    _run(capsys, monkeypatch, Fake(state_dir, CLEAN), user)
    assert seen == [fin.UNRESOLVED]
    assert len(list((store.leftover_path(state_dir, PR)).rglob("*.patch"))) == 1


def test_sweeping_the_state_unregisters_the_workspace(repos: Repos, user: Path, tmp_path: Path) -> None:
    """古い PR の保存先を消すとき、専用の作業場所の登録も外す。"""
    layout = store.layout_for(None, "o/r", repos.main)
    work = _work(layout.pr_dir(PR))
    workspace.detached_workspace(git.Git(user), work, "HEAD", tool="cross-review", pr=PR)
    later = datetime.now(timezone.utc) + timedelta(days=400)
    assert store.sweep(layout, later, lambda pr: True) == []
    assert not layout.pr_dir(PR).exists() and str(work) not in sh(repos.main, "worktree", "list")


# --- 同期（`workspace.sync_clean`） -------------------------------------------------------------


@pytest.fixture
def own(repos: Repos, user: Path, tmp_path: Path) -> git.Git:
    return workspace.detached_workspace(git.Git(user), tmp_path / "own", "HEAD", tool="cross-review", pr=PR)


def _sync(g: git.Git, keep: Path, **kwargs) -> worktree.SyncResult:
    return workspace.sync_clean(g, BRANCH, "origin", keep, base_branch="main", **kwargs)


def _kept(keep: Path) -> dict[str, str]:
    """保存した残りの、日時のディレクトリからの相対パス → 中身。"""
    files = [p for p in keep.rglob("*") if p.is_file()]
    return {"/".join(p.relative_to(keep).parts[1:]): p.read_text(encoding="utf-8") for p in files}


def test_a_clean_workspace_at_the_tip_is_not_rewritten(repos: Repos, own: git.Git, tmp_path: Path, monkeypatch) -> None:
    calls = count_git(monkeypatch)
    got = _sync(own, tmp_path / "keep")
    assert (got.before, got.after, got.replayed, got.remote) == (_origin(repos), _origin(repos), 0, _origin(repos))
    assert got.base == sh(repos.origin, "rev-parse", "main").strip()
    assert not {"reset", "clean", "checkout", "cherry-pick", "format-patch"} & {c[0] for c in calls}
    assert not (tmp_path / "keep").exists()


def test_leftovers_are_kept_and_the_workspace_starts_from_the_tip(repos: Repos, own: git.Git, tmp_path: Path) -> None:
    """記録の無いコミット・未コミットの変更・未追跡のファイルは保存し、先頭の変更の無い状態から始める。ブランチは動かさない。"""
    cwd = own.workdir()
    sh(cwd, "checkout", "-q", "-b", "made-by-fixer")
    mine = commit(cwd, "half.txt", "途中のコミット", "途中")
    (cwd / "doc.md").write_text("書きかけの行\n", encoding="utf-8")
    (cwd / "note.txt").write_text("調査", encoding="utf-8")
    tip = _advance(repos, "theirs.txt", "別のバージョン")
    got = _sync(own, tmp_path / "keep")
    assert (got.after, got.replayed, _head(cwd)) == (tip, 0, tip)
    assert sh(cwd, "status", "--porcelain") == "" and sh(repos.main, "rev-parse", "made-by-fixer").strip() == mine
    kept = _kept(tmp_path / "keep")
    assert kept["untracked/note.txt"] == "調査" and "書きかけの行" in kept["uncommitted.diff"]
    assert [v for k, v in kept.items() if k.startswith("commits/") and "途中のコミット" in v]


def test_an_ignored_file_is_copied_only_when_the_tip_overwrites_it(repos: Repos, own: git.Git, tmp_path: Path) -> None:
    cwd = own.workdir()
    _ignore(cwd, "*.dat")
    (cwd / "a.dat").write_text("手元の a", encoding="utf-8")
    (cwd / "b.dat").write_text("手元の b", encoding="utf-8")
    _advance(repos, "a.dat", "追跡する a")
    _sync(own, tmp_path / "keep")
    assert (cwd / "a.dat").read_text(encoding="utf-8") == "追跡する a" and (cwd / "b.dat").is_file()
    assert _kept(tmp_path / "keep") == {"untracked/a.dat": "手元の a"}


def test_recorded_commits_are_replayed_on_the_tip(repos: Repos, own: git.Git, tmp_path: Path) -> None:
    commit(own.workdir(), "fix.txt", "直した", "直す")
    tip = _advance(repos, "theirs.txt", "別のバージョン")
    got = _sync(own, tmp_path / "keep", resumable=True)
    assert (got.replayed, got.remote, got.after) == (1, tip, _head(own.workdir()))
    assert (own.workdir() / "fix.txt").is_file() and not (tmp_path / "keep").exists()


def test_a_stopped_rebase_is_undone_before_the_replay(repos: Repos, own: git.Git, tmp_path: Path) -> None:
    """載せ直しの途中で止まった作業場所も、途中の rebase を残さずに続ける。"""
    cwd = own.workdir()
    commit(cwd, "fix.txt", "直した", "直す")
    tip = _advance(repos, "fix.txt", "別の中身")
    sh(cwd, "fetch", "-q", "origin")
    assert own.attempt("rebase", tip).returncode != 0
    got = _sync(own, tmp_path / "keep", resumable=True)
    assert (got.replayed, _head(cwd)) == (0, tip)
    assert own.attempt("rebase", "--abort").returncode != 0 and len(_kept(tmp_path / "keep")) == 1


# --- 範囲を決めた push（`push.push_fix` の `fixed`） --------------------------------------------


def test_only_the_fixed_commit_is_sent(repos: Repos, own: git.Git) -> None:
    cwd = own.workdir()
    base = _head(cwd)
    sha = commit(cwd, "fix.txt", "直した", "直す")
    commit(cwd, "later.txt", "後", "後から積んだ")
    assert push.push_fix(own, BRANCH, sha, fixed=push.FixedRange(base, sha)).ok
    assert _origin(repos) == sha


@pytest.mark.parametrize("mixed", [False, True])
def test_a_replayed_push_sends_only_the_allowed_commits(repos: Repos, own: git.Git, mixed: bool) -> None:
    """拒まれて載せ直した後、許した範囲の載せ直しだけなら送り、ほかのコミットが混ざれば送らない。"""
    cwd = own.workdir()
    if mixed:
        commit(cwd, "secret.txt", "未公開", "範囲の外")
    base = _head(cwd)
    sha = commit(cwd, "fix.txt", "直した", "直す")
    tip = _advance(repos, "theirs.txt", "別のバージョン")
    got = push.push_fix(own, BRANCH, sha, fixed=push.FixedRange(base, sha))
    if mixed:
        assert (got.ok, got.reason, _origin(repos)) == (False, push.OUTSIDE_BOUNDARY, tip)
        assert sh(cwd, "show", "-s", "--format=%s", *got.conflicts).strip() == "範囲の外"
    else:
        assert (got.ok, got.rebased, _origin(repos)) == (True, True, _head(cwd))
