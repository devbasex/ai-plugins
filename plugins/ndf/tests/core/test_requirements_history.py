"""履歴から読む要求仕様書の最終版（`ndf.core.requirements_history`。#4735 の詳細設計の「履歴とリリースの読み出し」）。"""

from __future__ import annotations

from pathlib import Path

import git_sandbox
import pytest

from ndf.adapters import git
from ndf.core import requirements_history as history
from ndf.core.requirements_decide import RequirementsError

SINGLE = "issues/issue-7-requirements.md"
PAIR = "issues/issue-7-8-requirements.md"


class _Blobs:
    """`Git.blobs` の代わり。呼ばれた指定を記録し、無い指定は None を返す。"""

    def __init__(self, table: dict[str, bytes]) -> None:
        self.table = table
        self.calls: list[list[str]] = []

    def __call__(self, specs):
        self.calls.append(list(specs))
        return [self.table.get(s) for s in specs]


def _pick(touches, parents, blobs, *, heads=("h",), fallback=(), numbers=(7,)):
    return history.final_version(touches, parents, frozenset(numbers), heads, fallback, blobs)


def test_final_version_skips_the_old_file_replaced_by_a_combined_one() -> None:
    touches = [
        history.Touch("c1", PAIR, "A", "0"),
        history.Touch("c1", SINGLE, "D", "old"),
        history.Touch("h", PAIR, "D", "new"),
    ]
    blobs = _Blobs({"old": b"OLD", "new": b"NEW", f"c1:{PAIR}": b"NEW", f"c0:{SINGLE}": b"OLD"})
    got = _pick(touches, {"h": ("c1",), "c1": ("c0",)}, blobs)
    assert got == {PAIR: history.Deleted("c1", b"NEW")}
    assert len(blobs.calls) == 1


def test_final_version_skips_a_file_whose_replacement_was_added_after_the_deletion() -> None:
    # squash に旧版の削除だけが残っても、head の履歴で後から足されたファイルの最終版を返す
    touches = [
        history.Touch("s", SINGLE, "D", "old"),
        history.Touch("d", SINGLE, "D", "old"),
        history.Touch("a", PAIR, "A", "0"),
        history.Touch("h", PAIR, "D", "new"),
    ]
    parents = {"s": ("b",), "d": ("b",), "a": ("d",), "h": ("a",)}
    blobs = _Blobs({"old": b"OLD", "new": b"NEW", f"b:{SINGLE}": b"OLD", f"a:{PAIR}": b"NEW"})
    assert _pick(touches, parents, blobs, fallback=("s",)) == {PAIR: history.Deleted("a", b"NEW")}


def test_final_version_prefers_the_pull_request_head_over_a_squash() -> None:
    # squash のコミットは途中の直しを持たないので、head の側の削除を読む
    touches = [history.Touch("s", SINGLE, "D", "base"), history.Touch("h", SINGLE, "D", "fixed")]
    parents = {"s": ("b",), "h": ("w",), "w": ("b",)}
    blobs = _Blobs({"base": b"BASE", "fixed": b"FIXED", f"b:{SINGLE}": b"BASE", f"w:{SINGLE}": b"FIXED"})
    assert _pick(touches, parents, blobs, heads=("h",), fallback=("s",)) == {SINGLE: history.Deleted("w", b"FIXED")}


def test_final_version_reads_the_fallback_history_only_when_the_heads_have_no_deletion() -> None:
    touches = [history.Touch("s", SINGLE, "D", "base")]
    blobs = _Blobs({"base": b"BASE", f"b:{SINGLE}": b"BASE"})
    got = _pick(touches, {"s": ("b",), "h": ("b",)}, blobs, heads=("h",), fallback=("s",))
    assert got == {SINGLE: history.Deleted("b", b"BASE")}


def test_final_version_takes_the_latest_deletion_across_unrelated_commits() -> None:
    # 要求仕様書を変えていないコミットを挟んでも、後の削除を選ぶ（探した順の最初を返さない）
    touches = [history.Touch("d1", SINGLE, "D", "one"), history.Touch("d2", SINGLE, "D", "two")]
    parents = {"h": ("d2",), "d2": ("a",), "a": ("m",), "m": ("d1", "z"), "d1": ("p",)}
    blobs = _Blobs({"one": b"1", "two": b"2", f"p:{SINGLE}": b"1", f"a:{SINGLE}": b"2"})
    assert _pick(touches, parents, blobs) == {SINGLE: history.Deleted("a", b"2")}


@pytest.mark.parametrize(
    ("touches", "parents"),
    [
        # 前後の分からない 2 つの削除で内容が違う
        ([history.Touch("d1", SINGLE, "D", "one"), history.Touch("d2", SINGLE, "D", "two")], {"h": ("d1", "d2"), "d1": ("p",), "d2": ("p",)}),
        # 残るファイルが 2 つ
        ([history.Touch("d1", SINGLE, "D", "one"), history.Touch("d1", PAIR, "D", "two")], {"h": ("d1",), "d1": ("p",)}),
    ],
)
def test_final_version_stops_when_it_cannot_decide(touches, parents) -> None:
    blobs = _Blobs({"one": b"1", "two": b"2", f"p:{SINGLE}": b"1", f"p:{PAIR}": b"2"})
    with pytest.raises(RequirementsError) as caught:
        _pick(touches, parents, blobs)
    assert caught.value.cause == "precondition"


def test_final_version_stops_when_the_deleted_content_is_not_in_the_repository() -> None:
    blobs = _Blobs({f"p:{SINGLE}": b"1"})
    with pytest.raises(RequirementsError) as caught:
        _pick([history.Touch("h", SINGLE, "D", "gone")], {"h": ("p",)}, blobs)
    assert caught.value.cause == "precondition"


def test_final_version_ignores_other_numbers_without_reading() -> None:
    blobs = _Blobs({})
    assert _pick([history.Touch("h", "issues/issue-78-requirements.md", "D", "x")], {"h": ("p",)}, blobs) == {}
    assert blobs.calls == []


def _commit(repo: Path, message: str) -> str:
    git_sandbox.sh(repo, "add", "-A", identity=True)
    git_sandbox.sh(repo, "commit", "-q", "--allow-empty", "-m", message, identity=True)
    return git_sandbox.sh(repo, "rev-parse", "HEAD", strip=True)


def _write(repo: Path, text: str, path: str = SINGLE) -> None:
    (repo / path).parent.mkdir(exist_ok=True)
    (repo / path).write_text(text)


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    git_sandbox.isolate_git(tmp_path, monkeypatch)
    path = tmp_path / "repo"
    path.mkdir()
    git_sandbox.sh(path, "init", "-q", "-b", "main")
    return path


def _start(repo: Path) -> str:
    _write(repo, "v1\n")
    base = _commit(repo, "base")
    git_sandbox.sh(repo, "checkout", "-q", "-b", "work")
    return base


def _deleted(repo: Path, base: str) -> dict[str, history.Deleted]:
    return history.branch_deleted(git.Git(repo), base, frozenset({7}))


def test_branch_deleted_returns_the_version_removed_on_this_branch(repo: Path) -> None:
    base = _start(repo)
    _write(repo, "v2\n")
    kept = _commit(repo, "edit")
    (repo / SINGLE).unlink()
    _commit(repo, "delete")
    _commit(repo, "empty")
    assert _deleted(repo, base) == {SINGLE: history.Deleted(kept, b"v2\n")}


def test_branch_deleted_ignores_deletions_before_the_start_point(repo: Path) -> None:
    _start(repo)
    (repo / SINGLE).unlink()
    base = _commit(repo, "delete")
    _commit(repo, "empty")
    assert _deleted(repo, base) == {}


def _diverge(repo: Path, side_text: str) -> str:
    """work で消し、side で直してから work へ戻る。side の直しのコミットを返す。"""
    git_sandbox.sh(repo, "checkout", "-q", "-b", "side")
    _write(repo, side_text)
    fixed = _commit(repo, "fix")
    git_sandbox.sh(repo, "checkout", "-q", "work")
    (repo / SINGLE).unlink()
    _commit(repo, "delete")
    return fixed


def _merge_by_deleting(repo: Path) -> None:
    with pytest.raises(Exception):
        git_sandbox.sh(repo, "merge", "-q", "side", identity=True)
    git_sandbox.sh(repo, "rm", "-q", "-f", SINGLE)
    _commit(repo, "merge")


def test_branch_deleted_returns_the_fixed_version_when_a_merge_resolves_by_deleting(repo: Path) -> None:
    base = _start(repo)
    fixed = _diverge(repo, "v2\n")
    _merge_by_deleting(repo)
    assert _deleted(repo, base) == {SINGLE: history.Deleted(fixed, b"v2\n")}


def test_branch_deleted_takes_the_deleting_side_when_the_merge_has_no_conflict(repo: Path) -> None:
    base = _start(repo)
    git_sandbox.sh(repo, "branch", "side")
    _write(repo, "v2\n")
    fixed = _commit(repo, "fix")
    (repo / SINGLE).unlink()
    _commit(repo, "delete")
    git_sandbox.sh(repo, "merge", "-q", "--no-ff", "-m", "merge", "side", identity=True)
    assert _deleted(repo, base) == {SINGLE: history.Deleted(fixed, b"v2\n")}


def test_branch_deleted_stops_when_both_sides_changed_the_merged_away_content(repo: Path) -> None:
    base = _start(repo)
    git_sandbox.sh(repo, "branch", "side")
    _write(repo, "mine\n")
    _commit(repo, "mine")
    git_sandbox.sh(repo, "checkout", "-q", "side")
    _write(repo, "theirs\n")
    _commit(repo, "theirs")
    git_sandbox.sh(repo, "checkout", "-q", "work")
    _merge_by_deleting(repo)
    with pytest.raises(RequirementsError) as caught:
        _deleted(repo, base)
    assert caught.value.cause == "precondition"


def test_branch_deleted_stops_on_a_shallow_clone(repo: Path, tmp_path: Path) -> None:
    _start(repo)
    head = _commit(repo, "next")
    clone = tmp_path / "shallow"
    git_sandbox.sh(tmp_path, "clone", "-q", "--depth", "1", "--branch", "work", repo.as_uri(), str(clone))
    with pytest.raises(RequirementsError, match="unshallow") as caught:
        history.branch_deleted(git.Git(clone), head, frozenset({7}))
    assert caught.value.cause == "precondition"


def test_branch_deleted_reports_a_git_failure_as_a_precondition(tmp_path: Path) -> None:
    def runner(args, cwd):
        return git.Completed(128, "", "fatal: not a git repository")

    with pytest.raises(RequirementsError) as caught:
        history.branch_deleted(git.Git(runner=runner), "a" * 40, frozenset({7}))
    assert caught.value.cause == "precondition"
