"""履歴から読む要求仕様書の最終版（`ndf.core.requirements_history`。#4735 の詳細設計の「履歴とリリースの読み出し」）。"""

from __future__ import annotations

import contextlib
from pathlib import Path

import git_sandbox
import pytest

from ndf.adapters import git
from ndf.core import requirements_history as history
from ndf.core.requirements_decide import RequirementsError

SINGLE = "issues/issue-7-requirements.md"
OTHER = "issues/issue-8-requirements.md"
# 番号を複数持つ名前。要求仕様書としては読まない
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
        commit, _, path = spec.partition(":")
        if path != "issues" and not path.startswith("issues/"):
            return None
        ids = {value: key for key, value in self.table.items() if ":" not in key}
        prefix = f"{commit}:{path}/"
        entries = {}
        for key, value in self.table.items():
            if not key.startswith(prefix):
                continue
            head, sep, _ = key[len(prefix) :].partition("/")
            # Issue のディレクトリは、1 つ下のツリーとして読む（`<commit>:issues/<番号>`）
            entries[head] = ("040000", f"tree-{head}") if sep else (self.modes.get(key, "100644"), ids.get(value, "other"))
        return ("tree", entries) if entries else (("tree", {}) if path == "issues" else None)


def _pick(touches, parents, read, *, heads=("h",), fallback=(), numbers=(7,), tip=None):
    return history.final_version(touches, parents, frozenset(numbers), history.Starts(heads, fallback, tip), read)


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


def test_final_version_stops_when_unordered_deletions_differ() -> None:
    # 前後の分からない 2 つの削除で内容が違う
    touches = [history.Touch("d1", SINGLE, "D", "one"), history.Touch("d2", SINGLE, "D", "two")]
    blobs = _Objects({"one": b"1", "two": b"2", f"p:{SINGLE}": b"1"})
    with pytest.raises(RequirementsError) as caught:
        _pick(touches, {"h": ("d1", "d2"), "d1": ("p",), "d2": ("p",)}, blobs)
    assert caught.value.cause == "precondition"


def test_final_version_stops_when_the_deleted_content_is_not_in_the_repository() -> None:
    blobs = _Objects({f"p:{SINGLE}": b"1"})
    with pytest.raises(RequirementsError) as caught:
        _pick([history.Touch("h", SINGLE, "D", "gone")], {"h": ("p",)}, blobs)
    assert caught.value.cause == "precondition"


def test_final_version_ignores_other_numbers_without_reading() -> None:
    # 番号を複数持つ名前は要求仕様書として読まない（要求仕様書と Issue は 1 対 1。#4735 の決定 11）
    blobs = _Objects({})
    touches = [history.Touch("h", "issues/issue-78-requirements.md", "D", "x"), history.Touch("h", PAIR, "D", "y")]
    assert _pick(touches, {"h": ("p",)}, blobs) == {}
    assert blobs.calls == []


def test_final_version_does_not_take_a_name_with_several_numbers_as_a_successor() -> None:
    # 消した後で番号を複数持つ名前を足しても、番号の要求仕様書の削除から選ぶ（引き継ぎ先を調べない）
    touches = [history.Touch("d", SINGLE, "D", "one"), history.Touch("h", PAIR, "A", "0" * 4)]
    read = _Objects({"one": b"1", f"p:{SINGLE}": b"1", f"h:{PAIR}": b"2"})
    got = _pick(touches, {"h": ("d",), "d": ("p",)}, read, tip="h")
    assert got == {7: history.Deleted(SINGLE, "p", b"1")}


def test_final_version_keeps_the_choice_of_each_number() -> None:
    touches = [history.Touch("a", OTHER, "D", "other"), history.Touch("h", SINGLE, "D", "single")]
    read = _Objects({"other": b"OTHER", "single": b"SINGLE", f"p:{OTHER}": b"OTHER", f"a:{SINGLE}": b"SINGLE"})
    got = _pick(touches, {"h": ("a",), "a": ("p",)}, read, numbers=(7, 8))
    assert got == {7: history.Deleted(SINGLE, "a", b"SINGLE"), 8: history.Deleted(OTHER, "p", b"OTHER")}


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


def test_final_version_stops_on_a_link_in_the_parent() -> None:
    linked = f"p:{SINGLE}"
    with pytest.raises(RequirementsError) as caught:
        _pick([history.Touch("h", SINGLE, "D", "old")], {"h": ("p",)}, _Objects({"old": b"OLD", linked: b"OLD"}, {linked: "120000"}))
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
    return history.branch_deleted(git.Git(repo), base, frozenset({7}))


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
    base = _start(repo)
    head = _commit(repo, "next")
    clone = tmp_path / "shallow"
    git_sandbox.sh(tmp_path, "clone", "-q", "--depth", "1", "--branch", "work", repo.as_uri(), str(clone))
    # 起点が HEAD と異なるので削除を探す範囲があり、浅い履歴では探せない
    with pytest.raises(RequirementsError, match="unshallow") as caught:
        history.branch_deleted(git.Git(clone), base, frozenset({7}))
    assert caught.value.cause == "precondition"
    # 起点が HEAD と同じなら探す範囲は空なので、浅い履歴でも止まらない
    assert history.branch_deleted(git.Git(clone), head, frozenset({7})) == {}


def test_branch_deleted_reports_a_git_failure_as_a_precondition(tmp_path: Path) -> None:
    def runner(args, cwd):
        return git.Completed(128, "", "fatal: not a git repository")

    with pytest.raises(RequirementsError) as caught:
        history.branch_deleted(git.Git(runner=runner), "a" * 40, frozenset({7}))
    assert caught.value.cause == "precondition"
    # 古い git は取得しても直らないので、取得の前にバージョンを確かめさせる
    assert str(caught.value).index("2.36") < str(caught.value).index("git fetch")


class _Recorded:
    """`branch_deleted` に渡す `Git` の代わり。履歴は記録した `git log` の出力を本物の解析に通し、本文は `_Objects` から返す。"""

    def __init__(self, head: str, log: bytes, read: _Objects) -> None:
        self.head, self.log, self.read = head, log, read

    def history_start(self):
        return False, Path("objects"), self.head

    @contextlib.contextmanager
    def isolated(self, objects, id_length):
        yield self

    def name_status_log(self, include, exclude):
        return git.parse_name_status_log(self.log.decode("utf-8", "surrogateescape"))

    def objects(self, *specs):
        return self.read(specs)

    @contextlib.contextmanager
    def object_reader(self):
        yield lambda *specs: self.read(specs) if specs else []


def test_branch_deleted_stops_when_an_octopus_merge_drops_the_edited_file() -> None:
    # ブランチで v1 を v2 に直し、親が 3 つのマージ m で消した履歴を、実際の git が出した形のまま渡す。
    # git は親が 3 つ以上のマージの再マージの差分を出さず、削除が記録に残らない（#4735 の決定 13 の実験）
    base, edit, b, c, m, v1, v2 = ("0" * 39 + "1", "e" * 40, "b" * 40, "c" * 40, "d" * 40, "1" * 40, "2" * 40)
    log = (
        f"\x01{m} {edit} {b} {c}\0diff: warning: Skipping remerge-diff for octopus merges.\n"
        f"\x01{c} {base}\0\n:000000 100644 {'0' * 40} {'3' * 40} A\0c.txt\0"
        f"\x01{b} {base}\0\n:000000 100644 {'0' * 40} {'4' * 40} A\0b.txt\0"
        f"\x01{edit} {base}\0\n:100644 100644 {v1} {v2} M\0{SINGLE}\0"
    ).encode("utf-8")
    read = _Objects({v1: b"v1\n", v2: b"v2\n", f"{edit}:{SINGLE}": b"v2\n", f"{b}:{SINGLE}": b"v1\n", f"{c}:{SINGLE}": b"v1\n"})
    with pytest.raises(RequirementsError, match="3 親以上") as caught:
        history.branch_deleted(_Recorded(m, log, read), base, frozenset({7}))
    assert caught.value.cause == "precondition"


REPO = "o/r"


def _doc(number: int, text: str) -> str:
    return f"元の Issue: https://github.com/{REPO}/issues/{number}\n\n{text}"


class _Release:
    """2 本のスプリント PR を squash でマージし、未マージの squash で本番へ入れた origin と、main だけを持つ clone。

    #7 はスプリント PR 1 で v1 → v2 に直してから確定仕様化で消し、#8 はスプリント PR 2 で足して本番の直前に直す。本番へ
    入れたコミット `commit` はどのブランチにも無く、その後に main で #8 を別の内容に直す。
    """

    def __init__(self, tmp_path: Path) -> None:
        self.origin = tmp_path / "origin"
        self.origin.mkdir()
        o = self.origin
        git_sandbox.sh(o, "init", "-q", "-b", "main")
        git_sandbox.sh(o, "config", "uploadpack.allowAnySHA1InWant", "true")
        (o / "README").write_text("r\n")
        self.base = _commit(o, "base")
        git_sandbox.sh(o, "checkout", "-q", "-b", "s1")
        _write(o, _doc(7, "v1\n"))
        _commit(o, "add 7")
        _write(o, _doc(7, "v2\n"))
        self.fixed = _commit(o, "fix 7")
        (o / SINGLE).unlink()
        (o / "code1").write_text("1\n")
        self.head1 = _commit(o, "spec 7")
        self.sq1 = self._squash("s1")
        git_sandbox.sh(o, "checkout", "-q", "-b", "s2")
        _write(o, _doc(8, "v1\n"), OTHER)
        self.head2 = _commit(o, "add 8")
        self.sq2 = self._squash("s2")
        git_sandbox.sh(o, "checkout", "-q", "--detach")
        _write(o, _doc(8, "v2\n"), OTHER)
        self.commit = _commit(o, "release fix 8")
        git_sandbox.sh(o, "checkout", "-q", "main")
        _write(o, _doc(8, "later\n"), OTHER)
        _commit(o, "later 8")
        self.clone = tmp_path / "clone"
        git_sandbox.sh(tmp_path, "clone", "-q", "--single-branch", "--branch", "main", o.as_uri(), str(self.clone))

    def _squash(self, branch: str) -> str:
        git_sandbox.sh(self.origin, "checkout", "-q", "main")
        git_sandbox.sh(self.origin, "merge", "-q", "--squash", branch, identity=True)
        return _commit(self.origin, f"squash {branch}")

    def mapping(self) -> dict:
        run = {"run": "", "mode": "", "tables": []}
        return {
            "commit": self.commit,
            "runs": [
                {"pr": 1, "head": self.head1, "base": self.base, "merged_at": "2026-01-01T00:00:00Z", "issues": [7], **run},
                {"pr": 2, "head": self.head2, "base": self.sq1, "merged_at": "2026-01-02T00:00:00Z", "issues": [8], **run},
            ],
            "targets": [],
        }


def _bodies(docs) -> dict:
    return {d.issue: (d.commit, d.body) for d in docs}


def test_release_docs_reads_the_released_version_after_squash_and_spec(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    git_sandbox.isolate_git(tmp_path, monkeypatch)
    rel = _Release(tmp_path)
    docs = history.release_docs(git.Git(rel.clone), "origin", rel.mapping(), frozenset({7, 8}), REPO, rel.base)
    # #7 は消える直前に PR の head の側で直した内容、#8 は本番の直前に直した内容（後で main が進んでも同じ）
    assert _bodies(docs) == {7: (rel.fixed, _doc(7, "v2\n")), 8: (rel.commit, _doc(8, "v2\n"))}
    # 取得した後は手元にあるので、打ち直しても同じ内容を返す
    assert _bodies(history.release_docs(git.Git(rel.clone), "origin", rel.mapping(), frozenset({7, 8}), REPO, rel.base)) == _bodies(docs)


def test_release_docs_leaves_out_numbers_found_nowhere(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    git_sandbox.isolate_git(tmp_path, monkeypatch)
    rel = _Release(tmp_path)
    assert [d.issue for d in history.release_docs(git.Git(rel.origin), "origin", rel.mapping(), frozenset({8, 9}), REPO, rel.base)] == [8]
    assert history.release_docs(git.Git(rel.origin), "origin", rel.mapping(), frozenset(), REPO, rel.base) == []


def test_release_docs_stops_when_the_recorded_commits_cannot_be_fetched(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    git_sandbox.isolate_git(tmp_path, monkeypatch)
    rel = _Release(tmp_path)
    git_sandbox.sh(rel.clone, "remote", "set-url", "origin", (tmp_path / "nowhere").as_uri())
    with pytest.raises(RequirementsError, match="取得できない") as caught:
        history.release_docs(git.Git(rel.clone), "origin", rel.mapping(), frozenset({7}), REPO, rel.base)
    assert caught.value.cause == "precondition"


def _launches(monkeypatch: pytest.MonkeyPatch) -> list[list[str]]:
    """これより後に起動した git の、サブコマンドと `--batch` の指定を、起動ごとに記録する一覧。"""
    started: list[list[str]] = []
    launch = git._launch

    def counted(spawn, args, cwd, env, **io_options):
        started.append([a for a in args if not a.startswith("-")][:1] + [a for a in args if a.startswith("--batch")])
        return launch(spawn, args, cwd, env, **io_options)

    monkeypatch.setattr(git, "_launch", counted)
    return started


def test_release_docs_starts_git_once_per_step_regardless_of_counts(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    git_sandbox.isolate_git(tmp_path, monkeypatch)
    rel = _Release(tmp_path)
    started = _launches(monkeypatch)
    history.release_docs(git.Git(rel.clone), "origin", rel.mapping(), frozenset({7, 8, 9}), REPO, rel.base)
    # 有無の確かめ・取得・git log・ツリーの一覧・内容の読み出しが各 1 回（HEAD の解決を除く）。merge-base は打たない
    assert sorted(map(tuple, started)) == sorted(
        [
            ("rev-parse",),
            ("cat-file", "--batch-check"),
            ("fetch",),
            ("ls-tree",),
            ("core.attributesFile=/dev/null",),
            ("cat-file", "--batch"),
        ]
    )


# --- 新旧の両方の形を候補にする（#5300 の決定 3「履歴を読む経路」） ----------------------------------------------

NEW7 = "issues/7/requirements.md"
NEW8 = "issues/8/requirements.md"


def test_the_last_body_before_the_confirmation_is_returned_after_a_migration() -> None:
    # 旧い形で書き、移行（m）で新しい形へ移し、新しい形で直し（e）、確定仕様化（d）で消した履歴。移行の前の本文は返さない
    touches = [
        history.Touch("m", SINGLE, "D", "v1"),
        history.Touch("m", NEW7, "A", "0" * 40),
        history.Touch("e", NEW7, "M", "v1"),
        history.Touch("d", NEW7, "D", "v2"),
    ]
    parents = {"m": ("b",), "e": ("m",), "d": ("e",)}
    blobs = _Objects({"v1": b"V1", "v2": b"V2", f"b:{SINGLE}": b"V1", f"m:{NEW7}": b"V1", f"e:{NEW7}": b"V2"})
    assert _pick(touches, parents, blobs, heads=("d",)) == {7: history.Deleted(NEW7, "e", b"V2")}


def test_a_migration_is_not_a_deletion_even_when_the_new_form_was_there_before() -> None:
    # 前のコミット（p）から新しい形があり、後のコミット（m）で旧い形だけを消した。結果のツリーに新しい形があるので削除に数えない
    touches = [history.Touch("m", SINGLE, "D", "v1")]
    parents = {"m": ("p",)}
    blobs = _Objects({"v1": b"V1", f"p:{SINGLE}": b"V1", f"p:{NEW7}": b"V1", f"m:{NEW7}": b"V1"})
    assert _pick(touches, parents, blobs, heads=("m",)) == {}


def test_deleting_the_old_form_without_a_new_form_is_a_deletion() -> None:
    touches = [history.Touch("d", SINGLE, "D", "v1")]
    blobs = _Objects({"v1": b"V1", f"p:{SINGLE}": b"V1"})
    assert _pick(touches, {"d": ("p",)}, blobs, heads=("d",)) == {7: history.Deleted(SINGLE, "p", b"V1")}


def test_two_numbers_with_the_same_file_name_are_not_mixed_up() -> None:
    # 同じ名前（requirements.md）を 2 つの番号が持つコミットで、消した 8 の本文を 7 のものと取り違えない
    touches = [history.Touch("d", NEW8, "D", "v8")]
    blobs = _Objects({"v7": b"V7", "v8": b"V8", f"p:{NEW7}": b"V7", f"p:{NEW8}": b"V8", f"d:{NEW7}": b"V7"})
    got = _pick(touches, {"d": ("p",)}, blobs, heads=("d",), numbers=(7, 8))
    assert got == {8: history.Deleted(NEW8, "p", b"V8")}


def test_the_trees_of_every_candidate_commit_are_read_in_one_call() -> None:
    # 候補のコミットの数によらず、`issues/` と番号ごとの Issue のディレクトリのツリーは 1 回の読み出しにまとめる
    commits = [f"c{n}" for n in range(6)]
    touches = [history.Touch(c, SINGLE, "D", "v1") for c in commits]
    parents = {c: (f"p{c}",) for c in commits}
    table = {"v1": b"V1", **{f"p{c}:{SINGLE}": b"V1" for c in commits}}
    blobs = _Objects(table)
    _pick(touches, parents, blobs, heads=tuple(commits), numbers=(7, 8))
    assert len(blobs.calls) == 1


def test_deleting_both_forms_in_one_commit_takes_the_new_form() -> None:
    # 移行の衝突で新旧が並んで残り（p）、確定仕様化（d）で両方を一度に消した。削除の前のツリーで新しい形を採る
    touches = [history.Touch("d", SINGLE, "D", "old"), history.Touch("d", NEW7, "D", "new")]
    blobs = _Objects({"old": b"OLD", "new": b"NEW", f"p:{SINGLE}": b"OLD", f"p:{NEW7}": b"NEW"})
    assert _pick(touches, {"d": ("p",)}, blobs, heads=("d",)) == {7: history.Deleted(NEW7, "p", b"NEW")}


def test_the_heads_are_searched_for_either_form_before_the_fallback() -> None:
    # 承認した PR の head（h）が旧い形を消し、リリースの側（s）が移行後の新しい形を消した。head の本文を採る
    touches = [history.Touch("h", SINGLE, "D", "approved"), history.Touch("s", NEW7, "D", "other")]
    parents = {"h": ("w",), "w": ("b",), "s": ("m",), "m": ("b",)}
    blobs = _Objects(
        {"approved": b"APPROVED", "other": b"OTHER", f"w:{SINGLE}": b"APPROVED", f"b:{SINGLE}": b"BASE", f"m:{NEW7}": b"OTHER"}
    )
    got = _pick(touches, parents, blobs, heads=("h",), fallback=("s",))
    assert got == {7: history.Deleted(SINGLE, "w", b"APPROVED")}


def test_a_document_made_again_after_the_deletion_on_the_heads_is_read_from_the_release() -> None:
    # PR の head の履歴で旧い形を消し（h1）、後で新しい形を書き直し（a）、リリースの側（s）で確定仕様化して消した。
    # 先に消した旧い形の本文ではなく、リリースの直前の新しい形の本文を採る
    touches = [
        history.Touch("h1", SINGLE, "D", "v1"),
        history.Touch("a", NEW7, "A", "0" * 40),
        history.Touch("s", NEW7, "D", "v2"),
    ]
    parents = {"h1": ("b",), "a": ("h1",), "s": ("a",)}
    blobs = _Objects({"v1": b"V1", "v2": b"V2", f"b:{SINGLE}": b"V1", f"a:{NEW7}": b"V2"})
    got = _pick(touches, parents, blobs, heads=("a",), fallback=("s",), tip="s")
    assert got == {7: history.Deleted(NEW7, "a", b"V2")}


def test_an_old_deletion_shared_with_the_release_does_not_replace_the_heads_deletion() -> None:
    # 共通の履歴（c0）で消した後、PR で旧い形を足し直して（a1）消し（d1）、新しい形で作り直した（r）。リリースの側（s）は
    # squash で追加と削除がまとまり、c0 より後の削除を持たない。共通の古い削除ではなく、PR が消す直前の本文を採る
    touches = [
        history.Touch("c0", SINGLE, "D", "v1"),
        history.Touch("a1", SINGLE, "A", "0" * 40),
        history.Touch("d1", SINGLE, "D", "v2"),
        history.Touch("r", NEW7, "A", "0" * 40),
    ]
    parents = {"c0": ("b",), "a1": ("c0",), "d1": ("a1",), "r": ("d1",), "s": ("c0",)}
    blobs = _Objects({"v1": b"V1", "v2": b"V2", f"b:{SINGLE}": b"V1", f"a1:{SINGLE}": b"V2", f"r:{NEW7}": b"V2"})
    got = _pick(touches, parents, blobs, heads=("r",), fallback=("s",), tip="s")
    assert got == {7: history.Deleted(SINGLE, "a1", b"V2")}


def _only_the_release_holds_the_new_form(repo: Path) -> tuple[dict, str]:
    """PR の head が旧い形を消し、本番へ入れたコミットだけが新しい形を持つ履歴。（対応の記録, 起点）を返す。"""
    _write(repo, _doc(7, "v1\n"))
    base = _commit(repo, "base")
    git_sandbox.sh(repo, "checkout", "-q", "-b", "work")
    (repo / SINGLE).unlink()
    head = _commit(repo, "delete")
    git_sandbox.sh(repo, "checkout", "-q", "main")
    (repo / SINGLE).unlink()
    (repo / "issues/7").mkdir(parents=True)
    _write(repo, _doc(7, "別の内容\n"), NEW7)
    return {"commit": _commit(repo, "release"), "runs": [{"head": head, "base": base}]}, base


def test_release_docs_reads_the_new_form_only_the_released_tree_holds(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    mapping, base = _only_the_release_holds_the_new_form(repo)
    started = _launches(monkeypatch)
    docs = history.release_docs(git.Git(repo), "origin", mapping, frozenset({7}), REPO, base)
    assert _bodies(docs) == {7: (mapping["commit"], _doc(7, "別の内容\n"))}
    # 消えた旧い形と本番のツリーの本文を、同じ 1 回の起動で読む
    assert started.count(["cat-file", "--batch"]) == 1


def test_release_docs_stops_when_the_released_content_is_not_in_the_repository(repo: Path) -> None:
    mapping, base = _only_the_release_holds_the_new_form(repo)
    blob = git_sandbox.sh(repo, "rev-parse", f"{mapping['commit']}:{NEW7}", strip=True)
    (repo / ".git/objects" / blob[:2] / blob[2:]).unlink()
    with pytest.raises(RequirementsError, match=f"{NEW7} の内容が手元に無い。`git fetch` の後で") as caught:
        history.release_docs(git.Git(repo), "origin", mapping, frozenset({7}), REPO, base)
    assert caught.value.cause == "precondition"
