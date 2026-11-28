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


class _Objects:
    """`Git.objects` の代わり。呼ばれた指定を記録し、無い指定は None を返す。

    `table` のキーは blob の id か `<コミット>:<パス>`。パスの値は内容で、同じ内容の blob の id を持つツリーを作る。
    """

    def __init__(self, table: dict[str, bytes], modes: dict[str, str] | None = None) -> None:
        self.table = table
        self.modes = modes or {}
        self.calls: list[list[str]] = []

    def __call__(self, specs):
        self.calls.append(list(specs))
        return [self._get(s) for s in specs]

    def _get(self, spec: str):
        if spec in self.table:
            return ("blob", self.table[spec])
        if not spec.endswith(":issues"):
            return None
        ids = {value: key for key, value in self.table.items() if ":" not in key}
        prefix = spec + "/"
        return (
            "tree",
            {k[len(prefix) :]: (self.modes.get(k, "100644"), ids.get(v, "other")) for k, v in self.table.items() if k.startswith(prefix)},
        )


def _pick(touches, parents, read, *, heads=("h",), fallback=(), numbers=(7,), tip=None):
    return history.final_version(touches, parents, frozenset(numbers), history.Starts(heads, fallback, tip), read)


def test_final_version_skips_the_old_file_replaced_by_a_combined_one() -> None:
    touches = [
        history.Touch("c1", PAIR, "A", "0"),
        history.Touch("c1", SINGLE, "D", "old"),
        history.Touch("h", PAIR, "D", "new"),
    ]
    blobs = _Objects({"old": b"OLD", "new": b"NEW", f"c1:{PAIR}": b"NEW", f"c0:{SINGLE}": b"OLD"})
    got = _pick(touches, {"h": ("c1",), "c1": ("c0",)}, blobs)
    assert got == {7: history.Deleted(PAIR, "c1", b"NEW")}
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
    blobs = _Objects({"old": b"OLD", "new": b"NEW", f"b:{SINGLE}": b"OLD", f"a:{PAIR}": b"NEW"})
    assert _pick(touches, parents, blobs, fallback=("s",)) == {7: history.Deleted(PAIR, "a", b"NEW")}


def test_final_version_prefers_the_pull_request_head_over_a_squash() -> None:
    # squash のコミットは途中の直しを持たないので、head の側の削除を読む
    touches = [history.Touch("s", SINGLE, "D", "base"), history.Touch("h", SINGLE, "D", "fixed")]
    parents = {"s": ("b",), "h": ("w",), "w": ("b",)}
    blobs = _Objects({"base": b"BASE", "fixed": b"FIXED", f"b:{SINGLE}": b"BASE", f"w:{SINGLE}": b"FIXED"})
    assert _pick(touches, parents, blobs, heads=("h",), fallback=("s",)) == {7: history.Deleted(SINGLE, "w", b"FIXED")}


def test_final_version_reads_the_fallback_history_only_when_the_heads_have_no_deletion() -> None:
    touches = [history.Touch("s", SINGLE, "D", "base")]
    blobs = _Objects({"base": b"BASE", f"b:{SINGLE}": b"BASE"})
    got = _pick(touches, {"s": ("b",), "h": ("b",)}, blobs, heads=("h",), fallback=("s",))
    assert got == {7: history.Deleted(SINGLE, "b", b"BASE")}


def test_final_version_takes_the_latest_deletion_across_unrelated_commits() -> None:
    # 要求仕様書を変えていないコミットを挟んでも、後の削除を選ぶ（探した順の最初を返さない）
    touches = [history.Touch("d1", SINGLE, "D", "one"), history.Touch("d2", SINGLE, "D", "two")]
    parents = {"h": ("d2",), "d2": ("a",), "a": ("m",), "m": ("d1", "z"), "d1": ("p",)}
    blobs = _Objects({"one": b"1", "two": b"2", f"p:{SINGLE}": b"1", f"a:{SINGLE}": b"2"})
    assert _pick(touches, parents, blobs) == {7: history.Deleted(SINGLE, "a", b"2")}


@pytest.mark.parametrize(
    ("touches", "parents"),
    [
        # 前後の分からない 2 つの削除で内容が違う
        (
            [history.Touch("d1", SINGLE, "D", "one"), history.Touch("d2", SINGLE, "D", "two")],
            {"h": ("d1", "d2"), "d1": ("p",), "d2": ("p",)},
        ),
        # 残るファイルが 2 つ
        ([history.Touch("d1", SINGLE, "D", "one"), history.Touch("d1", PAIR, "D", "two")], {"h": ("d1",), "d1": ("p",)}),
    ],
)
def test_final_version_stops_when_it_cannot_decide(touches, parents) -> None:
    blobs = _Objects({"one": b"1", "two": b"2", f"p:{SINGLE}": b"1", f"p:{PAIR}": b"2"})
    with pytest.raises(RequirementsError) as caught:
        _pick(touches, parents, blobs)
    assert caught.value.cause == "precondition"


def test_final_version_stops_when_the_deleted_content_is_not_in_the_repository() -> None:
    blobs = _Objects({f"p:{SINGLE}": b"1"})
    with pytest.raises(RequirementsError) as caught:
        _pick([history.Touch("h", SINGLE, "D", "gone")], {"h": ("p",)}, blobs)
    assert caught.value.cause == "precondition"


def test_final_version_ignores_other_numbers_without_reading() -> None:
    blobs = _Objects({})
    assert _pick([history.Touch("h", "issues/issue-78-requirements.md", "D", "x")], {"h": ("p",)}, blobs) == {}
    assert blobs.calls == []


def test_final_version_keeps_the_choice_of_each_number() -> None:
    touches = [
        history.Touch("a", SINGLE, "A", "0"),
        history.Touch("a", PAIR, "D", "pair"),
        history.Touch("h", SINGLE, "D", "single"),
    ]
    read = _Objects({"pair": b"PAIR", "single": b"SINGLE", f"p:{PAIR}": b"PAIR", f"a:{SINGLE}": b"SINGLE"})
    got = _pick(touches, {"h": ("a",), "a": ("p",)}, read, numbers=(7, 8))
    assert got == {7: history.Deleted(SINGLE, "a", b"SINGLE"), 8: history.Deleted(PAIR, "p", b"PAIR")}


def test_final_version_stops_when_only_one_of_the_deletions_was_replaced() -> None:
    # 片方のブランチは統合して消し、他方は元の単独版を直して消した
    touches = [
        history.Touch("a", PAIR, "A", "0"),
        history.Touch("a", SINGLE, "D", "old"),
        history.Touch("x", PAIR, "D", "pair"),
        history.Touch("y", SINGLE, "D", "fixed"),
    ]
    parents = {"h": ("x", "y"), "x": ("a",), "a": ("b",), "y": ("w",), "w": ("b",)}
    read = _Objects({"old": b"OLD", "pair": b"PAIR", "fixed": b"FIXED", f"b:{SINGLE}": b"OLD", f"a:{PAIR}": b"PAIR"})
    with pytest.raises(RequirementsError) as caught:
        _pick(touches, parents, read)
    assert caught.value.cause == "precondition"


def test_final_version_skips_a_file_replaced_by_one_inherited_from_the_start_point() -> None:
    # 統合先は範囲のコミットで変わっていないので、削除したコミットのツリーから見つける
    read = _Objects({"old": b"OLD", "new": b"NEW", f"b:{SINGLE}": b"OLD", f"h:{PAIR}": b"NEW"})
    assert _pick([history.Touch("h", SINGLE, "D", "old")], {"h": ("b",)}, read) == {}


def test_final_version_ignores_a_path_restored_at_the_tip() -> None:
    read = _Objects({"old": b"OLD", f"b:{SINGLE}": b"OLD", f"h:{SINGLE}": b"NEW"})
    assert _pick([history.Touch("d", SINGLE, "D", "old")], {"h": ("d",), "d": ("b",)}, read, tip="h") == {}


def test_final_version_stops_on_a_deleted_link_without_reading_its_content() -> None:
    read = _Objects({"link": b"target"})
    with pytest.raises(RequirementsError) as caught:
        _pick([history.Touch("h", SINGLE, "D", "link", "120000")], {"h": ("p",)}, read)
    assert caught.value.cause == "precondition"
    assert "link" not in read.calls[0]


def test_final_version_ignores_an_older_deletion_of_a_link() -> None:
    # リンクを消し、通常ファイルを置いてから消した
    touches = [history.Touch("d1", SINGLE, "D", "link", "120000"), history.Touch("h", SINGLE, "D", "one")]
    read = _Objects({"one": b"1", f"a:{SINGLE}": b"1"})
    assert _pick(touches, {"h": ("a",), "a": ("d1",), "d1": ("p",)}, read) == {7: history.Deleted(SINGLE, "a", b"1")}


def test_final_version_stops_when_an_octopus_merge_removes_the_file() -> None:
    read = _Objects({"one": b"1", f"a:{SINGLE}": b"1", f"b:{SINGLE}": b"1", f"c:{SINGLE}": b"1"})
    with pytest.raises(RequirementsError, match="3 親以上"):
        _pick([], {"h": ("a", "b", "c")}, read)


def test_final_version_follows_a_deletion_carried_by_an_octopus_merge() -> None:
    # a が直してから消し、b と c は直す前のまま
    touches = [history.Touch("a1", SINGLE, "M", "old"), history.Touch("a", SINGLE, "D", "new")]
    parents = {"h": ("a", "b", "c"), "a": ("a1",), "a1": ("p",), "b": ("p",), "c": ("p",)}
    read = _Objects({"old": b"OLD", "new": b"NEW", f"a1:{SINGLE}": b"NEW", f"b:{SINGLE}": b"OLD", f"c:{SINGLE}": b"OLD"})
    assert _pick(touches, parents, read) == {7: history.Deleted(SINGLE, "a1", b"NEW")}


def test_final_version_stops_when_an_octopus_merge_discards_a_version_the_side_returned_to() -> None:
    # a の側は直して、別の内容にしてから直した内容へ戻した。y の側は別の直しを消した
    touches = [
        history.Touch("a1", SINGLE, "M", "v0"),
        history.Touch("a2", SINGLE, "M", "v1"),
        history.Touch("a3", SINGLE, "M", "v2"),
        history.Touch("y1", SINGLE, "M", "v0"),
        history.Touch("y", SINGLE, "D", "v3"),
    ]
    parents = {"h": ("a3", "y", "c"), "a3": ("a2",), "a2": ("a1",), "a1": ("b",), "y": ("y1",), "y1": ("b",), "c": ("b",)}
    read = _Objects({"v0": b"0", "v1": b"1", "v2": b"2", "v3": b"3", f"a3:{SINGLE}": b"1", f"c:{SINGLE}": b"0", f"y1:{SINGLE}": b"3"})
    with pytest.raises(RequirementsError, match="3 親以上"):
        _pick(touches, parents, read)


def test_final_version_follows_a_deletion_before_the_start_point_through_an_octopus_merge() -> None:
    # B は範囲の外で要求仕様書を消した起点。t1 と t2 は消す前の A から分かれて触っていない
    read = _Objects({"v0": b"0", f"t1:{SINGLE}": b"0", f"t2:{SINGLE}": b"0"})
    assert _pick([], {"h": ("B", "t1", "t2"), "t1": ("A",), "t2": ("A",)}, read) == {}


def test_final_version_ignores_an_octopus_merge_of_the_fallback_when_the_heads_deleted_the_file() -> None:
    read = _Objects({"one": b"1", f"p:{SINGLE}": b"1", f"a:{SINGLE}": b"1", f"b:{SINGLE}": b"1", f"c:{SINGLE}": b"1"})
    got = _pick([history.Touch("h", SINGLE, "D", "one")], {"h": ("p",), "s": ("a", "b", "c")}, read, fallback=("s",))
    assert got == {7: history.Deleted(SINGLE, "p", b"1")}


def test_final_version_ignores_a_link_an_octopus_merge_kept() -> None:
    # マージはリンクに触れず、後で通常ファイルに直してから消した
    touches = [history.Touch("x", SINGLE, "T", "link", "120000"), history.Touch("h", SINGLE, "D", "one")]
    table = {"link": b"target", "one": b"1", f"x:{SINGLE}": b"1"}
    table.update({f"{c}:{SINGLE}": b"target" for c in "mabc"})
    read = _Objects(table, {f"{c}:{SINGLE}": "120000" for c in "mabc"})
    assert _pick(touches, {"h": ("x",), "x": ("m",), "m": ("a", "b", "c")}, read) == {7: history.Deleted(SINGLE, "x", b"1")}


def test_final_version_takes_a_file_added_by_an_octopus_merge_as_the_replacement() -> None:
    touches = [history.Touch("d", SINGLE, "D", "one"), history.Touch("h", PAIR, "D", "two")]
    parents = {"h": ("m",), "m": ("d", "b", "c"), "d": ("p",), "b": ("p",), "c": ("p",)}
    table = {"one": b"1", "two": b"2", f"p:{SINGLE}": b"1", f"b:{SINGLE}": b"1", f"c:{SINGLE}": b"1", f"m:{PAIR}": b"2"}
    assert _pick(touches, parents, _Objects(table)) == {7: history.Deleted(PAIR, "m", b"2")}


def test_final_version_ignores_a_replacement_added_outside_the_history_of_the_deletion() -> None:
    # head で消した後、fallback の側だけのマージが別の要求仕様書を足した。引き継ぎとは数えない
    parents = {"h": ("p",), "m": ("h", "b", "c")}
    read = _Objects({"one": b"1", f"p:{SINGLE}": b"1", f"m:{PAIR}": b"2"})
    got = _pick([history.Touch("h", SINGLE, "D", "one")], parents, read, fallback=("m",))
    assert got == {7: history.Deleted(SINGLE, "p", b"1")}


def test_final_version_stops_when_the_replacements_form_a_cycle() -> None:
    # 一方は単独版を消して統合版を残し、他方は統合版を消して単独版を残して、合流で両方が消えた
    touches = [history.Touch("x", SINGLE, "D", "one"), history.Touch("y", PAIR, "D", "two")]
    parents = {"h": ("x", "y"), "x": ("b",), "y": ("b",)}
    read = _Objects({"one": b"1", "two": b"2", f"x:{PAIR}": b"2", f"y:{SINGLE}": b"1"})
    with pytest.raises(RequirementsError, match="引き継ぎ先"):
        _pick(touches, parents, read, tip="h")


@pytest.mark.parametrize("linked", [f"p:{SINGLE}", f"h:{PAIR}"])
def test_final_version_stops_on_a_link_in_the_parent_or_the_replacement(linked: str) -> None:
    table = {"old": b"OLD", f"p:{SINGLE}": b"OLD"}
    table[linked] = table.get(linked, b"x")
    with pytest.raises(RequirementsError) as caught:
        _pick([history.Touch("h", SINGLE, "D", "old")], {"h": ("p",)}, _Objects(table, {linked: "120000"}))
    assert caught.value.cause == "precondition"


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
    return history.branch_deleted(git.Git(repo), base, frozenset({7}))[0]


def test_branch_deleted_returns_the_version_removed_on_this_branch(repo: Path) -> None:
    base = _start(repo)
    _write(repo, "v2\n")
    kept = _commit(repo, "edit")
    (repo / SINGLE).unlink()
    _commit(repo, "delete")
    _commit(repo, "empty")
    assert _deleted(repo, base) == {7: history.Deleted(SINGLE, kept, b"v2\n")}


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
    assert _deleted(repo, base) == {7: history.Deleted(SINGLE, fixed, b"v2\n")}


def test_branch_deleted_takes_the_deleting_side_when_the_merge_has_no_conflict(repo: Path) -> None:
    base = _start(repo)
    git_sandbox.sh(repo, "branch", "side")
    _write(repo, "v2\n")
    fixed = _commit(repo, "fix")
    (repo / SINGLE).unlink()
    _commit(repo, "delete")
    git_sandbox.sh(repo, "merge", "-q", "--no-ff", "-m", "merge", "side", identity=True)
    assert _deleted(repo, base) == {7: history.Deleted(SINGLE, fixed, b"v2\n")}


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
