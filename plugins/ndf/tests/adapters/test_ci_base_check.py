"""ユニットのプランの 1 回の確かめ（`ndf ci base-check --branch`）: 分岐の表の行ごとに、一時のリポジトリで確かめる（#5231 の決定 3〜6）。

マージ先（スプリントブランチ）は bare の origin に置き、ユニットの作業場所はその clone にする。
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any, Optional

import git_sandbox
import pytest

from ndf import ci_base_check, ci_base_record as record, ci_cli
from ndf.adapters import git as git_mod
from ndf.adapters import git_merge

SPRINT = "sprint/x"
UNIT = "sprint/x-u1-aaaaaaaa"
REPO = "o/r"
BIG = "".join(f"line {n}\n" for n in range(20))


class World:
    """bare の origin（スプリントブランチ `sprint/x`）と、そこから切ったユニットの作業場所 `unit`。"""

    def __init__(self, tmp_path: Path, files: Optional[dict[str, str]] = None) -> None:
        self.origin = tmp_path / "origin.git"
        self.unit = tmp_path / "unit"
        self.other = tmp_path / "other"
        git_sandbox.sh(tmp_path, "init", "-q", "--bare", "-b", "main", str(self.origin))
        git_sandbox.sh(tmp_path, "clone", "-q", str(self.origin), str(self.other))
        git_sandbox.sh(self.other, "switch", "-q", "-c", SPRINT)
        self.start = self.commit(self.other, files or {"a.txt": "a\n"}, "start")
        git_sandbox.sh(self.other, "push", "-q", "origin", SPRINT)
        git_sandbox.sh(tmp_path, "clone", "-q", "-b", SPRINT, str(self.origin), str(self.unit))
        git_sandbox.sh(self.unit, "switch", "-q", "-c", UNIT)

    @staticmethod
    def commit(repo: Path, files: dict[str, str], message: str) -> str:
        for name, text in files.items():
            (repo / name).write_text(text, encoding="utf-8")
        git_sandbox.sh(repo, "add", "-A")
        git_sandbox.sh(repo, "commit", "-q", "-m", message)
        return git_sandbox.sh(repo, "rev-parse", "HEAD", strip=True)

    def advance_base(self, files: dict[str, str]) -> str:
        """origin のスプリントブランチを進める（ユニットの作業場所は取得しない）。"""
        git_sandbox.sh(self.other, "switch", "-q", SPRINT)
        sha = self.commit(self.other, files, "base")
        git_sandbox.sh(self.other, "push", "-q", "origin", SPRINT)
        return sha

    def unit_commit(self, files: dict[str, str]) -> str:
        return self.commit(self.unit, files, "unit")

    def head(self) -> str:
        return git_sandbox.sh(self.unit, "rev-parse", "HEAD", strip=True)

    def state(self) -> tuple[str, str, str]:
        """作業場所の HEAD・index・追跡するファイルの変更（変わらないことの確かめ）。"""
        return self.head(), git_sandbox.sh(self.unit, "ls-files", "-s"), git_sandbox.sh(self.unit, "status", "--porcelain")

    def merging(self) -> bool:
        return (self.unit / ".git" / "MERGE_HEAD").exists()

    def record(self) -> record.Record:
        return record.read_base_record(record.base_record_path(self.unit, REPO, UNIT))


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> World:
    git_sandbox.isolate_git(tmp_path, monkeypatch)
    made = World(tmp_path)
    monkeypatch.chdir(made.unit)
    return made


def _run(tmp_path: Path, *extra: str, branch: str = UNIT) -> tuple[int, dict[str, Any]]:
    out = tmp_path / "base-check.json"
    out.unlink(missing_ok=True)
    code = ci_cli.main(
        ["base-check", "--repo", REPO, "--branch", branch, "--base", SPRINT, "--remote", "origin", "--out", str(out), *extra]
    )
    return code, json.loads(out.read_text(encoding="utf-8"))


def _cause(out: dict[str, Any]) -> Optional[str]:
    return out.get("cause", {}).get("kind")


def test_a_merge_that_is_not_finished_stops_with_precondition_and_changes_nothing(world: World, tmp_path: Path) -> None:
    # 利用者の手のマージが衝突して止まっている作業場所（受け入れ条件 4）
    world.unit_commit({"a.txt": "unit\n"})
    world.advance_base({"a.txt": "base\n"})
    git_sandbox.sh(world.unit, "fetch", "-q", "origin")
    stopped_merge = git_mod.Git(world.unit).attempt("merge", "--no-edit", f"origin/{SPRINT}")
    assert stopped_merge.returncode != 0 and world.merging()
    before = world.state()
    code, out = _run(tmp_path)
    assert (code, _cause(out)) == (3, "precondition")
    assert "終わっていないマージ" in out["summary"]
    assert world.state() == before and world.merging()
    # 再開の手順を案内した理由が失敗の欄に残る（確かめの欄は書かない）
    rec = world.record()
    assert rec.check is None and rec.failure is not None and "終わっていないマージ" in rec.failure.reason


def test_a_conflict_with_a_change_pushed_after_the_last_fetch_is_found(world: World, tmp_path: Path) -> None:
    # 手元の追跡ブランチは古い。確かめる直前に取得し直すので、後から足された衝突を見つける（受け入れ条件 7）
    world.unit_commit({"a.txt": "unit\n"})
    stale = git_sandbox.sh(world.unit, "rev-parse", f"refs/remotes/origin/{SPRINT}", strip=True)
    base = world.advance_base({"a.txt": "base\n"})
    code, out = _run(tmp_path)
    assert (code, _cause(out)) == (4, "base_conflict")
    assert out["metrics"]["files"] == ["a.txt"] and out["metrics"]["merged"] is False
    assert world.merging()
    assert git_sandbox.sh(world.unit, "rev-parse", "MERGE_HEAD", strip=True) == base
    # 追跡参照には触れない（取得した SHA を直接使う）
    assert git_sandbox.sh(world.unit, "rev-parse", f"refs/remotes/origin/{SPRINT}", strip=True) == stale
    check = world.record().check
    assert check is not None and check.result == record.CONFLICT and check.files == ("a.txt",)
    assert check.pair == record.Pair(base, out["metrics"]["pair"]["unit"])


def test_a_clean_merge_target_is_merged_with_a_merge_commit_and_the_pushed_commits_stay(world: World, tmp_path: Path) -> None:
    # 受け入れ条件 2: rebase も force push もしない。マージのコミットの親は確かめた HEAD とマージ先
    unit_before = world.unit_commit({"u.txt": "unit\n"})
    base = world.advance_base({"b.txt": "base\n"})
    code, out = _run(tmp_path)
    assert (code, _cause(out)) == (3, "base_merged")
    assert out["metrics"]["merged"] is True and out["metrics"]["result"] == record.CLEAN
    assert git_sandbox.sh(world.unit, "rev-list", "--parents", "-n", "1", "HEAD", strip=True).split()[1:] == [unit_before, base]
    assert sorted(git_sandbox.sh(world.unit, "ls-files", strip=True).split()) == ["a.txt", "b.txt", "u.txt"]
    assert git_sandbox.sh(world.unit, "status", "--porcelain") == "" and not world.merging()
    # 2 回目はマージ済みなので merge-tree を打たず、書き換えない
    head = world.head()
    code, out = _run(tmp_path)
    assert (code, out["status"], out["metrics"]["merged"], out["metrics"]["result"]) == (0, "ok", False, record.UP_TO_DATE)
    assert world.head() == head


def test_uncommitted_changes_are_never_rewritten_and_the_check_is_only_recorded(world: World, tmp_path: Path) -> None:
    # 受け入れ条件 4: worker が作業中の未コミットの変更を、マージのコミットでも衝突の展開でも書き換えない
    world.unit_commit({"u.txt": "unit\n"})
    world.advance_base({"b.txt": "base\n"})
    (world.unit / "u.txt").write_text("editing\n", encoding="utf-8")
    before = world.state()
    code, out = _run(tmp_path)
    assert (code, out["status"], out["metrics"]["merged"]) == (0, "ok", False)
    assert world.state() == before and (world.unit / "u.txt").read_text(encoding="utf-8") == "editing\n"
    assert world.record().check.result == record.CLEAN  # type: ignore[union-attr]
    # 衝突する組でも、作業場所へ衝突を展開しない
    world.advance_base({"u.txt": "base\n"})
    code, out = _run(tmp_path)
    assert (code, out["status"], out["metrics"]["result"]) == (0, "ok", record.CONFLICT)
    assert world.state() == before and not world.merging()


def test_a_failure_to_fetch_the_target_is_recorded_as_a_failure_and_the_run_goes_on(world: World, tmp_path: Path) -> None:
    # 組を得る前の失敗は確かめの欄を書かず、失敗の欄に理由を書いて ok で進む（受け入れ条件 10 の前段: 「衝突なし」にしない）
    before = world.state()
    code, out = _run(tmp_path, "--remote", "nosuch")
    assert (code, out["status"], out["metrics"]["pair"]) == (0, "ok", None)
    assert out["warnings"] and world.state() == before
    rec = world.record()
    assert rec.check is None and rec.failure is not None and rec.failure.reason in out["warnings"][0]


def test_a_failure_of_merge_tree_is_recorded_as_unknown_and_is_checked_again_next_time(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    world.unit_commit({"u.txt": "unit\n"})
    world.advance_base({"b.txt": "base\n"})
    real, calls = git_merge.merge_check, []

    def failing(scratch: git_merge.Scratch, unit: str, base: str) -> git_merge.MergeCheck:
        calls.append(unit)
        raise git_mod.GitError("一時の失敗")

    monkeypatch.setattr(ci_base_check.git_merge, "merge_check", failing)
    before = world.state()
    code, out = _run(tmp_path)
    assert (code, out["status"], out["metrics"]["result"]) == (0, "ok", record.UNKNOWN)
    assert world.state() == before and any("一時の失敗" in w for w in out["warnings"])
    # `UNKNOWN` は再利用しない。次の回が同じ組を確かめ直し、成功すればマージする
    monkeypatch.setattr(ci_base_check.git_merge, "merge_check", real)
    code, out = _run(tmp_path)
    assert (code, _cause(out), len(calls)) == (3, "base_merged", 1)
    assert world.record().check.result == record.CLEAN  # type: ignore[union-attr]


def test_the_recorded_result_is_reused_only_for_the_same_pair_by_the_table_of_checked(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    world.unit_commit({"a.txt": "unit\n"})
    world.advance_base({"a.txt": "base\n"})
    git_sandbox.sh(world.unit, "fetch", "-q", "origin")
    real, calls = git_merge.merge_check, []

    def counting(scratch: git_merge.Scratch, unit: str, base: str) -> git_merge.MergeCheck:
        calls.append(unit)
        return real(scratch, unit, base)

    monkeypatch.setattr(ci_base_check.git_merge, "merge_check", counting)
    g = git_mod.Git(world.unit)
    pair = record.Pair(g.rev_parse(f"refs/remotes/origin/{SPRINT}"), world.head())
    target = ci_base_check.Target(record.writable_path(world.unit, REPO, UNIT), UNIT)
    scratch_of = lambda: git_merge.scratch_repo(g.common_dir() / "objects")  # noqa: E731
    with scratch_of() as scratch:
        # 組が違えば打って書き、同じ `CONFLICT` は再利用する
        for expected in (1, 1):
            got = ci_base_check._checked(g, lambda: scratch, target, pair, True)
            assert (got.field.result, got.tree, len(calls)) == (record.CONFLICT, None, expected)
        # 新しい組は確かめ直す
        other = record.Pair(pair.base, world.unit_commit({"c.txt": "c\n"}))
        ci_base_check._checked(g, lambda: scratch, target, other, False)
        assert len(calls) == 2


def test_a_clean_result_is_reused_without_a_tree_and_checked_again_when_the_tree_is_needed(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    world.unit_commit({"u.txt": "unit\n"})
    world.advance_base({"b.txt": "base\n"})
    real, calls = git_merge.merge_check, []

    def counting(scratch: git_merge.Scratch, unit: str, base: str) -> git_merge.MergeCheck:
        calls.append(unit)
        return real(scratch, unit, base)

    monkeypatch.setattr(ci_base_check.git_merge, "merge_check", counting)
    g = git_mod.Git(world.unit)
    base = git_mod.Git(world.unit).attempt("ls-remote", "origin", f"refs/heads/{SPRINT}").stdout.split()[0]
    g.fetch("origin", f"refs/heads/{SPRINT}")
    pair = record.Pair(base, world.head())
    target = ci_base_check.Target(record.writable_path(world.unit, REPO, UNIT), UNIT)
    with git_merge.scratch_repo(g.common_dir() / "objects") as scratch:
        first = ci_base_check._checked(g, lambda: scratch, target, pair, False)
        again = ci_base_check._checked(g, lambda: scratch, target, pair, False)
        needed = ci_base_check._checked(g, lambda: scratch, target, pair, True)
    assert (first.field.result, first.tree is not None, again.tree, needed.tree is not None, len(calls)) == (
        record.CLEAN,
        True,
        None,
        True,
        2,
    )


def test_ignored_files_the_merge_target_adds_are_kept_and_the_merge_is_not_made(world: World, tmp_path: Path) -> None:
    # 無視対象のファイルの上書きになるマージは、書き換えず `UNKNOWN` の ok
    world.unit_commit({".gitignore": "*.log\n"})
    (world.unit / "out.log").write_text("mine\n", encoding="utf-8")
    world.advance_base({"out.log": "base\n"})
    before = world.head()
    code, out = _run(tmp_path)
    assert (code, out["status"], out["metrics"]["merged"]) == (0, "ok", False)
    assert world.head() == before and (world.unit / "out.log").read_text(encoding="utf-8") == "mine\n"
    assert world.record().check.result == record.UNKNOWN  # type: ignore[union-attr]
    assert out["warnings"]


def test_an_ignored_file_in_the_place_of_an_added_folder_is_kept(world: World, tmp_path: Path) -> None:
    world.unit_commit({".gitignore": "cache\n"})
    (world.unit / "cache").write_text("mine\n", encoding="utf-8")
    (world.other / "cache").mkdir()
    world.advance_base({"cache/x.txt": "base\n"})
    before = world.head()
    code, out = _run(tmp_path)
    assert (code, out["status"], out["metrics"]["merged"]) == (0, "ok", False)
    assert world.head() == before and (world.unit / "cache").read_text(encoding="utf-8") == "mine\n"


def _refs(repo: Path) -> dict[str, str]:
    """ブランチの名前 → SHA。"""
    rows = git_sandbox.sh(repo, "for-each-ref", "--format=%(refname:short) %(objectname)", "refs/heads").splitlines()
    return dict(row.split() for row in rows)


def _other_with_a_file(world: World) -> str:
    """作業場所に、マージの起点から切ってファイル `o.txt` を足したブランチ `other` を作る（HEAD はユニットのブランチのまま）。"""
    git_sandbox.sh(world.unit, "switch", "-q", "-c", "other", world.start)
    sha = world.commit(world.unit, {"o.txt": "other\n"}, "other")
    git_sandbox.sh(world.unit, "switch", "-q", UNIT)
    return sha


@pytest.mark.parametrize("conflict", [False, True])
@pytest.mark.parametrize("move", ["same-sha", "other-files", "reset-soft"])
def test_a_switch_while_the_worktree_is_updated_is_refused_and_leaves_other_branches_alone(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, conflict: bool, move: str
) -> None:
    # 押さえた後、作業場所を更新する直前に、同じ SHA の新しいブランチへ・ファイルの違うブランチへ切り替えるか、HEAD を祖先へ戻す。
    # どれも Git が断り（index と HEAD・ブランチのロック）、ユニットのブランチへのマージだけが進む。`other` の参照・index・worktree は変わらない
    other = _other_with_a_file(world)
    unit = world.unit_commit({"a.txt": "unit\n"} if conflict else {"u.txt": "unit\n"})
    world.advance_base({"b.txt": "base\n", **({"a.txt": "base\n"} if conflict else {})})
    real, refused = git_mod.Git.merge_ff, []
    move_args = {
        "same-sha": ("switch", "-q", "-c", "late"),
        "other-files": ("switch", "-q", "other"),
        "reset-soft": ("reset", "-q", "--soft", world.start),
    }

    def moving(self: git_mod.Git, ref: str, *options: str) -> Any:
        refused.append(git_mod.Git(world.unit).attempt(*move_args[move]).returncode)
        return real(self, ref, *options)

    monkeypatch.setattr(git_mod.Git, "merge_ff", moving)
    code, out = _run(tmp_path)
    assert refused and refused[0] != 0
    assert _cause(out) == ("base_conflict" if conflict else "base_merged")
    # HEAD はユニットのブランチのまま。ユニットのブランチはマージのコミットへ進むか（衝突なし）、確かめた SHA のまま（衝突あり）
    assert git_sandbox.sh(world.unit, "symbolic-ref", "HEAD", strip=True) == f"refs/heads/{UNIT}"
    refs = _refs(world.unit)
    assert refs["other"] == other and refs.get("late", unit) == unit
    assert (refs[UNIT] == unit) == conflict and world.merging() == conflict
    # worktree と index: `other` のファイルは入らず、マージ先のファイルが入る
    assert not (world.unit / "o.txt").exists() and (world.unit / "b.txt").read_text(encoding="utf-8") == "base\n"
    assert "o.txt" not in git_sandbox.sh(world.unit, "ls-files")
    # `other` の中身はそのまま（切り替えて確かめる）
    if conflict:
        git_sandbox.sh(world.unit, "merge", "--abort")
    git_sandbox.sh(world.unit, "switch", "-q", "other")
    assert sorted(git_sandbox.sh(world.unit, "ls-files", strip=True).split()) == ["a.txt", "o.txt"]
    assert git_sandbox.sh(world.unit, "status", "--porcelain", "--untracked-files=no") == ""


def test_an_ignored_file_made_just_before_the_update_is_kept(world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # 確かめた後にビルドが無視対象のファイルを作る。作業場所を更新する Git 自身が上書きを断る
    world.unit_commit({".gitignore": "*.log\n"})
    world.advance_base({"out.log": "base\n", "b.txt": "base\n"})
    before, real = world.head(), git_mod.Git.merge_ff

    def building(self: git_mod.Git, ref: str, *options: str) -> Any:
        (world.unit / "out.log").write_text("mine\n", encoding="utf-8")
        return real(self, ref, *options)

    monkeypatch.setattr(git_mod.Git, "merge_ff", building)
    code, out = _run(tmp_path)
    assert (code, out["status"], out["metrics"]["merged"]) == (0, "ok", False)
    assert world.head() == before and (world.unit / "out.log").read_text(encoding="utf-8") == "mine\n"
    assert not (world.unit / "b.txt").exists() and git_sandbox.sh(world.unit, "status", "--porcelain") == ""


@pytest.mark.parametrize("conflict", [False, True])
def test_a_tracked_file_the_merge_target_replaces_with_a_folder_is_merged(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, conflict: bool
) -> None:
    git_sandbox.isolate_git(tmp_path, monkeypatch)
    made = World(tmp_path, {"config": "old\n", "a.txt": "a\n"})
    monkeypatch.chdir(made.unit)
    made.unit_commit({"a.txt": "unit\n"} if conflict else {"u.txt": "unit\n"})
    (made.other / "config").unlink()
    (made.other / "config").mkdir()
    made.advance_base({"config/default.toml": "new\n", **({"a.txt": "base\n"} if conflict else {})})
    _, out = _run(tmp_path)
    assert _cause(out) == ("base_conflict" if conflict else "base_merged")
    assert (made.unit / "config" / "default.toml").read_text(encoding="utf-8") == "new\n"


def test_ignored_files_are_kept_when_the_merge_target_conflicts(world: World, tmp_path: Path) -> None:
    # `git merge --no-overwrite-ignore` は fast-forward でないマージでは無視対象を上書きするので、始める前に断る
    world.unit_commit({".gitignore": "*.log\n", "a.txt": "unit\n"})
    (world.unit / "out.log").write_text("mine\n", encoding="utf-8")
    world.advance_base({"out.log": "base\n", "a.txt": "base\n"})
    before = world.state()
    code, out = _run(tmp_path)
    assert (code, out["status"], out["metrics"]["result"]) == (0, "ok", record.UNKNOWN)
    assert world.state() == before and not world.merging()
    assert (world.unit / "out.log").read_text(encoding="utf-8") == "mine\n"


def test_an_ignored_file_made_just_before_the_conflict_is_expanded_is_kept(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # 押さえた後、衝突を展開する直前にビルドが無視対象のファイルを作る。展開する Git の 1 回の操作が上書きを断り、何も変えない
    world.unit_commit({".gitignore": "*.log\n", "a.txt": "unit\n"})
    world.advance_base({"out.log": "base\n", "a.txt": "base\n"})
    real = git_mod.Git.merge_ff

    def building(self: git_mod.Git, ref: str, *options: str) -> Any:
        (world.unit / "out.log").write_text("mine\n", encoding="utf-8")
        return real(self, ref, *options)

    monkeypatch.setattr(git_mod.Git, "merge_ff", building)
    before = world.state()
    code, out = _run(tmp_path)
    assert (code, out["status"], out["metrics"]["result"]) == (0, "ok", record.UNKNOWN)
    assert world.state() == before and not world.merging()
    assert (world.unit / "out.log").read_text(encoding="utf-8") == "mine\n"
    assert not (world.unit / ".git" / "index.lock").exists()


def test_a_failure_after_the_conflict_is_expanded_puts_everything_back(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # 衝突を worktree へ展開した後、`MERGE_HEAD` などを書けない。展開と書いたファイルを戻し、参照・index・worktree を変えない
    world.unit_commit({"a.txt": "unit\n"})
    world.advance_base({"a.txt": "base\n", "b.txt": "base\n"})
    real = ci_base_check.git_index.Hold.put

    def failing(self: Any, name: str, text: str) -> None:
        if name == "MERGE_MSG":
            raise OSError("書けない")
        real(self, name, text)

    monkeypatch.setattr(ci_base_check.git_index.Hold, "put", failing)
    before = world.state()
    code, out = _run(tmp_path)
    assert (code, out["status"], out["metrics"]["result"]) == (0, "ok", record.UNKNOWN)
    assert world.state() == before and not world.merging() and not (world.unit / "b.txt").exists()
    assert (world.unit / "a.txt").read_text(encoding="utf-8") == "unit\n"
    assert not (world.unit / ".git" / "MERGE_MODE").exists() and not (world.unit / ".git" / "index.lock").exists()


@pytest.mark.parametrize("conflict", [False, True])
def test_a_failure_to_replace_the_index_puts_the_branch_and_the_worktree_back(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, conflict: bool
) -> None:
    # 参照を確定した後の最後の書き込み（index の置き換え）が失敗する。参照・index・worktree・マージの途中を表すファイルを戻す
    world.unit_commit({"a.txt": "unit\n"} if conflict else {"u.txt": "unit\n"})
    world.advance_base({"b.txt": "base\n", **({"a.txt": "base\n"} if conflict else {})})
    replace = ci_base_check.git_index.os.replace

    def failing(src: Any, dst: Any) -> None:
        if Path(dst).name == "index":
            raise OSError(28, "No space left on device")
        replace(src, dst)

    monkeypatch.setattr(ci_base_check.git_index.os, "replace", failing)
    before = world.state()
    code, out = _run(tmp_path)
    assert (code, out["status"], out["metrics"]["merged"], out["metrics"]["result"]) == (0, "ok", False, record.UNKNOWN)
    assert world.state() == before and not world.merging() and not (world.unit / "b.txt").exists()
    assert not (world.unit / ".git" / "index.lock").exists()


def test_a_file_made_after_the_expansion_is_kept_and_the_run_stops_when_it_cannot_be_put_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # マージ先がファイルをフォルダへ置き換え、展開した後にその下へビルドがファイルを作ってから失敗する
    git_sandbox.isolate_git(tmp_path, monkeypatch)
    made = World(tmp_path, {"config": "old\n", "a.txt": "a\n"})
    monkeypatch.chdir(made.unit)
    made.unit_commit({"a.txt": "unit\n"})
    (made.other / "config").unlink()
    (made.other / "config").mkdir()
    made.advance_base({"config/default.toml": "new\n", "a.txt": "base\n"})

    def failing(self: Any, name: str, text: str) -> None:
        (made.unit / "config" / "built.txt").write_text("mine\n", encoding="utf-8")
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(ci_base_check.git_index.Hold, "put", failing)
    head = made.head()
    code, out = _run(tmp_path)
    assert (code, _cause(out), out["metrics"]["merged"]) == (3, "precondition", False)
    assert "戻しきれなかった" in out["summary"]
    assert (made.unit / "config" / "built.txt").read_text(encoding="utf-8") == "mine\n"
    assert made.head() == head and not made.merging()


@pytest.mark.parametrize("conflict", [False, True])
def test_a_sparse_checkout_keeps_its_range_and_the_untracked_files(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, conflict: bool) -> None:
    git_sandbox.isolate_git(tmp_path, monkeypatch)
    made = World(tmp_path, {"a.txt": "a\n", "far.txt": "far\n"})
    monkeypatch.chdir(made.unit)
    made.unit_commit({"a.txt": "unit\n"} if conflict else {"u.txt": "unit\n"})
    git_sandbox.sh(made.unit, "sparse-checkout", "set", "--no-cone", "/*", "!/far*")
    made.advance_base({"far.txt": "base\n", "far2.txt": "base\n", "b.txt": "base\n", **({"a.txt": "base\n"} if conflict else {})})
    # マージ先が足すパスに追跡していないファイルがあれば、Git が断る
    (made.unit / "b.txt").write_text("mine\n", encoding="utf-8")
    assert _run(tmp_path)[1]["metrics"]["result"] == record.UNKNOWN
    assert (made.unit / "b.txt").read_text(encoding="utf-8") == "mine\n"
    (made.unit / "b.txt").unlink()
    _, out = _run(tmp_path)
    assert _cause(out) == ("base_conflict" if conflict else "base_merged")
    assert (made.unit / "b.txt").exists() and not list(made.unit.glob("far*"))
    assert git_sandbox.sh(made.unit, "show", ":far.txt") == "base\n"


def test_a_clean_merge_runs_post_merge_and_leaves_orig_head_however_much_the_hooks_write(world: World, tmp_path: Path) -> None:
    # `reference-transaction` がパイプの容量（64 KiB）を超えて書いても止まらない。`post-merge` は index と参照を確定した後に動く
    before = world.unit_commit({"u.txt": "unit\n"})
    git_sandbox.sh(world.unit, "update-ref", "ORIG_HEAD", world.start)
    world.advance_base({"b.txt": "base\n"})
    hooks = {
        "reference-transaction": "head -c 200000 /dev/zero | tr '\\0' x >&2",
        "post-merge": 'echo "$1 $(git rev-parse HEAD) $(git status --porcelain --untracked-files=no)" > post-merge.out',
    }
    for name, body in hooks.items():
        hook = world.unit / ".git" / "hooks" / name
        hook.write_text(f"#!/bin/sh\n{body}\n", encoding="utf-8")
        hook.chmod(0o755)
    assert _cause(_run(tmp_path)[1]) == "base_merged"
    assert (world.unit / "post-merge.out").read_text(encoding="utf-8").split() == ["0", world.head()]
    assert git_sandbox.sh(world.unit, "rev-parse", "ORIG_HEAD", strip=True) == before


def test_a_recorded_resolution_is_reused_when_the_conflict_is_expanded(world: World, tmp_path: Path) -> None:
    git_sandbox.sh(world.unit, "config", "rerere.enabled", "true")
    before = world.unit_commit({"a.txt": "unit\n"})
    world.advance_base({"a.txt": "base\n"})
    _run(tmp_path)
    assert git_sandbox.sh(world.unit, "rev-parse", "ORIG_HEAD", strip=True) == before
    world.unit_commit({"a.txt": "solved\n"})
    git_sandbox.sh(world.unit, "reset", "-q", "--hard", before)
    code, out = _run(tmp_path)
    assert (code, _cause(out), out["metrics"]["files"]) == (4, "base_conflict", ["a.txt"])
    assert (world.unit / "a.txt").read_text(encoding="utf-8") == "solved\n"


def _without_attr_source(scratch: git_merge.Scratch, unit: str, base: str) -> git_merge.MergeCheck:
    raise git_merge.AttrSourceUnsupported("古い")


def test_a_conflict_without_any_file_is_still_a_conflict(world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # 終了コードは衝突で、ステージの行が無い。確かめができない Git でも、マージのコミットを作らず修正担当へ渡す
    world.unit_commit({"u.txt": "unit\n"})
    world.advance_base({"b.txt": "base\n"})
    real = git_merge.merge_to_expand
    monkeypatch.setattr(ci_base_check.git_merge, "merge_check", _without_attr_source)
    monkeypatch.setattr(ci_base_check.git_merge, "merge_to_expand", lambda *args: real(*args)._replace(conflicted=True))
    head = world.head()
    code, out = _run(tmp_path)
    assert (code, _cause(out), out["metrics"]["merged"]) == (4, "base_conflict", False)
    assert world.merging() and world.head() == head


def test_the_output_of_a_failing_merge_driver_is_not_kept(world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    world.unit_commit({"a.txt": "unit\n"})
    world.advance_base({"a.txt": "base\n"})

    def failing(g: git_mod.Git, ours: str, theirs: str) -> git_merge.Expansion:
        raise git_mod.GitError("Authorization: Bearer t0ken")

    monkeypatch.setattr(ci_base_check.git_merge, "merge_to_expand", failing)
    code, out = _run(tmp_path)
    assert (code, out["status"], out["metrics"]["result"]) == (0, "ok", record.UNKNOWN)
    assert "t0ken" not in json.dumps(out) and "t0ken" not in str(world.record())


@pytest.mark.parametrize("conflict", [False, True])
@pytest.mark.parametrize("move", ["commit", "reset", "switch", "other-files"])
def test_a_head_that_moved_after_the_check_is_not_merged_over(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, move: str, conflict: bool
) -> None:
    # 確かめの後、作業場所を押さえる前に HEAD が動く（ユニットのコミットが進む・HEAD が祖先へ戻る・同じ SHA の別のブランチへ
    # 切り替わる・ファイルの違うブランチへ切り替わる）。どの動きでも、衝突の有無によらず参照・index・worktree を変えない
    other = _other_with_a_file(world)
    unit = world.unit_commit({"a.txt": "unit\n"} if conflict else {"u.txt": "unit\n"})
    world.advance_base({"b.txt": "base\n", **({"a.txt": "base\n"} if conflict else {})})
    real = git_merge.merge_check
    expected = {
        "commit": (UNIT, {}),
        "reset": (UNIT, {UNIT: world.start}),
        "switch": ("late", {UNIT: unit, "late": unit}),
        "other-files": ("other", {UNIT: unit}),
    }
    branch, heads = expected[move]

    def moving(scratch: git_merge.Scratch, unit_sha: str, base: str) -> git_merge.MergeCheck:
        got = real(scratch, unit_sha, base)
        if move == "commit":
            heads[UNIT] = world.unit_commit({"late.txt": "late\n"})
        else:
            args = {
                "reset": ("reset", "-q", "--hard", world.start),
                "switch": ("switch", "-q", "-c", "late"),
                "other-files": ("switch", "-q", "other"),
            }
            git_sandbox.sh(world.unit, *args[move])
        return got

    monkeypatch.setattr(ci_base_check.git_merge, "merge_check", moving)
    code, out = _run(tmp_path)
    assert (code, out["status"], out["metrics"]["merged"]) == (0, "ok", False)
    # 参照: 動かした後のブランチの SHA のまま（マージのコミットへ進んでいない）
    assert _refs(world.unit) == {SPRINT: world.start, "other": other, UNIT: unit, **heads}
    # index と worktree: 今のブランチの HEAD と同じで、マージ先のファイルも衝突も入っていない
    assert git_sandbox.sh(world.unit, "status", "--porcelain", "-b", "--untracked-files=no", strip=True) == f"## {branch}"
    assert not (world.unit / "b.txt").exists() and not world.merging()
    assert (world.unit / "o.txt").exists() == (move == "other-files") and (world.unit / "late.txt").exists() == (move == "commit")
    assert world.record().check.result == record.UNKNOWN  # type: ignore[union-attr]


def test_a_git_without_attr_source_merges_in_the_working_copy_and_records_unknown(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    world.unit_commit({"u.txt": "unit\n"})
    base = world.advance_base({"b.txt": "base\n"})
    monkeypatch.setattr(ci_base_check.git_merge, "merge_check", _without_attr_source)
    code, out = _run(tmp_path)
    assert (code, _cause(out), out["metrics"]["merged"]) == (3, "base_merged", True)
    assert base in git_sandbox.sh(world.unit, "rev-list", "--parents", "-n", "1", "HEAD")
    assert world.record().check.result == record.UNKNOWN  # type: ignore[union-attr]


def test_a_conflict_the_drivers_of_the_working_copy_resolve_still_goes_to_the_fixer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # 確かめでは衝突し、作業場所の独自のドライバがすべて解いた組。コミットせず `MERGE_HEAD` を残す
    git_sandbox.isolate_git(tmp_path, monkeypatch)
    made = World(tmp_path, {".gitattributes": "f.txt merge=mine\n", "f.txt": "f\n"})
    monkeypatch.chdir(made.unit)
    git_sandbox.sh(made.unit, "config", "merge.mine.driver", "true")
    head = made.unit_commit({"f.txt": "unit\n"})
    made.advance_base({"f.txt": "base\n"})
    code, out = _run(tmp_path)
    assert (code, _cause(out), out["metrics"]["files"]) == (4, "base_conflict", ["f.txt"])
    assert made.merging() and made.head() == head


def test_a_clean_merge_of_the_working_copy_is_committed_and_a_rejecting_hook_goes_to_the_fixer(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # ドライバが関わる行（判定は後のタスクが足す）のマージ。`pre-commit` が拒めば `MERGE_HEAD` と index を残して base_conflict
    monkeypatch.setattr(ci_base_check, "_driver_involved", lambda g, base, unit: True)
    world.unit_commit({"u.txt": "unit\n"})
    world.advance_base({"b.txt": "base\n"})
    hook = world.unit / ".git" / "hooks" / "pre-commit"
    hook.write_text("#!/bin/sh\necho 'https://me:s3cret@example.com/r Authorization: Bearer t0ken' >&2\nexit 1\n", encoding="utf-8")
    hook.chmod(0o755)
    code, out = _run(tmp_path)
    assert (code, _cause(out), out["metrics"]["merged"]) == (4, "base_conflict", False)
    assert world.merging()
    # フックが出した文字列は、URL の中でも外でも結果に載せない
    assert "マージのコミットを作れなかった" in out["summary"]
    assert "s3cret" not in json.dumps(out) and "t0ken" not in json.dumps(out)
    hook.unlink()
    git_sandbox.sh(world.unit, "merge", "--abort")
    code, out = _run(tmp_path)
    assert (code, _cause(out), out["metrics"]["merged"]) == (3, "base_merged", True)


def test_a_branch_that_is_not_the_one_checked_out_stops_with_precondition(world: World, tmp_path: Path) -> None:
    code, out = _run(tmp_path, branch="sprint/x-u2-bbbbbbbb")
    assert (code, _cause(out)) == (3, "precondition")


def test_the_result_is_written_to_the_out_file_and_to_the_standard_output(
    world: World, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code, out = _run(tmp_path)
    shown = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert (code, shown) == (0, out)
    assert out["metrics"]["record"] == str(record.base_record_path(world.unit, REPO, UNIT))


def test_the_out_file_does_not_touch_a_file_of_another_name(world: World, tmp_path: Path) -> None:
    others = tmp_path / "base-check.tmp"
    others.write_text("mine\n", encoding="utf-8")
    _run(tmp_path)
    assert others.read_text(encoding="utf-8") == "mine\n"
    assert [p.name for p in tmp_path.glob(".base-check.json.*")] == []


def test_an_out_file_that_cannot_be_written_stops_before_the_working_copy_changes(
    world: World, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    world.unit_commit({"a.txt": "unit\n"})
    world.advance_base({"a.txt": "base\n"})
    before = world.state()
    code = ci_cli.main(["base-check", "--repo", REPO, "--branch", UNIT, "--base", SPRINT, "--out", str(tmp_path)])
    shown = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert (code, _cause(shown)) == (3, "precondition")
    assert world.state() == before and not world.merging()


def test_a_failed_write_after_the_conflict_keeps_the_cause_and_the_files(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    world.unit_commit({"a.txt": "unit\n"})
    world.advance_base({"a.txt": "base\n"})

    def full(self: object, value: object) -> None:
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(ci_base_check._OutFile, "put", full)
    code = ci_cli.main(["base-check", "--repo", REPO, "--branch", UNIT, "--base", SPRINT, "--out", str(tmp_path / "o.json")])
    shown = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert (code, _cause(shown), shown["metrics"]["files"]) == (4, "base_conflict", ["a.txt"])
    assert any("No space left" in w for w in shown["warnings"])
    assert list(tmp_path.glob(".o.json.*")) == []


def test_a_failed_write_whose_temporary_file_cannot_be_removed_keeps_the_cause_and_the_files(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # 処理中に出力先のフォルダの権限が変わり、置き換えも一時ファイルの削除も断られる
    world.unit_commit({"a.txt": "unit\n"})
    world.advance_base({"a.txt": "base\n"})
    out_file = tmp_path / "o.json"
    replace, unlink = ci_base_check.os.replace, Path.unlink

    def denied_replace(src: Any, dst: Any) -> None:
        if Path(dst) == out_file:
            raise PermissionError(13, "Permission denied")
        replace(src, dst)

    def denied_unlink(self: Path, missing_ok: bool = False) -> None:
        if self.name.startswith(".o.json."):
            raise PermissionError(13, "Permission denied")
        unlink(self, missing_ok=missing_ok)

    monkeypatch.setattr(ci_base_check.os, "replace", denied_replace)
    monkeypatch.setattr(Path, "unlink", denied_unlink)
    code = ci_cli.main(["base-check", "--repo", REPO, "--branch", UNIT, "--base", SPRINT, "--out", str(out_file)])
    shown = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert (code, _cause(shown), shown["metrics"]["files"]) == (4, "base_conflict", ["a.txt"])
    assert any("書けなかった" in w for w in shown["warnings"]) and any("消せなかった" in w for w in shown["warnings"])


def test_the_record_is_kept_for_the_repository_of_the_remote_that_is_fetched(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    git_sandbox.sh(world.unit, "remote", "add", "fork", str(world.origin))
    monkeypatch.setattr(git_mod.Git, "remote_repo", lambda self, remote=None: "fork/r" if remote == "fork" else REPO)
    assert ci_cli.main(["base-check", "--branch", UNIT, "--base", SPRINT, "--remote", "fork"]) == 0
    shown = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert shown["metrics"]["record"] == str(record.base_record_path(world.unit, "fork/r", UNIT))


# --- `--require-pushed` ---------------------------------------------------------------------------------------------


def _forbid_ls_remote(monkeypatch: pytest.MonkeyPatch) -> None:
    def no(self: git_mod.Git, remote: str, branch: str) -> Optional[str]:
        raise AssertionError("git ls-remote を打たない")

    monkeypatch.setattr(git_mod.Git, "remote_head", no)


def test_a_head_contained_in_the_tracking_ref_is_pushed_without_asking_the_remote(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    git_sandbox.sh(world.unit, "push", "-q", "origin", UNIT)
    _forbid_ls_remote(monkeypatch)
    code, out = _run(tmp_path, "--require-pushed")
    assert (code, out["status"]) == (0, "ok")


def test_an_unpushed_head_goes_back_to_the_push_with_base_merged(world: World, tmp_path: Path) -> None:
    world.unit_commit({"u.txt": "unit\n"})
    code, out = _run(tmp_path, "--require-pushed")
    assert (code, _cause(out), out["metrics"]["merged"]) == (3, "base_merged", False)
    # `--require-pushed` が無ければ ok のまま
    assert _run(tmp_path)[1]["status"] == "ok"


def test_a_stale_tracking_ref_does_not_decide_when_the_remote_tip_is_the_head(world: World, tmp_path: Path) -> None:
    # push のステップが ls-remote で「リモートの HEADが手元の HEAD と同じ」と判定した後の再開: 追跡参照は進まず、無い
    world.unit_commit({"u.txt": "unit\n"})
    git_sandbox.sh(world.unit, "push", "-q", "origin", UNIT)
    git_sandbox.sh(world.unit, "update-ref", "-d", f"refs/remotes/origin/{UNIT}")
    code, out = _run(tmp_path, "--require-pushed")
    assert (code, out["status"]) == (0, "ok")
    # 追跡参照が古い（祖先判定が偽）ときも同じ
    git_sandbox.sh(world.unit, "update-ref", f"refs/remotes/origin/{UNIT}", f"{world.head()}~1")
    code, out = _run(tmp_path, "--require-pushed")
    assert (code, out["status"]) == (0, "ok")


def test_a_remote_tip_after_the_head_that_is_missing_locally_is_fetched_and_the_head_is_pushed(world: World, tmp_path: Path) -> None:
    # 別の作業場所が HEAD の後のコミットを push した。リモートの HEAD の SHA は手元に無い
    world.unit_commit({"u.txt": "unit\n"})
    git_sandbox.sh(world.unit, "push", "-q", "origin", UNIT)
    git_sandbox.sh(world.unit, "update-ref", "-d", f"refs/remotes/origin/{UNIT}")
    git_sandbox.sh(world.other, "fetch", "-q", "origin")
    git_sandbox.sh(world.other, "switch", "-q", "-c", UNIT, f"origin/{UNIT}")
    tip = world.commit(world.other, {"later.txt": "later\n"}, "later")
    git_sandbox.sh(world.other, "push", "-q", "origin", UNIT)
    assert git_mod.Git(world.unit).commit_or_none(tip) is None
    code, out = _run(tmp_path, "--require-pushed")
    assert (code, out["status"]) == (0, "ok")


def test_a_remote_tip_that_does_not_contain_the_head_is_not_pushed(world: World, tmp_path: Path) -> None:
    git_sandbox.sh(world.unit, "push", "-q", "origin", UNIT)
    world.unit_commit({"u.txt": "unit\n"})
    git_sandbox.sh(world.unit, "update-ref", "-d", f"refs/remotes/origin/{UNIT}")
    code, out = _run(tmp_path, "--require-pushed")
    assert (code, _cause(out)) == (3, "base_merged")


def test_a_failed_query_of_the_remote_tip_is_a_precondition_not_a_return_to_the_push(
    world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    world.unit_commit({"u.txt": "unit\n"})

    def failing(self: git_mod.Git, remote: str, branch: str) -> Optional[str]:
        raise git_mod.GitError("照会できない")

    monkeypatch.setattr(git_mod.Git, "remote_head", failing)
    code, out = _run(tmp_path, "--require-pushed")
    assert (code, _cause(out)) == (3, "precondition")
    assert "push 済みかを確かめられない" in out["summary"]


def test_a_failed_fetch_of_the_remote_tip_is_a_precondition(world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    world.unit_commit({"u.txt": "unit\n"})
    monkeypatch.setattr(git_mod.Git, "remote_head", lambda self, remote, branch: "f" * 40)

    def failing(g: git_mod.Git, remote: str, ref: str) -> str:
        if ref == f"refs/heads/{UNIT}":
            raise git_mod.GitError("取得できない")
        return git_mod.Git.rev_parse(g, f"refs/remotes/{remote}/{SPRINT}")

    monkeypatch.setattr(ci_base_check.git_remote, "fetch_ref", failing)
    code, out = _run(tmp_path, "--require-pushed")
    assert (code, _cause(out)) == (3, "precondition")


def test_require_pushed_is_checked_only_when_the_result_is_ok(world: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # 衝突は、push の確かめより先に base_conflict で返す
    world.unit_commit({"a.txt": "unit\n"})
    world.advance_base({"a.txt": "base\n"})
    _forbid_ls_remote(monkeypatch)
    code, out = _run(tmp_path, "--require-pushed")
    assert (code, _cause(out)) == (4, "base_conflict")


def test_the_contract_declares_the_cause_base_merged() -> None:
    from ndf.contracts import causes

    assert causes.exit_code("base_merged") == causes.exit_code("precondition")
    assert time.time() > 0
