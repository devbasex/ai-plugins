"""差分の起点と、比較基点が変わって新しく PR の変更になったファイル（#3780 の Task 4。`test_crossreview_scope.py` から分けた）。"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Optional

import pytest

from ndf.adapters import git
from ndf.domains.crossreview import changes, local_scope, round_scope, scope_decide
from ndf.domains.crossreview import finish_decide as fin

from ._repos import commit, sh
from .test_crossreview_scope import APPROVED


def _record(**changed: object) -> dict:
    return {"round": 1, "head": "h1", "base": "b1", "reviewers": ["codex", "kiro"], "verdict": "changes_required", **changed}


NOW = scope_decide.Basis("b2", ("codex", "kiro"), ("今の重点",), APPROVED, unit="u2", pr="o/r#1")


def test_origin_record_ignores_the_conditions_that_only_matter_for_reuse() -> None:
    """#3780: 比較基点・重点・単位の指示・MVV・根拠の確認が違っても、差分の起点には前のラウンドを使う。"""
    row = _record(focus=["前の重点"], unit="u1", pr="o/r#1", mvv={"id": "approved:10:a:c"})
    assert scope_decide.origin_record({"rounds": [row]}, NOW) == row
    after = {"rounds": [row, _record(head="h2", verdict=fin.INCOMPLETE_REVIEWERS)]}
    assert scope_decide.origin_record(after, NOW) == row


@pytest.mark.parametrize(
    "rounds",
    [
        [],
        ["x"],
        [_record(pr="o/r#1", reviewers=["codex"])],
        [_record(pr="o/r#2")],
        [_record()],
        [_record(pr="o/r#1", head="")],
        [_record(pr="o/r#1", verdict=fin.INCOMPLETE_REVIEWERS)],
    ],
)
def test_origin_record_is_none_when_something_was_never_read(rounds: list) -> None:
    """#3780: 全員が読んだラウンドが無い・読んでいない相手役がいる・読んだ PR が違うときは起点が無い。"""
    assert scope_decide.origin_record({"rounds": rounds}, NOW) is None


LEFT = scope_decide.LEFT_OUT


@pytest.mark.parametrize(
    ("recorded", "now", "back", "reuse"),
    [
        # マージ先から差し引く範囲を確かめない起動
        ({}, None, False, True),
        # 範囲の記録の無い前のバージョンの記録は、差し引いた範囲を決められない（r4-2・r5-1）
        ({}, "", True, False),
        # どちらも差し引かなければ、merge-base が変わっても同じ範囲を読んだ（r4-3・r4-4・r5-2）
        ({LEFT: ""}, "", False, True),
        # 差し引いて読んだ後に PR をマージし、閉じた PR を同じ head で読み直す（r3-1）
        ({LEFT: "b0"}, "", ("b0", "b1"), False),
        ({LEFT: "b0"}, "b0", False, True),
        # head が進んで差し引く範囲が変わったら、前の終わりが今の終わりの祖先かを Git で確かめる。リベースで戻った場合も（r4-1）
        ({LEFT: "b0"}, "b9", ("b0", "b9"), False),
        # 前は差し引かず、今は開いた PR が fast-forward して head まで差し引く
        ({LEFT: ""}, "h1", False, False),
    ],
)
def test_the_round_is_used_only_while_the_same_changes_of_the_target_are_left_out(
    recorded: dict, now: Optional[str], back: object, reuse: bool
) -> None:
    """PR 5577 の r1-2・r3-1・r4-1〜r4-4・r5-1・r5-2: 実際に差し引いた範囲が前のラウンドと違えば収束を再利用せず、差し引いた
    変更が差分に戻るなら起点にも使わない。"""
    row = _record(pr="o/r#1", **recorded)
    basis = NOW._replace(base="b1", left_out=now)
    assert scope_decide.returns_left_out(row, basis) == back
    assert (scope_decide.origin_record({"rounds": [row]}, basis) == row) is (back is not True)
    assert scope_decide.same_review({**row, "focus": ["今の重点"], "unit": "u2", "mvv": {"id": APPROVED}}, basis) is reuse


def test_a_round_of_an_earlier_version_is_neither_reused_nor_an_origin() -> None:
    """PR 5577 の r5-1・r7-1: 前のバージョンは `--base` をコミット B に固定しても比較元の名前にマージ先のブランチを書き、M まで
    差し引いた。マージ先のリベースで merge-base が B に戻り、そのブランチを `--base` にすると、記録と今回の比較基点・比較元の名前は
    どちらも同じになる。それでも当時の差し引きが空だったとは確かめられないので、再利用も起点もしない。"""
    # PR と比較元が今回と同じ記録にし、範囲の記録の欠けだけで外れることを確かめる（r8-6）
    row = _record(base="B", pr="o/r#1", mvv={scope_decide.MVV_BRANCH: "main", "id": APPROVED})
    now = NOW._replace(base="B", base_branch="main", left_out="")
    assert scope_decide.left_out_of(row) is None
    assert scope_decide.returns_left_out(row, now) is True and scope_decide.origin_record({"rounds": [row]}, now) is None
    assert scope_decide.origin_record({"rounds": [{**row, LEFT: ""}]}, now) == {**row, LEFT: ""}
    assert scope_decide.same_review({**row, "focus": ["今の重点"], "unit": "u2"}, now) is False
    assert scope_decide.same_review({**row, LEFT: "", "focus": ["今の重点"], "unit": "u2"}, now) is True
    assert scope_decide.left_out_of({**row, LEFT: "m"}) == "m"


def _head(cwd: Path) -> str:
    return sh(cwd, "rev-parse", "HEAD").strip()


def test_origin_needs_an_ancestor_head_and_line_origin_does_not_ask_who_read(wt: Path) -> None:
    base = _head(wt)
    first = commit(wt, "a.txt", "1\n", "一")
    head = commit(wt, "a.txt", "2\n", "二")
    g = git.Git.offline(wt)
    row = _record(head=first, base=base, reviewers=["codex"])
    both = scope_decide.Basis(reviewers=("codex", "kiro"))
    assert round_scope.read_origin(g, {"rounds": [row]}, scope_decide.Basis(reviewers=("codex",)), head) == changes.Range(base, first)
    assert round_scope.read_origin(g, {"rounds": [row]}, both, head) is None
    assert round_scope.line_origin(g, {"rounds": [row]}, head) == changes.Range(base, first)
    sh(wt, "reset", "-q", "--hard", base)
    other = commit(wt, "b.txt", "x\n", "巻き直し")
    for gone in (row, _record(head="0" * 40, base=base), {k: v for k, v in row.items() if k != "base"}):
        assert round_scope.read_origin(g, {"rounds": [gone]}, scope_decide.Basis(), other) is None
        assert round_scope.line_origin(g, {"rounds": [gone]}, other) is None


def test_origin_is_dropped_when_the_changes_left_out_of_the_target_would_return(wt: Path) -> None:
    """PR 5577 の r4-1: 前のラウンドが差し引いた変更の終わりが、今の全差分が除く範囲の終わりの祖先でなければ起点にしない。"""
    base = _head(wt)
    merged = commit(wt, "m.txt", "m\n", "マージ先の変更")
    first = commit(wt, "a.txt", "1\n", "一")
    head = commit(wt, "a.txt", "2\n", "二")
    g = git.Git.offline(wt)
    row = _record(head=first, base=base, left_out=merged)
    now = scope_decide.Basis(base, reviewers=("codex", "kiro"))
    assert round_scope.read_origin(g, {"rounds": [row]}, now._replace(left_out=head), head) == changes.Range(base, first)
    assert round_scope.read_origin(g, {"rounds": [row]}, now._replace(left_out=""), head) is None


def test_origin_does_not_ask_again_whether_the_previous_head_is_an_ancestor(monkeypatch: pytest.MonkeyPatch) -> None:
    """PR 5577 の r5-7: 開いた PR が続けて fast-forward したとき、差し引いた変更の確かめは前の head の確かめと同じ組なので、もう 1 回は打たない。"""
    asked: list[tuple[str, str]] = []
    g = SimpleNamespace(is_ancestor=lambda a, b: asked.append((a, b)) or True)
    row = _record(head="h1", base="b1", left_out="h1")
    now = scope_decide.Basis("b1", reviewers=("codex", "kiro"), left_out="h2")
    assert round_scope.read_origin(g, {"rounds": [row]}, now, "h2") == changes.Range("b1", "h1")
    assert asked == [("h1", "h2")]


def _write(wt: Path, files: dict[str, str | bytes | None], message: str) -> str:
    """ファイルをまとめて書いて（None は消す）コミットする。"""
    for name, text in files.items():
        path = wt / name
        if text is None:
            path.unlink()
        else:
            path.write_bytes(text if isinstance(text, bytes) else text.encode("utf-8"))
    sh(wt, "add", "-A")
    sh(wt, "commit", "-q", "--allow-empty", "-m", message)
    return _head(wt)


def _lines(*changed: tuple[int, str]) -> str:
    """30 行の文書。`(番号, 本文)` の行だけを置き換える。"""
    rows = [f"line {n}" for n in range(1, 31)]
    for n, text in changed:
        rows[n - 1] = text
    return "".join(f"{r}\n" for r in rows)


def _start(wt: Path, files: dict) -> str:
    """比較先の始まりのコミットを作る（ブランチ `target` がここを指し、PR は今の HEAD で進む）。"""
    base = _write(wt, files, "比較先")
    sh(wt, "branch", "-f", "target", base)
    return base


def _move_base(wt: Path, files: dict) -> str:
    """比較先のブランチを進める（PR のブランチは動かさない）。"""
    pr = sh(wt, "symbolic-ref", "--short", "HEAD").strip()
    sh(wt, "checkout", "-q", "target")
    moved = _write(wt, files, "比較先が進む")
    sh(wt, "checkout", "-q", pr)
    return moved


def _merge_target(wt: Path) -> None:
    sh(wt, "merge", "-q", "--no-edit", "target")


def _new(wt: Path, previous: changes.Range, base: str) -> tuple[str, ...] | None:
    return changes.new_in_pr(git.Git.offline(wt), previous, changes.Range(base, _head(wt)), {})


def test_clean_merge_of_the_base_adds_no_new_files(wt: Path) -> None:
    """#3780: 競合の無いベースブランチのマージでは、足して渡すファイルは無い（前に変えた箇所の行がずれても）。"""
    base = _start(wt, {"a.txt": _lines(), "gone.txt": "a\nb\n", "old.txt": _lines(), "blob.bin": b"\0one"})
    head = _write(
        wt,
        {
            "a.txt": _lines((20, "pr が変えた")).replace("line 25\n", ""),
            "gone.txt": None,
            "old.txt": None,
            "new.txt": _lines(),
            "blob.bin": b"\0two",
            "added.bin": b"\0new",
            "empty.txt": "",
        },
        "PR",
    )
    moved = _move_base(wt, {"a.txt": "top 1\ntop 2\n" + _lines(), "other.txt": "x\n"})
    _merge_target(wt)
    assert _new(wt, changes.Range(base, head), moved) == ()


def test_fixes_in_the_same_round_as_a_base_merge_are_not_new(wt: Path) -> None:
    """#3780: 今回渡す差分で読む直し（消した箇所への追加・隣の行の書き換え）は、新しい変更に数えない。"""
    base = _start(wt, {"a.txt": _lines()})
    head = _write(wt, {"a.txt": _lines((11, "pr が変えた 11")).replace("line 20\n", "")}, "PR")
    moved = _move_base(wt, {"other.txt": "x\n"})
    _merge_target(wt)
    fixed = _lines((10, "直し 10"), (11, "pr が変えた 11"), (20, "同じ場所へ足した"))
    _write(wt, {"a.txt": "上に足した\n" + fixed}, "直し")
    assert _new(wt, changes.Range(base, head), moved) == ()


def test_files_that_became_pr_changes_by_switching_the_base(wt: Path) -> None:
    """#3780: 比較先を変えて PR の変更になった内容（行・実行権限・バイナリ）のあるファイルを返し、既読のファイルは返さない。"""
    older = _write(wt, {"a.txt": _lines(), "run.sh": "echo\n", "blob.bin": b"\0one", "read.txt": "1\n"}, "古い比較先")
    _write(wt, {"a.txt": _lines((3, "比較先が足した")), "blob.bin": b"\0two"}, "比較先の変更")
    sh(wt, "update-index", "--chmod=+x", "run.sh")
    sh(wt, "commit", "-q", "-m", "実行権限")
    base = _head(wt)
    sh(wt, "update-index", "--chmod=+x", "run.sh")
    head = commit(wt, "read.txt", "2\n", "PR")
    assert _new(wt, changes.Range(base, head), older) == ("a.txt", "blob.bin", "run.sh")


def test_the_same_text_added_elsewhere_in_the_file_is_new(wt: Path) -> None:
    """#3780: 読んだ行と同じ文でも、別の位置の追加は新しい変更である（本文だけを比べない）。"""
    older = _write(wt, {"a.txt": _lines()}, "古い比較先")
    base = _write(wt, {"a.txt": _lines((5, "line 5\n    log()"))}, "比較先が足した")
    head = _write(wt, {"a.txt": _lines((5, "line 5\n    log()"), (25, "line 25\n    log()"))}, "PR")
    assert _new(wt, changes.Range(base, head), older) == ("a.txt",)


def test_conflict_resolved_back_to_the_previous_head_is_new(wt: Path) -> None:
    """#3780: ベースのマージの競合を前の head の内容に戻したファイルは、前の head からの差分に出ないので返す。"""
    base = _start(wt, {"a.txt": _lines()})
    head = _write(wt, {"a.txt": _lines((10, "pr"))}, "PR")
    moved = _move_base(wt, {"a.txt": _lines((10, "base"))})
    sh(wt, "merge", "-q", "--no-edit", "-X", "ours", "target")
    assert (wt / "a.txt").read_text(encoding="utf-8") == _lines((10, "pr"))
    assert _new(wt, changes.Range(base, head), moved) == ("a.txt",)


def test_a_mode_only_fix_does_not_count_a_binary_as_read(wt: Path) -> None:
    """#3780: 今回渡す差分が権限だけを変えるバイナリは中身が渡らないので、読んだ blob と違えば返す。"""
    base = _start(wt, {"blob.bin": b"\0one"})
    head = _write(wt, {"blob.bin": b"\0pr"}, "PR")
    moved = _move_base(wt, {"blob.bin": b"\0base"})
    sh(wt, "merge", "-q", "--no-edit", "-X", "ours", "target")
    sh(wt, "update-index", "--chmod=+x", "blob.bin")
    sh(wt, "commit", "-q", "-m", "実行権限")
    assert _new(wt, changes.Range(base, head), moved) == ("blob.bin",)


@pytest.mark.parametrize("replaced", [None, "pr"], ids=["removed", "replaced"])
def test_a_read_removal_stays_read_when_a_line_is_put_in_its_place(wt: Path, replaced: str | None) -> None:
    """#3780: ベースの別の行が変わっても、読んだ削除の跡へ足した行や、読んだ置き換えの書き直しは新しい変更に数えない。"""
    base = _start(wt, {"a.txt": _lines()})
    first = _lines().replace("line 20\n", "") if replaced is None else _lines((20, replaced))
    head = _write(wt, {"a.txt": first}, "PR")
    moved = _move_base(wt, {"a.txt": _lines((2, "base"))})
    _merge_target(wt)
    _write(wt, {"a.txt": _lines((2, "base"), (20, "直し"))}, "直し")
    assert _new(wt, changes.Range(base, head), moved) == ()


def test_a_removal_added_by_the_base_next_to_a_read_one_is_new(wt: Path) -> None:
    """#3780: ベースが同じ文の行を増やし、読んだ削除と同じ箇所の削除が読んだ件数を超えれば返す。"""
    base = _start(wt, {"a.txt": _lines()})
    head = _write(wt, {"a.txt": _lines().replace("line 20\n", "")}, "PR")
    moved = _move_base(wt, {"a.txt": _lines((20, "line 20\nline 20"))})
    sh(wt, "merge", "-q", "--no-edit", "-X", "ours", "target")
    _write(wt, {"a.txt": _lines((20, "同じ場所へ足した"))}, "直し")
    assert _new(wt, changes.Range(base, head), moved) == ("a.txt",)


def _hunks(body: str) -> tuple[changes.Hunk, ...]:
    return tuple(changes._file_blocks(f"diff --git a/a.txt b/a.txt\n{body}")[0][1])


def _delta(body: str) -> changes._Delta:
    entry = changes._Entry("M", "a.txt", "a.txt", ("100644", "100644"), ("1", "2"))
    return changes._Delta({"a.txt": entry}, frozenset(), {"a.txt": _hunks(body)})


# (既読の差分, 今回渡す差分, 今の PR の差分, 未読があるか)
_REMOVALS = {
    # ベースが `X` を今回消す `A` の後ろへ移した。移す前の位置で読んだ `X` の削除には当てない
    "moved-by-the-base": (
        "@@ -1,4 +1,3 @@\n P\n-X\n A\n Z\n",
        "@@ -1,3 +1,3 @@\n P\n-A\n+R\n Z\n",
        "@@ -1,4 +1,3 @@\n P\n-A\n-X\n+R\n Z\n",
        True,
    ),
    # 今回の差分は `R1` の前の `A` を消し、今の PR の差分は `R2` の前の `A` を消す
    "same-text-at-another-position": (
        "",
        "@@ -1,3 +1,4 @@\n P\n-A\n+R1\n+R2\n Z\n",
        "@@ -1,5 +1,4 @@\n P\n R1\n-A\n R2\n Z\n",
        True,
    ),
    "same-position": (
        "",
        "@@ -1,3 +1,4 @@\n P\n-A\n+R1\n+R2\n Z\n",
        "@@ -1,3 +1,4 @@\n P\n-A\n+R1\n+R2\n Z\n",
        False,
    ),
    # 読んだのは改行のある `x` の削除で、今の PR の差分は改行の無い `x` を消す
    "newline-at-the-end": (
        "@@ -1 +1 @@\n-x\n+y\n",
        "",
        "@@ -1 +1 @@\n-x\n\\ No newline at end of file\n+y\n",
        True,
    ),
    # 種別の変更（通常のファイル → シンボリックリンク）は、削除と追加が同じ位置の別の hunk になる
    "type-change": (
        "",
        "@@ -1,2 +0,0 @@\n-P\n-Q\n@@ -0,0 +1 @@\n+t\n\\ No newline at end of file\n",
        "@@ -1,2 +0,0 @@\n-P\n-Q\n@@ -0,0 +1 @@\n+t\n\\ No newline at end of file\n",
        False,
    ),
}


def _binary(before: str, after: str) -> changes._Delta:
    entry = changes._Entry("M", "a.bin", "a.bin", ("100644", "100644"), (before, after))
    return changes._Delta({"a.bin": entry}, frozenset({"a.bin"}), {})


@pytest.mark.parametrize(
    ("seen", "since", "now", "unread"),
    [
        (("B", "A"), ("A", "C"), ("B", "C"), False),
        (("X", "A"), ("A", "C"), ("A", "C"), False),
        # ベースも同じバイナリを変え、今の PR の変更前の blob はどの差分にも無い
        (("X", "A"), ("A", "C"), ("B", "C"), True),
    ],
    ids=["read-before", "passed-before", "before-changed-by-the-base"],
)
def test_a_binary_is_read_only_when_both_of_its_blobs_were_given(seen: tuple, since: tuple, now: tuple, unread: bool) -> None:
    """#3780: バイナリは、今の PR の変更前後の blob ID が読んだ差分か今回渡す差分にあるときだけ読んだとみなす。"""
    kinds = frozenset({_binary(*now).entries["a.bin"].kind})
    assert changes._has_unread("a.bin", kinds, _binary(*now), _binary(*seen), _binary(*since)) is unread


@pytest.mark.parametrize(("seen", "since", "now", "unread"), list(_REMOVALS.values()), ids=list(_REMOVALS))
def test_a_removal_is_matched_in_order_and_at_the_position_of_the_current_fix(seen: str, since: str, now: str, unread: bool) -> None:
    """#3780: 消した行は範囲の中の順序で照らし、今回渡す差分の削除には今の head の位置も合わせる（差分を入力にして確かめる）。"""
    assert changes._has_unread_lines("a.txt", _delta(now), _delta(seen), _delta(since)) is unread


def test_a_commit_that_is_not_local_gives_none_or_a_git_error(wt: Path) -> None:
    """比べるコミットが無ければ、`new_in_pr` は None を返し（呼び手は全差分にする）、`merged_since` は例外を返す。"""
    head = _head(wt)
    previous, current = changes.Range("0" * 40, head), changes.Range(head, head)
    assert changes.new_in_pr(git.Git.offline(wt), previous, current, {}) is None
    with pytest.raises(git.GitError):
        changes.merged_since(git.Git.offline(wt), previous.base, head, head)


def test_new_pr_files_are_appended_to_the_merged_diff(wt: Path) -> None:
    """#3780・#4850: ラウンドの差分はマージ先の変更を差し引き、新しく PR の変更になったファイルは今の PR の差分を続ける。"""
    base = _start(wt, {"a[1].txt": _lines(), "old.txt": _lines()})
    head = _write(wt, {"a[1].txt": _lines((10, "pr")), "old.txt": None, "名前.txt": _lines()}, "PR")
    moved = _move_base(wt, {"other.txt": "マージしただけ\n"})
    _merge_target(wt)
    _write(wt, {"a[1].txt": _lines((10, "直し"))}, "直し")
    current = changes.Range(moved, _head(wt))
    assert base != moved
    g = git.Git.offline(wt)
    plain = changes.merged_since(g, head, current.head, moved)
    assert "+直し" in plain.text and "other.txt" not in plain.text and "名前.txt" not in plain.text
    added = changes.with_new_in_pr(g, plain, current, ("名前.txt",), {})
    assert added.text.startswith(plain.text)
    assert "rename from old.txt" in added.text[len(plain.text) :] and "a[1].txt" not in added.text[len(plain.text) :]
    assert changes.handed_files(g, added) == ("a[1].txt", "old.txt", "名前.txt")


def test_the_listing_read_by_new_in_pr_is_not_read_again(monkeypatch: pytest.MonkeyPatch) -> None:
    """#3780: 同じ `listed` を渡した `with_new_in_pr` は、`new_in_pr` が読んだ一覧を読み直さない（git の応答を差し替える）。"""
    listed_spans: list[str] = []

    def run_bytes(self: git.Git, *args: str, **kw: object) -> bytes:
        if "--raw" in args:
            listed_spans.append(args[-1])
        return b""

    monkeypatch.setattr(git.Git, "run_bytes", run_bytes)
    previous, current = changes.Range("b1", "h1"), changes.Range("b2", "h2")
    listed: changes.Listings = {}
    assert changes.new_in_pr(git.Git(), previous, current, listed) == ()
    changes.with_new_in_pr(git.Git(), changes.MergedDiff("h1", "h2"), current, ("a.txt",), listed)
    assert listed_spans == ["b1...h1", "b2...h2", "h1..h2"]


def test_a_diff_without_new_files_or_commits_starts_no_git(monkeypatch: pytest.MonkeyPatch) -> None:
    """起点と head が同じで足すファイルも無ければ、git を起動せずに空の差分にする。"""
    monkeypatch.setattr(git, "_start", lambda *a, **k: pytest.fail("git を起動した"))
    merged = changes.merged_since(git.Git(), "h", "h", "b")
    assert changes.with_new_in_pr(git.Git(), merged, changes.Range("b", "h"), (), {}).text == ""
    assert changes.handed_files(git.Git(), merged) == ()


def _git(asked: list[str], head: str = "h", merge_base: object = "h") -> SimpleNamespace:
    """`review-scope` が打つ Git の偽物（打った操作を `asked` に残す）。比較基点 `b` より前のコミットは無い履歴とする。"""

    def is_ancestor(a: str, b: str) -> bool:
        asked.append("is-ancestor")
        return b != "b"

    def rev_parse(ref: str) -> str:
        asked.append("rev-parse")
        return head

    def merge_base_of(a: str, b: str) -> object:
        asked.append("merge-base")
        if isinstance(merge_base, Exception):
            raise merge_base
        return merge_base

    return SimpleNamespace(is_ancestor=is_ancestor, rev_parse=rev_parse, merge_base=merge_base_of)


REF = "refs/remotes/origin/main"
SINCE = scope_decide.Scope(scope_decide.SINCE, "p", ())
FULL = scope_decide.Scope(scope_decide.FULL, None, ())


@pytest.mark.parametrize(
    ("every", "recorded", "target", "merge_base", "expect"),
    [
        # HEAD がマージ先の祖先: 開いていれば head まで差し引き、閉じていれば差し引かない。結果が違えば知らせる（r3-2・r5-5）
        (False, {LEFT: "b0"}, local_scope._Target(REF, "b", False), "h", (SINCE, [local_scope.OPEN_UNKNOWN])),
        (False, {LEFT: ""}, local_scope._Target(REF, "b", False), "h", (SINCE, [])),
        (True, {LEFT: ""}, local_scope._Target(REF, "b", False), "h", (FULL, [local_scope.OPEN_UNKNOWN])),
        (True, {LEFT: "h"}, local_scope._Target(REF, "b", False), "h", (SINCE, [local_scope.OPEN_UNKNOWN])),
        # --base がマージ先そのもの: 差し引く変更は無く、Git を打たない
        (False, {LEFT: ""}, local_scope._Target(REF, "b", True), None, (SINCE, [])),
        (False, {}, local_scope._Target(REF, "b", True), None, (FULL, [])),
        (True, {LEFT: "m"}, local_scope._Target(REF, "b", True), None, (FULL, [])),
        # マージ先を読めない: 起点のラウンドが差し引いていた（決められない記録を含む）ときだけ知らせる
        (False, {LEFT: "b0"}, local_scope._Target(None, "b", False), None, (SINCE, [local_scope.TARGET_UNKNOWN])),
        # 差し引いた範囲を決められない記録は run も起点に使わない。設計の PR は今回の値が変わるだけで全差分になる（r6-3）
        (False, {}, local_scope._Target(REF, "b", False), git.GitError("無い"), (FULL, [])),
        (False, {LEFT: ""}, local_scope._Target(None, "b", False), None, (SINCE, [])),
        (True, {LEFT: ""}, local_scope._Target(None, "b", False), None, (SINCE, [local_scope.TARGET_UNKNOWN])),
    ],
)
def test_review_scope_checks_what_run_leaves_out_of_the_target(
    every: bool, recorded: dict, target: local_scope._Target, merge_base: object, expect: tuple
) -> None:
    """PR 5577 の r3-2・r4-5・r5-5: 起点に選んだラウンドの記録を、run と同じ差し引く範囲で照らす。開閉で結果が変わるときだけ知らせる。"""
    asked: list[str] = []
    record = {"round": 1, "head": "p", "base": "b", **recorded}
    basis = scope_decide.Basis("b" if every else None)
    g = _git(asked, merge_base=merge_base if merge_base is not None else "h")
    assert local_scope._with_target(g, (SINCE, []), record, basis, target, every) == expect


def test_review_scope_reads_the_target_only_when_a_round_may_be_an_origin() -> None:
    """PR 5577 の r5-6: 前のラウンドからの範囲に決まらなければ、マージ先を読まない。"""
    asked: list[str] = []
    target = local_scope._Target(REF, "b", False)
    assert local_scope._with_target(_git(asked), (FULL, []), {"head": "p"}, scope_decide.Basis(), target, False) == (FULL, [])
    assert local_scope._with_target(_git(asked), (SINCE, []), None, scope_decide.Basis(), target, False) == (SINCE, [])
    # 差し引いた範囲の記録の無い前のバージョンの記録は、マージ先を読まずに全差分にする（r8-5）
    for every in (False, True):
        assert local_scope._with_target(_git(asked), (SINCE, []), {"head": "p"}, scope_decide.Basis(), target, every) == (FULL, [])
    assert asked == []
