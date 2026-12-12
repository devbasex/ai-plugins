"""レビューするブランチがチェックアウト中のブランチと違う起動（分けた設計 PR）は、専用の作業場所で動く（#4912）。

利用者の作業場所はスプリントブランチにいて、PR の head は別のブランチである。git は一時の origin で本物を打つ。
"""

from __future__ import annotations

import shutil
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

from ndf.adapters import git, git_remote
from ndf.core.converge import workspace, worktree
from ndf.domains.crossreview import drive, drive_resume, fixer, push, reviewed_pr, settings, store, threads
from ndf.domains.crossreview import finish_decide as fin
from ndf.domains.crossreview import rounds_decide as rd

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
    monkeypatch.setattr(git_remote, "push_url", lambda g, repo, url=None, remote=None: (str(repos.origin), []))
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


@pytest.mark.parametrize("registered_here", [False, True])
def test_a_directory_without_a_registration_is_not_moved(
    repos: Repos, user: Path, tmp_path: Path, capsys, monkeypatch, registered_here: bool
) -> None:
    """登録の無いディレクトリは、`.git` がこのリポジトリを指していても利用者のものかもしれないので、動かさずに止まる。"""
    state_dir = tmp_path / "st"
    _work(state_dir).mkdir(parents=True)
    (_work(state_dir) / "kept.txt").write_text("残り", encoding="utf-8")
    if registered_here:
        (_work(state_dir) / ".git").write_text(f"gitdir: {repos.main}/.git/worktrees/gone\n", encoding="utf-8")
    _, got = _run(capsys, monkeypatch, Fake(state_dir, CLEAN), user)
    assert str(_work(state_dir)) in _stopped(got) and (_work(state_dir) / "kept.txt").read_text(encoding="utf-8") == "残り"


def test_a_registration_without_its_directory_is_made_again(repos: Repos, user: Path, tmp_path: Path, capsys, monkeypatch) -> None:
    """ディレクトリの消えた登録は片付けて作り直す。"""
    state_dir = tmp_path / "st"
    for _ in range(2):
        assert _run(capsys, monkeypatch, Fake(state_dir, CLEAN), user)[0] == 0
        shutil.rmtree(_work(state_dir))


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
    assert _sweep_later(layout) == []
    assert not layout.pr_dir(PR).exists() and str(work) not in sh(repos.main, "worktree", "list")


def _sweep_later(layout: store.Layout) -> list[str]:
    return store.sweep(layout, datetime.now(timezone.utc) + timedelta(days=400), lambda pr: True)


@pytest.mark.parametrize(
    "held",
    [
        "登録の無い作業場所",
        "同期の退避先",
        "未追跡のファイル",
        "生成物の名前の下",
        "無視するファイル",
        "無視するキャッシュの中",
        "未コミットの変更",
        "送っていないコミット",
    ],
)
def test_sweeping_leaves_what_only_a_person_can_discard(repos: Repos, user: Path, tmp_path: Path, held: str) -> None:
    """NDF が作ったと確かめられないものと、作業場所にしか無い変更は、動かさず消さずに場所を知らせる。"""
    layout = store.layout_for(None, "o/r", repos.main)
    directory = layout.pr_dir(PR)
    place = _work(directory)
    if held == "同期の退避先":
        place = store.leftover_path(directory, PR)
    if held in ("登録の無い作業場所", "同期の退避先"):
        place.mkdir(parents=True)
    else:
        workspace.detached_workspace(git.Git(user), place, "HEAD", tool="cross-review", pr=PR)
    name = {"未コミットの変更": "doc.md", "生成物の名前の下": "node_modules/mine.txt"}.get(held, "mine.txt")
    name = ".pytest_cache/README.md" if held == "無視するキャッシュの中" else name
    (place / name).parent.mkdir(exist_ok=True)
    if held in ("無視するファイル", "無視するキャッシュの中"):
        _ignore(place, name.split("/")[0])
    if held == "送っていないコミット":
        commit(place, name, "手元の中身", "手元だけ")
    else:
        (place / name).write_text("手元の中身", encoding="utf-8")
    [note] = _sweep_later(layout)
    assert str(place) in note and (place / name).read_text(encoding="utf-8") == "手元の中身"


@pytest.mark.parametrize("kind", ["clone", "worktree"])
def test_a_place_of_another_use_is_never_reset(repos: Repos, user: Path, tmp_path: Path, capsys, monkeypatch, kind: str) -> None:
    """保存先に別の clone か別用途の作業場所があれば、中身を変えず、移さずに止まる。掃除でも消さない。"""
    layout = store.layout_for(None, "o/r", repos.main)
    state_dir = layout.pr_dir(PR)
    work = _work(state_dir)
    work.parent.mkdir(parents=True)
    if kind == "clone":
        sh(tmp_path, "clone", "-q", str(repos.origin), str(work))
    else:
        sh(repos.main, "worktree", "add", "-q", "--detach", str(work))
    (work / "doc.md").write_text("書きかけ", encoding="utf-8")
    (work / "mine.txt").write_text("未追跡", encoding="utf-8")
    _, got = _run(capsys, monkeypatch, Fake(state_dir, CLEAN), user)
    assert str(work) in _stopped(got)
    [note] = _sweep_later(layout)
    assert str(state_dir) in note
    assert [(work / n).read_text(encoding="utf-8") for n in ("doc.md", "mine.txt")] == ["書きかけ", "未追跡"]


def test_a_clone_put_in_place_of_the_workspace_is_never_reset(repos: Repos, user: Path, tmp_path: Path) -> None:
    """古い登録と lock が残っていても、その場所の `.git` が登録を指していなければ、NDF が作ったものと読まない。"""
    place = tmp_path / "own"
    workspace.detached_workspace(git.Git(user), place, "HEAD", tool="cross-review", pr=PR)
    shutil.rmtree(place)
    sh(tmp_path, "clone", "-q", str(repos.origin), str(place))
    with pytest.raises(worktree.NotOwned):
        workspace.detached_workspace(git.Git(user), place, "HEAD", tool="cross-review", pr=PR)


def test_the_first_review_fetches_once(repos: Repos, user: Path, tmp_path: Path, capsys, monkeypatch) -> None:
    """初回も、PR の head と比較元を同期の 1 回の取得で読む。"""
    calls = count_git(monkeypatch)
    assert _run(capsys, monkeypatch, Fake(tmp_path / "st", CLEAN), user)[0] == 0
    assert len([c for c in calls if c[0] == "fetch"]) == 1


def test_a_branch_switched_during_the_review_is_not_moved(repos: Repos, user: Path, tmp_path: Path, capsys, monkeypatch) -> None:
    """レビューの間に利用者がブランチを切り替えたら、切り替え先へ PR の変更を入れずに止まる。"""
    before = _head(user)
    fake = Fake(tmp_path / "st", FOUND)
    fake.after_commit = lambda: sh(user, "checkout", "-q", "-b", "another")
    _, got = _run(capsys, monkeypatch, fake, user)
    said = _stopped(got)
    assert SPRINT in said and "another" in said
    assert _head(user) == before


@pytest.mark.parametrize(("wrong", "resend"), [("push 先", False), ("push 先", True), ("ブランチ", True), ("先頭", True)])
def test_a_fix_is_sent_only_to_the_head_of_the_pr(
    repos: Repos, user: Path, tmp_path: Path, capsys, monkeypatch, hub, wrong: str, resend: bool
) -> None:
    """初めの送信でも送り直しでも、push 先か、head のブランチか、取得した先頭が PR と違えば送らない。原因を直して再実行すれば送り直す。"""
    state_dir, before, name = tmp_path / "st", _origin(repos), hub.port.repo_name
    if resend:
        with monkeypatch.context() as m:
            m.setattr(fixer.push, "push_fix", lambda *a, **k: (_ for _ in ()).throw(git.GitError("切れた")))
            _run(capsys, m, Fake(state_dir, FOUND), user)
    with monkeypatch.context() as m:
        if wrong == "push 先":
            m.setattr(git_remote, "push_url", lambda g, repo, url=None, remote=None: (None, ["別のリポジトリ"]))
        else:
            branch, head = ("feat/other", before) if wrong == "ブランチ" else (BRANCH, "f" * 40)
            m.setattr(hub.port, "read_pr", lambda: threads.ReadPr(f"{name}#{PR}", branch, head, name))
        assert _run(capsys, m, Fake(state_dir, FOUND), user)[1]["status"] == "stopped"
    assert _origin(repos) == before
    _run(capsys, monkeypatch, Fake(state_dir, CLEAN), user)
    assert "fix0.txt" in sh(repos.origin, "ls-tree", "--name-only", BRANCH)


def test_only_the_recorded_fix_is_resent(repos: Repos, user: Path, tmp_path: Path, capsys, monkeypatch) -> None:
    """送れなかった修正の後に作業場所へ積まれたコミットは、送らずに保存する。"""
    state_dir = tmp_path / "st"
    with monkeypatch.context() as m:
        m.setattr(fixer.push, "push_fix", lambda *a, **k: (_ for _ in ()).throw(git.GitError("切れた")))
        _run(capsys, m, Fake(state_dir, FOUND), user)
    commit(_work(state_dir), "secret.txt", "未公開", "後から積んだ")
    assert _run(capsys, monkeypatch, Fake(state_dir, CLEAN), user)[0] == 0
    published = sh(repos.origin, "ls-tree", "--name-only", BRANCH).split()
    assert "fix0.txt" in published and "secret.txt" not in published
    assert [p for p in store.leftover_path(state_dir, PR).rglob("*.patch") if "secret.txt" in p.read_text(encoding="utf-8")]


def test_a_fix_refused_for_its_range_is_not_resent(repos: Repos, user: Path, tmp_path: Path, capsys, monkeypatch) -> None:
    """範囲の外のコミットが混ざって送るのをやめた修正は、再実行しても送らずに保存し、指摘を未解決へ戻す。"""
    state_dir, before = tmp_path / "st", _origin(repos)
    refused = push.PushResult(False, True, before, "h", push.OUTSIDE_BOUNDARY, ("h",))
    with monkeypatch.context() as m:
        m.setattr(fixer.push, "push_fix", lambda *a, **k: refused)
        assert _run(capsys, m, Fake(state_dir, FOUND), user)[1]["status"] == "stopped"
    resend, seen = drive._resend, []

    def observed(run, synced):
        resend(run, synced)
        seen.append((run.journal.rows["r1-1"]["outcome"], _origin(repos)))

    monkeypatch.setattr(drive, "_resend", observed)
    _run(capsys, monkeypatch, Fake(state_dir, CLEAN), user)
    assert seen == [(fin.UNRESOLVED, before)]
    assert len(list(store.leftover_path(state_dir, PR).rglob("*.patch"))) == 1


@pytest.mark.parametrize("recorded", [True, False])
def test_a_fix_stopped_before_its_result_is_read_resumes_from_its_range(
    repos: Repos, user: Path, tmp_path: Path, capsys, monkeypatch, recorded: bool
) -> None:
    """結果を読み込む前に止まった修正は、修正担当の直後に範囲を保存していれば送り直す。保存の前なら、結果ファイルがあっても送らずに
    退避し、PR が進んでいても今の HEAD から範囲を作らず、未解決へ戻した指摘と一度に保存する。"""
    state_dir = tmp_path / "st"
    with monkeypatch.context() as m:
        m.setattr(fixer, "take_fix" if recorded else "_save_range", lambda *a, **k: (_ for _ in ()).throw(git.GitError("切れた")))
        assert _run(capsys, m, Fake(state_dir, FOUND), user)[1]["status"] == "stopped"
    tip = _advance(repos, "theirs.txt", "別のバージョン")
    resend, saved, sent = drive._resend, [], []

    def observed(run, synced):
        saved.append(_state(state_dir))
        resend(run, synced)
        sent.append(_origin(repos))

    monkeypatch.setattr(drive, "_resend", observed)
    _run(capsys, monkeypatch, Fake(state_dir, CLEAN), user)
    fix, outcome = saved[0]["rounds"][0]["fix"], saved[0]["findings"][0]["outcome"]
    assert (fix[rd.ADVANCED], rd.START_COMMIT in fix, outcome) == (recorded, recorded, fin.FIXED if recorded else fin.UNRESOLVED)
    assert rd.FIX_RANGE not in saved[0]["rounds"][0]
    assert (sent[0] != tip) is recorded
    assert len(list(store.leftover_path(state_dir, PR).rglob("*.patch"))) == (0 if recorded else 1)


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


def test_an_ignored_file_at_a_path_removed_from_the_index_is_kept(repos: Repos, own: git.Git, tmp_path: Path) -> None:
    """HEAD が先頭と同じでも、reset が上書きする未追跡のファイルは先に写す。"""
    cwd = own.workdir()
    _ignore(cwd, "doc.md")
    sh(cwd, "rm", "-q", "--cached", "doc.md")
    (cwd / "doc.md").write_text("手元の中身", encoding="utf-8")
    _sync(own, tmp_path / "keep")
    assert _kept(tmp_path / "keep")["untracked/doc.md"] == "手元の中身"
    assert sh(cwd, "status", "--porcelain") == ""


def test_recorded_commits_are_replayed_on_the_tip(repos: Repos, own: git.Git, tmp_path: Path) -> None:
    base = _head(own.workdir())
    fix = commit(own.workdir(), "fix.txt", "直した", "直す")
    tip = _advance(repos, "theirs.txt", "別のバージョン")
    got = _sync(own, tmp_path / "keep", fixed=(base, fix))
    assert (got.replayed, got.remote, got.after) == (1, tip, _head(own.workdir()))
    assert (own.workdir() / "fix.txt").is_file() and not (tmp_path / "keep").exists()


def test_commits_before_the_recorded_range_are_not_replayed(repos: Repos, own: git.Git, tmp_path: Path) -> None:
    """記録の範囲の前にある、PR に無いコミットは、載せ直さずに保存する。"""
    cwd = own.workdir()
    base = commit(cwd, "secret.txt", "未公開", "PR から外した")
    fix = commit(cwd, "fix.txt", "直した", "直す")
    got = _sync(own, tmp_path / "keep", fixed=(base, fix))
    assert got.replayed == 1 and (cwd / "fix.txt").is_file() and not (cwd / "secret.txt").exists()
    assert [v for v in _kept(tmp_path / "keep").values() if "未公開" in v]


def test_a_range_that_does_not_descend_from_its_start_is_not_replayed(repos: Repos, own: git.Git, tmp_path: Path) -> None:
    cwd = own.workdir()
    tip = _head(cwd)
    other = commit(cwd, "other.txt", "別の作業", "別の作業")
    sh(cwd, "reset", "-q", "--hard", tip)
    start = commit(cwd, "start.txt", "始まり", "始まり")
    assert _sync(own, tmp_path / "keep", fixed=(start, other)).replayed == 0
    assert _head(cwd) == tip


def test_only_the_range_recorded_by_ndf_is_resent(tmp_path: Path) -> None:
    """送り直す範囲は状態ファイルの記録だけから読む。読み込んでいない結果ファイルは、範囲のキーが書いてあっても使わない。"""
    ref = store.state_pr(tmp_path, PR)
    cfg = settings.RunConfig(tmp_path, BRANCH, "main", PR, tmp_path, False, ("codex",))
    pending = store.fix_result_path(tmp_path, ref)
    store.write_object(pending, {"pr": PR, "commit": "c1", rd.START_COMMIT: "s1", rd.LAST_COMMIT: "secret"})

    def unsent(**last) -> push.FixedRange | None:
        store.write_object(ref.path, {"pr": PR, "rounds": [{"round": 1, "head": "h0", **last}]})
        return reviewed_pr.unsent_fix(cfg)

    recorded = {rd.START_COMMIT: "h0", rd.LAST_COMMIT: "c1"}
    want = push.FixedRange("h0", "c1")
    assert (unsent(), unsent(fix={"commit": "c1"}), unsent(fix=recorded)) == (None, None, want)
    assert unsent(fix={"pushed": "p1"}, test_fixes=[recorded]) == want
    assert unsent(fix={"pushed": "p1"}, fix_range=recorded) == want
    pending.write_text('{"pr": ', encoding="utf-8")  # 書きかけの結果の修正は送らない
    assert unsent(fix_range=recorded) is None
    pending.unlink()  # 結果の無い修正は読み込めないので、範囲だけでは載せ直さない
    assert unsent(fix_range=recorded) is None


@pytest.mark.parametrize("pending", [True, False])
@pytest.mark.parametrize(("reported", "sent"), [("c1", True), ("c2", True), (None, True), ("other", False), ("missing", False)])
def test_a_fix_without_its_reported_commit_is_not_resent(tmp_path: Path, pending: bool, reported: str | None, sent: bool) -> None:
    """報告されたコミットが範囲の最後の祖先でないか手元に無ければ、結果を読み込む前でも後でも、範囲を載せ直さない。"""

    def is_ancestor(sha: str, of: str) -> bool:
        assert sha != of  # 範囲の最後と同じ SHA なら、git で照らさない
        if sha == "missing":
            raise git.GitError("無い")
        return (sha, of) == ("c1", "c2")

    ref = store.state_pr(tmp_path, PR)
    cfg = settings.RunConfig(tmp_path, BRANCH, "main", PR, tmp_path, False, ("codex",))
    ran = {rd.START_COMMIT: "h0", rd.LAST_COMMIT: "c2"}
    if pending:
        store.write_object(store.fix_result_path(tmp_path, ref), {"pr": PR, "commit": reported})
    last = {rd.FIX_RANGE: ran} if pending else {"fix": {**ran, "commit": reported}}
    store.write_object(ref.path, {"pr": PR, "rounds": [{"round": 1, "head": "h0", **last}]})
    got = reviewed_pr._resendable(cfg, SimpleNamespace(is_ancestor=is_ancestor))
    assert got == (push.FixedRange("h0", "c2") if sent else None)


def test_a_replayed_range_keeps_the_reported_commit(tmp_path: Path) -> None:
    """載せ直して範囲が変わっても、報告のコミットは書き換えず、次の起動は照らし直さずに今の範囲を送る。"""
    fix = {"commit": "c1", rd.START_COMMIT: "h0", rd.LAST_COMMIT: "c1"}
    fixer._set_range(fix, "h1", "d1", True)
    assert fix == {"commit": "c1", rd.START_COMMIT: "h1", rd.LAST_COMMIT: "d1", rd.COMMIT_CHECKED: True}
    store.write_object(store.state_pr(tmp_path, PR).path, {"pr": PR, "rounds": [{"round": 1, "head": "h0", "fix": fix}]})
    cfg = settings.RunConfig(tmp_path, BRANCH, "main", PR, tmp_path, False, ("codex",))
    assert reviewed_pr._resendable(cfg, SimpleNamespace()) == push.FixedRange("h1", "d1")


@pytest.mark.parametrize(("start", "reported_in"), [("h0", True), ("h0", False), ("extra", True)])
def test_the_first_send_records_no_check_it_did_not_pass(monkeypatch, start: str, reported_in: bool) -> None:
    """初めの送信は、記録した範囲の最後だけを送り、報告のコミットを照らせずに止まっても、照らし終えたと残さない。範囲の始まりが
    PR に届いた最後のコミットでなければ、間のコミットを公開しないように送らない。"""
    sent: list[tuple] = []

    def push_fix(g, branch, commit, *, fixed, to):
        sent.append((commit, fixed))
        return push.PushResult(reported_in, False, None, "c1" if reported_in else None, None if reported_in else push.NOT_ANCESTOR, ())

    monkeypatch.setattr(fixer.push, "push_fix", push_fix)
    run = SimpleNamespace(
        g=SimpleNamespace(run=lambda *_: "c1\n"),  # HEAD は読み直さない（後から積まれたコミットを送らない）
        cfg=SimpleNamespace(branch=BRANCH, isolated=True),
        sent="h0",
        data={},
        journal=SimpleNamespace(reopen=lambda ids: None),
        destination=lambda: ("url", ""),
        note=lambda *_: None,
        save=lambda: None,
    )
    fix = {"commit": "c1", rd.START_COMMIT: start, rd.LAST_COMMIT: "c1"}
    assert fixer.send_fix(run, 1, start, fix) is (start == "h0" and reported_in)
    assert sent == ([("c1", push.FixedRange("h0", "c1"))] if start == "h0" else [])
    assert rd.COMMIT_CHECKED not in fix and (fix[rd.START_COMMIT], fix[rd.LAST_COMMIT]) == (start, "c1")


@pytest.mark.parametrize("isolated", [True, False])
def test_a_half_written_result_is_set_aside_on_the_restart(tmp_path: Path, isolated: bool) -> None:
    """書きかけの修正の結果は退避し、ラウンドを errored にして続ける。次の起動が同じファイルで止まらない。"""
    ref = store.state_pr(tmp_path, PR)
    pending = store.fix_result_path(tmp_path, ref)
    pending.write_text('{"pr": ', encoding="utf-8")
    record = {"round": 1, "head": "h0", "verdict": drive.CHANGES_REQUIRED, rd.FIX_RANGE: {rd.START_COMMIT: "h0", rd.LAST_COMMIT: "c1"}}
    saved: list[str] = []
    run = SimpleNamespace(
        cfg=SimpleNamespace(state_dir=tmp_path, isolated=isolated, handed=()),
        ref=ref,
        data={"rounds": [record]},
        journal=None,
        warnings=[],
        save=lambda: saved.append(record["verdict"]),
    )
    drive_resume.ingest_pending(run, worktree.SyncResult("h0", "h0", 0, (), "h0"))
    assert record == {"round": 1, "head": "h0", "verdict": fin.ERROR}
    assert saved == [fin.ERROR] and len(run.warnings) == 1
    assert store.pending_fix_result(tmp_path, ref) is None and len(list(tmp_path.glob("*-mismatch-round1.json"))) == 1


def test_an_interrupted_test_fix_is_taken_into_the_test_fixes(tmp_path: Path, monkeypatch) -> None:
    """範囲を保存した後に止まったテストの修正は、送った指摘の修正を書き換えずに、テストの修正の記録へ読み込む。"""
    ran = {rd.START_COMMIT: "p1", rd.LAST_COMMIT: "t1", rd.FOR_TESTS: True}
    record = {"round": 1, "fix": {"pushed": "p1"}, rd.FIX_RANGE: ran}
    monkeypatch.setattr(fixer, "take_fix", lambda *a, **k: {"commit": "t1", "fixed": []})
    run = SimpleNamespace(data={"rounds": [record]})
    fixer.take_interrupted(run, worktree.SyncResult("p1", "t2", 1, (), "p1"), tmp_path, 1)
    want = {"commit": "t1", "fixed": [], rd.START_COMMIT: "p1", rd.LAST_COMMIT: "t1", rd.ADVANCED: True}
    assert record == {"round": 1, "fix": {"pushed": "p1"}, rd.TEST_FIXES: [want]}


def test_the_range_is_checked_with_two_local_reads(repos: Repos, own: git.Git, tmp_path: Path, monkeypatch) -> None:
    """載せ直す範囲の確かめと、範囲の外のコミットの有無は、Git の起動 1 回ずつで済み、履歴を全件並べない。"""
    cwd = own.workdir()
    base, fix = _head(cwd), commit(cwd, "fix.txt", "直した", "直す")
    tip = _advance(repos, "theirs.txt", "別のバージョン")
    calls = count_git(monkeypatch)
    assert _sync(own, tmp_path / "keep", fixed=(base, fix)).replayed == 1
    assert len([c for c in calls if c[0] == "merge-base"]) == 1
    assert [c for c in calls if c[0] == "rev-list" and "--merges" not in c and "--cherry-pick" not in c] == [
        ["rev-list", "-n", "1", base, f"^{tip}"]
    ]


def test_a_stopped_rebase_is_undone_before_the_replay(repos: Repos, own: git.Git, tmp_path: Path) -> None:
    """載せ直しの途中で止まった作業場所も、途中の rebase を残さずに続ける。"""
    cwd = own.workdir()
    base = _head(cwd)
    fix = commit(cwd, "fix.txt", "直した", "直す")
    tip = _advance(repos, "fix.txt", "別の中身")
    sh(cwd, "fetch", "-q", "origin")
    assert own.attempt("rebase", tip).returncode != 0
    got = _sync(own, tmp_path / "keep", fixed=(base, fix))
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


@pytest.mark.parametrize("porcelain", [True, False])
def test_the_confirmed_url_is_used_for_the_push_and_the_replay(
    repos: Repos, own: git.Git, tmp_path: Path, monkeypatch, porcelain: bool
) -> None:
    """確かめた後にリモートの設定が変わっても、送信も拒まれた後の取得も確かめた URL で行い、手元のタグを送らない。"""
    cwd = own.workdir()
    base, sha = _head(cwd), commit(cwd, "fix.txt", "直した", "直す")
    sh(cwd, "tag", "-a", "-m", "未公開", "unpublished", sha)
    sh(cwd, "config", "push.followTags", "true")
    _advance(repos, "theirs.txt", "別のバージョン")
    sh(cwd, "remote", "set-url", "origin", str(tmp_path / "elsewhere"))

    def reported(self: git.Git, remote: str, ref: str) -> git.Completed:
        """実機の git のバージョンによらず、`--porcelain` の有無を再現する。"""
        if not porcelain:
            return git.Completed(git_remote.USAGE_ERROR, "", "error: unknown option `porcelain'")
        return self.fetch(remote, ref)._replace(stdout=f"* {'0' * 40} {_origin(repos)} FETCH_HEAD\n")

    monkeypatch.setattr(git.Git, "fetch_reported", reported)
    calls = count_git(monkeypatch)
    got = push.push_fix(own, BRANCH, sha, fixed=push.FixedRange(base, sha), to=str(repos.origin))
    assert (got.ok, got.rebased, _origin(repos)) == (True, True, _head(cwd))
    assert sh(repos.origin, "tag") == "" and not {"remote", "ls-remote"} & {c[0] for c in calls}
    # 取得は 1 回で済み、参照を読み直すのは `--porcelain` の無い Git だけ
    assert len([c for c in calls if c[0] == "fetch"]) == 1
    reread = [c for c in calls if c[0] == "rev-parse" and push.FETCHED_REF in c[-1]]
    assert len(reread) == (0 if porcelain else 1)
    assert all("--recurse-submodules=no" in c for c in calls if c[0] == "push")


def test_a_missing_option_is_probed_once() -> None:
    """`fetch --porcelain` が無いと分かれば、同じ `Git` では確かめ直さない。"""
    probes: list[str] = []

    def unknown(remote: str, ref: str) -> git.Completed:
        probes.append(ref)
        return git.Completed(git_remote.USAGE_ERROR, "", "error: unknown option `porcelain'")

    g = SimpleNamespace(lacks=set(), fetch_reported=unknown)
    assert [git_remote.fetch_porcelain(g, "origin", "refs/heads/x") for _ in range(2)] == [None, None]
    assert probes == ["refs/heads/x"]
