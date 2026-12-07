"""承認した文書の反映（`ndf.progress.units_sync`。#3702 の決定 1・11、受け入れ条件 1 の部品）のテスト。

送り先の URL は `git@github.com:o/r.git` で、`GIT_SSH_COMMAND` の偽の ssh が手元の bare リポジトリで受ける
（`insteadOf` で手元へ向けると、送り先の確かめが拒否するため）。PR の読み取りは偽の hub、承認の記録の読み取りは差し替える。
"""

from __future__ import annotations

import json
import os
import re
import shutil
from pathlib import Path
from types import SimpleNamespace

import git_sandbox
import pytest
import strategy_fixture
from result_json import last_result

from ndf.adapters import github
from ndf.adapters.git import Git
from ndf.domains.records import issues_entry, issues_migrate
from ndf.progress import command, definition, design_record, gate, run_view, stages, store, units_cli, units_sync

URL, REPO = "git@github.com:o/r.git", "o/r"
SPRINT, ISSUE, PR = "sprint/s1", 3, 7
DOCS = {
    "issues/issue-3-plan.units.json": '{"issues": [3]}\n',
    "issues/issue-3-plan.md": "# 実装計画\n",
    "issues/issue-3-requirements.md": "# 要求\n",
    "issues/issue-3-design.md": "# 設計\n",
    "issues/issue-3-design-detail.md": "# 詳細設計\n",
}
PLAN = "issues/issue-3-plan.md"
# 旧い形で承認した文書は、新しい形のパスへ反映される（#5300 の決定 3）
DEST = {name: f"issues/3/{name.removeprefix('issues/issue-3-')}" for name in DOCS}
NEW_PLAN = DEST[PLAN]
PROJECT = {"branch_strategy": strategy_fixture.section("plugin")}


def _sh(cwd: Path, *args: str) -> str:
    return git_sandbox.sh(cwd, *args, strip=True, identity=True)


def _write(root: Path, files: dict[str, str]) -> None:
    for name, text in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text, encoding="utf-8")


def _commit(root: Path, files: dict[str, str], message: str) -> str:
    _write(root, files)
    _sh(root, "add", "--", *files)
    _sh(root, "commit", "-q", "-m", message)
    return _sh(root, "rev-parse", "HEAD")


@pytest.fixture(autouse=True)
def _issue_docs(monkeypatch):
    """一番上のエントリポイント（`ndf.__main__`）と同じく、移行の部品を差し込む。"""
    monkeypatch.setattr(command, "issue_docs", issues_entry)


@pytest.fixture(scope="module")
def template(tmp_path_factory) -> Path:
    """送り先の bare リポジトリと作業場所。設計 PR の head は `design` ブランチで、送り先ではスプリントへマージ済みの扱い。"""
    base = tmp_path_factory.mktemp("sync-template")
    work, bare = base / "work", base / "bare.git"
    _sh(base, "init", "-q", "--bare", "-b", "main", str(bare))
    _sh(base, "init", "-q", "-b", "main", str(work))
    for key, value in (("user.name", "t"), ("user.email", "t@example.com"), ("commit.gpgsign", "false")):
        _sh(work, "config", key, value)
    _commit(work, {".ndf/project.json": json.dumps(PROJECT), ".gitignore": "ignored\n", "README.md": "x\n"}, "init")
    _sh(work, "push", "-q", str(bare), "HEAD:refs/heads/main", f"HEAD:refs/heads/{SPRINT}")
    _sh(work, "switch", "-q", "-c", "design")
    head = _commit(work, DOCS, "設計")
    _sh(work, "push", "-q", str(bare), "HEAD:refs/heads/design")
    _sh(work, "switch", "-q", "-c", SPRINT, "main")
    _sh(work, "remote", "add", "origin", URL)
    (base / "head").write_text(head, encoding="utf-8")
    return base


@pytest.fixture
def world(template, tmp_path, monkeypatch):
    """作業場所・送り先・偽の ssh・承認の記録・ステートマシン・偽の hub。"""
    shutil.copytree(template / "work", tmp_path / "work")
    shutil.copytree(template / "bare.git", tmp_path / "bare.git")
    work, bare = tmp_path / "work", tmp_path / "bare.git"
    ssh = tmp_path / "ssh"
    ssh.write_text(f'#!/bin/sh\nfor last; do :; done\nexec "${{last%% *}}" "{bare}"\n', encoding="utf-8")
    ssh.chmod(0o755)
    git_sandbox.isolate_git(tmp_path, monkeypatch)
    monkeypatch.setenv("GIT_SSH_COMMAND", str(ssh))
    monkeypatch.setenv("GIT_SSH_VARIANT", "simple")
    monkeypatch.delenv("NDF_MACHINE_ID", raising=False)
    monkeypatch.chdir(work)
    head = (template / "head").read_text(encoding="utf-8")
    record = {
        "review": {"repo": REPO, "pr": PR, "head": head, "base": SPRINT},
        "sprint_branch": SPRINT,
        "targets": {"issues": [ISSUE]},
        "units": [{"file": "issues/issue-3-plan.units.json"}],
    }
    monkeypatch.setattr(design_record, "approved_of", lambda v: w.record)
    pull = SimpleNamespace(merged=True, head_sha=head, base_ref=SPRINT, head_ref="design")
    read: list[int] = []

    def hub(repo: str):
        return SimpleNamespace(pull=lambda n: read.append(n) or w.pull)

    root = tmp_path / "store"
    root.mkdir()
    w = SimpleNamespace(work=work, bare=bare, head=head, record=record, pull=pull, read=read, hub=hub)
    with store.open_store(f"sqlite:///{root / 'progress.sqlite'}", root) as st:
        w.st = st
        w.context = {"issues": [ISSUE], "mode": "standard", "branch": SPRINT, "worktree": str(work)}
        w.machine = _machine(st, "s1", w.context)
        yield w


def _machine(st, name: str, context: dict, repo: str = URL) -> str:
    doc = {**stages.snapshot_dict(definition.load_definition("standard")), "context": context, "enablement": {}}
    with store.transaction(st) as conn:
        return store.create_machine(conn, ("sprint", repo, name), None, doc, [])


def _sync(w, machine: str | None = None) -> dict:
    return units_sync.sync_approved(w.st, machine or w.machine, w.work, w.hub)


def _remote(w, ref: str = SPRINT) -> str:
    return _sh(w.bare, "rev-parse", f"refs/heads/{ref}")


def _kind(out: dict) -> str:
    return out["cause"]["kind"]


def _untouched(w, out: dict, kind: str) -> None:
    """止まり、コミットも push も起きていない。"""
    before_head, before_remote = w.before
    assert out["status"] == "stopped" and _kind(out) == kind, out
    assert (_sh(w.work, "rev-parse", "HEAD"), _remote(w)) == (before_head, before_remote)


def _snapshot(w) -> None:
    w.before = (_sh(w.work, "rev-parse", "HEAD"), _remote(w))


def _delivered(w) -> None:
    assert _remote(w) == _sh(w.work, "rev-parse", "HEAD")
    for name, text in DOCS.items():
        assert _sh(w.bare, "show", f"refs/heads/{SPRINT}:{DEST[name]}") == text.strip()


def test_the_approved_documents_are_committed_and_pushed(world):
    (world.work / "other.txt").write_text("staged\n", encoding="utf-8")
    _sh(world.work, "add", "other.txt")

    out = _sync(world)

    assert out["status"] == "ok", out
    _delivered(world)
    # 反映と関係ないステージ済みの変更は、コミットに入らない
    assert _sh(world.work, "diff-tree", "-r", "--no-commit-id", "--name-only", "HEAD").split() == sorted(DEST.values())
    saved = json.loads((run_view.work_root(world.st.root, world.machine) / "design-sync.json").read_text(encoding="utf-8"))
    assert saved == {"record_head": world.head, "commit": _sh(world.work, "rev-parse", "HEAD")}
    # 打ち直しは PR を読まず、コミットも足さない
    committed, world.read[:] = _sh(world.work, "rev-parse", "HEAD"), []
    assert _sync(world)["status"] == "ok"
    assert _sh(world.work, "rev-parse", "HEAD") == committed and world.read == []


def test_a_branch_that_already_has_the_approved_head_needs_no_pull_request(world, tmp_path):
    _approve_more(world, tmp_path, {DEST[name]: text for name, text in DOCS.items()})
    _sh(world.work, "fetch", "-q", str(world.bare), "design")
    _sh(world.work, "merge", "-q", "--ff-only", "FETCH_HEAD")
    _sh(world.work, "push", "-q", str(world.bare), f"HEAD:refs/heads/{SPRINT}")
    _snapshot(world)

    assert _sync(world)["status"] == "ok"
    assert world.read == [] and (_sh(world.work, "rev-parse", "HEAD"), _remote(world)) == world.before


def test_a_branch_with_the_approved_head_only_in_the_legacy_form_still_gets_the_new_paths(world):
    # 承認した HEAD が届いていても、送り先の HEAD の実際のツリーに新しいパスが無ければ「反映するものは無い」と返さない（#5300）
    _sh(world.work, "merge", "-q", "--ff-only", "design")
    _sh(world.work, "push", "-q", str(world.bare), f"HEAD:refs/heads/{SPRINT}")

    world.pull.merged = False  # 承認した HEAD が送り先にあれば、PR の有無もマージも問わない

    out = _sync(world)

    assert out["status"] == "ok", out
    _delivered(world)
    assert _sh(world.work, "ls-tree", "-r", "--name-only", "HEAD", "--", "issues/").split() == sorted(DEST.values())
    assert world.read == []


def test_an_approved_head_only_in_the_local_branch_is_not_taken_as_delivered(world):
    _sh(world.work, "merge", "-q", "--ff-only", "design")
    world.pull.merged = False
    _snapshot(world)

    _untouched(world, _sync(world), "precondition")


def test_a_machine_without_an_approval_stops(world):
    world.record = None
    _snapshot(world)

    _untouched(world, _sync(world), "precondition")


@pytest.mark.parametrize(
    "url",
    [
        "git@github.com:o/other.git",
        "https://notgithub.com/o/r",
        "https://github.com.example.com/o/r",
        "https://example.com/github.com/o/r",
        "git@notgithub.com:o/r",
        "file:///srv/o/r.git",
        "/srv/o/r.git",
        "http://github.com/o/r",
        "git@github-work:o/r",
    ],
)
def test_a_push_url_of_another_destination_is_refused(world, url):
    _sh(world.work, "config", "remote.origin.pushurl", url)
    _snapshot(world)

    _untouched(world, _sync(world), "refused")
    assert world.read == []


def test_a_push_url_with_credentials_is_refused_without_showing_it(world, monkeypatch):
    token = "dummytoken"
    _sh(world.work, "config", "remote.origin.pushurl", f"https://{token}@github.com/o/r")
    _snapshot(world)
    calls: list[list[str]] = []
    real = Git.attempt
    monkeypatch.setattr(Git, "attempt", lambda self, *a: calls.append(list(a)) or real(self, *a))

    out = _sync(world)

    _untouched(world, out, "refused")
    assert token not in json.dumps(out, ensure_ascii=False) and not any(token in a for args in calls for a in args)


@pytest.mark.parametrize(
    "setting",
    [
        [("remote.origin.pushurl", URL), ("remote.origin.pushurl", URL)],
        [("url.git@github.com:o/other.insteadOf", "git@github.com:o/r")],
        [("url.git@github.com:o/other.pushInsteadOf", "git@github.com:")],
        [(f"remote.{URL}.url", "git@github.com:o/other.git")],
    ],
    ids=["2 つの push の URL", "insteadOf", "pushInsteadOf", "URL と同じ名前のリモート"],
)
def test_a_url_git_would_change_or_send_twice_is_refused(world, setting):
    if setting[0][0].startswith("url."):
        # 1 回目の読み替えで得た URL に、もう一度当たる設定
        _sh(world.work, "config", "remote.origin.pushurl", URL)
    for key, value in setting:
        _sh(world.work, "config", "--add", key, value)
    _snapshot(world)

    _untouched(world, _sync(world), "refused")


@pytest.mark.parametrize("case", ["別のブランチの作業場所", "記録と別のブランチ", "文脈に branch が無い", "記録に sprint_branch が無い",
                                  "別のリポジトリのステートマシン", "リリース先のブランチ"])  # fmt: skip
def test_a_destination_that_differs_from_the_record_is_refused(world, case):
    machine = None
    if case == "別のブランチの作業場所":
        _sh(world.work, "switch", "-q", "-c", "sprint/other")
    elif case == "記録と別のブランチ":
        _sh(world.work, "switch", "-q", "-c", "sprint/other")
        machine = _machine(world.st, "s2", {**world.context, "branch": "sprint/other"})
    elif case == "文脈に branch が無い":
        machine = _machine(world.st, "s2", {k: v for k, v in world.context.items() if k != "branch"})
    elif case == "記録に sprint_branch が無い":
        del world.record["sprint_branch"]
    elif case == "別のリポジトリのステートマシン":
        machine = _machine(world.st, "s2", world.context, "git@github.com:o/other.git")
    else:
        _sh(world.work, "switch", "-q", "main")
        world.record["sprint_branch"] = "main"
        machine = _machine(world.st, "s2", {**world.context, "branch": "main"})
    before = (_sh(world.work, "rev-parse", "HEAD"), _sh(world.bare, "for-each-ref"))

    out = _sync(world, machine)

    assert out["status"] == "stopped" and _kind(out) == "refused", out
    assert (_sh(world.work, "rev-parse", "HEAD"), _sh(world.bare, "for-each-ref")) == before


@pytest.mark.parametrize(
    ("change", "kind"),
    [({"merged": False}, "precondition"), ({"head_sha": "b" * 40}, "refused"), ({"base_ref": "main"}, "refused")],
)
def test_a_pull_request_that_is_not_the_approved_merge_stops(world, change, kind):
    for key, value in change.items():
        setattr(world.pull, key, value)
    _snapshot(world)

    _untouched(world, _sync(world), kind)


def test_a_record_base_that_is_not_the_documents_target_is_refused(world):
    world.record["review"]["base"] = world.pull.base_ref = "main"
    _snapshot(world)

    _untouched(world, _sync(world), "refused")


def test_a_github_failure_stops(world):
    def failing(repo):
        raise github.GitHubError("boom", 404)

    world.hub = failing
    _snapshot(world)

    _untouched(world, _sync(world), "precondition")


def test_an_uncommitted_edit_is_kept(world):
    _write(world.work, {NEW_PLAN: "手元の編集\n"})
    _snapshot(world)

    out = _sync(world)

    _untouched(world, out, "precondition")
    assert NEW_PLAN in out["summary"] and (world.work / NEW_PLAN).read_text(encoding="utf-8") == "手元の編集\n"


def test_an_ignored_file_at_a_target_path_is_kept(world):
    _write(world.work, {".git/info/exclude": f"{NEW_PLAN}\n", NEW_PLAN: "手元だけのファイル\n"})
    _snapshot(world)

    out = _sync(world)

    _untouched(world, out, "precondition")
    assert (world.work / NEW_PLAN).read_text(encoding="utf-8") == "手元だけのファイル\n"


def test_a_merge_in_progress_stops(world):
    (world.work / ".git" / "MERGE_HEAD").write_text(world.head + "\n", encoding="utf-8")
    _snapshot(world)

    _untouched(world, _sync(world), "precondition")


def test_a_document_changed_on_the_sprint_branch_is_a_conflict(world):
    _commit(world.work, {NEW_PLAN: "別の内容\n"}, "手元")
    _sh(world.work, "push", "-q", str(world.bare), f"HEAD:refs/heads/{SPRINT}")
    _snapshot(world)

    out = _sync(world)

    _untouched(world, out, "base_conflict")
    assert NEW_PLAN in out["summary"]


def test_a_local_commit_the_destination_lacks_is_not_published(world):
    _commit(world.work, {"local.txt": "x\n"}, "手元だけ")
    _snapshot(world)

    out = _sync(world)

    _untouched(world, out, "refused")
    assert "local.txt" in out["summary"]


def test_a_commit_that_differs_from_the_approved_documents_is_not_pushed(world, tmp_path):
    # 新しい形で承認した文書は `git commit` で反映するので、コミットの hook が中身を変えても送らない
    other = tmp_path / "other"
    _sh(tmp_path, "clone", "-q", "-b", "design", str(world.bare), str(other))
    head = _commit(other, {DEST[name]: text for name, text in DOCS.items()}, "新しい形の文書")
    _sh(other, "push", "-q", "origin", "HEAD:refs/heads/design")
    world.record["review"]["head"] = world.pull.head_sha = head
    hook = world.work / ".git" / "hooks" / "pre-commit"
    hook.write_text(f"#!/bin/sh\necho rewritten > {NEW_PLAN}\ngit add {NEW_PLAN}\n", encoding="utf-8")
    hook.chmod(0o755)
    _snapshot(world)

    out = _sync(world)

    assert out["status"] == "stopped" and _kind(out) == "refused", out
    assert _remote(world) == world.before[1]


def _reject_pushes(w) -> Path:
    hook = w.bare / "hooks" / "pre-receive"
    hook.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
    hook.chmod(0o755)
    return hook


def test_a_rejected_push_is_sent_again_on_the_next_run(world):
    hook, remote = _reject_pushes(world), _remote(world)

    out = _sync(world)

    assert out["status"] == "stopped" and _kind(out) == "precondition" and "git rebase" in out["summary"], out
    committed = _sh(world.work, "rev-parse", "HEAD")
    again = _sync(world)
    assert again["status"] == "stopped" and _remote(world) == remote
    hook.unlink()
    assert _sync(world)["status"] == "ok"
    assert _remote(world) == committed == _sh(world.work, "rev-parse", "HEAD")


class _Interrupted(Exception):
    pass


def _stopped_after_moving_the_branch(w, monkeypatch) -> None:
    """旧い形の反映を、ブランチを進めた直後（索引と worktree をそろえる取り出しの前）で止める。"""
    real = units_sync._checkout_changed_paths

    def stop_once(s, old, new):
        monkeypatch.setattr(units_sync, "_checkout_changed_paths", real)
        raise _Interrupted

    monkeypatch.setattr(units_sync, "_checkout_changed_paths", stop_once)
    with pytest.raises(_Interrupted):
        _sync(w)


def test_changes_made_after_the_last_check_are_kept(world, monkeypatch):
    # 最後の確かめの後、取り出しの前に、利用者が文書を保存し、別の文書をステージしてから worktree を元に戻した。
    # どちらも上書きせずに残して止まる
    staged = DEST["issues/issue-3-design.md"]
    real = units_sync._unchanged_since_check

    def then_edit(s, paths, checked):
        now = real(s, paths, checked)
        _write(world.work, {NEW_PLAN: "利用者の編集\n", staged: "ステージした内容\n"})
        _sh(world.work, "add", "--", staged)
        (world.work / staged).unlink()
        return now

    monkeypatch.setattr(units_sync, "_unchanged_since_check", then_edit)

    out = _sync(world)

    assert out["status"] == "stopped" and _kind(out) == "precondition", out
    assert (world.work / NEW_PLAN).read_text(encoding="utf-8") == "利用者の編集\n"
    assert _sh(world.work, "show", f":{staged}") == "ステージした内容"


def test_a_sync_stopped_after_moving_the_branch_is_finished_by_the_next_run(world, monkeypatch):
    # 旧い形の反映がブランチを進めた直後に止まっても、次の実行がそろえて送る
    _stopped_after_moving_the_branch(world, monkeypatch)
    assert not (world.work / NEW_PLAN).exists()

    out = _sync(world)

    assert out["status"] == "ok", out
    _delivered(world)
    assert (world.work / NEW_PLAN).read_text(encoding="utf-8") == DOCS[PLAN]
    assert _sh(world.work, "status", "--porcelain", "--", *DEST.values()) == ""


def test_a_sync_stopped_after_moving_the_branch_also_settles_the_removed_legacy_path(world, monkeypatch):
    # 手元に旧い形の文書があり、反映のコミットがそれを消す。ブランチを進めた直後に止まり、新しいパスの中身が既にそろっていても、
    # 次の実行は消した旧いパスの索引と worktree もそろえる
    _commit(world.work, {PLAN: DOCS[PLAN]}, "旧い形の実装計画")
    _sh(world.work, "push", "-q", str(world.bare), f"HEAD:refs/heads/{SPRINT}")
    _stopped_after_moving_the_branch(world, monkeypatch)
    _write(world.work, {DEST[name]: text for name, text in DOCS.items()})

    out = _sync(world)

    assert out["status"] == "ok", out
    _delivered(world)
    assert not (world.work / PLAN).exists()
    assert _sh(world.work, "status", "--porcelain", "--", PLAN, *DEST.values()) == ""


def test_an_edit_to_the_removed_legacy_path_after_a_stop_is_moved_out_and_the_sync_goes_on(world, monkeypatch):
    # 中断の後に旧いパスが編集されたら消さずに止まり、案内どおり作業ツリーの外へ移せば、編集を失わずに同期を続けられる
    _commit(world.work, {PLAN: DOCS[PLAN]}, "旧い形の実装計画")
    _sh(world.work, "push", "-q", str(world.bare), f"HEAD:refs/heads/{SPRINT}")
    _stopped_after_moving_the_branch(world, monkeypatch)
    _write(world.work, {DEST[name]: text for name, text in DOCS.items()})
    _write(world.work, {PLAN: "中断の後の編集\n"})

    stopped = _sync(world)

    assert stopped["status"] == "stopped" and _kind(stopped) == "precondition", stopped
    detail = stopped["cause"]["detail"]
    assert "git rm" not in detail and (world.work / PLAN).read_text(encoding="utf-8") == "中断の後の編集\n"
    shelter = Path(re.search(r"作業ツリーの外の (\S+) へ移して", detail).group(1))
    shelter.mkdir(parents=True, exist_ok=True)
    (world.work / PLAN).rename(shelter / Path(PLAN).name)  # 案内の mv と同じ移し方

    out = _sync(world)

    assert out["status"] == "ok", out
    assert (shelter / Path(PLAN).name).read_text(encoding="utf-8") == "中断の後の編集\n"
    assert _sh(world.work, "status", "--porcelain", "--", PLAN, *DEST.values()) == ""


@pytest.mark.parametrize("old", ["手元の旧い形\n", DOCS[PLAN]])
def test_a_local_legacy_path_next_to_the_new_path_is_a_conflict_whatever_it_holds(world, old):
    # 三者の比べは新しいパスだけを見るので、旧いパスの中身が承認と同じでも、どちらを移動元とするかを決められず衝突にする（承認なしに消さない）
    _commit(world.work, {PLAN: old, NEW_PLAN: DOCS[PLAN]}, "両方の形")
    _snapshot(world)

    out = _sync(world)

    _untouched(world, out, "base_conflict")
    assert PLAN in out["cause"]["detail"] and NEW_PLAN in out["cause"]["detail"]


def test_an_unsent_migration_is_sent_even_when_the_approved_documents_have_arrived(world, tmp_path, monkeypatch):
    _approve_more(world, tmp_path, {DEST[name]: text for name, text in DOCS.items()})
    _sh(world.work, "fetch", "-q", str(world.bare), "design")
    _sh(world.work, "merge", "-q", "--ff-only", "FETCH_HEAD")
    _sh(world.work, "push", "-q", str(world.bare), f"HEAD:refs/heads/{SPRINT}")
    moved = _commit(world.work, {"issues/9/plan.md": "# 別の Issue\n"}, "移行")  # 記録した移行のコミットの代わり
    monkeypatch.setattr(issues_entry, "unsent_migration", lambda git, _root, tip: not git.is_ancestor(moved, tip))
    monkeypatch.setattr(issues_entry, "migration_commits", lambda _git, _root, _tip, _head: ([moved], []))

    out = _sync(world)

    assert out["status"] == "ok", out
    assert _remote(world) == moved and world.read == []


def test_an_edit_left_after_the_branch_moved_still_stops_the_sync(world, monkeypatch):
    _stopped_after_moving_the_branch(world, monkeypatch)
    _write(world.work, {NEW_PLAN: "利用者の編集\n"})

    out = _sync(world)

    assert out["status"] == "stopped" and _kind(out) == "precondition", out
    assert (world.work / NEW_PLAN).read_text(encoding="utf-8") == "利用者の編集\n"


def test_a_deletion_by_the_user_is_kept_without_a_record_of_a_stopped_sync(world):
    # 手元の HEAD が承認した中身を持っていても、同期が止まった記録が無ければ、利用者が消した文書を戻さない
    _commit(world.work, {DEST[name]: text for name, text in DOCS.items()}, "手で入れた文書")
    (world.work / NEW_PLAN).unlink()

    out = _sync(world)

    assert out["status"] == "stopped" and _kind(out) == "precondition", out
    assert not (world.work / NEW_PLAN).exists()


def test_a_deletion_after_the_paths_were_put_back_is_not_undone(world, monkeypatch):
    # 取り出しまで終えた後（完了の記録の前）に利用者が文書を消した。索引は進めた後の中身なので、中断の跡とみなさない
    _stopped_after_moving_the_branch(world, monkeypatch)
    _sh(world.work, "checkout", "-q", "HEAD", "--", *DEST.values())
    (world.work / NEW_PLAN).unlink()

    out = _sync(world)

    assert out["status"] == "stopped" and _kind(out) == "precondition", out
    assert not (world.work / NEW_PLAN).exists()


def _stopped_while_updating(w, tmp_path, monkeypatch, crlf: bool = False) -> None:
    """新しい形の実装計画が既にあり、旧い形で承認した計画で書き換える同期を、ブランチを進めた直後で止める。

    `crlf` なら、改行を CRLF へ変換する作業場所で前の計画を取り出し直してから同期する。
    """
    _commit(w.work, {NEW_PLAN: "# 前の実装計画\n"}, "前の計画")
    if crlf:
        _sh(w.work, "config", "core.autocrlf", "true")
        (w.work / NEW_PLAN).unlink()
        _sh(w.work, "checkout", "--", NEW_PLAN)
    _sh(w.work, "push", "-q", str(w.bare), f"HEAD:refs/heads/{SPRINT}")
    other = tmp_path / "other"
    _sh(tmp_path, "clone", "-q", "-b", SPRINT, str(w.bare), str(other))
    _sh(other, "rm", "-q", NEW_PLAN)
    head = _commit(other, DOCS, "旧い形の設計")
    _sh(other, "push", "-q", "origin", "HEAD:refs/heads/design2")
    w.record["review"]["head"] = w.pull.head_sha = head
    _stopped_after_moving_the_branch(w, monkeypatch)


def test_a_document_left_as_before_the_sync_is_finished_by_the_next_run(world, tmp_path, monkeypatch):
    # 索引と worktree には前の計画が、同期の直前のまま残る。中断しなかった同期と同じく上書きしても、失うものは無い。
    # 直前に記録した中身と比べるので、Git の取り出しで比べる中身を作らない
    _stopped_while_updating(world, tmp_path, monkeypatch)
    calls: list[tuple[str, ...]] = []
    real = Git.run_bytes
    monkeypatch.setattr(Git, "run_bytes", lambda self, *a, **kw: calls.append(a) or real(self, *a, **kw))

    out = _sync(world)

    assert out["status"] == "ok", out
    _delivered(world)
    assert (world.work / NEW_PLAN).read_text(encoding="utf-8") == DOCS[PLAN]
    assert not any(args[:1] in (("update-index",), ("checkout-index",)) for args in calls)


def test_an_edited_document_is_kept_and_the_steps_shown_lead_to_the_sync(world, tmp_path, monkeypatch):
    # 中断の後に編集した文書は上書きせず、残す手順と取り出すコマンドを示して止まる。示した手順のとおりにすれば送れる
    _stopped_while_updating(world, tmp_path, monkeypatch)
    _write(world.work, {NEW_PLAN: "利用者の編集\n"})

    out = _sync(world)

    assert out["status"] == "stopped" and _kind(out) == "precondition", out
    assert "コピー" in out["summary"] and f"git checkout HEAD -- {NEW_PLAN}" in out["summary"]
    assert (world.work / NEW_PLAN).read_text(encoding="utf-8") == "利用者の編集\n"
    shutil.copy(world.work / NEW_PLAN, tmp_path / "saved.md")
    _sh(world.work, "checkout", "HEAD", "--", NEW_PLAN)
    assert _sync(world)["status"] == "ok"
    _delivered(world)
    assert (tmp_path / "saved.md").read_text(encoding="utf-8") == "利用者の編集\n"


def test_an_approved_document_checked_out_with_crlf_needs_only_the_index(world, tmp_path, monkeypatch):
    # 取り出しの途中で、承認した計画を CRLF で書き出した所で止まった。ファイルはそのままにし、索引だけを合わせて送る。
    # 比べる中身の書き出しは 1 回だけである
    _stopped_while_updating(world, tmp_path, monkeypatch)
    _sh(world.work, "config", "core.autocrlf", "true")
    crlf = DOCS[PLAN].replace("\n", "\r\n").encode("utf-8")
    (world.work / NEW_PLAN).write_bytes(crlf)
    calls: list[tuple[str, ...]] = []
    real = Git.run_bytes
    monkeypatch.setattr(Git, "run_bytes", lambda self, *a, **kw: calls.append(a) or real(self, *a, **kw))

    assert _sync(world)["status"] == "ok"
    _delivered(world)
    assert (world.work / NEW_PLAN).read_bytes() == crlf
    assert [args[:1] for args in calls].count(("checkout-index",)) == 1


def test_a_document_marked_export_ignore_is_compared_too(world, tmp_path, monkeypatch):
    # リリース対象から外す属性（export-ignore）が付いた文書も、同期の直前の（CRLF で取り出した）ままと分かれば取り出す
    (world.work / ".git" / "info").mkdir(exist_ok=True)
    (world.work / ".git" / "info" / "attributes").write_text("issues/** export-ignore\n", encoding="utf-8")
    _stopped_while_updating(world, tmp_path, monkeypatch, crlf=True)

    out = _sync(world)

    assert out["status"] == "ok", out
    _delivered(world)
    assert (world.work / NEW_PLAN).read_bytes() == DOCS[PLAN].replace("\n", "\r\n").encode("utf-8")


def test_a_match_only_under_the_old_commit_attributes_is_not_overwritten(world, tmp_path, monkeypatch):
    # 進める前のコミットは CRLF で取り出す属性で、作業場所の属性は LF に変わった。中断後に利用者が改行を CRLF に変えた文書は、
    # 同期の直前の中身と違うので上書きしない
    _commit(world.work, {".gitattributes": "issues/** text eol=crlf\n"}, "改行の属性")
    _stopped_while_updating(world, tmp_path, monkeypatch)
    (world.work / ".gitattributes").write_text("issues/** text eol=lf\n", encoding="utf-8")
    crlf = "# 前の実装計画\r\n".encode("utf-8")
    (world.work / NEW_PLAN).write_bytes(crlf)

    out = _sync(world)

    assert out["status"] == "stopped" and _kind(out) == "precondition", out
    assert (world.work / NEW_PLAN).read_bytes() == crlf


def test_a_line_ending_change_after_the_stop_is_not_overwritten(world, tmp_path, monkeypatch):
    # 改行を変換する作業場所で、中断後に利用者が CRLF を LF に変えた。前の blob とバイト列が同じでも上書きしない
    _stopped_while_updating(world, tmp_path, monkeypatch, crlf=True)
    (world.work / NEW_PLAN).write_bytes("# 前の実装計画\n".encode("utf-8"))

    out = _sync(world)

    assert out["status"] == "stopped" and _kind(out) == "precondition", out
    assert (world.work / NEW_PLAN).read_bytes() == "# 前の実装計画\n".encode("utf-8")


def test_a_file_differing_from_the_record_is_not_overwritten_even_if_it_matches_the_old_blob(tmp_path, monkeypatch):
    # 同期の直前は CRLF だった文書を、中断後に利用者が LF（前の blob と同じバイト列）で保存した。今の属性で取り出す前の中身と
    # 一致し得ても、記録と違うので上書きしない（Git の取り出しとの比較は差し替え、一致しなかったことにする）
    path = "issues/3/plan.md"
    (tmp_path / "issues" / "3").mkdir(parents=True)
    old = b"# old\n"
    (tmp_path / path).write_bytes(old)
    approved = {path: ("100644", "blob", units_sync._blob_id(b"# new\n", 40))}
    before = {path: ("100644", "blob", units_sync._blob_id(old, 40))}
    recorded = {path: units_sync._digest((b"# old\r\n", False))}
    monkeypatch.setattr(units_sync, "_sort_converted", lambda s, out, found, approved: out.kept.extend(found))

    out = units_sync._sorted_paths(SimpleNamespace(root=tmp_path), [path], approved, before, recorded)

    assert out.kept == [path] and not out.checkout


def test_an_edit_saved_after_the_check_stops_before_moving_the_branch(tmp_path):
    # 未コミットの変更が無いと確かめた後に利用者が保存した編集は、HEAD を進める前に見つけて止まり、上書きの根拠に記録しない
    path = "issues/3/plan.md"
    (tmp_path / "issues" / "3").mkdir(parents=True)
    (tmp_path / path).write_bytes(b"# old\n")
    s = SimpleNamespace(root=tmp_path)
    checked = units_sync._worktree_digests(s, [path])
    (tmp_path / path).write_bytes(b"# saved after the check\n")

    with pytest.raises(units_sync._Stop) as stopped:
        units_sync._unchanged_since_check(s, [path], checked)

    assert stopped.value.kind == "precondition" and path in stopped.value.detail
    assert units_sync._unchanged_since_check(s, [path], units_sync._worktree_digests(s, [path])) == units_sync._worktree_digests(s, [path])


def test_a_file_with_the_approved_bytes_is_kept_as_it_is(world, tmp_path, monkeypatch):
    # 承認した blob と同じバイト列のファイルは書き直さず（改行も変えず）、索引だけを合わせる。比べるのに Git を起動しない
    _stopped_while_updating(world, tmp_path, monkeypatch)
    _sh(world.work, "config", "core.autocrlf", "true")
    (world.work / NEW_PLAN).write_bytes(DOCS[PLAN].encode("utf-8"))
    calls: list[tuple[str, ...]] = []
    real = Git.run_bytes
    monkeypatch.setattr(Git, "run_bytes", lambda self, *a, **kw: calls.append(a) or real(self, *a, **kw))

    assert _sync(world)["status"] == "ok"
    _delivered(world)
    assert (world.work / NEW_PLAN).read_bytes() == DOCS[PLAN].encode("utf-8")
    # 旧い形で承認した文書の本文を写しのために読む 1 回（`cat-file --batch`）のほかは打たない
    compared = [args for args in calls if args[:2] != ("cat-file", "--batch")]
    assert not any(args[:1] in (("cat-file",), ("hash-object",), ("update-index",), ("checkout-index",)) for args in compared)


def test_an_edit_that_a_clean_filter_drops_is_not_put_back(world, tmp_path, monkeypatch):
    # clean フィルターが行末の空白を除いても、利用者が足した空白は取り出した中身と違うので、上書きせずに止まる
    _stopped_while_updating(world, tmp_path, monkeypatch)
    _sh(world.work, "config", "filter.strip.clean", "sed 's/ *$//'")
    (world.work / ".git" / "info").mkdir(exist_ok=True)
    (world.work / ".git" / "info" / "attributes").write_text("issues/** filter=strip\n", encoding="utf-8")
    (world.work / NEW_PLAN).write_text("# 前の実装計画   \n", encoding="utf-8")

    out = _sync(world)

    assert out["status"] == "stopped" and _kind(out) == "precondition", out
    assert (world.work / NEW_PLAN).read_text(encoding="utf-8") == "# 前の実装計画   \n"


def test_an_executable_bit_set_after_the_stop_is_not_put_back(world, tmp_path, monkeypatch):
    _stopped_while_updating(world, tmp_path, monkeypatch)
    (world.work / NEW_PLAN).chmod(0o755)

    out = _sync(world)

    assert out["status"] == "stopped" and _kind(out) == "precondition", out
    assert os.stat(world.work / NEW_PLAN).st_mode & 0o111


def test_a_fifo_placed_at_a_new_document_is_not_replaced(world, monkeypatch):
    _stopped_after_moving_the_branch(world, monkeypatch)
    (world.work / NEW_PLAN).parent.mkdir(parents=True, exist_ok=True)
    os.mkfifo(world.work / NEW_PLAN)

    out = _sync(world)

    assert out["status"] == "stopped" and _kind(out) == "precondition", out
    assert not (world.work / NEW_PLAN).is_file()


def test_a_merge_in_progress_stops_before_the_paths_are_put_back(world, monkeypatch):
    _stopped_after_moving_the_branch(world, monkeypatch)
    git_dir = world.work / ".git"
    (git_dir / "MERGE_HEAD").write_text(_sh(world.work, "rev-parse", "HEAD^") + "\n", encoding="utf-8")

    out = _sync(world)

    assert out["status"] == "stopped" and "マージの途中" in out["summary"], out
    assert not (world.work / NEW_PLAN).exists()


def test_a_recorded_commit_that_was_dropped_is_made_again(world):
    hook = _reject_pushes(world)
    assert _sync(world)["status"] == "stopped"
    _sh(world.work, "reset", "-q", "--hard", "HEAD^")
    hook.unlink()

    assert _sync(world)["status"] == "ok"
    _delivered(world)


def test_the_push_url_is_used_even_when_the_fetch_url_differs(world, monkeypatch):
    _sh(world.work, "config", "remote.origin.url", "git@github.com:o/fetch.git")
    _sh(world.work, "config", "remote.origin.pushurl", URL)
    calls: list[list[str]] = []
    real = Git.attempt
    monkeypatch.setattr(Git, "attempt", lambda self, *a: calls.append(list(a)) or real(self, *a))

    assert _sync(world)["status"] == "ok"

    _delivered(world)
    sent = [a for a in calls if a[0] in ("fetch", "push")]
    assert sent and all(a[a.index("--") + 1] == URL for a in sent), sent


def test_the_command_takes_the_machine_from_the_environment(world, monkeypatch, capsys):
    monkeypatch.setattr(command, "with_store", lambda cwd, handler, a: handler(a, cwd, world.st))
    monkeypatch.setattr(units_cli.github, "GitHub", lambda repo, client: world.hub(repo))
    monkeypatch.setattr(units_cli.github, "client", lambda: None)
    monkeypatch.setenv("NDF_MACHINE_ID", world.machine)

    assert gate.progress_main(["units", "sync"]) == 0

    assert last_result(capsys.readouterr().out)["status"] == "ok"
    _delivered(world)


def test_the_command_without_a_machine_stops(world, monkeypatch, capsys):
    monkeypatch.setattr(command, "with_store", lambda cwd, handler, a: handler(a, cwd, world.st))

    assert gate.progress_main(["units", "sync"]) != 0

    assert "NDF_MACHINE_ID" in last_result(capsys.readouterr().out)["summary"]


def test_an_approved_head_missing_locally_is_fetched_from_the_push_url(world, tmp_path):
    other = tmp_path / "other"
    _sh(tmp_path, "clone", "-q", "-b", "design", str(world.bare), str(other))
    head = _commit(other, {PLAN: "# 直した実装計画\n"}, "指摘の直し")
    _sh(other, "push", "-q", "origin", "HEAD:refs/heads/design")
    world.record["review"]["head"] = world.pull.head_sha = head

    out = _sync(world)

    assert out["status"] == "ok", out
    assert _sh(world.bare, "show", f"refs/heads/{SPRINT}:{NEW_PLAN}") == "# 直した実装計画"


def _approve_more(w, tmp_path, files: dict[str, str]) -> None:
    """承認した HEAD を、設計のブランチに `files` を足したコミットへ進める。"""
    other = tmp_path / "other"
    _sh(tmp_path, "clone", "-q", "-b", "design", str(w.bare), str(other))
    head = _commit(other, files, "資料を足す")
    _sh(other, "push", "-q", "origin", "HEAD:refs/heads/design")
    w.record["review"]["head"] = w.pull.head_sha = head


def test_a_supplementary_document_of_the_legacy_form_is_not_synced(world, tmp_path):
    # `issue-3-telemetry.md` のような補足の資料は、新旧のどちらの形でも同期しない
    _approve_more(world, tmp_path, {"issues/issue-3-telemetry.md": "# 補足\n", "issues/3/telemetry.md": "# 補足\n"})

    out = _sync(world)

    assert out["status"] == "ok", out
    _delivered(world)
    assert _sh(world.work, "ls-tree", "-r", "--name-only", "HEAD", "--", "issues/").split() == sorted(DEST.values())


def test_documents_approved_in_the_new_form_are_synced_as_they_are(world, tmp_path):
    _approve_more(world, tmp_path, {DEST[name]: f"{text.strip()}\n新しい形\n" for name, text in DOCS.items()})

    out = _sync(world)

    assert out["status"] == "ok", out
    assert _sh(world.bare, "show", f"refs/heads/{SPRINT}:{NEW_PLAN}") == "# 実装計画\n新しい形"
    # 両方の形を承認した HEAD は新しい形を採り、旧い形のパスは足さない
    assert _sh(world.work, "ls-tree", "-r", "--name-only", "HEAD", "--", "issues/").split() == sorted(DEST.values())


def test_a_document_approved_in_the_legacy_form_keeps_the_executable_bit_at_the_new_path(world, tmp_path):
    # 読み元の blob とモードをそのまま反映先のパスへ置く（worktreeへ書き直さない）
    other = tmp_path / "other"
    _sh(tmp_path, "clone", "-q", "-b", "design", str(world.bare), str(other))
    (other / PLAN).chmod(0o755)
    _sh(other, "add", PLAN)
    _sh(other, "commit", "-q", "-m", "実行ビット")
    _sh(other, "push", "-q", "origin", "HEAD:refs/heads/design")
    world.record["review"]["head"] = world.pull.head_sha = _sh(other, "rev-parse", "HEAD")

    out = _sync(world)

    assert out["status"] == "ok", out
    assert _sh(world.work, "ls-tree", "HEAD", "--", NEW_PLAN).split()[0] == "100755"


# --- 旧い形で承認した文書の写し（`_layout_view`）と移行のコミット（#5300 の Task 10） ------------------------------------

LINKED = "# 実装計画\n\n[設計](issue-3-design.md)・[README](../README.md)\n"


def test_a_legacy_document_is_synced_with_its_relative_links_rewritten_as_migrate_does(world, tmp_path):
    _approve_more(world, tmp_path, {PLAN: LINKED})

    out = _sync(world)

    assert out["status"] == "ok", out
    assert _sh(world.bare, "show", f"refs/heads/{SPRINT}:{NEW_PLAN}") == "# 実装計画\n\n[設計](design.md)・[README](../../README.md)"
    assert _sh(world.work, "ls-tree", "-r", "--name-only", "HEAD", "--", "issues/").split() == sorted(DEST.values())
    assert (world.work / NEW_PLAN).read_text(encoding="utf-8").endswith("[README](../../README.md)\n")


@pytest.mark.parametrize(("text", "outside"), [("# 実装計画\n\n[設計](issue-3-design.md)\n", []), (LINKED, [":(literal)README.md"])])
def test_the_sync_reads_the_tree_outside_issues_only_at_the_link_targets(world, tmp_path, monkeypatch, text, outside):
    # ツリーは `issues/` の下だけを読み、`issues/` の外はリンクの指し先に絞って読む（ツリーの全体は読まない）
    _approve_more(world, tmp_path, {PLAN: text})
    listed: list[tuple[str, ...]] = []
    run, run_bytes = Git.run, Git.run_bytes
    monkeypatch.setattr(Git, "run", lambda self, *a, **kw: (listed.append(a) if a[:1] == ("ls-tree",) else None) or run(self, *a, **kw))
    monkeypatch.setattr(
        Git, "run_bytes", lambda self, *a, **kw: (listed.append(a) if a[:1] == ("ls-tree",) else None) or run_bytes(self, *a, **kw)
    )

    out = _sync(world)

    assert out["status"] == "ok", out
    specs = [a[a.index("--") + 1 :] for a in listed if "--" in a]
    assert len(specs) == len(listed)  # どの読み出しもパスを絞る
    assert {p for spec in specs for p in spec} - {"issues/"} == set(outside)


def _migrated_sprint(w, tmp_path) -> Path:
    """送り先のスプリントに旧い形の承認した文書を届け、別の worktree でそれを migrate したスプリントの作業場所を返す。"""
    _approve_more(w, tmp_path, {PLAN: LINKED})
    _sh(w.work, "fetch", "-q", str(w.bare), "design")
    _sh(w.work, "merge", "-q", "--ff-only", "FETCH_HEAD")
    _sh(w.work, "push", "-q", str(w.bare), f"HEAD:refs/heads/{SPRINT}")
    _sh(w.work, "switch", "-q", "-c", "parking")
    wt = tmp_path / "wt"
    _sh(w.work, "worktree", "add", "-q", str(wt), SPRINT)
    got = issues_migrate.migrate(wt)
    assert got["status"] == "ok", got
    w.context = {**w.context, "worktree": str(wt)}
    w.machine = _machine(w.st, "s2", w.context)
    return wt


def test_a_sprint_migrated_after_the_approval_is_not_a_conflict_and_the_migration_commits_are_sent(world, tmp_path):
    wt = _migrated_sprint(world, tmp_path)
    local = _sh(wt, "rev-parse", "HEAD")

    out = units_sync.sync_approved(world.st, world.machine, wt, world.hub)

    assert out["status"] == "ok", out
    # 承認した本文は移行だけでそろうので、文書の反映のコミットは作らず、移行のコミットだけを送る
    assert _sh(wt, "rev-parse", "HEAD") == local == _remote(world)
    assert _sh(world.bare, "show", f"refs/heads/{SPRINT}:{NEW_PLAN}") == "# 実装計画\n\n[設計](design.md)・[README](../../README.md)"


def test_a_commit_outside_the_migration_record_is_not_sent_with_it(world, tmp_path):
    wt = _migrated_sprint(world, tmp_path)
    _commit(wt, {"local.txt": "x\n"}, "手元だけ")
    before = _remote(world)

    out = units_sync.sync_approved(world.st, world.machine, wt, world.hub)

    assert out["status"] == "stopped" and _kind(out) == "refused", out
    assert _remote(world) == before


def test_outgoing_errors_allow_the_unsent_tail_of_the_migration_then_one_document_commit(tmp_path):
    work = tmp_path / "w"
    _sh(tmp_path, "init", "-q", "-b", "main", str(work))
    tip = _commit(work, {"a.txt": "a\n"}, "tip")
    first = _commit(work, {"issues/3/plan.md": "x\n"}, "移行 1")
    second = _commit(work, {"issues/3/design.md": "y\n"}, "移行 2")
    doc = _commit(work, {"issues/3/plan.md": "z\n"}, "文書")
    git = Git(work)

    assert units_sync.outgoing_errors(git, tip, doc, ["issues/3/plan.md"], [first, second]) == []
    assert units_sync.outgoing_errors(git, first, doc, ["issues/3/plan.md"], [first, second]) == []  # 1 つ目は届いている
    assert units_sync.outgoing_errors(git, tip, second, [], [first, second]) == []  # 文書の反映のコミットは 0 個でもよい
    assert units_sync.outgoing_errors(git, tip, doc, ["issues/3/plan.md"], [second])  # 記録に無い移行のコミットが混ざる
    assert units_sync.outgoing_errors(git, tip, doc, ["issues/3/plan.md"])  # 移行の記録が無ければ今までどおり 1 件だけ


def test_outgoing_errors_allow_only_the_removal_of_the_legacy_path(tmp_path):
    work = tmp_path / "w"
    _sh(tmp_path, "init", "-q", "-b", "main", str(work))
    tip = _commit(work, {PLAN: "x\n"}, "tip")
    _sh(work, "rm", "-q", "--", PLAN)
    _write(work, {NEW_PLAN: "y\n"})
    _sh(work, "add", "--", NEW_PLAN)
    _sh(work, "commit", "-q", "-m", "反映")
    moved = _sh(work, "rev-parse", "HEAD")
    changed = _commit(work, {PLAN: "承認していない中身\n"}, "旧いパスを足す")
    gone = _commit(work, {NEW_PLAN: "z\n"}, "戻す")
    _sh(work, "rm", "-q", "--", PLAN)
    _sh(work, "commit", "-q", "-m", "承認していない中身を消す")
    erased = _sh(work, "rev-parse", "HEAD")
    git = Git(work)
    checked = {PLAN: ("100644", _sh(work, "rev-parse", f"{tip}:{PLAN}"))}  # 同期が三者の比べで確かめた、消す前の中身

    assert units_sync.outgoing_errors(git, tip, moved, [NEW_PLAN], removable=checked) == []
    assert units_sync.outgoing_errors(git, moved, changed, [NEW_PLAN], removable=checked)  # 旧いパスへの追加は送らない
    assert units_sync.outgoing_errors(git, tip, moved, [NEW_PLAN])  # 同期が確かめていない削除は送らない
    # 確かめた中身と違う旧いパスを消すコミットも送らない
    assert units_sync.outgoing_errors(git, gone, erased, [NEW_PLAN], removable=checked)


def test_migration_commits_remade_by_a_rebase_are_checked_and_sent(world, tmp_path):
    wt = _migrated_sprint(world, tmp_path)
    # 送り先が先に進み、push を拒まれた利用者が案内どおり rebase すると、移行のコミットは別の SHA で作り直される
    other = tmp_path / "other2"
    _sh(tmp_path, "clone", "-q", "-b", SPRINT, str(world.bare), str(other))
    _commit(other, {"else.txt": "x\n"}, "ほかの変更")
    _sh(other, "push", "-q", "origin", f"HEAD:refs/heads/{SPRINT}")
    _sh(wt, "fetch", "-q", str(world.bare), SPRINT)
    _sh(wt, "rebase", "-q", "FETCH_HEAD")

    out = units_sync.sync_approved(world.st, world.machine, wt, world.hub)

    assert out["status"] == "ok", out
    assert _remote(world) == _sh(wt, "rev-parse", "HEAD")


def test_a_rewritten_link_whose_target_is_missing_on_the_branch_is_warned(world, tmp_path):
    # 補足の資料は同期しないので、リンクは移動後の場所からの相対パスに直すが、手元の HEAD に無いことを warnings に載せる
    _approve_more(
        world,
        tmp_path,
        {PLAN: "# 実装計画\n\n[補足](issue-3-notes.md)・[設計](issue-3-design.md)\n", "issues/issue-3-notes.md": "# 補足\n"},
    )

    out = _sync(world)

    assert out["status"] == "ok", out
    assert _sh(world.bare, "show", f"refs/heads/{SPRINT}:{NEW_PLAN}") == "# 実装計画\n\n[補足](../issue-3-notes.md)・[設計](design.md)"
    [line] = [w for w in out["warnings"] if "issue-3-notes.md" in w]
    assert NEW_PLAN in line and "issues/issue-3-notes.md" in line
    assert not any("issues/3/design.md" in w for w in out["warnings"])  # 一緒に反映する文書へのリンクは警告しない
