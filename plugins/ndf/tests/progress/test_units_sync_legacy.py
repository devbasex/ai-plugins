"""旧い形で承認した文書の反映（`ndf.progress.units_sync._layout_view`）と移行のコミットの送り方のテスト（#5300 の Task 10）。

送り先・作業場所・承認の記録の組み立ては `units_sync_world` にある。
"""

from __future__ import annotations

from pathlib import Path

import pytest

from ndf.adapters.git import Git
from ndf.domains.records import issues_entry, issues_migrate
from ndf.progress import command, units_sync
from units_sync_world import (
    DEST,
    NEW_PLAN,
    PLAN,
    SPRINT,
    build_template,
    build_world,
    sh as _sh,
    write as _write,
    commit as _commit,
    machine_of as _machine,
    sync as _sync,
    remote as _remote,
    kind as _kind,
    approve_more as _approve_more,
)


@pytest.fixture(scope="module")
def template(tmp_path_factory) -> Path:
    return build_template(tmp_path_factory)


@pytest.fixture(autouse=True)
def _issue_docs(monkeypatch):
    """一番上のエントリポイント（`ndf.__main__`）と同じく、移行の部品を差し込む。"""
    monkeypatch.setattr(command, "issue_docs", issues_entry)


@pytest.fixture
def world(template, tmp_path, monkeypatch):
    yield from build_world(template, tmp_path, monkeypatch)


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
